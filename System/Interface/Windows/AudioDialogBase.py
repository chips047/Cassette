from __future__ import annotations

import os
import math
import random

from pathlib   import Path
from loguru    import logger
from functools import partial

from PyQt6.QtGui import (
    QKeyEvent,
    QShowEvent,
    QCloseEvent
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QTimer,
    QObject,
    QThread
)

from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout
)

from System.Common import (
    Utils,
    Styles
)

from System.Services import (
    Player,
    Workers
)

from System.Interface import Widgets

from System.Interface.Animation           import LoomEngine
from System.Interface.Windows.ErrorWindow import ErrorWindow
from System.Interface.Windows.Helpers     import (
    make_fade_textbox,
    make_time_textbox
)

from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

# Pipeline

class AudioLoadingDialog(FloatingWindowGPU):
    def launch_worker_thread(
            self,
            worker:            QObject,
            finished_callback: object,
            error_callback:    object,
            priority:          QThread.Priority = QThread.Priority.LowPriority
        ) -> QThread:

        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)

        worker.finished.connect(finished_callback)
        worker.error.connect(error_callback)

        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)

        thread.start(priority)

        return thread

    # Pipeline

    def run_loading_pipeline(self, file_path: str) -> None:
        self.cached_wav_path = None
        self.audio_path      = file_path

        self.player.emergency_stop(600)
        self.on_loading_started()

        self.prepare_worker = Workers.PrepareWorker(file_path)
        self.prepare_thread = self.launch_worker_thread(
            self.prepare_worker,
            self.on_prepare_success,
            self.on_load_failed,
            QThread.Priority.LowPriority
        )

        self.load_thread = None
        self.load_worker = None

    def on_loading_started(self) -> None:
        pass

    def on_loading_failed(self, message: str) -> None:
        pass

    def on_prepare_success(self, cached_wav_path: str) -> None:
        self.cached_wav_path = cached_wav_path

        self.load_worker = Workers.LoadAudioWorker(self.cached_wav_path)
        self.load_thread = self.launch_worker_thread(
            self.load_worker,
            self.on_load_finished,
            self.on_load_failed,
            QThread.Priority.LowPriority
        )

    def on_load_finished(self, result: tuple) -> None:
        pass

    def on_load_failed(self, message: str) -> None:
        self.on_loading_failed(message)

        window = ErrorWindow("Load Error", message)
        window.destroyed.connect(self.close)
        window.exec()

    def is_thread_running(self, thread: QThread | None) -> bool:
        if not thread:
            return False

        try:
            return thread.isRunning()

        except RuntimeError:
            return False

    def quit_running_thread(self, thread: QThread | None) -> QThread | None:
        if not self.is_thread_running(thread):
            return None

        try:
            thread.quit()
            return thread

        except RuntimeError:
            return None

    def cleanup_threads(self, threads: list[QThread | None]) -> None:
        threads_to_wait = []

        for thread in threads:
            running_thread = self.quit_running_thread(thread)

            if running_thread is None:
                continue

            threads_to_wait.append(running_thread)

        if not threads_to_wait:
            self.safe_delete_cache()

            return

        self.wait_and_cleanup(threads_to_wait)

    def wait_for_thread(self, thread: QThread) -> None:
        try:
            thread.wait(500)

        except RuntimeError:
            pass

    def wait_and_cleanup(self, threads: list[QThread]) -> None:
        for thread in threads:
            self.wait_for_thread(thread)

        self.safe_delete_cache()

    def delete_cache_file(self) -> None:
        try:
            os.unlink(self.cached_wav_path)
            logger.info(f"Cache deleted: {self.cached_wav_path}")

        except Exception as error:
            logger.warning(f"Could not delete cache yet, retrying... {error}")
            QTimer.singleShot(1000, self.safe_delete_cache)

    def safe_delete_cache(self) -> None:
        if not self.cached_wav_path:
            return

        cached_wav_normalized = str(Path(self.cached_wav_path).resolve())
        audio_path_normalized = str(Path(self.audio_path).resolve()) if self.audio_path else None

        if cached_wav_normalized == audio_path_normalized:
            return

        if not os.path.exists(self.cached_wav_path):
            return

        self.delete_cache_file()

