from __future__ import annotations

import math

from PyQt6.QtCore import (
    Qt,
    QSize,
    QEvent,
    QRectF,
    QObject,
    QPointF,
    QElapsedTimer
)

from PyQt6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QCursor,
    QPainter,
    QHideEvent,
    QShowEvent,
    QMouseEvent,
    QPaintEvent,
    QWheelEvent,
    QResizeEvent,
    QLinearGradient
)

from PyQt6.QtWidgets import (
    QFrame,
    QWidget,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QApplication
)

from System.Common import (
    Styles,
    Constants
)

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Content Canvas

class ContentCanvas(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.layout_manager = QVBoxLayout(self)
        self.layout_manager.setContentsMargins(
            0,
            0,
            0,
            0
        )
        self.layout_manager.setSpacing(12)
        self.layout_manager.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

    def sizeHint(self) -> QSize:
        size_hint = self.layout_manager.sizeHint()

        return QSize(size_hint.width(), size_hint.height())

# Fade Overlay Widget

class FadeOverlay(Lifecycle.LoomAnimationMixin, QWidget):
    def __init__(
            self,
            color:             QColor,
            is_top_positioned: bool,
            parent:            QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.overlay_color     = color
        self.is_top_positioned = is_top_positioned
        self.target_opacity    = 0.0
        self.cached_height_px  = -1
        self.gradient_brush    = QBrush()

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "opacity",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_opacity_changed
        )

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.hide()

    def on_opacity_changed(self, value: float) -> None:
        self.update()

    def fade_to(self, should_be_visible: bool) -> None:
        target_opacity = 1.0 if should_be_visible else 0.0

        if self.target_opacity == target_opacity:
            return

        self.target_opacity = target_opacity
        current_opacity     = float(self.opacity_handle.value)

        if should_be_visible:
            self.show()

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, current_opacity), (1.0, target_opacity)],
            duration_ms                = 175,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            finished                   = None if should_be_visible else self.hide
        )

    def rebuild_gradient_brush(self) -> None:
        height_px             = self.height()
        self.cached_height_px = height_px
        gradient              = QLinearGradient(
            0,
            0,
            0,
            height_px
        )
        opaque_color          = QColor(self.overlay_color)
        transparent_color     = QColor(self.overlay_color)

        opaque_color.setAlpha(255)
        transparent_color.setAlpha(0)

        if self.is_top_positioned:
            gradient.setColorAt(0, opaque_color)
            gradient.setColorAt(1, transparent_color)

        else:
            gradient.setColorAt(0, transparent_color)
            gradient.setColorAt(1, opaque_color)

        self.gradient_brush = QBrush(gradient)

    def paintEvent(self, event: QPaintEvent) -> None:
        opacity = float(self.opacity_handle.value)

        if opacity <= 0.001:
            return

        if self.cached_height_px != self.height():
            self.rebuild_gradient_brush()

        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setOpacity(opacity)
        painter.setBrush(self.gradient_brush)
        painter.drawRect(self.rect())

# Elastic Scroll Area

