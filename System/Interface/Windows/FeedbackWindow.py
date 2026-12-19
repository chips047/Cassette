from __future__ import annotations

import random
import platform

from PyQt6.QtWidgets import QWidget

from System.Common import (
    Utils,
    Constants
)

from System.Interface import Widgets

from .FloatingWindowGPU import FloatingWindowGPU
from .Helpers           import ReportTransmissionMixin, sanitize_report_text

# Feedback Window

class FeedbackWindow(ReportTransmissionMixin, FloatingWindowGPU):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title  = "Feedback",
            parent = parent
        )

        self.init_report_transmission()
        self.setup_controls()
        self.setup_audio_animations()
        self.initialize_pulse_idle_state()

    # Controls Setup

    def on_rating_changed(self, stars: int) -> None:
        texts = {
            1: [
                "Fuck.",
                "Are you serious?",
                "Emotional damage.",
                "Sad.",
                "Delete me."
            ],

            2: [
                "Mhm.",
                "Could be worse.",
                "Well, that sucks.",
                "At least it launched.",
                "Mid as hell."
            ],

            3: [
                "Interesting.",
                "It works, I guess.",
                "Not great.",
                "Fair enough.",
                "Could be better."
            ],

            4: [
                "Thanks :)",
                "Pretty damn good.",
                "Almost perfect!",
                "Appreciate it!",
                "Now we're talking."
            ],

            5: [
                "No fucking way",
                "LES GOOOOO!",
                "Holy shit.",
                "Can I hug you?",
                "Perfection."
            ]
        }

        options = texts.get(stars, ["Send"])
        self.button_row_layout.get_button_by_number(1).setText(random.choice(options))

    def setup_controls(self) -> None:
        self.star_rating_widget = Widgets.StarRatingWidget(
            initial_rating = 5,
            parent         = self
        )

        self.star_rating_widget.rating_changed.connect(self.on_rating_changed)
        self.star_rating_widget.setMinimumWidth(400)

        self.contact_textbox = Widgets.Textbox(
            input_type  = "text",
            max_length  = 64,
            placeholder = "Username or profile link (Optional)"
        )

        self.contact_platform_selector = Widgets.SelectorWithLabel(
            "Contact platform",
            ["Telegram", "Discord"],
            default_text = "Telegram"
        )

        self.message_textbox = Widgets.Textbox(
            input_type  = "text",
            max_length  = 500,
            placeholder = "Your thoughts or report."
        )

        self.button_row_layout = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Cancel",   self.handle_cancel_clicked),
                (Widgets.NothingButton,     "Transmit", self.handle_send_clicked)
            ]
        )

        self.pulse_status_widget = Widgets.PulseStatusWidget(self)
        self.pulse_status_widget.setFixedHeight(40)

        self.content_layout.addWidget(self.star_rating_widget)
        self.content_layout.addWidget(self.contact_platform_selector)
        self.content_layout.addWidget(self.contact_textbox)
        self.content_layout.addWidget(self.message_textbox)
        self.content_layout.addWidget(self.pulse_status_widget)
        self.content_layout.addLayout(self.button_row_layout)

    # Action Handlers

    def handle_send_clicked(self) -> None:
        if self.request_in_progress:
            return

        raw_message      = self.message_textbox.text()
        resolved_message = sanitize_report_text(str(raw_message).strip()) if raw_message else "No description provided"

        self.begin_transmission_state()
        self.dispatch_network_request(resolved_message)

    def dispatch_network_request(self, message_content: str) -> None:
        contact_value    = self.contact_textbox.text()
        resolved_contact = str(contact_value).strip() if contact_value else ""
        rating_value     = f"{self.star_rating_widget.value()} / 5"

        path = Utils.get_resource_path("version")

        with open(path, "r", encoding = "utf-8") as version_file:
            application_version = version_file.read().strip()

        system_platform = f"{platform.system()} {platform.release()} ({platform.machine()}). Cassette Version: {application_version}"
        contact_line    = "*Contact:* Anonymous"

        if resolved_contact:
            contact_platform = self.contact_platform_selector.current_text()
            contact_line     = f"*Contact ({contact_platform}):* {resolved_contact}"

        text = f"""
*System Info:* `{system_platform}`
*Rating:* {rating_value}
{contact_line}

```{message_content}```
"""

        self.start_report_worker({"text": text})

    # State Hooks

    def on_transmission_succeeded(self) -> None:
        Constants.current_settings.set_value(
            "_feedback_rating",
            int(self.star_rating_widget.value())
        )