# Audio Editor

class AudioEditorBase(AudioLoadingDialog):
    def setup_trim_section(self) -> None:
        self.is_cleaning_up         = False
        self.playback_connected     = False
        self.outro_animation_armed  = False
        self.trim_widget            = Widgets.TrimmingWaveformWidget()

        self.start_time_textbox     = make_time_textbox()
        self.end_time_textbox       = make_time_textbox()
        self.fade_in_textbox        = make_fade_textbox("Fade in (ms)")
        self.fade_out_textbox       = make_fade_textbox("Fade out (ms)")

        self.fade_in_selector       = Widgets.Selector(["Fade", "Filter", "Speed"], default_index = 0)
        self.fade_out_selector      = Widgets.Selector(["Speed", "Filter", "Fade"], default_index = 2)

        self.configure_compact_selector(self.fade_in_selector)
        self.configure_compact_selector(self.fade_out_selector)

        self.start_time_textbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.end_time_textbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fade_out_textbox.setAlignment(Qt.AlignmentFlag.AlignRight)

        self.play_button = Widgets.PlayPauseButton(size_px = 36, playing = False)
        self.play_button.setEnabled(False)

        self.trim_widget.regionChanged.connect(self.update_textboxes)
        self.end_time_textbox.safeTextChanged.connect(self.edit_end_time)
        self.start_time_textbox.safeTextChanged.connect(self.edit_start_time)
        self.fade_in_selector.selectionChanged.connect(self.on_effect_selector_changed)
        self.fade_out_selector.selectionChanged.connect(self.on_effect_selector_changed)
        self.play_button.clicked.connect(self.toggle_playback)

    def configure_compact_selector(
            self,
            selector: Widgets.Selector,
            width_px: int = 180
        ) -> None:

        selector_font = Utils.NType(10)

        selector.setFont(selector_font)
        selector.setFixedWidth(width_px)
        selector.setFixedHeight(32)

        selector.strip.setFixedWidth(width_px)
        selector.strip.setFixedHeight(32)

    def setup_action_buttons(
            self,
            ok_text:     str = "Ok",
            cancel_text: str = "Cancel"
        ) -> None:

        self.cancel_button = Widgets.ButtonWithOutline(cancel_text)
        self.ok_button     = Widgets.NothingButton(ok_text)

        self.ok_button.setEnabled(False)
        self.ok_button.clicked.connect(self.accept_callback)
        self.cancel_button.clicked.connect(self.on_cancel)

    def build_playback_row(self) -> QHBoxLayout:
        row_layout = QHBoxLayout()

        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(12)

        center = Qt.AlignmentFlag.AlignVCenter

        row_layout.addWidget(self.start_time_textbox, 0, center)
        row_layout.addWidget(self.fade_in_selector,   0, center)
        row_layout.addWidget(self.fade_in_textbox,    0, center)
        row_layout.addWidget(self.play_button,        0, center)
        row_layout.addWidget(self.fade_out_textbox,   0, center)
        row_layout.addWidget(self.fade_out_selector,  0, center)
        row_layout.addWidget(self.end_time_textbox,   0, center)

        return row_layout

    def on_loading_started(self) -> None:
        self.trim_widget.start_loading()

    def on_loading_failed(self, message: str) -> None:
        self.trim_widget.show_error()

    def unpack_load_result(self, result: tuple) -> tuple:
        if len(result) == 4:
            return result

        data, sample_rate, waveform_data = result

        return data, sample_rate, waveform_data, None

    def finish_audio_loading(
            self,
            data,
            sample_rate:   int,
            waveform_data
        ) -> None:

        Player.ui_player.play_sound("Alerts/AudioLoaded")
        self.trim_widget.set_data(data, sample_rate, waveform_data)

        duration_int = max(1, math.ceil(self.trim_widget.duration_sec))

        self.end_time_textbox.max_number   = duration_int
        self.start_time_textbox.max_number = duration_int

        self.end_time_textbox.setText(duration_int)
        self.update_textboxes(self.trim_widget.start_time_sec, self.trim_widget.end_time_sec)

        self.play_button.setEnabled(True)
        self.on_audio_ready()

    def apply_loaded_audio(self, result: tuple) -> None:
        data, sample_rate, waveform_data, peak_amplitude = self.unpack_load_result(result)
        on_ready_callback                                = partial(
            self.finish_audio_loading,
            data,
            sample_rate,
            waveform_data
        )

        self.player.load_audio_from_data(
            data           = data,
            sample_rate    = sample_rate,
            on_ready       = on_ready_callback,
            peak_amplitude = peak_amplitude
        )

    def on_load_finished(self, result: tuple) -> None:
        try:
            self.apply_loaded_audio(result)

        except Exception as error:
            self.trim_widget.show_error()
            ErrorWindow("Load Error", str(error)).exec()

    def on_audio_ready(self) -> None:
        self.ok_button.setEnabled(True)

    def update_textboxes(
            self,
            start: float,
            end:   float
        ) -> None:

        self.start_time_textbox.blockSignals(True)
        self.end_time_textbox.blockSignals(True)

        self.start_time_textbox.setText(int(round(start)))
        self.end_time_textbox.setText(max(1, int(round(end))))

        self.start_time_textbox.blockSignals(False)
        self.end_time_textbox.blockSignals(False)

        self.start_time_textbox.max_number = max(1, int(round(end)))
        self.end_time_textbox.min_number   = int(round(start))

    def edit_start_time(self) -> None:
        start_seconds = self.start_time_textbox.text()

        if start_seconds is None:
            return

        self.trim_widget.set_playback_position(start_seconds, animate = True)
        self.trim_widget.start_time_sec = start_seconds
        self.trim_widget.update()

        self.end_time_textbox.min_number = start_seconds

    def edit_end_time(self) -> None:
        end_seconds   = self.end_time_textbox.text()
        start_seconds = self.start_time_textbox.text()

        if end_seconds is None or start_seconds is None:
            return

        if start_seconds >= end_seconds:
            return

        self.trim_widget.set_playback_position(start_seconds, animate = True)
        self.trim_widget.end_time_sec = end_seconds
        self.trim_widget.update()

        self.start_time_textbox.max_number = end_seconds

    def on_effect_selector_changed(self, *arguments: object) -> None:
        if not self.player.is_playing:
            return

        current_position_ms = self.player.get_position()
        self.apply_preview_effects(current_position_ms, force = True)

    def reset_preview_effects(self) -> None:
        self.player.set_volume(1.0, duration_ms = 0)
        self.player.set_speed(1.0, duration_ms = 0, update_base = False)
        self.player.set_passes([], mix = 0.0, duration_ms = 0)

    def get_speed_fade_threshold_ms(
            self,
            fade_ms:       float,
            minimum_speed: float = 0.08
        ) -> float:

        return ((1.0 + minimum_speed) / 2.0) * fade_ms

    def compute_volume_fade_factor(
            self,
            edge_ms:   float,
            fade_ms:   float,
            fade_type: str
        ) -> float:

        if fade_type != "fade" or fade_ms <= 0 or edge_ms >= fade_ms:
            return 1.0

        return edge_ms / fade_ms

    def compute_filter_fade_factor(
            self,
            edge_ms:   float,
            fade_ms:   float,
            fade_type: str
        ) -> float:

        if fade_type != "filter" or fade_ms <= 0 or edge_ms >= fade_ms:
            return 0.0

        return 1.0 - (edge_ms / fade_ms)

    def compute_speed_fade_factor(
            self,
            edge_ms:       float,
            fade_ms:       float,
            fade_type:     str,
            minimum_speed: float = 0.08
        ) -> float:

        if fade_type != "speed" or fade_ms <= 0:
            return 1.0

        threshold_ms = self.get_speed_fade_threshold_ms(fade_ms, minimum_speed)

        if edge_ms >= threshold_ms:
            return 1.0

        speed_ratio = edge_ms / fade_ms

        return math.sqrt(minimum_speed ** 2 + 2.0 * (1.0 - minimum_speed) * speed_ratio)

    def apply_preview_volume(
            self,
            elapsed_ms:    float,
            remaining_ms:  float,
            fade_in_ms:    float,
            fade_out_ms:   float,
            fade_in_type:  str,
            fade_out_type: str
        ) -> None:

        volume_in     = self.compute_volume_fade_factor(elapsed_ms,   fade_in_ms,  fade_in_type)
        volume_out    = self.compute_volume_fade_factor(remaining_ms, fade_out_ms, fade_out_type)
        target_volume = max(0.0, min(1.0, volume_in * volume_out))

        self.player.set_volume(target_volume, duration_ms = 0)

    def apply_preview_filter(
            self,
            elapsed_ms:    float,
            remaining_ms:  float,
            fade_in_ms:    float,
            fade_out_ms:   float,
            fade_in_type:  str,
            fade_out_type: str,
            force:         bool
        ) -> None:

        filter_in     = self.compute_filter_fade_factor(elapsed_ms,   fade_in_ms,  fade_in_type)
        filter_out    = self.compute_filter_fade_factor(remaining_ms, fade_out_ms, fade_out_type)
        filter_factor = max(filter_in, filter_out)

        if filter_factor > 0.01:
            cutoff_frequency = 250.0 + (1.0 - filter_factor) * 4500.0
            self.player.set_passes(
                [cutoff_frequency],
                q           = 1.2,
                mix         = filter_factor,
                gain        = 1.0,
                duration_ms = 0
            )

            return

        if force or self.player.pass_mix_property.value > 0.0:
            self.player.set_passes([], mix = 0.0, duration_ms = 0)

    def apply_preview_speed(
            self,
            elapsed_ms:    float,
            remaining_ms:  float,
            fade_in_ms:    float,
            fade_out_ms:   float,
            fade_in_type:  str,
            fade_out_type: str,
            force:         bool
        ) -> None:

        minimum_speed = 0.08
        speed_in      = self.compute_speed_fade_factor(elapsed_ms,   fade_in_ms,  fade_in_type,  minimum_speed)
        speed_out     = self.compute_speed_fade_factor(remaining_ms, fade_out_ms, fade_out_type, minimum_speed)
        target_speed  = max(minimum_speed, min(1.0, min(speed_in, speed_out)))

        if target_speed >= 0.995:
            target_speed = 1.0

        if force or abs(self.player.speed - target_speed) > 0.005:
            self.player.set_speed(target_speed, duration_ms = 0, update_base = False)

    def apply_preview_effects(
            self,
            position_ms: float,
            force:       bool = False
        ) -> None:

        start_ms      = self.trim_widget.start_time_sec * 1000.0
        end_ms        = self.trim_widget.end_time_sec   * 1000.0
        elapsed_ms    = max(0.0, position_ms - start_ms)
        remaining_ms  = max(0.0, end_ms - position_ms)
        fade_in_ms    = float(self.fade_in_textbox.text()  or 0)
        fade_out_ms   = float(self.fade_out_textbox.text() or 0)
        fade_in_type  = self.fade_in_selector.current_text().lower()
        fade_out_type = self.fade_out_selector.current_text().lower()

        self.apply_preview_volume(elapsed_ms, remaining_ms, fade_in_ms, fade_out_ms, fade_in_type, fade_out_type)
        self.apply_preview_filter(elapsed_ms, remaining_ms, fade_in_ms, fade_out_ms, fade_in_type, fade_out_type, force)
        self.apply_preview_speed(elapsed_ms, remaining_ms, fade_in_ms, fade_out_ms, fade_in_type, fade_out_type, force)

    # Playback

    def toggle_playback(self) -> None:
        if self.is_closing or self.is_cleaning_up:
            return

        if self.player.is_playing:
            self.stop_playback()
            self.trim_widget.set_playback_position(self.trim_widget.start_time_sec, animate = True)

            return

        self.play_selection()

    def start_play_button_animation(self, elapsed_ms: float) -> None:
        fade_in_ms      = float(self.fade_in_textbox.text() or 0)
        fade_in_type    = self.fade_in_selector.current_text().lower()
        intro_threshold = self.get_speed_fade_threshold_ms(fade_in_ms)

        if fade_in_type == "speed" and fade_in_ms > 0 and elapsed_ms < intro_threshold:
            remaining_intro_ms = int(intro_threshold - elapsed_ms)

            self.play_button.set_playing(
                True,
                animated    = True,
                duration_ms = max(60, remaining_intro_ms),
                easing      = LoomEngine.Easing.linear
            )

            return

        self.play_button.set_playing(True, animated = True)

    def play_selection(self) -> None:
        current_position = self.trim_widget.playback_position

        if not (self.trim_widget.start_time_sec <= current_position < self.trim_widget.end_time_sec):
            current_position = self.trim_widget.start_time_sec
            self.trim_widget.set_playback_position(current_position, animate = False)

        position_ms = current_position * 1000.0
        start_ms    = self.trim_widget.start_time_sec * 1000.0
        elapsed_ms  = max(0.0, position_ms - start_ms)

        self.apply_preview_effects(position_ms, force = True)
        self.player.play(position_ms)
        self.outro_animation_armed = False

        self.start_play_button_animation(elapsed_ms)
        self.trim_widget.set_is_playing(True)

        if not self.playback_connected:
            LoomEngine.ui_engine.updated.connect(self.update_playback)
            self.playback_connected = True

    def stop_playback(self) -> None:
        self.player.stop()
        self.reset_preview_effects()
        self.outro_animation_armed = False
        self.play_button.set_playing(False)
        self.trim_widget.set_is_playing(False)

        if self.playback_connected:
            LoomEngine.ui_engine.updated.disconnect(self.update_playback)
            self.playback_connected = False

    def maybe_start_outro_animation(self, remaining_ms: float) -> None:
        if self.outro_animation_armed:
            return

        fade_out_ms     = float(self.fade_out_textbox.text() or 0)
        fade_out_type   = self.fade_out_selector.current_text().lower()
        outro_threshold = self.get_speed_fade_threshold_ms(fade_out_ms)

        if fade_out_type != "speed" or fade_out_ms <= 0 or remaining_ms > outro_threshold:
            return

        self.outro_animation_armed = True
        self.play_button.set_playing(
            False,
            animated    = True,
            duration_ms = max(60, int(outro_threshold)),
            easing      = LoomEngine.Easing.linear
        )

    def update_playback(self) -> None:
        if not self.player.is_playing:
            self.trim_widget.set_playback_position(self.trim_widget.start_time_sec, animate = True)
            self.stop_playback()

            return

        current_position_ms = self.player.get_position()
        end_ms              = self.trim_widget.end_time_sec * 1000.0

        if current_position_ms > end_ms:
            self.trim_widget.set_playback_position(self.trim_widget.start_time_sec, animate = True)
            self.toggle_playback()
            return

        remaining_ms = max(0.0, end_ms - current_position_ms)

        self.maybe_start_outro_animation(remaining_ms)
        self.apply_preview_effects(current_position_ms)
        self.trim_widget.set_playback_position(current_position_ms / 1000.0, animate = False)

    def validate_trim(self) -> bool:
        if self.end_time_textbox.is_not_valid() or not self.end_time_textbox.text():
            self.end_time_textbox.start_glitch(False)
            return False

        if self.start_time_textbox.text() is None:
            self.start_time_textbox.start_glitch(False)
            return False

        return True

    def get_trim_settings(self) -> dict:
        return {
            "start_ms":      int(round(self.trim_widget.start_time_sec * 1000.0)),
            "end_ms":        int(round(self.trim_widget.end_time_sec   * 1000.0)),
            "fade_in":       int(self.fade_in_textbox.text()  or 0),
            "fade_out":      int(self.fade_out_textbox.text() or 0),
            "fade_in_type":  self.fade_in_selector.current_text().lower(),
            "fade_out_type": self.fade_out_selector.current_text().lower()
        }

    def get_threads(self) -> list[QThread | None]:
        return [self.prepare_thread, self.load_thread]

    # Events

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(watched, event)

        if event.key() != Qt.Key.Key_Space or event.isAutoRepeat():
            return super().eventFilter(watched, event)

        if self.is_closing or self.is_cleaning_up or not self.play_button.isEnabled():
            return True

        self.toggle_playback()

        return True

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() != Qt.Key.Key_Space or event.isAutoRepeat():
            super().keyPressEvent(event)

            return

        if not self.is_closing and not self.is_cleaning_up and self.play_button.isEnabled():
            self.toggle_playback()

        event.accept()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)

        self.installEventFilter(self)

        for child_widget in self.findChildren(QWidget):
            child_widget.installEventFilter(self)

    # Lifecycle Handlers

    def request_close(self) -> None:
        self.play_button.setEnabled(False)
        self.cleanup_audio()

        super().request_close()

    def cleanup_audio(self) -> None:
        if self.is_cleaning_up:
            return

        self.is_cleaning_up = True
        self.play_button.setEnabled(False)

        if self.playback_connected:
            LoomEngine.ui_engine.updated.disconnect(self.update_playback)
            self.playback_connected = False

        self.trim_widget.set_is_playing(False)

        if self.player.is_playing:
            self.player.fade_out_and_stop(
                duration_ms = 6000,
                easing      = LoomEngine.Easing.ease_out_quart,
                on_finish   = self.reset_preview_effects
            )

        else:
            self.player.stop()
            self.reset_preview_effects()

        self.cleanup_threads(self.get_threads())

        self.prepare_worker = None
        self.load_worker    = None
        self.prepare_thread = None
        self.load_thread    = None

    def on_cancel(self) -> None:
        self.cleanup_audio()
        super().on_cancel()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.cleanup_audio()
        super().closeEvent(event)

