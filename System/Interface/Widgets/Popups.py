from __future__ import annotations

import time
import math
import random

from weakref import (
    ref,
    WeakSet
)

from PyQt6 import sip

from PyQt6.QtCore import (
    Qt,
    QRect,
    QEvent,
    QPoint,
    QRectF,
    QObject,
    QPointF
)

from PyQt6.QtGui import (
    QPen,
    QColor,
    QPainter,
    QHideEvent,
    QPaintEvent,
    QFontMetrics,
    QKeySequence,
    QGuiApplication
)

from PyQt6.QtWidgets import (
    QWidget,
    QAbstractButton,
    QAbstractScrollArea
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Popup Animation Mixin

class PopupAnimationMixin:
    def init_popup(
            self,
            padding_px:    int   = 7,
            corner_radius: float = 6.5
        ) -> None:

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self.padding_px       = padding_px
        self.corner_radius    = corner_radius
        self.text             = ""
        self.font             = Utils.NType(10)
        self.target_rectangle = QRect()
        self.position_offset  = QPoint(0, 0)
        self.is_hiding        = False

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "opacity",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_opacity_updated
        )

        self.rectangle_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "rect",
            base_value = QRect(),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_geometry_updated
        )

        self.manual_hide_timer = Timing.Timer(
            interval    = 1500,
            callback    = self.hide,
            single_shot = True,
            parent      = self
        )

        self.cached_background_color = QColor(Styles.Colors.SecondaryBackground)
        self.cached_border_color     = QColor(Styles.Colors.GlassBorder)
        self.cached_text_color       = QColor(Qt.GlobalColor.white)

        self.move(160, 160)
        self.resize(1, 1)

    # Geometry Helpers

    def clamp_to_bounds(
            self,
            x_px:      int,
            y_px:      int,
            width_px:  int,
            height_px: int
        ) -> tuple[int, int]:

        parent = self.parent()

        if parent is not None:
            bounds_widget = parent.viewport() if isinstance(parent, QAbstractScrollArea) else parent
            bounds_rect   = bounds_widget.rect()
            top_left      = bounds_widget.mapTo(parent, bounds_rect.topLeft())

            min_x = top_left.x()
            max_x = max(min_x, top_left.x() + bounds_rect.width() - width_px)
            min_y = top_left.y()
            max_y = max(min_y, top_left.y() + bounds_rect.height() - height_px)

            return max(min_x, min(x_px, max_x)), max(min_y, min(y_px, max_y))

        screen = QGuiApplication.screenAt(QPoint(x_px, y_px)) or QGuiApplication.primaryScreen()

        if screen is None:
            return x_px, y_px

        bounds_rect = screen.availableGeometry()

        min_x = bounds_rect.left()
        max_x = max(min_x, bounds_rect.right() - width_px + 1)
        min_y = bounds_rect.top()
        max_y = max(min_y, bounds_rect.bottom() - height_px + 1)

        return max(min_x, min(x_px, max_x)), max(min_y, min(y_px, max_y))

    def map_and_clamp_global_position(
            self,
            x_px:      int,
            y_px:      int,
            width_px:  int,
            height_px: int
        ) -> tuple[int, int]:

        parent = self.parent()

        if parent is None:
            return self.clamp_to_bounds(
                x_px,
                y_px,
                width_px,
                height_px
            )

        parent_position = parent.mapFromGlobal(QPoint(x_px, y_px))

        return self.clamp_to_bounds(
            parent_position.x(),
            parent_position.y(),
            width_px,
            height_px
        )

    def morph_to_rectangle(self, target_rectangle: QRect) -> None:
        if target_rectangle == self.target_rectangle:
            return

        should_snap           = self.target_rectangle.isNull() or (not self.isVisible() and not self.is_hiding)
        self.target_rectangle = target_rectangle

        if should_snap:
            self.rectangle_handle.stop_targeting()
            self.rectangle_handle.set_base(target_rectangle)
            return

        self.rectangle_handle.set_target(
            value           = target_rectangle,
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def apply_current_geometry(self, geometry: QRect | None = None) -> None:
        active_geometry = geometry if geometry is not None else self.rectangle_handle.value

        if active_geometry.isNull():
            return

        width_px  = active_geometry.width()
        height_px = active_geometry.height()
        target_x  = active_geometry.x() + self.position_offset.x()
        target_y  = active_geometry.y() + self.position_offset.y()

        clamped_x, clamped_y = self.clamp_to_bounds(
            target_x,
            target_y,
            width_px,
            height_px
        )

        self.move(clamped_x, clamped_y)
        self.resize(active_geometry.size())
        self.update()

    # Painting

    def draw_popup_surface(
            self,
            painter:      QPainter,
            alpha:        int,
            border_width: float = 0.0
        ) -> None:

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        background_color = QColor(self.cached_background_color)
        background_color.setAlpha(alpha)
        painter.setBrush(background_color)

        if border_width > 0.0:
            border_color = QColor(self.cached_border_color)
            border_color.setAlpha(alpha)
            painter.setPen(QPen(border_color, border_width))

            half_stroke = border_width * 0.5
            surface     = QRectF(self.rect()).adjusted(
                half_stroke,
                half_stroke,
                -half_stroke,
                -half_stroke
            )
            painter.drawRoundedRect(surface, self.corner_radius, self.corner_radius)
            
            return

        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(self.rect(), self.corner_radius, self.corner_radius)

    # Animation Callbacks

    def on_geometry_updated(self, geometry: QRect) -> None:
        self.apply_current_geometry(geometry)

    def on_opacity_updated(self, opacity: float) -> None:
        self.update()

    def on_hide_finished(self) -> None:
        if not self.is_hiding:
            return

        self.is_hiding = False
        super().hide()

    # Visibility Control

    def fade_in(self) -> None:
        self.is_hiding = False

        self.opacity_handle.play_curve(
            keyframes       = [(0.0, float(self.opacity_handle.value)), (1.0, 1.0)],
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def fade_out(self) -> None:
        self.is_hiding = True

        self.opacity_handle.play_curve(
            keyframes       = [(0.0, float(self.opacity_handle.value)), (1.0, 0.0)],
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_hide_finished
        )

    def show(self) -> None:
        if not self.isVisible() or self.is_hiding:
            self.fade_in()

        super().show()
        self.raise_()

    def hide(self) -> None:
        self.fade_out()

    def cleanup(self) -> None:
        super().hide()
        self.deleteLater()

# Keybind Popup

class KeybindPopupWidget(PopupAnimationMixin, Lifecycle.LoomAnimationMixin, QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.init_popup(padding_px = 6, corner_radius = 8.0)

        self.active_widget     = None
        self.tracked_widgets   = WeakSet()
        self.button_text       = ""
        self.source_rect       = QRectF()
        self.destination_rect  = QRectF()
        self.current_rect      = QRectF()
        self.surface_origin    = QPointF(0.0, 0.0)
        self.source_text       = ""
        self.destination_text  = ""
        self.current_progress  = 1.0
        self.dismiss_token     = 0
        self.shake_engine_held = False
        self.shake_started_at  = 0.0
        self.shake_last_at     = 0.0
        self.shake_gain        = 0.0
        self.shake_offset      = QPointF(0.0, 0.0)
        self.shake_phases      = (0.0, 0.0, 0.0, 0.0)
        self.shake_margin_px   = int(math.ceil(Constants.SHAKE_RADIUS_PX)) + 1

        self.morph_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "morph",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_morph_updated
        )

        self.leave_hide_timer = Timing.Timer(
            interval    = 120,
            callback    = self.hide,
            single_shot = True,
            parent      = self
        )

    # Host Window

    def attach_to_window(self, host_window: QWidget) -> None:
        if self.parent() is host_window:
            return

        QWidget.hide(self)

        self.dismiss_token    += 1
        self.is_hiding         = False
        self.active_widget     = None
        self.source_rect       = QRectF()
        self.destination_rect  = QRectF()
        self.current_rect      = QRectF()

        self.setParent(host_window)

    def release_from_host(self) -> None:
        QWidget.hide(self)

        self.dismiss_token += 1
        self.is_hiding      = False
        self.active_widget  = None

        self.setParent(None)

    # Painting

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.current_rect.isNull():
            return

        painter       = QPainter(self)
        alpha_channel = int(max(0.0, min(1.0, float(self.opacity_handle.value))) * 255)

        surface       = QRectF(
            self.surface_origin.x() + self.shake_offset.x(),
            self.surface_origin.y() + self.shake_offset.y(),
            self.current_rect.width(),
            self.current_rect.height()
        )

        self.draw_surface(painter, surface, alpha_channel)

        painter.setClipRect(surface)
        painter.setFont(self.font)

        if self.source_text == self.destination_text:
            self.draw_label(
                painter,
                surface,
                self.destination_text,
                1.0,
                alpha_channel
            )
            return

        source_ratio      = max(0.0, 1.0 - self.current_progress * 2.0)
        destination_ratio = max(0.0, self.current_progress * 2.0 - 1.0)

        self.draw_label(
            painter,
            surface,
            self.source_text,
            source_ratio,
            alpha_channel
        )
        self.draw_label(
            painter,
            surface,
            self.destination_text,
            destination_ratio,
            alpha_channel
        )

    def draw_surface(
            self,
            painter: QPainter,
            surface: QRectF,
            alpha:   int
        ) -> None:

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        background_color = QColor(self.cached_background_color)
        background_color.setAlpha(alpha)

        border_color = QColor(self.cached_border_color)
        border_color.setAlpha(alpha)

        half_stroke = Constants.BORDER_WIDTH_PX * 0.5

        painter.setBrush(background_color)
        painter.setPen(QPen(border_color, Constants.BORDER_WIDTH_PX))

        painter.drawRoundedRect(
            surface.adjusted(
                half_stroke,
                half_stroke,
                -half_stroke,
                -half_stroke
            ),
            self.corner_radius,
            self.corner_radius
        )

    def draw_label(
            self,
            painter:       QPainter,
            surface:       QRectF,
            text:          str,
            ratio:         float,
            alpha_channel: int
        ) -> None:

        if not text or ratio <= 0.0:
            return

        text_color = QColor(self.cached_text_color)
        text_color.setAlpha(int(alpha_channel * ratio))

        painter.setPen(text_color)
        painter.drawText(surface, Qt.AlignmentFlag.AlignCenter, text)

    # Geometry

    def layout_for_text(self, text: str) -> tuple[int, int]:
        metrics     = QFontMetrics(self.font)
        text_width  = metrics.horizontalAdvance(text)
        text_height = metrics.height()
        side_px     = max(28, text_height + self.padding_px * 2)
        width_px    = max(side_px, text_width + self.padding_px * 2 + 4)

        return width_px, side_px

    def resolve_button_rect(self, target_widget: QWidget) -> QRect:
        host_window = self.parent()
        top_left    = host_window.mapFromGlobal(target_widget.mapToGlobal(QPoint(0, 0)))

        return QRect(top_left, target_widget.size())

    def resolve_live_button_rect(self) -> QRect | None:
        if self.active_widget is None or self.parent() is None:
            return None

        try:
            if not self.active_widget.isVisible():
                return None

            return self.resolve_button_rect(self.active_widget)

        except RuntimeError:
            return None

    def resolve_button_text(self, target_widget: QWidget) -> str:
        getter = getattr(target_widget, "text", None)

        if not callable(getter):
            return ""

        value = getter()

        return value if isinstance(value, str) else ""

    def resolve_popup_rect(
            self,
            button_rect: QRect,
            width_px:    int,
            height_px:   int
        ) -> QRect:

        desired_x = button_rect.center().x() - width_px // 2
        desired_y = button_rect.top() - height_px - Constants.ANCHOR_GAP_PX

        if desired_y < 0:
            desired_y = button_rect.bottom() + 1 + Constants.ANCHOR_GAP_PX

        clamped_x, clamped_y = self.clamp_to_bounds(
            desired_x,
            desired_y,
            width_px,
            height_px
        )

        return QRect(
            clamped_x,
            clamped_y,
            width_px,
            height_px
        )

    def interpolate_rectangle(
            self,
            first:    QRect | QRectF,
            second:   QRect | QRectF,
            progress: float
        ) -> QRectF:

        return QRectF(
            first.x()               + (second.x()      - first.x())      * progress,
            first.y()               + (second.y()      - first.y())      * progress,
            max(1.0, first.width()  + (second.width()  - first.width())  * progress),
            max(1.0, first.height() + (second.height() - first.height()) * progress)
        )

    def apply_geometry(self, progress: float | None = None) -> None:
        active_progress       = self.morph_handle.value if progress is None else progress
        active_progress       = max(0.0, min(1.0, float(active_progress)))
        self.current_progress = active_progress

        if self.source_rect.isNull() or self.destination_rect.isNull():
            return

        margin_px         = self.shake_margin_px
        self.current_rect = self.interpolate_rectangle(self.source_rect, self.destination_rect, active_progress)
        outer_rect        = self.current_rect.adjusted(
            -margin_px,
            -margin_px,
            margin_px,
            margin_px
        ).toAlignedRect()

        self.surface_origin = QPointF(
            self.current_rect.x() - outer_rect.x(),
            self.current_rect.y() - outer_rect.y()
        )

        self.setGeometry(outer_rect)
        self.update()

    # Morph

    def displayed_text(self) -> str:
        return self.destination_text if self.current_progress >= 0.5 else self.source_text

    def begin_morph(
            self,
            source_rect:      QRect | QRectF,
            destination_rect: QRect | QRectF,
            source_text:      str,
            destination_text: str,
            finished:         object | None = None
        ) -> None:

        self.source_rect      = source_rect
        self.destination_rect = destination_rect
        self.source_text      = source_text
        self.destination_text = destination_text

        self.morph_handle.play_curve(
            keyframes       = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms     = Constants.MORPH_DURATION_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = finished
        )

        self.apply_geometry(0.0)

    def present(
            self,
            origin_rect: QRect,
            popup_rect:  QRect,
            origin_text: str,
            popup_text:  str
        ) -> None:

        was_hiding          = self.is_hiding
        self.is_hiding      = False
        self.dismiss_token += 1

        if self.isVisible():
            self.begin_morph(
                self.current_rect,
                popup_rect,
                self.displayed_text(),
                popup_text
            )

            if was_hiding:
                self.fade_in_popup(float(self.opacity_handle.value))

            self.start_shake()
            
            return

        self.begin_morph(
            origin_rect,
            popup_rect,
            origin_text,
            popup_text
        )
        
        super(PopupAnimationMixin, self).show()
        
        self.raise_()
        self.fade_in_popup(0.0)
        self.start_shake()

    def fade_in_popup(self, start_value: float) -> None:
        self.opacity_handle.play_curve(
            keyframes       = [(0.0, start_value), (1.0, 1.0)],
            duration_ms     = max(1, Constants.FADE_IN_DURATION_MS),
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def fade_out_popup(self, token: int) -> None:
        self.opacity_handle.play_curve(
            keyframes       = [(0.0, float(self.opacity_handle.value)), (1.0, 0.0)],
            duration_ms     = Constants.FADE_OUT_DURATION_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = lambda: self.on_fade_out_finished(token)
        )

    def on_morph_updated(self, progress: float) -> None:
        self.apply_geometry(progress)

    def on_morph_back_finished(self, token: int) -> None:
        if token != self.dismiss_token or not self.is_hiding:
            return

        self.fade_out_popup(token)

    def on_fade_out_finished(self, token: int) -> None:
        if token != self.dismiss_token:
            return

        self.on_hide_finished()

    def on_hide_finished(self) -> None:
        self.stop_shake()
        self.active_widget = None
        super().on_hide_finished()

    # Shake

    def start_shake(self) -> None:
        if self.shake_engine_held:
            return

        self.shake_engine_held = True
        self.shake_started_at  = time.perf_counter()
        self.shake_last_at     = 0.0
        self.shake_phases      = tuple(random.uniform(0.0, math.tau) for _ in range(4))

        LoomEngine.ui_engine.acquire()
        LoomEngine.ui_engine.updated.connect(self.on_shake_tick)

    def stop_shake(self) -> None:
        if self.shake_engine_held:
            self.shake_engine_held = False

            LoomEngine.ui_engine.updated.disconnect(self.on_shake_tick)
            LoomEngine.ui_engine.release()

        self.shake_gain    = 0.0
        self.shake_offset  = QPointF(0.0, 0.0)
        self.shake_last_at = 0.0

    def on_shake_tick(self) -> None:
        if not self.isVisible():
            self.stop_shake()
            return

        if not self.is_hiding and self.resolve_live_button_rect() is None:
            self.hide()
            return

        now                = time.perf_counter()
        delta_s            = min(0.05, now - self.shake_last_at) if self.shake_last_at > 0.0 else 0.0
        self.shake_last_at = now

        arrived          = self.current_progress >= 0.98 and not self.is_hiding
        target_gain      = 1.0 if arrived else 0.0
        blend            = 1.0 - math.exp(-delta_s / Constants.SHAKE_SMOOTHING_S)
        self.shake_gain += (target_gain - self.shake_gain) * blend

        elapsed                                            = now - self.shake_started_at
        phase_a, phase_b, phase_c, phase_d                 = self.shake_phases
        frequency_a, frequency_b, frequency_c, frequency_d = Constants.SHAKE_FREQUENCIES_HZ
        radius_px                                          = Constants.SHAKE_RADIUS_PX * self.shake_gain

        offset_x = radius_px * (
            0.65 * math.sin(math.tau * frequency_a * elapsed + phase_a) +
            0.35 * math.sin(math.tau * frequency_b * elapsed + phase_b)
        )

        offset_y = radius_px * (
            0.65 * math.sin(math.tau * frequency_c * elapsed + phase_c) +
            0.35 * math.sin(math.tau * frequency_d * elapsed + phase_d)
        )

        self.shake_offset = QPointF(offset_x, offset_y)
        self.update()

    # Visibility Control

    def show(self) -> None:
        super(PopupAnimationMixin, self).show()
        self.raise_()

    def hide(self) -> None:
        if not self.isVisible() or self.is_hiding:
            return

        self.is_hiding      = True
        self.dismiss_token += 1

        token       = self.dismiss_token
        button_rect = self.resolve_live_button_rect()

        if button_rect is None:
            self.fade_out_popup(token)
            return

        self.begin_morph(
            self.current_rect,
            button_rect,
            self.displayed_text(),
            self.button_text,
            lambda: self.on_morph_back_finished(token)
        )

    def hideEvent(self, event: QHideEvent) -> None:
        self.stop_shake()
        self.leave_hide_timer.stop()
        super().hideEvent(event)

    # Keybind Resolution

    def resolve_keybind(
            self,
            target_widget: QWidget,
            fallback_text: str | None = None
        ) -> str | None:

        if target_widget.property("keybind_text"):
            return str(target_widget.property("keybind_text"))

        get_keybind = getattr(target_widget, "get_keybind", None)

        if callable(get_keybind):
            resolved = get_keybind()

            if resolved:
                return resolved

        if isinstance(target_widget, QAbstractButton):
            shortcut = target_widget.shortcut()

            if not shortcut.isEmpty():
                return shortcut.toString(QKeySequence.SequenceFormat.NativeText)

        for action in target_widget.actions():
            action_shortcut = action.shortcut()

            if not action_shortcut.isEmpty():
                return action_shortcut.toString(QKeySequence.SequenceFormat.NativeText)

        return fallback_text

    def ensure_unhover_tracking(self, target_widget: QWidget) -> None:
        if target_widget in self.tracked_widgets:
            return

        self.tracked_widgets.add(target_widget)

        unhovered_signal = getattr(target_widget, "unhovered", None)

        if unhovered_signal is not None:
            unhovered_signal.connect(self.handle_unhover)

        weak_self   = ref(self)
        weak_target = ref(target_widget)

        def on_target_destroyed() -> None:
            popup  = weak_self()
            target = weak_target()

            if popup is not None and target is not None:
                popup.on_tracked_widget_destroyed(target)

        target_widget.installEventFilter(self)
        target_widget.destroyed.connect(on_target_destroyed)

    def eventFilter(
            self,
            target_object: QObject,
            event:         QEvent
        ) -> bool:

        if target_object is not self.active_widget:
            return super().eventFilter(target_object, event)

        if not self.is_active_popup():
            return super().eventFilter(target_object, event)

        if event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.Wheel
        ):
            self.hide()

        return super().eventFilter(target_object, event)

    def on_tracked_widget_destroyed(self, target_widget: QWidget) -> None:
        if self.active_widget is not target_widget:
            return

        self.active_widget = None
        self.hide()

    # Slots

    def handle_hover(
            self,
            fallback_text: str     | None = None,
            target_widget: QWidget | None = None
        ) -> None:

        widget = target_widget or self.sender()

        if not isinstance(widget, QWidget):
            return

        self.ensure_unhover_tracking(widget)
        self.leave_hide_timer.stop()

        if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return

        if not self.is_active_popup():
            return

        keybind_text = self.resolve_keybind(widget, fallback_text)

        if keybind_text:
            self.show_for_widget(widget, keybind_text)

    def handle_long_hover(
            self,
            fallback_text: str     | None = None,
            target_widget: QWidget | None = None
        ) -> None:

        widget = target_widget or self.sender()

        if not isinstance(widget, QWidget):
            return

        self.ensure_unhover_tracking(widget)
        self.leave_hide_timer.stop()

        if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return

        keybind_text = self.resolve_keybind(widget, fallback_text)

        if keybind_text:
            self.show_for_widget(widget, keybind_text)

    def handle_unhover(self) -> None:
        self.schedule_hide()

    # API

    def is_active_popup(self) -> bool:
        return self.isVisible() and not self.is_hiding

    def schedule_hide(self) -> None:
        self.leave_hide_timer.start()

    def show_for_widget(
            self,
            target_widget: QWidget,
            fallback_text: str | None = None
        ) -> None:

        resolved_text = self.resolve_keybind(target_widget, fallback_text)

        if not resolved_text:
            return

        self.attach_to_window(target_widget.window())

        width_px, height_px = self.layout_for_text(resolved_text)
        button_rect         = self.resolve_button_rect(target_widget)
        popup_rect          = self.resolve_popup_rect(button_rect, width_px, height_px)

        is_settled = (
            self.is_active_popup()                and
            self.active_widget is target_widget   and
            self.destination_rect == popup_rect   and
            self.destination_text == resolved_text
        )

        if is_settled:
            return

        self.active_widget = target_widget
        self.button_text   = self.resolve_button_text(target_widget)

        self.present(
            button_rect,
            popup_rect,
            self.button_text,
            resolved_text
        )

# Keybind Popup Controller

class KeybindPopup:
    def __init__(self) -> None:
        self.popup_widget = None

    def is_widget_alive(self) -> bool:
        if self.popup_widget is None:
            return False

        return not (
            sip.isdeleted(self.popup_widget) or
            sip.isdeleted(self.popup_widget.leave_hide_timer)
        )

    def ensure_widget(self) -> KeybindPopupWidget | None:
        if self.is_widget_alive():
            return self.popup_widget

        if QGuiApplication.instance() is None:
            return None

        self.popup_widget = KeybindPopupWidget()

        return self.popup_widget

    def parent(self) -> QWidget | None:
        if not self.is_widget_alive():
            return None

        return self.popup_widget.parent()

    def is_active_popup(self) -> bool:
        if not self.is_widget_alive():
            return False

        return self.popup_widget.is_active_popup()

    def release_from_host(self) -> None:
        if not self.is_widget_alive():
            return

        self.popup_widget.release_from_host()

    def hide(self) -> None:
        if not self.is_widget_alive():
            return

        self.popup_widget.hide()

    def schedule_hide(self) -> None:
        if not self.is_widget_alive():
            return

        self.popup_widget.schedule_hide()

    def handle_hover(
            self,
            fallback_text: str | None     = None,
            target_widget: QWidget | None = None
        ) -> None:

        widget = self.ensure_widget()

        if widget is not None:
            widget.handle_hover(fallback_text, target_widget)

    def handle_long_hover(
            self,
            fallback_text: str | None     = None,
            target_widget: QWidget | None = None
        ) -> None:

        widget = self.ensure_widget()

        if widget is not None:
            widget.handle_long_hover(fallback_text, target_widget)

    def handle_unhover(self) -> None:
        if not self.is_widget_alive():
            return

        self.popup_widget.handle_unhover()

    def show_for_widget(
            self,
            target_widget: QWidget,
            fallback_text: str | None = None
        ) -> None:

        widget = self.ensure_widget()

        if widget is not None:
            widget.show_for_widget(target_widget, fallback_text)

    def __getattr__(self, name: str) -> object:
        widget = self.ensure_widget()

        if widget is None:
            raise AttributeError(name)

        return getattr(widget, name)

# Tooltip

class Tooltip(PopupAnimationMixin, Lifecycle.LoomAnimationMixin, QWidget):
    def __init__(self, conductor: object) -> None:
        super().__init__(conductor)

        self.conductor       = conductor
        self.is_hide_planned = False

        self.init_popup(padding_px = 7, corner_radius = 6.5)

    # Painting

    def paintEvent(self, event: QPaintEvent) -> None:
        painter       = QPainter(self)
        alpha_channel = int(self.opacity_handle.value * 255)

        self.draw_popup_surface(painter, alpha_channel)

        text_color = QColor(self.cached_text_color)
        text_color.setAlpha(alpha_channel)

        painter.setPen(text_color)
        painter.setFont(self.font)
        painter.translate(self.padding_px, self.padding_px)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft, self.text)

    # Helpers

    def layout_for_text(self, text: str) -> tuple[int, int]:
        metrics        = QFontMetrics(self.font)
        text_rectangle = metrics.boundingRect(
            0,
            0,
            700,
            1000,
            Qt.TextFlag.TextWordWrap,
            text
        )

        width_px  = text_rectangle.width()  + self.padding_px * 2
        height_px = text_rectangle.height() + self.padding_px * 2

        return width_px, height_px

    def compute_top_left(
            self,
            position: QPoint,
            width_px: int
        ) -> tuple[int, int]:

        desired_x_px = position.x() - width_px // 2
        desired_y_px = position.y() + 5

        return desired_x_px, desired_y_px

    def calculate_position(
            self,
            target_item:        object = None,
            attach_to_selected: bool   = False
        ) -> QPoint:

        viewport = self.conductor.viewport()

        if not target_item and attach_to_selected:
            selected_items = self.conductor.scene.selectedItems()
            target_item    = selected_items[0] if selected_items else None

        if not target_item:
            return viewport.mapToGlobal(viewport.rect().center())

        bounding_box   = target_item.boundingRect()
        bottom_center  = QPointF(bounding_box.center().x(), bounding_box.bottom())
        scene_position = target_item.mapToScene(bottom_center)
        view_position  = self.conductor.mapFromScene(scene_position)

        view_x_px = view_position.x()
        view_y_px = view_position.y() + 10

        return viewport.mapToGlobal(QPoint(int(round(view_x_px)), int(round(view_y_px))))

    # API

    def show_text(
            self,
            text:      str,
            position:  QPoint,
            auto_hide: bool = False
        ) -> None:

        if auto_hide:
            self.is_hiding = False
            self.manual_hide_timer.stop()
            self.manual_hide_timer.start()

        width_px, height_px = self.layout_for_text(text)
        x_px, y_px          = self.compute_top_left(position, width_px)
        x_px, y_px          = self.map_and_clamp_global_position(
            x_px,
            y_px,
            width_px,
            height_px
        )

        self.text = text
        self.morph_to_rectangle(QRect(
            x_px,
            y_px,
            width_px,
            height_px
        ))
        self.show()
        self.update()

    def show_tooltip_at(
            self,
            text:               str,
            target_item:        object = None,
            plan_hide:          bool   = False,
            attach_to_selected: bool   = False
        ) -> None:

        self.is_hide_planned = plan_hide
        
        self.show_text(
            text,
            self.calculate_position(target_item, attach_to_selected),
            plan_hide
        )

    def hide_tooltip(self) -> None:
        if not self.is_hide_planned:
            self.hide()

    def show_hover_tooltip(self, item: object) -> None:
        glyph = self.conductor.composition.get_glyph(item.glyph_id)

        if glyph is None:
            return

        effect_name = f"Effect: {glyph['effect']['name']}" if "effect" in glyph else "No effect"
        brightness  = glyph["brightness"] if "brightness" in glyph else 0

        information = [
            f"Start: {glyph['start']} ms",
            f"Duration: {glyph['duration']} ms",
            f"Brightness: {brightness}%",
            effect_name
        ]

        self.show_tooltip_at("\n".join(information), item, attach_to_selected = True)

keybind_popup = KeybindPopup()