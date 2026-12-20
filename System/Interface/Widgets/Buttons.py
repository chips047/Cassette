from __future__ import annotations

import re
import random
import string

from PyQt6.QtGui import (
    QPen,
    QIcon,
    QColor,
    QPixmap,
    QPainter,
    QPalette,
    QPolygonF,
    QShortcut,
    QHideEvent,
    QShowEvent,
    QEnterEvent,
    QFocusEvent,
    QMouseEvent,
    QPaintEvent,
    QFontMetrics,
    QKeySequence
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
    Utils,
    Styles,
    Constants
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface import (
    Timing,
    Widgets
)

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Buttons

class BaseButton(Lifecycle.LoomAnimationMixin, QPushButton):
    hovered             = pyqtSignal()
    unhovered           = pyqtSignal()
    hovered_long        = pyqtSignal()
    right_clicked       = pyqtSignal()
    middle_clicked      = pyqtSignal()
    double_clicked      = pyqtSignal()
    glitch_started      = pyqtSignal()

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

        self.fast_clicked               = False
        self.previous_enabled_state     = self.isEnabled()
        self.original_button_text       = super().text()
        self.original_position          = None
        self.original_size              = None
        self.glitch_sound_locked        = not enable_glitch_effect
        self.is_glitching               = False
        self.is_refusal_wobbling        = False
        self.press_corrupted            = False
        self.glitch_offset              = QPoint(0, 0)
        self.refusal_offset             = QPoint(0, 0)
        self.external_scale             = 1.0
        self.keybind_text               = None
        self.paint_opacity              = 1.0
        self.last_hover_global_position = None

        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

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

        self.fade_opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "fade_opacity",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_fade_opacity_changed
        )

        self.refusal_offset_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "refusal_offset",
            base_value = QPoint(0, 0),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_refusal_offset_changed
        )

        self.disabled_scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "disabled_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_disabled_animation_changed
        )

        self.disabled_gray_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "disabled_gray",
            base_value = 0.0 if self.previous_enabled_state else 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_disabled_animation_changed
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

        self.hovered.connect(lambda: Widgets.Popups.keybind_popup.handle_hover(keybind_text, self))
        self.hovered_long.connect(lambda: Widgets.Popups.keybind_popup.handle_long_hover(keybind_text, self))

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

    @staticmethod
    def button_animation_dosage() -> int:
        return Constants.current_settings.get("button_animation", 10)

    def on_press_scale_changed(self, value: float) -> None:
        self.update()

    def on_hover_scale_changed(self, value: float) -> None:
        self.update()

    def on_fade_opacity_changed(self, value: float) -> None:
        self.update()

    def on_disabled_animation_changed(self, value: float) -> None:
        self.update()

    def total_paint_scale(self) -> float:
        return (
            float(self.press_scale_handle.value) *
            float(self.hover_scale_handle.value) *
            float(self.disabled_scale_handle.value) *
            self.external_scale
        )

    def animate_disabled(self) -> None:
        dosage = self.button_animation_dosage()

        if not self.isVisible() or dosage <= 0:
            self.disabled_scale_handle.stop()
            self.disabled_scale_handle.set_base(1.0)
            self.disabled_gray_handle.stop_targeting()
            self.disabled_gray_handle.set_base(1.0)
            return

        self.disabled_gray_handle.set_target(
            value                      = 1.0,
            duration_ms                = 180,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        if dosage <= 5:
            return

        self.hover_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 140,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.disabled_scale_handle.play_curve(
            keyframes                  = [(0.0, 1.0), (0.3, 0.88), (1.0, 1.0)],
            duration_ms                = random.randint(200, 500),
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            delay_ms                   = random.randint(0, 150)
        )

    def animate_enabled(self) -> None:
        dosage = self.button_animation_dosage()

        if not self.isVisible() or dosage <= 0:
            self.disabled_scale_handle.stop()
            self.disabled_scale_handle.set_base(1.0)
            self.disabled_gray_handle.stop_targeting()
            self.disabled_gray_handle.set_base(0.0)

            return

        self.disabled_gray_handle.set_target(
            value                      = 0.0,
            duration_ms                = 160,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def set_external_scale(self, scale: float) -> None:
        self.external_scale = float(scale)
        self.update()

    def set_paint_opacity(self, opacity: float) -> None:
        self.paint_opacity = max(0.0, min(1.0, float(opacity)))
        self.update()

    def animate_press(self) -> None:
        Haptics.ui_haptics.button_press()

        dosage = self.button_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.fade_opacity_handle.set_target(
                value           = 0.72,
                duration_ms     = 100,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

            return

        self.press_scale_handle.set_target(
            value           = 0.95,
            duration_ms     = 100,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def animate_release(self) -> None:
        Haptics.ui_haptics.button_release()

        dosage = self.button_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            target_opacity = 0.85 if self.underMouse() else 1.0
            
            self.fade_opacity_handle.set_target(
                value           = target_opacity,
                duration_ms     = 100,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            
            return

        self.press_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 100,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def animate_punch(self) -> None:
        dosage = self.button_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.fade_opacity_handle.play_curve(
                keyframes       = [(0.0, 0.65), (1.0, 1.0)],
                duration_ms     = 140,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

            return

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

        metrics          = QFontMetrics(self.font())
        text_width       = float(metrics.horizontalAdvance(text))
        icon_offset      = float(self.iconSize().width() + 4) if not self.icon().isNull() else 0.0
        total_width      = icon_offset + text_width
        start_x          = float(contents_rectangle.center().x()) - (total_width / 2.0) + icon_offset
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
        if self.is_glitching or self.button_animation_dosage() < 15:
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

    def apply_position_offset(self) -> None:
        if self.original_position is None:
            return

        self.move(self.original_position + self.glitch_offset + self.refusal_offset)

    def on_glitch_frame_changed(self, frame: tuple[str, QPoint, QSize]) -> None:
        if self.original_size is None:
            return

        text, position_offset, size_offset = frame

        super().setText(text)

        self.glitch_offset = position_offset
        self.apply_position_offset()

        self.resize(
            QSize(
                max(10, self.original_size.width() + size_offset.width()),
                max(10, self.original_size.height() + size_offset.height())
            )
        )

    def on_refusal_offset_changed(self, offset: QPoint) -> None:
        self.refusal_offset = offset
        self.apply_position_offset()

    def start_refusal_wobble(self) -> None:
        if self.is_refusal_wobbling:
            return

        if self.original_position is None:
            self.original_position = self.pos()

        direction                = random.choice((-1, 1))
        self.is_refusal_wobbling = True

        self.refusal_offset_handle.play_curve(
            keyframes                  = [(0.0, QPoint(direction * 10, 0)), (1.0, QPoint(0, 0))],
            duration_ms                = 520,
            easing_function            = LoomEngine.Easing.very_bouncy,
            multiply_duration_by_speed = False,
            finished                   = self.finish_refusal_wobble
        )

    def finish_refusal_wobble(self) -> None:
        self.refusal_offset      = QPoint(0, 0)
        self.is_refusal_wobbling = False

        self.apply_position_offset()

        if not self.is_glitching:
            self.original_position = None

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

        dosage = self.button_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.fade_opacity_handle.play_curve(
                keyframes                  = [(0.0, 1.0), (0.35, 0.45), (1.0, 1.0)],
                duration_ms                = 220,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

            return

        if not self.is_glitching:
            self.press_corrupted = False
            self.is_glitching    = True

            if not self.is_refusal_wobbling:
                self.original_position = self.pos()

            self.original_size = self.size()

            self.setFixedSize(self.original_size)

            self.glitch_handle.play_steps(
                steps    = self.build_glitch_frames(),
                finished = self.finish_glitch
            )

        if dosage >= 15 and not self.isEnabled():
            self.start_refusal_wobble()

    def finish_glitch(self) -> None:
        self.glitch_offset = QPoint(0, 0)

        self.apply_position_offset()
        self.resize(self.original_size)

        super().setText(self.original_button_text)

        self.is_glitching = False

        if not self.is_refusal_wobbling:
            self.original_position = None

    def block_glitch_sound(self) -> None:
        self.glitch_sound_locked = True

    def unblock_glitch_sound(self) -> None:
        self.glitch_sound_locked = False

    # Events

    def on_long_hover_timeout(self) -> None:
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return

        self.hovered_long.emit()

    def update_long_hover_state(self, event: QEvent) -> None:
        event_type = event.type()

        if event_type in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.Wheel
        ):
            self.long_hover_timer.stop()
            return

        if event_type not in (QEvent.Type.HoverMove, QEvent.Type.MouseMove):
            return

        current_global_position = event.globalPosition().toPoint()

        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self.long_hover_timer.stop()
            self.last_hover_global_position = current_global_position
            return

        if not self.rect().contains(event.position().toPoint()):
            self.long_hover_timer.stop()
            return

        if current_global_position == self.last_hover_global_position:
            return

        self.last_hover_global_position = current_global_position
        self.long_hover_timer.start()

    def event(self, event: QEvent) -> bool:
        self.update_long_hover_state(event)
        return super().event(event)

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)

        self.last_hover_global_position = event.globalPosition().toPoint()
        self.hovered.emit()

        if QApplication.mouseButtons() == Qt.MouseButton.NoButton:
            self.long_hover_timer.start()

        if not self.isEnabled():
            return

        Haptics.ui_haptics.hover(strength = 0.7)

        dosage = self.button_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.fade_opacity_handle.set_target(
                value           = 0.85,
                duration_ms     = 140,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

            return

        self.hover_scale_handle.set_target(
            value           = 0.97,
            duration_ms     = 140,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)

        self.last_hover_global_position = None

        self.long_hover_timer.stop()
        self.unhovered.emit()

        self.restore_press_text()

        dosage = self.button_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.fade_opacity_handle.set_target(
                value           = 1.0,
                duration_ms     = 160,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            return

        self.hover_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 160,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)

        is_now_enabled              = self.isEnabled()
        self.previous_enabled_state = is_now_enabled

        self.disabled_scale_handle.stop()
        self.disabled_scale_handle.set_base(1.0)
        self.disabled_gray_handle.stop_targeting()
        self.disabled_gray_handle.set_base(0.0 if is_now_enabled else 1.0)

    def hideEvent(self, event: QHideEvent) -> None:
        self.last_hover_global_position = None

        self.long_hover_timer.stop()
        self.unhovered.emit()

        self.restore_press_text()

        self.hover_scale_handle.stop_targeting()
        self.hover_scale_handle.set_base(1.0)
        self.fade_opacity_handle.stop()
        self.fade_opacity_handle.set_base(1.0)
        self.disabled_scale_handle.stop()
        self.disabled_scale_handle.set_base(1.0)
        self.disabled_gray_handle.stop_targeting()
        self.disabled_gray_handle.set_base(0.0 if self.isEnabled() else 1.0)

        super().hideEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self.restore_press_text()
        super().focusOutEvent(event)

    def handle_enabled_change(self) -> None:
        is_now_enabled = self.isEnabled()

        if is_now_enabled == self.previous_enabled_state:
            return

        self.previous_enabled_state = is_now_enabled

        if not is_now_enabled:
            self.restore_press_text()
            self.long_hover_timer.stop()

            if self.fast_clicked:
                self.setDown(False)
                self.fast_clicked = False

            self.animate_disabled()
            return

        self.animate_enabled()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.EnabledChange:
            self.handle_enabled_change()

        elif event.type() in (QEvent.Type.WindowDeactivate, QEvent.Type.ActivationChange):
            self.restore_press_text()

            if self.fast_clicked:
                self.setDown(False)
                self.fast_clicked = False

        super().changeEvent(event)

    def build_state_style_option(self, enabled_state: bool) -> QStyleOptionButton:
        option = QStyleOptionButton()
        self.initStyleOption(option)

        if enabled_state:
            option.state |= QStyle.StateFlag.State_Enabled
            option.palette.setCurrentColorGroup(QPalette.ColorGroup.Normal)

            return option

        option.state &= ~QStyle.StateFlag.State_Enabled
        option.state &= ~QStyle.StateFlag.State_MouseOver
        option.state &= ~QStyle.StateFlag.State_Sunken
        option.palette.setCurrentColorGroup(QPalette.ColorGroup.Disabled)

        return option

    def render_button_state_pixmap(self, enabled_state: bool) -> QPixmap:
        pixel_ratio = self.devicePixelRatioF()
        width_px    = max(1, int(round(self.width()  * pixel_ratio)))
        height_px   = max(1, int(round(self.height() * pixel_ratio)))
        pixmap      = QPixmap(width_px, height_px)

        pixmap.setDevicePixelRatio(pixel_ratio)
        pixmap.fill(Qt.GlobalColor.transparent)

        option  = self.build_state_style_option(enabled_state)
        painter = QPainter(pixmap)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.font())
        self.style().drawControl(
            QStyle.ControlElement.CE_PushButton,
            option,
            painter,
            self
        )
        painter.end()

        return pixmap

    def draw_blended_button_states(
            self,
            painter:    QPainter,
            gray_ratio: float
        ) -> None:

        enabled_pixmap  = self.render_button_state_pixmap(True)
        disabled_pixmap = self.render_button_state_pixmap(False)

        pixel_ratio  = self.devicePixelRatioF()
        width_px     = max(1, int(round(self.width()  * pixel_ratio)))
        height_px    = max(1, int(round(self.height() * pixel_ratio)))
        blend_pixmap = QPixmap(width_px, height_px)

        blend_pixmap.setDevicePixelRatio(pixel_ratio)
        blend_pixmap.fill(Qt.GlobalColor.transparent)

        blend_painter = QPainter(blend_pixmap)
        blend_painter.setOpacity(1.0 - gray_ratio)
        blend_painter.drawPixmap(0, 0, enabled_pixmap)
        blend_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        blend_painter.setOpacity(gray_ratio)
        blend_painter.drawPixmap(0, 0, disabled_pixmap)
        blend_painter.end()

        painter.drawPixmap(0, 0, blend_pixmap)

    def paintEvent(self, event: QPaintEvent) -> None:
        effective_opacity = self.paint_opacity * float(self.fade_opacity_handle.value)

        if effective_opacity <= 0.001:
            return

        painter     = QPainter(self)
        total_scale = self.total_paint_scale()
        gray_ratio  = max(0.0, min(1.0, float(self.disabled_gray_handle.value)))

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if effective_opacity < 0.999:
            painter.setOpacity(effective_opacity)

        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(total_scale, total_scale)
        painter.translate(-self.width() / 2, -self.height() / 2)

        if 0.001 < gray_ratio < 0.999:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            self.draw_blended_button_states(painter, gray_ratio)
            painter.end()

            return

        option = self.build_state_style_option(gray_ratio <= 0.001)

        self.style().drawControl(
            QStyle.ControlElement.CE_PushButton,
            option,
            painter,
            self
        )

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

        self.long_hover_timer.stop()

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
    default_style_sheet = None
    default_height      = 40
    border_radius       = None
    border_width        = None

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

class NothingButton(RectangularButton):
    default_style_sheet = Styles.Buttons.NothingStyledButton

class Button(RectangularButton):
    default_style_sheet = Styles.Buttons.NormalButton

class ButtonWithOutline(RectangularButton):
    default_style_sheet = Styles.Buttons.NormalButtonWithBorder

class ButtonWithOutlineSlim(RectangularButton):
    default_style_sheet = Styles.Buttons.NormalButtonWithBorderSlim
    default_height      = 28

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
        Haptics.ui_haptics.success()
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
        if self.button_animation_dosage() <= 0:
            return

        Haptics.ui_haptics.tick(
            frequency_hz = 170.0,
            duration_ms  = 9.0,
            strength     = 0.45
        )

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
        total_scale = self.total_paint_scale()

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

    def hideEvent(self, event: QHideEvent) -> None:
        self.reset_confirmation()
        super().hideEvent(event)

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

class PlayPauseButton(BaseButton):
    def __init__(
            self,
            size_px: int            = 36,
            playing: bool           = False,
            parent:  QWidget | None = None
        ) -> None:

        super().__init__(parent = parent, enable_glitch_effect = False)

        self.playing_state = bool(playing)

        self.setStyleSheet("background-color: transparent; border: none;")
        self.setFixedSize(size_px, size_px)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        initial_morph    = 0.0 if self.playing_state else 1.0
        initial_rotation = 0.0 if self.playing_state else 90.0

        self.morph_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "play_pause_morph",
            base_value = initial_morph,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_icon_property_changed
        )

        self.rotation_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "play_pause_rotation",
            base_value = initial_rotation,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_icon_property_changed
        )

    def on_icon_property_changed(self, value: float) -> None:
        self.update()

    def is_playing(self) -> bool:
        return self.playing_state

    def set_playing(
            self,
            playing:     bool,
            animated:    bool          = True,
            duration_ms: int    | None = None,
            easing:      object | None = None
        ) -> None:

        target_playing = bool(playing)

        if target_playing == self.playing_state and animated:
            return

        self.playing_state = target_playing
        target_morph       = 0.0 if target_playing else 1.0
        target_rotation    = 0.0 if target_playing else 90.0

        dosage = self.button_animation_dosage()

        if not animated or dosage <= 0 or not self.isVisible():
            self.morph_handle.stop_targeting()
            self.morph_handle.set_base(target_morph)
            self.rotation_handle.stop_targeting()
            self.rotation_handle.set_base(target_rotation)

            self.update()
            
            return

        if dosage <= 5:
            morph_duration    = duration_ms if duration_ms is not None else 200
            rotation_duration = morph_duration
            morph_easing      = easing or LoomEngine.Easing.ease_out_cubic

        else:
            morph_duration    = duration_ms if duration_ms is not None else 380
            rotation_duration = int(duration_ms * 1.1) if duration_ms is not None else 420
            morph_easing      = easing or LoomEngine.Easing.ease_out_back

        self.morph_handle.set_target(
            value                      = target_morph,
            duration_ms                = morph_duration,
            easing_function            = morph_easing,
            multiply_duration_by_speed = False
        )

        self.rotation_handle.set_target(
            value                      = target_rotation,
            duration_ms                = rotation_duration,
            easing_function            = morph_easing,
            multiply_duration_by_speed = False
        )

    @staticmethod
    def interpolate(
            start:    float,
            end:      float,
            progress: float
        ) -> float:

        return start + (end - start) * progress

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.paint_opacity <= 0.001:
            return

        size_px      = float(min(self.width(), self.height()))
        stroke_width = max(3.8, size_px * 0.165)
        bar_half_w   = size_px * 0.015
        bar_half_h   = size_px * 0.19
        bar_offset_x = size_px * 0.16
        tri_apex_y   = size_px * 0.22
        tri_base_y   = size_px * 0.17
        tri_half_w   = size_px * 0.22

        raw_morph    = float(self.morph_handle.value)
        morph_geom   = max(0.0, min(1.0, raw_morph))
        rotation     = float(self.rotation_handle.value)

        overshoot    = max(0.0, raw_morph - 1.0)
        undershoot   = max(0.0, -raw_morph)
        bounce_scale = 1.0 + overshoot * 0.45 - undershoot * 0.25

        total_scale             = self.total_paint_scale() * bounce_scale
        disabled_opacity_factor = 1.0 - (0.6 * float(self.disabled_gray_handle.value))
        opacity                 = self.paint_opacity * float(self.fade_opacity_handle.value) * disabled_opacity_factor
        t       = morph_geom

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(max(0.0, min(1.0, opacity)))

        painter.translate(float(self.width()) * 0.5, float(self.height()) * 0.5)
        painter.scale(total_scale, total_scale)
        painter.rotate(rotation)

        white_color = QColor(255, 255, 255)

        round_pen   = QPen(
            white_color,
            stroke_width,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin
        )

        painter.setPen(round_pen)
        painter.setBrush(white_color)

        if morph_geom >= 0.98:
            triangle = QPolygonF(
                [
                    QPointF(0.0, -tri_apex_y),
                    QPointF(tri_half_w, tri_base_y),
                    QPointF(-tri_half_w, tri_base_y)
                ]
            )
            
            painter.drawPolygon(triangle)

        else:
            left_polygon = QPolygonF(
                [
                    QPointF(self.interpolate(-bar_offset_x - bar_half_w, 0.0, t),         self.interpolate(-bar_half_h, -tri_apex_y, t)),
                    QPointF(self.interpolate(-bar_offset_x + bar_half_w, 0.0, t),         self.interpolate(-bar_half_h, -tri_apex_y, t)),
                    QPointF(self.interpolate(-bar_offset_x + bar_half_w, 0.0, t),         self.interpolate(bar_half_h,   tri_base_y, t)),
                    QPointF(self.interpolate(-bar_offset_x - bar_half_w, -tri_half_w, t), self.interpolate(bar_half_h,   tri_base_y, t))
                ]
            )

            right_polygon = QPolygonF(
                [
                    QPointF(self.interpolate(bar_offset_x - bar_half_w, 0.0, t),        self.interpolate(-bar_half_h, -tri_apex_y, t)),
                    QPointF(self.interpolate(bar_offset_x + bar_half_w, 0.0, t),        self.interpolate(-bar_half_h, -tri_apex_y, t)),
                    QPointF(self.interpolate(bar_offset_x + bar_half_w, tri_half_w, t), self.interpolate(bar_half_h,   tri_base_y, t)),
                    QPointF(self.interpolate(bar_offset_x - bar_half_w, 0.0, t),        self.interpolate(bar_half_h,   tri_base_y, t))
                ]
            )

            painter.drawPolygon(left_polygon)
            painter.drawPolygon(right_polygon)

        painter.end()

# Button Containers

class ButtonRow(QHBoxLayout):
    def __init__(
            self,
            buttons:      list[tuple],
            spacing:      int        = 10,
            button_width: int | None = None
        ) -> None:

        super().__init__()

        self.setSpacing(spacing)

        self.buttons = {}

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