from __future__ import annotations

import random
import time

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Services            import Player
from System.Common              import Constants
from System.Interface.Animation import LoomEngine

# Scale Controller

class ScaleController(QObject):
    zoom_changed               = pyqtSignal(float)
    scale_started              = pyqtSignal()
    scale_updated              = pyqtSignal()
    scale_finished             = pyqtSignal()
    tile_requested             = pyqtSignal(int)
    view_synchronized          = pyqtSignal()
    tooltip_requested          = pyqtSignal(str)
    vertical_scale_changed     = pyqtSignal(float)
    animation_state_changed    = pyqtSignal(bool)
    scroll_to_anchor_requested = pyqtSignal(float, float)
    viewport_update_requested  = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.px_per_sec             = 300.0 * (Constants.current_settings["default_scaling_percent"] / 100.0)
        self.target_px_per_sec      = self.px_per_sec
        self.scale_anim_active      = False
        self.waveform_fade_opacity  = 1.0
        self.waveform_fade_start    = 0.0
        self.scale_anim_anchor_ms   = 0.0
        self.scale_anim_anchor_view = 0.0
        self.vertical_zoom          = 1.0
        self.target_vertical_zoom   = 1.0
        self.vertical_anim_active   = False

        self.vertical_zoom_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "vertical_zoom",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_vertical_zoom_changed
        )

        self.px_per_sec_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "px_per_sec",
            base_value = self.px_per_sec,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_px_per_sec_changed
        )

        self.tile_fade_alphas  = {}
        self.tile_fade_handles = {}

    # State Dispatch

    def emit_zoom_animation_state(self) -> None:
        self.animation_state_changed.emit(self.scale_anim_active or self.vertical_anim_active)

    # Vertical Dimensions

    def setup_initial_vertical_scale(self, track_count: int) -> None:
        if track_count <= 12:
            initial_zoom = 1.0

        else:
            initial_zoom = max(0.45, min(1.0, 12.0 / float(track_count)))

        self.target_vertical_zoom = initial_zoom
        self.vertical_zoom        = initial_zoom
        self.vertical_anim_active = False

        self.vertical_zoom_handle.stop_targeting()
        self.vertical_zoom_handle.set_base(initial_zoom)

    @property
    def row_height(self) -> float:
        return max(14.0, min(120.0, 40.0 * self.vertical_zoom))

    @property
    def box_height(self) -> float:
        return max(10.0, min(100.0, 32.0 * self.vertical_zoom))

    @property
    def box_spacing(self) -> float:
        return max(1.0, min(8.0, 3.0 * self.vertical_zoom))

    def zoom_vertical(self, delta: float) -> None:
        new_target = max(0.30, min(2.50, self.target_vertical_zoom + delta))

        if abs(new_target - self.target_vertical_zoom) < 0.0001:
            return

        self.target_vertical_zoom = new_target

        if not self.vertical_anim_active:
            self.vertical_anim_active = True
            self.emit_zoom_animation_state()

        self.vertical_zoom_handle.set_target(
            value                      = new_target,
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def reset_vertical_zoom(self) -> None:
        self.zoom_vertical(1.0 - self.target_vertical_zoom)

    def on_vertical_zoom_changed(self, value: float) -> None:
        self.vertical_zoom = float(value)

        if self.vertical_anim_active:
            percentage = int(round(self.vertical_zoom * 100.0))
            self.tooltip_requested.emit(f"Vertical zoom: {percentage}%")

        animation_finished = abs(self.target_vertical_zoom - self.vertical_zoom) < 0.0001

        if animation_finished:
            self.vertical_zoom        = self.target_vertical_zoom
            self.vertical_anim_active = False

        self.vertical_scale_changed.emit(self.vertical_zoom)
        self.viewport_update_requested.emit()

        if animation_finished:
            self.emit_zoom_animation_state()

    # Horizontal Scaling

    def scale_view(
            self,
            delta:               float,
            duration_sec:        float,
            viewport_width_px:   float,
            current_scroll_x_px: float,
            anchor_viewport_x:   float | None = None
        ) -> None:

        fit_px_per_sec     = viewport_width_px / max(0.001, duration_sec)
        minimum_px_per_sec = max(fit_px_per_sec, 20.0)
        new_target         = max(minimum_px_per_sec, self.target_px_per_sec + delta)

        if self.target_px_per_sec == new_target:
            return

        magnitude = abs(new_target - self.target_px_per_sec)

        self.target_px_per_sec = new_target
        self.zoom_changed.emit(magnitude)

        if not self.scale_anim_active:
            resolved_anchor_x = anchor_viewport_x if anchor_viewport_x is not None else viewport_width_px / 2.0

            scene_anchor_px             = current_scroll_x_px + resolved_anchor_x
            self.scale_anim_anchor_ms   = (scene_anchor_px / self.px_per_sec) * 1000.0
            self.scale_anim_anchor_view = resolved_anchor_x

            self.tile_fade_alphas.clear()

        self.start_horizontal_scale_animation(new_target)

    def zoom_to_selection(
            self,
            selected_items:    list[object],
            total_duration_ms: float,
            viewport_width:    float,
            current_scroll_px: float,
            max_scroll_px:     float = 0.0
        ) -> None:

        if not selected_items:
            Player.ui_player.play_sound(
                name     = f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                lock_tag = "warning_zoom_selection"
            )

            self.tooltip_requested.emit("No glyphs selected.")
            
            return

        fit_px_per_sec  = viewport_width / (total_duration_ms / 1000.0) if total_duration_ms > 0 else 20.0
        minimum_scaling = max(fit_px_per_sec, 20.0)

        min_start_ms    = min(item.start_ms for item in selected_items)
        max_end_ms      = max(item.start_ms + item.duration_ms for item in selected_items)
        duration_ms     = max(10.0, float(max_end_ms - min_start_ms))

        usable_width_px = max(50.0, viewport_width - 120.0)
        target_scaling  = usable_width_px / (duration_ms / 1000.0)
        target_scaling  = max(minimum_scaling, min(3000.0, target_scaling))

        center_ms            = min_start_ms + (duration_ms / 2.0)
        target_scroll        = round((center_ms / 1000.0) * target_scaling - viewport_width / 2.0)
        expected_scroll      = max(0.0, min(max_scroll_px, float(target_scroll))) if max_scroll_px > 0.0 else max(0.0, float(target_scroll))
        scale_matches        = abs(self.px_per_sec - target_scaling) < 0.5
        scroll_matches       = abs(current_scroll_px - expected_scroll) <= 2.0
        is_already_targeting = abs(self.target_px_per_sec - target_scaling) < 0.5

        if (scale_matches and scroll_matches) or (self.scale_anim_active and is_already_targeting):
            Player.ui_player.play_sound(
                name     = f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                lock_tag = "warning_already_zoomed"
            )
            
            self.tooltip_requested.emit("Already zoomed to selection.")
            
            return

        self.target_px_per_sec      = target_scaling
        self.scale_anim_anchor_ms   = center_ms
        self.scale_anim_anchor_view = viewport_width / 2.0

        self.start_horizontal_scale_animation(target_scaling)

    def zoom_to_fit(
            self,
            total_duration_ms: float,
            viewport_width:    float,
            current_scroll_px: float
        ) -> None:

        if total_duration_ms <= 0.0:
            return

        total_duration_sec   = total_duration_ms / 1000.0
        target_scaling       = max(viewport_width / total_duration_sec, 20.0)
        scale_matches        = abs(self.px_per_sec - target_scaling) < 0.5
        scroll_matches       = current_scroll_px <= 2.0
        is_already_targeting = abs(self.target_px_per_sec - target_scaling) < 0.5

        if (scale_matches and scroll_matches) or (self.scale_anim_active and is_already_targeting):
            Player.ui_player.play_sound(
                name     = f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                lock_tag = "warning_already_zoomed"
            )
            
            self.tooltip_requested.emit("Already zoomed to fit.")
            
            return

        self.target_px_per_sec      = target_scaling
        self.scale_anim_anchor_ms   = total_duration_ms / 2.0
        self.scale_anim_anchor_view = viewport_width / 2.0
        self.start_horizontal_scale_animation(target_scaling)

    # Tile Fade Management

    def handle_tile_ready(
            self,
            tile_index: int,
            is_null:    bool
        ) -> None:

        if is_null or self.scale_anim_active:
            return

        self.tile_fade_alphas[tile_index] = 0.0
        handle                            = self.tile_fade_handles.get(tile_index)

        if handle is None:
            handle = LoomEngine.ui_engine.bind(
                owner      = self,
                name       = f"tile_fade_{tile_index}",
                base_value = 0.0,
                mix_mode   = LoomEngine.MixMode.REPLACE,
                on_change  = lambda alpha, index = tile_index: self.on_tile_fade_updated(index, alpha)
            )
            
            self.tile_fade_handles[tile_index] = handle

        handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 180,
            easing_function            = LoomEngine.Easing.ease_out_quad,
            multiply_duration_by_speed = False,
            finished                   = lambda index = tile_index: self.on_tile_fade_finished(index)
        )

    def on_tile_fade_updated(
            self,
            tile_index: int,
            alpha:      float
        ) -> None:

        self.tile_fade_alphas[tile_index] = float(alpha)
        self.viewport_update_requested.emit()

    def on_tile_fade_finished(self, tile_index: int) -> None:
        self.tile_fade_alphas.pop(tile_index, None)

        handle = self.tile_fade_handles.pop(tile_index, None)

        if handle is not None:
            handle.release()

        self.viewport_update_requested.emit()

    # Animation Steps

    def start_horizontal_scale_animation(self, target_scaling: float) -> None:
        self.clear_tile_fades()

        if not self.scale_anim_active:
            self.scale_started.emit()
            self.waveform_fade_opacity = 1.0
            self.waveform_fade_start   = time.perf_counter()

        self.scale_anim_active = True
        self.emit_zoom_animation_state()

        self.px_per_sec_handle.play_curve(
            keyframes                  = [(0.0, float(self.px_per_sec)), (1.0, float(target_scaling))],
            duration_ms                = 240,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_scale_animation_finished
        )

    def on_px_per_sec_changed(self, value: float) -> None:
        if not self.scale_anim_active:
            return

        self.px_per_sec = float(value)
        fade_progress   = min(1.0, (time.perf_counter() - self.waveform_fade_start) / 0.18)
        self.waveform_fade_opacity = 1.0 - fade_progress

        self.scroll_to_anchor_requested.emit(self.scale_anim_anchor_ms, self.scale_anim_anchor_view)
        self.scale_updated.emit()
        self.viewport_update_requested.emit()

    def on_scale_animation_finished(self) -> None:
        self.px_per_sec            = self.target_px_per_sec
        self.scale_anim_active     = False
        self.waveform_fade_opacity = 0.0

        self.emit_zoom_animation_state()
        self.scroll_to_anchor_requested.emit(self.scale_anim_anchor_ms, self.scale_anim_anchor_view)
        self.scale_finished.emit()
        self.view_synchronized.emit()
        self.viewport_update_requested.emit()

    def clear_tile_fades(self) -> None:
        for handle in list(self.tile_fade_handles.values()):
            handle.stop()
            handle.release()

        self.tile_fade_handles.clear()
        self.tile_fade_alphas.clear()

    # Cleanup

    def cleanup(self) -> None:
        self.px_per_sec_handle.stop()
        self.vertical_zoom_handle.stop_targeting()
        self.clear_tile_fades()

        self.scale_anim_active    = False
        self.vertical_anim_active = False

        self.emit_zoom_animation_state()
        self.waveform_fade_opacity = 1.0
        self.tile_fade_alphas.clear()