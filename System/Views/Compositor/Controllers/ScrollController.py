from __future__ import annotations

import time
import random

from PyQt6.QtGui import QWheelEvent

from PyQt6.QtCore import (
    Qt,
    QPoint,
    QObject,
    QElapsedTimer
)

from System.Common import Constants

from System.Services import (
    Player,
    Haptics
)

from System.Interface import Timing

from System.Interface.Animation import (
    LoomEngine,
    WindowAnimator
)

from .. import Timeline

# Unified Scroll Controller Class

class ScrollController(QObject):
    VERTICAL_SENSITIVITY_RATIO: float = 0.35

    def __init__(self, conductor: Timeline.ScrollableContent) -> None:
        super().__init__(conductor)

        self.conductor        = conductor
        self.playback_manager = conductor.playback_manager

        self.zoom_step                    = 10 * (Constants.current_settings["zoom_step_percent"] / 100.0)
        self.scroll_acceleration          = 0.3 * (Constants.current_settings["scroll_acceleration_percent"] / 100.0)
        self.vertical_scroll_acceleration = self.scroll_acceleration * self.VERTICAL_SENSITIVITY_RATIO
        self.trackpad_scroll_mode         = Constants.current_settings["trackpad_scroll_mode"]

        smoothing_percent     = float(Constants.current_settings.get("scroll_smoothing_percent", 100))
        self.scroll_smoothing = smoothing_percent > 0.0
        self.smoothing_factor = min(1.0, 0.2 * (100.0 / smoothing_percent)) if smoothing_percent > 0.0 else 1.0

        inertia_percent     = float(Constants.current_settings.get("scroll_inertia_percent", 100))
        self.scroll_inertia = inertia_percent > 0.0
        self.inertia_decay  = max(0.5, min(0.97, 1.0 - 0.1 * (100.0 / inertia_percent))) if inertia_percent > 0.0 else 0.0

        self.horizontal_velocity        = 0.0
        self.horizontal_target_velocity = 0.0
        self.horizontal_remainder       = 0.0
        self.vertical_velocity          = 0.0
        self.vertical_target_velocity   = 0.0
        self.vertical_remainder         = 0.0

        self.scroll_blocked         = False
        self.scale_animation_active = False

        self.drag_damping            = 0.90
        self.drag_max_speed          = 30.0
        self.drag_scroll_margin      = 100
        self.drag_acceleration_curve = 2.0
        self.drag_velocity           = 0.0
        self.drag_position           = float(self.conductor.horizontalScrollBar().value())
        self.drag_is_active          = False
        self.is_scrub_drag           = False
        self.rewind_sound            = None

        self.edge_hit_times:  list[float] = []
        self.last_limit_side: int         = 0

        self.edge_bump_offset = 0.0
        self.edge_bump_side   = 0
        self.edge_bump_alpha  = 0.0

        self.is_auto_scroll_active  = False
        self.is_flying              = False
        self.is_scrubbing           = False
        self.flight_start_scroll_px = 0.0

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

    def apply_settings(self) -> None:
        self.zoom_step                    = 10 * (Constants.current_settings["zoom_step_percent"] / 100.0)
        self.scroll_acceleration          = 0.3 * (Constants.current_settings["scroll_acceleration_percent"] / 100.0)
        self.vertical_scroll_acceleration = self.scroll_acceleration * self.VERTICAL_SENSITIVITY_RATIO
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

        self.apply_settings()

    # State Management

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
        self.inactivity_timer.start(3000)

    def reset_tick_clock(self) -> None:
        self.tick_elapsed_timer.restart()

    # Wheel and Gesture Processing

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
                self.conductor.scale_controller.zoom_vertical(zoom_delta)

            event.accept()

            return

        if has_ctrl:
            delta = event.angleDelta().y()

            if delta == 0:
                event.accept()
                return

            anchor_viewport_x = float(event.position().x())

            self.stop_smooth_scroll()
            self.conductor.scale_view(
                delta             = self.zoom_step if delta > 0 else -self.zoom_step,
                anchor_viewport_x = anchor_viewport_x
            )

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
                self.vertical_target_velocity += -raw_vertical_delta * self.VERTICAL_SENSITIVITY_RATIO
                magnitude                      = abs(raw_vertical_delta)

            else:
                vertical_delta                 = event.angleDelta().y() or event.angleDelta().x()
                self.vertical_target_velocity += -vertical_delta * self.vertical_scroll_acceleration
                magnitude                      = abs(vertical_delta)

            self.conductor.start_scroll_tick()
            self.conductor.content_scrolled.emit(magnitude)

            event.accept()

            return

        self.notify_user_scroll()

        if is_trackpad and self.trackpad_scroll_mode == "directional":
            self.horizontal_target_velocity += -pixel_delta.x()
            self.vertical_target_velocity   += -pixel_delta.y() * self.VERTICAL_SENSITIVITY_RATIO
            magnitude                        = abs(pixel_delta.x()) + abs(pixel_delta.y())

        else:
            delta                            = event.angleDelta().y()
            self.horizontal_target_velocity += -delta * self.scroll_acceleration
            magnitude                        = abs(delta)

        self.conductor.start_scroll_tick()
        self.conductor.content_scrolled.emit(magnitude)

        event.accept()

    def process_pinch_event(self, scale_delta: float) -> None:
        self.stop_smooth_scroll()
        self.conductor.scale_view(scale_delta * Constants.PINCH_ZOOM_SENSITIVITY)

    # Edge Drag Auto-Scroll

    def reset_edge_hit_state(self) -> None:
        self.last_limit_side = 0

    def trigger_edge_bump(self, limit_side: int) -> None:
        self.edge_bump_side = limit_side

        Haptics.ui_haptics.step()

        Player.ui_player.play_sound(
            f"Alerts/Deny",
            setting_key = "other_glyph_sounds"
        )

        self.edge_bump_handle.stop_targeting()
        self.edge_bump_handle.set_base(1.0)
        self.edge_bump_handle.set_target(
            value                      = 0.0,
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def on_edge_bump_progress_changed(self, value: float) -> None:
        progress = max(0.0, min(1.0, float(value)))

        max_displacement = 14.0
        offset_px        = -float(self.edge_bump_side) * max_displacement * progress

        self.edge_bump_offset = offset_px
        self.edge_bump_alpha  = progress

        self.conductor.apply_edge_bump(
            offset_px,
            self.edge_bump_side,
            self.edge_bump_alpha
        )

        if progress <= 0.001:
            self.edge_bump_offset = 0.0
            self.edge_bump_alpha  = 0.0

            self.conductor.apply_edge_bump(0.0, 0, 0.0)

    def register_edge_hit(self, limit_side: int) -> None:
        if not self.drag_is_active or limit_side == 0 or limit_side == self.last_limit_side:
            return

        self.last_limit_side = limit_side

        now                 = time.monotonic()
        self.edge_hit_times = [hit_time for hit_time in self.edge_hit_times if now - hit_time <= 2.0]
        self.edge_hit_times.append(now)

        self.trigger_edge_bump(limit_side)

        if len(self.edge_hit_times) > 3:
            Player.ui_player.play_sound(".vault/NOK/Bang")

    def process_drag_position(self, global_position: QPoint) -> None:
        self.is_scrub_drag = False
        self.update_drag_position(global_position)

    def process_scrub_drag_position(self, global_position: QPoint) -> None:
        self.is_scrub_drag = True
        self.update_drag_position(global_position, stop_without_inertia = True)

    def update_drag_position(
            self,
            global_position:       QPoint,
            stop_without_inertia:  bool = False
        ) -> None:

        view_position   = self.conductor.viewport().mapFromGlobal(global_position)
        viewport_width  = self.conductor.viewport().width()
        target_velocity = 0.0

        if view_position.x() < self.drag_scroll_margin:
            ratio           = max(0.0, min(1.0, (self.drag_scroll_margin - view_position.x()) / self.drag_scroll_margin))
            target_velocity = -self.drag_max_speed * (ratio ** self.drag_acceleration_curve)

        elif view_position.x() > viewport_width - self.drag_scroll_margin:
            distance_from_right = view_position.x() - (viewport_width - self.drag_scroll_margin)
            ratio               = max(0.0, min(1.0, distance_from_right / self.drag_scroll_margin))
            target_velocity     = self.drag_max_speed * (ratio ** self.drag_acceleration_curve)

        horizontal_bar = self.conductor.horizontalScrollBar()
        at_left_limit  = target_velocity < -0.1 and horizontal_bar.value() <= horizontal_bar.minimum()
        at_right_limit = target_velocity > 0.1  and horizontal_bar.value() >= horizontal_bar.maximum()
        is_at_limit    = at_left_limit or at_right_limit

        if is_at_limit:
            self.register_edge_hit(-1 if at_left_limit else 1)

        elif (
            target_velocity == 0.0 or
            (self.last_limit_side == -1 and horizontal_bar.value() > horizontal_bar.minimum()) or
            (self.last_limit_side == 1  and horizontal_bar.value() < horizontal_bar.maximum()) or
            (self.last_limit_side == -1 and target_velocity > 0.1) or
            (self.last_limit_side == 1  and target_velocity < -0.1)
        ):
            self.last_limit_side = 0

        self.drag_velocity = 0.0 if is_at_limit else target_velocity
        self.drag_position = float(horizontal_bar.value())

        if abs(self.drag_velocity) > 0.1 and not is_at_limit:
            sound_speed = min(max(abs(self.drag_velocity / 14.0), 0.5), 1.7)

            if not self.drag_is_active:
                Player.ui_player.play_sound("Controls/Rewind/Start", setting_key = "rewind_sounds")

                self.rewind_sound = Player.ui_player.play_sound(
                    "Controls/Rewind/Loop",
                    True,
                    sound_speed,
                    setting_key = "rewind_sounds"
                )

                self.drag_is_active = True

            elif self.rewind_sound:
                self.rewind_sound.set_speed(sound_speed)

            self.notify_user_scroll()
            self.conductor.start_scroll_tick()

        elif self.drag_is_active:
            self.stop_drag(
                silent            = is_at_limit,
                preserve_velocity = not stop_without_inertia
            )

    def stop_drag(self, silent: bool = False, preserve_velocity: bool = True) -> None:
        self.drag_is_active = False

        if silent or not preserve_velocity:
            self.drag_velocity = 0.0

        else:
            self.last_limit_side = 0

        if not self.rewind_sound:
            return

        if not silent:
            Player.ui_player.play_sound("Controls/Rewind/Stop", setting_key = "rewind_sounds")

        self.rewind_sound.stop()
        self.rewind_sound = None

    def stop_scrub_drag(self) -> None:
        self.stop_drag(preserve_velocity = False)
        self.is_scrub_drag = False

    def tick_drag(self, frame_ratio: float) -> bool:
        if not self.drag_is_active and abs(self.drag_velocity) < 0.1:
            self.drag_velocity = 0.0

            return True

        self.notify_user_scroll()

        horizontal_bar      = self.conductor.horizontalScrollBar()
        drag_frame_ratio    = min(frame_ratio, 1.0) if self.is_scrub_drag else frame_ratio
        self.drag_position += self.drag_velocity * drag_frame_ratio
        self.drag_position  = max(float(horizontal_bar.minimum()), min(float(horizontal_bar.maximum()), self.drag_position))

        horizontal_bar.setValue(int(self.drag_position))

        if self.drag_is_active:
            at_left_limit  = self.drag_velocity < -0.1 and horizontal_bar.value() <= horizontal_bar.minimum()
            at_right_limit = self.drag_velocity > 0.1  and horizontal_bar.value() >= horizontal_bar.maximum()

            if at_left_limit or at_right_limit:
                self.register_edge_hit(-1 if at_left_limit else 1)
                self.stop_drag(silent = True)

                return True

            return self.drag_velocity == 0.0

        if (
            (self.drag_velocity < -0.1 and horizontal_bar.value() <= horizontal_bar.minimum()) or
            (self.drag_velocity > 0.1  and horizontal_bar.value() >= horizontal_bar.maximum())
        ):
            self.drag_velocity = 0.0

            return True

        self.drag_velocity *= self.drag_damping ** drag_frame_ratio

        if abs(self.drag_velocity) > 0.5:
            return False

        self.drag_velocity = 0.0

        return True

    # Lifecycle

    def cleanup(self) -> None:
        self.edge_bump_handle.stop_targeting()
        self.flight_progress_handle.stop_targeting()
        self.scrub_playhead_handle.stop_targeting()
        self.scrub_camera_handle.stop_targeting()
        self.conductor.apply_edge_bump(0.0, 0, 0.0)

        self.stop_smooth_scroll()
        self.stop_drag(silent = True)
        self.reset_edge_hit_state()
        self.edge_hit_times.clear()

    # Ticking

    def tick(self) -> bool:
        elapsed_ms  = float(self.tick_elapsed_timer.restart())
        frame_ratio = min(3.0, max(0.06, elapsed_ms / 16.0))

        wheel_idle = self.tick_wheel(frame_ratio)
        drag_idle  = self.tick_drag(frame_ratio)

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

        horizontal_bar = self.conductor.horizontalScrollBar()
        vertical_bar   = self.conductor.verticalScrollBar()

        horizontal_step           = (self.horizontal_velocity * frame_ratio) + self.horizontal_remainder
        horizontal_pixels         = int(horizontal_step)
        self.horizontal_remainder = horizontal_step - horizontal_pixels

        vertical_step             = (self.vertical_velocity * frame_ratio) + self.vertical_remainder
        vertical_pixels           = int(vertical_step)
        self.vertical_remainder   = vertical_step - vertical_pixels

        if horizontal_pixels != 0:
            horizontal_bar.setValue(horizontal_bar.value() + horizontal_pixels)

        if vertical_pixels != 0:
            vertical_bar.setValue(vertical_bar.value() + vertical_pixels)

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

    # LoomEngine Scrub Callbacks

    def on_scrub_playhead_updated(self, playhead_x_px: float) -> None:
        self.conductor.set_playhead_position_px(playhead_x_px, animate = False)

    def on_scrub_camera_updated(self, target_scroll_px: float) -> None:
        horizontal_bar = self.conductor.horizontalScrollBar()
        min_scroll     = horizontal_bar.minimum()
        max_scroll     = horizontal_bar.maximum()
        clamped        = max(min_scroll, min(max_scroll, int(round(target_scroll_px))))

        horizontal_bar.setValue(clamped)

    def on_scrub_completed(self) -> None:
        self.is_scrubbing = False

    def stop_scrubbing(self) -> None:
        self.is_scrubbing = False
        self.scrub_timer.stop()
        self.scrub_playhead_handle.stop_targeting()
        self.scrub_camera_handle.stop_targeting()

    # Camera Flight

    def start_camera_flight(self) -> None:
        self.inactivity_timer.stop()

        self.is_auto_scroll_active  = False
        self.is_flying              = True
        self.flight_start_scroll_px = float(self.conductor.horizontalScrollBar().value())

        current_playhead_px  = self.conductor.get_playhead_position_px()
        viewport_width       = float(self.conductor.viewport().width())
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = viewport_width * offset_ratio
        target_scroll_px     = current_playhead_px - target_visual_offset

        distance_px = abs(target_scroll_px - self.flight_start_scroll_px)
        duration_ms = int(min(650, max(350, distance_px / 3.0)))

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

        if not self.playback_manager.is_playing or self.playback_manager.is_scrubbing:
            self.stop_camera_flight()

            return

        horizontal_bar       = self.conductor.horizontalScrollBar()
        viewport_width       = float(self.conductor.viewport().width())
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = viewport_width * offset_ratio

        current_playhead_px = self.conductor.get_playhead_position_px()
        target_scroll_px    = current_playhead_px - target_visual_offset

        min_scroll_px    = float(horizontal_bar.minimum())
        max_scroll_px    = float(horizontal_bar.maximum())
        target_scroll_px = max(min_scroll_px, min(max_scroll_px, target_scroll_px))

        next_scroll_px = self.flight_start_scroll_px + (target_scroll_px - self.flight_start_scroll_px) * progress
        next_scroll_px = max(min_scroll_px, min(max_scroll_px, next_scroll_px))

        horizontal_bar.setValue(int(round(next_scroll_px)))

        if progress >= 1.0:
            horizontal_bar.setValue(int(round(target_scroll_px)))

            self.is_flying             = False
            self.is_auto_scroll_active = True

            self.inactivity_timer.stop()
            self.sync_scroll_to_playhead()

    # Playhead Tracking

    def on_playhead_moved(self, playhead_position_px: float) -> None:
        if self.playback_manager.is_scrubbing:
            return

        if not self.playback_manager.is_playing:
            return

        if self.is_flying:
            return

        if self.is_scrubbing:
            return

        if self.inactivity_timer.isActive():
            return

        if not self.is_auto_scroll_active:
            return

        horizontal_bar       = self.conductor.horizontalScrollBar()
        viewport_width       = float(self.conductor.viewport().width())
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = viewport_width * offset_ratio
        target_scroll        = round(playhead_position_px - target_visual_offset)

        min_scroll = horizontal_bar.minimum()
        max_scroll = horizontal_bar.maximum()
        clamped    = max(min_scroll, min(max_scroll, target_scroll))

        horizontal_bar.setValue(int(clamped))

    # User Inactivity Timeout

    def on_scroll_inactivity_timeout(self) -> None:
        self.is_scrubbing = False

        if not self.playback_manager.is_playing:
            return

        self.start_camera_flight()

    # Playback State

    def on_playback_started(self) -> None:
        self.stop_scrubbing()
        self.inactivity_timer.stop()

        horizontal_bar       = self.conductor.horizontalScrollBar()
        current_scroll       = float(horizontal_bar.value())
        playhead_x           = self.conductor.get_playhead_position_px()
        viewport_width       = float(self.conductor.viewport().width())
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = viewport_width * offset_ratio

        target_scroll_px = playhead_x - target_visual_offset
        min_scroll_px    = float(horizontal_bar.minimum())
        max_scroll_px    = float(horizontal_bar.maximum())
        target_scroll_px = max(min_scroll_px, min(max_scroll_px, target_scroll_px))

        distance_px = abs(target_scroll_px - current_scroll)

        if distance_px > 10.0:
            self.start_camera_flight()

            return

        self.sync_scroll_to_playhead()
        self.is_auto_scroll_active = True

    def on_playback_stopped(self) -> None:
        self.stop_camera_flight()
        self.stop_scrubbing()
        self.inactivity_timer.stop()
        self.is_auto_scroll_active = False

        stop_mode = Constants.current_settings.get("playback_stop_mode", "pause")

        if stop_mode == "return":
            self.scroll_to_playhead(animate = True)

    # Manual Scroll Commands

    def scroll_to_playhead(self, animate: bool = False) -> None:
        if self.playback_manager.is_playing:
            return

        horizontal_bar       = self.conductor.horizontalScrollBar()
        playhead_x           = self.conductor.get_target_playhead_position_px()
        viewport_width       = float(self.conductor.viewport().width())
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = viewport_width * offset_ratio
        target_scroll        = float(playhead_x - target_visual_offset)

        min_scroll     = float(horizontal_bar.minimum())
        max_scroll     = float(horizontal_bar.maximum())
        clamped_target = max(min_scroll, min(max_scroll, target_scroll))

        if animate and Constants.current_settings.get("playhead_animations", True):
            current_scroll = float(horizontal_bar.value())
            distance_px    = abs(clamped_target - current_scroll)

            if distance_px < 1.0:
                horizontal_bar.setValue(int(round(clamped_target)))
                return

            playhead_distance = abs(playhead_x - self.conductor.get_playhead_position_px())
            duration_ms       = int(min(420, max(120, 120 + max(distance_px, playhead_distance) * 0.12)))

            self.scrub_camera_handle.stop_targeting()
            self.scrub_camera_handle.set_base(current_scroll)
            self.scrub_camera_handle.set_target(
                value           = clamped_target,
                duration_ms     = duration_ms,
                easing_function = LoomEngine.Easing.ease_out_expo
            )

            return

        self.scrub_camera_handle.stop_targeting()
        horizontal_bar.setValue(int(round(clamped_target)))

    def scroll_to_normalized_position(self, normalized_position: float) -> None:
        self.notify_user_scroll()

        total_width        = self.conductor.total_content_width
        target_playhead_px = normalized_position * total_width

        viewport_width       = float(self.conductor.viewport().width())
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = viewport_width * offset_ratio
        target_scroll_px     = target_playhead_px - target_visual_offset

        current_playhead_px = self.conductor.get_playhead_position_px()
        distance_px         = abs(target_playhead_px - current_playhead_px)

        playhead_duration_ms = int(min(280, max(80, distance_px * 1)))
        camera_duration_ms   = int(min(450, max(200, playhead_duration_ms + 120)))

        self.is_scrubbing = True
        self.scrub_timer.start(camera_duration_ms)

        self.scrub_playhead_handle.set_base(current_playhead_px)
        self.scrub_playhead_handle.set_target(
            value                      = target_playhead_px,
            duration_ms                = playhead_duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        self.scrub_camera_handle.set_base(float(self.conductor.horizontalScrollBar().value()))
        self.scrub_camera_handle.set_target(
            value                      = target_scroll_px,
            duration_ms                = camera_duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def sync_scroll_to_playhead(self) -> None:
        horizontal_bar       = self.conductor.horizontalScrollBar()
        viewport_width       = float(self.conductor.viewport().width())
        offset_ratio         = float(Constants.current_settings["playhead_position"])
        target_visual_offset = viewport_width * offset_ratio
        target_scroll        = int(self.conductor.get_playhead_position_px() - target_visual_offset)

        horizontal_bar.setValue(target_scroll)