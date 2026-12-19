from __future__ import annotations

from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout
)

from System.Common    import Constants
from System.Services  import Player
from System.Interface import Widgets

from System.Interface.Windows import BPMEditorBase

# Audio Setup Layout

class AudioSetupDialog(BPMEditorBase):
    def __init__(
            self,
            audio_path: str,
            parent:     QWidget | None = None
        ) -> None:

        self.audio_path     = audio_path
        self.filename       = audio_path.split("/")[-1]
        self.saved_settings = {}

        super().__init__(
            "Audio",
            parent                     = parent,
            max_tilt_angle             = 14,
            enable_audioplayer_effects = False
        )

        self.title_label.setText(self.filename)
        self.setup_audio_layout()
        self.run_loading_pipeline(audio_path)
        self.adjustSize()

    def setup_audio_layout(self) -> None:
        self.setup_trim_section()
        self.setup_bpm_section()
        self.setup_action_buttons("Ok", "Cancel")

        self.ok_button.setMaximumWidth(56)
        self.cancel_button.setMaximumWidth(80)

        self.model_selector = Widgets.Selector(list(Constants.NUMBER_TO_CODE.keys()))
        self.model_selector.setMinimumWidth(240)

        settings_layout = QHBoxLayout()
        settings_layout.setSpacing(12)
        settings_layout.addWidget(self.bpm_input)
        settings_layout.addWidget(self.model_selector)
        settings_layout.addStretch()
        settings_layout.addWidget(self.cancel_button)
        settings_layout.addWidget(self.ok_button)

        Player.bpm_informer.beat_16.connect(self.update_title_beat)
        Player.bpm_informer.beat_4.connect(self.pulse_title_on_beat)

        self.content_layout.addWidget(self.trim_widget)
        self.content_layout.addLayout(self.build_playback_row())
        self.content_layout.addLayout(settings_layout)

    # Playback

    def toggle_playback(self) -> None:
        if self.is_closing or self.is_cleaning_up:
            return

        if self.player.is_playing:
            self.title_label.setText(self.filename)
            self.stop_playback()
            self.trim_widget.set_playback_position(self.trim_widget.start_time_sec, animate = True)

            return

        self.play_selection()

    def stop_playback(self) -> None:
        super().stop_playback()
        self.title_label.setText(self.filename)

    def update_title_beat(self) -> None:
        if not self.player.is_playing:
            self.title_label.setText(self.filename)
            return

        current_position_seconds = self.player.get_position() / 1000
        self.title_label.setText(f"{current_position_seconds:.3f}")

        interval_ms = Player.bpm_informer.get_interval(16)

        self.pulse_title(
            peak_scale     = 1.25,
            duration_ms    = interval_ms,
            enable_haptics = False
        )

    def pulse_title_on_beat(self) -> None:
        if not self.player.is_playing:
            return

        audio_level = self.player.get_current_audio_level()

        if audio_level < 0.08:
            return

        interval_ms = Player.bpm_informer.get_interval(4)

        self.pulse_title(
            peak_scale     = 1.4 + self.squish(audio_level),
            duration_ms    = interval_ms,
            enable_haptics = False
        )

    def really_close(self) -> None:
        Player.bpm_informer.beat_16.disconnect(self.update_title_beat)
        Player.bpm_informer.beat_4.disconnect(self.pulse_title_on_beat)
        super().really_close()

    def accept_callback(self) -> None:
        if not self.validate_trim():
            self.ok_button.start_glitch()
            return

        self.saved_settings = self.get_settings()
        self.cleanup_audio()

        super().on_ok()

    def get_settings(self) -> dict:
        return {
            "audio": {**self.get_trim_settings(), **self.get_bpm_settings()},
            "model": Constants.NUMBER_TO_CODE[self.model_selector.current_text()]
        }