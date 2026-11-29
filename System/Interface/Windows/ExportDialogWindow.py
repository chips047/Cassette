from __future__ import annotations

import random

from PyQt6.QtWidgets import QWidget

from PyQt6.QtCore import (
    QTimer,
    QThread,
    pyqtSignal
)

from System.Common import (
    Utils,
    Constants
)

from System.Services import (
    Player,
    ProjectSaver,
    RealTimeVisualizer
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
            model_code:  str | None,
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

        original_model = Constants.DEVICES[composition.model].short_name
        choices        = Constants.DEVICES[composition.model].port_variants + [original_model]

        self.combobox          = Widgets.Selector(choices, default_index = len(choices) - 1)
        self.watermark_textbox = Widgets.Textbox("text", max_length = 12, placeholder = "Dot Watermark")
        self.ringtone_checkbox = Widgets.Checkbox("Transfer to phone", default = False)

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