# BPM Editor

class BPMEditorBase(AudioEditorBase):
    def setup_bpm_section(self) -> None:
        self.bpm_thread            = None
        self.bpm_worker            = None
        self.detected_bpm          = None

        self.bpm_text              = ""
        self.bpm_number_string     = ""
        self.bpm_animation_target  = None
        self.bpm_animation_current = 120
        self.bpm_spin_active       = False
        self.snapped_times         = None

        self.bpm_input = Widgets.Textbox(
            "number",
            1,
            400,
            placeholder = "Counting BPM... 120"
        )

        self.bpm_input.setMaximumWidth(176)
        self.bpm_input.setFixedHeight(Styles.Metrics.ElementHeight)
        self.bpm_input.setStyleSheet(Styles.Controls.FloatingTextBox)

        if self.animations_active:
            self.bpm_textbox_width = LoomEngine.ui_engine.bind(
                owner      = self,
                name       = "bpm_textbox_width",
                base_value = self.bpm_input.width(),
                mix_mode   = LoomEngine.MixMode.REPLACE,
                on_change  = self.set_bpm_input_width
            )

        self.bpm_spin_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "bpm_spin",
            base_value = float(self.bpm_animation_current),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_bpm_spin_changed
        )

        self.bpm_remove_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "bpm_remove_text",
            base_value = "",
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_bpm_remove_changed
        )

        self.bpm_input.safeTextChanged.connect(self.on_bpm_changed)
        self.start_bpm_spin_animation()

    def on_prepare_success(self, cached_wav_path: str) -> None:
        super().on_prepare_success(cached_wav_path)
        self.start_bpm_pipeline()

    def is_bpm_thread_running(self) -> bool:
        return self.is_thread_running(self.bpm_thread)

    def start_bpm_pipeline(self) -> None:
        self.bpm_worker = Workers.BPMWorker(self.cached_wav_path)
        self.bpm_thread = self.launch_worker_thread(
            self.bpm_worker,
            self.on_bpm_finished,
            self.on_bpm_failed,
            QThread.Priority.LowPriority
        )

    def on_bpm_failed(self, message: str) -> None:
        ErrorWindow("BPM error", message).exec()

    def on_bpm_finished(
            self,
            bpm:   float,
            peaks: list | None
        ) -> None:

        try:
            self.bpm_ready(bpm, peaks)

        except Exception as error:
            ErrorWindow("BPM Error", str(error)).exec()

    def play_bpm_remove_steps(
            self,
            interval_ms: int,
            suffix:      str = ""
        ) -> None:

        steps = [
            (interval_ms, f"{self.bpm_text[step_index:]}{suffix}")
            for step_index in range(1, len(self.bpm_text) + 1)
        ]

        self.bpm_remove_handle.play_steps(
            steps    = steps,
            finished = self.on_bpm_remove_finished
        )

    def handle_bpm_failure(self) -> None:
        self.bpm_text          = "Counting BPM FAILURE"
        self.bpm_number_string = ""

        self.bpm_input.setPlaceholderText(self.bpm_text)
        self.play_bpm_remove_steps(100)

        if random.randint(1, 500) == 500:
            Player.ui_player.play_sound(".vault/NOK/Gambling")

    def bpm_ready(
            self,
            bpm:           float,
            snapped_times: list | None
        ) -> None:

        self.snapped_times = snapped_times
        self.stop_bpm_spin_animation()

        if not bpm:
            self.handle_bpm_failure()
            return

        bpm_value              = round(bpm)
        self.detected_bpm      = bpm_value
        self.bpm_text          = "Counting BPM "
        self.bpm_number_string = str(bpm_value)

        self.bpm_input.setPlaceholderText(f"{self.bpm_text}{self.bpm_number_string}")
        self.play_bpm_remove_steps(round(60000 / bpm / 8), self.bpm_number_string)

    def get_perfect_bpm_width(self) -> int:
        metrics    = self.bpm_input.fontMetrics()
        text_width = metrics.horizontalAdvance("BPM 8")

        return round(text_width + 33)

    def shrink_bpm_input(self) -> None:
        target_width = self.get_perfect_bpm_width()

        if not self.animations_active:
            self.set_bpm_input_width(target_width)
            self.on_bpm_animation_end()

            return

        self.bpm_textbox_width.play_curve(
            keyframes       = [(0.0, float(self.bpm_input.width())), (1.0, float(target_width))],
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_bpm_animation_end
        )

    def set_bpm_input_width(self, width: float) -> None:
        self.bpm_input.setFixedWidth(int(round(width)))

    def on_bpm_animation_end(self) -> None:
        self.bpm_input.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def start_bpm_spin_animation(self) -> None:
        self.bpm_spin_active = True
        self.advance_bpm_spin_animation()

    def stop_bpm_spin_animation(self) -> None:
        self.bpm_spin_active = False
        self.bpm_spin_handle.stop()

    def advance_bpm_spin_animation(self) -> None:
        if not self.bpm_spin_active:
            return

        target = random.randint(60, 180)

        while target == self.bpm_animation_current:
            target = random.randint(60, 180)

        self.bpm_animation_target = target
        steps_count               = abs(target - self.bpm_animation_current)
        duration_ms               = max(120, steps_count * 33)

        self.bpm_spin_handle.play_curve(
            keyframes                  = [(0.0, float(self.bpm_animation_current)), (1.0, float(target))],
            duration_ms                = duration_ms,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            finished                   = self.advance_bpm_spin_animation
        )

    def on_bpm_spin_changed(self, value: float) -> None:
        if not self.bpm_spin_active:
            return

        self.bpm_animation_current = int(round(value))
        self.bpm_input.setPlaceholderText(f"Counting BPM {self.bpm_animation_current}")

    def on_bpm_remove_changed(self, placeholder_text: str) -> None:
        self.bpm_input.setPlaceholderText(placeholder_text)

    def on_bpm_remove_finished(self) -> None:
        self.finalize_bpm_placeholder()
        self.shrink_bpm_input()

    def finalize_bpm_placeholder(self) -> None:
        if self.bpm_number_string:
            self.bpm_input.setText(self.bpm_number_string)

        self.bpm_input.setPlaceholderText("BPM")

    def on_bpm_changed(self, value: int | str) -> None:
        if not value or int(value) < 1:
            return

        Player.bpm_informer.set_bpm(int(value))

    def get_bpm_value(self) -> int:
        return int(self.bpm_input.text() or 120)

    def get_bpm_settings(self) -> dict:
        return {
            "bpm":   self.get_bpm_value(),
            "beats": self.snapped_times
        }

    def get_threads(self) -> list[QThread | None]:
        return [*super().get_threads(), self.bpm_thread]

    def cleanup_audio(self) -> None:
        if self.is_cleaning_up:
            return

        self.stop_bpm_spin_animation()
        self.bpm_remove_handle.stop()

        super().cleanup_audio()

        self.bpm_worker = None
        self.bpm_thread = None