from __future__ import annotations

import re
import time
import random
import string
import webbrowser

from PyQt6.QtGui import (
    QColor,
    QPalette,
    QMoveEvent,
    QFocusEvent,
    QFontMetrics,
    QKeySequence
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QPoint,
    QTimer,
    QObject,
    pyqtSignal
)

from PyQt6.QtWidgets import (
    QLineEdit,
    QApplication
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Interface.Timing import Timer
from System.Services         import Player

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from System.Interface.Animation.WindowAnimator import WindowAnimator

# Textbox

class Textbox(Lifecycle.LoomAnimationMixin, QLineEdit):
    safeTextChanged = pyqtSignal(str)
    glitchStarted   = pyqtSignal()

    def __init__(
            self,
            input_type:   str,
            min_number:   int        = 0,
            max_number:   int | None = None,
            max_length:   int | None = None,
            default_text: str | None = None,
            placeholder:  str | None = None
        ) -> None:

        super().__init__()

        self.input_type          = input_type
        self.min_number          = min_number
        self.max_number          = max_number if max_number is not None else (3599 if input_type == ":time" else 0)
        self.max_length          = max_length
        self.default_text        = default_text
        self.is_default_text_set = False
        self.animating           = False
        self.is_key_pressed      = False
        self.arrow_pressed       = False
        self.arrow_direction     = 0
        self.glitch_blocked      = False
        self.is_glitching        = False
        self.is_wiggling         = False

        self.layout_position     = QPoint()
        self.current_offset      = QPoint()

        if placeholder:
            self.setPlaceholderText(placeholder)

        self.selection_base_color = QColor(Styles.Colors.NothingAccent)
        self.selection_peak_color = QColor(255, 80, 90)
        self.selection_text_color = QColor(255, 255, 255)

        self.setFont(Utils.NType(11))
        self.setMinimumHeight(Styles.Metrics.ElementHeight)
        self.setStyleSheet(Styles.Controls.FloatingTextBox)
        self.apply_selection_color(self.selection_base_color)
        self.setAcceptDrops(False)

        self.textChanged.connect(self.schedule_input_animation)
        self.textChanged.connect(self.safe_emit)
        self.selectionChanged.connect(self.on_selection_changed)

        Player.bpm_informer.beat_4.connect(self.on_bpm_beat)
        self.destroyed_bpm_connection = self.destroyed.connect(self.cleanup_bpm_connection)

        self.setup_animations()

        self.original_text = super().text()

    # Setup

    @staticmethod
    def textbox_animation_dosage() -> int:
        return Constants.current_settings.get("textbox_animations", 10)

    def setup_animations(self) -> None:
        self.position_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "position",
            base_value = QPoint(0, 0),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_position_changed
        )

        self.glitch_text_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "glitch_text",
            base_value = "",
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_glitch_text_changed
        )

        self.selection_color_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "selection_color",
            base_value = self.selection_base_color,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_selection_color_changed
        )

    # Screen Helpers

    def calculate_screen_pan(self, global_position: QPoint) -> float:
        screen = self.screen()

        if not screen:
            screen = QApplication.screenAt(global_position) or QApplication.primaryScreen()

        if not screen:
            return 0.0

        screen_rectangle = screen.geometry()

        if screen_rectangle.width() <= 0:
            return 0.0

        relative_x = (global_position.x() - screen_rectangle.x()) / screen_rectangle.width()
        pan        = relative_x * 2.0 - 1.0

        return max(-1.0, min(1.0, pan))

    def get_cursor_global_position(self) -> QPoint:
        cursor_center = self.cursorRect().center()
        return self.mapToGlobal(cursor_center)

    # Event Handlers

    def showEvent(self, event: QEvent) -> None:
        super().showEvent(event)

        if self.layout_position.isNull() and not self.pos().isNull():
            self.layout_position = self.pos()

        if not self.is_default_text_set and self.default_text is not None:
            self.blockSignals(True)
            self.setText(self.default_text)
            self.blockSignals(False)
            self.is_default_text_set = True

    def moveEvent(self, event: QMoveEvent) -> None:
        super().moveEvent(event)

        if self.current_offset.isNull():
            self.layout_position = event.pos()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        if self.input_type == ":time":
            self.normalize_time_display()

        self.selection_color_handle.stop(tag = "selection_pulse")
        self.apply_selection_color(self.selection_base_color)

        super().focusOutEvent(event)

    def on_position_changed(self, offset: QPoint) -> None:
        self.current_offset = offset

        if self.layout_position.isNull():
            return

        self.move(self.layout_position + offset)

    def on_glitch_text_changed(self, text: str) -> None:
        super().setText(text)

    def on_selection_color_changed(self, color: QColor) -> None:
        self.apply_selection_color(color)

    def apply_selection_color(self, color: QColor) -> None:
        palette = self.palette()

        palette.setColor(QPalette.ColorRole.Highlight, color)
        palette.setColor(QPalette.ColorRole.HighlightedText, self.selection_text_color)

        self.setPalette(palette)

    def cleanup_bpm_connection(self) -> None:
        if self.destroyed_bpm_connection is not None:
            connection                    = self.destroyed_bpm_connection
            self.destroyed_bpm_connection = None
            QObject.disconnect(connection)

        try:
            Player.bpm_informer.beat_4.disconnect(self.on_bpm_beat)

        except (TypeError, RuntimeError):
            pass

    def trigger_selection_pulse(self) -> None:
        dosage = self.textbox_animation_dosage()

        if dosage <= 0:
            return

        interval_ms = Player.bpm_informer.get_interval(4)

        if dosage >= 15:
            peak_color = QColor(255, 105, 115)

        elif dosage >= 10:
            peak_color = self.selection_peak_color

        else:
            peak_color = self.selection_base_color.lighter(120)

        self.selection_color_handle.play_curve(
            keyframes                  = [
                (0.0, peak_color),
                (1.0, self.selection_base_color)
            ],
            duration_ms                = max(1, interval_ms),
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            tag                        = "selection_pulse"
        )

    def on_selection_changed(self) -> None:
        if not self.hasSelectedText():
            self.selection_color_handle.stop(tag = "selection_pulse")
            self.apply_selection_color(self.selection_base_color)
            return

        if not Constants.current_settings.get("bpm_animations", True):
            return

        if not Player.player.is_playing and not Player.bpm_informer.timer.isActive():
            return

        self.trigger_selection_pulse()

    def on_bpm_beat(self) -> None:
        if not self.isVisible():
            return

        if not Constants.current_settings.get("bpm_animations", True):
            return

        if not self.hasSelectedText():
            return

        if not Player.player.is_playing and not Player.bpm_informer.timer.isActive():
            return

        self.trigger_selection_pulse()

    def keyPressEvent(self, event: QEvent) -> None:
        key           = event.key()
        current_text  = super().text()
        new_character = event.text()

        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.input_type == ":time":
                self.normalize_time_display()

            super().keyPressEvent(event)

            return

        if event.matches(QKeySequence.StandardKey.Paste):
            self.start_glitch(sound = True)
            event.ignore()

            return

        if self.handle_arrow_keys(key, current_text):
            super().keyPressEvent(event)

            return

        control_keys = {
            Qt.Key.Key_End,
            Qt.Key.Key_Home,
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Shift,
            Qt.Key.Key_Delete,
            Qt.Key.Key_Backspace
        }

        if key in control_keys:
            super().keyPressEvent(event)

        elif new_character:
            if not self.validate_and_insert_character(current_text, new_character, event):
                return

        else:
            super().keyPressEvent(event)

            return

        if not (key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Enter) or self.is_key_pressed):
            self.start_shake_animation()

    def handle_arrow_keys(
            self,
            key:          int,
            current_text: str
        ) -> bool:

        is_arrow    = key in (Qt.Key.Key_Left, Qt.Key.Key_Right)
        dosage      = self.textbox_animation_dosage()
        can_animate = dosage >= 10 and not self.arrow_pressed and current_text

        if is_arrow and can_animate:
            direction       = -1 if key == Qt.Key.Key_Left else 1
            position        = self.cursorPosition() + direction
            tone            = 0.85 + (position / len(current_text)) * 0.4
            cursor_position = self.get_cursor_global_position()

            Player.ui_player.play_sound(
                name        = "Controls/Textbox/CursorMove",
                speed       = tone,
                setting_key = "textbox_sounds",
                pan         = self.calculate_screen_pan(cursor_position)
            )

            offset_px            = 11 if dosage >= 15 else 6
            self.arrow_pressed   = True
            self.arrow_direction = direction
            self.animate_arrow_hold(offset_px * direction)

        return is_arrow

    def validate_and_insert_character(
            self,
            current_text:  str,
            new_character: str,
            event:         QEvent
        ) -> bool:

        selection_start  = self.selectionStart()
        insert_at        = selection_start if selection_start != -1 else self.cursorPosition()
        selection_length = len(self.selectedText()) if selection_start != -1 else 0

        new_text = current_text[:insert_at] + new_character + current_text[insert_at + selection_length :]

        if not self.validate_new_text(new_text, new_character):
            self.start_glitch(sound = True)
            self.glitch_blocked = True

            return False

        super().keyPressEvent(event)

        return True

    def start_shake_animation(self) -> None:
        self.is_key_pressed = True
        dosage              = self.textbox_animation_dosage()

        if dosage < 10:
            return

        self.animate_to_random_position(dosage)

    def keyReleaseEvent(self, event: QEvent) -> None:
        super().keyReleaseEvent(event)

        if not event.isAutoRepeat():
            self.glitch_blocked = False

        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.arrow_pressed:
            self.arrow_pressed   = False
            self.arrow_direction = 0
            self.animate_return_from_arrow()

        self.is_key_pressed = False
        dosage              = self.textbox_animation_dosage()

        if dosage >= 10 and not self.is_glitching:
            easing      = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_quad
            duration_ms = 340 if dosage >= 15 else 250

            self.position_handle.set_target(
                value                      = QPoint(0, 0),
                duration_ms                = duration_ms,
                easing_function            = easing,
                multiply_duration_by_speed = False
            )

    # Value Parsing and Formatting

    def raw_text(self) -> str:
        return super().text()

    def text(self) -> str | int | None:
        if self.animating:
            return None

        raw_text = super().text()

        if not raw_text and raw_text != "0":
            return None

        if self.input_type == ":time":
            return self.parse_time_to_seconds(raw_text)

        if self.input_type == "number":
            try:
                return int(raw_text)

            except ValueError:
                return None

        return raw_text

    def setText(self, text: str | int | float) -> None:
        if self.input_type == ":time":
            parsed_seconds = self.parse_time_to_seconds(text)
            formatted_text = self.seconds_to_time_text(parsed_seconds)
            super().setText(formatted_text)

            return

        super().setText(str(text))

    def parse_time_to_seconds(self, text: str | int | float | None) -> int | None:
        if text is None:
            return None

        if isinstance(text, (int, float)):
            return max(0, int(round(text)))

        text_string = str(text).strip()

        if not text_string:
            return 0

        try:
            if ":" not in text_string:
                return max(0, int(text_string))

            parts = text_string.split(":")

            if len(parts) != 2:
                return None

            minutes_string, seconds_string = parts

            minutes = int(minutes_string) if minutes_string else 0
            seconds = int(seconds_string) if seconds_string else 0

            if seconds < 0 or seconds >= 60:
                return None

            if minutes < 0:
                return None

            return minutes * 60 + seconds

        except (ValueError, TypeError):
            return None

    def seconds_to_time_text(self, seconds: int | float | None) -> str:
        if seconds is None:
            return "0:00"

        total_seconds     = max(0, int(round(seconds)))
        minutes           = total_seconds // 60
        remaining_seconds = total_seconds % 60

        return f"{minutes}:{remaining_seconds:02}"

    def normalize_time_display(self) -> None:
        raw_text = super().text().strip()

        if not raw_text:
            return

        seconds = self.parse_time_to_seconds(raw_text)

        if seconds is None:
            return

        if self.max_number is not None and self.max_number > 0:
            seconds = min(self.max_number, seconds)

        if self.min_number is not None and self.min_number > 0:
            seconds = max(self.min_number, seconds)

        formatted_text = self.seconds_to_time_text(seconds)

        if super().text() != formatted_text:
            self.blockSignals(True)
            super().setText(formatted_text)
            self.blockSignals(False)
            self.safeTextChanged.emit(formatted_text)

    # Validation

    def safe_emit(self, text: str) -> None:
        if self.animating:
            return

        self.safeTextChanged.emit(text)

    def is_not_valid(self) -> bool:
        raw_text = super().text().strip()

        if not raw_text:
            return True

        if self.input_type == ":time":
            seconds = self.parse_time_to_seconds(raw_text)

            if seconds is None:
                return True

            if self.min_number and seconds < self.min_number:
                return True

            if self.max_number and self.max_number > 0 and seconds > self.max_number:
                return True

            return False

        if self.input_type == "number":
            try:
                number = int(raw_text)

                return not (self.min_number <= number <= self.max_number)

            except ValueError:
                return True

        return False

    def validate_new_text(
            self,
            new_text:      str,
            new_character: str
        ) -> bool:

        if self.input_type == "number":
            return self.validate_number(new_text)

        if self.input_type == "text":
            return self.validate_text(new_text)

        if self.input_type == ":time":
            return self.validate_time(new_text, new_character)

        return True

    def validate_number(self, new_text: str) -> bool:
        if not new_text.isdigit():
            return False

        if len(new_text) > 1 and new_text.startswith("0"):
            return False

        try:
            number = int(new_text)

        except ValueError:
            return False

        return self.min_number <= number <= self.max_number

    def validate_text(self, new_text: str) -> bool:
        return bool(self.max_length) and len(new_text) <= self.max_length

    def validate_time(
            self,
            new_text:      str,
            new_character: str
        ) -> bool:

        if not all(character.isdigit() or character == ":" for character in new_character):
            return False

        if new_text.count(":") > 1:
            return False

        if self.max_length and len(new_text) > self.max_length:
            return False

        if not new_text or new_text == ":":
            return True

        parts = new_text.split(":")

        if len(parts) == 2:
            seconds_part = parts[1]

            if len(seconds_part) > 2:
                return False

            if len(seconds_part) == 2 and seconds_part.isdigit() and int(seconds_part) >= 60:
                return False

        parsed = self.parse_time_to_seconds(new_text)

        if parsed is None:
            return False

        if self.max_number is not None and self.max_number > 0:
            return parsed <= self.max_number

        return True

    def calculate_input_tone(self) -> float:
        if not self.max_length or self.max_length <= 10:
            return 1.0

        current_length = len(self.raw_text())
        threshold      = self.max_length * 0.8

        if current_length <= threshold:
            return 1.0

        progress = min(1.0, (current_length - threshold) / (self.max_length - threshold))

        return 1.0 + progress * 0.2

    def schedule_input_animation(self) -> None:
        tone                   = self.calculate_input_tone()
        cursor_global_position = self.get_cursor_global_position()
        current_pan            = self.calculate_screen_pan(cursor_global_position)

        Player.ui_player.play_sound(
            name        = "Controls/Textbox/Symbol",
            speed       = tone,
            setting_key = "textbox_sounds",
            volume      = 0.6,
            pan         = current_pan
        )

        dosage = self.textbox_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.position_handle.set_base(QPoint(-2, -2))
            self.position_handle.set_target(
                value                      = QPoint(0, 0),
                duration_ms                = 140,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

            return

        if self.is_wiggling:
            shake_radius = 7 if dosage >= 15 else 4
            delta_x      = random.randint(-shake_radius, shake_radius)
            delta_y      = random.randint(-shake_radius, shake_radius)
            target_pos   = QPoint(delta_x, delta_y)

        else:
            target_pos = QPoint(0, 0)

        kick_offset = QPoint(-9, -9) if dosage >= 15 else QPoint(-5, -5)
        easing      = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_expo
        duration_ms = 340 if dosage >= 15 else 250

        self.position_handle.set_base(target_pos + kick_offset)
        self.position_handle.set_target(
            value                      = target_pos,
            duration_ms                = duration_ms,
            easing_function            = easing,
            multiply_duration_by_speed = False
        )

    # Glitch

    def start_glitch(
            self,
            duration_ms: int | None = None,
            interval_ms: int | None = None,
            wiggle:      bool       = False,
            sound:       bool       = True
        ) -> None:

        if self.glitch_blocked:
            return

        self.glitchStarted.emit()

        if sound:
            cursor_position = self.get_cursor_global_position()

            Player.ui_player.play_sound(
                name        = "Alerts/Refuse",
                setting_key = "textbox_sounds",
                pan         = self.calculate_screen_pan(cursor_position)
            )

        dosage = self.textbox_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.position_handle.set_base(QPoint(-3, 0))
            self.position_handle.set_target(
                value                      = QPoint(0, 0),
                duration_ms                = 180,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

            return

        if self.is_glitching:
            return

        self.is_glitching  = True
        self.animating     = True
        self.original_text = super().text()
        self.is_wiggling   = wiggle or dosage >= 15

        frames = self.build_glitch_frames(duration_ms, interval_ms)

        self.glitch_text_handle.play_steps(
            steps    = frames,
            finished = self.finish_glitch
        )

    def get_fill_text(self) -> str:
        font_metrics    = QFontMetrics(self.font())
        character_width = font_metrics.horizontalAdvance("W")

        count       = self.width() // character_width
        message     = random.choice(Constants.EMPTY_MESSAGES)
        full_string = (message * (count // len(message) + 1))[:count]

        return full_string

    def generate_noisy_text(
            self,
            text:          str,
            intensity:     float,
            previous_text: str = ""
        ) -> str:

        characters = string.ascii_letters + string.punctuation
        result     = []

        for character in text:
            if character.isspace():
                result.append(character)

            elif random.random() < intensity:
                result.append(random.choice(characters))

            else:
                result.append(character)

        noisy_text = "".join(result)

        if intensity > 0.0 and noisy_text == previous_text and text.strip():
            non_whitespace_indices = [
                index
                for index, character in enumerate(text)
                if not character.isspace()
            ]

            if non_whitespace_indices:
                target_index                   = random.choice(non_whitespace_indices)
                forbidden_character            = previous_text[target_index] if target_index < len(previous_text) else ""
                
                replacement_pool               = [
                    character
                    for character in characters
                    if character != forbidden_character
                ]
                
                noisy_characters               = list(noisy_text)
                noisy_characters[target_index] = random.choice(replacement_pool)
                noisy_text                     = "".join(noisy_characters)

        return noisy_text

    def build_glitch_frames(
            self,
            duration_ms: int | None = None,
            interval_ms: int | None = None
        ) -> list[tuple[int, str]]:

        if not self.original_text or self.original_text.strip() == "":
            fill_text = self.get_fill_text()

        else:
            fill_text = self.original_text

        if duration_ms is not None and interval_ms is not None:
            step_ms    = interval_ms
            step_count = max(2, round(duration_ms / interval_ms))

            intensities = [
                round(0.25 + 0.75 * (1.0 - abs((index / (step_count - 1)) * 2.0 - 1.0)), 2)
                for index in range(step_count)
            ]

        else:
            step_ms     = Constants.GLITCH_STEP_MS
            intensities = [0.25, 0.45, 0.70, 1.0, 0.70, 0.45, 0.25]

        frames              = []
        previous_frame_text = self.original_text

        for intensity in intensities:
            noisy_text          = self.generate_noisy_text(fill_text, intensity, previous_frame_text)
            previous_frame_text = noisy_text
            frames.append((step_ms, noisy_text))

        if not self.original_text or self.original_text.strip() == "":
            frames.append((step_ms, ""))

        return frames

    def finish_glitch(self) -> None:
        self.is_wiggling = False
        dosage           = self.textbox_animation_dosage()

        if not self.layout_position.isNull():
            easing      = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_quad
            duration_ms = 280 if dosage >= 15 else 180

            self.position_handle.set_target(
                value                      = QPoint(0, 0),
                duration_ms                = duration_ms,
                easing_function            = easing,
                multiply_duration_by_speed = False
            )

        super().setText(self.original_text)

        self.is_glitching = False
        self.animating    = False

    # Arrows

    def animate_arrow_hold(self, offset: int) -> None:
        dosage = self.textbox_animation_dosage()
        easing = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic

        self.position_handle.set_target(
            value                      = QPoint(offset, 0),
            duration_ms                = 150 if dosage >= 15 else 120,
            easing_function            = easing,
            multiply_duration_by_speed = False
        )

    def animate_return_from_arrow(self) -> None:
        dosage = self.textbox_animation_dosage()

        if dosage < 10:
            return

        self.position_handle.set_target(
            value                      = QPoint(0, 0),
            duration_ms                = 300 if dosage >= 15 else 180,
            easing_function            = LoomEngine.Easing.ease_out_elastic,
            multiply_duration_by_speed = False
        )

    def animate_to_random_position(self, dosage: int = 10) -> None:
        shake_radius = 8 if dosage >= 15 else 5
        delta_x      = random.randint(-shake_radius, shake_radius)
        delta_y      = random.randint(-shake_radius, shake_radius)
        target_pos   = QPoint(delta_x, delta_y)
        easing       = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.linear

        self.position_handle.set_target(
            value                      = target_pos,
            duration_ms                = 100,
            easing_function            = easing,
            multiply_duration_by_speed = False
        )

    # Transforms

    def pulse_scale(self, duration_ms: int = 100) -> None:

        dosage = self.textbox_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.position_handle.set_base(QPoint(0, -2))
            self.position_handle.set_target(
                value                      = QPoint(0, 0),
                duration_ms                = max(140, duration_ms),
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )
            
            return

        offset_y      = -10 if dosage >= 15 else -5
        easing        = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_back
        resolved_ms   = int(duration_ms * 1.6) if dosage >= 15 else duration_ms

        self.position_handle.set_base(QPoint(0, offset_y))
        self.position_handle.set_target(
            value                      = QPoint(0, 0),
            duration_ms                = resolved_ms,
            easing_function            = easing,
            multiply_duration_by_speed = False
        )

# Search Textbox

class SearchTextbox(Textbox):
    def __init__(self) -> None:
        super().__init__(
            "text",
            max_length  = 100,
            placeholder = "Search"
        )

        self.search_box_glitch_count = 0
        self.random_quote_enabled    = True
        self.megalovania_active      = False
        self.last_typed_symbol       = ""
        self.recent_digit_taps       = []
        self.ee_active               = False
        self.ee_step                 = 0

        self.setStyleSheet(Styles.Controls.FloatingSearchTextBox)
        self.apply_selection_color(self.selection_base_color)
        self.setMinimumHeight(35)

        self.glitchStarted.connect(self.on_search_box_glitch)
        self.safeTextChanged.connect(self.on_text_changed)

        self.random_title_timer = Timer(
            interval    = 50,
            callback    = self.on_random_title_timer,
            single_shot = True
        )

        self.glitch_count_reset_timer = Timer(
            interval    = 20000,
            callback    = self.on_search_box_reset,
            single_shot = True
        )

        self.megalovania_reset_timer = Timer(
            interval    = 5000,
            callback    = self.deactivate_megalovania_mode,
            single_shot = True,
            parent      = self
        )

        if random.random() > 0.97:
            QTimer.singleShot(30000, self.set_random_quote)

    # Event Filtering

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if self.ee_active and event.type() == QEvent.Type.MouseButtonPress:
            self.advance_ee()
            return True

        return super().eventFilter(watched, event)

    # Quotes and Glitches

    def set_random_quote(self) -> None:
        if not self.random_quote_enabled:
            return

        quotes = open("System/Assets/Songs.txt", "r").read().split("\n")
        quote  = random.choice(quotes)

        self.setPlaceholderText(quote)

    def on_search_box_reset(self) -> None:
        self.search_box_glitch_count = 0

    def on_search_box_glitch(self) -> None:
        self.search_box_glitch_count += 1
        self.glitch_count_reset_timer.start()

        if self.search_box_glitch_count == 60:
            self.setText("That's slightly illogical.")
            Player.ui_player.play_sound(".vault/NOK/Illogical")

        elif self.search_box_glitch_count == 150:
            self.setText("0.0004%...")
            Player.ui_player.play_sound(".vault/NOK/ZZZ")

        elif self.search_box_glitch_count == 250:
            from System.Interface.Windows import ErrorWindow

            ErrorWindow(
                "That's it.",
                "I'm deleting textbox. For disciplinary measures."
            ).exec()

            self.hide()

    def on_random_title_timer(self) -> None:
        title         = random.choice(Constants.RANDOM_TITLES)
        active_window = QApplication.activeWindow()

        if active_window:
            active_window.setWindowTitle(title if random.random() > 0.5 else "Cassette")

        self.random_title_timer.start(random.randint(30, 400))

    # Easter Egg Management

    def start_ee(self) -> None:
        self.ee_active = True
        self.ee_step   = 1

        QApplication.instance().installEventFilter(self)

        animator = WindowAnimator.get(self.window())

        if animator is not None:
            animator.display_text(
                text            = "There is no peace either in the demon realm or in the world of people...",
                text_rotation   = 0.0,
                text_size       = 14.0,
                trigger_shatter = False
            )

    def advance_ee(self) -> None:
        animator = WindowAnimator.get(self.window())

        if animator is None:
            return

        if self.ee_step == 1:
            self.ee_step = 2

            animator.display_text(
                text            = "So what did you need?",
                text_rotation   = 0.0,
                text_size       = 18.0,
                trigger_shatter = False
            )

        elif self.ee_step == 2:
            self.ee_step = 3

            animator.display_text(
                text            = "Coward♡",
                text_rotation   = -5.0,
                text_size       = 24.0,
                trigger_shatter = True
            )

        elif self.ee_step == 3:
            self.ee_step = 4

            animator.display_text(
                text            = "Weak♡",
                text_rotation   = 5.0,
                text_size       = 30.0,
                trigger_shatter = True
            )

        elif self.ee_step == 4:
            self.ee_step = 5

            animator.display_text(
                text            = "Pathetic weakling♡",
                text_rotation   = -8.0,
                text_size       = 36.0,
                trigger_shatter = True
            )

        elif self.ee_step == 5:
            self.ee_step = 6

            animator.display_text(
                text            = "WEAK PATHETIC NOOB♡",
                text_rotation   = 10.0,
                text_size       = 44.0,
                trigger_shatter = True
            )

        elif self.ee_step == 6:
            QApplication.quit()

    def stop_ee(self) -> None:
        if not self.ee_active:
            return

        self.ee_active = False
        self.ee_step   = 0

        QApplication.instance().removeEventFilter(self)

    def deactivate_megalovania_mode(self) -> None:
        self.megalovania_active = False
        self.recent_digit_taps.clear()
        self.megalovania_reset_timer.stop()

    def process_digit_input(self, digit: str) -> None:
        current_timestamp = time.monotonic()
        self.recent_digit_taps.append((digit, current_timestamp))

        if len(self.recent_digit_taps) > 10:
            self.recent_digit_taps.pop(0)

        if self.megalovania_active:
            self.megalovania_reset_timer.start(5000)

            return

        if len(self.recent_digit_taps) < 3:
            return

        first_digit, first_time   = self.recent_digit_taps[-3]
        second_digit, second_time = self.recent_digit_taps[-2]
        third_digit, third_time   = self.recent_digit_taps[-1]

        if first_digit != second_digit:
            return

        if int(third_digit) <= int(second_digit):
            return

        interval_first  = second_time - first_time
        interval_second = third_time - second_time

        if not (0.05 <= interval_first <= 0.40):
            return

        if not (0.08 <= interval_second <= 1.20):
            return

        rhythm_ratio = interval_second / max(0.001, interval_first)

        if not (1.20 <= rhythm_ratio <= 4.00):
            return

        self.megalovania_active = True
        self.megalovania_reset_timer.start(5000)

    # Sound Playback

    def schedule_input_animation(self) -> None:
        if not self.megalovania_active or self.last_typed_symbol not in Constants.MEGALOVANIA_NOTE_SPEEDS:
            super().schedule_input_animation()
            return

        note_speed             = Constants.MEGALOVANIA_NOTE_SPEEDS[self.last_typed_symbol]
        cursor_global_position = self.get_cursor_global_position()
        current_pan            = self.calculate_screen_pan(cursor_global_position)

        Player.ui_player.play_sound(
            name                   = "Controls/Textbox/Symbol",
            speed                  = note_speed,
            setting_key            = "textbox_sounds",
            volume                 = 0.75,
            pan                    = current_pan,
            enable_tone_randomizer = False
        )

        dosage = self.textbox_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.position_handle.set_base(QPoint(0, -3))
            self.position_handle.set_target(
                value                      = QPoint(0, 0),
                duration_ms                = 140,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

            return

        offset_y    = -10 if dosage >= 15 else -6
        easing      = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_expo
        duration_ms = 280 if dosage >= 15 else 200

        self.position_handle.set_base(QPoint(0, offset_y))
        self.position_handle.set_target(
            value                      = QPoint(0, 0),
            duration_ms                = duration_ms,
            easing_function            = easing,
            multiply_duration_by_speed = False
        )

    # Event Handlers

    def keyPressEvent(self, event: QEvent) -> None:
        typed_character        = event.text()
        self.last_typed_symbol = typed_character

        if typed_character.isdigit():
            self.process_digit_input(typed_character)

        elif self.megalovania_active and typed_character:
            self.deactivate_megalovania_mode()

        super().keyPressEvent(event)

    def get_easter_response(self, text: str) -> str | None:
        match = re.fullmatch(r"[38](=+)3", text)

        if not match:
            return None

        length = len(match.group(1))

        if length > 8:
            return random.choice(Constants.GIANT_COCKS)

        bucket = Constants.COCKS.get(length, Constants.COCKS[max(Constants.COCKS)])

        return random.choice(bucket)

    def open_parry_game(self) -> None:
        self.clear()

        from System.Interface.Windows import ParryGameWindow
        ParryGameWindow(parent = self.window()).exec()

    def on_text_changed(self, text: str) -> None:
        normalized_text = (text or "").lower().strip().replace(" ", "")

        if normalized_text == "debirun":
            self.start_ee()

            return

        if self.ee_active and normalized_text != "debirun":
            self.stop_ee()

        if not normalized_text and self.megalovania_active:
            self.deactivate_megalovania_mode()

        easter_response = self.get_easter_response(normalized_text)

        if easter_response:
            self.setText(easter_response)

            return

        ees = {
            "subject106":    lambda: self.random_title_timer.start(),
            "chips047":      lambda: webbrowser.open("https://github.com/chips047"),
            "tamashika":     self.open_parry_game
        }

        if normalized_text in ees:
            ees[normalized_text]()