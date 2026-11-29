from __future__ import annotations

import math
import bisect

from PyQt6.QtCore import (
    Qt,
    QLineF,
    QRectF,
    QPointF,
    pyqtSignal
)

from PyQt6.QtGui import (
    QPen,
    QBrush,
    QColor,
    QPainter,
    QTransform,
    QPainterPath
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
    Dev,
    Utils,
    Styles,
    Constants
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Keyframe Mathematical Interpolation

def sample_keyframe_value(
        keyframes:     list[tuple[float, float | int]],
        time_fraction: float
    ) -> float:

    if not keyframes:
        return 100.0

    if time_fraction <= keyframes[0][0]:
        return float(keyframes[0][1])

    if time_fraction >= keyframes[-1][0]:
        return float(keyframes[-1][1])

    for index in range(len(keyframes) - 1):
        time_start, value_start = keyframes[index]
        time_end, value_end     = keyframes[index + 1]

        if time_start <= time_fraction <= time_end:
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

@Dev.track_ram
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

        self.cached_pen = QPen(QColor(255, 0, 0), 2.0)
        self.cached_pen.setCosmetic(True)

        self.horizontal_animation = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "playhead_x",
            base_value = 0.0,
            on_change  = self.update_actual_position
        )

    # Geometry

    def boundingRect(self) -> QRectF:
        height_px = self.height_px if self.height_px is not None else float(self.conductor.height())

        return QRectF(
            -self.width_px / 2.0,
            0.0,
            self.width_px,
            height_px
        )

    # Painting

    def paint(
            self,
            painter: QPainter,
            option:  QStyleOptionGraphicsItem,
            widget:  QWidget | None = None
        ) -> None:

        height_px = int(self.height_px if self.height_px is not None else self.conductor.height())

        painter.setPen(self.cached_pen)
        painter.drawLine(0, 0, 0, height_px)

    # Api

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

        self.target_horizontal_px = target_x_px
        self.playhead_pressed.emit()

        if animate and Constants.current_settings.get("playhead_animations", True):
            distance_px = abs(target_x_px - self.horizontal_animation.value)
            duration_ms = int(min(420, max(120, 120 + distance_px * 0.12)))

            self.horizontal_animation.set_target(
                value           = target_x_px,
                duration_ms     = duration_ms,
                easing_function = LoomEngine.Easing.ease_out_expo
            )

        else:
            self.horizontal_animation.stop_targeting()
            self.horizontal_animation.set_base(target_x_px)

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

@Dev.track_ram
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

        self.cached_pen   = QPen(QColor(255, 0, 0), 2.0)
        self.cached_brush = QBrush(QColor(255, 0, 0))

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

    # Geometry

    def boundingRect(self) -> QRectF:
        total_height_px = float(self.height_px or self.conductor.height())
        margin_px       = 6.0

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

        line_color = QColor(255, 0, 0, alpha_channel)

        self.cached_pen.setColor(line_color)
        self.cached_brush.setColor(line_color)

        painter.setPen(self.cached_pen)
        painter.setBrush(self.cached_brush)

        top_y_px    = center_y_px - half_height_px
        bottom_y_px = center_y_px + half_height_px

        painter.drawLine(QLineF(0.0, top_y_px, 0.0, bottom_y_px))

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

    # Api

    def show_at(
            self,
            target_horizontal_px: float,
            immediate:            bool = False
        ) -> None:

        self.target_horizontal_px = target_horizontal_px

        if not self.is_active:
            self.is_active    = True
            self.is_appearing = True

            self.horizontal_handle.stop_targeting()
            self.horizontal_handle.set_base(target_horizontal_px)
            self.setPos(target_horizontal_px, 0.0)

            self.growth_handle.stop_targeting()
            self.growth_handle.set_base(0.0)

            self.opacity_handle.stop()
            self.opacity_handle.stop_targeting()
            self.opacity_handle.set_base(0.0)

            self.show()

            self.growth_handle.set_target(
                value                      = 1.0,
                duration_ms                = 240,
                easing_function            = LoomEngine.Easing.ease_out_quart,
                multiply_duration_by_speed = False
            )

            self.opacity_handle.set_target(
                value                      = 1.0,
                duration_ms                = 180,
                easing_function            = LoomEngine.Easing.ease_out_quad,
                multiply_duration_by_speed = False
            )

            return

        if immediate:
            self.horizontal_handle.stop_targeting()
            self.horizontal_handle.set_base(target_horizontal_px)
            self.setPos(target_horizontal_px, 0.0)

            return

        if not self.is_appearing and float(self.opacity_handle.value) < 1.0:
            self.opacity_handle.set_target(
                value                      = 1.0,
                duration_ms                = 150,
                easing_function            = LoomEngine.Easing.ease_out_quad,
                multiply_duration_by_speed = False
            )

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

# Marquee Graphics Object

