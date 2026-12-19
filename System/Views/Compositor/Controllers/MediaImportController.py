from __future__ import annotations

import os

from PyQt6.QtCore import (
    QPoint,
    QPointF,
    QObject,
    pyqtSignal
)

from System.Common import (
    Styles,
    Constants
)

from System.Services import (
    ProjectSaver,
    MediaConverter
)

class MediaImportController(QObject):
    tooltip_requested     = pyqtSignal(str)
    media_glyph_failed    = pyqtSignal(int, str)
    media_glyph_spawned   = pyqtSignal(
        int,
        str,
        int,
        int
    )
    media_glyph_completed = pyqtSignal(
        int,
        int,
        object,
        object,
        object,
        object,
        object
    )

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.composition          = None
        self.media_import_workers = {}

    # Lifecycle

    def set_composition(self, composition: ProjectSaver.Composition | None) -> None:
        self.composition = composition

    def cleanup(self) -> None:
        self.cancel_all_imports()
        self.composition = None

    # Drag and Drop Validation

    def supported_media_urls(self, event: object) -> list[str]:
        supported_paths = []

        for url in event.mimeData().urls():
            path = url.toLocalFile()

            if MediaConverter.is_image_file(path) or MediaConverter.is_video_file(path):
                supported_paths.append(path)

        return supported_paths

    def validate_drag_event(self, event: object, composition: object) -> bool:
        if not composition:
            return False

        device = Constants.DEVICES.get(composition.model)

        if not device or not device.is_matrix:
            return False

        return bool(self.supported_media_urls(event))

    # Target Resolution

    def resolve_drop_target(
            self,
            position:    QPoint,
            scene_pos:   QPointF,
            px_per_sec:  float,
            box_spacing: float,
            row_height:  float,
            track_names: list[str]
        ) -> tuple[str, int] | None:

        if not self.composition or px_per_sec <= 0.0:
            return None

        device = Constants.DEVICES.get(self.composition.model)

        if not device or not device.is_matrix:
            return None

        top_header  = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        first_row_y = top_header + box_spacing
        row_stride  = row_height + box_spacing

        master_track = next(
            (track for track in track_names if device.is_matrix_master_track(track)),
            None
        )

        if (
            master_track is None or
            scene_pos.x() < 0.0 or
            scene_pos.y() < first_row_y
        ):
            return None

        row_index = int((scene_pos.y() - first_row_y) // row_stride)

        if row_index < 0 or row_index >= len(track_names):
            return None

        start_ms = max(0, int((scene_pos.x() / px_per_sec) * 1000.0))

        return master_track, start_ms

    # Media Dispatch

    def import_media_files(
            self,
            paths:             list[str],
            target_track:      str,
            start_ms:          int,
            audio_duration_ms: float
        ) -> None:

        if not self.composition:
            return

        device = Constants.DEVICES[self.composition.model]

        for path in paths:
            initial_duration = None

            if MediaConverter.is_video_file(path):
                probed_duration  = MediaConverter.probe_video_duration_ms(path)
                initial_duration = probed_duration if probed_duration > 0 else None

            clamped_start_ms = max(0, int(start_ms))
            requested_ms     = max(10, int(initial_duration or self.composition.duration_ms))

            if audio_duration_ms > 0:
                remaining_ms = int(audio_duration_ms) - clamped_start_ms

                if remaining_ms < 10:
                    continue

                placeholder_duration = min(requested_ms, remaining_ms)

            else:
                placeholder_duration = requested_ms

            glyph_id, _ = self.composition.new_glyph(
                target_track,
                clamped_start_ms,
                placeholder_duration,
                media_pending = True
            )

            self.media_glyph_spawned.emit(
                glyph_id,
                target_track,
                clamped_start_ms,
                placeholder_duration
            )

            if MediaConverter.is_video_file(path):
                worker = MediaConverter.VideoConversionWorker(
                    glyph_id,
                    path,
                    device,
                    self.composition.model,
                    clamped_start_ms,
                    self.composition.new_video_asset_path()
                )

                worker.video_ready.connect(self.on_video_import_ready)
                worker.failed.connect(self.on_media_import_failed)

            else:
                worker = MediaConverter.ImageConversionWorker(glyph_id, path, device)
                worker.image_ready.connect(self.on_image_import_ready)
                worker.failed.connect(self.on_media_import_failed)

            self.media_import_workers[glyph_id] = worker
            worker.finished.connect(worker.deleteLater)
            worker.start()

    # Worker Callbacks

    def on_video_import_ready(
            self,
            glyph_id:   int,
            video_data: dict,
            events:     list[dict]
        ) -> None:

        worker = self.media_import_workers.pop(glyph_id, None)

        if worker is None or not self.composition:
            return

        glyph = self.composition.get_glyph(glyph_id)

        if not glyph:
            if os.path.exists(worker.output_path):
                os.remove(worker.output_path)

            return

        duration_ms = int(video_data["duration_ms"])
        start_ms    = worker.start_ms

        self.media_glyph_completed.emit(
            glyph_id,
            duration_ms,
            video_data,
            events,
            start_ms,
            None,
            None
        )

    def on_image_import_ready(
            self,
            glyph_id: int,
            segments: list[int]   | None,
            levels:   list[float] | None
        ) -> None:

        worker = self.media_import_workers.pop(glyph_id, None)

        if worker is None or not self.composition:
            return

        glyph = self.composition.get_glyph(glyph_id)

        if not glyph:
            return

        self.media_glyph_completed.emit(
            glyph_id,
            glyph["duration"],
            None,
            None,
            None,
            segments,
            levels
        )

    def on_media_import_failed(
            self,
            glyph_id:      int,
            error_message: str
        ) -> None:

        self.media_import_workers.pop(glyph_id, None)
        self.media_glyph_failed.emit(glyph_id, error_message)

    # Cleanup

    def cancel_all_imports(self) -> None:
        for worker in self.media_import_workers.values():
            worker.requestInterruption()

            try:
                worker.video_ready.disconnect()

            except Exception:
                pass

            try:
                worker.image_ready.disconnect()

            except Exception:
                pass

            try:
                worker.failed.disconnect()

            except Exception:
                pass

            if not worker.isRunning():
                worker.deleteLater()

            else:
                worker.finished.connect(worker.deleteLater)

        self.media_import_workers.clear()