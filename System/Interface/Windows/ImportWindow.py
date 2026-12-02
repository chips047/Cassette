from __future__ import annotations

import os
import random
import mimetypes

from PyQt6.QtGui import QDropEvent

from PyQt6.QtWidgets import (
    QWidget,
    QFileDialog,
    QHBoxLayout,
    QSizePolicy
)

from System.Services import (
    Player,
    Encoder
)

from System.Interface import Widgets

from System.Interface.Animation import LoomEngine

from System.Interface.Windows import (
    ErrorWindow,
    BPMEditorBase
)

from System.Interface.Windows.DialogWindow import DialogWindow

from System.Interface.Windows.Helpers import FloatingWindowDropMixin

AUDIO_FILE_EXTENSIONS: tuple[str, ...] = (
    ".wav",
    ".mp3",
    ".ogg",
    ".flac",
    ".opus",
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".webm"
)

SAVE_FILE_EXTENSIONS: tuple[str, ...] = (
    ".json",
    ".txt"
)

# Import Warning

class ImportWarningDialog(DialogWindow):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("*/Before you import it.../*", parent = parent)

        self.description_label = Widgets.DescriptionLabel(
            "Please don't publish ringtones under your own name, and never port them "
            "without the author's permission. Respect each other's work.\n\n"
            "If you do not follow these rules:\n"
            "- Your TV will eat you.\n"
            "- Your property will be eaten by Chips.\n"
            "- You will be sent to the Backrooms.\n"
            "- Boppity bippity, your breathing is now a conscious activity.",
            600
        )
        self.content_layout.insertWidget(1, self.description_label)
        self.adjustSize()

# Import Window Layout

