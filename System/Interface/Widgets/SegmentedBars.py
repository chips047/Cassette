from __future__ import annotations

import math
import time
import bisect

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QRectF,
    QPointF,
    pyqtSignal,
    QElapsedTimer
)

from PyQt6.QtGui import (
    QColor,
    QPainter,
    QHideEvent,
    QPaintEvent,
    QMouseEvent,
    QWheelEvent,
    QResizeEvent,
    QPainterPath
)

from PyQt6.QtWidgets import QWidget

from System.Common import (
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

# Color and Keyframe Helpers

def evaluate_keyframes(
        keyframes:       list[tuple[float, float]],
        progress:        float,
        easing_function: object
    ) -> float:

    if progress <= keyframes[0][0]:
        return float(keyframes[0][1])

    if progress >= keyframes[-1][0]:
        return float(keyframes[-1][1])

    keyframe_times = [keyframe[0] for keyframe in keyframes]
    index          = bisect.bisect_right(keyframe_times, progress) - 1

    time_start, value_start = keyframes[index]
    time_end, value_end     = keyframes[index + 1]

    segment_duration = time_end - time_start

    if segment_duration <= 0.0:
        return float(value_end)

    local_progress = (progress - time_start) / segment_duration

    return float(value_start + (value_end - value_start) * easing_function(local_progress))

def blend_colors(
        first_color:     QColor,
        second_color:    QColor,
        progress_factor: float
    ) -> QColor:

    clamped_factor = max(0.0, min(1.0, float(progress_factor)))

    red_channel   = int(first_color.red()   + (second_color.red()   - first_color.red())   * clamped_factor)
    green_channel = int(first_color.green() + (second_color.green() - first_color.green()) * clamped_factor)
    blue_channel  = int(first_color.blue()  + (second_color.blue()  - first_color.blue())  * clamped_factor)
    alpha_channel = int(first_color.alpha() + (second_color.alpha() - first_color.alpha()) * clamped_factor)

    return QColor(
        red_channel,
        green_channel,
        blue_channel,
        alpha_channel
    )

# Base Segmented Bar

class BaseSegmentedBar(QWidget):
    CORNER_RADIUS = 10.0

    def __init__(
            self,
            number_of_segments: int,
            base_thickness_px:  int
        ) -> None:

        super().__init__()

        self.amount_of_segments = max(1, number_of_segments)
        self.cached_paths       = []

        self.setFixedHeight(base_thickness_px)

    # Path Building

    def update_paths(self) -> None:
        amount    = self.amount_of_segments
        width_px  = self.width() / amount
        height_px = float(self.height())
        last      = amount - 1

        self.cached_paths = [
            self.build_segment_path(
                segment_index,
                width_px,
                height_px,
                last
            )
            for segment_index in range(amount)
        ]

    def build_segment_path(
            self,
            index:            int,
            segment_width_px: float,
            height_px:        float,
            last_index:       int
        ) -> QPainterPath:

        width_px  = segment_width_px if index == last_index else segment_width_px + 1
        rectangle = QRectF(
            index * segment_width_px,
            0,
            width_px,
            height_px
        )
        radius    = self.CORNER_RADIUS
        path      = QPainterPath()

        if index == 0 and index == last_index:
            path.addRoundedRect(rectangle, radius, radius)
            return path

        if index == 0:
            path.moveTo(rectangle.topRight())
            path.lineTo(rectangle.topLeft() + QPointF(radius, 0))
            path.quadTo(rectangle.topLeft(), rectangle.topLeft() + QPointF(0, radius))
            path.lineTo(rectangle.bottomLeft() + QPointF(0, -radius))
            path.quadTo(rectangle.bottomLeft(), rectangle.bottomLeft() + QPointF(radius, 0))
            path.lineTo(rectangle.bottomRight())
            path.closeSubpath()

            return path

        if index == last_index:
            path.moveTo(rectangle.topLeft())
            path.lineTo(rectangle.topRight() - QPointF(radius, 0))
            path.quadTo(rectangle.topRight(), rectangle.topRight() + QPointF(0, radius))
            path.lineTo(rectangle.bottomRight() - QPointF(0, radius))
            path.quadTo(rectangle.bottomRight(), rectangle.bottomRight() - QPointF(radius, 0))
            path.lineTo(rectangle.bottomLeft())
            path.closeSubpath()

            return path

        path.addRect(rectangle)

        return path

    # Events

    def paintEvent(self, event: QPaintEvent) -> None:
        if len(self.cached_paths) != self.amount_of_segments:
            self.update_paths()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        for index, path in enumerate(self.cached_paths):
            painter.setBrush(self.segment_color(index))
            painter.drawPath(path)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.update_paths()

    def segment_color(self, index: int) -> QColor:
        return QColor(Qt.GlobalColor.white)

# Scheduled Preview Mixin

class ScheduledPreviewMixin(Lifecycle.LoomAnimationMixin):
    def init_schedule_playback(
            self,
            led_count: int,
            loop:      bool = False
        ) -> None:

        self.total_leds      = max(1, led_count)
        self.loop            = bool(loop)
        self.schedule        = []
        self.duration_ms     = 0.0
        self.start_offset_ms = 0.0
        self.playing_active  = False
        self.levels          = [0.0] * self.total_leds
        self.elapsed_timer   = QElapsedTimer()

    # Schedule and Playback API

    def set_schedule(self, schedule: list) -> None:
        self.schedule    = schedule or []
        self.duration_ms = float(
            max(
                (
                    item["start"] + item["duration"]
                    for item in self.schedule
                ),
                default = 0.0
            )
        )

    def play(self, start_offset_ms: float = 0.0) -> None:
        self.start_offset_ms = float(start_offset_ms)

        self.elapsed_timer.start()

        if not self.playing_active:
            LoomEngine.ui_engine.updated.connect(self.tick)
            self.playing_active = True

    def stop(self, clear_levels: bool = True) -> None:
        if self.playing_active:
            LoomEngine.ui_engine.updated.disconnect(self.tick)
            self.playing_active = False

        if clear_levels:
            self.levels = [0.0] * self.total_leds
            self.update()

    def is_playing(self) -> bool:
        return self.playing_active

    def active_indices(self, item: dict) -> range | list[int]:
        segments = item.get("segments")

        if segments is None:
            return range(self.total_leds)

        return [index for index in segments if 0 <= index < self.total_leds]

    # Simulation Tick

    def tick(self) -> None:
        if not self.playing_active:
            return

        current_time_ms = float(self.elapsed_timer.elapsed()) + self.start_offset_ms

        if self.duration_ms > 0.0 and current_time_ms >= self.duration_ms:
            if self.loop:
                self.elapsed_timer.restart()
                self.start_offset_ms = 0.0
                current_time_ms      = 0.0

            else:
                self.stop()
                return

        new_levels = [0.0] * self.total_leds

        for item in self.schedule:
            time_start_ms = float(item["start"])
            duration_ms   = float(item["duration"])

            if duration_ms <= 0.0:
                continue

            if not (time_start_ms <= current_time_ms <= time_start_ms + duration_ms + 0.5):
                continue

            progress_factor = max(0.0, min(1.0, (current_time_ms - time_start_ms) / duration_ms))
            keyframes       = item.get("keyframes")

            if keyframes:
                easing_name      = item.get("easing", "linear")
                easing_function  = Constants.VISUAL_EASINGS.get(easing_name, Constants.VISUAL_EASINGS["linear"])
                calculated_value = evaluate_keyframes(keyframes, progress_factor, easing_function)

            else:
                calculated_value = float(item["brightness"])

            segment_levels = item.get("segment_levels")
            active_list    = item.get("segments")

            if segment_levels is not None and active_list is not None and len(segment_levels) == len(active_list):
                for segment_index, level_multiplier in zip(active_list, segment_levels):
                    if not (0 <= segment_index < self.total_leds):
                        continue

                    scaled_value = calculated_value * float(level_multiplier)

                    if scaled_value > new_levels[segment_index]:
                        new_levels[segment_index] = scaled_value

            else:
                for segment_index in self.active_indices(item):
                    if calculated_value > new_levels[segment_index]:
                        new_levels[segment_index] = calculated_value

        if new_levels != self.levels:
            self.levels = new_levels
            self.update()

    # Events

    def hideEvent(self, event: QHideEvent) -> None:
        self.stop(clear_levels = False)
        super().hideEvent(event)

# Scheduled Segmented Bar

class ScheduledSegmentedBar(ScheduledPreviewMixin, BaseSegmentedBar):
    def __init__(
            self,
            number_of_segments: int  = 30,
            base_thickness_px:  int  = 20,
            loop:               bool = False
        ) -> None:

        super().__init__(number_of_segments, base_thickness_px)

        self.init_schedule_playback(self.amount_of_segments, loop = loop)

        self.color_off = QColor("#404040")
        self.color_on  = QColor("#ffffff")

        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setStyleSheet(Styles.Other.Transparent)

    # Drawing

    def segment_color(self, index: int) -> QColor:
        factor = max(0.0, min(self.levels[index] / 100.0, 1.0))
        return blend_colors(self.color_off, self.color_on, factor)

    # API

    def set_colors(
            self,
            off_color: QColor | None = None,
            on_color:  QColor | None = None
        ) -> None:

        if off_color:
            self.color_off = off_color

        if on_color:
            self.color_on = on_color

        self.update()

# Interactive Segments Mixin

class InteractiveSegmentsMixin:
    def init_segment_interaction(
            self,
            count:          int,
            hover_bg_light: int = 130
        ) -> None:

        self.total_segment_count            = max(1, count)
        self.brush_level                    = 1.0
        self.interactive_enabled            = True
        self.display_levels                 = None
        self.is_pressed                     = False
        self.hovered_index                  = None
        self.drag_target                    = None
        self.wheel_accumulator              = 0.0
        self.last_sound_timestamp_seconds   = 0.0
        self.minimum_sound_interval_seconds = 1.0 / 15.0

        self.cached_active_color = QColor(Styles.Colors.FontColor)
        self.cached_hover_color  = QColor(Styles.Colors.GlassBorder).lighter(hover_bg_light)
        self.cached_border_color = QColor(Styles.Colors.GlassBorder)

    @property
    def active(self) -> list[bool]:
        source_levels = self.display_levels if self.display_levels is not None else self.levels

        return [level > 0.0 for level in source_levels]

    def set_interactive(self, enabled: bool) -> None:
        self.interactive_enabled = bool(enabled)

        if not self.interactive_enabled:
            self.is_pressed    = False
            self.hovered_index = None
            self.drag_target   = None

        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if self.interactive_enabled
            else Qt.CursorShape.ArrowCursor
        )

        self.update()

    def set_editable_levels(
            self,
            levels: list[float],
            emit:   bool = False
        ) -> None:

        if len(levels) != self.total_segment_count:
            return

        self.levels = [max(0.0, min(1.0, float(value))) for value in levels]

        if emit:
            self.segment_changed.emit()

        self.update()

    def set_display_levels(self, levels: list[float] | None) -> None:
        if levels is None:
            self.display_levels = None
            self.update()
            return

        if len(levels) != self.total_segment_count:
            return

        self.display_levels = [max(0.0, min(1.0, float(value))) for value in levels]
        self.update()

    def resolve_segment_color(
            self,
            index:       int,
            hover_light: int = 115
        ) -> QColor:

        source_levels = self.display_levels if self.display_levels is not None else self.levels
        level         = source_levels[index]

        if level > 0.0:
            color = blend_colors(self.cached_border_color, self.cached_active_color, level)

            if self.hovered_index == index:
                return color.lighter(hover_light)

            return color

        if self.hovered_index == index:
            return self.cached_hover_color

        return self.cached_border_color

    def handle_hover(self, index: int | None) -> None:
        target_index = index if self.interactive_enabled else None

        if self.hovered_index == target_index:
            return

        self.hovered_index = target_index
        self.update()

    def calculate_toggle_tone(self, index: int) -> float:
        tone_speed  = index / self.total_segment_count + 0.5
        tone_speed += 0.05 if self.levels[index] > 0.0 else 0.0

        return tone_speed

    def calculate_toggle_pan(self, index: int) -> float:
        return 0.0

    def play_toggle_sound(
            self,
            index:     int,
            alternate: bool = False
        ) -> None:

        tone_speed = self.calculate_toggle_tone(index)
        tone_ratio = max(0.0, min(1.0, (tone_speed - 0.5) / 1.05))

        if alternate:
            current_timestamp_seconds = time.monotonic()
            time_difference_seconds   = current_timestamp_seconds - self.last_sound_timestamp_seconds

            if time_difference_seconds < self.minimum_sound_interval_seconds:
                return

            self.last_sound_timestamp_seconds = current_timestamp_seconds

        Haptics.ui_haptics.segment_toggle(
            tone_ratio  = tone_ratio,
            is_active   = self.levels[index] > 0.0,
            is_drag     = alternate,
            setting_key = "segment_haptics"
        )

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3" if alternate else "Alerts/Clicks/Toggle1",
            speed = tone_speed,
            pan   = self.calculate_toggle_pan(index)
        )

    def process_wheel_level_adjust(
            self,
            event: QWheelEvent,
            index: int | None
        ) -> bool:

        if not self.interactive_enabled:
            return False

        pixel_delta = event.pixelDelta().y() or event.pixelDelta().x()
        angle_delta = event.angleDelta().y() or event.angleDelta().x()

        if pixel_delta != 0:
            self.wheel_accumulator += float(pixel_delta) / 10.0

        elif angle_delta != 0:
            self.wheel_accumulator += float(angle_delta) / 120.0

        else:
            return False

        steps                   = int(self.wheel_accumulator)
        self.wheel_accumulator -= float(steps)

        if steps == 0 or index is None or not (0 <= index < self.total_segment_count):
            event.accept()

            return True

        new_level = round(max(0.0, min(1.0, self.levels[index] + steps * 0.05)), 2)

        if abs(new_level - self.levels[index]) < 0.005:
            event.accept()

            return True

        self.levels[index] = new_level

        self.play_toggle_sound(index, alternate = True)
        self.segment_changed.emit()
        self.update()
        event.accept()

        return True

    def set_brush_level(self, level: float) -> None:
        self.brush_level = max(0.05, min(1.0, float(level)))

    def enable_all(self) -> None:
        self.levels = [1.0] * self.total_segment_count
        self.segment_changed.emit()
        self.update()

        Haptics.ui_haptics.segment_bulk_action(
            action      = "enable_all",
            setting_key = "segment_haptics"
        )

        Player.ui_player.play_sound(
            name                   = "Alerts/Clicks/Toggle1",
            speed                  = 1.0,
            enable_tone_randomizer = False
        )

    def disable_all(self) -> None:
        self.levels = [0.0] * self.total_segment_count
        self.segment_changed.emit()
        self.update()

        Haptics.ui_haptics.segment_bulk_action(
            action      = "disable_all",
            setting_key = "segment_haptics"
        )

        Player.ui_player.play_sound(
            name                   = "Alerts/Clicks/Toggle1",
            speed                  = 0.7,
            enable_tone_randomizer = False
        )

    def invert(self) -> None:
        self.levels = [round(1.0 - level, 3) for level in self.levels]
        self.segment_changed.emit()
        self.update()

        Haptics.ui_haptics.segment_bulk_action(
            action      = "invert",
            setting_key = "segment_haptics"
        )

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3")

