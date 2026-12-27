from __future__ import annotations

import math
import time
import random

from PyQt6.QtCore import (
    Qt,
    QLineF,
    QPoint,
    QRectF,
    QTimer,
    QPointF,
    QObject,
    pyqtSignal
)

from PyQt6.QtGui import (
    QPen,
    QBrush,
    QColor,
    QPainter,
    QTransform,
    QPainterPath,
    QFontMetrics,
    QLinearGradient
)

from PyQt6.QtWidgets import (
    QWidget,
    QApplication,
    QGraphicsItem,
    QGraphicsObject,
    QStyleOptionGraphicsItem,
    QGraphicsSceneHoverEvent,
    QGraphicsSceneMouseEvent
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

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from .CursorOverlay import AnimatedCursorOverlay

# Keyframe Mathematical Interpolation

def sample_keyframe_value(keyframes: list[tuple[float, float | int]], time_fraction: float) -> float:
    if not keyframes:
        return 100.0

    if time_fraction <= keyframes[0][0]:
        return float(keyframes[0][1])

    if time_fraction >= keyframes[-1][0]:
        return float(keyframes[-1][1])

    for index in range(len(keyframes) - 1):
        time_start, value_start = keyframes[index]
        time_end, value_end     = keyframes[index + 1]

        if not (time_start <= time_fraction <= time_end):
            continue

        duration = time_end - time_start

        if duration <= 0.0:
            return float(value_end)

        progress = (time_fraction - time_start) / duration

        return float(value_start + (value_end - value_start) * progress)

    return float(keyframes[-1][1])

def interpolate_keyframe_lists(
        start_keyframes:  list[tuple[float, float | int]],
        target_keyframes: list[tuple[float, float | int]],
        progress:         float
    ) -> list[tuple[float, float]]:

    if not start_keyframes and not target_keyframes:
        return []

    resolved_start  = list(start_keyframes)
    resolved_target = list(target_keyframes)

    if not resolved_start:
        resolved_start = [(time_value, 100.0) for time_value, _ in resolved_target]

    elif not resolved_target:
        resolved_target = [(time_value, 100.0) for time_value, _ in resolved_start]

    if len(resolved_start) == len(resolved_target):
        return [
            (
                start_time + (target_time - start_time) * progress,
                start_value + (target_value - start_value) * progress
            )
            for (start_time, start_value), (target_time, target_value) in zip(resolved_start, resolved_target)
        ]

    all_times = sorted(set([point[0] for point in resolved_start] + [point[0] for point in resolved_target]))

    return [
        (
            time_fraction,
            sample_keyframe_value(resolved_start, time_fraction) +
            (sample_keyframe_value(resolved_target, time_fraction) - sample_keyframe_value(resolved_start, time_fraction)) * progress
        )
        for time_fraction in all_times
    ]

# Playhead Graphics Object

class PlayheadItem(Lifecycle.LoomGraphicsAnimationMixin, QGraphicsObject):
    playhead_pressed = pyqtSignal()

    def __init__(
            self,
            conductor:        object,
            custom_height_px: float | None = None
        ) -> None:

        super().__init__()

        self.conductor               = conductor
        self.width_px                = 2.0
        self.height_px               = custom_height_px
        self.target_horizontal_px    = 0.0
        self.last_emitted_normalized = None
        self.jump_animation_token    = 0

        self.cached_pen = QPen(QColor(255, 0, 0), 2.0)
        self.cached_pen.setCosmetic(True)

        self.horizontal_animation = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "playhead_x",
            base_value = 0.0,
            on_change  = self.update_actual_position
        )

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "playhead_opacity",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

        self.tilt_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "playhead_tilt",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

        self.scale_y_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "playhead_scale_y",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

    # Helpers

    @staticmethod
    def playhead_animation_dosage() -> int:
        return Constants.current_settings.get("playhead_animations", 10)

    def on_visual_property_changed(self, value: float) -> None:
        self.prepareGeometryChange()
        self.update()

    # Geometry

    def boundingRect(self) -> QRectF:
        height_px   = self.height_px if self.height_px is not None else float(self.conductor.height())
        tilt_angle  = abs(float(self.tilt_handle.value))
        tilt_margin = math.sin(math.radians(tilt_angle)) * (height_px * 0.5) + 2.0 if tilt_angle > 0.01 else 0.0
        scale_extra = max(0.0, float(self.scale_y_handle.value) - 1.0) * (height_px * 0.5)
        half_width  = self.width_px / 2.0 + tilt_margin

        return QRectF(
            -half_width,
            -scale_extra,
            half_width * 2.0,
            height_px + scale_extra * 2.0
        )

    # Painting

    def paint(
            self,
            painter: QPainter,
            option:  QStyleOptionGraphicsItem,
            widget:  QWidget | None = None
        ) -> None:

        height_px = float(self.height_px if self.height_px is not None else self.conductor.height())
        opacity   = max(0.0, min(1.0, float(self.opacity_handle.value)))
        tilt      = float(self.tilt_handle.value)
        scale_y   = float(self.scale_y_handle.value)

        if opacity <= 0.001 or scale_y <= 0.001:
            return

        has_transform = abs(tilt) > 0.01 or abs(scale_y - 1.0) > 0.001

        if opacity < 0.999 or has_transform:
            painter.save()

        if opacity < 0.999:
            painter.setOpacity(painter.opacity() * opacity)

        if has_transform:
            visible_rect   = self.conductor.mapToScene(self.conductor.viewport().rect()).boundingRect()
            visible_top    = max(0.0, float(visible_rect.top()))
            visible_bottom = min(height_px, float(visible_rect.bottom()))
            center_y       = (visible_top + visible_bottom) * 0.5 if visible_bottom > visible_top else height_px * 0.5

            painter.translate(0.0, center_y)
            painter.rotate(tilt)
            painter.scale(1.0, scale_y)
            painter.translate(0.0, -center_y)

        painter.setPen(self.cached_pen)
        painter.drawLine(
            QLineF(
                0.0,
                0.0,
                0.0,
                height_px
            )
        )

        if opacity < 0.999 or has_transform:
            painter.restore()

    # API

    def set_height(self, height_px: float | None) -> None:
        if self.height_px == height_px:
            return

        self.prepareGeometryChange()
        self.height_px = height_px
        self.update()

    def set_target_x(
            self,
            target_x_px: float,
            animate:     bool = False
        ) -> None:

        self.target_horizontal_px  = target_x_px
        self.jump_animation_token += 1
        token                      = self.jump_animation_token

        self.playhead_pressed.emit()

        dosage = self.playhead_animation_dosage()

        if not animate or dosage <= 0:
            self.horizontal_animation.stop_targeting()
            self.horizontal_animation.set_base(target_x_px)
            self.opacity_handle.stop()
            self.opacity_handle.set_base(1.0)
            self.tilt_handle.stop()
            self.tilt_handle.set_base(0.0)
            self.scale_y_handle.stop()
            self.scale_y_handle.set_base(1.0)
            self.on_playhead_arrived(token)

            return

        if dosage <= 5:
            self.horizontal_animation.stop_targeting()
            self.horizontal_animation.set_base(target_x_px)
            self.tilt_handle.set_base(0.0)
            self.scale_y_handle.stop_targeting()
            self.scale_y_handle.set_base(1.0)
            self.opacity_handle.play_curve(
                keyframes       = [(0.0, 0.25), (1.0, 1.0)],
                duration_ms     = 180,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = lambda: self.on_playhead_arrived(token)
            )

            return

        current_x_px   = float(self.horizontal_animation.value)
        delta_x_px     = target_x_px - current_x_px
        distance_px    = abs(delta_x_px)
        viewport_width = float(self.conductor.viewport().width())
        is_long_jump   = viewport_width > 0.0 and distance_px > viewport_width

        if is_long_jump:
            self.horizontal_animation.stop_targeting()
            self.tilt_handle.stop()
            self.scale_y_handle.stop_targeting()

            visible_scene  = self.conductor.mapToScene(self.conductor.viewport().rect()).boundingRect()
            is_old_visible = visible_scene.left() <= current_x_px <= visible_scene.right()

            if not is_old_visible or float(self.opacity_handle.value) <= 0.05:
                self.begin_height_unfold(token, target_x_px, dosage)
                return

            self.opacity_handle.play_curve(
                keyframes       = [(0.0, float(self.opacity_handle.value)), (1.0, 0.0)],
                duration_ms     = 90,
                easing_function = LoomEngine.Easing.ease_out_quad,
                finished        = lambda: self.begin_height_unfold(token, target_x_px, dosage)
            )
            return

        if dosage >= 15:
            duration_ms = int(min(320, max(140, 140 + distance_px * 0.18)))

            self.opacity_handle.set_base(1.0)
            self.horizontal_animation.play_curve(
                keyframes       = [(0.0, current_x_px), (1.0, target_x_px)],
                duration_ms     = duration_ms,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = lambda: self.on_playhead_arrived(token)
            )

            if distance_px >= 35.0:
                direction  = 1.0 if delta_x_px >= 0.0 else -1.0
                lean_angle = min(7.0, max(2.0, distance_px * 0.03)) * direction

                self.tilt_handle.play_curve(
                    keyframes       = [(0.0, float(self.tilt_handle.value)), (0.35, lean_angle), (1.0, 0.0)],
                    duration_ms     = duration_ms + 60,
                    easing_function = LoomEngine.Easing.ease_out_elastic
                )
                
                self.scale_y_handle.play_curve(
                    keyframes       = [(0.0, 1.0), (0.3, 0.93), (1.0, 1.0)],
                    duration_ms     = 280,
                    easing_function = LoomEngine.Easing.ease_out_elastic
                )

            else:
                self.tilt_handle.stop()
                self.tilt_handle.set_base(0.0)
                self.scale_y_handle.stop()
                self.scale_y_handle.set_base(1.0)

            return

        duration_ms = int(min(280, max(120, 120 + distance_px * 0.14)))

        self.opacity_handle.set_base(1.0)
        self.tilt_handle.set_base(0.0)
        self.scale_y_handle.set_base(1.0)
        self.horizontal_animation.play_curve(
            keyframes       = [(0.0, current_x_px), (1.0, target_x_px)],
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.ease_out_expo,
            finished        = lambda: self.on_playhead_arrived(token)
        )

    def on_playhead_arrived(self, token: int) -> None:
        if token != self.jump_animation_token:
            return

        Haptics.ui_haptics.playhead_arrive(setting_key = "playhead_haptics")

    def begin_height_unfold(
            self,
            token:       int,
            target_x_px: float,
            dosage:      int
        ) -> None:

        if token != self.jump_animation_token:
            return

        self.horizontal_animation.stop_targeting()
        self.horizontal_animation.set_base(target_x_px)
        self.tilt_handle.set_base(0.0)
        self.scale_y_handle.set_base(0.0)
        self.opacity_handle.set_base(0.0)

        growth_easing   = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic
        growth_duration = 340 if dosage >= 15 else 300

        self.scale_y_handle.play_curve(
            keyframes       = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms     = growth_duration,
            easing_function = growth_easing,
            finished        = lambda: self.on_playhead_arrived(token)
        )

        self.opacity_handle.set_target(
            value           = 1.0,
            duration_ms     = 80,
            easing_function = LoomEngine.Easing.ease_out_quad
        )

    def update_actual_position(self, horizontal_px: float) -> None:
        self.setPos(horizontal_px, 0.0)

        if self.conductor.px_per_sec > 0:
            self.conductor.playhead_moved_ms.emit((horizontal_px / self.conductor.px_per_sec) * 1000.0)

        if self.conductor.total_content_width <= 0:
            return

        normalized_position = horizontal_px / self.conductor.total_content_width
        width_px            = max(1, self.conductor.width())
        threshold           = 1.0 / float(width_px)

        if self.last_emitted_normalized is not None and abs(normalized_position - self.last_emitted_normalized) < threshold:
            return

        self.last_emitted_normalized = normalized_position
        self.conductor.playhead_moved_normalized.emit(normalized_position)

    # Cleanup

    def destroy(self) -> None:
        LoomEngine.ui_engine.unbind_owner(self)

# Hover Playhead Graphics Object

class HoverPlayheadItem(Lifecycle.LoomGraphicsAnimationMixin, QGraphicsObject):
    def __init__(
            self,
            conductor:        object,
            custom_height_px: float | None = None
        ) -> None:

        super().__init__()

        self.conductor            = conductor
        self.width_px             = 2.0
        self.height_px            = custom_height_px
        self.is_active            = False
        self.is_appearing         = False
        self.target_horizontal_px = 0.0

        self.cached_pen           = QPen(QColor(255, 0, 0), 2.0)
        self.cached_brush         = QBrush(QColor(255, 0, 0))

        self.cached_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.cached_pen.setCosmetic(True)

        self.setup_animations()
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.hide()

    # Setup

    def setup_animations(self) -> None:
        self.horizontal_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "hover_horizontal_position",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_horizontal_position_changed
        )

        self.growth_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "hover_growth_ratio",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "hover_opacity_ratio",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

        self.tilt_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "hover_tilt_angle",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

    @staticmethod
    def playhead_animation_dosage() -> int:
        return Constants.current_settings.get("playhead_animations", 10)

    # Geometry

    def boundingRect(self) -> QRectF:
        total_height_px = float(self.height_px or self.conductor.height())
        tilt_angle      = abs(float(self.tilt_handle.value))
        tilt_margin     = math.sin(math.radians(tilt_angle)) * (total_height_px * 0.5) if tilt_angle > 0.01 else 0.0
        margin_px       = 6.0 + tilt_margin

        return QRectF(
            -margin_px,
            0.0,
            margin_px * 2.0,
            total_height_px
        )

    # Painting

    def paint(
            self,
            painter: QPainter,
            option:  QStyleOptionGraphicsItem,
            widget:  QWidget | None = None
        ) -> None:

        opacity_value = float(self.opacity_handle.value)

        if opacity_value <= 0.0:
            return

        growth_value    = float(self.growth_handle.value)
        total_height_px = float(self.height_px or self.conductor.height())
        center_y_px     = total_height_px / 2.0
        half_height_px  = (total_height_px / 2.0) * growth_value
        alpha_channel   = max(0, min(255, int(255.0 * opacity_value)))

        line_color = QColor(
            255,
            0,
            0,
            alpha_channel
        )

        self.cached_pen.setColor(line_color)
        self.cached_brush.setColor(line_color)

        painter.setPen(self.cached_pen)
        painter.setBrush(self.cached_brush)

        top_y_px    = center_y_px - half_height_px
        bottom_y_px = center_y_px + half_height_px
        tilt_angle  = float(self.tilt_handle.value)

        if abs(tilt_angle) > 0.01:
            painter.save()
            painter.translate(0.0, center_y_px)
            painter.rotate(tilt_angle)
            painter.translate(0.0, -center_y_px)

        painter.drawLine(QLineF(
            0.0,
            top_y_px,
            0.0,
            bottom_y_px
        ))

        if abs(tilt_angle) > 0.01:
            painter.restore()

        if growth_value < 0.6:
            dot_factor    = 1.0 - (growth_value / 0.6)
            dot_radius_px = 3.0 * dot_factor

            painter.drawEllipse(
                QPointF(0.0, center_y_px),
                dot_radius_px,
                dot_radius_px
            )

    # Animation Callbacks

    def on_horizontal_position_changed(self, horizontal_position_px: float) -> None:
        self.setPos(horizontal_position_px, 0.0)

    def on_visual_property_changed(self, value: float) -> None:
        self.update()

    # API

    def show_at(
            self,
            target_horizontal_px: float,
            immediate:            bool = False
        ) -> None:

        self.target_horizontal_px = target_horizontal_px
        dosage                    = self.playhead_animation_dosage()

        if dosage <= 0:
            self.is_active    = True
            self.is_appearing = False

            self.horizontal_handle.stop_targeting()
            self.horizontal_handle.set_base(target_horizontal_px)
            self.setPos(target_horizontal_px, 0.0)
            self.growth_handle.stop_targeting()
            self.growth_handle.set_base(1.0)
            self.opacity_handle.stop()
            self.opacity_handle.set_base(1.0)
            self.tilt_handle.stop()
            self.tilt_handle.set_base(0.0)
            self.show()

            return

        if not self.is_active:
            self.is_active    = True
            self.is_appearing = True

            self.horizontal_handle.stop_targeting()
            self.horizontal_handle.set_base(target_horizontal_px)
            self.setPos(target_horizontal_px, 0.0)
            self.tilt_handle.stop()
            self.tilt_handle.set_base(0.0)

            self.opacity_handle.stop()
            self.opacity_handle.stop_targeting()
            self.opacity_handle.set_base(0.0)

            if dosage <= 5:
                self.growth_handle.stop_targeting()
                self.growth_handle.set_base(1.0)
                self.show()
                self.opacity_handle.set_target(
                    value                      = 1.0,
                    duration_ms                = 160,
                    easing_function            = LoomEngine.Easing.ease_out_cubic,
                    multiply_duration_by_speed = False
                )

                return

            self.growth_handle.stop_targeting()
            self.growth_handle.set_base(0.0)
            self.show()

            growth_easing   = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_quart
            growth_duration = 300 if dosage >= 15 else 240

            self.growth_handle.set_target(
                value                      = 1.0,
                duration_ms                = growth_duration,
                easing_function            = growth_easing,
                multiply_duration_by_speed = False
            )

            self.opacity_handle.set_target(
                value                      = 1.0,
                duration_ms                = 180,
                easing_function            = LoomEngine.Easing.ease_out_quad,
                multiply_duration_by_speed = False
            )

            return

        if immediate or dosage <= 5:
            self.horizontal_handle.stop_targeting()
            self.horizontal_handle.set_base(target_horizontal_px)
            self.setPos(target_horizontal_px, 0.0)

            if not self.is_appearing and float(self.opacity_handle.value) < 1.0:
                self.opacity_handle.set_target(
                    value                      = 1.0,
                    duration_ms                = 150,
                    easing_function            = LoomEngine.Easing.ease_out_quad,
                    multiply_duration_by_speed = False
                )

            return

        if not self.is_appearing and float(self.opacity_handle.value) < 1.0:
            self.opacity_handle.set_target(
                value                      = 1.0,
                duration_ms                = 150,
                easing_function            = LoomEngine.Easing.ease_out_quad,
                multiply_duration_by_speed = False
            )

        if dosage >= 15:
            delta_x_px = target_horizontal_px - float(self.horizontal_handle.value)
            lean_angle = max(-7.0, min(7.0, delta_x_px * 0.12))

            self.horizontal_handle.set_target(
                value                      = target_horizontal_px,
                duration_ms                = 240,
                easing_function            = LoomEngine.Easing.ease_out_back,
                multiply_duration_by_speed = False
            )

            if abs(delta_x_px) > 1.0:
                self.tilt_handle.play_curve(
                    keyframes                  = [(0.0, float(self.tilt_handle.value)), (0.3, lean_angle), (1.0, 0.0)],
                    duration_ms                = 340,
                    easing_function            = LoomEngine.Easing.ease_out_elastic,
                    multiply_duration_by_speed = False
                )

            return

        self.horizontal_handle.set_target(
            value                      = target_horizontal_px,
            duration_ms                = 200,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def hide_animated(self) -> None:
        if not self.is_active:
            return

        self.is_active    = False
        self.is_appearing = False
        dosage            = self.playhead_animation_dosage()

        if dosage <= 0:
            self.finish_hide()
            return

        if dosage >= 15:
            self.growth_handle.set_target(
                value                      = 0.0,
                duration_ms                = 180,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, float(self.opacity_handle.value)), (1.0, 0.0)],
            duration_ms                = 160,
            easing_function            = LoomEngine.Easing.ease_out_quad,
            multiply_duration_by_speed = False,
            finished                   = self.finish_hide
        )

    def finish_hide(self) -> None:
        if self.is_active:
            return

        self.growth_handle.stop_targeting()
        self.growth_handle.set_base(0.0)
        self.hide()

    def hide(self) -> None:
        self.is_active = False
        super().hide()

    # Cleanup

    def destroy(self) -> None:
        LoomEngine.ui_engine.unbind_owner(self)