@Dev.track_ram
class MarqueeItem(Lifecycle.LoomGraphicsAnimationMixin, QGraphicsObject):
    def __init__(self, player: Player.PlaybackManager) -> None:
        super().__init__()

        self.player             = player
        self.start_position     = QPointF()
        self.cached_brush_color = QColor(255, 0, 0)
        self.cached_brush       = QBrush(self.cached_brush_color)
        self.cached_pen         = QPen(QColor(215, 20, 31), 1, Qt.PenStyle.DashLine)
        self.cached_pen_color   = QColor(self.cached_pen.color())

        self.setup_animations()
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.hide()

    # Animation Setup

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

    # Geometry

    def boundingRect(self) -> QRectF:
        return QRectF(
            self.start_position_handle.value,
            self.mouse_point_handle.value
        ).normalized()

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
        radius_px = min(min_side / 4.0, 10.0)

        self.cached_brush_color.setAlpha(self.apply_bpm_to_alpha(50, brush_alpha))
        self.cached_brush = QBrush(self.cached_brush_color)

        self.cached_pen_color.setAlpha(int(200 * pen_alpha))
        self.cached_pen.setColor(self.cached_pen_color)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.cached_pen)
        painter.setBrush(self.cached_brush)
        painter.drawRoundedRect(rectangle, radius_px, radius_px)

    # Animations

    def fade_in(self) -> None:
        self.brush_opacity_handle.play_curve(
            keyframes       = [(0.0, self.brush_opacity_handle.value), (1.0, 1.0)],
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.pen_opacity_handle.play_curve(
            keyframes       = [(0.0, self.pen_opacity_handle.value), (1.0, 1.0)],
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def fade_out(self) -> None:
        if not Constants.current_settings["marquee_hide_animation"]:
            self.brush_opacity_handle.set_base(0.0)
            self.pen_opacity_handle.set_base(0.0)
            self.finish_and_hide()

            return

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
        self.hide()

    # Api

    def start_marquee(self, start_point: QPointF) -> None:
        if self.isVisible():
            current_start = self.start_position_handle.value

            self.start_position_handle.play_curve(
                keyframes       = [(0.0, current_start), (1.0, start_point)],
                duration_ms     = 150,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

        else:
            self.mouse_point_handle.set_base(start_point)
            self.start_position_handle.set_base(start_point)

        self.fade_in()
        self.show()

    def end_marquee(self) -> None:
        self.fade_out()

    def update_end_point(
            self,
            point:   QPointF,
            animate: bool = False
        ) -> None:

        if animate:
            self.mouse_point_handle.set_target(
                value           = point,
                duration_ms     = 150,
                easing_function = LoomEngine.Easing.ease_out_cubic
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

        interval_ms = Player.bpm_informer.get_interval(4)

        self.bpm_pulse_handle.play_curve(
            keyframes                  = [(0.0, 0.5), (1.0, 0.0)],
            duration_ms                = interval_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

# Glyph Graphics Object

@Dev.track_ram
class GlyphItem(Lifecycle.LoomGraphicsAnimationMixin, QGraphicsObject):
    STACK_LABEL_FONT  = Utils.NType(9)
    STACK_LABEL_COLOR = QColor(0, 0, 0)

    def __init__(
            self,
            glyph_id:       int,
            conductor:      object,
            animate_spawn:  bool = True,
            spawn_delay_ms: int  = 0
        ) -> None:

        super().__init__()

        self.hide()

        self.glyph_id               = glyph_id
        self.conductor              = conductor

        self.caching_enabled        = True
        self.was_clicked            = False
        self.border_width_px        = 2
        self.keyframe_line_padding  = 12
        self.keyframe_line_width_px = 4
        self.resize_margin_px       = 10
        self.is_despawning          = False
        self.is_moving_horizontally = False
        self.is_moving_vertically   = False
        self.is_bumping_vertically  = False
        self.is_resizing_width      = False
        self.is_fading_out_border   = False
        self.is_occluded            = False
        self.interaction_mode       = None
        self.current_width_px       = 0.0
        self.drag_start_position    = QPointF()
        self.has_pending_spawn      = False
        self.pending_spawn_delay_ms = 0

        self.cached_width_px         = -1.0
        self.cached_radius_px        = 0.0
        self.cached_border_pen       = QPen()
        self.cached_stack_label      = ""
        self.cached_stack_colors     = []

        self.cached_fade_pen         = QPen()
        self.cached_fade_brush       = QBrush()
        self.cached_border_color     = QColor(255, 0, 0, 255)
        self.cached_stack_color_pool = [QColor(220, 220, 220), QColor(220, 220, 220), QColor(220, 220, 220)]

        self.cached_border_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.cached_border_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.cached_border_pen.setWidthF(self.border_width_px)

        self.cached_fade_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.cached_fade_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.cached_fade_pen.setWidthF(self.keyframe_line_width_px)

        self.setup_animations()
        self.setup_flags()
        self.setup_keyframes()

        self.fixed_y_px = self.calculate_y_pos()
        self.position_y_handle.set_base(self.fixed_y_px)

        self.update_geometry()
        self.spawn_animation(animate_spawn, spawn_delay_ms)

        self.show()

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

    @property
    def keyframes(self) -> list[tuple[float, int]] | None:
        data = self.data

        if not data:
            return None

        if "effect" in data and data["effect"]["name"] == "Fade":
            effect_settings = data["effect"].get("settings", {})

            if "keyframes" in effect_settings and effect_settings["keyframes"] is not None:
                return [
                    (round(float(time_fraction), 2), int(round(float(brightness_value))))
                    for time_fraction, brightness_value in effect_settings["keyframes"]
                ]

        if "keyframes" in data and data["keyframes"] is not None:
            return [
                (round(float(time_fraction), 2), int(round(float(brightness_value))))
                for time_fraction, brightness_value in data["keyframes"]
            ]

        return None

    # Setup

    def setup_flags(self) -> None:
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
            QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )

        self.setAcceptHoverEvents(True)
        self.sync_cache_mode()

    def setup_keyframes(self) -> None:
        extracted_keyframes         = self.keyframes
        self.pending_fade_keyframes = list(extracted_keyframes) if extracted_keyframes else []
        self.fade_initial_keyframes = list(self.pending_fade_keyframes)
        self.fade_is_dragging       = False
        self.fade_dragged_index     = None

    def setup_animations(self) -> None:
        self.animation_margin_px       = 0.0
        self.is_animating              = False
        self.stack_depth               = 0
        self.is_animating_keyframes    = False
        self.keyframe_animation_start  = []
        self.keyframe_animation_target = []

        self.despawn_duration_ms = None
        self.despawn_start_ms    = None

        self.resize_margin_px = int(Constants.current_settings.get("glyph_resize_handle_width", 10))

        self.spawn_scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "spawn_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

        self.scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.MULTIPLY,
            on_change  = self.on_visual_property_changed
        )

        self.tilt_x_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "tilt_x",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

        self.tilt_y_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "tilt_y",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_property_changed
        )

        self.border_opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "border_opacity",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_border_opacity_changed
        )

        self.stack_y_offset_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "stack_y_offset",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_stack_y_offset_changed
        )

        self.bump_y_offset_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "bump_y_offset",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_bump_y_offset_changed
        )

        self.position_x_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "position_x",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_position_x_changed
        )

        self.position_y_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "position_y",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_position_y_changed
        )

        self.width_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "width_px",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_width_changed
        )

        self.keyframe_progress_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "keyframe_progress",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_keyframe_progress_changed
        )

    # Cache Management

    def get_cache_block_reasons(self) -> list[str]:
        reasons: list[str] = []

        if not self.caching_enabled:
            reasons.append("zoom_disabled")

        if float(self.spawn_scale_handle.value) < 0.999:
            reasons.append("spawning")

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

        if self.is_moving_horizontally:
            reasons.append("moving_x")

        if self.is_moving_vertically:
            reasons.append("moving_y")

        if self.is_bumping_vertically:
            reasons.append("bumping_y")

        if self.is_fading_out_border or self.border_opacity_handle.value > 0.001:
            reasons.append("border_fade")

        return reasons

    def should_use_cache(self) -> bool:
        return not self.get_cache_block_reasons()

    def sync_cache_mode(self) -> None:
        target_mode = (
            QGraphicsItem.CacheMode.DeviceCoordinateCache
            if self.should_use_cache()
            else QGraphicsItem.CacheMode.NoCache
        )

        if self.cacheMode() != target_mode:
            self.setCacheMode(target_mode)

    # Geometry and Metrics

    def calculate_y_pos(self) -> float:
        top_margin_px = (
            Styles.Metrics.Tracks.RulerHeight +
            Styles.Metrics.Waveform.Height +
            self.conductor.box_spacing
        )

        row_height_px = self.conductor.row_height + self.conductor.box_spacing
        device        = Constants.DEVICES[self.conductor.composition.model]
        track_row     = device.track_names.index(str(self.track))
        track_top_px  = top_margin_px + (track_row * row_height_px)
        offset_px     = (self.conductor.row_height - self.conductor.box_height) / 2.0

        return track_top_px + offset_px

    def resolved_y_px(self) -> float:
        return self.fixed_y_px + self.stack_y_offset_handle.value + self.bump_y_offset_handle.value

    def ms_to_px(self, ms: float) -> float:
        return ms * self.conductor.px_per_sec / 1000.0

    def px_to_ms(self, px: float) -> float:
        return px * 1000.0 / self.conductor.px_per_sec

    def boundingRect(self) -> QRectF:
        margin_px = self.animation_margin_px + self.border_width_px
        width_px  = self.visual_width_px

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

        total_scale = float(self.scale_handle.value) * float(self.spawn_scale_handle.value)

        if total_scale <= 0.001:
            return

        width_px  = self.visual_width_px
        height_px = self.conductor.box_height

        has_transforms = (
            total_scale != 1.0       or
            self.tilt_x_handle.value != 0 or
            self.tilt_y_handle.value != 0
        )

        if has_transforms:
            painter.save()
            self.apply_paint_transforms(painter, width_px, height_px)

        self.draw_base_shape(painter, width_px, height_px)

        if self.pending_fade_keyframes and width_px > 30:
            self.draw_fade_keyframes(painter, width_px, height_px)

        if has_transforms:
            painter.restore()

    def apply_paint_transforms(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        center_x_px = width_px / 2.0
        center_y_px = height_px / 2.0
        scale_value = float(self.scale_handle.value) * float(self.spawn_scale_handle.value)

        painter.translate(center_x_px, center_y_px)

        if scale_value != 1.0:
            painter.scale(scale_value, scale_value)

        tilt_x = self.tilt_x_handle.value
        tilt_y = self.tilt_y_handle.value

        if tilt_x != 0 or tilt_y != 0:
            transform = QTransform()
            transform.rotate(tilt_x, Qt.Axis.XAxis)
            transform.rotate(tilt_y, Qt.Axis.YAxis)

            painter.setTransform(transform * painter.transform())

        painter.translate(-center_x_px, -center_y_px)

    def update_radius(self, width_px: float) -> None:
        height_px = self.conductor.box_height
        cache_key = (round(width_px, 1), round(height_px, 1))

        if getattr(self, "cached_size_key", None) == cache_key:
            return

        self.cached_size_key = cache_key
        self.cached_width_px = width_px

        original_base_radius = (
            2.4 +
            max(0.0, min((width_px - 10.0) * 0.2, 2.0)) +
            max(0.0, min((width_px - 20.0) * 0.48, 4.8))
        )

        height_factor         = max(0.6, min(1.4, math.sqrt(height_px / 32.0)))
        calculated_radius     = original_base_radius * height_factor
        max_allowed_radius    = min(width_px * 0.42, height_px * 0.48)
        self.cached_radius_px = float(max(0.5, min(max_allowed_radius, calculated_radius)))

    def update_border_pen(self) -> None:
        opacity     = max(0.0, min(1.0, self.border_opacity_handle.value))
        red_channel = int(255 * opacity)

        self.cached_border_color.setRed(red_channel)
        self.cached_border_pen.setColor(self.cached_border_color)

    def update_stack_cache(self) -> None:
        depth = min(self.stack_depth, 3)

        for index in range(depth):
            alpha_channel = max(30, 90 - (index + 1) * 25)
            self.cached_stack_color_pool[index].setAlpha(alpha_channel)

        self.cached_stack_colors = self.cached_stack_color_pool[:depth]
        self.cached_stack_label  = f"+{self.stack_depth}"

    def draw_base_shape(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        has_stack = self.stack_depth > 0 and abs(self.stack_y_offset_handle.value) < 1.0

        self.update_radius(width_px)
        self.update_border_pen()

        radius_px = self.cached_radius_px
        base_rect = QRectF(0.0, 0.0, width_px, height_px)

        if not self.isSelected() and width_px < 15.0:
            standard_width_px = self.cached_border_pen.widthF()
            minimum_limit_px  = 3.0
            factor            = max(0.0, min(1.0, (width_px - minimum_limit_px) / (15.0 - minimum_limit_px)))
            new_width_px      = standard_width_px * factor

            if new_width_px <= 0.05:
                pen = QPen(Qt.PenStyle.NoPen)

            else:
                pen = QPen(self.cached_border_pen)
                pen.setWidthF(new_width_px)

        else:
            pen = self.cached_border_pen

        use_rounded_corners = self.cached_radius_px > 0.5 and Constants.current_settings.get("glyph_rounded_corners")

        def draw_shape(target_rectangle: QRectF) -> None:
            if use_rounded_corners:
                painter.drawRoundedRect(target_rectangle, radius_px, radius_px)

            else:
                painter.drawRect(target_rectangle)

        if has_stack:
            painter.setPen(Qt.PenStyle.NoPen)

            for step_index, color in enumerate(reversed(self.cached_stack_colors), start = 1):
                offset_x_px = step_index * 3.0
                offset_y_px = step_index * 4.0

                painter.setBrush(color)

                draw_shape(
                    QRectF(
                        offset_x_px,
                        offset_y_px,
                        max(0.0, width_px - offset_x_px),
                        max(0.0, height_px - offset_y_px)
                    )
                )

        painter.setPen(pen)
        painter.setBrush(Qt.GlobalColor.white)

        draw_shape(base_rect)

        if has_stack and width_px > 18.0 and height_px >= 20.0:
            painter.setFont(self.STACK_LABEL_FONT)
            painter.setPen(self.STACK_LABEL_COLOR)
            painter.drawText(
                QRectF(4.0, 1.25, width_px - 4.0, height_px),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                self.cached_stack_label
            )

    def draw_fade_keyframes(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        inner_width_px  = width_px - 2 * self.keyframe_line_padding
        inner_height_px = height_px - 2 * self.border_width_px

        self.cached_fade_pen.setColor(self.cached_border_color)
        painter.setPen(self.cached_fade_pen)

        fade_path = QPainterPath()

        for index, (time_fraction, brightness_value) in enumerate(self.pending_fade_keyframes):
            point_x_px = time_fraction * inner_width_px + self.keyframe_line_padding
            point_y_px = (1.0 - brightness_value / 100.0) * inner_height_px + self.border_width_px

            if index == 0:
                fade_path.moveTo(point_x_px, point_y_px)

            else:
                fade_path.lineTo(point_x_px, point_y_px)

        painter.drawPath(fade_path)

        painter.setPen(Qt.PenStyle.NoPen)
        self.cached_fade_brush.setColor(self.cached_border_color)
        painter.setBrush(self.cached_fade_brush)

        dot_radius_px = 3.0

        for time_fraction, brightness_value in self.pending_fade_keyframes[1:-1]:
            scale_factor = self.calculate_keyframe_dot_scale(time_fraction)

            if scale_factor <= 0.0:
                continue

            corner_x_px       = time_fraction * inner_width_px + self.keyframe_line_padding
            corner_y_px       = (1.0 - brightness_value / 100.0) * inner_height_px + self.border_width_px
            current_radius_px = dot_radius_px * scale_factor

            painter.drawEllipse(QPointF(corner_x_px, corner_y_px), current_radius_px, current_radius_px)

    def calculate_keyframe_dot_scale(self, time_fraction: float) -> float:
        if not self.is_animating_keyframes:
            return 1.0

        was_in_start = any(
            abs(start_time - time_fraction) < 0.01
            for start_time, _ in self.keyframe_animation_start
        )

        is_in_target = any(
            abs(target_time - time_fraction) < 0.01
            for target_time, _ in self.keyframe_animation_target
        )

        progress = float(self.keyframe_progress_handle.value)

        if is_in_target and not was_in_start:
            return max(0.0, min(1.0, progress * 1.25))

        elif was_in_start and not is_in_target:
            return max(0.0, min(1.0, 1.0 - progress))

        return 1.0

    # Animations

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

        self.border_opacity_handle.play_curve(
            keyframes                  = [(0.0, self.border_opacity_handle.value), (1.0, 1.0)],
            duration_ms                = 400,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def fade_out_animation(self) -> None:
        self.is_fading_out_border = True
        self.sync_cache_mode()

        self.border_opacity_handle.play_curve(
            keyframes                  = [(0.0, self.border_opacity_handle.value), (1.0, 0.0)],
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

        if not animate or not Constants.current_settings["glyph_spawn_animation"]:
            self.has_pending_spawn = False
            self.spawn_scale_handle.set_base(1.0)
            return

        self.set_animating(True)
        self.spawn_scale_handle.set_base(0.0)

        if delay_ms > 0:
            self.pending_spawn_delay_ms = delay_ms
            self.has_pending_spawn      = True
            return

        self.has_pending_spawn = False
        self.spawn_scale_handle.play_curve(
            keyframes       = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms     = 400,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_spawn_finished
        )

    def start_pending_spawn(self) -> None:
        if not self.has_pending_spawn:
            return

        self.has_pending_spawn = False
        self.spawn_scale_handle.play_curve(
            keyframes       = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms     = 420,
            delay_ms        = self.pending_spawn_delay_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_spawn_finished
        )
    
    def prepare_for_despawn(self) -> None:
        data = self.data

        if not data:
            return

        self.despawn_duration_ms = data["duration"]
        self.despawn_start_ms    = data["start"]

    def despawn_animation(self) -> None:
        self.prepare_for_despawn()
        self.set_animating(True)

        self.scale_handle.play_curve(
            keyframes       = [(0.0, 1.0), (1.0, 0.0)],
            duration_ms     = 300,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = self.on_despawn_finished
        )

    def marquee_select_animation(self) -> None:
        self.set_animating(True)

        self.scale_handle.play_curve(
            keyframes       = [
                (0.0, 1.000),
                (0.5, 1.075),
                (1.0, 1.000)
            ],
            duration_ms     = 500,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = lambda: self.set_animating(False)
        )

    def press_animation(self, position: QPointF) -> None:
        if not Constants.current_settings["glyph_tilt_animation"]:
            return

        target_tilt_x, target_tilt_y = self.calculate_target_tilt(position)

        self.set_animating(True)

        self.tilt_x_handle.play_curve(
            keyframes       = [
                (0.0, self.tilt_x_handle.value),
                (0.5, target_tilt_x),
                (1.0, 0.0)
            ],
            duration_ms     = 700,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.tilt_y_handle.play_curve(
            keyframes       = [
                (0.0, self.tilt_y_handle.value),
                (0.5, target_tilt_y),
                (1.0, 0.0)
            ],
            duration_ms     = 700,
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = lambda: self.set_animating(False)
        )

    def animate_horizontal_move(self, target_x_px: float) -> None:
        current_x_px = self.pos().x()

        if abs(current_x_px - target_x_px) < 0.5:
            self.stop_horizontal_move()
            self.setPos(target_x_px, self.resolved_y_px())

            return

        self.is_moving_horizontally = True
        self.sync_cache_mode()

        self.position_x_handle.play_curve(
            keyframes                  = [
                (0.0, current_x_px),
                (1.0, target_x_px)
            ],
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_horizontal_move_finished
        )

    def animate_vertical_move(self, target_y_px: float) -> None:
        current_y_px = self.fixed_y_px

        if abs(current_y_px - target_y_px) < 0.5:
            self.stop_vertical_move()
            self.fixed_y_px = target_y_px
            self.setPos(self.pos().x(), self.resolved_y_px())

            return

        self.is_moving_vertically = True
        self.sync_cache_mode()

        self.position_y_handle.play_curve(
            keyframes                  = [
                (0.0, current_y_px),
                (1.0, target_y_px)
            ],
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_vertical_move_finished
        )

    def animate_vertical_refusal(self, direction: int) -> None:
        if self.is_bumping_vertically or self.is_despawning:
            return

        offset_px = float(direction) * max(5.0, min(10.0, self.conductor.box_height * 0.25))

        self.is_bumping_vertically = True
        self.sync_cache_mode()

        self.bump_y_offset_handle.play_curve(
            keyframes                  = [
                (0.0,  0.0),
                (0.35, offset_px),
                (1.0,  0.0)
            ],
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_vertical_refusal_finished
        )

    def animate_width_resize(self, target_width_px: float) -> None:
        current_width_px = self.visual_width_px

        if abs(current_width_px - target_width_px) < 0.5:
            self.stop_width_animation()
            self.current_width_px = target_width_px
            self.prepareGeometryChange()
            self.update()

            return

        self.is_resizing_width = True
        self.sync_cache_mode()

        self.width_handle.play_curve(
            keyframes                  = [
                (0.0, current_width_px),
                (1.0, target_width_px)
            ],
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_width_animation_finished
        )

    def animate_keyframes_transition(self, target_keyframes: list[tuple[float, int]]) -> None:
        current_keyframes = [(round(float(time_value), 2), round(float(brightness_value), 2)) for time_value, brightness_value in self.pending_fade_keyframes]
        normalized_target = [(round(float(time_value), 2), round(float(brightness_value), 2)) for time_value, brightness_value in target_keyframes]

        if current_keyframes == normalized_target:
            return

        self.stop_keyframe_animation()

        self.keyframe_animation_start  = current_keyframes
        self.keyframe_animation_target = normalized_target
        self.is_animating_keyframes    = True

        self.set_animating(True)

        self.keyframe_progress_handle.play_curve(
            keyframes                  = [
                (0.0, 0.0),
                (1.0, 1.0)
            ],
            duration_ms                = 240,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_keyframe_animation_finished
        )

    # Animation Callbacks

    def on_keyframe_progress_changed(self, progress: float) -> None:
        if not self.is_animating_keyframes:
            return

        self.pending_fade_keyframes = interpolate_keyframe_lists(
            self.keyframe_animation_start,
            self.keyframe_animation_target,
            progress
        )

        self.update()

    def on_keyframe_animation_finished(self) -> None:
        self.is_animating_keyframes = False
        self.pending_fade_keyframes = list(self.keyframe_animation_target)
        self.fade_initial_keyframes = list(self.pending_fade_keyframes)

        self.set_animating(False)
        self.update()

    def stop_keyframe_animation(self) -> None:
        self.is_animating_keyframes = False

        try:
            self.keyframe_progress_handle.stop_targeting()

        except Exception:
            pass

        self.set_animating(False)

    def stop_horizontal_move(self) -> None:
        self.is_moving_horizontally = False

        try:
            self.position_x_handle.stop_targeting()

        except Exception:
            pass

        self.sync_cache_mode()

    def stop_vertical_move(self) -> None:
        self.is_moving_vertically = False

        try:
            self.position_y_handle.stop_targeting()

        except Exception:
            pass

        self.sync_cache_mode()

    def stop_vertical_refusal(self) -> None:
        self.is_bumping_vertically = False

        try:
            self.bump_y_offset_handle.stop()
            self.bump_y_offset_handle.set_base(0.0)

        except Exception:
            pass

        self.sync_cache_mode()

    def stop_width_animation(self) -> None:
        self.is_resizing_width = False

        try:
            self.width_handle.stop_targeting()

        except Exception:
            pass

        self.sync_cache_mode()

    def capture_current_visual_state(self) -> None:
        if float(self.spawn_scale_handle.value) < 1.0:
            self.spawn_scale_handle.stop()
            self.spawn_scale_handle.set_base(1.0)
            self.set_animating(False)
        
        if self.is_animating_keyframes:
            self.stop_keyframe_animation()
            self.pending_fade_keyframes = list(self.keyframe_animation_target)
            self.fade_initial_keyframes = list(self.pending_fade_keyframes)

        self.stop_vertical_refusal()

        was_animating = self.is_moving_horizontally or self.is_moving_vertically or self.is_resizing_width

        if not was_animating:
            return

        self.stop_horizontal_move()
        self.stop_vertical_move()
        self.stop_width_animation()

        current_start_ms    = max(0, int(round(self.px_to_ms(self.pos().x()))))
        current_duration_ms = max(10, int(round(self.px_to_ms(self.visual_width_px))))

        glyph_data = self.data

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

    def on_vertical_move_finished(self) -> None:
        self.is_moving_vertically = False
        self.sync_cache_mode()
        self.conductor.glyph_controller.schedule_occlusion_refresh_for_track(self.track)

    def on_vertical_refusal_finished(self) -> None:
        self.is_bumping_vertically = False
        self.sync_cache_mode()

    def on_width_animation_finished(self) -> None:
        self.is_resizing_width = False
        self.sync_cache_mode()

    def fade_out_callback(self) -> None:
        self.is_fading_out_border = False

        if self.is_animating:
            self.set_animating(False)

        self.sync_cache_mode()

    def on_spawn_finished(self) -> None:
        self.spawn_scale_handle.set_base(1.0)
        self.set_animating(False)

    def on_despawn_finished(self) -> None:
        self.stop_keyframe_animation()
        self.stop_horizontal_move()
        self.stop_vertical_move()
        self.stop_vertical_refusal()
        self.stop_width_animation()

        if self.scene():
            self.prepareGeometryChange()
            self.scene().removeItem(self)

        self.deleteLater()

    # Events

    def hoverEnterEvent(self, event: QGraphicsSceneHoverEvent) -> None:
        if not self.conductor.glyph_controller.drag_session:
            self.conductor.glyph_controller.set_hovered_item(self)

        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event: QGraphicsSceneHoverEvent) -> None:
        self.conductor.glyph_controller.clear_hovered_item()
        self.conductor.tooltip.hide_tooltip()

        super().hoverLeaveEvent(event)

    def hoverMoveEvent(self, event: QGraphicsSceneHoverEvent) -> None:
        x_coordinate_px = event.pos().x()
        visual_width_px = self.visual_width_px
        margin_px       = int(Constants.current_settings.get("glyph_resize_handle_width", 10))

        if -margin_px < x_coordinate_px < margin_px or visual_width_px - margin_px < x_coordinate_px < visual_width_px + margin_px:
            self.setCursor(Qt.CursorShape.SizeHorCursor)

        elif 0.0 <= x_coordinate_px <= visual_width_px:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

        if not self.interaction_mode:
            self.conductor.glyph_controller.set_hovered_item(self)

        super().hoverMoveEvent(event)

    def itemChange(
            self,
            change: QGraphicsItem.GraphicsItemChange,
            value:  object
        ) -> object:

        if change != QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            return super().itemChange(change, value)

        glyph_controller = self.conductor.glyph_controller

        if value:
            should_animate_selection = not self.is_occluded
            was_clicked = self.was_clicked
            self.was_clicked = False

            if should_animate_selection:
                if not was_clicked:
                    self.marquee_select_animation()

                self.fade_in_animation()

            elif glyph_controller.bulk_selection_depth > 0:
                self.border_opacity_handle.stop_targeting()
                self.border_opacity_handle.set_base(0.0)
                self.is_fading_out_border = False
                self.update_border_pen()
                self.sync_cache_mode()

            else:
                self.sync_cache_mode()

        else:
            if self.is_occluded:
                self.border_opacity_handle.stop_targeting()
                self.border_opacity_handle.set_base(0.0)
                self.is_fading_out_border = False
                self.update_border_pen()
                self.sync_cache_mode()

            elif glyph_controller.bulk_selection_depth > 0:
                self.border_opacity_handle.stop_targeting()
                self.border_opacity_handle.set_base(0.0)
                self.is_fading_out_border = False
                self.update_border_pen()
                self.sync_cache_mode()
                self.update()

            else:
                self.fade_out_animation()

        glyph_controller.schedule_occlusion_refresh_for_track(self.track)

        return super().itemChange(change, value)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self.is_despawning:
            return

        controller = self.conductor.glyph_controller

        if controller.expanded_stack and self.glyph_id in controller.expanded_stack:
            controller.collapse_stack()
            event.accept()

            return

        if len(controller.get_overlapping_group(self.glyph_id)) > 1:
            controller.expand_stack(self.glyph_id)
            event.accept()

            return

        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.is_despawning:
            return

        alt_pressed = bool(
            (event.modifiers() & Qt.KeyboardModifier.AltModifier) or
            (QApplication.keyboardModifiers() & Qt.KeyboardModifier.AltModifier)
        )

        if event.button() == Qt.MouseButton.RightButton:
            self.marquee_select_animation()

            if alt_pressed and (self.keyframes or self.pending_fade_keyframes):
                controller = self.conductor.glyph_controller
                controller.glyph_keyframe_edited.emit()
                self.handle_fade_delete(event)
                event.accept()

                return

            if not self.isSelected():
                if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                    self.conductor.glyph_controller.clear_selection()

                self.setSelected(True)

            event.accept()

            return

        self.capture_current_visual_state()

        controller = self.conductor.glyph_controller

        if controller.expanded_stack and self.glyph_id not in controller.expanded_stack:
            controller.collapse_stack()

        self.was_clicked = True
        self.conductor.glyph_controller.clear_hovered_item()

        super().mousePressEvent(event)

        if alt_pressed and not self.keyframes:
            if self.data and self.data.get("video"):
                self.standard_press(event)
                return

            controller.glyph_keyframe_edited.emit()
            self.apply_default_fade_effect(event)

            return

        if not self.keyframes:
            self.standard_press(event)

            return

        if alt_pressed:
            controller.glyph_keyframe_edited.emit()
            self.handle_fade_press(event)

            return

        self.standard_press(event)

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.is_despawning:
            return

        if self.keyframes and self.fade_is_dragging and self.fade_dragged_index is not None:
            self.handle_fade_move(event)

            return

        if not self.interaction_mode:
            super().mouseMoveEvent(event)

            return

        global_drag_position = event.screenPos()
        self.conductor.mouse_controller.drag_scroll_requested.emit(global_drag_position)

        delta_px = event.scenePos().x() - self.drag_start_position.x()

        self.conductor.glyph_controller.update_drag_state(
            self.px_to_ms(delta_px),
            self.interaction_mode,
            self
        )

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.is_despawning:
            return

        if self.keyframes and self.fade_is_dragging:
            target_items = self.get_multi_keyframe_targets()
            mutations    = {}

            for item in target_items:
                if not item.fade_is_dragging:
                    continue

                item.fade_is_dragging   = False
                item.fade_dragged_index = None

                active_keyframes = (
                    item.keyframe_animation_target
                    if item.is_animating_keyframes
                    else item.pending_fade_keyframes
                )

                formatted_keyframes = [
                    (round(float(time_fraction), 2), int(round(float(brightness_value))))
                    for time_fraction, brightness_value in active_keyframes
                ]

                if item.fade_initial_keyframes != formatted_keyframes:
                    mutations[item.glyph_id] = (
                        list(item.fade_initial_keyframes),
                        list(formatted_keyframes)
                    )

                item.fade_initial_keyframes = list(formatted_keyframes)

            if mutations:
                self.conductor.glyph_controller.commit_fade_keyframes_mutations(mutations)
                self.conductor.glyph_controller.glyph_keyframe_action.emit("move")

            event.accept()

        if self.interaction_mode:
            self.reset_interaction_state()
            self.conductor.glyph_controller.end_drag()
            self.conductor.mouse_controller.drag_scroll_stopped.emit()
            self.conductor.tooltip.hide_tooltip()
            event.accept()

        super().mouseReleaseEvent(event)

    # Interaction Helpers

    def reset_interaction_state(self) -> None:
        self.interaction_mode   = None
        self.fade_is_dragging   = False
        self.fade_dragged_index = None

        self.setCursor(Qt.CursorShape.ArrowCursor)

    def get_multi_keyframe_targets(self) -> list[GlyphItem]:
        if not self.isSelected():
            return [self]

        selected_items = self.conductor.glyph_controller.get_selected_glyph_items()

        if self not in selected_items:
            return [self]

        return selected_items

    def standard_press(self, event: QGraphicsSceneMouseEvent) -> None:
        self.drag_start_position = event.scenePos()
        self.interaction_mode    = None

        self.press_animation(event.pos())

        if not self.isSelected():
            return

        self.determine_interaction_mode(event.pos().x())
        self.conductor.glyph_controller.start_drag()

        event.accept()

    def apply_default_fade_effect(self, event: QGraphicsSceneMouseEvent) -> None:
        target_items = self.get_multi_keyframe_targets()

        width_px  = max(1.0, self.visual_width_px - self.keyframe_line_padding * 2)
        height_px = self.conductor.box_height
        position  = event.pos()

        fraction_x = round(max(0.01, min(0.99, (position.x() - self.keyframe_line_padding) / width_px)), 2)
        fraction_y = int(round((1.0 - max(0.0, min(1.0, position.y() / height_px))) * 100.0))

        self.conductor.glyph_controller.apply_default_fade_to_glyphs(
            target_items,
            click_point = (fraction_x, fraction_y)
        )

        self.fade_is_dragging   = True
        self.fade_dragged_index = 1
        self.update()

    def determine_interaction_mode(self, x_position_px: float) -> None:
        visual_width_px = self.visual_width_px
        margin_px       = int(Constants.current_settings.get("glyph_resize_handle_width", 10))

        if x_position_px < margin_px:
            self.interaction_mode = "resize_left"

        elif x_position_px > visual_width_px - margin_px:
            self.interaction_mode = "resize_right"

        else:
            self.interaction_mode = "move"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def handle_fade_press(self, event: QGraphicsSceneMouseEvent) -> None:
        target_items = self.get_multi_keyframe_targets()

        for item in target_items:
            if not item.fade_is_dragging:
                item.fade_initial_keyframes = [
                    (round(float(time_fraction), 2), int(round(float(brightness_value))))
                    for time_fraction, brightness_value in item.pending_fade_keyframes
                ]

        width_px  = max(1.0, self.visual_width_px - self.keyframe_line_padding * 2)
        height_px = self.conductor.box_height
        position  = event.pos()

        hit_index = None

        for index, (time_fraction, brightness_value) in enumerate(self.pending_fade_keyframes):
            point_x_px = time_fraction * width_px + self.keyframe_line_padding
            point_y_px = (1.0 - brightness_value / 100.0) * (height_px - 2 * self.border_width_px) + self.border_width_px

            delta_x = position.x() - point_x_px
            delta_y = position.y() - point_y_px

            if math.hypot(delta_x, delta_y * 0.6) < 18.0:
                hit_index = index

                break

        if hit_index is not None:
            self.fade_is_dragging   = True
            self.fade_dragged_index = hit_index

            target_time = self.pending_fade_keyframes[hit_index][0]

            for item in target_items:
                if item == self or not item.pending_fade_keyframes:
                    continue

                if len(item.pending_fade_keyframes) == len(self.pending_fade_keyframes):
                    item.fade_dragged_index = hit_index

                else:
                    item.fade_dragged_index = min(
                        range(len(item.pending_fade_keyframes)),
                        key = lambda candidate_index: abs(item.pending_fade_keyframes[candidate_index][0] - target_time)
                    )

                item.fade_is_dragging = True
                item.update()

            current_brightness = self.pending_fade_keyframes[hit_index][1]
            tone               = 0.85 + (current_brightness / 100.0) * 0.35

            Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = tone)
            Haptics.ui_haptics.step()

            self.update()
            event.accept()

            return

        fraction_x = round(max(0.0, min(1.0, (position.x() - self.keyframe_line_padding) / width_px)), 2)
        fraction_y = int(round((1.0 - max(0.0, min(1.0, position.y() / height_px))) * 100.0))
        new_point  = (fraction_x, fraction_y)

        for item in target_items:
            if not item.pending_fade_keyframes:
                continue

            start_keyframes  = list(item.pending_fade_keyframes)
            target_keyframes = list(start_keyframes)
            insert_position  = bisect.bisect_left([point[0] for point in target_keyframes], fraction_x)

            target_keyframes.insert(insert_position, new_point)

            item.fade_initial_keyframes = list(start_keyframes)
            item.fade_is_dragging       = True
            item.fade_dragged_index     = insert_position

            item.animate_keyframes_transition(target_keyframes)

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 1.15)
        Haptics.ui_haptics.step()

        self.conductor.glyph_controller.glyph_keyframe_action.emit("add")
        event.accept()

    def handle_fade_delete(self, event: QGraphicsSceneMouseEvent) -> None:
        width_px   = max(1.0, self.visual_width_px - self.keyframe_line_padding * 2)
        position   = event.pos()
        last_index = len(self.pending_fade_keyframes) - 1

        if last_index < 2:
            target_items = self.get_multi_keyframe_targets()
            self.conductor.glyph_controller.remove_fade_effect_from_glyphs(target_items)
            self.conductor.glyph_controller.glyph_keyframe_action.emit("delete")
            Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.8)
            event.accept()

            return

        candidate_distances = [
            (
                index,
                abs(position.x() - (time_fraction * width_px + self.keyframe_line_padding))
            )
            for index, (time_fraction, _) in enumerate(self.pending_fade_keyframes)
            if 0 < index < last_index
        ]

        if not candidate_distances:
            target_items = self.get_multi_keyframe_targets()
            self.conductor.glyph_controller.remove_fade_effect_from_glyphs(target_items)
            self.conductor.glyph_controller.glyph_keyframe_action.emit("delete")
            Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.8)
            event.accept()

            return

        closest_index, min_dx = min(candidate_distances, key = lambda item: item[1])

        max_allowed_distance = float("inf") if last_index == 2 else max(30.0, width_px * 0.35)

        if min_dx > max_allowed_distance:
            event.accept()

            return

        deleted_time = self.pending_fade_keyframes[closest_index][0]
        target_items = self.get_multi_keyframe_targets()
        mutations    = {}

        for item in target_items:
            item_last = len(item.pending_fade_keyframes) - 1

            if item_last < 2:
                continue

            old_keyframes = [
                (round(float(time_part), 2), int(round(float(brightness_part))))
                for time_part, brightness_part in item.pending_fade_keyframes
            ]

            match_index = None

            if item == self:
                match_index = closest_index

            else:
                for candidate_index in range(1, item_last):
                    if abs(item.pending_fade_keyframes[candidate_index][0] - deleted_time) <= 0.08:
                        match_index = candidate_index

                        break

            if match_index is None:
                continue

            new_keyframes = [
                (round(float(time_part), 2), int(round(float(brightness_part))))
                for candidate_index, (time_part, brightness_part) in enumerate(item.pending_fade_keyframes)
                if candidate_index != match_index
            ]

            mutations[item.glyph_id]    = (old_keyframes, new_keyframes)
            item.fade_initial_keyframes = list(new_keyframes)
            item.animate_keyframes_transition(new_keyframes)

        if mutations:
            self.conductor.glyph_controller.commit_fade_keyframes_mutations(mutations)
            self.conductor.glyph_controller.glyph_keyframe_action.emit("delete")
            Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.85)
            Haptics.ui_haptics.step()

        event.accept()

    def handle_fade_move(self, event: QGraphicsSceneMouseEvent) -> None:
        if not self.fade_is_dragging or self.fade_dragged_index is None:
            return

        if self.is_animating_keyframes:
            self.stop_keyframe_animation()
            self.pending_fade_keyframes = list(self.keyframe_animation_target)

        target_items = self.get_multi_keyframe_targets()

        for item in target_items:
            if item != self and item.is_animating_keyframes:
                item.stop_keyframe_animation()
                item.pending_fade_keyframes = list(item.keyframe_animation_target)

        width_px        = max(1.0, self.visual_width_px - self.keyframe_line_padding * 2)
        height_px       = self.conductor.box_height
        inner_height_px = height_px - 2 * self.border_width_px
        index           = self.fade_dragged_index

        raw_fraction_x = round(max(0.0, min(1.0, (event.pos().x() - self.keyframe_line_padding) / width_px)), 2)
        raw_fraction_y = int(round((1.0 - max(0.0, min(1.0, (event.pos().y() - self.border_width_px) / inner_height_px))) * 100.0))

        keyframes = self.pending_fade_keyframes

        if index == 0:
            new_self_x = 0.0
            new_self_y = raw_fraction_y

        elif index == len(keyframes) - 1:
            new_self_x = 1.0
            new_self_y = raw_fraction_y

        else:
            clamped_fraction_x = max(
                keyframes[index - 1][0] + 0.01,
                min(keyframes[index + 1][0] - 0.01, raw_fraction_x)
            )

            new_self_x = round(clamped_fraction_x, 2)
            new_self_y = raw_fraction_y

        initial_self_point = (
            self.fade_initial_keyframes[index]
            if index < len(self.fade_initial_keyframes)
            else (new_self_x, new_self_y)
        )

        delta_fraction_x = new_self_x - initial_self_point[0]
        delta_fraction_y = new_self_y - initial_self_point[1]

        keyframes[index] = (new_self_x, new_self_y)
        self.update()

        for item in target_items:
            if item == self or not item.fade_is_dragging or item.fade_dragged_index is None:
                continue

            item_index     = item.fade_dragged_index
            item_keyframes = item.pending_fade_keyframes

            if not (0 <= item_index < len(item_keyframes)):
                continue

            item_initial_point = (
                item.fade_initial_keyframes[item_index]
                if item_index < len(item.fade_initial_keyframes)
                else item_keyframes[item_index]
            )

            target_x = item_initial_point[0] + delta_fraction_x
            target_y = item_initial_point[1] + delta_fraction_y

            if item_index == 0:
                resolved_x = 0.0
                resolved_y = max(0, min(100, int(round(target_y))))

            elif item_index == len(item_keyframes) - 1:
                resolved_x = 1.0
                resolved_y = max(0, min(100, int(round(target_y))))

            else:
                clamped_x = max(
                    item_keyframes[item_index - 1][0] + 0.01,
                    min(item_keyframes[item_index + 1][0] - 0.01, target_x)
                )

                resolved_x = round(clamped_x, 2)
                resolved_y = max(0, min(100, int(round(target_y))))

            item_keyframes[item_index] = (resolved_x, resolved_y)
            item.update()

        event.accept()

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

    # Api

    def set_caching_active(self, active: bool) -> None:
        self.caching_enabled = active
        self.sync_cache_mode()

    def set_is_occluded(self, state: bool) -> None:
        if self.is_occluded == state:
            return

        self.is_occluded = state
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, state)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.NoButton
            if state
            else Qt.MouseButton.AllButtons
        )

        if not state and not self.is_moving_vertically:
            self.update_geometry()

        self.sync_cache_mode()

    def update_drag_geometry(self) -> None:
        target_x_px     = self.ms_to_px(self.start_ms)
        target_width_px = self.ms_to_px(self.duration_ms)
        target_y_px     = self.resolved_y_px()

        self.prepareGeometryChange()
        self.setPos(target_x_px, target_y_px)
        self.current_width_px = target_width_px
        self.update()

    def update_geometry(self, animate_movement: bool = False) -> None:
        if not self.data and self.despawn_duration_ms is None:
            return

        extracted_keyframes = self.keyframes
        target_keyframes    = list(extracted_keyframes) if extracted_keyframes else []

        if animate_movement and target_keyframes != self.pending_fade_keyframes:
            self.animate_keyframes_transition(target_keyframes)

        elif not self.is_animating_keyframes:
            self.pending_fade_keyframes = target_keyframes
            self.fade_initial_keyframes = list(self.pending_fade_keyframes)

        target_fixed_y_px = self.calculate_y_pos()
        target_x_px       = self.ms_to_px(self.start_ms)
        target_width_px   = self.ms_to_px(self.duration_ms)
        target_y_px       = target_fixed_y_px + self.stack_y_offset_handle.value + self.bump_y_offset_handle.value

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

        if animate_movement:
            self.animate_horizontal_move(target_x_px)
            self.animate_vertical_move(target_fixed_y_px)
            self.animate_width_resize(target_width_px)

        else:
            self.stop_horizontal_move()
            self.stop_vertical_move()
            self.stop_width_animation()
            self.fixed_y_px = target_fixed_y_px

            if geometry_changed:
                self.setPos(target_x_px, target_y_px)
                self.current_width_px = target_width_px

        self.sync_cache_mode()
        self.update()

    def remove_glyph(self, animate: bool = True) -> None:
        self.prepare_for_despawn()
        self.is_despawning = True
        self.sync_cache_mode()

        if Constants.current_settings["glyph_spawn_animation"] and animate:
            self.despawn_animation()

        else:
            self.on_despawn_finished()

    def set_stack_depth(self, depth: int) -> None:
        if self.stack_depth == depth:
            return

        self.stack_depth = depth
        self.update_stack_cache()
        self.sync_cache_mode()
        self.update()