from __future__ import annotations

import math
import random

from PyQt6.QtWidgets import (
    QWidget,
    QSizePolicy
)

from PyQt6.QtGui import (
    QColor,
    QPainter,
    QHideEvent,
    QShowEvent,
    QPaintEvent,
    QResizeEvent
)

from PyQt6.QtCore import (
    Qt,
    QTimer,
    QThread,
    QPointF,
    pyqtSignal,
    QElapsedTimer
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Services import (
    Player,
    Encoder,
    ProjectSaver,
    RealTimeVisualizer
)

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from System.Interface import Widgets

from System.Interface.Windows import (
    ErrorWindow,
    FloatingWindowGPU
)

# Export Worker

class ExportWorker(QThread):
    export_succeeded = pyqtSignal(list)
    export_failed    = pyqtSignal(str)

    def __init__(
            self,
            composition: ProjectSaver.Composition,
            watermark:   str,
            model_code:  str     | None,
            export_all:  bool,
            parent:      QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.composition = composition
        self.watermark   = watermark
        self.model_code  = model_code
        self.export_all  = export_all

    def run(self) -> None:
        try:
            if self.export_all:
                exported_paths = self.composition.export_all(
                    watermark            = self.watermark,
                    save_first           = False,
                    perform_side_effects = False
                )

            else:
                exported_path  = self.composition.export(
                    watermark            = self.watermark,
                    model                = self.model_code,
                    save_first           = False,
                    perform_side_effects = False
                )
                exported_paths = [exported_path]

            self.export_succeeded.emit(exported_paths)

        except Exception as error:
            self.export_failed.emit(str(error))

# Dot Watermark Preview

class DotWatermarkPreview(Lifecycle.LoomAnimationMixin, QWidget):
    ROWS_COUNT = 5

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.watermark_text      = ""
        self.columns_count       = 24
        self.target_dot_grid     = [[0.0] * 24 for _ in range(self.ROWS_COUNT)]
        self.current_dot_grid    = [[0.0] * 24 for _ in range(self.ROWS_COUNT)]
        self.animation_connected = False
        self.animation_stopwatch = QElapsedTimer()

        self.color_off           = QColor(Styles.Colors.GlassBorder)
        self.color_on            = QColor(Styles.Colors.FontColor)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(44)

        self.rebuild_grid()

    # Grid Management

    def calculate_base_columns(self) -> int:
        padding_x_px = 6.0
        padding_y_px = 6.0
        available_w  = max(100.0, float(self.width()) - padding_x_px * 2.0)
        row_step_px  = max(4.0, (float(self.height()) - padding_y_px * 2.0) / float(self.ROWS_COUNT))

        return max(24, int(available_w // row_step_px))

    def rebuild_grid(self) -> None:
        base_columns = self.calculate_base_columns()

        if self.watermark_text:
            matrix = Encoder.get_text_matrix(self.watermark_text, minimum_width = base_columns)
            rows   = [[float(cell) for cell in row] for row in matrix]

        else:
            rows = [[0.0] * base_columns for _ in range(self.ROWS_COUNT)]

        new_columns = len(rows[0]) if rows and rows[0] else base_columns

        if new_columns != self.columns_count:
            self.columns_count    = new_columns
            self.current_dot_grid = [[0.0] * new_columns for _ in range(self.ROWS_COUNT)]

        self.target_dot_grid = rows
        self.start_grid_animation()

    def set_text(self, text: str) -> None:
        resolved_text = str(text or "")

        if resolved_text == self.watermark_text:
            return

        self.watermark_text = resolved_text
        self.rebuild_grid()

    # Animation

    def start_grid_animation(self) -> None:
        max_difference = max(
            abs(self.target_dot_grid[row][column] - self.current_dot_grid[row][column])
            for row in range(self.ROWS_COUNT)
            for column in range(self.columns_count)
        )

        if max_difference <= 0.005:
            self.current_dot_grid = [list(row) for row in self.target_dot_grid]
            self.update()
            return

        self.animation_stopwatch.restart()

        if self.animation_connected:
            return

        LoomEngine.ui_engine.updated.connect(self.process_animation_tick)
        self.animation_connected = True

    def stop_grid_animation(self) -> None:
        if not self.animation_connected:
            return

        LoomEngine.ui_engine.updated.disconnect(self.process_animation_tick)
        self.animation_connected = False

    def process_animation_tick(self) -> None:
        delta_sec      = min(0.05, max(0.001, float(self.animation_stopwatch.restart()) / 1000.0))
        blend          = 1.0 - math.exp(-delta_sec * 18.0)
        max_difference = 0.0

        for row in range(self.ROWS_COUNT):
            for column in range(self.columns_count):
                target  = self.target_dot_grid[row][column]
                current = self.current_dot_grid[row][column]
                updated = current + (target - current) * blend

                self.current_dot_grid[row][column] = updated
                difference                         = abs(target - updated)

                if difference > max_difference:
                    max_difference = difference

        if max_difference <= 0.005:
            self.current_dot_grid = [list(row) for row in self.target_dot_grid]
            self.stop_grid_animation()

        self.update()

    # Painting

    def blend_dot_color(self, factor: float) -> QColor:
        clamped = max(0.0, min(1.0, factor))

        return QColor(
            int(self.color_off.red()   + (self.color_on.red()   - self.color_off.red())   * clamped),
            int(self.color_off.green() + (self.color_on.green() - self.color_off.green()) * clamped),
            int(self.color_off.blue()  + (self.color_on.blue()  - self.color_off.blue())  * clamped),
            int(self.color_off.alpha() + (self.color_on.alpha() - self.color_off.alpha()) * clamped)
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.columns_count <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        padding_x_px = 6.0
        padding_y_px = 6.0
        available_w  = max(10.0, float(self.width())  - padding_x_px * 2.0)
        available_h  = max(10.0, float(self.height()) - padding_y_px * 2.0)
        step_x_px    = available_w / float(self.columns_count)
        step_y_px    = available_h / float(self.ROWS_COUNT)
        dot_radius   = max(1.2, min(step_x_px, step_y_px) * 0.36)

        for row in range(self.ROWS_COUNT):
            center_y = padding_y_px + (float(row) + 0.5) * step_y_px

            for column in range(self.columns_count):
                center_x = padding_x_px + (float(column) + 0.5) * step_x_px
                level    = self.current_dot_grid[row][column]

                painter.setBrush(self.blend_dot_color(level))
                painter.drawEllipse(QPointF(center_x, center_y), dot_radius, dot_radius)

        painter.end()

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.rebuild_grid()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.rebuild_grid()

    def hideEvent(self, event: QHideEvent) -> None:
        self.stop_grid_animation()
        super().hideEvent(event)

# Export Dialog Window

class ExportDialogWindow(FloatingWindowGPU):
    selectionChanged = pyqtSignal(str)

    def __init__(
            self,
            composition: ProjectSaver.Composition,
            parent:      QWidget | None = None
        ) -> None:

        super().__init__("Export?", parent = parent)

        self.composition        = composition
        self.export_worker      = None
        self.export_in_progress = False
        self.pending_export_all = False
        self.pending_ringtone   = False

        original_model          = Constants.DEVICES[composition.model].short_name
        choices                 = Constants.DEVICES[composition.model].port_variants + [original_model]

        self.combobox           = Widgets.Selector(choices, default_index = len(choices) - 1)
        self.watermark_textbox  = Widgets.Textbox("text", max_length = 12, placeholder = "Dot Watermark")
        self.watermark_preview  = DotWatermarkPreview(self)
        self.ringtone_checkbox  = Widgets.Checkbox("Transfer to phone", default = False)

        self.watermark_textbox.safeTextChanged.connect(self.watermark_preview.set_text)

        self.pulse_status_widget = Widgets.PulseStatusWidget(self)
        self.pulse_status_widget.setFixedHeight(40)
        self.pulse_status_widget.set_amplitude(14.0, 0)
        self.pulse_status_widget.flatten(0)

        self.button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, random.choice(Constants.NO_TEXTS), self.handle_cancel_clicked),
                (Widgets.ButtonWithOutline, "Export to every model",           self.export_all),
                (Widgets.NothingButton,     "Tape it",                         self.export)
            ]
        )

        self.content_layout.addWidget(self.combobox)
        self.content_layout.addWidget(self.watermark_textbox)
        self.content_layout.addWidget(self.watermark_preview)
        self.content_layout.addWidget(self.ringtone_checkbox)
        self.content_layout.addWidget(self.pulse_status_widget)
        self.content_layout.addLayout(self.button_row)

    # State Management

    def set_controls_enabled(self, enabled: bool) -> None:
        self.combobox.setEnabled(enabled)
        self.watermark_textbox.setEnabled(enabled)
        self.ringtone_checkbox.setEnabled(enabled)

        if enabled:
            self.button_row.enable_buttons()
            return

        self.button_row.disable_buttons()

    def begin_export(
            self,
            export_all: bool,
            model_code: str | None = None
        ) -> None:

        if self.export_in_progress or self.is_closing:
            return

        self.export_in_progress = True
        self.pending_export_all = export_all
        self.pending_ringtone   = self.ringtone_checkbox.isChecked()

        watermark = self.watermark_textbox.text() or "Cassette"

        self.set_controls_enabled(False)
        self.composition.save(immediate = True)

        sound_name = "Controls/Export/Long" if export_all else "Controls/Export/Start"
        Player.ui_player.play_sound(sound_name)

        self.pulse_status_widget.resume_heartbeat()
        self.pulse_status_widget.transition_to_white(duration_ms = 200)
        self.pulse_status_widget.unflatten(duration_ms = 350)
        self.pulse_status_widget.transition_to_sine(duration_ms = 450)
        self.pulse_status_widget.set_loading_speed_ratio(0.65, duration_ms = 450)

        self.export_worker = ExportWorker(
            composition = self.composition,
            watermark   = watermark,
            model_code  = model_code,
            export_all  = export_all,
            parent      = self
        )

        self.export_worker.export_succeeded.connect(self.on_export_succeeded)
        self.export_worker.export_failed.connect(self.on_export_failed)
        self.export_worker.finished.connect(self.export_worker.deleteLater)
        self.export_worker.start()

    # Export Handlers

    def export(self) -> None:
        model = self.combobox.current_text()
        self.begin_export(
            export_all = False,
            model_code = Constants.NUMBER_TO_CODE[model]
        )

    def export_all(self) -> None:
        self.begin_export(export_all = True)

    def on_export_succeeded(self, exported_paths: list[str]) -> None:
        self.export_in_progress = False
        self.export_worker      = None

        if self.pending_ringtone:
            for file_path in exported_paths:
                RealTimeVisualizer.rt_visualizer.push_ringtone(file_path)

        Utils.open_file(Utils.get_user_path(str(self.composition.id), "Cassette/Songs"))

        if not self.pending_export_all:
            Player.ui_player.play_sound("Controls/Export/Short")

        self.pulse_status_widget.flatten(duration_ms = 250)
        QTimer.singleShot(250, self.on_ok)

    def on_export_failed(self, error_message: str) -> None:
        self.export_in_progress = False
        self.export_worker      = None

        self.set_controls_enabled(True)
        self.pulse_status_widget.transition_to_red(duration_ms = 250)
        self.pulse_status_widget.flatten(duration_ms = 350)
        self.pulse_status_widget.simulate_cardiac_arrest()

        Player.ui_player.play_sound("Alerts/Transmit/Fail")
        ErrorWindow("Export Failed", error_message, parent = self).exec()

    # Lifecycle

    def handle_cancel_clicked(self) -> None:
        if self.export_in_progress:
            return

        self.on_cancel()

    def request_close(self) -> None:
        if self.export_in_progress:
            return

        super().request_close()

    def really_close(self) -> None:
        if self.export_worker is not None and self.export_worker.isRunning():
            self.export_worker.wait(2000)

        super().really_close()