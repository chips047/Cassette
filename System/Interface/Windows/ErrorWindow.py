from __future__ import annotations

import json
import random
import platform

from PyQt6.QtWidgets import (
    QWidget,
    QApplication
)

from System.Common    import Utils
from System.Services  import Player
from System.Interface import Widgets

from System.Interface.Animation import LoomEngine

from System.Interface.Windows.Helpers           import ReportTransmissionMixin
from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

# Error Window

class ErrorWindow(ReportTransmissionMixin, FloatingWindowGPU):
    def __init__(
            self,
            title:            str,
            description_text: str,
            button_text:      str            = "Cool",
            allow_report:     bool           = False,
            parent:           QWidget | None = None,
            *args:            object,
            **kwargs:         object
        ) -> None:

        super().__init__(title, parent = parent, *args, **kwargs)

        self.description_text      = description_text
        self.allow_report          = allow_report
        self.contact_textbox       = None
        self.user_action_textbox   = None
        self.inspect_data_button   = None
        self.payload_preview_label = None
        self.pulse_status_widget   = None
        self.button_row_layout     = None
        self.description_label     = None

        self.init_report_transmission()
        self.title_label.start_glitch()

        if not self.allow_report:
            self.setup_simple_mode(button_text)

        else:
            self.setup_report_mode()
            self.setup_audio_animations()
            self.initialize_pulse_idle_state()

    # Simple Mode Setup

    def setup_simple_mode(self, button_text: str) -> None:
        self.description_label = Widgets.DescriptionLabel(self.description_text, 600)
        self.description_label.setMaximumSize(900, 800)

        copy_button = Widgets.ButtonWithOutline("Copy error details")
        ok_button   = Widgets.NothingButton(button_text)

        copy_button.clicked.connect(self.copy_error_details)
        ok_button.clicked.connect(self.on_ok)

        self.content_layout.addWidget(self.description_label)
        self.content_layout.addWidget(copy_button)
        self.content_layout.addWidget(ok_button)

    # Report Mode Setup

    def setup_report_mode(self) -> None:
        self.description_label = Widgets.DescriptionLabel(self.description_text, 600)
        self.description_label.setMaximumSize(900, 400)

        self.contact_textbox = Widgets.Textbox(
            input_type  = "text",
            max_length  = 64,
            placeholder = "Telegram / Discord (Optional)"
        )

        self.contact_textbox.textChanged.connect(self.handle_user_action_changed)

        self.user_action_textbox = Widgets.Textbox(
            input_type  = "text",
            max_length  = 500,
            placeholder = "What were you doing when this happened?"
        )

        self.user_action_textbox.textChanged.connect(self.handle_user_action_changed)

        self.inspect_data_button = Widgets.ButtonWithOutline("Inspect data to be sent")
        self.inspect_data_button.clicked.connect(self.toggle_payload_inspection)

        self.payload_preview_label = Widgets.DescriptionLabel("", 600)
        self.payload_preview_label.setMaximumSize(900, 250)
        self.payload_preview_label.setVisible(False)

        self.refresh_payload_preview()

        self.pulse_status_widget = Widgets.PulseStatusWidget(self)
        self.pulse_status_widget.setFixedHeight(40)

        self.button_row_layout = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Do not report", self.handle_cancel_clicked),
                (Widgets.ButtonWithOutline, "Copy details",  self.copy_error_details),
                (Widgets.NothingButton,     "Send report",   self.handle_send_clicked)
            ]
        )

        self.content_layout.addWidget(self.description_label)
        self.content_layout.addWidget(self.contact_textbox)
        self.content_layout.addWidget(self.user_action_textbox)
        self.content_layout.addWidget(self.inspect_data_button)
        self.content_layout.addWidget(self.payload_preview_label)
        self.content_layout.addWidget(self.pulse_status_widget)
        self.content_layout.addLayout(self.button_row_layout)

    # Payload Inspector

    def read_application_version(self) -> str:
        path = Utils.get_resource_path("version")

        with open(path, "r", encoding = "utf-8") as version_file:
            return version_file.read().strip()

    def build_payload_dictionary(self) -> dict:
        user_text    = ""
        contact_text = ""

        if self.user_action_textbox is not None:
            raw_text  = self.user_action_textbox.text()
            user_text = str(raw_text).strip() if raw_text else ""

        if self.contact_textbox is not None:
            raw_contact  = self.contact_textbox.text()
            contact_text = str(raw_contact).strip() if raw_contact else ""

        resolved_contact = contact_text if contact_text else "Anonymous"
        version_string   = self.read_application_version()
        system_platform  = f"{platform.system()} {platform.release()} ({platform.machine()}). Cassette Version: {version_string}"

        text = f"""
An error encountered!

*System Info:* `{system_platform}`
*From:* {resolved_contact}

*Error:* ```\n{self.description_text}```

*What user did before the problem:* ```\n{user_text or "No reproduction steps provided"}```"""

        return {
            "text": text
        }

    def refresh_payload_preview(self) -> None:
        formatted_json = json.dumps(
            self.build_payload_dictionary(),
            indent       = 2,
            ensure_ascii = False
        )

        self.payload_preview_label.setText(formatted_json)

    def handle_user_action_changed(self) -> None:
        if not self.payload_preview_label.isVisible():
            return

        self.refresh_payload_preview()

    def toggle_payload_inspection(self) -> None:
        will_be_visible = not self.payload_preview_label.isVisible()

        if will_be_visible:
            self.refresh_payload_preview()
            self.inspect_data_button.setText("Hide data to be sent")

        else:
            self.inspect_data_button.setText("Inspect data to be sent")

        self.payload_preview_label.setVisible(will_be_visible)
        self.adjustSize()

    # User Actions

    def copy_error_details(self) -> None:
        clipboard = QApplication.clipboard()

        if not self.allow_report:
            clipboard.setText(self.description_label.text())
            return

        serialized_payload = json.dumps(
            self.build_payload_dictionary(),
            indent       = 2,
            ensure_ascii = False
        )

        clipboard.setText(serialized_payload)

    def handle_send_clicked(self) -> None:
        if not self.user_action_textbox.text():
            self.user_action_textbox.start_glitch()
            return

        if self.request_in_progress:
            return

        self.begin_transmission_state()
        self.start_report_worker(self.build_payload_dictionary())

    # Window Lifecycle

    def open_window(self) -> None:
        if random.random() <= 0.995 or not self.animations_active:
            super().open_window()
            return

        self.adjustSize()
        self.center_window()

        self.is_ready = True

        Player.ui_player.play_sound(".vault/NOK/Death")

        self.title_label.start_glitch(4000)

        self.scale_property.play_curve(
            keyframes       = [(0.0, 1.5), (1.0, 1.0)],
            duration_ms     = 12000,
            easing_function = LoomEngine.Easing.ease_out_quart
        )

        self.opacity_content_property.set_base(1.0)

        self.opacity_background_property.play_curve(
            keyframes       = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms     = 3000,
            easing_function = LoomEngine.Easing.linear
        )