class ImportWindow(FloatingWindowDropMixin, BPMEditorBase):
    import_warning_shown = False

    @classmethod
    def confirm_import_rules(cls, parent: QWidget | None = None) -> bool:
        if cls.import_warning_shown:
            return True

        if not ImportWarningDialog(parent).exec():
            return False

        cls.import_warning_shown = True
        return True

    def __init__(
            self,
            audio_path: str     | None = None,
            parent:     QWidget | None = None
        ) -> None:

        self.audio_path               = None
        self.save_path                = None
        self.cached_wav_path          = None
        self.is_glyph_ogg             = False
        self.is_audio_loaded          = False
        self.save_button_target_width = 240

        self.prepare_thread = None
        self.load_thread    = None

        self.init_drop_feedback()

        super().__init__(
            "Import",
            parent                     = parent,
            max_tilt_angle             = 14,
            enable_audioplayer_effects = False
        )

        self.setAcceptDrops(True)

        self.setup_import_ui()
        self.setup_button_animations()

        if audio_path:
            self.apply_initial_audio(audio_path)

        self.adjustSize()

    # Setup

    def setup_import_ui(self) -> None:
        self.setup_trim_section()
        self.setup_bpm_section()
        self.setup_action_buttons("Import!", "Later, gator")

        self.audio_path_button = Widgets.ButtonWithOutlineSlim("Audiofile")
        self.save_path_button  = Widgets.ButtonWithOutlineSlim("Savefile")

        for button in [self.audio_path_button, self.save_path_button]:
            button.setMinimumWidth(240)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.block_glitch_sound()

        self.path_row = QHBoxLayout()
        self.path_row.setSpacing(8)
        self.path_row.addWidget(self.audio_path_button)
        self.path_row.addWidget(self.save_path_button)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)
        bottom_row.addWidget(self.bpm_input)
        bottom_row.addStretch()
        bottom_row.addWidget(self.cancel_button)
        bottom_row.addWidget(self.ok_button)

        playback_row = self.build_playback_row()

        self.audio_path_button.pressed.connect(self.ask_for_audio)
        self.save_path_button.pressed.connect(self.ask_for_savefile)

        self.content_layout.addWidget(self.trim_widget)
        self.content_layout.addLayout(self.path_row)
        self.content_layout.addLayout(playback_row)
        self.content_layout.addLayout(bottom_row)

    def setup_button_animations(self) -> None:
        self.save_button_ratio_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "save_button_ratio",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_save_button_ratio_changed
        )

    # Button Layout Animation

    def on_save_button_ratio_changed(self, ratio: float) -> None:
        clamped_ratio = max(0.0, min(1.0, float(ratio)))
        target_width  = int(round(self.save_button_target_width * clamped_ratio))

        self.save_path_button.setFixedWidth(target_width)
        self.save_path_button.set_paint_opacity(clamped_ratio)
        self.path_row.setSpacing(int(round(8.0 * clamped_ratio)))

        if target_width <= 1 and clamped_ratio <= 0.01:
            self.save_path_button.setVisible(False)
            return

        if not self.save_path_button.isVisible():
            self.save_path_button.setVisible(True)

    def on_save_button_collapsed(self) -> None:
        if not self.is_glyph_ogg:
            return

        self.save_path_button.setFixedWidth(0)
        self.save_path_button.set_paint_opacity(0.0)
        self.path_row.setSpacing(0)
        self.save_path_button.setVisible(False)

    def on_save_button_expanded(self) -> None:
        if self.is_glyph_ogg:
            return

        self.save_path_button.setMinimumWidth(240)
        self.save_path_button.setMaximumWidth(16777215)
        self.save_path_button.set_paint_opacity(1.0)
        self.path_row.setSpacing(8)
        self.save_path_button.setVisible(True)

    def set_glyph_ogg_mode(self, enabled: bool) -> None:
        if enabled == self.is_glyph_ogg:
            return

        self.is_glyph_ogg = enabled

        if enabled:
            if self.save_path_button.isVisible() and self.save_path_button.width() >= 200:
                self.save_button_target_width = self.save_path_button.width()

            elif self.audio_path_button.width() > 480:
                self.save_button_target_width = max(240, (self.audio_path_button.width() - 8) // 2)

            self.save_path_button.setMinimumWidth(0)
            self.save_button_ratio_handle.play_curve(
                keyframes       = [(0.0, float(self.save_button_ratio_handle.value)), (1.0, 0.0)],
                duration_ms     = 380,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = self.on_save_button_collapsed
            )
            return

        if self.audio_path_button.width() > 480:
            self.save_button_target_width = max(240, (self.audio_path_button.width() - 8) // 2)

        self.save_path_button.setMinimumWidth(0)
        self.save_path_button.setVisible(True)
        self.save_button_ratio_handle.play_curve(
            keyframes       = [(0.0, float(self.save_button_ratio_handle.value)), (1.0, 1.0)],
            duration_ms     = 650,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_save_button_expanded
        )

    # File Selection

    def apply_initial_audio(self, file_path: str) -> None:
        self.audio_path      = file_path
        self.is_audio_loaded = False

        self.audio_path_button.setText(os.path.basename(file_path))

        if Encoder.is_glyph_ogg(file_path):
            self.is_glyph_ogg = True
            self.save_button_ratio_handle.set_base(0.0)
            self.save_path_button.setMinimumWidth(0)
            self.save_path_button.setFixedWidth(0)
            self.save_path_button.set_paint_opacity(0.0)
            self.path_row.setSpacing(0)
            self.save_path_button.setVisible(False)

        self.run_loading_pipeline(file_path)
        self.refresh_import_button()

    def ask_for_file(
            self,
            types:     list[str],
            type_name: str
        ) -> str | None:

        options   = QFileDialog.Option.ReadOnly
        file_path = None

        dialog = QFileDialog(
            self,
            "Open Audio File",
            "",
            f"{type_name} ({' '.join(types)});;All Files (*)"
        )

        dialog.setOptions(options)

        if dialog.exec() == QFileDialog.DialogCode.Accepted:
            file_path = dialog.selectedFiles()[0]

        return file_path

    def handle_audio_selected(self, file_path: str) -> None:
        self.audio_path      = file_path
        self.is_audio_loaded = False

        self.audio_path_button.setText(os.path.basename(file_path))
        self.set_glyph_ogg_mode(Encoder.is_glyph_ogg(file_path))
        self.run_loading_pipeline(file_path)
        self.refresh_import_button()

    def ask_for_audio(self) -> None:
        file_path = self.ask_for_file(
            [
                "*.wav", "*.mp3", "*.ogg",
                "*.flac", "*.opus", "*.mp4",
                "*.mkv", "*.mov"
            ],
            "Audiofile"
        )

        if not file_path:
            return

        self.handle_audio_selected(file_path)

    def ask_for_savefile(self) -> None:
        file_path = self.ask_for_file(
            ["*.json", "*.txt"],
            "BNGC Save File or Labels File"
        )

        if not file_path:
            return

        self.save_path = file_path
        self.save_path_button.setText(os.path.basename(file_path))

        self.refresh_import_button()

    # Pipeline Callbacks

    def on_loading_started(self) -> None:
        self.is_audio_loaded = False
        self.refresh_import_button()
        super().on_loading_started()

    def on_loading_failed(self, message: str) -> None:
        self.is_audio_loaded = False
        self.refresh_import_button()
        super().on_loading_failed(message)

    def on_audio_ready(self) -> None:
        self.is_audio_loaded = True
        self.refresh_import_button()

    def refresh_import_button(self) -> None:
        self.ok_button.setEnabled(
            self.is_audio_loaded and
            self.audio_path is not None and
            (self.is_glyph_ogg or self.save_path is not None)
        )

    # Events

    def dropEvent(self, event: QDropEvent) -> None:
        self.finish_drop_feedback()

        found_valid_file = False

        for url in event.mimeData().urls():
            file_path  = url.toLocalFile()
            lower_path = file_path.lower()
            mime_type  = mimetypes.guess_type(file_path)[0] or ""

            is_audio_video = (
                "audio" in mime_type or
                "video" in mime_type or
                mime_type == "application/ogg" or
                lower_path.endswith(AUDIO_FILE_EXTENSIONS)
            )
            is_save_file   = (
                mime_type in ("text/plain", "application/json") or
                lower_path.endswith(SAVE_FILE_EXTENSIONS)
            )

            if is_audio_video:
                self.handle_audio_selected(file_path)
                found_valid_file = True

            elif is_save_file:
                self.save_path = file_path
                self.save_path_button.setText(os.path.basename(file_path))

                self.refresh_import_button()
                found_valid_file = True

        if not found_valid_file:
            Player.ui_player.play_sound("Alerts/Errors/MegaCritical")
            self.title_label.setText(
                random.choice(
                    [
                        "Uhhm, no.",
                        "Huh?",
                        "How do I read that?",
                        "That's not music or video.",
                        "I only eat audio and video files.",
                        "Nice try, but no.",
                        "Wrong tape.",
                        "Unsupported format.",
                        "Maybe try a .wav or .mp4?"
                    ]
                )
            )

        else:
            self.title_label.setText("Import")
            event.acceptProposedAction()

        self.refresh_import_button()

    # Import Execution

    def accept_callback(self) -> None:
        if not self.validate_trim():
            self.ok_button.start_glitch()

            return

        start_ms = int(round(self.trim_widget.start_time_sec * 1000.0))
        end_ms   = int(round(self.trim_widget.end_time_sec   * 1000.0))

        try:
            if self.is_glyph_ogg:
                model, glyphs = Encoder.ogg_to_glyphs(
                    self.audio_path,
                    start_ms,
                    end_ms
                )

            else:
                model, glyphs = Encoder.convert_to_glyphs(
                    self.save_path,
                    start_ms,
                    end_ms
                )

        except Encoder.ZeroGlyphsError:
            ErrorWindow("No glyphs?", "The save file doesn't contain any valid glyphs. File may be corrupted.").exec()

            return

        except Encoder.LabelsNoModelError:
            ErrorWindow("Woops.", "Unable to determine the model from the save file. File may be corrupted.").exec()

            return

        except Encoder.UnknownFileFormatError:
            ErrorWindow("Woops.", "Unknown file format. Make sure you are importing a valid save file.").exec()

            return

        bpm_settings = self.get_bpm_settings()

        self.saved_settings = {
            "model": model,
            "audio": {
                "bpm":           bpm_settings["bpm"],
                "beats":         bpm_settings["beats"],
                "start_ms":      start_ms,
                "end_ms":        end_ms,
                "fade_in":       self.fade_in_textbox.text(),
                "fade_out":      self.fade_out_textbox.text(),
                "fade_in_type":  self.fade_in_selector.current_text().lower(),
                "fade_out_type": self.fade_out_selector.current_text().lower()
            },
            "glyphs": glyphs
        }

        self.cleanup_audio()
        super().on_ok()

    def really_close(self) -> None:
        self.stop_drag_loop_sound()
        super().really_close()