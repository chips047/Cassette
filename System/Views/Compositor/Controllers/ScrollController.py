from __future__ import annotations

import time

from PyQt6.QtGui     import QWheelEvent
from PyQt6.QtWidgets import QApplication

from PyQt6.QtCore import (
    Qt,
    QObject,
    pyqtSignal,
    QElapsedTimer
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface import Timing
from System.Common    import Constants

from System.Interface.Animation import LoomEngine

# Scroll Controller

class ScrollController(QObject):
    user_scrolled                  = pyqtSignal()
    scale_requested                = pyqtSignal(float, float)
    content_scrolled               = pyqtSignal(float)
    edge_bump_changed              = pyqtSignal(float, int, float)
    vertical_zoom_requested        = pyqtSignal(float)
    vertical_scroll_requested      = pyqtSignal(int)
    horizontal_scroll_requested    = pyqtSignal(int)
    playhead_position_px_requested = pyqtSignal(float, bool)

    vertical_sensitivity_ratio = 0.35

    relevant_settings = {
        "zoom_step_percent",
        "scroll_acceleration_percent",
        "trackpad_scroll_mode",
        "scroll_smoothing_percent",
        "scroll_inertia_percent"
    }

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.zoom_step                    = 10.0
        self.scroll_acceleration          = 0.3
        self.vertical_scroll_acceleration = 0.3 * self.vertical_sensitivity_ratio
        self.trackpad_scroll_mode         = "standard"
        self.scroll_smoothing             = True
        self.smoothing_factor             = 0.2
        self.scroll_inertia               = True
        self.inertia_decay                = 0.9

        self.horizontal_velocity          = 0.0
        self.horizontal_target_velocity   = 0.0
        self.horizontal_remainder         = 0.0
        self.vertical_velocity            = 0.0
        self.vertical_target_velocity     = 0.0
        self.vertical_remainder           = 0.0

        self.scroll_blocked               = False
        self.scale_animation_active       = False

        self.drag_damping                 = 0.90
        self.drag_max_speed               = 30.0
        self.drag_scroll_margin           = 100
        self.drag_acceleration_curve      = 2.0
        self.drag_shift_max_multiplier    = 3.0
        self.drag_shift_ramp_sec          = 1.0
        self.drag_boost_progress          = 0.0
        self.base_drag_velocity           = 0.0
        self.drag_velocity                = 0.0
        self.drag_position                = 0.0
        self.drag_is_active               = False
        self.is_scrub_drag                = False
        self.rewind_sound                 = None
        self.last_rewind_sound_speed      = 0.0

        self.edge_hit_times               = []
        self.last_edge_hit_time           = 0.0
        self.last_limit_side              = 0
        self.bang_mode_active             = False
        self.drag_has_scrolled            = False
        self.wheel_has_scrolled           = False

        self.edge_bump_offset             = 0.0
        self.edge_bump_side               = 0
        self.edge_bump_alpha              = 0.0
        self.is_holding_edge              = False

        self.is_auto_scroll_active        = False
        self.is_flying                    = False
        self.is_scrubbing                 = False
        self.flight_start_scroll_px       = 0.0

        self.current_scroll_x_px          = 0
        self.maximum_scroll_x_px          = 0
        self.minimum_scroll_x_px          = 0
        self.current_scroll_y_px          = 0
        self.maximum_scroll_y_px          = 0
        self.minimum_scroll_y_px          = 0
        self.current_playhead_x           = 0.0
        self.target_playhead_x            = 0.0
        self.viewport_width_px            = 1000.0
        self.is_playback_active           = False
        self.is_playback_scrubbing        = False

        self.tick_elapsed_timer = QElapsedTimer()
        self.tick_elapsed_timer.start()

        self.inactivity_timer = Timing.Timer(
            interval    = 3000,
            callback    = self.on_scroll_inactivity_timeout,
            single_shot = True,
            parent      = self
        )

        self.scrub_timer = Timing.Timer(
            callback    = self.on_scrub_completed,
            single_shot = True,
            parent      = self
        )

        self.bang_mode_timer = Timing.Timer(
            interval    = 4000,
            callback    = self.deactivate_bang_mode,
            single_shot = True,
            parent      = self
        )

        self.flight_progress_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "flight_progress",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_flight_progress_changed
        )

        self.scrub_playhead_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "scrub_playhead",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_scrub_playhead_updated
        )

        self.scrub_camera_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "scrub_camera",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_scrub_camera_updated
        )

        self.vertical_camera_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "vertical_camera",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_vertical_camera_updated
        )

        self.edge_bump_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "edge_bump_progress",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_edge_bump_progress_changed
        )

        self.apply_settings()

        Constants.current_settings.setting_changed.connect(self.on_setting_changed)
        Constants.current_settings.settings_reloaded.connect(self.apply_settings)

    # Settings

    def apply_settings(self) -> None:
        self.zoom_step                    = 10 * (Constants.current_settings["zoom_step_percent"] / 100.0)
        self.scroll_acceleration          = 0.3 * (Constants.current_settings["scroll_acceleration_percent"] / 100.0)
        self.vertical_scroll_acceleration = self.scroll_acceleration * self.vertical_sensitivity_ratio
        self.trackpad_scroll_mode         = Constants.current_settings["trackpad_scroll_mode"]

        smoothing_percent     = float(Constants.current_settings.get("scroll_smoothing_percent", 100))
        self.scroll_smoothing = smoothing_percent > 0.0
        self.smoothing_factor = min(1.0, 0.2 * (100.0 / smoothing_percent)) if smoothing_percent > 0.0 else 1.0

        inertia_percent     = float(Constants.current_settings.get("scroll_inertia_percent", 100))
        self.scroll_inertia = inertia_percent > 0.0
        self.inertia_decay  = max(0.5, min(0.97, 1.0 - 0.1 * (100.0 / inertia_percent))) if inertia_percent > 0.0 else 0.0

    def on_setting_changed(
            self,
            key:   str,
            value: object
        ) -> None:

        if key in self.relevant_settings:
            self.apply_settings()

    # Synchronization Slots

    def update_scroll_metrics(
            self,
            current_x:      int,
            minimum_x:      int,
            maximum_x:      int,
            viewport_width: float
        ) -> None:

        self.current_scroll_x_px = current_x
        self.minimum_scroll_x_px = minimum_x
        self.maximum_scroll_x_px = maximum_x
        self.viewport_width_px   = max(1.0, viewport_width)

    def update_vertical_metrics(
            self,
            current_y: int,
            minimum_y: int,
            maximum_y: int
        ) -> None:

        self.current_scroll_y_px = current_y
        self.minimum_scroll_y_px = minimum_y
        self.maximum_scroll_y_px = maximum_y

    def set_playhead_state(
            self,
            current_px:   float,
            target_px:    float,
            is_playing:   bool,
            is_scrubbing: bool
        ) -> None:

        self.current_playhead_x    = current_px
        self.target_playhead_x     = target_px
        self.is_playback_active    = is_playing
        self.is_playback_scrubbing = is_scrubbing

    def set_playhead_target_px(
            self,
            target_px: float,
            animate:   bool = False
        ) -> None:

        self.target_playhead_x = target_px

        if not animate:
            self.current_playhead_x = target_px

    def set_scale_animation_active(self, is_active: bool) -> None:
        self.scale_animation_active = is_active

    def stop_smooth_scroll(self) -> None:
        self.horizontal_velocity        = 0.0
        self.horizontal_target_velocity = 0.0
        self.horizontal_remainder       = 0.0
        self.vertical_velocity          = 0.0
        self.vertical_target_velocity   = 0.0
        self.vertical_remainder         = 0.0

    def notify_user_scroll(self) -> None:
        self.is_auto_scroll_active = False

        if self.is_flying:
            self.stop_camera_flight()

        if self.is_scrubbing:
            self.stop_scrubbing()

        self.scrub_camera_handle.stop_targeting()
        self.vertical_camera_handle.stop_targeting()

        self.inactivity_timer.start(3000)
        
        self.user_scrolled.emit()

    def reset_tick_clock(self) -> None:
        self.tick_elapsed_timer.restart()

    # Wheel And Gesture Processing

    def process_wheel_event(self, event: QWheelEvent) -> None:
        if self.scroll_blocked:
            return

        modifiers = event.modifiers()
        has_ctrl  = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        has_shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)

        if has_ctrl and has_shift:
            pixel_delta_y = event.pixelDelta().y() or event.pixelDelta().x()
            angle_delta_y = event.angleDelta().y() or event.angleDelta().x()

            if pixel_delta_y != 0:
                zoom_delta = (float(pixel_delta_y) / 120.0) * 0.1

            elif angle_delta_y != 0:
                zoom_delta = (float(angle_delta_y) / 120.0) * 0.1

            else:
                zoom_delta = 0.0

            if zoom_delta != 0.0:
                self.vertical_zoom_requested.emit(zoom_delta)

            event.accept()
            return

        if has_ctrl:
            delta = event.angleDelta().y()

            if delta == 0:
                event.accept()
                return

            anchor_viewport_x = float(event.position().x())

            self.stop_smooth_scroll()
            scale_delta = self.zoom_step if delta > 0 else -self.zoom_step
            self.scale_requested.emit(scale_delta, anchor_viewport_x)

            event.accept()

            return

        if event.phase() == Qt.ScrollPhase.ScrollMomentum and not self.scroll_inertia:
            event.accept()
            return

        pixel_delta = event.pixelDelta()
        is_trackpad = not pixel_delta.isNull()

        if has_shift:
            if is_trackpad and self.trackpad_scroll_mode == "directional":
                raw_vertical_delta             = float(pixel_delta.y() or pixel_delta.x())
                self.vertical_target_velocity += -raw_vertical_delta * self.vertical_sensitivity_ratio
                magnitude                      = abs(raw_vertical_delta)

            else:
                vertical_delta                 = event.angleDelta().y() or event.angleDelta().x()
                self.vertical_target_velocity += -vertical_delta * self.vertical_scroll_acceleration
                magnitude                      = abs(vertical_delta)

            self.user_scrolled.emit()
            self.content_scrolled.emit(magnitude)
            event.accept()

            return

        self.notify_user_scroll()

        if is_trackpad and self.trackpad_scroll_mode == "directional":
            self.horizontal_target_velocity += -pixel_delta.x()
            self.vertical_target_velocity   += -pixel_delta.y() * self.vertical_sensitivity_ratio
            magnitude                        = abs(pixel_delta.x()) + abs(pixel_delta.y())

        else:
            delta                            = event.angleDelta().y()
            self.horizontal_target_velocity += -delta * self.scroll_acceleration
            magnitude                        = abs(delta)

        self.content_scrolled.emit(magnitude)
        event.accept()

    def process_pinch_event(self, scale_delta: float) -> None:
        self.stop_smooth_scroll()
        self.scale_requested.emit(scale_delta * Constants.PINCH_ZOOM_SENSITIVITY, -1.0)

    # Edge Bumps

    def reset_edge_hit_state(self) -> None:
        self.last_limit_side    = 0
        self.last_edge_hit_time = 0.0
        self.edge_hit_times.clear()

    def activate_bang_mode(self) -> None:
        self.bang_mode_active = True
        self.bang_mode_timer.start(4000)

    def deactivate_bang_mode(self) -> None:
        self.bang_mode_active = False

    def trigger_edge_bump(self, limit_side: int) -> None:
        self.edge_bump_side = limit_side

        if self.bang_mode_active:
            Haptics.ui_haptics.thump(
                frequency_hz = 65.0,
                duration_ms  = 32.0,
                strength     = 0.95
            )
            Player.ui_player.play_sound(".vault/NOK/Bang")

        else:
            Haptics.ui_haptics.thump(
                frequency_hz = 105.0,
                duration_ms  = 16.0,
                strength     = 0.60
            )
            Player.ui_player.play_sound("Alerts/Deny", setting_key = "other_glyph_sounds")

        self.edge_bump_handle.stop_targeting()
        self.edge_bump_handle.set_base(1.0)
        self.edge_bump_handle.set_target(
            value                      = 0.0,
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def on_edge_bump_progress_changed(self, value: float) -> None:
        progress         = max(0.0, min(1.0, float(value)))
        max_displacement = 14.0
        offset_px        = -float(self.edge_bump_side) * max_displacement * progress

        self.edge_bump_offset = offset_px
        self.edge_bump_alpha  = progress

        self.edge_bump_changed.emit(offset_px, self.edge_bump_side, self.edge_bump_alpha)

        if progress <= 0.001:
            self.edge_bump_offset = 0.0
            self.edge_bump_alpha  = 0.0
            self.edge_bump_changed.emit(0.0, 0, 0.0)

    def register_edge_hit(self, limit_side: int) -> None:
        if limit_side == 0 or limit_side == self.last_limit_side:
            return

        if self.maximum_scroll_x_px <= self.minimum_scroll_x_px:
            return

        now = time.monotonic()

        if (now - self.last_edge_hit_time) < 0.25:
            return

        self.last_edge_hit_time = now
        self.last_limit_side    = limit_side

        if self.bang_mode_active:
            self.bang_mode_timer.start(4000)
            self.trigger_edge_bump(limit_side)
            return

        self.edge_hit_times = [hit_time for hit_time in self.edge_hit_times if now - hit_time <= 2.5]
        self.edge_hit_times.append(now)

        if len(self.edge_hit_times) >= 5:
            self.edge_hit_times.clear()
            self.activate_bang_mode()

        self.trigger_edge_bump(limit_side)

    # Drag Auto-Scroll

    def is_shift_modifier_held(self) -> bool:
        return bool(QApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)

    def current_drag_boost_multiplier(self) -> float:
        return 1.0 + (self.drag_shift_max_multiplier - 1.0) * self.drag_boost_progress

    def advance_drag_boost(self, elapsed_sec: float) -> float:
        shift_held = self.is_shift_modifier_held() if self.drag_is_active else False
        step       = elapsed_sec / self.drag_shift_ramp_sec

        if shift_held:
            self.drag_boost_progress = min(1.0, self.drag_boost_progress + step)

        else:
            self.drag_boost_progress = max(0.0, self.drag_boost_progress - step)

        return self.current_drag_boost_multiplier()

    def calculate_drag_sound_speed(
            self,
            base_velocity:    float,
            boost_multiplier: float
        ) -> float:

        base_speed  = min(max(abs(base_velocity / 14.0), 0.5), 1.7)
        boost_scale = 1.0 + max(0.0, boost_multiplier - 1.0) * 0.4

        return min(2.8, base_speed * boost_scale)

    def process_drag_position(self, view_x: float) -> None:
        self.is_scrub_drag = False
        self.update_drag_position(view_x)

    def process_scrub_drag_position(self, view_x: float) -> None:
        self.is_scrub_drag = True
        self.update_drag_position(view_x, stop_without_inertia = True)

    def update_drag_position(
            self,
            view_x:               float,
            stop_without_inertia: bool = False
        ) -> None:

        target_velocity = 0.0

        if view_x < self.drag_scroll_margin:
            ratio               = max(0.0, min(1.0, (self.drag_scroll_margin - view_x) / self.drag_scroll_margin))
            target_velocity     = -self.drag_max_speed * (ratio ** self.drag_acceleration_curve)

        elif view_x > self.viewport_width_px - self.drag_scroll_margin:
            distance_from_right = view_x - (self.viewport_width_px - self.drag_scroll_margin)
            ratio               = max(0.0, min(1.0, distance_from_right / self.drag_scroll_margin))
            target_velocity     = self.drag_max_speed * (ratio ** self.drag_acceleration_curve)

        is_near_edge = abs(target_velocity) > 0.02

        if is_near_edge:
            self.is_holding_edge = True
            self.notify_user_scroll()

        else:
            self.is_holding_edge = False

        at_left_limit  = target_velocity < -0.02 and self.current_scroll_x_px <= self.minimum_scroll_x_px
        at_right_limit = target_velocity > 0.02  and self.current_scroll_x_px >= self.maximum_scroll_x_px
        is_at_limit    = at_left_limit or at_right_limit

        if is_at_limit:
            if self.drag_has_scrolled:
                self.register_edge_hit(-1 if at_left_limit else 1)
                self.drag_has_scrolled = False

            else:
                self.last_limit_side = -1 if at_left_limit else 1

        elif self.edge_bump_alpha <= 0.001 and (
            (self.last_limit_side == -1 and (self.current_scroll_x_px > self.minimum_scroll_x_px + 20 or target_velocity > 0.02)) or
            (self.last_limit_side == 1  and (self.current_scroll_x_px < self.maximum_scroll_x_px - 20 or target_velocity < -0.02))
        ):
            self.last_limit_side = 0

        self.base_drag_velocity = 0.0 if is_at_limit else target_velocity

        if abs(self.base_drag_velocity) > 0.02 and not is_at_limit:
            was_active          = self.drag_is_active
            self.drag_is_active = True

            if not was_active or abs(self.drag_position - float(self.current_scroll_x_px)) > 2.0:
                self.drag_position = float(self.current_scroll_x_px)

            boost_multiplier   = self.current_drag_boost_multiplier()
            self.drag_velocity = self.base_drag_velocity * boost_multiplier
            sound_speed        = self.calculate_drag_sound_speed(self.base_drag_velocity, boost_multiplier)

            if not was_active:
                Player.ui_player.play_sound("Controls/Rewind/Start", setting_key = "rewind_sounds")

                self.rewind_sound = Player.ui_player.play_sound(
                    name        = "Controls/Rewind/Loop",
                    loop        = True,
                    speed       = sound_speed,
                    setting_key = "rewind_sounds"
                )

                self.last_rewind_sound_speed = sound_speed

            elif self.rewind_sound and abs(sound_speed - self.last_rewind_sound_speed) > 0.005:
                self.rewind_sound.set_speed(sound_speed)
                self.last_rewind_sound_speed = sound_speed

        else:
            self.drag_velocity = 0.0

            if self.drag_is_active:
                self.stop_drag(
                    silent            = is_at_limit,
                    preserve_velocity = not stop_without_inertia
                )

    def stop_drag(
            self,
            silent:            bool = False,
            preserve_velocity: bool = True
        ) -> None:

        if not silent:
            self.is_holding_edge = False

        self.drag_is_active          = False
        self.drag_has_scrolled       = False
        self.base_drag_velocity      = 0.0
        self.drag_boost_progress     = 0.0
        self.last_rewind_sound_speed = 0.0

        if silent or not preserve_velocity:
            self.drag_velocity = 0.0

        if not self.rewind_sound:
            return

        if not silent:
            Player.ui_player.play_sound("Controls/Rewind/Stop", setting_key = "rewind_sounds")

        self.rewind_sound.stop()
        self.rewind_sound = None

    def stop_scrub_drag(self) -> None:
        self.stop_drag(preserve_velocity = False)
        self.is_scrub_drag = False

    # Ticking

    def tick(self) -> bool:
        elapsed_ms  = float(self.tick_elapsed_timer.restart())
        elapsed_sec = min(0.05, max(0.001, elapsed_ms / 1000.0))
        frame_ratio = min(3.0, max(0.06, elapsed_ms / 16.0))

        wheel_idle  = self.tick_wheel(frame_ratio)
        drag_idle   = self.tick_drag(frame_ratio, elapsed_sec)

        return wheel_idle and drag_idle

    def tick_wheel(self, frame_ratio: float) -> bool:
        if self.scale_animation_active:
            self.stop_smooth_scroll()
            return True

        if self.scroll_smoothing:
            effective_smoothing       = 1.0 - ((1.0 - self.smoothing_factor) ** frame_ratio)
            self.horizontal_velocity += (self.horizontal_target_velocity - self.horizontal_velocity) * effective_smoothing
            self.vertical_velocity   += (self.vertical_target_velocity   - self.vertical_velocity)   * effective_smoothing

        else:
            self.horizontal_velocity = self.horizontal_target_velocity
            self.vertical_velocity   = self.vertical_target_velocity

        horizontal_step           = (self.horizontal_velocity * frame_ratio) + self.horizontal_remainder
        horizontal_pixels         = int(horizontal_step)
        self.horizontal_remainder = horizontal_step - horizontal_pixels

        vertical_step             = (self.vertical_velocity * frame_ratio) + self.vertical_remainder
        vertical_pixels           = int(vertical_step)
        self.vertical_remainder   = vertical_step - vertical_pixels

        if horizontal_pixels != 0:
            previous_scroll_x = self.current_scroll_x_px
            self.horizontal_scroll_requested.emit(horizontal_pixels)

            if self.current_scroll_x_px != previous_scroll_x:
                self.wheel_has_scrolled = True

        if vertical_pixels != 0:
            self.vertical_scroll_requested.emit(vertical_pixels)

        at_left_edge  = self.current_scroll_x_px <= self.minimum_scroll_x_px and self.horizontal_target_velocity < -1.0
        at_right_edge = self.current_scroll_x_px >= self.maximum_scroll_x_px and self.horizontal_target_velocity > 1.0

        if at_left_edge:
            if self.wheel_has_scrolled:
                self.register_edge_hit(-1)
                self.wheel_has_scrolled = False

            else:
                self.last_limit_side = -1

            self.horizontal_velocity        = 0.0
            self.horizontal_target_velocity = 0.0
            self.horizontal_remainder       = 0.0

        elif at_right_edge:
            if self.wheel_has_scrolled:
                self.register_edge_hit(1)
                self.wheel_has_scrolled = False

            else:
                self.last_limit_side = 1

            self.horizontal_velocity        = 0.0
            self.horizontal_target_velocity = 0.0
            self.horizontal_remainder       = 0.0

        elif self.edge_bump_alpha <= 0.001 and (
            (self.last_limit_side == -1 and self.current_scroll_x_px > self.minimum_scroll_x_px + 20) or
            (self.last_limit_side == 1  and self.current_scroll_x_px < self.maximum_scroll_x_px - 20)
        ):
            self.last_limit_side = 0

        if abs(self.horizontal_target_velocity) < 0.5:
            self.wheel_has_scrolled = False

        if self.scroll_inertia:
            effective_decay                  = self.inertia_decay ** frame_ratio
            self.horizontal_target_velocity *= effective_decay
            self.vertical_target_velocity   *= effective_decay

        else:
            self.horizontal_target_velocity = 0.0
            self.vertical_target_velocity   = 0.0

        is_idle = (
            abs(self.horizontal_velocity)        < 0.1 and
            abs(self.horizontal_target_velocity) < 0.1 and
            abs(self.vertical_velocity)          < 0.1 and
            abs(self.vertical_target_velocity)   < 0.1
        )

        if is_idle:
            self.stop_smooth_scroll()
            return True

        return False

    def tick_drag(
            self,
            frame_ratio: float,
            elapsed_sec: float
        ) -> bool:

        if not self.drag_is_active and abs(self.drag_velocity) < 0.1:
            self.drag_velocity       = 0.0
            self.drag_boost_progress = 0.0

            return True

        self.notify_user_scroll()

        if self.drag_is_active:
            boost_multiplier   = self.advance_drag_boost(elapsed_sec)
            self.drag_velocity = self.base_drag_velocity * boost_multiplier

            if self.rewind_sound:
                sound_speed = self.calculate_drag_sound_speed(self.base_drag_velocity, boost_multiplier)

                if abs(sound_speed - self.last_rewind_sound_speed) > 0.005:
                    self.rewind_sound.set_speed(sound_speed)
                    self.last_rewind_sound_speed = sound_speed

        drag_frame_ratio    = min(frame_ratio, 1.0) if self.is_scrub_drag else frame_ratio
        self.drag_position += self.drag_velocity * drag_frame_ratio
        self.drag_position  = max(float(self.minimum_scroll_x_px), min(float(self.maximum_scroll_x_px), self.drag_position))

        new_scroll = int(self.drag_position)
        delta_step = new_scroll - self.current_scroll_x_px

        if delta_step != 0:
            self.drag_has_scrolled = True
            self.horizontal_scroll_requested.emit(delta_step)

        if self.drag_is_active:
            at_left_limit  = self.drag_velocity < -0.02 and self.current_scroll_x_px <= self.minimum_scroll_x_px
            at_right_limit = self.drag_velocity > 0.02  and self.current_scroll_x_px >= self.maximum_scroll_x_px

            if at_left_limit or at_right_limit:
                if self.drag_has_scrolled:
                    self.register_edge_hit(-1 if at_left_limit else 1)
                    self.drag_has_scrolled = False

                else:
                    self.last_limit_side = -1 if at_left_limit else 1

                self.stop_drag(silent = True)
                return True

            return self.drag_velocity == 0.0

        if (
            (self.drag_velocity < -0.1 and self.current_scroll_x_px <= self.minimum_scroll_x_px) or
            (self.drag_velocity > 0.1  and self.current_scroll_x_px >= self.maximum_scroll_x_px)
        ):
            self.drag_velocity = 0.0
            return True

        self.drag_velocity *= self.drag_damping ** drag_frame_ratio

        if abs(self.drag_velocity) > 0.5:
            return False

        self.drag_velocity = 0.0

        return True

    # Camera Flight

    def start_camera_flight(self) -> None:
        self.inactivity_timer.stop()

        self.is_auto_scroll_active  = False
        self.is_flying              = True
        self.flight_start_scroll_px = float(self.current_scroll_x_px)

        offset_ratio                = float(Constants.current_settings["playhead_position"])
        target_visual_offset        = self.viewport_width_px * offset_ratio
        target_scroll_px            = self.current_playhead_x - target_visual_offset

        distance_px                 = abs(target_scroll_px - self.flight_start_scroll_px)
        duration_ms                 = int(min(650, max(350, distance_px / 3.0)))

        self.flight_progress_handle.set_base(0.0)
        self.flight_progress_handle.set_target(
            value                      = 1.0,
            duration_ms                = duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = True
        )

    def stop_camera_flight(self) -> None:
        self.is_flying = False
        self.flight_progress_handle.stop_targeting()

    def on_ruler_scrub_started(self) -> None:
        self.inactivity_timer.stop()
        self.is_auto_scroll_active = False
        self.stop_camera_flight()
        self.scrub_camera_handle.stop_targeting()
        self.stop_smooth_scroll()
        self.stop_drag(silent = True, preserve_velocity = False)

    def on_flight_progress_changed(self, progress: float) -> None:
        if not self.is_flying:
            return

        if not self.is_playback_active or self.is_playback_scrubbing:
            self.stop_camera_flight()
            return

        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = self.viewport_width_px * offset_ratio
        target_scroll_px     = self.current_playhead_x - target_visual_offset

        min_scroll_px        = float(self.minimum_scroll_x_px)
        max_scroll_px        = float(self.maximum_scroll_x_px)
        target_scroll_px     = max(min_scroll_px, min(max_scroll_px, target_scroll_px))

        next_scroll_px       = self.flight_start_scroll_px + (target_scroll_px - self.flight_start_scroll_px) * progress
        next_scroll_px       = max(min_scroll_px, min(max_scroll_px, next_scroll_px))

        delta                = int(round(next_scroll_px)) - self.current_scroll_x_px

        if delta != 0:
            self.horizontal_scroll_requested.emit(delta)

        if progress >= 1.0:
            self.is_flying             = False
            self.is_auto_scroll_active = True
            self.inactivity_timer.stop()
            self.sync_scroll_to_playhead()

    # Playhead Tracking

    def on_playhead_moved(self, playhead_position_px: float) -> None:
        self.current_playhead_x = playhead_position_px

        if self.is_playback_scrubbing:
            return

        if not self.is_playback_active:
            return

        if self.is_flying:
            return

        if self.is_scrubbing:
            return

        if self.inactivity_timer.isActive():
            return

        if not self.is_auto_scroll_active:
            return

        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = self.viewport_width_px * offset_ratio
        target_scroll        = round(playhead_position_px - target_visual_offset)

        clamped = max(self.minimum_scroll_x_px, min(self.maximum_scroll_x_px, target_scroll))
        delta   = clamped - self.current_scroll_x_px

        if delta != 0:
            self.horizontal_scroll_requested.emit(delta)

    def on_scroll_inactivity_timeout(self) -> None:
        self.is_scrubbing = False

        if not self.is_playback_active:
            return

        if self.is_holding_edge:
            self.inactivity_timer.start(3000)
            return

        self.start_camera_flight()

    def on_playback_started(self) -> None:
        self.is_playback_active = True
        self.stop_scrubbing()
        self.inactivity_timer.stop()

        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = self.viewport_width_px * offset_ratio
        target_scroll_px     = self.current_playhead_x - target_visual_offset

        min_scroll_px        = float(self.minimum_scroll_x_px)
        max_scroll_px        = float(self.maximum_scroll_x_px)
        target_scroll_px     = max(min_scroll_px, min(max_scroll_px, target_scroll_px))

        distance_px          = abs(target_scroll_px - float(self.current_scroll_x_px))

        if distance_px > 10.0:
            self.start_camera_flight()
            return

        self.sync_scroll_to_playhead()
        self.is_auto_scroll_active = True

    def on_playback_stopped(self) -> None:
        self.is_playback_active = False
        self.stop_camera_flight()
        self.stop_scrubbing()
        self.inactivity_timer.stop()
        self.is_auto_scroll_active = False

        stop_mode = Constants.current_settings.get("playback_stop_mode", "pause")

        if stop_mode == "return":
            self.scroll_to_playhead(animate = True)

    def scroll_to_playhead(self, animate: bool = False) -> None:
        if self.is_playback_active:
            return

        self.stop_smooth_scroll()
        self.stop_drag(silent = True, preserve_velocity = False)

        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = self.viewport_width_px * offset_ratio
        target_scroll        = float(self.target_playhead_x - target_visual_offset)

        min_scroll           = float(self.minimum_scroll_x_px)
        max_scroll           = float(self.maximum_scroll_x_px)
        clamped_target       = max(min_scroll, min(max_scroll, target_scroll))

        if animate and Constants.current_settings.get("playhead_animations", True):
            distance_px = abs(clamped_target - float(self.current_scroll_x_px))

            if distance_px < 1.0:
                delta = int(round(clamped_target)) - self.current_scroll_x_px

                if delta != 0:
                    self.horizontal_scroll_requested.emit(delta)

                self.current_playhead_x = self.target_playhead_x
                
                return

            playhead_distance       = abs(self.target_playhead_x - self.current_playhead_x)
            duration_ms             = int(min(420, max(120, 120 + max(distance_px, playhead_distance) * 0.12)))
            self.current_playhead_x = self.target_playhead_x

            self.scrub_camera_handle.stop_targeting()
            self.scrub_camera_handle.set_base(float(self.current_scroll_x_px))
            self.scrub_camera_handle.set_target(
                value           = clamped_target,
                duration_ms     = duration_ms,
                easing_function = LoomEngine.Easing.ease_out_expo
            )
            
            return

        self.current_playhead_x = self.target_playhead_x
        self.scrub_camera_handle.stop_targeting()
        delta = int(round(clamped_target)) - self.current_scroll_x_px

        if delta != 0:
            self.horizontal_scroll_requested.emit(delta)

    def scroll_to_normalized_position(
            self,
            normalized_position: float,
            total_content_width: float
        ) -> None:

        self.notify_user_scroll()

        target_playhead_px   = normalized_position * total_content_width
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = self.viewport_width_px * offset_ratio
        target_scroll_px     = target_playhead_px - target_visual_offset

        distance_px          = abs(target_playhead_px - self.current_playhead_x)
        playhead_duration_ms = int(min(280, max(80, distance_px * 1)))
        camera_duration_ms   = int(min(450, max(200, playhead_duration_ms + 120)))

        self.is_scrubbing = True
        self.scrub_timer.start(camera_duration_ms)

        if distance_px > self.viewport_width_px:
            self.current_playhead_x = target_playhead_px
            self.target_playhead_x  = target_playhead_px
            self.scrub_playhead_handle.stop_targeting()
            self.playhead_position_px_requested.emit(target_playhead_px, True)

        else:
            self.scrub_playhead_handle.set_base(self.current_playhead_x)
            self.scrub_playhead_handle.set_target(
                value                      = target_playhead_px,
                duration_ms                = playhead_duration_ms,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

        self.scrub_camera_handle.set_base(float(self.current_scroll_x_px))
        self.scrub_camera_handle.set_target(
            value                      = target_scroll_px,
            duration_ms                = camera_duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def sync_scroll_to_playhead(self) -> None:
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = self.viewport_width_px * offset_ratio
        target_scroll        = int(self.current_playhead_x - target_visual_offset)
        delta                = target_scroll - self.current_scroll_x_px

        if delta != 0:
            self.horizontal_scroll_requested.emit(delta)

    def on_scrub_playhead_updated(self, playhead_x_px: float) -> None:
        self.current_playhead_x = playhead_x_px
        self.playhead_position_px_requested.emit(playhead_x_px, False)

    def on_scrub_camera_updated(self, target_scroll_px: float) -> None:
        clamped = max(self.minimum_scroll_x_px, min(self.maximum_scroll_x_px, int(round(target_scroll_px))))
        delta   = clamped - self.current_scroll_x_px

        if delta != 0:
            self.horizontal_scroll_requested.emit(delta)

    def on_vertical_camera_updated(self, target_scroll_px: float) -> None:
        clamped = max(self.minimum_scroll_y_px, min(self.maximum_scroll_y_px, int(round(target_scroll_px))))
        delta   = clamped - self.current_scroll_y_px

        if delta != 0:
            self.vertical_scroll_requested.emit(delta)

    def smooth_scroll_horizontal_to(self, target_scroll_px: float) -> None:
        clamped_target = max(float(self.minimum_scroll_x_px), min(float(self.maximum_scroll_x_px), target_scroll_px))

        if abs(clamped_target - float(self.current_scroll_x_px)) < 2.0:
            return

        self.notify_user_scroll()
        self.scrub_camera_handle.stop_targeting()
        self.scrub_camera_handle.set_base(float(self.current_scroll_x_px))
        self.scrub_camera_handle.set_target(
            value                      = clamped_target,
            duration_ms                = 340,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def smooth_scroll_vertical_to(self, target_scroll_px: float) -> None:
        clamped_target = max(float(self.minimum_scroll_y_px), min(float(self.maximum_scroll_y_px), target_scroll_px))

        if abs(clamped_target - float(self.current_scroll_y_px)) < 2.0:
            return

        self.notify_user_scroll()
        self.vertical_camera_handle.stop_targeting()
        self.vertical_camera_handle.set_base(float(self.current_scroll_y_px))
        self.vertical_camera_handle.set_target(
            value                      = clamped_target,
            duration_ms                = 340,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def on_scrub_completed(self) -> None:
        self.is_scrubbing = False

    def stop_scrubbing(self) -> None:
        self.is_scrubbing = False
        self.scrub_timer.stop()
        self.scrub_playhead_handle.stop_targeting()
        self.scrub_camera_handle.stop_targeting()

    # Cleanup

    def cleanup(self) -> None:
        self.edge_bump_handle.stop_targeting()
        self.flight_progress_handle.stop_targeting()
        self.scrub_playhead_handle.stop_targeting()
        self.scrub_camera_handle.stop_targeting()
        self.vertical_camera_handle.stop_targeting()
        self.edge_bump_changed.emit(0.0, 0, 0.0)

        if self.bang_mode_timer.isActive():
            self.bang_mode_timer.stop()

        self.is_holding_edge         = False
        self.bang_mode_active        = False
        self.drag_has_scrolled       = False
        self.wheel_has_scrolled      = False
        self.drag_boost_progress     = 0.0
        self.base_drag_velocity      = 0.0
        self.last_rewind_sound_speed = 0.0

        self.stop_smooth_scroll()
        self.stop_drag(silent = True)
        self.reset_edge_hit_state()