# Marquee Tick Controller

class MarqueeTickController(QObject):
    def __init__(
            self,
            is_active_callback: object,
            player:             Player.PlaybackManager | None = None,
            parent:             QObject | None                = None
        ) -> None:

        super().__init__(parent)

        self.is_active_callback = is_active_callback
        self.player             = player
        self.last_point         = QPointF()
        self.last_move_sec      = 0.0
        self.last_play_sec      = 0.0
        self.speed_px_sec       = 0.0
        self.bpm_tick_step      = 0

        self.timer = Timing.Timer(
            interval    = 120,
            callback    = self.on_timeout,
            single_shot = True,
            parent      = self
        )

        Player.bpm_informer.beat_16.connect(self.on_bpm_tick)

    def on_bpm_tick(self) -> None:
        if not self.is_active_callback():
            return

        if not self.player or not self.player.is_playing:
            return

        current_step       = self.bpm_tick_step
        speed_factor       = self.player.speed
        pitch_modulation   = 1.2 if current_step % 2 == 0 else 0.94
        tone_speed         = pitch_modulation * (0.8 + 0.2 * speed_factor)
        self.bpm_tick_step = (current_step + 1) % 16

        self.play_sound(tone_speed, True, current_step % 4 == 0)

    def start(self, start_point: QPointF) -> None:
        self.last_point    = QPointF(start_point)
        self.last_move_sec = time.perf_counter()
        self.speed_px_sec  = 0.0
        self.bpm_tick_step = 0

    def compute_parameters(self) -> tuple[int, float]:
        speed_ratio = max(0.0, min(1.0, self.speed_px_sec / 1100.0))
        curved      = speed_ratio ** 0.65
        interval_ms = max(28, int(round(145.0 - 117.0 * curved)))
        tone_speed  = 0.82 + curved * 0.63

        return interval_ms, tone_speed

    def play_sound(
            self,
            tone_speed:  float,
            is_beat:     bool = False,
            is_downbeat: bool = False
        ) -> None:

        self.last_play_sec = time.perf_counter()

        Player.ui_player.play_sound(
            name                   = "Controls/Crop/AreaTick",
            speed                  = tone_speed,
            volume                 = 0.65,
            enable_tone_randomizer = False
        )

        speed_ratio = max(0.0, min(1.0, self.speed_px_sec / 1100.0))

        Haptics.ui_haptics.marquee_tick(
            intensity   = speed_ratio,
            is_beat     = is_beat,
            is_downbeat = is_downbeat,
            setting_key = "marquee_haptics"
        )

    def process_drag(self, point: QPointF) -> None:
        if self.player and self.player.is_playing:
            return

        delta_px = math.hypot(
            point.x() - self.last_point.x(),
            point.y() - self.last_point.y()
        )

        if delta_px < 0.35:
            return

        self.last_point    = QPointF(point)
        current_time_sec   = time.perf_counter()
        delta_sec          = max(0.004, current_time_sec - self.last_move_sec)
        self.last_move_sec = current_time_sec

        instant_speed_px_sec = delta_px / delta_sec
        self.speed_px_sec    = self.speed_px_sec * 0.55 + instant_speed_px_sec * 0.45

        interval_ms, tone_speed   = self.compute_parameters()
        elapsed_since_play_ms     = (current_time_sec - self.last_play_sec) * 1000.0
        should_play_initial_sound = not self.timer.isActive() and elapsed_since_play_ms >= interval_ms * 0.7
        should_play_repeat_sound  = self.timer.isActive() and elapsed_since_play_ms >= interval_ms

        if should_play_initial_sound or should_play_repeat_sound:
            self.play_sound(tone_speed)

        self.timer.start(interval_ms)

    def on_timeout(self) -> None:
        if not self.is_active_callback():
            self.speed_px_sec = 0.0
            return

        if self.player and self.player.is_playing:
            self.speed_px_sec = 0.0
            return

        current_time_sec = time.perf_counter()

        if (current_time_sec - self.last_move_sec) > 0.085:
            self.speed_px_sec = 0.0
            return

        self.speed_px_sec       *= 0.85
        interval_ms, tone_speed  = self.compute_parameters()

        self.play_sound(tone_speed)
        self.timer.start(interval_ms)

    def stop(self) -> None:
        if self.timer.isActive():
            self.timer.stop()

        self.speed_px_sec  = 0.0
        self.bpm_tick_step = 0

# Marquee Graphics Object

