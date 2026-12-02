from __future__ import annotations

import re
import random
import string

from PyQt6.QtGui import (
    QPen,
    QIcon,
    QColor,
    QPainter,
    QShortcut,
    QHideEvent,
    QEnterEvent,
    QFocusEvent,
    QMouseEvent,
    QPaintEvent,
    QFontMetrics,
    QKeySequence,
)

from PyQt6.QtCore import (
    Qt,
    QSize,
    QEvent,
    QPoint,
    QRectF,
    QPointF,
    QObject,
    pyqtSignal,
    QElapsedTimer
)

from PyQt6.QtWidgets import (
    QStyle,
    QWidget,
    QPushButton,
    QHBoxLayout,
    QApplication,
    QStyleOptionButton
)

from System.Common import (
    Dev,
    Utils,
    Styles,
    Constants
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from .Popups import KeybindPopup

# Buttons

class BaseButton(Lifecycle.LoomAnimationMixin, QPushButton):
    hovered        = pyqtSignal()
    unhovered      = pyqtSignal()
    hovered_long   = pyqtSignal()
    right_clicked  = pyqtSignal()
    middle_clicked = pyqtSignal()
    double_clicked = pyqtSignal()
    glitch_started = pyqtSignal()

    glitch_step_count   = 6
    glitch_step_ms      = 30
    long_hover_delay_ms = 2000

    def __init__(
            self,
            text:                 str     | None = None,
            icon:                 QIcon   | None = None,
            parent:               QWidget | None = None,
            enable_glitch_effect: bool           = True
        ) -> None:

        if icon:
            super().__init__(icon, text, parent)

        else:
            super().__init__(text, parent)

        self.fast_clicked         = False
        self.original_button_text = super().text()
        self.original_position    = None
        self.original_size        = None
        self.glitch_sound_locked  = not enable_glitch_effect
        self.is_glitching         = False
        self.press_corrupted      = False
        self.external_scale       = 1.0
        self.keybind_text         = None
        self.paint_opacity        = 1.0

        self.long_hover_timer = Timing.Timer(
            interval    = self.long_hover_delay_ms,
            callback    = self.on_long_hover_timeout,
            single_shot = True,
            parent      = self
        )

        self.press_scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "press_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_press_scale_changed
        )

        self.hover_scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "hover_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_hover_scale_changed
        )

        self.setup_glitch_effect()

        self.pressed.connect(self.animate_press)
        self.released.connect(self.animate_release)

    def register_shortcut(
            self,
            keybind_text: str,
            key_sequence: QKeySequence | Qt.Key | str,
            callback:     object             = None,
            context:      Qt.ShortcutContext = Qt.ShortcutContext.WindowShortcut
        ) -> list[QShortcut]:

        self.set_keybind(keybind_text)

        self.hovered.connect(
            lambda: KeybindPopup.instance().handle_hover(keybind_text, self)
        )
        self.hovered_long.connect(
            lambda: KeybindPopup.instance().handle_long_hover(keybind_text, self)
        )

        keys_to_bind = [key_sequence]
        
        if key_sequence in ("Enter", "Return", Qt.Key.Key_Return, Qt.Key.Key_Enter):
            keys_to_bind = [Qt.Key.Key_Return, Qt.Key.Key_Enter]

        shortcuts = []
        for key in keys_to_bind:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(context)
            shortcut.activated.connect(callback if callback else self.click)
            shortcuts.append(shortcut)
            
        return shortcuts

    # Keybinds

    def set_keybind(self, keybind: str | None) -> None:
        self.keybind_text = keybind

    def get_keybind(self) -> str | None:
        if self.keybind_text:
            return self.keybind_text

        shortcut = self.shortcut()

        if not shortcut.isEmpty():
            return shortcut.toString(QKeySequence.SequenceFormat.NativeText)

        for action in self.actions():
            action_shortcut = action.shortcut()

            if not action_shortcut.isEmpty():
                return action_shortcut.toString(QKeySequence.SequenceFormat.NativeText)

        return None

    def on_long_hover_timeout(self) -> None:
        self.hovered_long.emit()

    # Setup

    def setup_glitch_effect(self) -> None:
        self.original_button_text = super().text()

        self.glitch_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "glitch",
            base_value = (self.original_button_text, QPoint(0, 0), QSize(0, 0)),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_glitch_frame_changed
        )

        self.installEventFilter(self)

    # Animation Callbacks

    def on_press_scale_changed(self, value: float) -> None:
        self.update()

    def on_hover_scale_changed(self, value: float) -> None:
        self.update()

    def set_external_scale(self, scale: float) -> None:
        self.external_scale = float(scale)
        self.update()

    def set_paint_opacity(self, opacity: float) -> None:
        self.paint_opacity = max(0.0, min(1.0, float(opacity)))
        self.update()

    def animate_press(self) -> None:
        self.press_scale_handle.set_target(
            value           = 0.95,
            duration_ms     = 100,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def animate_release(self) -> None:
        Haptics.ui_haptics.click()

        self.press_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 100,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def animate_punch(self) -> None:
        self.press_scale_handle.play_curve(
            keyframes   = [
                (0.0, 1.2),
                (1.0, 1.0)
            ],
            duration_ms     = 100,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    # Press Text Corruption

    def build_pressed_corrupted_text(self, click_position: QPointF) -> str | None:
        text = self.original_button_text

        if not text:
            return None

        option = QStyleOptionButton()
        self.initStyleOption(option)

        contents_rectangle = self.style().subElementRect(
            QStyle.SubElement.SE_PushButtonContents,
            option,
            self
        )

        if not contents_rectangle.contains(click_position.toPoint()):
            return None

        metrics     = QFontMetrics(self.font())
        text_width  = float(metrics.horizontalAdvance(text))
        icon_offset = float(self.iconSize().width() + 4) if not self.icon().isNull() else 0.0
        total_width = icon_offset + text_width
        start_x     = float(contents_rectangle.center().x()) - (total_width / 2.0) + icon_offset

        click_x          = float(click_position.x())
        characters       = string.ascii_letters + string.digits
        corrupted_chars  = list(text)
        changed_anything = False

        for index, character in enumerate(text):
            if character.isspace():
                continue

            left_x     = start_x + float(metrics.horizontalAdvance(text[:index]))
            right_x    = start_x + float(metrics.horizontalAdvance(text[:index + 1]))
            center_x   = (left_x + right_x) * 0.5
            hit_radius = max(10.0, (right_x - left_x) * 0.85)

            if abs(click_x - center_x) > hit_radius:
                continue

            candidates             = [candidate for candidate in characters if candidate != character]
            corrupted_chars[index] = random.choice(candidates)
            changed_anything       = True

        if not changed_anything:
            return None

        return "".join(corrupted_chars)

    def apply_press_text_corruption(self, click_position: QPointF) -> None:
        if self.is_glitching:
            return

        corrupted_text = self.build_pressed_corrupted_text(click_position)

        if corrupted_text is None:
            return

        self.press_corrupted = True
        super().setText(corrupted_text)

    def restore_press_text(self) -> None:
        if not self.press_corrupted:
            return

        self.press_corrupted = False

        if not self.is_glitching:
            super().setText(self.original_button_text)

    # Glitch

    def on_glitch_frame_changed(self, frame: tuple[str, QPoint, QSize]) -> None:
        text, position_offset, size_offset = frame

        super().setText(text)
        self.move(self.original_position + position_offset)

        self.resize(
            QSize(
                max(10, self.original_size.width() + size_offset.width()),
                max(10, self.original_size.height() + size_offset.height())
            )
        )

    def build_glitch_frames(self) -> list[tuple[int, tuple[str, QPoint, QSize]]]:
        font_metrics     = QFontMetrics(self.font())
        average_width    = font_metrics.averageCharWidth()
        estimated_length = max(1, min(200, self.width() // average_width))
        frames           = []

        for step_index in range(self.glitch_step_count):
            frames.append(
                (
                    self.glitch_step_ms,
                    (
                        self.random_ass_text(estimated_length),
                        QPoint(random.randint(-3, 3), random.randint(-4, 4)),
                        QSize(random.randint(-4, 4), random.randint(-2, 2))
                    )
                )
            )

        return frames

    def start_glitch(self) -> None:
        if not self.glitch_sound_locked:
            Player.ui_player.play_sound("Alerts/Refuse")

        self.glitch_started.emit()

        if self.is_glitching:
            return

        self.press_corrupted   = False
        self.is_glitching      = True
        self.original_position = self.pos()
        self.original_size     = self.size()

        self.setFixedSize(self.original_size)

        self.glitch_handle.play_steps(
            steps    = self.build_glitch_frames(),
            finished = self.finish_glitch
        )

    def finish_glitch(self) -> None:
        self.move(self.original_position)
        self.resize(self.original_size)

        super().setText(self.original_button_text)

        self.is_glitching = False

    def block_glitch_sound(self) -> None:
        self.glitch_sound_locked = True

    def unblock_glitch_sound(self) -> None:
        self.glitch_sound_locked = False

    # Events

    def on_long_hover_timeout(self) -> None:
        self.hovered_long.emit()

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)

        self.hovered.emit()
        self.long_hover_timer.start()

        if not self.isEnabled():
            return

        self.hover_scale_handle.set_target(
            value           = 0.97,
            duration_ms     = 140,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)

        self.long_hover_timer.stop()
        self.unhovered.emit()

        self.restore_press_text()
        self.hover_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 160,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def hideEvent(self, event: QHideEvent) -> None:
        self.long_hover_timer.stop()
        self.unhovered.emit()

        self.restore_press_text()
        self.hover_scale_handle.stop_targeting()
        self.hover_scale_handle.set_base(1.0)
        super().hideEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self.restore_press_text()
        super().focusOutEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() in (QEvent.Type.WindowDeactivate, QEvent.Type.EnabledChange, QEvent.Type.ActivationChange):
            self.restore_press_text()

            if self.fast_clicked:
                self.setDown(False)
                self.fast_clicked = False

        super().changeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.paint_opacity <= 0.001:
            return

        painter     = QPainter(self)
        total_scale = (
            float(self.press_scale_handle.value) *
            float(self.hover_scale_handle.value) *
            self.external_scale
        )

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if self.paint_opacity < 0.999:
            painter.setOpacity(self.paint_opacity)

        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(total_scale, total_scale)
        painter.translate(-self.width() / 2, -self.height() / 2)

        option = QStyleOptionButton()
        self.initStyleOption(option)

        self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, self)

        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit()
            super().mousePressEvent(event)

            return

        elif event.button() == Qt.MouseButton.MiddleButton:
            self.middle_clicked.emit()
            super().mousePressEvent(event)

            return

        if event.button() == Qt.MouseButton.LeftButton:
            self.apply_press_text_corruption(event.position())

            if Constants.current_settings["mouse_click_behavior"] == "fast":
                self.setDown(True)
                self.pressed.emit()
                self.clicked.emit()
                self.fast_clicked = True

                if not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
                    self.restore_press_text()
                    self.setDown(False)
                    self.released.emit()
                    self.fast_clicked = False

                return

        self.fast_clicked = False

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.restore_press_text()

            if self.fast_clicked:
                self.setDown(False)
                self.released.emit()
                self.fast_clicked = False

                return

        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()

        super().mouseDoubleClickEvent(event)

    def eventFilter(
            self,
            target_object: QObject,
            event:         QEvent
        ) -> bool:

        if target_object != self:
            return super().eventFilter(target_object, event)

        if event.type() != QEvent.Type.MouseButtonPress:
            return super().eventFilter(target_object, event)

        if self.isEnabled():
            return super().eventFilter(target_object, event)

        self.start_glitch()

        return True

    def setText(self, text: str) -> None:
        self.original_button_text = text
        self.press_corrupted      = False
        super().setText(text)

    def random_ass_text(self, length: int) -> str:
        characters = string.ascii_letters + string.digits
        return "".join(random.choices(characters, k = length))

# Rectangular Button

class RectangularButton(BaseButton):
    default_style_sheet: str   | None = None
    default_height:      int          = 40
    border_radius:       float | None = None
    border_width:        float | None = None

    def __init__(
            self,
            text:                 str     | None = None,
            icon:                 QIcon   | None = None,
            parent:               QWidget | None = None,
            enable_glitch_effect: bool           = True,
            style_sheet:          str     | None = None,
            height:               int     | None = None
        ) -> None:

        super().__init__(
            text                 = text,
            icon                 = icon,
            parent               = parent,
            enable_glitch_effect = enable_glitch_effect
        )

        resolved_height      = height      or self.default_height
        resolved_style_sheet = style_sheet or self.default_style_sheet

        self.setFont(Utils.NType(10))
        self.setFixedHeight(resolved_height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        if resolved_style_sheet:
            self.setStyleSheet(resolved_style_sheet)

@Dev.track_ram
class NothingButton(RectangularButton):
    default_style_sheet = Styles.Buttons.NothingStyledButton

@Dev.track_ram
class Button(RectangularButton):
    default_style_sheet = Styles.Buttons.NormalButton

@Dev.track_ram
class ButtonWithOutline(RectangularButton):
    default_style_sheet = Styles.Buttons.NormalButtonWithBorder

@Dev.track_ram
class ButtonWithOutlineSlim(RectangularButton):
    default_style_sheet = Styles.Buttons.NormalButtonWithBorderSlim
    default_height      = 28

@Dev.track_ram
class IconButtonSmall(RectangularButton):
    default_style_sheet = Styles.Buttons.MainMenu.SmallButton
    default_height      = 28

    def __init__(
            self,
            icon:                 QIcon   | None = None,
            parent:               QWidget | None = None,
            enable_glitch_effect: bool           = True
        ) -> None:

        super().__init__(
            icon                 = icon,
            parent               = parent,
            enable_glitch_effect = enable_glitch_effect
        )

        self.setFixedWidth(53)
        self.setIconSize(QSize(26, 26))

@Dev.track_ram
class ConfirmButton(ButtonWithOutline):
    confirmed = pyqtSignal()

    confirm_timeout_ms = 2000

    def __init__(
            self,
            text:                 str,
            confirm_text:         str,
            parent:               QWidget | None = None,
            enable_glitch_effect: bool           = True
        ) -> None:

        super().__init__(
            text                 = text,
            parent               = parent,
            enable_glitch_effect = enable_glitch_effect
        )

        self.idle_text            = text
        self.confirm_text         = confirm_text
        self.awaiting_confirm     = False
        self.is_connected_to_beat = False
        self.cached_border_radius = self.resolve_border_radius()

        self.border_pulse_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "border_pulse",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_border_pulse_changed
        )

        self.confirmation_timer = Timing.Timer(
            interval    = self.confirm_timeout_ms,
            callback    = self.reset_confirmation,
            single_shot = True,
            parent      = self
        )

        self.elapsed_timer = QElapsedTimer()

        self.clicked.connect(self.handle_click)

    def resolve_border_radius(self) -> float:
        if self.border_radius is not None:
            return float(self.border_radius)

        style_sheet = self.styleSheet() or self.default_style_sheet or ""
        match       = re.search(r"border-radius\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*px", style_sheet)

        if match:
            return float(match.group(1))

        return 0.0

    def setStyleSheet(self, style_sheet: str) -> None:
        super().setStyleSheet(style_sheet)
        self.cached_border_radius = self.resolve_border_radius()

    def on_border_pulse_changed(self, value: float) -> None:
        self.update()

    def handle_click(self) -> None:
        if not self.awaiting_confirm:
            self.arm_confirmation()
            return

        self.awaiting_confirm = False

        self.confirmation_timer.stop()
        self.stop_confirmation_pulse()
        self.confirmed.emit()

    def arm_confirmation(self) -> None:
        self.confirmation_timer.start()
        self.elapsed_timer.start()

        self.awaiting_confirm = True

        self.setText(self.confirm_text)

        if not self.is_connected_to_beat:
            Player.bpm_informer.beat_4.connect(self.pulse_border)
            self.is_connected_to_beat = True

    def reset_confirmation(self) -> None:
        if not self.awaiting_confirm:
            return

        self.awaiting_confirm = False

        self.stop_confirmation_pulse()
        self.setText(self.idle_text)

    def stop_confirmation_pulse(self) -> None:
        if self.is_connected_to_beat:
            Player.bpm_informer.beat_4.disconnect(self.pulse_border)
            self.is_connected_to_beat = False

        self.border_pulse_handle.set_target(
            value           = 0.0,
            duration_ms     = 50,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def pulse_border(self) -> None:
        duration_ms = Player.bpm_informer.get_interval(4)

        self.border_pulse_handle.play_curve(
            keyframes   = [
                (0.0, 1.0),
                (1.0, 0.0)
            ],
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)

        pulse_value = float(self.border_pulse_handle.value)

        if pulse_value <= 0.0:
            return

        painter     = QPainter(self)
        total_scale = (
            float(self.press_scale_handle.value) *
            float(self.hover_scale_handle.value) *
            self.external_scale
        )

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(total_scale, total_scale)
        painter.translate(-self.width() / 2, -self.height() / 2)

        border_color = QColor(Styles.Colors.NothingAccent)
        border_color.setAlphaF(max(0.0, min(1.0, pulse_value)))

        pen = QPen(border_color, 2.0)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        half_stroke      = 1.0
        border_rectangle = QRectF(self.rect()).adjusted(
            half_stroke,
            half_stroke,
            -half_stroke,
            -half_stroke
        )

        painter.drawRoundedRect(
            border_rectangle,
            self.cached_border_radius,
            self.cached_border_radius
        )

        painter.end()

@Dev.track_ram
class OptionButton(BaseButton):
    def __init__(
            self,
            text:     str,
            accent:   bool          = False,
            callback: object | None = None
        ) -> None:

        super().__init__(text = text)

        style = Styles.Buttons.MainMenu.AccentButton if accent else Styles.Buttons.MainMenu.NormalButton
        self.setStyleSheet(style)

        self.setFixedHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(Utils.NType(10))

        if callback:
            self.clicked.connect(callback)

# Button Containers

@Dev.track_ram
class ButtonRow(QHBoxLayout):
    def __init__(
            self,
            buttons:      list[tuple],
            spacing:      int        = 10,
            button_width: int | None = None
        ) -> None:

        super().__init__()

        self.setSpacing(spacing)

        self.buttons: dict[str, RectangularButton] = {}

        for item in buttons:
            button_class, text, callback, enable_glitch_effect = self.unpack_button_item(item)

            button = self.create_row_button(
                button_class         = button_class,
                text                 = text,
                callback             = callback,
                enable_glitch_effect = enable_glitch_effect
            )

            if button_width:
                button.setMinimumWidth(button_width)

            self.addWidget(button)

            self.buttons[text] = button

    def unpack_button_item(self, item: tuple) -> tuple:
        if len(item) == 4:
            return item

        button_class, text, callback = item

        return button_class, text, callback, True

    def create_row_button(
            self,
            button_class:         type[RectangularButton],
            text:                 str,
            callback:             object,
            enable_glitch_effect: bool
        ) -> RectangularButton:

        button = button_class(
            text                 = text,
            enable_glitch_effect = enable_glitch_effect
        )

        button.setMinimumWidth(120)
        button.clicked.connect(callback)

        return button

    def get_button(self, text: str) -> RectangularButton | None:
        return self.buttons.get(text)

    def get_button_by_number(self, index: int) -> RectangularButton | None:
        return list(self.buttons.values())[index]

    def enable_buttons(self) -> None:
        for button in self.buttons.values():
            button.setEnabled(True)

    def disable_buttons(self) -> None:
        for button in self.buttons.values():
            button.setEnabled(False)