class ElasticScrollArea(Lifecycle.LoomAnimationMixin, QScrollArea):
    def __init__(
            self,
            parent:      QWidget | None = None,
            fade_color:  QColor | None  = None,
            fade_height: int            = 40
        ) -> None:

        super().__init__(parent)

        self.raw_scroll_position      = 0.0
        self.velocity_speed           = 0.0
        self.current_overscroll_inset = 0.0
        self.current_overscroll_y_px  = 0.0
        self.last_canvas_y_px         = 0
        self.overscroll_snapshot      = None
        self.scrolling_is_active      = False
        self.animation_connected      = False
        self.fade_height              = fade_height
        self.tick_elapsed_timer       = QElapsedTimer()

        self.refresh_scroll_settings()

        self.setStyleSheet(Styles.Other.Transparent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.setup_canvas()
        self.setup_fades(fade_color)
        self.setup_timers()
        self.viewport().installEventFilter(self)

    # Setup

    def setup_canvas(self) -> None:
        self.canvas         = ContentCanvas(self.viewport())
        self.layout_manager = self.canvas.layout_manager

    def setup_fades(self, fade_color: QColor | None) -> None:
        if fade_color is None:
            self.top_fade    = None
            self.bottom_fade = None

            return

        self.top_fade    = FadeOverlay(fade_color, True, self)
        self.bottom_fade = FadeOverlay(fade_color, False, self)

    def setup_timers(self) -> None:
        self.idle_timer = Timing.Timer(
            interval    = Constants.USER_SCROLL_IDLE_TIMEOUT,
            callback    = self.handle_scroll_finished,
            single_shot = True,
            parent      = self
        )

    def refresh_scroll_settings(self) -> None:
        settings                        = Constants.current_settings
        elasticity_percent              = settings.get("overscroll_elasticity_percent",   100.0)
        elasticity_factor               = max(0.0, elasticity_percent / 100.0)
        inertia_percent                 = settings.get("inertia_deceleration_percent",    100.0)
        stiffness_percent               = settings.get("scroll_spring_stiffness_percent", 100.0)
        damping_percent                 = settings.get("scroll_spring_damping_percent",   100.0)
        damping_rate                    = max(0.01, min(0.95, 0.50 * (damping_percent / 100.0)))

        self.scroll_sensitivity         = 0.175 * (settings["wheel_scroll_sensitivity_percent"] / 100.0)
        self.overscroll_resistance_base = 600.0 * elasticity_factor
        self.overscroll_maximum_shrink  = 0.12 * min(1.5, elasticity_factor)
        self.inertia_deceleration_rate  = 0.93 * (inertia_percent / 100.0)
        self.spring_stiffness           = 0.08 * (stiffness_percent / 100.0)
        self.spring_damping_factor      = 1.0 - damping_rate

    # Widget Management

    def add_widget(self, widget: QWidget) -> None:
        self.layout_manager.addWidget(widget)

    @classmethod
    def wrap_widgets_if_needed(
            cls,
            parent:         QWidget,
            target_layout:  QVBoxLayout,
            widgets:        list[QWidget],
            maximum_height: int,
            fade_color:     QColor | None = None
        ) -> ElasticScrollArea | None:

        content_height = sum(
            max(
                widget.sizeHint().height(),
                widget.minimumSizeHint().height(),
                widget.minimumHeight()
            )
            for widget in widgets
        )

        content_height += max(0, len(widgets) - 1) * max(0, target_layout.spacing())

        if content_height <= maximum_height:
            for widget in widgets:
                target_layout.addWidget(widget)

            return None

        scroll_area = cls(parent, fade_color)
        scroll_area.setFixedHeight(max(1, maximum_height))

        for widget in widgets:
            scroll_area.add_widget(widget)

        target_layout.addWidget(scroll_area)

        return scroll_area

    def get_required_width(self) -> int:
        maximum_width_px = 0

        for index in range(self.layout_manager.count()):
            layout_item = self.layout_manager.itemAt(index)
            widget      = layout_item.widget() if layout_item else None

            if not widget:
                continue

            hint = widget.sizeHint()

            if hint.width() > maximum_width_px:
                maximum_width_px = hint.width()

        return max(maximum_width_px, 400)

    # Events

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        self.update_canvas_geometry()
        self.update_fade_geometry()

        limit_px                 = self.calculate_maximum_scroll()
        self.raw_scroll_position = max(0.0, min(limit_px, self.raw_scroll_position))

        self.apply_content_position()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)

        self.update_canvas_geometry()
        self.update_fade_geometry()
        self.update_fade_visibility()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.animation_connected:
            self.refresh_scroll_settings()

        delta_y     = event.angleDelta().y()
        limit_px    = self.calculate_maximum_scroll()
        resistance  = self.calculate_resistance(limit_px, float(delta_y))
        sensitivity = self.scroll_sensitivity

        self.velocity_speed     -= (delta_y * sensitivity / 8.0) * resistance
        self.scrolling_is_active = True

        self.idle_timer.start(Constants.USER_SCROLL_IDLE_TIMEOUT)
        self.start_scroll_animation()

        event.accept()

    def hideEvent(self, event: QHideEvent) -> None:
        self.stop_scroll_animation()
        self.reset_overscroll_visuals()
        super().hideEvent(event)

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if watched is self.viewport() and event.type() == QEvent.Type.Paint and self.current_overscroll_inset > 0.05:
            self.paint_overscroll_viewport()
            return True

        return super().eventFilter(watched, event)

    # Overscroll Rendering

    def reset_overscroll_visuals(self) -> None:
        if self.current_overscroll_inset <= 0.0 and self.overscroll_snapshot is None:
            return

        self.current_overscroll_inset = 0.0
        self.overscroll_snapshot      = None

        self.canvas.move(0, self.canvas.y())
        self.viewport().update()

    def ensure_overscroll_snapshot(
            self,
            width_px:    int,
            height_px:   int,
            pixel_ratio: float
        ) -> QImage:

        image_width_px  = max(1, int(round(width_px * pixel_ratio)))
        image_height_px = max(1, int(round(height_px * pixel_ratio)))

        if (
            self.overscroll_snapshot is not None
            and self.overscroll_snapshot.width() == image_width_px
            and self.overscroll_snapshot.height() == image_height_px
            and abs(self.overscroll_snapshot.devicePixelRatioF() - pixel_ratio) < 0.001
        ):
            self.overscroll_snapshot.fill(Qt.GlobalColor.transparent)
            return self.overscroll_snapshot

        snapshot = QImage(image_width_px, image_height_px, QImage.Format.Format_ARGB32_Premultiplied)
        snapshot.setDevicePixelRatio(pixel_ratio)
        snapshot.fill(Qt.GlobalColor.transparent)

        self.overscroll_snapshot = snapshot

        return snapshot

    def paint_overscroll_viewport(self) -> None:
        viewport_width_px  = self.viewport().width()
        viewport_height_px = self.viewport().height()
        canvas_width_px    = self.canvas.width()
        canvas_height_px   = self.canvas.height()

        if viewport_width_px <= 0 or viewport_height_px <= 0 or canvas_width_px <= 0 or canvas_height_px <= 0:
            return

        y_offset          = self.current_overscroll_y_px
        visible_top_px    = max(0, int(math.floor(-y_offset)))
        visible_bottom_px = min(canvas_height_px, int(math.ceil(float(viewport_height_px) - y_offset)))

        if visible_bottom_px <= visible_top_px:
            return

        buffer_height_px = min(canvas_height_px, viewport_height_px + 2)
        snapshot_top_px  = max(0, min(canvas_height_px - buffer_height_px, visible_top_px))
        pixel_ratio      = self.viewport().devicePixelRatioF()
        snapshot         = self.ensure_overscroll_snapshot(canvas_width_px, buffer_height_px, pixel_ratio)

        snapshot_painter = QPainter(snapshot)

        snapshot_painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.SmoothPixmapTransform
        )

        for child in self.canvas.children():
            if not isinstance(child, QWidget) or not child.isVisible():
                continue

            child_rect = child.geometry()

            if child_rect.bottom() < visible_top_px or child_rect.top() > visible_bottom_px:
                continue

            snapshot_painter.save()
            snapshot_painter.translate(child_rect.x(), child_rect.y() - snapshot_top_px)
            child.render(snapshot_painter)
            snapshot_painter.restore()

        snapshot_painter.end()

        target_width = max(1.0, float(viewport_width_px) - (self.current_overscroll_inset * 2.0))

        target_rect  = QRectF(
            self.current_overscroll_inset,
            y_offset + float(snapshot_top_px),
            target_width,
            float(buffer_height_px)
        )

        painter = QPainter(self.viewport())
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.SmoothPixmapTransform
        )
        painter.drawImage(target_rect, snapshot)

        painter.end()

    # Animation

    def start_scroll_animation(self) -> None:
        if self.animation_connected:
            return

        self.tick_elapsed_timer.restart()
        LoomEngine.ui_engine.updated.connect(self.process_animation_tick)
        self.animation_connected = True

    def stop_scroll_animation(self) -> None:
        if not self.animation_connected:
            return

        LoomEngine.ui_engine.updated.disconnect(self.process_animation_tick)
        self.animation_connected = False

    def process_animation_tick(self) -> None:
        elapsed_ms        = float(self.tick_elapsed_timer.restart())
        delta_ratio       = min(3.0, max(0.1, elapsed_ms / 16.0))
        limit_px          = self.calculate_maximum_scroll()
        previous_position = self.raw_scroll_position

        self.raw_scroll_position += self.velocity_speed * delta_ratio

        if not self.scrolling_is_active:
            if previous_position < 0.0 and self.raw_scroll_position >= 0.0:
                self.raw_scroll_position = 0.0
                self.velocity_speed      = 0.0

            elif previous_position > limit_px and self.raw_scroll_position <= limit_px:
                self.raw_scroll_position = limit_px
                self.velocity_speed      = 0.0

        overshoot_px = self.calculate_overshoot(limit_px)

        self.update_velocity(overshoot_px, delta_ratio)

        should_stop = (
            abs(self.velocity_speed) < 0.01 and
            abs(overshoot_px) < 0.1 and
            not self.scrolling_is_active
        )

        if should_stop:
            self.raw_scroll_position = max(0.0, min(limit_px, self.raw_scroll_position))
            self.apply_content_position(limit_px)
            self.stop_scroll_animation()
            return

        self.apply_content_position(limit_px)

    # Fades

    def update_fade_geometry(self) -> None:
        if self.top_fade is None or self.bottom_fade is None:
            return

        viewport_width_px = self.viewport().width()
        total_height_px   = self.height()

        self.top_fade.setGeometry(
            0,
            0,
            viewport_width_px,
            self.fade_height
        )
        self.bottom_fade.setGeometry(
            0,
            total_height_px - self.fade_height,
            viewport_width_px,
            self.fade_height
        )

        self.top_fade.raise_()
        self.bottom_fade.raise_()

    def update_fade_visibility(self, visual_y_px: float | None = None) -> None:
        if self.top_fade is None or self.bottom_fade is None:
            return

        if visual_y_px is None:
            limit_px    = self.calculate_maximum_scroll()
            visual_y_px = self.calculate_position(self.raw_scroll_position, limit_px)

        viewport_height_px = float(self.viewport().height())
        canvas_height_px   = float(self.canvas.height())
        content_top_px     = -visual_y_px
        content_bottom_px  = content_top_px + canvas_height_px

        can_scroll_up   = canvas_height_px > 0.0 and content_top_px < -1.0 and content_bottom_px > 0.0
        can_scroll_down = canvas_height_px > 0.0 and content_bottom_px > (viewport_height_px + 1.0) and content_top_px < viewport_height_px

        self.top_fade.fade_to(can_scroll_up)
        self.bottom_fade.fade_to(can_scroll_down)

    # Calculation

    def update_canvas_geometry(self) -> None:
        viewport_width_px = self.viewport().width()

        self.canvas.resize(viewport_width_px, self.canvas.height())
        self.layout_manager.activate()

        canvas_height_px = self.layout_manager.sizeHint().height()

        self.canvas.resize(viewport_width_px, canvas_height_px)

    def calculate_maximum_scroll(self) -> float:
        maximum_scroll_px = max(0, self.canvas.height() - self.viewport().height())

        return float(maximum_scroll_px)

    def handle_scroll_finished(self) -> None:
        self.scrolling_is_active = False

    def apply_content_position(self, limit_px: float | None = None) -> None:
        viewport_width_px   = self.viewport().width()
        limit_px            = self.calculate_maximum_scroll() if limit_px is None else limit_px
        raw_px              = self.raw_scroll_position
        visual_y_px         = self.calculate_position(raw_px, limit_px)
        visual_overshoot_px = self.calculate_visual_overshoot(visual_y_px, limit_px)
        inset_px            = self.calculate_overscroll_inset(viewport_width_px, visual_overshoot_px)
        new_y_px            = int(-visual_y_px)

        if inset_px > 0.05:
            self.current_overscroll_inset = inset_px
            self.current_overscroll_y_px  = -visual_y_px
            self.canvas.move(viewport_width_px + 100, new_y_px)
            self.viewport().update()

        else:
            was_overscrolling             = self.current_overscroll_inset > 0.05
            self.current_overscroll_inset = 0.0
            self.current_overscroll_y_px  = -visual_y_px
            self.overscroll_snapshot      = None
            self.canvas.move(0, new_y_px)

            if was_overscrolling:
                self.viewport().update()

        self.update_fade_visibility(visual_y_px)

        if new_y_px != self.last_canvas_y_px:
            self.last_canvas_y_px = new_y_px
            self.dispatch_scroll_mouse_move()

    def dispatch_scroll_mouse_move(self) -> None:
        if not self.isVisible():
            return

        window = self.window()

        if window is None or not window.isActiveWindow():
            return

        if QApplication.activePopupWidget() is not None:
            return

        global_pos   = QCursor.pos()
        viewport_pos = self.viewport().mapFromGlobal(global_pos)

        if not self.viewport().rect().contains(viewport_pos):
            return

        target_widget = QApplication.widgetAt(global_pos)

        if target_widget is None:
            return

        if target_widget is not self and not self.isAncestorOf(target_widget):
            return

        local_pos   = QPointF(target_widget.mapFromGlobal(global_pos))
        
        mouse_event = QMouseEvent(
            QEvent.Type.MouseMove,
            local_pos,
            QPointF(global_pos),
            Qt.MouseButton.NoButton,
            QApplication.mouseButtons(),
            QApplication.keyboardModifiers()
        )

        QApplication.sendEvent(target_widget, mouse_event)

    def calculate_overshoot(self, limit_px: float) -> float:
        if self.raw_scroll_position < 0.0:
            return self.raw_scroll_position

        elif self.raw_scroll_position > limit_px:
            return self.raw_scroll_position - limit_px

        return 0.0

    # Physics Calculations

    def calculate_resistance(
            self,
            limit_px:       float,
            scroll_delta_y: float = 0.0
        ) -> float:

        if 0.0 <= self.raw_scroll_position <= limit_px:
            return 1.0

        is_stretching_past_top    = self.raw_scroll_position < 0.0 and scroll_delta_y > 0.0
        is_stretching_past_bottom = self.raw_scroll_position > limit_px and scroll_delta_y < 0.0

        if not (is_stretching_past_top or is_stretching_past_bottom):
            return 1.75

        elif self.raw_scroll_position < 0.0:
            excess_px = abs(self.raw_scroll_position)

        else:
            excess_px = self.raw_scroll_position - limit_px

        if self.overscroll_resistance_base <= 0.0:
            return 0.0

        return max(0.05, 1.0 / (1.0 + excess_px / (self.overscroll_resistance_base * 0.5))) * 0.3

    def update_velocity(
            self,
            overshoot_px: float,
            delta_ratio:  float = 1.0
        ) -> None:

        if overshoot_px == 0.0:
            self.velocity_speed *= self.inertia_deceleration_rate ** delta_ratio

            return

        elif self.scrolling_is_active:
            self.velocity_speed *= 0.8 ** delta_ratio

            return

        spring_force         = -overshoot_px * self.spring_stiffness * delta_ratio
        self.velocity_speed += spring_force
        self.velocity_speed *= self.spring_damping_factor ** delta_ratio

    def calculate_position(
            self,
            raw_px:   float,
            limit_px: float
        ) -> float:

        if raw_px < 0.0:
            if self.overscroll_resistance_base <= 0.0:
                return 0.0

            return raw_px / (1.0 + abs(raw_px) / self.overscroll_resistance_base)

        elif raw_px > limit_px:
            if self.overscroll_resistance_base <= 0.0:
                return limit_px

            excess_px = raw_px - limit_px

            return limit_px + (excess_px / (1.0 + excess_px / self.overscroll_resistance_base))

        return raw_px

    def calculate_visual_overshoot(
            self,
            visual_y_px: float,
            limit_px:    float
        ) -> float:

        if visual_y_px < 0.0:
            return abs(visual_y_px)

        if visual_y_px > limit_px:
            return visual_y_px - limit_px

        return 0.0

    def calculate_overscroll_inset(
            self,
            viewport_width_px:   int,
            visual_overshoot_px: float
        ) -> float:

        if visual_overshoot_px <= 0.0 or viewport_width_px <= 0 or self.overscroll_maximum_shrink <= 0.0:
            return 0.0

        curve_scale_px = 90.0
        shrink_ratio   = self.overscroll_maximum_shrink * (visual_overshoot_px / (visual_overshoot_px + curve_scale_px))

        return float(viewport_width_px) * shrink_ratio * 0.5