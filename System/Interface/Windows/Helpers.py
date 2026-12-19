from __future__ import annotations

import re

from PyQt6.QtCore import QTimer
from PyQt6.QtGui  import QDragEnterEvent

from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout
)

from System.Common import (
    Utils,
    Styles
)

from System.Services import (
    Player,
    Workers
)

from System.Interface           import Widgets
from System.Interface.Animation import LoomEngine

# Helpers

def build_column(title: str, widgets: list[QWidget]) -> QVBoxLayout:
    column = QVBoxLayout()
    column.addWidget(Widgets.DescriptionLabel(title))

    for widget in widgets:
        column.addWidget(widget)

    column.addStretch()

    return column

def make_time_textbox(max_number: int = 3599) -> Widgets.Textbox:
    textbox = Widgets.Textbox(
        ":time",
        min_number = 0,
        max_number = max_number,
        max_length = 5
    )
    textbox.setStyleSheet(Styles.Controls.FloatingTextBox)
    textbox.setFixedHeight(32)
    textbox.setFixedWidth(56)

    return textbox

def make_fade_textbox(placeholder: str) -> Widgets.Textbox:
    textbox = Widgets.Textbox(
        "number",
        0,
        5000,
        placeholder = placeholder
    )
    textbox.setStyleSheet(Styles.Controls.FloatingTextBox)
    textbox.setFixedHeight(32)
    textbox.setFont(Utils.NType(10))

    return textbox

# Report Transmission Mixin

REPORT_REDACTIONS = (
    (re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE), "[REDACTED EMAIL]"),
    (re.compile(r"(?i)([A-Z]:[\\/](?:Users|Documents and Settings)[\\/])[^\\/\s]+"), r"\1[USER]"),
    (re.compile(r"(?<![\w/])(/(?:home|Users)/)[^/\s:]+"), r"\1[USER]"),
    (re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])"), "[REDACTED IP]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)(\s*[:=]\s*)([^\s,;\"']+)"), r"\1\2[REDACTED]"),
)

REPORT_PHONE_PATTERN = re.compile(r"(?<!\w)\+?\d[\d ().-]{7,}\d(?!\w)")

def sanitize_report_text(value: object) -> str:
    sanitized_text = str(value)

    for pattern, replacement in REPORT_REDACTIONS:
        sanitized_text = pattern.sub(replacement, sanitized_text)

    return REPORT_PHONE_PATTERN.sub(redact_report_phone, sanitized_text)

def redact_report_phone(match: re.Match[str]) -> str:
    if sum(character.isdigit() for character in match.group()) < 9:
        return match.group()

    return "[REDACTED PHONE]"