# Interactive Segmented Bar

class SegmentedBar(InteractiveSegmentsMixin, BaseSegmentedBar):
    segment_changed = pyqtSignal()

    def __init__(
            self,
            amount_of_zones: int,
            defaults:        list[int]   | None = None,
            default_levels:  list[float] | None = None
        ) -> None:

        super().__init__(amount_of_zones, 18)

        self.levels     = self.build_initial_levels(amount_of_zones, defaults, default_levels)
        self.last_index = None

        self.init_segment_interaction(amount_of_zones, hover_bg_light = 130)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # Helpers

    @staticmethod
    def build_initial_levels(
            amount_of_zones: int,
            defaults:        list[int]   | None,
            default_levels:  list[float] | None
        ) -> list[float]:

        if defaults is None:
            return [1.0] * amount_of_zones

        levels = [0.0] * amount_of_zones

        if default_levels is not None and len(default_levels) == len(defaults):
            for segment_index, level_value in zip(defaults, default_levels):
                if 0 <= segment_index < amount_of_zones:
                    levels[segment_index] = max(0.0, min(1.0, float(level_value)))

            return levels

        for segment_index in defaults:
            if 0 <= segment_index < amount_of_zones:
                levels[segment_index] = 1.0

        return levels

    def calculate_toggle_pan(self, index: int) -> float:
        if self.amount_of_segments <= 1:
            return 0.0

        ratio = float(index) / float(self.amount_of_segments - 1)

        return max(-1.0, min(1.0, ratio * 2.0 - 1.0))

    def segment_color(self, index: int) -> QColor:
        return self.resolve_segment_color(index)

    def get_index(self, horizontal_position_px: int) -> int:
        segment_width_px = self.width() / self.amount_of_segments

        return max(0, min(self.amount_of_segments - 1, int(horizontal_position_px / segment_width_px)))

    def handle_drag(self, index: int) -> None:
        if index == self.last_index:
            return

        start_index, end_index = sorted((self.last_index, index))
        state_changed          = False

        for segment_index in range(start_index, end_index + 1):
            if abs(self.levels[segment_index] - self.drag_target) < 0.005:
                continue

            self.levels[segment_index] = self.drag_target
            self.play_toggle_sound(segment_index, alternate = True)

            state_changed = True

        if state_changed:
            self.segment_changed.emit()
            self.update()

        self.last_index = index

    # Events

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.interactive_enabled:
            return

        if event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            super().mousePressEvent(event)
            return

        self.is_pressed = True
        index           = self.get_index(event.pos().x())

        if not (0 <= index < self.amount_of_segments):
            return

        self.last_sound_timestamp_seconds = 0.0

        if event.button() == Qt.MouseButton.RightButton:
            new_level = 0.0

        else:
            is_same_brush = self.levels[index] > 0.0 and abs(self.levels[index] - self.brush_level) < 0.03
            new_level     = 0.0 if is_same_brush else self.brush_level

        self.levels[index] = new_level
        self.drag_target   = new_level
        self.last_index    = index

        self.play_toggle_sound(index)
        self.segment_changed.emit()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self.interactive_enabled:
            return

        self.is_pressed  = False
        self.last_index  = None
        self.drag_target = None

        position = event.pos()
        index    = self.get_index(position.x()) if self.rect().contains(position) else None

        self.handle_hover(index)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self.interactive_enabled:
            self.handle_hover(None)
            return

        if self.amount_of_segments <= 0:
            return

        position = event.pos()
        index    = self.get_index(position.x()) if self.rect().contains(position) else None

        if self.is_pressed and self.drag_target is not None and self.last_index is not None:
            if index is not None:
                self.handle_drag(index)

            self.handle_hover(index)
            return

        self.handle_hover(index)

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self.handle_hover(None)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.interactive_enabled:
            super().wheelEvent(event)
            return

        index = self.get_index(int(event.position().x()))

        if not self.process_wheel_level_adjust(event, index):
            super().wheelEvent(event)

    # API

    def zebra(self) -> None:
        self.levels = [1.0 if index % 2 == 0 else 0.0 for index in range(self.amount_of_segments)]
        self.segment_changed.emit()
        self.update()

        Haptics.ui_haptics.segment_bulk_action(
            action      = "zebra",
            setting_key = "segment_haptics"
        )

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3")

    def shift_segments(self, delta: int) -> None:
        if delta == 0:
            return

        new_levels = [0.0] * self.amount_of_segments

        for index, level in enumerate(self.levels):
            target_index = index + delta

            if 0 <= target_index < self.amount_of_segments:
                new_levels[target_index] = level

        if not any(level > 0.0 for level in new_levels) or new_levels == self.levels:
            Haptics.ui_haptics.warning(strength = 0.75, setting_key = "segment_haptics")
            Player.ui_player.play_sound("Alerts/Deny")
            return

        self.levels = new_levels
        self.segment_changed.emit()
        self.update()

        pan = 0.35 if delta > 0 else -0.35

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = 1.1 if delta > 0 else 0.9,
            pan   = pan
        )

        Haptics.ui_haptics.segment_shift(
            positive    = delta > 0,
            setting_key = "segment_haptics"
        )

    def sample_segment_level(self, position: float) -> float:
        floor_index = math.floor(position)
        fraction    = position - floor_index
        left_value  = self.levels[floor_index]     if 0 <= floor_index     < self.amount_of_segments else 0.0
        right_value = self.levels[floor_index + 1] if 0 <= floor_index + 1 < self.amount_of_segments else 0.0

        return left_value * (1.0 - fraction) + right_value * fraction

    def scale_segments(self, direction: int) -> None:
        if direction not in (-1, 1):
            return

        active_indices = [index for index, level in enumerate(self.levels) if level > 0.0]

        if not active_indices:
            return

        center     = (min(active_indices) + max(active_indices)) / 2.0
        scale      = 1.2 ** direction
        new_levels = []

        for index in range(self.amount_of_segments):
            source_position = center + (index - center) / scale
            sampled         = self.sample_segment_level(source_position)
            new_levels.append(round(sampled, 3) if sampled > 0.02 else 0.0)

        if not any(level > 0.0 for level in new_levels) or new_levels == self.levels:
            Haptics.ui_haptics.warning(strength = 0.75, setting_key = "segment_haptics")
            Player.ui_player.play_sound("Alerts/Deny")
            return

        self.levels = new_levels
        self.segment_changed.emit()
        self.update()

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle1",
            speed = 1.1 if direction > 0 else 0.9
        )

        Haptics.ui_haptics.segment_scale(
            expand      = direction > 0,
            setting_key = "segment_haptics"
        )