class MarqueeItem(Lifecycle.LoomGraphicsAnimationMixin, QGraphicsObject):
    def __init__(self, player: Player.PlaybackManager) -> None:
        super().__init__()

        self.player             = player
        self.start_position     = QPointF()
        self.is_selecting       = False
        self.area_tick          = MarqueeTickController(
            is_active_callback = lambda: self.is_selecting,
            player             = self.player,
            parent             = self
        )
        self.cached_brush_color = QColor(255, 0, 0)
        self.cached_brush       = QBrush(self.cached_brush_color)
        self.cached_pen         = QPen(QColor(215, 20, 31), 1, Qt.PenStyle.DashLine)
        self.cached_pen_color   = QColor(self.cached_pen.color())

        self.setup_animations()
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.hide()

    # Setup

    def setup_animations(self) -> None:
        Player.bpm_informer.beat_4.connect(self.bpm_tick)

        self.bpm_pulse_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "bpm_pulse",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.on_animation_updated
        )

        self.mouse_point_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "mouse_point",
            base_value = QPointF(),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animation_updated
        )

        self.start_position_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "start_position",
            base_value = QPointF(),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animation_updated
        )

        self.brush_opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "brush_opacity",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animation_updated
        )

        self.pen_opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "pen_opacity",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animation_updated
        )

        self.scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "marquee_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animation_updated
        )

        self.rotation_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "marquee_rotation",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animation_updated
        )

    @staticmethod
    def marquee_animation_dosage() -> int:
        return Constants.current_settings.get("marquee_hide_animation", 10)

    # Geometry

    def boundingRect(self) -> QRectF:
        rectangle = QRectF(
            self.start_position_handle.value,
            self.mouse_point_handle.value
        ).normalized()

        scale    = float(self.scale_handle.value)
        rotation = abs(float(self.rotation_handle.value))

        if scale != 1.0 or rotation > 0.01:
            margin_px = max(12.0, max(rectangle.width(), rectangle.height()) * 0.15)
            rectangle = rectangle.adjusted(
                -margin_px,
                -margin_px,
                margin_px,
                margin_px
            )

        return rectangle

    # Painting

    def apply_bpm_to_alpha(
            self,
            base_alpha: int,
            opacity:    float
        ) -> int:

        pulse_value = self.bpm_pulse_handle.value

        return int(base_alpha * opacity * (1.0 + pulse_value))

    def paint(
            self,
            painter: QPainter,
            option:  QStyleOptionGraphicsItem,
            widget:  QWidget | None = None
        ) -> None:

        brush_alpha = self.brush_opacity_handle.value
        pen_alpha   = self.pen_opacity_handle.value
        start_point = self.start_position_handle.value
        mouse_point = self.mouse_point_handle.value

        rectangle = QRectF(start_point, mouse_point).normalized()
        min_side  = min(rectangle.width(), rectangle.height())
        radius_px = min(min_side / 4.0, 16.0)

        self.cached_brush_color.setAlpha(self.apply_bpm_to_alpha(50, brush_alpha))
        self.cached_brush = QBrush(self.cached_brush_color)

        self.cached_pen_color.setAlpha(int(200 * pen_alpha))
        self.cached_pen.setColor(self.cached_pen_color)

        scale     = float(self.scale_handle.value)
        rotation  = float(self.rotation_handle.value)
        has_xform = scale != 1.0 or abs(rotation) > 0.01

        if has_xform:
            center = rectangle.center()
            painter.save()
            painter.translate(center)
            painter.rotate(rotation)
            painter.scale(scale, scale)
            painter.translate(-center)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.cached_pen)
        painter.setBrush(self.cached_brush)
        painter.drawRoundedRect(rectangle, radius_px, radius_px)

        if has_xform:
            painter.restore()

    # Animations

    def fade_in(self) -> None:
        dosage = self.marquee_animation_dosage()

        if dosage <= 0:
            self.brush_opacity_handle.stop()
            self.brush_opacity_handle.set_base(1.0)
            self.pen_opacity_handle.stop()
            self.pen_opacity_handle.set_base(1.0)
            self.scale_handle.stop()
            self.scale_handle.set_base(1.0)
            self.rotation_handle.stop()
            self.rotation_handle.set_base(0.0)

            return

        duration_ms = 200 if dosage <= 5 else 300

        self.brush_opacity_handle.play_curve(
            keyframes       = [(0.0, self.brush_opacity_handle.value), (1.0, 1.0)],
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.pen_opacity_handle.play_curve(
            keyframes       = [(0.0, self.pen_opacity_handle.value), (1.0, 1.0)],
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        if dosage >= 15:
            self.rotation_handle.stop()
            self.rotation_handle.set_base(0.0)
            self.scale_handle.play_curve(
                keyframes       = [(0.0, 0.88), (1.0, 1.0)],
                duration_ms     = 260,
                easing_function = LoomEngine.Easing.ease_out_back
            )

        else:
            self.scale_handle.stop()
            self.scale_handle.set_base(1.0)
            self.rotation_handle.stop()
            self.rotation_handle.set_base(0.0)

    def size_animation_factor(self) -> float:
        rectangle   = QRectF(self.start_position_handle.value, self.mouse_point_handle.value).normalized()
        diagonal_px = max(1.0, math.hypot(rectangle.width(), rectangle.height()))
        reference   = 180.0

        return max(0.2, min(1.0, reference / diagonal_px))

    def fade_out(self) -> None:
        dosage = self.marquee_animation_dosage()

        if dosage <= 0:
            self.brush_opacity_handle.set_base(0.0)
            self.pen_opacity_handle.set_base(0.0)
            self.scale_handle.set_base(1.0)
            self.rotation_handle.set_base(0.0)
            self.finish_and_hide()

            return

        if dosage <= 5:
            self.brush_opacity_handle.play_curve(
                keyframes       = [(0.0, self.brush_opacity_handle.value), (1.0, 0.0)],
                duration_ms     = 200,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

            self.pen_opacity_handle.play_curve(
                keyframes       = [(0.0, self.pen_opacity_handle.value), (1.0, 0.0)],
                duration_ms     = 200,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = self.finish_and_hide
            )
            
            return

        if dosage >= 15:
            factor         = self.size_animation_factor()
            rotation_angle = random.choice((-3.5, 3.5)) * factor

            self.scale_handle.play_curve(
                keyframes       = [(0.0, float(self.scale_handle.value)), (1.0, 0.82)],
                duration_ms     = 280,
                easing_function = LoomEngine.Easing.ease_in_out_cubic
            )
            
            self.rotation_handle.play_curve(
                keyframes       = [(0.0, float(self.rotation_handle.value)), (1.0, rotation_angle)],
                duration_ms     = 280,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

        self.brush_opacity_handle.play_curve(
            keyframes       = [(0.0, self.brush_opacity_handle.value), (1.0, 0.0)],
            duration_ms     = 230,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.pen_opacity_handle.play_curve(
            keyframes       = [(0.0, self.pen_opacity_handle.value), (1.0, 0.0)],
            duration_ms     = 300,
            delay_ms        = 70,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.finish_and_hide
        )

    def finish_and_hide(self) -> None:
        self.scale_handle.set_base(1.0)
        self.rotation_handle.set_base(0.0)
        self.hide()

    # API

    def start_marquee(self, start_point: QPointF) -> None:
        self.is_selecting = True
        self.area_tick.start(start_point)
        Haptics.ui_haptics.marquee_start(setting_key = "marquee_haptics")
        dosage            = self.marquee_animation_dosage()

        if self.isVisible() and dosage >= 10:
            current_start = self.start_position_handle.value
            easing        = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic

            self.start_position_handle.play_curve(
                keyframes       = [(0.0, current_start), (1.0, start_point)],
                duration_ms     = 200 if dosage >= 15 else 150,
                easing_function = easing
            )

        else:
            self.mouse_point_handle.set_base(start_point)
            self.start_position_handle.set_base(start_point)

        self.fade_in()
        self.show()

    def end_marquee(self) -> None:
        self.is_selecting = False
        self.area_tick.stop()
        self.fade_out()

    def update_end_point(
            self,
            point:   QPointF,
            animate: bool = False
        ) -> None:

        if self.is_selecting:
            self.area_tick.process_drag(point)

        dosage = self.marquee_animation_dosage()

        if animate and dosage >= 10:
            easing      = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic
            duration_ms = 190 if dosage >= 15 else 150

            self.mouse_point_handle.set_target(
                value           = point,
                duration_ms     = duration_ms,
                easing_function = easing
            )

            if dosage >= 15:
                delta_x    = point.x() - float(self.mouse_point_handle.value.x())
                tilt_angle = max(-2.5, min(2.5, delta_x * 0.04))

                if abs(tilt_angle) > 0.2:
                    self.rotation_handle.play_curve(
                        keyframes       = [(0.0, float(self.rotation_handle.value)), (0.35, tilt_angle), (1.0, 0.0)],
                        duration_ms     = 260,
                        easing_function = LoomEngine.Easing.ease_out_elastic
                    )

        else:
            self.mouse_point_handle.set_base(point)
            self.on_animation_updated()

        path = QPainterPath()
        path.addRect(QRectF(self.start_position_handle.value, point).normalized())

        modifiers = QApplication.keyboardModifiers()

        selection_operation = (
            Qt.ItemSelectionOperation.AddToSelection
            if modifiers & Qt.KeyboardModifier.ControlModifier
            else Qt.ItemSelectionOperation.ReplaceSelection
        )

        self.scene().setSelectionArea(
            path,
            selection_operation,
            Qt.ItemSelectionMode.IntersectsItemShape,
            QTransform()
        )

    # Callbacks

    def on_animation_updated(self, *arguments: object) -> None:
        self.prepareGeometryChange()
        self.update()

    def bpm_tick(self) -> None:
        if not self.player.is_playing:
            return

        if not self.isVisible():
            return

        if self.player.get_current_audio_level() < 0.08:
            return

        dosage = self.marquee_animation_dosage()

        if dosage <= 5:
            return

        interval_ms = Player.bpm_informer.get_interval(4)
        peak_alpha  = 0.85 if dosage >= 15 else 0.5

        self.bpm_pulse_handle.play_curve(
            keyframes                  = [(0.0, peak_alpha), (1.0, 0.0)],
            duration_ms                = interval_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        if dosage >= 15:
            factor      = self.size_animation_factor()
            bounce_peak = 1.0 + 0.035 * factor

            self.scale_handle.play_curve(
                keyframes                  = [(0.0, 1.0), (0.25, bounce_peak), (1.0, 1.0)],
                duration_ms                = interval_ms,
                easing_function            = LoomEngine.Easing.ease_out_elastic,
                multiply_duration_by_speed = False
            )

# Glyph Graphics Object

class GlyphItem(Lifecycle.LoomGraphicsAnimationMixin, QGraphicsObject):
    STACK_LABEL_FONT            = Utils.NType(9)
    STACK_LABEL_COLOR           = QColor(0, 0, 0)

    stack_toggle_requested      = pyqtSignal(int)
    stack_outside_click_pressed = pyqtSignal(int)

    def __init__(
            self,
            glyph_id:       int,
            conductor:      object,
            animate_spawn:  bool = True,
            spawn_delay_ms: int  = 0
        ) -> None:

        super().__init__()

        self.hide()

        self.glyph_id                   = glyph_id
        self.conductor                  = conductor

        self.caching_enabled            = True
        self.was_clicked                = False
        self.border_width_px            = 2
        self.keyframe_line_padding      = 12
        self.keyframe_line_width_px     = 4
        self.resize_margin_px           = 10
        self.is_despawning              = False
        self.is_moving_horizontally     = False
        self.is_moving_vertically       = False
        self.is_bumping_vertically      = False
        self.is_resizing_width          = False
        self.is_fading_out_border       = False
        self.is_occluded                = False
        self.interaction_mode           = None
        self.current_width_px           = 0.0
        self.drag_start_position        = QPointF()
        self.has_pending_spawn          = False
        self.pending_spawn_delay_ms     = 0
        self.pending_spawn_dosage       = 0
        self.waiting_for_spawn          = False
        self.in_viewport                = False
        self.geometry_version           = -1
        self.has_loom_bindings          = False
        self.stack_cache_dirty          = False
        self.border_opacity_value       = 0.0
        self.last_hover_local_pos       = None
        self.last_drag_scene_x          = 0.0
        self.last_haptic_scene_x        = 0.0
        self.last_haptic_tick_sec       = 0.0
        self.last_keyframe_haptic_pos   = QPointF()
        self.drag_smoothed_velocity     = 0.0
        self.resize_smoothed_delta      = 0.0
        self.cached_clip_key            = None
        self.cached_clip_path           = None
        self.cached_effect_envelope_key = None
        self.cached_effect_envelope     = None
        self.active_icon_rect           = None
        self.active_badge_kind          = None
        self.active_badge_params        = None

        self.cached_size_key            = None
        self.cached_width_px            = -1.0
        self.cached_radius_px           = 0.0
        self.cached_border_pen          = QPen()
        self.cached_stack_label         = ""
        self.cached_stack_label_width   = 0.0
        self.cached_stack_colors        = []

        self.cached_fade_pen            = QPen()
        self.cached_fade_brush          = QBrush()
        self.cached_border_color        = QColor(255, 0, 0, 255)
        self.cached_stack_color_pool    = [QColor(220, 220, 220), QColor(220, 220, 220), QColor(220, 220, 220)]

        self.setup_appearance_resources()
        self.setup_animations()
        self.setup_flags()
        self.setup_keyframes()

        self.fixed_y_px = self.calculate_y_pos()

        self.update_geometry()
        self.spawn_animation(animate_spawn, spawn_delay_ms)

    # Properties

    @property
    def data(self) -> dict | None:
        return self.conductor.composition.get_glyph(self.glyph_id)

    @property
    def duration_ms(self) -> int:
        data = self.data

        if data:
            return data["duration"]

        if self.despawn_duration_ms is not None:
            return self.despawn_duration_ms

        return 0

    @property
    def start_ms(self) -> int:
        data = self.data

        if data:
            return data["start"]

        if self.despawn_start_ms is not None:
            return self.despawn_start_ms

        return 0

    @property
    def track(self) -> str:
        data = self.data

        if data:
            return data["track"]

        return ""

    @property
    def visual_width_px(self) -> float:
        if self.current_width_px > 0.0:
            return self.current_width_px

        return self.ms_to_px(self.duration_ms)

    @staticmethod
    def extract_keyframes(data: dict | None) -> list[tuple[float, int]] | None:
        if not data:
            return None

        if "effect" in data and data["effect"]["name"] == "Fade":
            effect_settings = data["effect"].get("settings", {})

            if "keyframes" in effect_settings and effect_settings["keyframes"] is not None:
                return [
                    (round(float(time_fraction), 6), int(round(float(brightness_value))))
                    for time_fraction, brightness_value in effect_settings["keyframes"]
                ]

        if "keyframes" in data and data["keyframes"] is not None:
            return [
                (round(float(time_fraction), 6), int(round(float(brightness_value))))
                for time_fraction, brightness_value in data["keyframes"]
            ]

        return None

    @property
    def keyframes(self) -> list[tuple[float, int]] | None:
        return self.extract_keyframes(self.data)

    # Setup

    def setup_appearance_resources(self) -> None:
        self.cached_border_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.cached_border_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.cached_border_pen.setWidthF(self.border_width_px)

        self.cached_fade_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.cached_fade_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.cached_fade_pen.setWidthF(self.keyframe_line_width_px)

    def setup_flags(self) -> None:
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
            QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )

        self.setAcceptHoverEvents(True)
        self.sync_cache_mode()

    def setup_keyframes(self) -> None:
        extracted_keyframes          = self.keyframes
        self.pending_fade_keyframes  = list(extracted_keyframes) if extracted_keyframes else []
        self.pending_fade_dot_scales = [1.0] * len(self.pending_fade_keyframes)
        self.fade_initial_keyframes  = list(self.pending_fade_keyframes)
        self.fade_is_dragging        = False
        self.fade_is_inserting       = False
        self.fade_dragged_index      = None

    def setup_animations(self) -> None:
        self.animation_margin_px             = 0.0
        self.is_animating                    = False
        self.stack_depth                     = 0
        self.is_animating_keyframes          = False
        self.keyframe_animation_start        = []
        self.keyframe_animation_target       = []
        self.keyframe_animation_start_scales = []
        self.keyframe_dying_points           = []
        self.keyframe_animation_token        = 0
        self.is_animating_effect             = False
        self.pending_effect_morph            = False
        self.cached_effect_shape_key         = None
        self.effect_morph_samples            = []
        self.effect_morph_target             = []

        self.effect_morph_timer              = None
        self.despawn_duration_ms             = None
        self.despawn_start_ms                = None
        self.resize_margin_px                = int(Constants.current_settings.get("glyph_resize_handle_width", 10))

        self.spawn_scale_handle              = None
        self.opacity_handle                  = None
        self.rotation_handle                 = None
        self.scale_handle                    = None
        self.tilt_x_handle                   = None
        self.tilt_y_handle                   = None
        self.border_opacity_handle           = None
        self.stack_y_offset_handle           = None
        self.bump_y_offset_handle            = None
        self.position_x_handle               = None
        self.position_y_handle               = None
        self.width_handle                    = None
        self.keyframe_progress_handle        = None
        self.effect_morph_progress_handle    = None

    # Lazy Animation Handles

    def bind_animation_handle(
            self,
            name:       str,
            base_value: float,
            mix_mode:   object,
            on_change:  object
        ) -> object:

        self.has_loom_bindings = True

        return LoomEngine.ui_engine.bind(
            owner      = self,
            name       = name,
            base_value = base_value,
            mix_mode   = mix_mode,
            on_change  = on_change
        )

    def ensure_effect_morph_timer(self) -> QTimer:
        if self.effect_morph_timer is None:
            self.effect_morph_timer = QTimer(self)
            self.effect_morph_timer.setSingleShot(True)
            self.effect_morph_timer.timeout.connect(self.start_pending_effect_morph)

        return self.effect_morph_timer

    def ensure_spawn_scale_handle(self) -> object:
        if self.spawn_scale_handle is None:
            self.spawn_scale_handle = self.bind_animation_handle(
                "spawn_scale",
                1.0,
                LoomEngine.MixMode.REPLACE,
                self.on_visual_property_changed
            )

        return self.spawn_scale_handle

    def ensure_opacity_handle(self) -> object:
        if self.opacity_handle is None:
            self.opacity_handle = self.bind_animation_handle(
                "opacity",
                1.0,
                LoomEngine.MixMode.REPLACE,
                self.on_visual_property_changed
            )

        return self.opacity_handle

    def ensure_rotation_handle(self) -> object:
        if self.rotation_handle is None:
            self.rotation_handle = self.bind_animation_handle(
                "rotation",
                0.0,
                LoomEngine.MixMode.REPLACE,
                self.on_visual_property_changed
            )

        return self.rotation_handle

    def ensure_scale_handle(self) -> object:
        if self.scale_handle is None:
            self.scale_handle = self.bind_animation_handle(
                "scale",
                1.0,
                LoomEngine.MixMode.MULTIPLY,
                self.on_visual_property_changed
            )

        return self.scale_handle

    def ensure_tilt_x_handle(self) -> object:
        if self.tilt_x_handle is None:
            self.tilt_x_handle = self.bind_animation_handle(
                "tilt_x",
                0.0,
                LoomEngine.MixMode.REPLACE,
                self.on_visual_property_changed
            )

        return self.tilt_x_handle

    def ensure_tilt_y_handle(self) -> object:
        if self.tilt_y_handle is None:
            self.tilt_y_handle = self.bind_animation_handle(
                "tilt_y",
                0.0,
                LoomEngine.MixMode.REPLACE,
                self.on_visual_property_changed
            )

        return self.tilt_y_handle

    def ensure_border_opacity_handle(self) -> object:
        if self.border_opacity_handle is None:
            self.border_opacity_handle = self.bind_animation_handle(
                "border_opacity",
                self.border_opacity_value,
                LoomEngine.MixMode.REPLACE,
                self.on_border_opacity_changed
            )

        return self.border_opacity_handle

    def ensure_stack_y_offset_handle(self) -> object:
        if self.stack_y_offset_handle is None:
            self.stack_y_offset_handle = self.bind_animation_handle(
                "stack_y_offset",
                0.0,
                LoomEngine.MixMode.REPLACE,
                self.on_stack_y_offset_changed
            )

        return self.stack_y_offset_handle

    def ensure_bump_y_offset_handle(self) -> object:
        if self.bump_y_offset_handle is None:
            self.bump_y_offset_handle = self.bind_animation_handle(
                "bump_y_offset",
                0.0,
                LoomEngine.MixMode.REPLACE,
                self.on_bump_y_offset_changed
            )

        return self.bump_y_offset_handle

    def ensure_position_x_handle(self) -> object:
        if self.position_x_handle is None:
            self.position_x_handle = self.bind_animation_handle(
                "position_x",
                float(self.pos().x()),
                LoomEngine.MixMode.REPLACE,
                self.on_position_x_changed
            )

        return self.position_x_handle

    def ensure_position_y_handle(self) -> object:
        if self.position_y_handle is None:
            self.position_y_handle = self.bind_animation_handle(
                "position_y",
                float(self.fixed_y_px),
                LoomEngine.MixMode.REPLACE,
                self.on_position_y_changed
            )

        return self.position_y_handle

    def ensure_width_handle(self) -> object:
        if self.width_handle is None:
            self.width_handle = self.bind_animation_handle(
                "width_px",
                float(self.visual_width_px),
                LoomEngine.MixMode.REPLACE,
                self.on_width_changed
            )

        return self.width_handle

    def ensure_keyframe_progress_handle(self) -> object:
        if self.keyframe_progress_handle is None:
            self.keyframe_progress_handle = self.bind_animation_handle(
                "keyframe_progress",
                1.0,
                LoomEngine.MixMode.REPLACE,
                self.on_keyframe_progress_changed
            )

        return self.keyframe_progress_handle

    def ensure_effect_morph_progress_handle(self) -> object:
        if self.effect_morph_progress_handle is None:
            self.effect_morph_progress_handle = self.bind_animation_handle(
                "effect_morph_progress",
                1.0,
                LoomEngine.MixMode.REPLACE,
                self.on_effect_morph_progress_changed
            )

        return self.effect_morph_progress_handle

    def resolved_border_opacity(self) -> float:
        if self.border_opacity_handle is not None:
            return float(self.border_opacity_handle.value)

        return self.border_opacity_value

    def resolved_stack_y_offset(self) -> float:
        if self.stack_y_offset_handle is not None:
            return float(self.stack_y_offset_handle.value)

        return 0.0

    def resolved_bump_y_offset(self) -> float:
        if self.bump_y_offset_handle is not None:
            return float(self.bump_y_offset_handle.value)

        return 0.0

    def resolved_rotation(self) -> float:
        if self.rotation_handle is not None:
            return float(self.rotation_handle.value)

        return 0.0

    def resolved_tilt_x(self) -> float:
        if self.tilt_x_handle is not None:
            return float(self.tilt_x_handle.value)

        return 0.0

    def resolved_tilt_y(self) -> float:
        if self.tilt_y_handle is not None:
            return float(self.tilt_y_handle.value)

        return 0.0

    # Cache Management

    def get_cache_block_reasons(self) -> list[str]:
        reasons = []

        if not self.caching_enabled:
            reasons.append("zoom_disabled")

        if self.spawn_scale_handle is not None and float(self.spawn_scale_handle.value) < 0.999:
            reasons.append("spawning")

        if self.opacity_handle is not None and float(self.opacity_handle.value) < 0.999:
            reasons.append("fading")

        if self.rotation_handle is not None and abs(float(self.rotation_handle.value)) > 0.001:
            reasons.append("rotating")

        if self.isSelected():
            reasons.append("selected")

        if self.is_occluded:
            reasons.append("occluded")

        if self.is_animating:
            reasons.append("animating")

        if self.is_despawning:
            reasons.append("despawning")

        if self.is_resizing_width:
            reasons.append("resizing_width")

        if self.is_animating_keyframes:
            reasons.append("animating_keyframes")

        if self.is_animating_effect or self.pending_effect_morph:
            reasons.append("animating_effect")

        if self.is_moving_horizontally:
            reasons.append("moving_x")

        if self.is_moving_vertically:
            reasons.append("moving_y")

        if self.is_bumping_vertically:
            reasons.append("bumping_y")

        if self.is_fading_out_border or self.resolved_border_opacity() > 0.001:
            reasons.append("border_fade")

        return reasons

    def should_use_cache(self) -> bool:
        if (
            not self.caching_enabled         or
            self.isSelected()                or
            self.is_occluded                 or
            self.is_animating                or
            self.is_despawning               or
            self.is_resizing_width           or
            self.is_animating_keyframes      or
            self.is_animating_effect         or
            self.pending_effect_morph        or
            self.is_moving_horizontally      or
            self.is_moving_vertically        or
            self.is_bumping_vertically       or
            self.is_fading_out_border        or
            self.resolved_border_opacity() > 0.001
        ):
            return False

        if self.spawn_scale_handle is not None and float(self.spawn_scale_handle.value) < 0.999:
            return False

        if self.opacity_handle is not None and float(self.opacity_handle.value) < 0.999:
            return False

        if self.rotation_handle is not None and abs(float(self.rotation_handle.value)) > 0.001:
            return False

        return True

    def sync_cache_mode(self) -> None:
        target_mode = (
            QGraphicsItem.CacheMode.DeviceCoordinateCache
            if self.should_use_cache()
            else QGraphicsItem.CacheMode.NoCache
        )

        if self.cacheMode() != target_mode:
            self.setCacheMode(target_mode)

    # Geometry And Metrics

    def calculate_y_pos(self, track_name: str | None = None) -> float:
        top_margin_px = (
            Styles.Metrics.Tracks.RulerHeight +
            Styles.Metrics.Waveform.Height    +
            self.conductor.box_spacing
        )

        row_height_px = self.conductor.row_height + self.conductor.box_spacing
        resolved_name = track_name if track_name is not None else self.track
        track_row_map = self.conductor.glyph_controller.track_row_map
        track_row     = track_row_map.get(resolved_name)

        if track_row is None:
            device    = Constants.DEVICES[self.conductor.composition.model]
            track_row = device.track_names.index(str(resolved_name))

        track_top_px = top_margin_px + (track_row * row_height_px)
        offset_px    = (self.conductor.row_height - self.conductor.box_height) / 2.0

        return track_top_px + offset_px

    def resolved_y_px(self) -> float:
        return self.fixed_y_px + self.resolved_stack_y_offset() + self.resolved_bump_y_offset()

    def ms_to_px(self, ms: float) -> float:
        return ms * self.conductor.px_per_sec / 1000.0

    def px_to_ms(self, px: float) -> float:
        return px * 1000.0 / self.conductor.px_per_sec

    def boundingRect(self) -> QRectF:
        fade_margin_px = 5.0 if self.pending_fade_keyframes else 0.0
        margin_px      = self.animation_margin_px + self.border_width_px + fade_margin_px
        width_px       = self.visual_width_px

        return QRectF(
            -margin_px,
            -margin_px,
            width_px + 2 * margin_px,
            self.conductor.box_height + 2 * margin_px
        )

    # Painting

    def paint(
            self,
            painter: QPainter,
            option:  QStyleOptionGraphicsItem,
            widget:  QWidget | None = None
        ) -> None:

        if self.waiting_for_spawn:
            return

        spawn_scale = float(self.spawn_scale_handle.value) if self.spawn_scale_handle is not None else 1.0
        scale_value = float(self.scale_handle.value)       if self.scale_handle       is not None else 1.0
        total_scale = scale_value * spawn_scale
        opacity     = max(0.0, min(1.0, float(self.opacity_handle.value))) if self.opacity_handle is not None else 1.0

        if total_scale <= 0.001 or opacity <= 0.001:
            return

        width_px  = self.visual_width_px
        height_px = self.conductor.box_height

        if opacity < 0.999:
            painter.save()
            painter.setOpacity(painter.opacity() * opacity)

        tilt_x   = self.resolved_tilt_x()
        tilt_y   = self.resolved_tilt_y()
        rotation = self.resolved_rotation()

        has_transforms = (
            total_scale != 1.0 or
            tilt_x != 0        or
            tilt_y != 0        or
            abs(rotation) > 0.001
        )

        if has_transforms:
            painter.save()
            self.apply_paint_transforms(painter, width_px, height_px)

        self.draw_base_shape(painter, width_px, height_px)

        if self.pending_fade_keyframes and width_px > 30:
            self.draw_fade_keyframes(painter, width_px, height_px)

        if has_transforms:
            painter.restore()

        if opacity < 0.999:
            painter.restore()

    def apply_paint_transforms(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        center_x_px = width_px / 2.0
        center_y_px = height_px / 2.0
        spawn_scale = float(self.spawn_scale_handle.value) if self.spawn_scale_handle is not None else 1.0
        item_scale  = float(self.scale_handle.value)       if self.scale_handle       is not None else 1.0
        scale_value = item_scale * spawn_scale
        rotation    = self.resolved_rotation()

        painter.translate(center_x_px, center_y_px)

        if rotation != 0.0:
            painter.rotate(rotation)

        if scale_value != 1.0:
            painter.scale(scale_value, scale_value)

        tilt_x = self.resolved_tilt_x()
        tilt_y = self.resolved_tilt_y()

        if tilt_x != 0 or tilt_y != 0:
            transform = QTransform()
            transform.rotate(tilt_x, Qt.Axis.XAxis)
            transform.rotate(tilt_y, Qt.Axis.YAxis)

            painter.setTransform(transform * painter.transform())

        painter.translate(-center_x_px, -center_y_px)

    def update_radius(self, width_px: float) -> None:
        height_px = self.conductor.box_height
        cache_key = (round(width_px, 1), round(height_px, 1))

        if self.cached_size_key == cache_key:
            return

        self.cached_size_key = cache_key
        self.cached_width_px = width_px

        original_base_radius = (
            2.4 +
            max(0.0, min((width_px - 10.0) * 0.2,  2.0)) +
            max(0.0, min((width_px - 20.0) * 0.48, 4.8))
        )

        height_factor         = max(0.6, min(1.4, math.sqrt(height_px / 32.0)))
        calculated_radius     = original_base_radius * height_factor
        max_allowed_radius    = min(width_px * 0.42, height_px * 0.48)
        self.cached_radius_px = float(max(0.5, min(max_allowed_radius, calculated_radius)))

    def update_border_pen(self) -> None:
        opacity     = max(0.0, min(1.0, self.resolved_border_opacity()))
        red_channel = int(255 * opacity)

        self.cached_border_color.setRed(red_channel)
        self.cached_border_pen.setColor(self.cached_border_color)

    def reset_border_opacity(self) -> None:
        if self.border_opacity_handle is not None:
            self.border_opacity_handle.stop_targeting()
            self.border_opacity_handle.set_base(0.0)

        self.border_opacity_value = 0.0
        self.is_fading_out_border = False

        self.update_border_pen()
        self.sync_cache_mode()

    def snap_border_opacity_full(self) -> None:
        if self.border_opacity_handle is not None:
            self.border_opacity_handle.stop_targeting()
            self.border_opacity_handle.set_base(1.0)

        self.border_opacity_value = 1.0
        self.is_fading_out_border = False

        self.update_border_pen()
        self.sync_cache_mode()

    def update_stack_cache(self) -> None:
        depth = min(self.stack_depth, 3)

        for index in range(depth):
            alpha_channel = max(30, 90 - (index + 1) * 25)
            self.cached_stack_color_pool[index].setAlpha(alpha_channel)

        self.cached_stack_colors      = self.cached_stack_color_pool[:depth]
        self.cached_stack_label       = f"+{self.stack_depth}"
        self.cached_stack_label_width = float(QFontMetrics(self.STACK_LABEL_FONT).horizontalAdvance(self.cached_stack_label))

    @staticmethod
    def draw_glyph_rectangle(
            painter:             QPainter,
            target_rectangle:    QRectF,
            radius_px:           float,
            use_rounded_corners: bool
        ) -> None:

        if use_rounded_corners:
            painter.drawRoundedRect(target_rectangle, radius_px, radius_px)
            return

        painter.drawRect(target_rectangle)

    def resolve_paint_border_pen(self, width_px: float) -> QPen:
        if self.isSelected() or width_px >= 15.0:
            return self.cached_border_pen

        standard_width_px = self.cached_border_pen.widthF()
        minimum_limit_px  = 3.0
        factor            = max(0.0, min(1.0, (width_px - minimum_limit_px) / (15.0 - minimum_limit_px)))
        new_width_px      = standard_width_px * factor

        if new_width_px <= 0.05:
            return QPen(Qt.PenStyle.NoPen)

        pen = QPen(self.cached_border_pen)
        pen.setWidthF(new_width_px)

        return pen

    def draw_stack_backgrounds(
            self,
            painter:             QPainter,
            width_px:            float,
            height_px:           float,
            radius_px:           float,
            use_rounded_corners: bool
        ) -> None:

        painter.setPen(Qt.PenStyle.NoPen)

        for step_index, color in enumerate(reversed(self.cached_stack_colors), start = 1):
            offset_x_px = step_index * 3.0
            offset_y_px = step_index * 4.0

            painter.setBrush(color)

            target_rectangle = QRectF(
                offset_x_px,
                offset_y_px,
                max(0.0, width_px - offset_x_px),
                max(0.0, height_px - offset_y_px)
            )

            self.draw_glyph_rectangle(
                painter,
                target_rectangle,
                radius_px,
                use_rounded_corners
            )

    def draw_stack_label(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        if width_px <= 18.0 or height_px < 20.0:
            return

        painter.setFont(self.STACK_LABEL_FONT)
        painter.setPen(self.STACK_LABEL_COLOR)
        painter.drawText(
            QRectF(
                4.0,
                1.25,
                width_px - 4.0,
                height_px
            ),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self.cached_stack_label
        )

    def resolve_fill_color(self, data: dict | None) -> QColor:
        if not data or self.pending_fade_keyframes or "brightness" not in data:
            return QColor(255, 255, 255)

        brightness_percent = max(0, min(100, int(data["brightness"])))
        channel            = int(round(145.0 + 110.0 * (float(brightness_percent) / 100.0)))

        return QColor(channel, channel, channel)

    def resolve_clip_path(
            self,
            width_px:            float,
            height_px:           float,
            radius_px:           float,
            use_rounded_corners: bool
        ) -> QPainterPath:

        cache_key = (round(width_px, 1), round(height_px, 1), round(radius_px, 1), use_rounded_corners)

        if self.cached_clip_key == cache_key and self.cached_clip_path is not None:
            return self.cached_clip_path

        path      = QPainterPath()
        rectangle = QRectF(
            0.0,
            0.0,
            width_px,
            height_px
        )

        if use_rounded_corners:
            path.addRoundedRect(rectangle, radius_px, radius_px)

        else:
            path.addRect(rectangle)

        self.cached_clip_key  = cache_key
        self.cached_clip_path = path

        return path

    @staticmethod
    def extract_layer_text(data: dict) -> str:
        layers = data.get("segment_layers")

        if not layers:
            return ""

        text_parts = [
            str(layer["text"]).strip()
            for layer in layers
            if layer.get("type") == "text" and str(layer.get("text", "")).strip()
        ]

        return " ".join(text_parts)

    @staticmethod
    def has_non_text_visual_layers(data: dict) -> bool:
        layers = data.get("segment_layers")

        if not layers:
            return "segments" in data

        return any(layer.get("type", "draw") != "text" for layer in layers)

    @staticmethod
    def sample_event_metrics(
            events:         list[dict],
            time_ms:        float,
            total_segments: int
        ) -> tuple[float, float, float]:

        max_brightness = 0.0
        max_coverage   = 0.0
        weighted_sum   = 0.0
        weight_total   = 0.0
        segment_span   = float(max(1, total_segments - 1))

        for event in events:
            event_start = float(event["start"])
            event_dur   = float(event["duration"])
            event_end   = event_start + event_dur

            if event_dur <= 0.0 or time_ms < event_start or time_ms > event_end:
                continue

            local_time = max(0.0, min(1.0, (time_ms - event_start) / event_dur))

            if "keyframes" in event and event["keyframes"]:
                brightness = max(0.0, min(1.0, sample_keyframe_value(event["keyframes"], local_time) / 100.0))

            else:
                brightness = max(0.0, min(1.0, float(event.get("brightness", 100)) / 100.0))

            if "segment_levels" in event and "segments" in event:
                levels   = [max(0.0, min(1.0, float(level))) for level in event["segment_levels"]]
                segments = event["segments"]
                coverage = min(1.0, sum(levels) / float(max(1, total_segments)))

                for segment_index, level in zip(segments, levels):
                    weighted_sum += (float(segment_index) / segment_span) * level
                    weight_total += level

            elif "segments" in event and event["segments"]:
                segments = event["segments"]
                coverage = min(1.0, float(len(segments)) / float(max(1, total_segments)))

                for segment_index in segments:
                    weighted_sum += float(segment_index) / segment_span
                    weight_total += 1.0

            else:
                coverage = 1.0

            if brightness > max_brightness:
                max_brightness = brightness

            if coverage > max_coverage:
                max_coverage = coverage

        segment_position = (weighted_sum / weight_total) if weight_total > 0.0 else 0.0

        return max_brightness, max_coverage, max(0.0, min(1.0, segment_position))

    @staticmethod
    def collect_envelope_sample_times(
            events:          list[dict],
            origin_start_ms: int,
            duration_ms:     int,
            available_width: float
        ) -> list[float]:

        span_ms   = float(max(1, duration_ms))
        start_ms  = float(origin_start_ms)
        end_ms    = start_ms + span_ms
        grid_bins = max(24, min(360, int(available_width // 2.0)))

        raw_times = [
            start_ms + (float(step) / float(grid_bins)) * span_ms
            for step in range(grid_bins + 1)
        ]

        event_stride   = max(1, len(events) // 250)
        sampled_events = events if len(events) <= 250 else events[::event_stride]

        if sampled_events:
            epsilon = 0.02

            for event in sampled_events:
                event_start = float(event["start"])
                event_dur   = float(event["duration"])
                event_end   = event_start + event_dur

                if event_end < start_ms or event_start > end_ms:
                    continue

                for candidate in (
                    event_start - epsilon,
                    event_start + epsilon,
                    event_end   - epsilon,
                    event_end   + epsilon
                ):
                    if start_ms <= candidate <= end_ms:
                        raw_times.append(candidate)

                keyframes = event.get("keyframes")

                if keyframes and event_dur > 0.0:
                    for keyframe_time, _ in keyframes:
                        keyframe_ms = event_start + float(keyframe_time) * event_dur

                        if start_ms <= keyframe_ms <= end_ms:
                            raw_times.append(keyframe_ms)

        raw_times.sort()

        deduped_times = []

        for time_value in raw_times:
            if not deduped_times or (time_value - deduped_times[-1]) >= 0.005:
                deduped_times.append(time_value)

        return deduped_times

    @staticmethod
    def sample_envelope_at(envelope: list[tuple[float, float, float]], u_fraction: float) -> tuple[float, float]:
        if not envelope:
            return 0.0, 0.0

        if u_fraction <= envelope[0][0]:
            return envelope[0][1], envelope[0][2]

        if u_fraction >= envelope[-1][0]:
            return envelope[-1][1], envelope[-1][2]

        for index in range(len(envelope) - 1):
            u_start, y_start, b_start = envelope[index]
            u_end, y_end, b_end       = envelope[index + 1]

            if not (u_start <= u_fraction <= u_end):
                continue

            span = u_end - u_start

            if span <= 0.0:
                return y_end, b_end

            progress = (u_fraction - u_start) / span

            return (
                y_start + (y_end - y_start) * progress,
                b_start + (b_end - b_start) * progress
            )

        return envelope[-1][1], envelope[-1][2]

    @staticmethod
    def envelopes_differ(samples: list[tuple[float, float, float, float, float]]) -> bool:
        for _, start_y, target_y, start_b, target_b in samples:
            if abs(start_y - target_y) >= 0.015 or abs(start_b - target_b) >= 0.015:
                return True

        return False

    def build_envelope_morph_samples(
            self,
            start_envelope:  list[tuple[float, float, float]],
            target_envelope: list[tuple[float, float, float]]
        ) -> list[tuple[float, float, float, float, float]]:

        raw_u_values = sorted(
            [entry[0] for entry in start_envelope] +
            [entry[0] for entry in target_envelope]
        )

        merged_u_values = []

        for u_value in raw_u_values:
            if not merged_u_values or (u_value - merged_u_values[-1]) >= 0.0005:
                merged_u_values.append(u_value)

        if raw_u_values and merged_u_values and merged_u_values[-1] < raw_u_values[-1]:
            merged_u_values[-1] = raw_u_values[-1]

        samples = []

        for u_value in merged_u_values:
            start_y, start_b   = self.sample_envelope_at(start_envelope, u_value)
            target_y, target_b = self.sample_envelope_at(target_envelope, u_value)

            samples.append((u_value, start_y, target_y, start_b, target_b))

        return samples

    def evaluate_morphed_envelope(self) -> list[tuple[float, float, float]]:
        morph_value = float(self.effect_morph_progress_handle.value) if self.effect_morph_progress_handle is not None else 1.0
        progress    = 0.0 if self.pending_effect_morph else max(0.0, min(1.0, morph_value))

        return [
            (
                u_value,
                start_y + (target_y - start_y) * progress,
                start_b + (target_b - start_b) * progress
            )
            for u_value, start_y, target_y, start_b, target_b in self.effect_morph_samples
        ]

    def reset_effect_envelope_cache(self) -> None:
        self.stop_effect_morph()
        self.cached_effect_shape_key    = None
        self.cached_effect_envelope_key = None
        self.cached_effect_envelope     = None

    def compute_effect_envelope(
            self,
            events:          list[dict],
            origin_start_ms: int,
            duration_ms:     int,
            total_segments:  int,
            available_width: float
        ) -> list[tuple[float, float, float]]:

        sample_times = self.collect_envelope_sample_times(
            events,
            origin_start_ms,
            duration_ms,
            available_width
        )

        samples = [
            self.sample_event_metrics(events, time_ms, total_segments)
            for time_ms in sample_times
        ]

        brightness_values = [entry[0] for entry in samples]
        coverage_values   = [entry[1] for entry in samples]
        position_values   = [entry[2] for entry in samples]

        brightness_span = max(brightness_values) - min(brightness_values)
        coverage_span   = max(coverage_values)   - min(coverage_values)
        position_span   = max(position_values)   - min(position_values)

        if brightness_span >= 0.05:
            y_values = brightness_values

        elif coverage_span >= 0.05:
            y_values = coverage_values

        elif total_segments > 1 and position_span >= 0.05:
            y_values = position_values

        else:
            y_values = brightness_values

        y_values = self.smooth_envelope_values(y_values)
        span_ms  = float(duration_ms)
        start_ms = float(origin_start_ms)

        return [
            (
                max(0.0, min(1.0, (time_ms - start_ms) / span_ms)),
                y_value,
                brightness_value
            )
            
            for time_ms, y_value, brightness_value in zip(
                sample_times,
                y_values,
                brightness_values
            )
        ]

    def resolve_effect_envelope(
            self,
            events:          list[dict],
            origin_start_ms: int,
            total_segments:  int,
            available_width: float
        ) -> list[tuple[float, float, float]]:

        duration_ms = max(1, int(self.duration_ms))
        shape_key   = (
            self.glyph_id,
            id(events),
            len(events),
            origin_start_ms,
            duration_ms,
            total_segments
        )

        cache_key   = (shape_key, round(available_width, 1))

        if self.is_animating_effect or self.pending_effect_morph:
            if shape_key == self.cached_effect_shape_key:
                return self.evaluate_morphed_envelope()

            current_envelope = self.evaluate_morphed_envelope()
            new_envelope     = self.compute_effect_envelope(
                events,
                origin_start_ms,
                duration_ms,
                total_segments,
                available_width
            )

            self.cached_effect_shape_key    = shape_key
            self.cached_effect_envelope_key = cache_key

            if len(current_envelope) >= 2 and len(new_envelope) >= 2:
                morph_samples = self.build_envelope_morph_samples(current_envelope, new_envelope)

                if self.envelopes_differ(morph_samples):
                    self.effect_morph_samples = morph_samples
                    self.effect_morph_target  = new_envelope
                    self.pending_effect_morph = True

                    self.ensure_effect_morph_timer().start(0)
                    
                    return self.evaluate_morphed_envelope()

            self.cached_effect_envelope = new_envelope
            
            return new_envelope

        if self.cached_effect_envelope_key == cache_key and self.cached_effect_envelope is not None:
            return self.cached_effect_envelope

        previous_envelope  = self.cached_effect_envelope
        previous_shape     = self.cached_effect_shape_key
        drag_controller    = self.conductor.glyph_drag_controller
        is_dragging_resize = (
            self.interaction_mode in ("resize_left", "resize_right") or
            (drag_controller.is_dragging and drag_controller.current_drag_mode in ("resize_left", "resize_right"))
        )
        events_changed     = previous_shape is not None and previous_shape[:3] != shape_key[:3]

        if is_dragging_resize and not events_changed and previous_envelope is not None:
            return previous_envelope

        new_envelope = self.compute_effect_envelope(
            events,
            origin_start_ms,
            duration_ms,
            total_segments,
            available_width
        )

        shape_changed = previous_shape is not None and previous_shape != shape_key
        can_morph     = (
            previous_envelope is not None     and
            len(previous_envelope) >= 2       and
            len(new_envelope) >= 2            and
            self.glyph_animation_dosage() > 0 and
            not self.is_despawning            and
            not self.is_occluded              and
            ((not is_dragging_resize and shape_changed) or (is_dragging_resize and events_changed))
        )

        self.cached_effect_shape_key    = shape_key
        self.cached_effect_envelope_key = cache_key

        if can_morph:
            morph_samples = self.build_envelope_morph_samples(previous_envelope, new_envelope)

            if self.envelopes_differ(morph_samples):
                self.effect_morph_samples = morph_samples
                self.effect_morph_target  = new_envelope
                self.pending_effect_morph = True
                self.ensure_effect_morph_timer().start(0)
                return self.evaluate_morphed_envelope()

        self.cached_effect_envelope = new_envelope

        return new_envelope

    @staticmethod
    def smooth_envelope_values(values: list[float]) -> list[float]:
        count = len(values)

        if count < 3:
            return values

        smoothed = list(values)

        for _ in range(2):
            next_values = list(smoothed)

            for index in range(1, count - 1):
                left_delta  = abs(smoothed[index] - smoothed[index - 1])
                right_delta = abs(smoothed[index + 1] - smoothed[index])

                if left_delta < 0.25 and right_delta < 0.25:
                    next_values[index] = smoothed[index - 1] * 0.25 + smoothed[index] * 0.5 + smoothed[index + 1] * 0.25

            smoothed = next_values

        return smoothed

    def draw_effect_envelope(
            self,
            painter:         QPainter,
            left_offset_px:  float,
            available_width: float,
            height_px:       float,
            events:          list[dict],
            origin_start_ms: int,
            total_segments:  int
        ) -> None:

        envelope = self.resolve_effect_envelope(
            events,
            origin_start_ms,
            total_segments,
            available_width
        )

        if len(envelope) < 2:
            return

        pad_y    = max(5.0, height_px * 0.18)
        top_y    = pad_y
        bottom_y = height_px - pad_y
        span_y   = max(2.0, bottom_y - top_y)

        points = [
            QPointF(left_offset_px + u_fraction * available_width, bottom_y - y_level * span_y)
            for u_fraction, y_level, _ in envelope
        ]

        curve_path = QPainterPath()
        curve_path.moveTo(points[0])

        jump_threshold_px = span_y * 0.42

        for index in range(1, len(points) - 1):
            previous_point = points[index - 1]
            current_point  = points[index]
            next_point     = points[index + 1]

            is_smooth = (
                abs(current_point.y() - previous_point.y()) < jump_threshold_px and
                abs(next_point.y() - current_point.y()) < jump_threshold_px
            )

            if is_smooth:
                midpoint = QPointF(
                    (current_point.x() + next_point.x()) * 0.5,
                    (current_point.y() + next_point.y()) * 0.5
                )

                curve_path.quadTo(current_point, midpoint)

            else:
                curve_path.lineTo(current_point)

        curve_path.lineTo(points[-1])

        brightness_values = [entry[2] for entry in envelope]
        brightness_span   = max(brightness_values) - min(brightness_values)
        line_width        = max(1.5, min(float(self.keyframe_line_width_px), height_px * 0.16))
        selection_ratio   = max(0.0, min(1.0, self.resolved_border_opacity()))
        red_channel       = int(round(18.0 + 237.0 * selection_ratio))
        green_channel     = int(round(18.0 * (1.0 - selection_ratio)))
        blue_channel      = int(round(22.0 * (1.0 - selection_ratio)))

        if brightness_span >= 0.05:
            gradient = QLinearGradient(
                0.0,
                top_y,
                0.0,
                bottom_y
            )
            
            gradient.setColorAt(
                0.0,
                QColor(
                    red_channel,
                    green_channel,
                    blue_channel,
                    165
                )
            )
            
            gradient.setColorAt(
                1.0,
                QColor(
                    red_channel,
                    green_channel,
                    blue_channel,
                    42
                )
            )
            
            pen = QPen(QBrush(gradient), line_width)

        else:
            flat_alpha = int(round(42.0 + 123.0 * brightness_values[0]))
            pen        = QPen(QColor(
                red_channel,
                green_channel,
                blue_channel,
                flat_alpha
            ), line_width)

        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(curve_path)

    def resolve_badge_color(self) -> QColor:
        color = QColor(self.cached_border_color)
        color.setAlpha(77)

        return color

    def build_badge_border_path(
            self,
            x_px:      float,
            height_px: float,
            side_px:   float
        ) -> tuple[QRectF, QPainterPath, QPainterPath]:

        badge_y      = (height_px - side_px) * 0.5
        badge_rect   = QRectF(
            x_px,
            badge_y,
            side_px,
            side_px
        )

        stroke_width = max(1.4, min(float(self.keyframe_line_width_px) * 0.75, side_px * 0.17))
        outer_radius = min(5.0, side_px * 0.25)
        inner_rect   = badge_rect.adjusted(
            stroke_width,
            stroke_width,
            -stroke_width,
            -stroke_width
        )

        inner_radius = max(0.5, outer_radius - stroke_width * 0.6)

        outer_path = QPainterPath()
        outer_path.addRoundedRect(badge_rect, outer_radius, outer_radius)

        inner_path = QPainterPath()
        inner_path.addRoundedRect(inner_rect, inner_radius, inner_radius)

        border_path           = outer_path.subtracted(inner_path)
        self.active_icon_rect = badge_rect

        return badge_rect, outer_path, border_path

    def draw_image_badge(
            self,
            painter:   QPainter,
            x_px:      float,
            height_px: float,
            side_px:   float
        ) -> None:

        icon_color                         = self.resolve_badge_color()
        badge_rect, outer_path, badge_path = self.build_badge_border_path(x_px, height_px, side_px)
        left                               = badge_rect.left()
        top                                = badge_rect.top()

        mountain_path = QPainterPath()
        mountain_path.moveTo(left,                  top + side_px)
        mountain_path.lineTo(left,                  top + side_px * 0.74)
        mountain_path.lineTo(left + side_px * 0.35, top + side_px * 0.45)
        mountain_path.lineTo(left + side_px * 0.54, top + side_px * 0.68)
        mountain_path.lineTo(left + side_px * 0.72, top + side_px * 0.53)
        mountain_path.lineTo(left + side_px,        top + side_px * 0.76)
        mountain_path.lineTo(left + side_px,        top + side_px)
        mountain_path.closeSubpath()

        sun_radius = max(1.1, side_px * 0.10)
        sun_center = QPointF(left + side_px * 0.69, top + side_px * 0.33)
        sun_path   = QPainterPath()

        sun_path.addEllipse(sun_center, sun_radius, sun_radius)

        combined_path = badge_path.united(mountain_path.intersected(outer_path)).united(sun_path)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(icon_color)
        painter.drawPath(combined_path)

    def draw_video_badge(
            self,
            painter:   QPainter,
            x_px:      float,
            height_px: float,
            side_px:   float
        ) -> None:

        icon_color                = self.resolve_badge_color()
        badge_rect, _, badge_path = self.build_badge_border_path(x_px, height_px, side_px)
        center_x                  = badge_rect.center().x() + side_px * 0.04
        center_y                  = badge_rect.center().y()
        radius                    = side_px * 0.21

        play_path = QPainterPath()
        play_path.moveTo(center_x - radius * 0.75, center_y - radius)
        play_path.lineTo(center_x + radius,        center_y)
        play_path.lineTo(center_x - radius * 0.75, center_y + radius)
        play_path.closeSubpath()

        combined_path = badge_path.united(play_path)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(icon_color)
        painter.drawPath(combined_path)

    def draw_layer_text_label(
            self,
            painter:         QPainter,
            x_px:            float,
            available_width: float,
            height_px:       float,
            layer_text:      str
        ) -> None:

        if available_width < 12.0 or height_px < 20.0:
            return

        font_size = max(7, min(11, int(round(height_px * 0.34))))
        text_font = Utils.NType(font_size)
        metrics   = QFontMetrics(text_font)
        elided    = metrics.elidedText(layer_text, Qt.TextElideMode.ElideRight, max(1, int(available_width)))

        if not elided:
            return

        painter.setFont(text_font)
        painter.setPen(
            QColor(
                18,
                18,
                22,
                150
            )
        )

        painter.drawText(
            QRectF(
                x_px,
                0.5,
                available_width,
                height_px
            ),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            elided
        )

    def draw_linear_segments_preview(
            self,
            painter:         QPainter,
            left_offset_px:  float,
            available_width: float,
            height_px:       float,
            total_segments:  int,
            segments:        list[int],
            segment_levels:  list[float] | None
        ) -> None:

        if total_segments <= 1 or available_width < 12.0:
            return

        has_levels = segment_levels is not None and len(segment_levels) == len(segments)
        
        levels_map = {
            segment_index: (
                max(
                    0.0,
                    min(
                        1.0,
                        float(segment_levels[index])
                    )
                ) if has_levels else 1.0
            )

            for index, segment_index in enumerate(segments)
        }

        strip_height = max(3.0, min(5.0, height_px * 0.22))
        strip_y_px   = height_px - strip_height - 4.0
        gap_px       = 1.5 if available_width >= total_segments * 4.0 else 0.5
        cell_width   = (available_width - gap_px * float(total_segments - 1)) / float(total_segments)

        if cell_width < 1.0:
            return

        painter.setPen(Qt.PenStyle.NoPen)
        radius_px = min(1.5, strip_height * 0.5, cell_width * 0.5)

        for segment_index in range(total_segments):
            level  = levels_map.get(segment_index, 0.0)
            alpha  = int(round(24.0 + 115.0 * level)) if level > 0.0 else 22
            cell_x = left_offset_px + float(segment_index) * (cell_width + gap_px)

            painter.setBrush(
                QColor(
                    18,
                    18,
                    22,
                    alpha
                )
            )

            painter.drawRoundedRect(
                QRectF(
                    cell_x,
                    strip_y_px,
                    cell_width,
                    strip_height
                ),
                radius_px,
                radius_px
            )

    def draw_internal_preview(
            self,
            painter:             QPainter,
            width_px:            float,
            height_px:           float,
            radius_px:           float,
            use_rounded_corners: bool,
            has_stack:           bool,
            data:                dict | None
        ) -> None:

        self.active_icon_rect    = None
        self.active_badge_kind   = None
        self.active_badge_params = None

        if not data or data.get("media_pending") or width_px <= 18.0 or height_px < 14.0:
            return

        stack_visible   = has_stack and width_px > 18.0 and height_px >= 20.0

        if stack_visible and self.stack_cache_dirty:
            self.stack_cache_dirty = False
            self.update_stack_cache()
        
        badge_side      = max(10.0, min(20.0, height_px - 10.0))
        vertical_margin = (height_px - badge_side) * 0.5
        default_left_px = max(5.0, min(vertical_margin, 10.0))
        left_offset_px  = (4.0 + self.cached_stack_label_width + 5.0) if stack_visible else default_left_px
        right_margin_px = 5.0
        available_width = width_px - left_offset_px - right_margin_px

        if available_width < 8.0:
            return

        has_video   = bool(data.get("video"))
        effect_data = data.get("effect")
        effect_name = effect_data.get("name") if effect_data else None
        has_effect  = bool(effect_name and effect_name not in ("None", "Fade"))
        layer_text  = self.extract_layer_text(data)
        has_segs    = "segments" in data

        if not has_video and not has_effect and not layer_text and not has_segs:
            return

        composition    = self.conductor.composition
        device         = Constants.DEVICES[composition.model]
        can_show_badge = height_px >= 20.0 and available_width >= badge_side
        defer_badge    = bool(self.pending_fade_keyframes and width_px > 30.0)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if width_px < 30.0:
            painter.setClipPath(
                self.resolve_clip_path(
                    width_px,
                    height_px,
                    radius_px,
                    use_rounded_corners
                )
            )

        if has_video:
            if can_show_badge:
                if defer_badge:
                    badge_y                  = (height_px - badge_side) * 0.5
                    self.active_icon_rect    = QRectF(
                        left_offset_px,
                        badge_y,
                        badge_side,
                        badge_side
                    )

                    self.active_badge_kind   = "video"
                    self.active_badge_params = (left_offset_px, badge_side)

                else:
                    self.draw_video_badge(
                        painter,
                        left_offset_px,
                        height_px,
                        badge_side
                    )

                cursor_x = left_offset_px + badge_side + 5.0

            else:
                cursor_x = left_offset_px

            painter.restore()

            return

        if not has_effect:
            self.reset_effect_envelope_cache()

        if has_effect:
            events          = composition.cached_effects.get(self.glyph_id, [])
            origin_start_ms = composition.effect_event_starts.get(self.glyph_id, self.start_ms)
            total_segments  = device.get_track_segment_count(self.track) or 1

            if events:
                self.draw_effect_envelope(
                    painter,
                    left_offset_px,
                    available_width,
                    height_px,
                    events,
                    origin_start_ms,
                    total_segments
                )

            if layer_text:
                self.draw_layer_text_label(
                    painter,
                    left_offset_px,
                    available_width,
                    height_px,
                    layer_text
                )

            painter.restore()

            return

        if layer_text:
            is_matrix_image = device.is_matrix and device.is_matrix_master_track(self.track)

            if is_matrix_image and self.has_non_text_visual_layers(data) and can_show_badge:
                if defer_badge:
                    badge_y                  = (height_px - badge_side) * 0.5
                    self.active_icon_rect    = QRectF(
                        left_offset_px,
                        badge_y,
                        badge_side,
                        badge_side
                    )

                    self.active_badge_kind   = "image"
                    self.active_badge_params = (left_offset_px, badge_side)

                else:
                    self.draw_image_badge(
                        painter,
                        left_offset_px,
                        height_px,
                        badge_side
                    )

                cursor_x        = left_offset_px + badge_side + 5.0
                remaining_width = width_px - cursor_x - right_margin_px

                self.draw_layer_text_label(
                    painter,
                    cursor_x,
                    remaining_width,
                    height_px,
                    layer_text
                )

            else:
                self.draw_layer_text_label(
                    painter,
                    left_offset_px,
                    available_width,
                    height_px,
                    layer_text
                )

            painter.restore()

            return

        if device.is_matrix and device.is_matrix_master_track(self.track):
            if can_show_badge:
                if defer_badge:
                    badge_y                  = (height_px - badge_side) * 0.5
                    self.active_icon_rect    = QRectF(
                        left_offset_px,
                        badge_y,
                        badge_side,
                        badge_side
                    )

                    self.active_badge_kind   = "image"
                    self.active_badge_params = (left_offset_px, badge_side)

                else:
                    self.draw_image_badge(
                        painter,
                        left_offset_px,
                        height_px,
                        badge_side
                    )

        elif not self.pending_fade_keyframes:
            segments       = data["segments"]
            segment_levels = data.get("segment_levels")
            total_segments = device.get_track_segment_count(self.track)

            if total_segments and total_segments > 1:
                self.draw_linear_segments_preview(
                    painter,
                    left_offset_px,
                    available_width,
                    height_px,
                    total_segments,
                    segments,
                    segment_levels
                )

        painter.restore()

    def draw_base_shape(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        has_stack = self.stack_depth > 0 and abs(self.resolved_stack_y_offset()) < 1.0

        if has_stack and self.stack_cache_dirty:
            self.stack_cache_dirty = False
            self.update_stack_cache()

        self.update_radius(width_px)
        self.update_border_pen()

        radius_px           = self.cached_radius_px
        base_rect           = QRectF(
            0.0,
            0.0,
            width_px,
            height_px
        )
        pen                 = self.resolve_paint_border_pen(width_px)
        use_rounded_corners = self.cached_radius_px > 0.5 and Constants.current_settings.get("glyph_rounded_corners")
        data                = self.data
        fill_color          = self.resolve_fill_color(data)

        if has_stack:
            self.draw_stack_backgrounds(
                painter,
                width_px,
                height_px,
                radius_px,
                use_rounded_corners
            )

        painter.setPen(pen)
        painter.setBrush(fill_color)

        self.draw_glyph_rectangle(
            painter,
            base_rect,
            radius_px,
            use_rounded_corners
        )

        self.draw_internal_preview(
            painter,
            width_px,
            height_px,
            radius_px,
            use_rounded_corners,
            has_stack,
            data
        )

        if has_stack:
            self.draw_stack_label(painter, width_px, height_px)

    def resolve_active_fade_drag_time(self) -> float | None:
        if not self.fade_is_dragging or self.fade_dragged_index is None:
            return None

        logical_keyframes = self.get_logical_fade_keyframes()

        if not (0 <= self.fade_dragged_index < len(logical_keyframes)):
            return None

        return float(logical_keyframes[self.fade_dragged_index][0])

    def draw_fade_markers(
            self,
            painter:         QPainter,
            inner_width_px:  float,
            inner_height_px: float
        ) -> None:

        top_y_px    = float(self.border_width_px) + 1.0
        bottom_y_px = float(self.border_width_px) + inner_height_px - 1.0

        if bottom_y_px <= top_y_px:
            return

        marker_color = QColor(self.cached_border_color)
        marker_pen   = QPen(marker_color, 1.0)
        marker_pen.setCapStyle(Qt.PenCapStyle.RoundCap)

        for index, point in enumerate(self.pending_fade_keyframes):
            scale_factor = self.get_keyframe_dot_scale(index)

            if scale_factor <= 0.01:
                continue

            point_x_px = point[0] * inner_width_px + self.keyframe_line_padding

            marker_color.setAlpha(int(round(48.0 * scale_factor)))
            marker_pen.setColor(marker_color)
            
            painter.setPen(marker_pen)
            painter.drawLine(
                QLineF(
                    point_x_px,
                    top_y_px,
                    point_x_px,
                    bottom_y_px
                )
            )

    def draw_fade_path(
            self,
            painter:         QPainter,
            inner_width_px:  float,
            inner_height_px: float
        ) -> None:

        if len(self.pending_fade_keyframes) < 2:
            return

        self.cached_fade_pen.setColor(self.cached_border_color)
        painter.setPen(self.cached_fade_pen)

        points = [
            QPointF(
                time_fraction * inner_width_px + self.keyframe_line_padding,
                (1.0 - brightness_value / 100.0) * inner_height_px + self.border_width_px
            )
            for time_fraction, brightness_value in self.pending_fade_keyframes
        ]

        painter.drawPolyline(points)

    def draw_fade_dots(
            self,
            painter:         QPainter,
            inner_width_px:  float,
            inner_height_px: float
        ) -> None:

        painter.setPen(Qt.PenStyle.NoPen)

        fill_color       = self.resolve_fill_color(self.data)
        last_index       = len(self.pending_fade_keyframes) - 1
        active_drag_time = self.resolve_active_fade_drag_time()
        max_dot_radius   = min(3.8, max(2.6, inner_height_px * 0.14))

        for index, (time_fraction, brightness_value) in enumerate(self.pending_fade_keyframes):
            scale_factor = self.get_keyframe_dot_scale(index)

            if scale_factor <= 0.01:
                continue

            is_endpoint     = index == 0 or index == last_index
            is_dragged      = active_drag_time is not None and abs(time_fraction - active_drag_time) < 0.0005
            base_radius     = (max_dot_radius * 0.82) if is_endpoint else max_dot_radius
            resolved_radius = (base_radius + (0.6 if is_dragged else 0.0)) * scale_factor
            halo_radius     = resolved_radius + 0.9 * scale_factor
            point_center    = QPointF(
                time_fraction * inner_width_px + self.keyframe_line_padding,
                (1.0 - brightness_value / 100.0) * inner_height_px + self.border_width_px
            )

            painter.setBrush(fill_color)
            painter.drawEllipse(point_center, halo_radius, halo_radius)

            self.cached_fade_brush.setColor(self.STACK_LABEL_COLOR)
            painter.setBrush(self.cached_fade_brush)
            painter.drawEllipse(point_center, resolved_radius, resolved_radius)

    def draw_icon_mask_overlay(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        if self.active_icon_rect is None or width_px <= 2.0:
            return

        fill_opaque      = self.resolve_fill_color(self.data)
        fill_transparent = QColor(fill_opaque)
        fill_transparent.setAlpha(0)

        fade_start_x = self.active_icon_rect.right()
        fade_end_x   = min(width_px, fade_start_x + 28.0)
        gradient     = QLinearGradient(0.0, 0.0, fade_end_x, 0.0)
        solid_stop   = max(0.0, min(1.0, fade_start_x / max(1.0, fade_end_x)))

        gradient.setColorAt(0.0, fill_opaque)
        gradient.setColorAt(solid_stop, fill_opaque)
        gradient.setColorAt(1.0, fill_transparent)

        mask_bound_px = min(width_px, fade_end_x + 2.0)
        inner_rect    = QRectF(0.0, 0.0, mask_bound_px, height_px).adjusted(1.0, 1.0, -1.0, -1.0)
        use_rounded   = self.cached_radius_px > 0.5 and Constants.current_settings.get("glyph_rounded_corners")
        clip_path     = QPainterPath()

        if use_rounded:
            clip_path.addRoundedRect(inner_rect, max(0.0, self.cached_radius_px - 1.0), max(0.0, self.cached_radius_px - 1.0))

        else:
            clip_path.addRect(inner_rect)

        painter.save()
        painter.setClipPath(clip_path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(gradient))
        painter.drawRect(
            QRectF(
                0.0,
                0.0,
                fade_end_x,
                height_px
            )
        )

        painter.restore()

        if self.active_badge_params is None:
            return

        badge_x, badge_side = self.active_badge_params

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if self.active_badge_kind == "image":
            self.draw_image_badge(
                painter,
                badge_x,
                height_px,
                badge_side
            )

        elif self.active_badge_kind == "video":
            self.draw_video_badge(
                painter,
                badge_x,
                height_px,
                badge_side
            )

        painter.restore()

    def draw_fade_keyframes(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        inner_width_px  = width_px - 2 * self.keyframe_line_padding
        inner_height_px = height_px - 2 * self.border_width_px

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        self.draw_fade_markers(painter, inner_width_px, inner_height_px)
        self.draw_fade_path(painter, inner_width_px, inner_height_px)
        self.draw_fade_dots(painter, inner_width_px, inner_height_px)
        self.draw_icon_mask_overlay(painter, width_px, height_px)

        painter.restore()

    def get_logical_fade_keyframes(self) -> list[tuple[float, float | int]]:
        if self.is_animating_keyframes:
            return list(self.keyframe_animation_target)

        return list(self.pending_fade_keyframes)

    def get_current_dot_scales(self) -> list[float]:
        if len(self.pending_fade_dot_scales) == len(self.pending_fade_keyframes):
            return list(self.pending_fade_dot_scales)

        return [1.0] * len(self.pending_fade_keyframes)

    def get_keyframe_dot_scale(self, index: int) -> float:
        if 0 <= index < len(self.pending_fade_dot_scales):
            return max(0.0, min(1.0, float(self.pending_fade_dot_scales[index])))

        return 1.0

    # Animations

    @staticmethod
    def glyph_animation_dosage() -> int:
        return Constants.current_settings.get("glyph_animation", 10)

    def set_animating(self, active: bool) -> None:
        if self.is_despawning and not active:
            return

        if self.is_animating == active:
            self.sync_cache_mode()
            return

        self.prepareGeometryChange()

        self.is_animating        = active
        self.animation_margin_px = 15.0 if active else 0.0

        self.sync_cache_mode()
        self.update()

    def fade_in_animation(self) -> None:
        self.is_fading_out_border = False
        self.sync_cache_mode()

        border_handle = self.ensure_border_opacity_handle()
        border_handle.play_curve(
            keyframes                  = [(0.0, border_handle.value), (1.0, 1.0)],
            duration_ms                = 400,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def fade_out_animation(self) -> None:
        if self.is_occluded:
            self.reset_border_opacity()
            return

        self.is_fading_out_border = True
        self.sync_cache_mode()

        border_handle = self.ensure_border_opacity_handle()
        border_handle.play_curve(
            keyframes                  = [(0.0, border_handle.value), (1.0, 0.0)],
            duration_ms                = 400,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.fade_out_callback
        )

    def spawn_animation(
            self,
            animate:  bool = True,
            delay_ms: int  = 0
        ) -> None:

        dosage = self.glyph_animation_dosage()

        if not animate or dosage <= 0:
            self.has_pending_spawn = False
            self.waiting_for_spawn = False

            if self.spawn_scale_handle is not None:
                self.spawn_scale_handle.set_base(1.0)

            if self.opacity_handle is not None:
                self.opacity_handle.set_base(1.0)

            if self.rotation_handle is not None:
                self.rotation_handle.set_base(0.0)

            return

        if delay_ms > 0:
            self.pending_spawn_delay_ms = delay_ms
            self.pending_spawn_dosage   = dosage
            self.has_pending_spawn      = True
            self.waiting_for_spawn      = True
            return

        self.has_pending_spawn = False
        self.waiting_for_spawn = False
        self.set_animating(True)
        self.play_spawn_curve(dosage, 400, 0)

    def play_spawn_curve(
            self,
            dosage:      int,
            duration_ms: int,
            delay_ms:    int
        ) -> None:

        if dosage <= 5:
            opacity_handle = self.ensure_opacity_handle()
            opacity_handle.set_base(0.0)
            opacity_handle.play_curve(
                keyframes       = [(0.0, 0.0), (1.0, 1.0)],
                duration_ms     = 260,
                delay_ms        = delay_ms,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = self.on_spawn_finished
            )

            return

        if dosage >= 15:
            spawn_scale_handle = self.ensure_spawn_scale_handle()
            rotation_handle    = self.ensure_rotation_handle()
            start_angle        = float(rotation_handle.value)

            if abs(start_angle) < 1.0:
                start_angle = random.choice((-10.0, 10.0))

            spawn_scale_handle.set_base(0.0)
            rotation_handle.set_base(start_angle)

            spawn_scale_handle.play_curve(
                keyframes       = [(0.0, 0.0), (1.0, 1.0)],
                duration_ms     = duration_ms + 60,
                delay_ms        = delay_ms,
                easing_function = LoomEngine.Easing.ease_out_back,
                finished        = self.on_spawn_finished
            )

            rotation_handle.play_curve(
                keyframes       = [(0.0, start_angle), (1.0, 0.0)],
                duration_ms     = duration_ms + 120,
                delay_ms        = delay_ms,
                easing_function = LoomEngine.Easing.ease_out_elastic
            )
            return

        spawn_scale_handle = self.ensure_spawn_scale_handle()
        spawn_scale_handle.set_base(0.0)
        spawn_scale_handle.play_curve(
            keyframes       = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms     = duration_ms,
            delay_ms        = delay_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_spawn_finished
        )

    def start_pending_spawn(self) -> None:
        if not self.has_pending_spawn:
            return

        self.has_pending_spawn = False
        self.waiting_for_spawn = False

        if not self.isVisible() or self.is_occluded or self.scene() is None:
            return

        dosage = self.pending_spawn_dosage or self.glyph_animation_dosage()

        if dosage <= 0:
            return

        self.set_animating(True)
        self.play_spawn_curve(dosage, 420, self.pending_spawn_delay_ms)

    def cancel_pending_spawn(self) -> None:
        self.has_pending_spawn = False
        self.waiting_for_spawn = False

    def prepare_for_despawn(self) -> None:
        data = self.data

        if not data:
            return

        self.despawn_duration_ms = data["duration"]
        self.despawn_start_ms    = data["start"]

    def despawn_animation(self) -> None:
        dosage = self.glyph_animation_dosage()

        if dosage <= 0:
            self.on_despawn_finished()
            return

        self.prepare_for_despawn()
        self.set_animating(True)

        if dosage <= 5:
            opacity_handle = self.ensure_opacity_handle()
            opacity_handle.play_curve(
                keyframes       = [(0.0, float(opacity_handle.value)), (1.0, 0.0)],
                duration_ms     = 220,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = self.on_despawn_finished
            )

            return

        if dosage >= 15:
            rotation_handle = self.ensure_rotation_handle()
            rotation_handle.play_curve(
                keyframes       = [(0.0, float(rotation_handle.value)), (1.0, random.choice((-12.0, 12.0)))],
                duration_ms     = 320,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

            self.ensure_scale_handle().play_curve(
                keyframes       = [(0.0, 1.0), (1.0, 0.0)],
                duration_ms     = 320,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = self.on_despawn_finished
            )

            return

        self.ensure_scale_handle().play_curve(
            keyframes       = [(0.0, 1.0), (1.0, 0.0)],
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_despawn_finished
        )

    def marquee_select_animation(self) -> None:
        dosage = self.glyph_animation_dosage()

        if dosage <= 0:
            return

        self.set_animating(True)

        if self.scale_handle is not None:
            self.scale_handle.stop()

        if self.rotation_handle is not None:
            self.rotation_handle.stop()
            self.rotation_handle.set_base(0.0)

        if self.opacity_handle is not None:
            self.opacity_handle.stop()

        if dosage <= 5:
            self.ensure_opacity_handle().play_curve(
                keyframes       = [(0.0, 1.0), (0.4, 0.72), (1.0, 1.0)],
                duration_ms     = 260,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = lambda: self.set_animating(False)
            )
            return

        scale_delta = 0.075 * self.size_animation_factor()

        if dosage >= 15:
            wobble = random.choice((-3.5, 3.5)) * self.size_animation_factor()

            self.ensure_rotation_handle().play_curve(
                keyframes       = [(0.0, 0.0), (0.35, wobble), (0.7, -wobble * 0.5), (1.0, 0.0)],
                duration_ms     = 520,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

            self.ensure_scale_handle().play_curve(
                keyframes       = [
                    (0.0, 1.000),
                    (0.45, 1.0 + scale_delta * 1.4),
                    (1.0, 1.000)
                ],
                duration_ms     = 520,
                easing_function = LoomEngine.Easing.ease_out_back,
                finished        = lambda: self.set_animating(False)
            )

            return

        self.ensure_scale_handle().play_curve(
            keyframes       = [
                (0.0, 1.000),
                (0.5, 1.0 + scale_delta),
                (1.0, 1.000)
            ],
            duration_ms     = 500,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = lambda: self.set_animating(False)
        )

    def copy_feedback_animation(self) -> None:
        dosage = self.glyph_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.ensure_opacity_handle().play_curve(
                keyframes                  = [(0.0, 1.0), (0.5, 0.65), (1.0, 1.0)],
                duration_ms                = 160,
                easing_function            = LoomEngine.Easing.linear,
                multiply_duration_by_speed = False
            )
            return

        scale_delta  = 0.08 * self.size_animation_factor()
        scale_handle = self.ensure_scale_handle()
        scale_handle.stop()
        scale_handle.play_curve(
            keyframes                  = [
                (0.00, 1.0 + scale_delta),
                (0.25, 1.0),
                (0.50, 1.0 + scale_delta),
                (1.00, 1.0)
            ],
            duration_ms                = 125,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False
        )

    def size_animation_factor(self) -> float:
        glyph_size_px = max(self.visual_width_px, float(self.conductor.box_height), 1.0)
        return min(1.0, Constants.SIZE_ANIMATION_REFERENCE_PX / glyph_size_px)

    def press_animation(self, position: QPointF) -> None:
        dosage = self.glyph_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.set_animating(True)
            self.ensure_opacity_handle().play_curve(
                keyframes       = [(0.0, 1.0), (0.4, 0.78), (1.0, 1.0)],
                duration_ms     = 220,
                easing_function = LoomEngine.Easing.ease_out_cubic,
                finished        = lambda: self.set_animating(False)
            )

            return

        target_tilt_x, target_tilt_y = self.calculate_target_tilt(position)
        animation_factor             = self.size_animation_factor()
        target_tilt_x               *= animation_factor
        target_tilt_y               *= animation_factor

        self.set_animating(True)
        tilt_x_handle = self.ensure_tilt_x_handle()
        tilt_y_handle = self.ensure_tilt_y_handle()

        if dosage >= 15:
            tilt_x_handle.play_curve(
                keyframes       = [
                    (0.0, float(tilt_x_handle.value)),
                    (0.3, target_tilt_x * 1.25),
                    (1.0, 0.0)
                ],
                duration_ms     = 760,
                easing_function = LoomEngine.Easing.ease_out_elastic
            )

            tilt_y_handle.play_curve(
                keyframes       = [
                    (0.0, float(tilt_y_handle.value)),
                    (0.3, target_tilt_y * 1.25),
                    (1.0, 0.0)
                ],
                duration_ms     = 760,
                easing_function = LoomEngine.Easing.ease_out_elastic,
                finished        = lambda: self.set_animating(False)
            )

            return

        tilt_x_handle.play_curve(
            keyframes       = [
                (0.0, tilt_x_handle.value),
                (0.5, target_tilt_x),
                (1.0, 0.0)
            ],
            duration_ms     = 700,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        tilt_y_handle.play_curve(
            keyframes       = [
                (0.0, tilt_y_handle.value),
                (0.5, target_tilt_y),
                (1.0, 0.0)
            ],
            duration_ms     = 700,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = lambda: self.set_animating(False)
        )

    def animate_horizontal_move(self, target_x_px: float) -> None:
        current_x_px = self.pos().x()
        dosage       = self.glyph_animation_dosage()

        if abs(current_x_px - target_x_px) < 0.5 or dosage <= 0:
            self.stop_horizontal_move()
            self.setPos(target_x_px, self.resolved_y_px())

            return

        self.is_moving_horizontally = True
        self.sync_cache_mode()

        easing = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic

        self.ensure_position_x_handle().play_curve(
            keyframes                  = [
                (0.0, current_x_px),
                (1.0, target_x_px)
            ],
            duration_ms                = 260 if dosage >= 15 else 220,
            easing_function            = easing,
            multiply_duration_by_speed = False,
            finished                   = self.on_horizontal_move_finished
        )

    def animate_vertical_move(self, target_y_px: float) -> None:
        current_y_px = self.fixed_y_px
        dosage       = self.glyph_animation_dosage()

        if abs(current_y_px - target_y_px) < 0.5 or dosage <= 0:
            self.stop_vertical_move()
            self.fixed_y_px = target_y_px
            self.setPos(self.pos().x(), self.resolved_y_px())

            return

        self.is_moving_vertically = True
        self.sync_cache_mode()

        easing = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic

        self.ensure_position_y_handle().play_curve(
            keyframes                  = [
                (0.0, current_y_px),
                (1.0, target_y_px)
            ],
            duration_ms                = 260 if dosage >= 15 else 220,
            easing_function            = easing,
            multiply_duration_by_speed = False,
            finished                   = self.on_vertical_move_finished
        )

    def start_vertical_refusal(self, direction: int) -> None:
        dosage = self.glyph_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.set_animating(True)
            self.ensure_opacity_handle().play_curve(
                keyframes                  = [(0.0, 1.0), (0.5, 0.7), (1.0, 1.0)],
                duration_ms                = 180,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False,
                finished                   = lambda: self.set_animating(False)
            )

            return

        self.is_bumping_vertically = True
        target_offset              = float(direction) * (14.0 if dosage >= 15 else 10.0)
        easing                     = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic
        bump_handle                = self.ensure_bump_y_offset_handle()

        bump_handle.stop()
        bump_handle.set_target(
            value                      = target_offset,
            duration_ms                = 110 if dosage >= 15 else 90,
            easing_function            = easing,
            multiply_duration_by_speed = False
        )

        if dosage >= 15:
            wobble          = 4.0 * self.size_animation_factor() * float(direction)
            rotation_handle = self.ensure_rotation_handle()
            tilt_x_handle   = self.ensure_tilt_x_handle()

            self.set_animating(True)
            rotation_handle.play_curve(
                keyframes                  = [
                    (0.0,  float(rotation_handle.value)),
                    (0.3,  -wobble),
                    (0.65, wobble * 0.75),
                    (1.0,  0.0)
                ],
                duration_ms                = 280,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False,
                finished                   = lambda: self.set_animating(False)
            )

            tilt_x_handle.play_curve(
                keyframes                  = [
                    (0.0, float(tilt_x_handle.value)),
                    (0.4, float(direction) * 18.0 * self.size_animation_factor()),
                    (1.0, 0.0)
                ],
                duration_ms                = 280,
                easing_function            = LoomEngine.Easing.ease_out_elastic,
                multiply_duration_by_speed = False
            )

    def end_vertical_refusal(self) -> None:
        dosage                     = self.glyph_animation_dosage()
        self.is_bumping_vertically = False

        if self.bump_y_offset_handle is None:
            self.sync_scene_visibility()
            return

        self.bump_y_offset_handle.stop_targeting()

        if dosage <= 0:
            self.bump_y_offset_handle.set_base(0.0)
            self.sync_scene_visibility()

            return

        self.bump_y_offset_handle.set_target(
            value                      = 0.0,
            duration_ms                = 260 if dosage >= 15 else 160,
            easing_function            = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def animate_width_resize(self, target_width_px: float) -> None:
        current_width_px = self.visual_width_px
        dosage           = self.glyph_animation_dosage()

        if abs(current_width_px - target_width_px) < 0.5 or dosage <= 0:
            self.stop_width_animation()
            self.current_width_px = target_width_px
            self.prepareGeometryChange()
            self.update()

            return

        self.is_resizing_width = True
        self.sync_cache_mode()

        easing = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic

        self.ensure_width_handle().play_curve(
            keyframes                  = [
                (0.0, current_width_px),
                (1.0, target_width_px)
            ],
            duration_ms                = 260 if dosage >= 15 else 220,
            easing_function            = easing,
            multiply_duration_by_speed = False,
            finished                   = self.on_width_animation_finished
        )

    def pulse_vertical_tilt(self, direction: int) -> None:
        dosage = self.glyph_animation_dosage()

        if dosage <= 0:
            return

        self.set_animating(True)

        if dosage <= 5:
            self.ensure_opacity_handle().play_curve(
                keyframes                  = [(0.0, 1.0), (0.4, 0.72), (1.0, 1.0)],
                duration_ms                = 200,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False,
                finished                   = lambda: self.set_animating(False)
            )

            return

        multiplier    = 1.35 if dosage >= 15 else 1.0
        target_tilt   = float(direction) * 14.0 * multiplier * self.size_animation_factor()
        easing        = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_cubic
        tilt_x_handle = self.ensure_tilt_x_handle()

        tilt_x_handle.play_curve(
            keyframes                  = [
                (0.0, float(tilt_x_handle.value)),
                (0.35, target_tilt),
                (1.0, 0.0)
            ],
            duration_ms                = 340 if dosage >= 15 else 280,
            easing_function            = easing,
            multiply_duration_by_speed = False,
            finished                   = lambda: self.set_animating(False)
        )

    def snapshot_keyframe_animation_components(self) -> tuple[
            list[tuple[float, float]],
            list[float],
            list[tuple[float, float, float]]
        ]:

        if not self.is_animating_keyframes:
            active_points = [
                (round(float(point[0]), 6), float(point[1]))
                for point in self.pending_fade_keyframes
            ]

            return active_points, self.get_current_dot_scales(), []

        progress_val  = float(self.keyframe_progress_handle.value) if self.keyframe_progress_handle is not None else 1.0
        progress      = max(0.0, min(1.0, progress_val))
        active_points = []
        active_scales = []

        for start_point, target_point, start_scale in zip(
                self.keyframe_animation_start,
                self.keyframe_animation_target,
                self.keyframe_animation_start_scales
            ):
            
            active_points.append(
                (
                    start_point[0] + (target_point[0] - start_point[0]) * progress,
                    start_point[1] + (target_point[1] - start_point[1]) * progress
                )
            )
            
            active_scales.append(start_scale + (1.0 - start_scale) * progress)

        dying_entries = []

        for dying_time, dying_start_value, dying_start_scale in self.keyframe_dying_points:
            target_curve_value = sample_keyframe_value(active_points, dying_time)
            dying_entries.append(
                (
                    dying_time,
                    dying_start_value + (target_curve_value - dying_start_value) * progress,
                    dying_start_scale * (1.0 - progress)
                )
            )

        return active_points, active_scales, dying_entries

    @staticmethod
    def absorb_matching_dying_point(
            dying_entries: list[tuple[float, float, float]],
            target_time:   float
        ) -> tuple[float, float] | None:

        for entry_index, (dying_time, dying_value, dying_scale) in enumerate(dying_entries):
            if abs(dying_time - target_time) <= 0.0005:
                dying_entries.pop(entry_index)
                return dying_value, dying_scale

        return None

    def build_keyframe_transition_components(
            self,
            normalized_target: list[tuple[float, float]],
            inserted_index:    int | None,
            deleted_index:     int | None
        ) -> tuple[
            list[tuple[float, float]],
            list[float],
            list[tuple[float, float, float]]
        ]:

        active_points, active_scales, dying_entries = self.snapshot_keyframe_animation_components()
        current_visual                              = list(self.pending_fade_keyframes) or list(active_points)

        if inserted_index is not None and len(normalized_target) == len(active_points) + 1:
            return self.build_inserted_transition_components(
                normalized_target,
                inserted_index,
                active_points,
                active_scales,
                dying_entries,
                current_visual
            )

        if deleted_index is not None and len(active_points) == len(normalized_target) + 1:
            return self.build_deleted_transition_components(
                deleted_index,
                active_points,
                active_scales,
                dying_entries
            )

        if len(active_points) == len(normalized_target):
            return active_points, active_scales, dying_entries

        return self.build_matched_transition_components(
            normalized_target,
            active_points,
            active_scales,
            dying_entries,
            current_visual
        )

    def build_inserted_transition_components(
            self,
            normalized_target: list[tuple[float, float]],
            inserted_index:    int,
            active_points:     list[tuple[float, float]],
            active_scales:     list[float],
            dying_entries:     list[tuple[float, float, float]],
            current_visual:    list[tuple[float, float | int]]
        ) -> tuple[
            list[tuple[float, float]],
            list[float],
            list[tuple[float, float, float]]
        ]:

        new_time = normalized_target[inserted_index][0]
        absorbed = self.absorb_matching_dying_point(dying_entries, new_time)

        if absorbed is not None:
            inserted_value, inserted_scale = absorbed

        else:
            inserted_value = sample_keyframe_value(current_visual, new_time)
            inserted_scale = 0.0

        start_points = list(active_points)
        start_scales = list(active_scales)

        start_points.insert(inserted_index, (new_time, inserted_value))
        start_scales.insert(inserted_index, inserted_scale)

        return start_points, start_scales, dying_entries

    @staticmethod
    def build_deleted_transition_components(
            deleted_index: int,
            active_points: list[tuple[float, float]],
            active_scales: list[float],
            dying_entries: list[tuple[float, float, float]]
        ) -> tuple[
            list[tuple[float, float]],
            list[float],
            list[tuple[float, float, float]]
        ]:

        deleted_point = active_points[deleted_index]
        deleted_scale = active_scales[deleted_index]
        start_points  = [point for index, point in enumerate(active_points) if index != deleted_index]
        start_scales  = [scale for index, scale in enumerate(active_scales) if index != deleted_index]

        dying_entries.append((deleted_point[0], deleted_point[1], deleted_scale))

        return start_points, start_scales, dying_entries

    def build_matched_transition_components(
            self,
            normalized_target: list[tuple[float, float]],
            active_points:     list[tuple[float, float]],
            active_scales:     list[float],
            dying_entries:     list[tuple[float, float, float]],
            current_visual:    list[tuple[float, float | int]]
        ) -> tuple[
            list[tuple[float, float]],
            list[float],
            list[tuple[float, float, float]]
        ]:

        used_indices = set()
        start_points = []
        start_scales = []

        for target_time, target_value in normalized_target:
            matched_index = None

            for candidate_index, candidate_point in enumerate(active_points):
                if candidate_index in used_indices:
                    continue

                if abs(candidate_point[0] - target_time) <= 0.0005:
                    matched_index = candidate_index
                    break

            if matched_index is not None:
                used_indices.add(matched_index)
                start_points.append(active_points[matched_index])
                start_scales.append(active_scales[matched_index])

                continue

            absorbed = self.absorb_matching_dying_point(dying_entries, target_time)

            if absorbed is not None:
                start_points.append((target_time, absorbed[0]))
                start_scales.append(absorbed[1])
                continue

            start_points.append((target_time, sample_keyframe_value(current_visual, target_time)))
            start_scales.append(0.0)

        for candidate_index, candidate_point in enumerate(active_points):
            if candidate_index not in used_indices:
                dying_entries.append((candidate_point[0], candidate_point[1], active_scales[candidate_index]))

        return start_points, start_scales, dying_entries

    def evaluate_keyframe_animation_frame(self, progress: float) -> None:
        resolved_progress = max(0.0, min(1.0, float(progress)))
        active_points     = []
        active_scales     = []

        for start_point, target_point, start_scale in zip(
                self.keyframe_animation_start,
                self.keyframe_animation_target,
                self.keyframe_animation_start_scales
            ):

            active_points.append(
                (
                    start_point[0] + (target_point[0] - start_point[0]) * resolved_progress,
                    start_point[1] + (target_point[1] - start_point[1]) * resolved_progress
                )
            )
            active_scales.append(start_scale + (1.0 - start_scale) * resolved_progress)

        combined = [
            (point[0], point[1], scale, 0)
            for point, scale in zip(active_points, active_scales)
        ]

        for dying_time, dying_start_value, dying_start_scale in self.keyframe_dying_points:
            target_curve_value = sample_keyframe_value(active_points, dying_time)
            combined.append(
                (
                    dying_time,
                    dying_start_value + (target_curve_value - dying_start_value) * resolved_progress,
                    dying_start_scale * (1.0 - resolved_progress),
                    1
                )
            )

        combined.sort(key = lambda entry: (entry[0], entry[3]))

        self.pending_fade_keyframes  = [(entry[0], entry[1]) for entry in combined]
        self.pending_fade_dot_scales = [entry[2] for entry in combined]

    def update_animated_keyframe_target(
            self,
            index:      int,
            new_point:  tuple[float, float | int],
            snap_start: bool = False
        ) -> None:

        if not (0 <= index < len(self.keyframe_animation_target)):
            return

        resolved_point                        = (round(float(new_point[0]), 6), float(new_point[1]))
        self.keyframe_animation_target[index] = resolved_point

        if index < len(self.keyframe_animation_start):
            if snap_start:
                self.keyframe_animation_start[index] = resolved_point

            else:
                self.keyframe_animation_start[index] = (
                    resolved_point[0],
                    self.keyframe_animation_start[index][1]
                )

        progress_val = float(self.keyframe_progress_handle.value) if self.keyframe_progress_handle is not None else 1.0
        progress     = max(0.0, min(1.0, progress_val))

        self.evaluate_keyframe_animation_frame(progress)
        self.update()

    def animate_keyframes_transition(
            self,
            target_keyframes: list[tuple[float, float | int]],
            inserted_index:   int | None = None,
            deleted_index:    int | None = None
        ) -> None:

        normalized_target = [
            (round(float(point[0]), 6), float(point[1]))
            for point in target_keyframes
        ]

        if self.glyph_animation_dosage() <= 0:
            self.stop_keyframe_animation()
            self.prepareGeometryChange()
            self.pending_fade_keyframes  = list(normalized_target)
            self.pending_fade_dot_scales = [1.0] * len(normalized_target)

            if not self.fade_is_dragging:
                self.fade_initial_keyframes = list(normalized_target)

            self.update()
            
            return

        current_logical = [
            (round(float(point[0]), 6), float(point[1]))
            for point in self.get_logical_fade_keyframes()
        ]

        if not self.is_animating_keyframes and not self.keyframe_dying_points and current_logical == normalized_target:
            return

        start_points, start_scales, dying_entries = self.build_keyframe_transition_components(
            normalized_target,
            inserted_index,
            deleted_index
        )

        self.keyframe_animation_token += 1
        token                          = self.keyframe_animation_token

        progress_handle = self.ensure_keyframe_progress_handle()
        progress_handle.stop()

        self.keyframe_animation_start        = start_points
        self.keyframe_animation_target       = normalized_target
        self.keyframe_animation_start_scales = start_scales
        self.keyframe_dying_points           = dying_entries
        self.is_animating_keyframes          = True

        self.evaluate_keyframe_animation_frame(0.0)
        self.set_animating(True)

        progress_handle.play_curve(
            keyframes                  = [
                (0.0, 0.0),
                (1.0, 1.0)
            ],
            duration_ms                = 240,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = lambda: self.on_keyframe_animation_finished(token)
        )

    # Animation Callbacks

    def on_keyframe_progress_changed(self, progress: float) -> None:
        if not self.is_animating_keyframes:
            return

        self.evaluate_keyframe_animation_frame(progress)
        self.update()

    def on_keyframe_animation_finished(self, token: int | None = None) -> None:
        if token is not None and token != self.keyframe_animation_token:
            return

        self.is_animating_keyframes  = False
        self.pending_fade_keyframes  = list(self.keyframe_animation_target)
        self.pending_fade_dot_scales = [1.0] * len(self.pending_fade_keyframes)
        self.keyframe_dying_points   = []

        if not self.fade_is_dragging:
            self.fade_initial_keyframes = list(self.pending_fade_keyframes)

        self.set_animating(False)
        self.update()

    def stop_keyframe_animation(self) -> None:
        self.keyframe_animation_token += 1
        self.is_animating_keyframes    = False
        self.keyframe_dying_points     = []

        if self.keyframe_progress_handle is not None:
            self.keyframe_progress_handle.stop()
            self.keyframe_progress_handle.stop_targeting()

        self.set_animating(False)

    def start_pending_effect_morph(self) -> None:
        if not self.pending_effect_morph or self.is_despawning or self.scene() is None:
            self.pending_effect_morph = False
            return

        self.pending_effect_morph = False

        if self.glyph_animation_dosage() <= 0 or not self.effect_morph_samples:
            self.is_animating_effect    = False
            self.cached_effect_envelope = list(self.effect_morph_target)
            self.sync_cache_mode()
            self.update()
            
            return

        self.is_animating_effect = True
        self.sync_cache_mode()

        morph_handle = self.ensure_effect_morph_progress_handle()
        morph_handle.stop()
        morph_handle.set_base(0.0)
        morph_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 240,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_effect_morph_finished
        )

    def on_effect_morph_progress_changed(self, progress: float) -> None:
        if not self.is_animating_effect:
            return

        self.update()

    def on_effect_morph_finished(self) -> None:
        self.is_animating_effect    = False
        self.cached_effect_envelope = list(self.effect_morph_target)
        self.effect_morph_samples   = []
        self.effect_morph_target    = []

        self.sync_cache_mode()
        self.update()

    def stop_effect_morph(self) -> None:
        self.is_animating_effect  = False
        self.pending_effect_morph = False
        self.effect_morph_samples = []
        self.effect_morph_target  = []

        if self.effect_morph_timer is not None and self.effect_morph_timer.isActive():
            self.effect_morph_timer.stop()

        if self.effect_morph_progress_handle is not None:
            self.effect_morph_progress_handle.stop()
            self.effect_morph_progress_handle.set_base(1.0)

        self.sync_cache_mode()

    def stop_horizontal_move(self) -> None:
        self.is_moving_horizontally = False

        if self.position_x_handle is not None:
            self.position_x_handle.stop_targeting()

        self.sync_cache_mode()

    def stop_vertical_move(self) -> None:
        self.is_moving_vertically = False

        if self.position_y_handle is not None:
            self.position_y_handle.stop_targeting()

        self.sync_cache_mode()

    def stop_vertical_refusal(self) -> None:
        self.is_bumping_vertically = False

        if self.bump_y_offset_handle is not None:
            self.bump_y_offset_handle.stop()
            self.bump_y_offset_handle.set_base(0.0)

        self.sync_cache_mode()

    def stop_width_animation(self) -> None:
        self.is_resizing_width = False

        if self.width_handle is not None:
            self.width_handle.stop_targeting()

        self.sync_cache_mode()

    def capture_current_visual_state(self) -> None:
        if self.spawn_scale_handle is not None and float(self.spawn_scale_handle.value) < 1.0:
            self.spawn_scale_handle.stop()
            self.spawn_scale_handle.set_base(1.0)
            self.set_animating(False)

        if self.opacity_handle is not None and float(self.opacity_handle.value) < 1.0:
            self.opacity_handle.stop()
            self.opacity_handle.set_base(1.0)
            self.set_animating(False)

        if self.rotation_handle is not None and abs(float(self.rotation_handle.value)) > 0.001:
            self.rotation_handle.stop()
            self.rotation_handle.set_base(0.0)
            self.set_animating(False)

        self.stop_vertical_refusal()

        was_animating = self.is_moving_horizontally or self.is_moving_vertically or self.is_resizing_width

        if not was_animating:
            return

        self.stop_horizontal_move()
        self.stop_vertical_move()
        self.stop_width_animation()

        current_start_ms    = max(0, int(round(self.px_to_ms(self.pos().x()))))
        current_duration_ms = max(10, int(round(self.px_to_ms(self.visual_width_px))))
        glyph_data          = self.data

        if glyph_data is not None:
            glyph_data["start"]    = current_start_ms
            glyph_data["duration"] = current_duration_ms

        self.setPos(self.ms_to_px(current_start_ms), self.resolved_y_px())
        self.current_width_px = self.ms_to_px(current_duration_ms)

        self.conductor.composition.glyphs.mark_dirty(self.glyph_id)
        self.prepareGeometryChange()
        self.sync_cache_mode()
        self.update()

        self.conductor.glyph_controller.elements_changed.emit()
        self.conductor.glyph_controller.refresh_all_occlusion()

    def on_visual_property_changed(self, value: object) -> None:
        self.update()

    def on_border_opacity_changed(self, value: float) -> None:
        self.border_opacity_value = float(value)
        self.update_border_pen()
        self.update()

    def on_stack_y_offset_changed(self, value: float) -> None:
        self.setPos(self.pos().x(), self.resolved_y_px())
        self.update()

    def on_bump_y_offset_changed(self, value: float) -> None:
        self.setPos(self.pos().x(), self.resolved_y_px())
        self.update()

    def on_position_x_changed(self, value: float) -> None:
        self.setPos(value, self.resolved_y_px())
        self.update()

    def on_position_y_changed(self, value: float) -> None:
        self.fixed_y_px = value
        self.setPos(self.pos().x(), self.resolved_y_px())
        self.update()

    def on_width_changed(self, value: float) -> None:
        self.prepareGeometryChange()
        self.current_width_px = value
        self.update()

    def on_horizontal_move_finished(self) -> None:
        self.is_moving_horizontally = False
        self.sync_cache_mode()
        self.sync_scene_visibility()

    def on_vertical_move_finished(self) -> None:
        self.is_moving_vertically = False
        self.sync_cache_mode()
        self.sync_scene_visibility()
        self.conductor.glyph_controller.schedule_occlusion_refresh_for_track(self.track)

    def on_width_animation_finished(self) -> None:
        self.is_resizing_width = False
        self.sync_cache_mode()
        self.sync_scene_visibility()

    def fade_out_callback(self) -> None:
        self.is_fading_out_border = False

        if self.is_animating:
            self.set_animating(False)

        self.sync_cache_mode()

    def on_spawn_finished(self) -> None:
        if self.spawn_scale_handle is not None:
            self.spawn_scale_handle.set_base(1.0)

        if self.opacity_handle is not None:
            self.opacity_handle.set_base(1.0)

        if self.rotation_handle is not None:
            self.rotation_handle.set_base(0.0)

        self.set_animating(False)

    def on_despawn_finished(self) -> None:
        self.clear_edge_cursor_target()
        self.stop_keyframe_animation()
        self.stop_effect_morph()
        self.stop_horizontal_move()
        self.stop_vertical_move()
        self.stop_vertical_refusal()
        self.stop_width_animation()

        glyph_controller = self.conductor.glyph_controller
        glyph_controller.pinned_glyph_ids.discard(self.glyph_id)
        glyph_controller.active_scene_ids.discard(self.glyph_id)

        if self.has_loom_bindings:
            LoomEngine.ui_engine.unbind_owner(self)
            self.has_loom_bindings = False

        if self.effect_morph_timer is not None:
            self.effect_morph_timer.stop()
            self.effect_morph_timer.deleteLater()
            self.effect_morph_timer = None

        if self.scene():
            self.prepareGeometryChange()
            self.scene().removeItem(self)

        self.deleteLater()

    # Cursor

    def resolve_edge_side(
            self,
            x_coordinate_px: float,
            alt_pressed:     bool | None = None
        ) -> str | None:

        if self.is_occluded or self.is_despawning:
            return None

        mouse_controller = self.conductor.mouse_controller

        if mouse_controller.is_marquee_selecting or mouse_controller.is_scrubbing_ruler:
            return None

        is_alt = (
            alt_pressed
            if alt_pressed is not None
            else bool(QApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.AltModifier)
        )

        if is_alt:
            return None

        visual_width_px = self.visual_width_px
        margin_px       = int(Constants.current_settings.get("glyph_resize_handle_width", 10))

        if -margin_px < x_coordinate_px < margin_px:
            return "left"

        if (visual_width_px - margin_px) < x_coordinate_px < (visual_width_px + margin_px):
            return "right"

        return None

    def push_edge_cursor_target(self, side: str) -> None:
        host_window = self.conductor.window()

        if host_window is None:
            return

        edge_x_px     = 0.0 if side == "left" else self.visual_width_px
        center_y_px   = float(self.conductor.box_height) * 0.5
        scene_point   = self.mapToScene(QPointF(edge_x_px, center_y_px))
        view_point    = self.conductor.viewportTransform().map(scene_point)
        origin_global = QPointF(self.conductor.viewport().mapToGlobal(QPoint(0, 0)))
        global_anchor = origin_global + view_point

        AnimatedCursorOverlay.set_external_glyph_target(
            host_window   = host_window,
            source        = self,
            kind          = "edge",
            side          = side,
            global_anchor = global_anchor,
            target_height = float(self.conductor.box_height),
            target_width  = float(Constants.CURSOR_GLYPH_EDGE_BAR_WIDTH)
        )

    def calculate_body_cursor_metrics(self) -> tuple[QPointF, float]:
        center_x      = self.visual_width_px * 0.5
        glyph_height  = float(self.conductor.box_height)
        center_scene  = self.mapToScene(QPointF(center_x, glyph_height * 0.5))
        top_scene     = self.mapToScene(QPointF(center_x, 0.0))
        bottom_scene  = self.mapToScene(QPointF(center_x, glyph_height))
        transform     = self.conductor.viewportTransform()
        center_view   = transform.map(center_scene)
        top_view      = transform.map(top_scene)
        bottom_view   = transform.map(bottom_scene)
        origin_global = QPointF(self.conductor.viewport().mapToGlobal(QPoint(0, 0)))

        global_anchor = origin_global + center_view
        target_height = math.hypot(bottom_view.x() - top_view.x(), bottom_view.y() - top_view.y())

        return global_anchor, target_height

    def push_glyph_cursor_kind(self, kind: str) -> None:
        host_window = self.conductor.window()

        if host_window is None:
            return

        global_anchor = None
        target_height = 0.0

        if kind == "body":
            global_anchor, target_height = self.calculate_body_cursor_metrics()

        AnimatedCursorOverlay.set_external_glyph_target(
            host_window   = host_window,
            source        = self,
            kind          = kind,
            global_anchor = global_anchor,
            target_height = target_height
        )

    def clear_edge_cursor_target(self) -> None:
        host_window = self.conductor.window()

        if host_window is None:
            return

        AnimatedCursorOverlay.clear_external_glyph_target(host_window, self)

    def sync_cursor_at_position(
            self,
            local_pos:    QPointF,
            alt_override: bool | None = None
        ) -> None:

        if self.is_occluded or self.is_despawning:
            self.clear_edge_cursor_target()
            return

        mouse_controller = self.conductor.mouse_controller

        if mouse_controller.is_marquee_selecting or mouse_controller.is_scrubbing_ruler:
            self.clear_edge_cursor_target()
            return

        x_coordinate_px = local_pos.x()
        y_coordinate_px = local_pos.y()
        visual_width_px = self.visual_width_px
        inside_vertical = 0.0 <= y_coordinate_px <= self.conductor.box_height
        alt_pressed     = (
            alt_override
            if alt_override is not None
            else bool(QApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.AltModifier)
        )

        if not inside_vertical:
            self.set_cursor_shape(Qt.CursorShape.ArrowCursor)
            self.clear_edge_cursor_target()
            
            return

        if alt_pressed and 0.0 <= x_coordinate_px <= visual_width_px:
            self.set_cursor_shape(Qt.CursorShape.CrossCursor)

            is_video = bool(self.data and self.data.get("video"))
            self.push_glyph_cursor_kind("body" if is_video else "aim")
            
            return

        edge_side = self.resolve_edge_side(x_coordinate_px, alt_pressed)

        if edge_side is not None:
            self.set_cursor_shape(Qt.CursorShape.SizeHorCursor)
            self.push_edge_cursor_target(edge_side)
            
            return

        if 0.0 <= x_coordinate_px <= visual_width_px:
            self.set_cursor_shape(Qt.CursorShape.OpenHandCursor)
            self.push_glyph_cursor_kind("body")
            
            return

        self.set_cursor_shape(Qt.CursorShape.ArrowCursor)
        self.clear_edge_cursor_target()

    def set_cursor_shape(self, shape: Qt.CursorShape) -> None:
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def refresh_hover_cursor(self, alt_override: bool | None = None) -> None:
        if self.last_hover_local_pos is None:
            return

        self.sync_cursor_at_position(self.last_hover_local_pos, alt_override = alt_override)

    def sync_edge_cursor_from_interaction(self) -> None:
        if self.interaction_mode == "resize_left":
            self.push_edge_cursor_target("left")
            return

        if self.interaction_mode == "resize_right":
            self.push_edge_cursor_target("right")
            return

        if self.interaction_mode == "move":
            self.push_glyph_cursor_kind("body")
            return

        if self.last_hover_local_pos is not None:
            self.sync_cursor_at_position(self.last_hover_local_pos)
            return

        self.clear_edge_cursor_target()

    # Event Handling

    def hoverEnterEvent(self, event: QGraphicsSceneHoverEvent) -> None:
        self.last_hover_local_pos = event.pos()

        if not self.conductor.glyph_drag_controller.is_dragging:
            self.conductor.glyph_controller.set_hovered_item(self)
            self.sync_cursor_at_position(event.pos())

        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event: QGraphicsSceneHoverEvent) -> None:
        self.last_hover_local_pos = None

        if self.interaction_mode not in ("resize_left", "resize_right", "move") and not self.fade_is_dragging:
            self.clear_edge_cursor_target()

        self.conductor.glyph_controller.clear_hovered_item()
        self.conductor.tooltip.hide_tooltip()

        super().hoverLeaveEvent(event)

    def hoverMoveEvent(self, event: QGraphicsSceneHoverEvent) -> None:
        self.last_hover_local_pos = event.pos()
        self.sync_cursor_at_position(event.pos())

        if not self.interaction_mode:
            self.conductor.glyph_controller.set_hovered_item(self)

        super().hoverMoveEvent(event)

    def handle_item_selected_state_change(self, is_selected: bool) -> None:
        glyph_controller = self.conductor.glyph_controller
        is_on_screen     = glyph_controller.is_item_in_viewport(self)

        if is_selected:
            glyph_controller.pinned_glyph_ids.add(self.glyph_id)
            was_clicked      = self.was_clicked
            self.was_clicked = False

            if not self.is_occluded and is_on_screen:
                if not was_clicked:
                    self.marquee_select_animation()

                self.fade_in_animation()

            elif not self.is_occluded:
                self.snap_border_opacity_full()

            elif glyph_controller.bulk_selection_depth > 0:
                self.reset_border_opacity()

            else:
                self.sync_cache_mode()

        else:
            glyph_controller.pinned_glyph_ids.discard(self.glyph_id)

            if self.is_occluded or not is_on_screen:
                self.reset_border_opacity()

            else:
                self.fade_out_animation()

            if glyph_controller.bulk_selection_depth == 0:
                self.sync_scene_visibility()

        glyph_controller.schedule_occlusion_refresh_for_track(self.track)

    def itemChange(
            self,
            change: QGraphicsItem.GraphicsItemChange,
            value:  object
        ) -> object:

        if change != QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            return super().itemChange(change, value)

        self.handle_item_selected_state_change(bool(value))

        return super().itemChange(change, value)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.is_despawning:
            return

        self.conductor.glyph_controller.stack_toggle_requested.emit(self.glyph_id)
        event.accept()

        super().mouseDoubleClickEvent(event)

    def handle_right_button_press(
            self,
            event:          QGraphicsSceneMouseEvent,
            local_position: QPointF,
            alt_pressed:    bool
        ) -> None:

        fade_controller = self.conductor.glyph_fade_controller

        if alt_pressed and (self.keyframes or self.pending_fade_keyframes):
            self.push_glyph_cursor_kind("aim")
            Haptics.ui_haptics.keyframe_snap(
                adding      = False,
                setting_key = "keyframe_haptics"
            )
            fade_controller.glyph_keyframe_edited.emit()
            
            fade_controller.handle_fade_delete(
                self,
                local_position,
                self.visual_width_px,
                self.keyframe_line_padding
            )
            
            event.accept()
            return

        self.clear_edge_cursor_target()

        if not self.isSelected():
            if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self.conductor.glyph_controller.clear_selection()

            self.was_clicked = True
            self.setSelected(True)

        event.accept()

    def handle_left_button_alt_press(
            self,
            event:          QGraphicsSceneMouseEvent,
            local_position: QPointF
        ) -> None:

        fade_controller = self.conductor.glyph_fade_controller

        if not self.keyframes:
            if self.data and self.data.get("video"):
                self.push_glyph_cursor_kind("body")
                fade_controller.tooltip_requested.emit("Keyframes are not supported on video glyphs.")
                self.standard_press(event)
                
                return

            self.push_glyph_cursor_kind("aim")
            Haptics.ui_haptics.keyframe_snap(
                adding      = True,
                setting_key = "keyframe_haptics"
            )
            fade_controller.glyph_keyframe_edited.emit()
            fade_controller.apply_default_fade_at_click(self)
            
            return

        self.push_glyph_cursor_kind("aim")

        Haptics.ui_haptics.keyframe_snap(
            adding      = True,
            setting_key = "keyframe_haptics"
        )

        fade_controller.glyph_keyframe_edited.emit()
        fade_controller.handle_fade_press(
            self,
            local_position,
            self.visual_width_px,
            self.conductor.box_height,
            self.border_width_px,
            self.keyframe_line_padding
        )

        event.accept()

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.is_despawning:
            return

        local_position            = event.pos()
        self.last_hover_local_pos = local_position

        alt_pressed = bool(
            (event.modifiers() & Qt.KeyboardModifier.AltModifier) or
            (QApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.AltModifier)
        )

        if event.button() == Qt.MouseButton.RightButton:
            self.handle_right_button_press(event, local_position, alt_pressed)
            return

        self.capture_current_visual_state()

        self.conductor.glyph_controller.stack_outside_click_pressed.emit(self.glyph_id)
        self.was_clicked = True

        super().mousePressEvent(event)

        if alt_pressed:
            self.handle_left_button_alt_press(event, local_position)
            return

        self.standard_press(event)
        self.sync_edge_cursor_from_interaction()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.is_despawning:
            return

        if self.keyframes and self.fade_is_dragging and self.fade_dragged_index is not None:
            local_position = event.pos()
            self.conductor.glyph_fade_controller.handle_fade_move(
                self,
                local_position,
                self.visual_width_px,
                self.conductor.box_height,
                self.border_width_px,
                self.keyframe_line_padding
            )
            
            self.trigger_keyframe_haptic_tick(local_position)
            
            event.accept()
            return

        if not self.interaction_mode:
            super().mouseMoveEvent(event)
            return

        global_drag_position = event.screenPos()
        self.conductor.mouse_controller.drag_scroll_requested.emit(global_drag_position)

        scene_x  = event.scenePos().x()
        delta_px = scene_x - self.drag_start_position.x()

        self.conductor.glyph_drag_controller.update_drag_state(
            self.px_to_ms(delta_px),
            self.interaction_mode,
            self,
            self.conductor.playback_manager.duration_ms
        )
        
        self.trigger_drag_haptic_tick(scene_x)

        if self.interaction_mode in ("resize_left", "resize_right"):
            self.sync_edge_cursor_from_interaction()

        dosage = self.glyph_animation_dosage()

        if self.interaction_mode == "move" and dosage >= 15:
            raw_velocity_x              = event.scenePos().x() - self.last_drag_scene_x
            smoothing_factor            = 0.35
            self.drag_smoothed_velocity = self.drag_smoothed_velocity * (1.0 - smoothing_factor) + raw_velocity_x * smoothing_factor
            velocity_x                  = self.drag_smoothed_velocity
            factor                      = self.size_animation_factor() if dosage >= 15 else 1.0

            self.set_animating(True)
            sway_angle = max(-4.5 * factor, min(4.5 * factor, velocity_x * 0.25 * factor))

            self.ensure_rotation_handle().set_target(
                value                      = sway_angle,
                duration_ms                = 110,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

            self.last_drag_scene_x = event.scenePos().x()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.is_despawning:
            return

        local_position = event.pos()

        if self.keyframes and self.fade_is_dragging:
            self.conductor.glyph_fade_controller.handle_fade_release(self)
            self.last_hover_local_pos = local_position
            self.sync_cursor_at_position(local_position)
            
            event.accept()

        if self.interaction_mode:
            was_moving              = self.interaction_mode == "move"
            was_resizing            = self.interaction_mode in ("resize_left", "resize_right")
            dosage                  = self.glyph_animation_dosage()
            self.interaction_mode   = None
            self.fade_is_dragging   = False
            self.fade_dragged_index = None

            self.drag_smoothed_velocity = 0.0
            self.resize_smoothed_delta  = 0.0

            self.conductor.glyph_drag_controller.end_drag()
            self.conductor.mouse_controller.drag_scroll_stopped.emit()
            self.conductor.tooltip.hide_tooltip()

            if was_resizing and dosage >= 15:
                self.ensure_position_x_handle().set_target(
                    value                      = self.ms_to_px(self.start_ms),
                    duration_ms                = 170,
                    easing_function            = LoomEngine.Easing.ease_out_back,
                    multiply_duration_by_speed = False
                )

                self.ensure_width_handle().set_target(
                    value                      = self.ms_to_px(self.duration_ms),
                    duration_ms                = 170,
                    easing_function            = LoomEngine.Easing.ease_out_back,
                    multiply_duration_by_speed = False
                )

                tilt_y_handle = self.ensure_tilt_y_handle()
                tilt_y_handle.play_curve(
                    keyframes                  = [(0.0, float(tilt_y_handle.value)), (1.0, 0.0)],
                    duration_ms                = 260,
                    easing_function            = LoomEngine.Easing.ease_out_elastic,
                    multiply_duration_by_speed = False,
                    finished                   = lambda: self.set_animating(False)
                )

            elif was_moving and (abs(self.resolved_tilt_y()) > 0.05 or abs(self.resolved_rotation()) > 0.05):
                return_easing   = LoomEngine.Easing.ease_out_elastic if dosage >= 15 else LoomEngine.Easing.ease_out_cubic
                return_duration = 320 if dosage >= 15 else 220
                rotation_handle = self.ensure_rotation_handle()
                tilt_y_handle   = self.ensure_tilt_y_handle()

                rotation_handle.play_curve(
                    keyframes                  = [(0.0, float(rotation_handle.value)), (1.0, 0.0)],
                    duration_ms                = return_duration,
                    easing_function            = return_easing,
                    multiply_duration_by_speed = False
                )

                tilt_y_handle.play_curve(
                    keyframes                  = [(0.0, float(tilt_y_handle.value)), (1.0, 0.0)],
                    duration_ms                = return_duration,
                    easing_function            = return_easing,
                    multiply_duration_by_speed = False,
                    finished                   = lambda: self.set_animating(False)
                )

            elif was_moving or was_resizing:
                self.set_animating(False)
                self.sync_scene_visibility()

            self.last_hover_local_pos = local_position
            self.sync_cursor_at_position(local_position)

            event.accept()

        super().mouseReleaseEvent(event)

    # Interaction Helpers

    def reset_interaction_state(self) -> None:
        self.interaction_mode       = None
        self.fade_is_dragging       = False
        self.fade_dragged_index     = None
        self.drag_smoothed_velocity = 0.0
        self.resize_smoothed_delta  = 0.0

        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.clear_edge_cursor_target()
        self.sync_scene_visibility()

    def standard_press(self, event: QGraphicsSceneMouseEvent) -> None:
        self.drag_start_position    = event.scenePos()
        self.last_drag_scene_x      = self.drag_start_position.x()
        self.last_haptic_scene_x    = self.drag_start_position.x()
        self.last_haptic_tick_sec   = 0.0
        self.interaction_mode       = None
        self.drag_smoothed_velocity = 0.0
        self.resize_smoothed_delta  = 0.0

        self.press_animation(event.pos())

        if not self.isSelected():
            return

        self.determine_interaction_mode(event.pos().x())
        self.conductor.glyph_drag_controller.start_drag()

        event.accept()

    def trigger_drag_haptic_tick(self, scene_x: float) -> None:
        delta_px = abs(scene_x - self.last_haptic_scene_x)

        if delta_px < 4.0:
            return

        current_time_sec = time.perf_counter()
        elapsed_ms       = (current_time_sec - self.last_haptic_tick_sec) * 1000.0
        is_resize        = self.interaction_mode in ("resize_left", "resize_right")
        min_interval_ms  = 42.0 if is_resize else 52.0

        if elapsed_ms < min_interval_ms:
            return

        self.last_haptic_scene_x  = scene_x
        self.last_haptic_tick_sec = current_time_sec
        speed_ratio               = max(0.0, min(1.0, delta_px / 40.0))

        if is_resize:
            Haptics.ui_haptics.glyph_resize_tick(
                speed_ratio = speed_ratio,
                setting_key = "glyph_resize_haptics"
            )
            return

        Haptics.ui_haptics.glyph_move_tick(
            speed_ratio = speed_ratio,
            setting_key = "glyph_move_haptics"
        )

    def trigger_keyframe_haptic_tick(self, local_position: QPointF) -> None:
        delta_px = math.hypot(
            local_position.x() - self.last_keyframe_haptic_pos.x(),
            local_position.y() - self.last_keyframe_haptic_pos.y()
        )

        if delta_px < 3.5:
            return

        current_time_sec = time.perf_counter()
        elapsed_ms       = (current_time_sec - self.last_haptic_tick_sec) * 1000.0

        if elapsed_ms < 48.0:
            return

        self.last_keyframe_haptic_pos = QPointF(local_position)
        self.last_haptic_tick_sec     = current_time_sec
        height_ratio                  = max(0.0, min(1.0, 1.0 - (local_position.y() / max(1.0, float(self.conductor.box_height)))))

        Haptics.ui_haptics.keyframe_tick(
            height_ratio = height_ratio,
            setting_key  = "keyframe_haptics"
        )

    def determine_interaction_mode(self, x_position_px: float) -> None:
        visual_width_px = self.visual_width_px
        margin_px       = int(Constants.current_settings.get("glyph_resize_handle_width", 10))

        if x_position_px < margin_px:
            self.interaction_mode = "resize_left"

            if self.position_x_handle is not None:
                self.position_x_handle.stop_targeting()
                self.position_x_handle.set_base(self.pos().x())

            if self.width_handle is not None:
                self.width_handle.stop_targeting()
                self.width_handle.set_base(visual_width_px)

        elif x_position_px > visual_width_px - margin_px:
            self.interaction_mode = "resize_right"

            if self.position_x_handle is not None:
                self.position_x_handle.stop_targeting()
                self.position_x_handle.set_base(self.pos().x())

            if self.width_handle is not None:
                self.width_handle.stop_targeting()
                self.width_handle.set_base(visual_width_px)

        else:
            self.interaction_mode = "move"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def calculate_target_tilt(self, position: QPointF) -> tuple[float, float]:
        width_px    = self.visual_width_px
        height_px   = self.conductor.box_height
        center_x_px = width_px / 2.0
        center_y_px = height_px / 2.0
        offset_x_px = position.x() - center_x_px
        offset_y_px = position.y() - center_y_px

        maximum_edge_lift_px = 40.0

        max_tilt_y   = min(math.degrees(math.atan2(maximum_edge_lift_px, center_x_px)), 25.0) if center_x_px > 0 else 0.0
        normalized_x = max(-1.0, min(1.0, offset_x_px / center_x_px)) if center_x_px > 0 else 0.0
        normalized_y = max(-1.0, min(1.0, offset_y_px / center_y_px)) if center_y_px > 0 else 0.0

        return (-normalized_y * 25.0, -normalized_x * max_tilt_y)

    # API

    def set_caching_active(self, active: bool) -> None:
        self.caching_enabled = active
        self.sync_cache_mode()

    def should_stay_in_scene(self) -> bool:
        if (
            self.isSelected()           or
            self.is_despawning          or
            self.interaction_mode       or
            self.fade_is_dragging       or
            self.is_moving_vertically   or
            self.is_moving_horizontally or
            self.is_resizing_width      or
            self.is_bumping_vertically
        ):
            return True

        glyph_controller = self.conductor.glyph_controller

        if self.glyph_id in glyph_controller.pinned_glyph_ids:
            return True

        expanded_stack = glyph_controller.occlusion_controller.expanded_stack

        if expanded_stack and self.glyph_id in expanded_stack:
            return True

        return not self.is_occluded and self.in_viewport

    def sync_scene_visibility(self) -> None:
        glyph_controller = self.conductor.glyph_controller
        should_be_shown  = self.should_stay_in_scene()

        if should_be_shown:
            glyph_controller.ensure_item_in_scene_visible(self)
            return

        if self.isVisible():
            self.setVisible(False)

        if self.scene() is not None:
            self.scene().removeItem(self)

        glyph_controller.active_scene_ids.discard(self.glyph_id)

    def set_is_occluded(
            self,
            state:            bool,
            defer_scene_sync: bool = False
        ) -> None:

        if self.is_occluded == state:
            if not defer_scene_sync:
                self.sync_scene_visibility()

            return

        self.is_occluded = state

        if state:
            self.reset_border_opacity()
            self.clear_edge_cursor_target()

            if self.conductor.glyph_controller.hovered_item is self:
                self.conductor.glyph_controller.clear_hovered_item()

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, state)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.NoButton
            if state
            else Qt.MouseButton.AllButtons
        )

        if not state and self.isSelected():
            if self.conductor.glyph_controller.is_item_in_viewport(self):
                self.fade_in_animation()

            else:
                self.snap_border_opacity_full()

        self.sync_cache_mode()

        if not defer_scene_sync:
            self.sync_scene_visibility()

    def update_drag_geometry(self) -> None:
        target_x_px           = self.ms_to_px(self.start_ms)
        target_width_px       = self.ms_to_px(self.duration_ms)
        target_y_px           = self.resolved_y_px()
        self.current_width_px = target_width_px
        self.geometry_version = self.conductor.glyph_controller.geometry_version

        self.prepareGeometryChange()
        self.setPos(target_x_px, target_y_px)

        if self.position_x_handle is not None:
            self.position_x_handle.set_base(target_x_px)

        if self.width_handle is not None:
            self.width_handle.set_base(target_width_px)

        self.update()

    def sync_geometry_keyframes(
            self,
            animate_movement: bool,
            data:             dict | None = None
        ) -> None:

        extracted_keyframes = self.extract_keyframes(data if data is not None else self.data)
        target_keyframes    = list(extracted_keyframes) if extracted_keyframes else []

        if animate_movement and target_keyframes != self.get_logical_fade_keyframes():
            self.animate_keyframes_transition(target_keyframes)
            return

        if not self.is_animating_keyframes:
            had_keyframes = bool(self.pending_fade_keyframes)

            if had_keyframes != bool(target_keyframes):
                self.prepareGeometryChange()

            self.pending_fade_keyframes  = target_keyframes
            self.pending_fade_dot_scales = [1.0] * len(target_keyframes)
            self.fade_initial_keyframes  = list(self.pending_fade_keyframes)

    def apply_movement_geometry(
            self,
            animate_movement:  bool,
            target_x_px:       float,
            target_fixed_y_px: float,
            target_y_px:       float,
            target_width_px:   float,
            geometry_changed:  bool
        ) -> None:

        if animate_movement:
            self.animate_horizontal_move(target_x_px)
            self.animate_vertical_move(target_fixed_y_px)
            self.animate_width_resize(target_width_px)
            return

        self.stop_horizontal_move()
        self.stop_vertical_move()
        self.stop_width_animation()
        self.fixed_y_px = target_fixed_y_px

        if geometry_changed:
            self.setPos(target_x_px, target_y_px)
            self.current_width_px = target_width_px

    def update_geometry(self, animate_movement: bool = False) -> None:
        data = self.data

        if data is None and self.despawn_duration_ms is None:
            return

        self.sync_geometry_keyframes(animate_movement, data = data)

        start_ms    = data["start"]    if data is not None else (self.despawn_start_ms or 0)
        duration_ms = data["duration"] if data is not None else self.despawn_duration_ms
        track_name  = data["track"]    if data is not None else ""

        target_fixed_y_px = self.calculate_y_pos(track_name)
        target_x_px       = self.ms_to_px(start_ms)
        target_width_px   = self.ms_to_px(duration_ms)
        target_y_px       = target_fixed_y_px + self.resolved_stack_y_offset() + self.resolved_bump_y_offset()

        current_x_px     = self.pos().x()
        current_y_px     = self.pos().y()
        current_width_px = self.visual_width_px
        current_height   = getattr(self, "cached_box_height", None)
        new_height       = self.conductor.box_height

        geometry_changed = (
            abs(current_x_px - target_x_px) > 0.01 or
            abs(current_y_px - target_y_px) > 0.01 or
            abs(current_width_px - target_width_px) > 0.01 or
            current_height != new_height
        )

        if geometry_changed:
            self.prepareGeometryChange()
            self.cached_box_height = new_height

        self.apply_movement_geometry(
            animate_movement,
            target_x_px,
            target_fixed_y_px,
            target_y_px,
            target_width_px,
            geometry_changed
        )

        self.geometry_version = self.conductor.glyph_controller.geometry_version
        self.sync_cache_mode()

        if self.scene() is not None:
            self.update()

    def remove_glyph(self, animate: bool = True) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.clear_edge_cursor_target()

        if self.conductor.glyph_controller.hovered_item is self:
            self.conductor.glyph_controller.clear_hovered_item()

        self.prepare_for_despawn()
        self.is_despawning = True
        self.sync_cache_mode()

        can_animate = (
            animate                  and
            self.isVisible()         and
            not self.is_occluded     and
            self.scene() is not None and
            self.glyph_animation_dosage() > 0
        )

        if can_animate:
            self.despawn_animation()

        else:
            self.on_despawn_finished()

    def set_stack_depth(self, depth: int) -> None:
        if self.stack_depth == depth:
            return

        self.stack_depth = depth

        if self.is_occluded or not self.isVisible():
            self.stack_cache_dirty = True
            return

        self.stack_cache_dirty = False
        self.update_stack_cache()
        self.sync_cache_mode()
        self.update()

# Drop Ghost Graphics Object

class DropGhostItem(Lifecycle.LoomGraphicsAnimationMixin, QGraphicsObject):
    def __init__(self, conductor) -> None:
        super().__init__()

        self.conductor   = conductor
        self.width_px    = 80.0
        self.height_px   = 32.0
        self.target_y_px = 0.0
        self.label_text  = ""
        self.is_hiding   = False

        self.cached_pen   = QPen(QColor(Styles.Colors.NothingAccent), 1.6, Qt.PenStyle.DashLine)
        self.cached_brush = QBrush(QColor(
            255,
            255,
            255,
            42
        ))
        self.cached_font  = Utils.NType(9)
        self.text_color   = QColor(
            255,
            255,
            255,
            230
        )

        self.position_x_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "drop_ghost_x",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_position_x_changed
        )

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "drop_ghost_opacity",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

        self.setZValue(1000.0)
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.hide()

    # Geometry

    def boundingRect(self) -> QRectF:
        return QRectF(
            -2.0,
            -2.0,
            self.width_px + 4.0,
            self.height_px + 4.0
        )

    # Painting

    def paint(
            self,
            painter: QPainter,
            option:  QStyleOptionGraphicsItem,
            widget:  QWidget | None = None
        ) -> None:

        opacity = max(0.0, min(1.0, float(self.opacity_handle.value)))

        if opacity <= 0.005:
            return

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(opacity)

        radius_px = min(8.0, self.width_px * 0.4, self.height_px * 0.4)
        rectangle = QRectF(
            0.0,
            0.0,
            self.width_px,
            self.height_px
        )

        painter.setPen(self.cached_pen)
        painter.setBrush(self.cached_brush)
        painter.drawRoundedRect(rectangle, radius_px, radius_px)

        if self.width_px < 40.0 or not self.label_text:
            return

        text_rectangle = rectangle.adjusted(
            8.0,
            0.0,
            -8.0,
            0.0
        )
        elided_text    = painter.fontMetrics().elidedText(
            self.label_text,
            Qt.TextElideMode.ElideRight,
            max(1, int(text_rectangle.width()))
        )

        painter.setFont(self.cached_font)
        painter.setPen(self.text_color)
        painter.drawText(text_rectangle, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided_text)

    # Animation Callbacks

    def on_position_x_changed(self, value: float) -> None:
        self.setPos(float(value), self.target_y_px)

    def on_visual_updated(self, value: float) -> None:
        self.update()

    def on_hide_finished(self) -> None:
        if not self.is_hiding:
            return

        self.is_hiding = False
        self.hide()

    # API

    def show_ghost(
            self,
            start_px:  float,
            y_px:      float,
            width_px:  float,
            height_px: float,
            label:     str
        ) -> None:

        self.is_hiding   = False
        self.target_y_px = y_px
        self.width_px    = max(10.0, width_px)
        self.height_px   = max(8.0, height_px)
        self.label_text  = label

        self.prepareGeometryChange()
        self.position_x_handle.stop_targeting()
        self.position_x_handle.set_base(start_px)
        self.setPos(start_px, y_px)
        self.show()

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, float(self.opacity_handle.value)), (1.0, 1.0)],
            duration_ms                = 160,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        self.update()

    def update_target(
            self,
            start_px:  float,
            y_px:      float,
            width_px:  float,
            height_px: float,
            label:     str
        ) -> None:

        self.prepareGeometryChange()
        self.target_y_px = y_px
        self.width_px    = max(10.0, width_px)
        self.height_px   = max(8.0, height_px)
        self.label_text  = label
        self.setPos(self.pos().x(), y_px)

        self.position_x_handle.set_target(
            value                      = start_px,
            duration_ms                = 110,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )
        
        self.update()

    def hide_ghost(self) -> None:
        if not self.isVisible() or self.is_hiding:
            return

        self.is_hiding = True
        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, float(self.opacity_handle.value)), (1.0, 0.0)],
            duration_ms                = 160,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_hide_finished
        )