class ReportTransmissionMixin:
    REPORT_ENDPOINT_URL = "https://cassette-feedback.chips-furs.workers.dev"

    def init_report_transmission(self) -> None:
        self.endpoint_url        = self.REPORT_ENDPOINT_URL
        self.request_in_progress = False
        self.network_worker      = None
        self.transmit_sound      = None
        self.sound_speed_handle  = None

    # Audio Animations

    def setup_audio_animations(self) -> None:
        self.sound_speed_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "transmit_sound_speed",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.handle_transmit_sound_speed_changed
        )

    def initialize_pulse_idle_state(self) -> None:
        self.pulse_status_widget.flatten_handle.set_base(0.0)
        self.pulse_status_widget.set_amplitude(14.0)

    def handle_transmit_sound_speed_changed(self, speed_value: float) -> None:
        if self.transmit_sound is None:
            return

        self.transmit_sound.set_speed(speed_value)

    def stop_transmission_sound(self, duration_ms: int = 380) -> None:
        if self.transmit_sound is None:
            return

        self.sound_speed_handle.set_target(
            value           = 0.2,
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        QTimer.singleShot(duration_ms, self.cleanup_transmit_sound)

    def cleanup_transmit_sound(self) -> None:
        if self.transmit_sound is None:
            return

        self.transmit_sound.stop()
        self.transmit_sound = None

    # Action and Network Dispatching

    def handle_cancel_clicked(self) -> None:
        if self.request_in_progress:
            return

        self.cleanup_transmit_sound()
        self.reject()

    def start_report_worker(self, payload_dictionary: dict) -> None:
        self.network_worker = Workers.NetworkReportWorker(
            endpoint_url       = self.endpoint_url,
            payload_dictionary = payload_dictionary,
            parent             = self
        )

        self.network_worker.request_succeeded.connect(self.handle_request_success)
        self.network_worker.request_failed.connect(self.handle_request_failure)
        self.network_worker.start()

    # State Transitions

    def begin_transmission_state(self) -> None:
        self.request_in_progress = True

        self.button_row_layout.disable_buttons()

        loading_ratio       = 0.4
        initial_sound_speed = 0.0
        target_sound_speed  = 1.0

        self.pulse_status_widget.transition_to_white(duration_ms = 200)
        self.pulse_status_widget.unflatten(duration_ms = 450)
        self.pulse_status_widget.transition_to_sine(duration_ms = 500)
        self.pulse_status_widget.set_loading_speed_ratio(loading_ratio, duration_ms = 500)

        self.transmit_sound = Player.ui_player.play_sound(
            name  = "Alerts/Transmit/Loop",
            loop  = True,
            speed = initial_sound_speed
        )

        self.sound_speed_handle.set_base(initial_sound_speed)
        self.sound_speed_handle.set_target(
            value           = target_sound_speed,
            duration_ms     = 750,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def on_transmission_succeeded(self) -> None:
        pass

    def handle_request_success(self) -> None:
        self.request_in_progress = False
        self.on_transmission_succeeded()

        self.pulse_status_widget.flatten(duration_ms = 400)
        self.stop_transmission_sound(duration_ms = 350)

        QTimer.singleShot(750, self.accept)

    def handle_request_failure(self, failure_reason: str) -> None:
        self.request_in_progress = False

        self.button_row_layout.enable_buttons()

        self.pulse_status_widget.transition_to_red(duration_ms = 250)
        self.pulse_status_widget.set_mode(Widgets.WaveMode.PULSE)
        self.pulse_status_widget.transition_to_pulse()

        self.stop_transmission_sound(duration_ms = 260)

        self.start_shake()
        QTimer.singleShot(260, self.stop_shake)

        Player.ui_player.play_sound("Alerts/Transmit/Fail")

    def really_close(self) -> None:
        self.cleanup_transmit_sound()
        super().really_close()

# Drag and Drop Feedback Mixins

class DropFeedbackMixin:
    def init_drop_feedback(self) -> None:
        self.drag_loop_sound = None

    def begin_drag_feedback(self, drop_speed: float = 1.03) -> None:
        Player.ui_player.play_sound(
            name        = "Controls/DragDrop/Drop",
            speed       = drop_speed,
            setting_key = "drag_drop_sounds"
        )

        if not self.drag_loop_sound:
            self.drag_loop_sound = Player.ui_player.play_sound(
                name        = "Controls/DragDrop/Loop",
                loop        = True,
                setting_key = "drag_drop_sounds"
            )

    def stop_drag_loop_sound(self) -> None:
        if not self.drag_loop_sound:
            return

        self.drag_loop_sound.stop()
        self.drag_loop_sound = None

    def end_drag_feedback(
            self,
            drop_speed: float = 0.94,
            play_drop:  bool  = True
        ) -> None:

        if play_drop:
            Player.ui_player.play_sound(
                name        = "Controls/DragDrop/Drop",
                speed       = drop_speed,
                setting_key = "drag_drop_sounds"
            )

        self.stop_drag_loop_sound()

class FloatingWindowDropMixin(DropFeedbackMixin):
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.begin_drag_feedback(drop_speed = 1.03)
        self.move_start_animation()
        self.start_shake()

        event.acceptProposedAction()

    def dragLeaveEvent(self, event: object) -> None:
        self.end_drag_feedback(drop_speed = 0.94, play_drop = True)
        self.move_end_animation()
        self.stop_shake()

    def finish_drop_feedback(self) -> None:
        self.end_drag_feedback(drop_speed = 0.94, play_drop = True)
        self.move_end_animation()
        self.stop_shake()