# Scheduled Matrix Preview

class ScheduledMatrixPreview(ScheduledPreviewMixin, QWidget):
    def __init__(
            self,
            device:          object,
            preview_size_px: int            = 160,
            loop:            bool           = True,
            parent:          QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.device          = device
        self.preview_size_px = preview_size_px

        self.init_schedule_playback(device.total_matrix_leds, loop = loop)

        self.color_off = QColor(Styles.Colors.GlassBorder)
        self.color_on  = QColor(255, 255, 255)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(Styles.Other.Transparent)
        self.setFixedSize(preview_size_px, preview_size_px)

    # Size Adaptation

    def set_adaptive_size(self, size_px: int) -> None:
        self.preview_size_px = max(100, size_px)
        self.setFixedSize(self.preview_size_px, self.preview_size_px)
        self.update()

    # Painting

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        center_coordinate = float(self.width()) / 2.0
        padding           = 16.0
        drawing_radius    = (float(self.width()) - padding) / 2.0

        maximum_rows = len(self.device.matrix_rows) if self.device.matrix_rows else 25
        dot_radius   = max(1.5, (drawing_radius / float(maximum_rows)) * 0.76)

        coordinates = self.device.matrix_led_coordinates

        for led_index, (normalized_x, normalized_y) in enumerate(coordinates):
            if led_index >= self.total_leds:
                break

            pixel_x = center_coordinate + normalized_x * drawing_radius
            pixel_y = center_coordinate + normalized_y * drawing_radius

            factor    = max(0.0, min(self.levels[led_index] / 100.0, 1.0))
            led_color = blend_colors(self.color_off, self.color_on, factor)

            painter.setBrush(led_color)
            painter.drawEllipse(QPointF(pixel_x, pixel_y), dot_radius, dot_radius)

        painter.end()

# Interactive Matrix Segment Bar

class MatrixSegmentBar(InteractiveSegmentsMixin, QWidget):
    segment_changed = pyqtSignal()

    def __init__(
            self,
            device:          object,
            defaults:        list[int]   | None = None,
            default_levels:  list[float] | None = None,
            preview_size_px: int                = 380
        ) -> None:

        super().__init__()

        self.device          = device
        self.total_leds      = device.total_matrix_leds
        self.coordinates     = device.matrix_led_coordinates
        self.preview_size_px = preview_size_px
        self.levels          = SegmentedBar.build_initial_levels(self.total_leds, defaults, default_levels)
        self.last_position   = None

        self.init_segment_interaction(self.total_leds, hover_bg_light = 135)

        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(Styles.Other.Transparent)
        self.setFixedSize(self.preview_size_px, self.preview_size_px)

    # Geometry

    def get_geometry_metrics(self) -> tuple[float, float, float]:
        center_coordinate = float(self.width()) / 2.0
        padding           = 20.0
        available_radius  = (float(self.width()) - padding) / 2.0
        maximum_rows      = len(self.device.matrix_rows) if self.device.matrix_rows else 25
        dot_scale         = 0.88 / float(maximum_rows)
        dot_radius        = max(3.0, (available_radius / (1.0 + dot_scale)) * dot_scale)
        drawing_radius    = available_radius - dot_radius

        return center_coordinate, drawing_radius, dot_radius

    def get_index(self, position: QPointF) -> int | None:
        center_coordinate, drawing_radius, _ = self.get_geometry_metrics()
        maximum_rows                         = len(self.device.matrix_rows) if self.device.matrix_rows else 25
        cell_step                            = (drawing_radius * 2.0) / float(max(1, maximum_rows - 1))
        hit_limit_squared                    = (cell_step * 0.85) ** 2

        best_index    = None
        best_distance = hit_limit_squared

        for led_index, (normalized_x, normalized_y) in enumerate(self.coordinates):
            if led_index >= self.total_leds:
                break

            pixel_x = center_coordinate + normalized_x * drawing_radius
            pixel_y = center_coordinate + normalized_y * drawing_radius

            delta_x          = position.x() - pixel_x
            delta_y          = position.y() - pixel_y
            distance_squared = delta_x * delta_x + delta_y * delta_y

            if distance_squared <= best_distance:
                best_distance = distance_squared
                best_index    = led_index

        return best_index

    # Interaction Helpers

    def calculate_toggle_tone(self, index: int) -> float:
        if 0 <= index < len(self.coordinates):
            _, normalized_y = self.coordinates[index]
            vertical_ratio  = (1.0 - float(normalized_y)) * 0.5
            tone_speed      = 0.75 + vertical_ratio * 0.5
            tone_speed     += 0.05 if self.levels[index] > 0.0 else 0.0

            return tone_speed

        tone_speed  = (index / max(1, self.total_leds)) * 0.5 + 0.75
        tone_speed += 0.05 if self.levels[index] > 0.0 else 0.0

        return tone_speed

    def calculate_toggle_pan(self, index: int) -> float:
        if not (0 <= index < len(self.coordinates)):
            return 0.0

        normalized_x, _ = self.coordinates[index]

        return max(-1.0, min(1.0, float(normalized_x)))

    def handle_drag(self, position: QPointF) -> None:
        if self.last_position is None:
            self.last_position = position
            return

        _, _, dot_radius = self.get_geometry_metrics()
        delta_x          = position.x() - self.last_position.x()
        delta_y          = position.y() - self.last_position.y()
        distance         = math.hypot(delta_x, delta_y)

        step_px          = max(2.0, dot_radius * 0.65)
        steps_count      = max(1, int(math.ceil(distance / step_px)))
        state_changed    = False
        last_changed     = None

        for step_index in range(1, steps_count + 1):
            ratio           = step_index / float(steps_count)
            sample_position = QPointF(self.last_position.x() + delta_x * ratio, self.last_position.y() + delta_y * ratio)
            pixel_index     = self.get_index(sample_position)

            if pixel_index is None or abs(self.levels[pixel_index] - self.drag_target) < 0.005:
                continue

            self.levels[pixel_index] = self.drag_target
            state_changed            = True
            last_changed             = pixel_index

        self.last_position = position

        if state_changed and last_changed is not None:
            self.play_toggle_sound(last_changed, alternate = True)
            self.segment_changed.emit()
            self.update()

    # Events

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        center_coordinate, drawing_radius, dot_radius = self.get_geometry_metrics()

        for led_index, (normalized_x, normalized_y) in enumerate(self.coordinates):
            if led_index >= self.total_leds:
                break

            pixel_x = center_coordinate + normalized_x * drawing_radius
            pixel_y = center_coordinate + normalized_y * drawing_radius

            painter.setBrush(self.resolve_segment_color(led_index))
            painter.drawEllipse(QPointF(pixel_x, pixel_y), dot_radius, dot_radius)

        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.interactive_enabled:
            return

        if event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            super().mousePressEvent(event)
            return

        position = event.position()
        index    = self.get_index(position)

        if index is None:
            return

        self.last_sound_timestamp_seconds = 0.0
        self.is_pressed                   = True

        if event.button() == Qt.MouseButton.RightButton:
            new_level = 0.0

        else:
            is_same_brush = self.levels[index] > 0.0 and abs(self.levels[index] - self.brush_level) < 0.03
            new_level     = 0.0 if is_same_brush else self.brush_level

        self.levels[index] = new_level
        self.drag_target   = new_level
        self.last_position = position

        self.play_toggle_sound(index)
        self.segment_changed.emit()
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self.interactive_enabled:
            self.handle_hover(None)
            return

        position = event.position()

        if self.is_pressed and self.drag_target is not None:
            self.handle_drag(position)
            return

        self.handle_hover(self.get_index(position))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self.interactive_enabled:
            return

        self.is_pressed    = False
        self.last_position = None
        self.drag_target   = None

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.interactive_enabled:
            super().wheelEvent(event)
            return

        index = self.get_index(event.position())

        if not self.process_wheel_level_adjust(event, index):
            super().wheelEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self.handle_hover(None)

    # API

    def set_preview_size(self, preview_size_px: int) -> None:
        resolved_size = max(120, int(preview_size_px))

        if resolved_size == self.preview_size_px:
            return

        self.preview_size_px = resolved_size
        self.setFixedSize(resolved_size, resolved_size)
        self.update()

    def set_active_mask(
            self,
            levels: list[bool] | list[float],
            emit:   bool = True
        ) -> None:

        if len(levels) != self.total_leds:
            return

        self.levels = [max(0.0, min(1.0, float(value))) for value in levels]

        if emit:
            self.segment_changed.emit()

        self.update()

    def zebra(self) -> None:
        maximum_columns = max(self.device.matrix_rows) if self.device.matrix_rows else 1
        new_levels      = []

        for led_index in range(self.total_leds):
            if led_index < len(self.device.matrix_led_to_row_segment):
                row_string, segment_index = self.device.matrix_led_to_row_segment[led_index]
                row_index                 = int(row_string) - 1
                row_width                 = self.device.matrix_rows[row_index]
                start_column              = (maximum_columns - row_width) // 2
                column_index              = start_column + segment_index

                new_levels.append(1.0 if (row_index + column_index) % 2 == 0 else 0.0)

            else:
                new_levels.append(1.0 if led_index % 2 == 0 else 0.0)

        self.levels = new_levels
        self.segment_changed.emit()
        self.update()

        Haptics.ui_haptics.segment_bulk_action(
            action      = "zebra",
            setting_key = "segment_haptics"
        )

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3")

    def build_matrix_grid_map(self) -> tuple[list[tuple[int, int] | None], dict[tuple[int, int], int]]:
        led_positions   = [None] * self.total_leds
        position_to_led = {}

        for led_index, (track, segment) in enumerate(self.device.matrix_led_to_row_segment):
            if led_index >= self.total_leds:
                break

            row    = self.device.matrix_track_to_row[track]
            column = (self.device.matrix_width - self.device.matrix_rows[row]) // 2 + segment

            led_positions[led_index]       = (row, column)
            position_to_led[(row, column)] = led_index

        return led_positions, position_to_led

    def shift_segments(
            self,
            delta_x: int,
            delta_y: int
        ) -> None:

        if delta_x == 0 and delta_y == 0:
            return

        led_positions, position_to_led = self.build_matrix_grid_map()
        new_levels                     = [0.0] * self.total_leds

        for led_index, level in enumerate(self.levels):
            if level <= 0.0:
                continue

            position = led_positions[led_index]

            if position is None:
                continue

            target_led = position_to_led.get((position[0] + delta_y, position[1] + delta_x))

            if target_led is not None:
                new_levels[target_led] = level

        if not any(level > 0.0 for level in new_levels) or new_levels == self.levels:
            Haptics.ui_haptics.warning(strength = 0.75, setting_key = "segment_haptics")
            Player.ui_player.play_sound("Alerts/Deny")
            return

        self.levels = new_levels
        self.segment_changed.emit()
        self.update()

        tone = 1.15 if delta_y < 0 else (0.85 if delta_y > 0 else (1.05 if delta_x > 0 else 0.95))
        pan  = 0.35 if delta_x > 0 else (-0.35 if delta_x < 0 else 0.0)

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = tone,
            pan   = pan
        )

        Haptics.ui_haptics.segment_shift(
            positive    = (delta_y < 0) or (delta_y == 0 and delta_x > 0),
            setting_key = "segment_haptics"
        )

    def sample_matrix_level(
            self,
            source: dict[tuple[int, int], float],
            row:    float,
            column: float
        ) -> float:

        row_floor       = math.floor(row)
        column_floor    = math.floor(column)
        row_fraction    = row - row_floor
        column_fraction = column - column_floor

        return sum(
            source.get((sample_row, sample_column), 0.0) * row_weight * column_weight

            for sample_row, row_weight in (
                (row_floor, 1.0 - row_fraction),
                (row_floor + 1, row_fraction)
            )

            for sample_column, column_weight in (
                (column_floor, 1.0 - column_fraction),
                (column_floor + 1, column_fraction)
            )
        )

    def scale_segments(self, direction: int) -> None:
        if direction not in (-1, 1):
            return

        led_positions, _ = self.build_matrix_grid_map()
        source           = {}
        active_positions = []

        for led_index, level in enumerate(self.levels):
            position = led_positions[led_index]

            if position is None:
                continue

            clamped          = max(0.0, min(1.0, float(level)))
            source[position] = clamped

            if clamped > 0.0:
                active_positions.append(position)

        if not active_positions:
            return

        min_row       = min(row for row, _ in active_positions)
        max_row       = max(row for row, _ in active_positions)
        min_column    = min(column for _, column in active_positions)
        max_column    = max(column for _, column in active_positions)
        center_row    = (min_row + max_row) / 2.0
        center_column = (min_column + max_column) / 2.0
        scale         = 1.15 ** direction
        new_levels    = [0.0] * self.total_leds

        for led_index, position in enumerate(led_positions):
            if position is None:
                continue

            source_row    = center_row    + (position[0] - center_row)    / scale
            source_column = center_column + (position[1] - center_column) / scale
            sampled       = self.sample_matrix_level(source, source_row, source_column)

            if sampled > 0.02:
                new_levels[led_index] = round(min(1.0, sampled), 3)

        if not any(level > 0.0 for level in new_levels) or new_levels == self.levels:
            Haptics.ui_haptics.warning(strength = 0.75, setting_key = "segment_haptics")
            Player.ui_player.play_sound("Alerts/Deny")
            return

        self.levels = new_levels
        self.segment_changed.emit()
        self.update()

        Player.ui_player.play_sound("Alerts/Clicks/Toggle1", speed = 1.1 if direction > 0 else 0.9)

        Haptics.ui_haptics.segment_scale(
            expand      = direction > 0,
            setting_key = "segment_haptics"
        )