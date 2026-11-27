from __future__ import annotations

from PyQt6.QtCore import (
    Qt,
    QSize,
    QElapsedTimer
)

from PyQt6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QHideEvent,
    QShowEvent,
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
    QVBoxLayout
)

from System.Common import (
    Dev,
    Styles,
    Constants
)

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Content Canvas

@Dev.track_ram
class ContentCanvas(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.layout_manager = QVBoxLayout(self)
        self.layout_manager.setContentsMargins(0, 0, 0, 0)
        self.layout_manager.setSpacing(12)
        self.layout_manager.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

    def sizeHint(self) -> QSize:
        size_hint = self.layout_manager.sizeHint()

        return QSize(size_hint.width(), size_hint.height())

# Fade Overlay Widget

@Dev.track_ram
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

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setOpacity(float(self.opacity_handle.value))

        gradient = QLinearGradient(0, 0, 0, self.height())

        opaque_color      = QColor(self.overlay_color)
        transparent_color = QColor(self.overlay_color)

        opaque_color.setAlpha(255)
        transparent_color.setAlpha(0)

        if self.is_top_positioned:
            gradient.setColorAt(0, opaque_color)
            gradient.setColorAt(1, transparent_color)

        else:
            gradient.setColorAt(0, transparent_color)
            gradient.setColorAt(1, opaque_color)

        painter.setBrush(QBrush(gradient))
        painter.drawRect(self.rect())

# Elastic Scroll Area

@Dev.track_ram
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
        self.scrolling_is_active      = False
        self.animation_connected      = False
        self.fade_height              = fade_height
        self.scroll_sensitivity       = 0.175 * (Constants.current_settings["wheel_scroll_sensitivity_percent"] / 100.0)
        self.tick_elapsed_timer       = QElapsedTimer()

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

    # Widget Management

    def add_widget(self, widget: QWidget) -> None:
        self.layout_manager.addWidget(widget)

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
        super().hideEvent(event)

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
        self.apply_content_position()

        should_stop = (
            abs(self.velocity_speed) < 0.01 and
            abs(overshoot_px) < 0.1 and
            not self.scrolling_is_active
        )

        if should_stop:
            self.raw_scroll_position = max(0.0, min(limit_px, self.raw_scroll_position))
            self.apply_content_position()
            self.stop_scroll_animation()

    # Fades

    def update_fade_geometry(self) -> None:
        if self.top_fade is None or self.bottom_fade is None:
            return

        viewport_width_px = self.viewport().width()
        total_height_px   = self.height()

        self.top_fade.setGeometry(0, 0, viewport_width_px, self.fade_height)
        self.bottom_fade.setGeometry(
            0,
            total_height_px - self.fade_height,
            viewport_width_px,
            self.fade_height
        )

        self.top_fade.raise_()
        self.bottom_fade.raise_()

    def update_fade_visibility(self) -> None:
        if self.top_fade is None or self.bottom_fade is None:
            return

        limit_px = self.calculate_maximum_scroll()

        is_scrollable   = limit_px > 0.0
        can_scroll_up   = self.raw_scroll_position > 1.0 and is_scrollable
        can_scroll_down = self.raw_scroll_position < (limit_px - 1.0) and is_scrollable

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

    def apply_content_position(self) -> None:
        limit_px = self.calculate_maximum_scroll()
        raw_px   = self.raw_scroll_position
        y_px     = -self.calculate_position(raw_px, limit_px)

        self.canvas.move(0, int(y_px))
        self.update_fade_visibility()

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

        elasticity_percent = Constants.current_settings.get("overscroll_elasticity_percent", 100.0)
        resistance_base    = 600.0 * (elasticity_percent / 100.0)

        return max(0.05, 1.0 / (1.0 + excess_px / (resistance_base * 0.5))) * 0.3

    def update_velocity(
            self,
            overshoot_px: float,
            delta_ratio:  float = 1.0
        ) -> None:

        if overshoot_px == 0.0:
            inertia_percent      = Constants.current_settings.get("inertia_deceleration_percent", 100.0)
            deceleration_rate    = 0.93 * (inertia_percent / 100.0)
            self.velocity_speed *= deceleration_rate ** delta_ratio

            return

        elif self.scrolling_is_active:
            self.velocity_speed *= 0.8 ** delta_ratio

            return

        stiffness_percent = Constants.current_settings.get("scroll_spring_stiffness_percent", 100.0)
        damping_percent   = Constants.current_settings.get("scroll_spring_damping_percent", 100.0)

        k = 0.08 * (stiffness_percent / 100.0)
        d = 0.50 * (damping_percent / 100.0)
        d = max(0.01, min(0.95, d))

        spring_force         = -overshoot_px * k * delta_ratio
        self.velocity_speed += spring_force
        self.velocity_speed *= (1.0 - d) ** delta_ratio

    def calculate_position(
            self,
            raw_px:   float,
            limit_px: float
        ) -> float:

        elasticity_percent = Constants.current_settings.get("overscroll_elasticity_percent", 100.0)
        resistance_base    = 600.0 * (elasticity_percent / 100.0)

        if raw_px < 0.0:
            return raw_px / (1.0 + abs(raw_px) / resistance_base)

        elif raw_px > limit_px:
            excess_px = raw_px - limit_px
            return limit_px + (excess_px / (1.0 + excess_px / resistance_base))

        return raw_px