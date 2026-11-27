from __future__ import annotations

import random
import time

from PyQt6.QtGui import (
    QCursor,
    QPixmap
)

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Common              import Constants
from System.Services            import Player
from System.Interface.Animation import LoomEngine

from .. import Timeline

# Scale Controller Class

class ScaleController(QObject):
    zoom_changed            = pyqtSignal(float)
    scale_started           = pyqtSignal()
    scale_finished          = pyqtSignal()
    scale_updated           = pyqtSignal()
    view_synchronized       = pyqtSignal()
    animation_state_changed = pyqtSignal(bool)
    vertical_scale_changed  = pyqtSignal(float)

    def __init__(self, conductor: Timeline.ScrollableContent) -> None:
        super().__init__(conductor)

        self.conductor = conductor

        self.px_per_sec             = 300 * (Constants.current_settings["default_scaling_percent"] / 100.0)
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

        self.tile_fade_alphas:           dict[int, float]                     = {}
        self.tile_fade_handles:          dict[int, LoomEngine.PropertyHandle] = {}

    # Cache State Dispatch

    def emit_zoom_animation_state(self) -> None:
        self.animation_state_changed.emit(self.scale_anim_active or self.vertical_anim_active)

    # Vertical Dimensions

    def setup_initial_vertical_scale(self) -> None:
        track_count = len(self.conductor.track_names)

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

        if not self.vertical_anim_active:
            self.apply_vertical_scale()
            return

        percentage = int(round(self.vertical_zoom * 100.0))

        self.conductor.tooltip.show_tooltip_at(
            f"Vertical zoom: {percentage}%",
            plan_hide          = True,
            attach_to_selected = False
        )

        animation_finished = abs(self.target_vertical_zoom - self.vertical_zoom) < 0.0001

        if animation_finished:
            self.vertical_zoom        = self.target_vertical_zoom
            self.vertical_anim_active = False

        self.apply_vertical_scale()

        if animation_finished:
            self.emit_zoom_animation_state()

    def apply_vertical_scale(self) -> None:
        self.conductor.update_scene_rect()

        if self.conductor.glyph_controller:
            self.conductor.glyph_controller.update_all_glyphs(animate_movement = False)

        self.vertical_scale_changed.emit(self.vertical_zoom)
        self.conductor.viewport().update()

    # Scaling

    def scale_view(
            self,
            delta:             float        = 0.0,
            force_update:      bool         = False,
            anchor_viewport_x: float | None = None
        ) -> None:

        if not self.conductor.total_content_width:
            return

        viewport_width = self.conductor.viewport().width()
        current_scroll = self.conductor.horizontalScrollBar().value()

        duration_sec       = max(self.conductor.playback_manager.duration_ms / 1000.0, 0.001)
        fit_px_per_sec     = viewport_width / duration_sec
        minimum_px_per_sec = max(fit_px_per_sec, 20.0)
        new_target         = max(minimum_px_per_sec, self.target_px_per_sec + delta)

        if self.target_px_per_sec == new_target and not force_update:
            return

        magnitude = abs(new_target - self.target_px_per_sec)

        self.target_px_per_sec = new_target
        self.zoom_changed.emit(magnitude)

        if not self.scale_anim_active:
            resolved_anchor_x = anchor_viewport_x

            if resolved_anchor_x is None:
                mouse_local = self.conductor.viewport().mapFromGlobal(QCursor.pos())

                if 0 <= mouse_local.x() <= viewport_width:
                    resolved_anchor_x = float(mouse_local.x())

                else:
                    resolved_anchor_x = viewport_width / 2.0

            scene_anchor_px             = current_scroll + resolved_anchor_x
            self.scale_anim_anchor_ms   = (scene_anchor_px / self.px_per_sec) * 1000.0
            self.scale_anim_anchor_view = resolved_anchor_x

            self.tile_fade_alphas.clear()

        self.start_horizontal_scale_animation(new_target)

    def zoom_to_selection(self) -> None:
        selected_items = self.conductor.scene.selectedItems()

        if not selected_items:
            warning_index = random.randint(1, 4)

            Player.ui_player.play_sound(
                f"Alerts/Warnings/Warning{warning_index}",
                lock_tag = "warning_zoom_selection"
            )

            self.conductor.tooltip.show_tooltip_at(
                "No glyphs selected.",
                plan_hide          = True,
                attach_to_selected = False
            )

            return

        total_duration_ms = self.conductor.playback_manager.duration_ms
        viewport_width    = float(self.conductor.viewport().width())
        fit_px_per_sec    = viewport_width / (total_duration_ms / 1000.0) if total_duration_ms > 0 else 20.0
        minimum_scaling   = max(fit_px_per_sec, 20.0)

        min_start_ms = min(item.start_ms for item in selected_items)
        max_end_ms   = max(item.start_ms + item.duration_ms for item in selected_items)
        duration_ms  = max(10.0, float(max_end_ms - min_start_ms))

        padding_px      = 120.0
        usable_width_px = max(50.0, viewport_width - padding_px)

        target_scaling = usable_width_px / (duration_ms / 1000.0)
        target_scaling = max(minimum_scaling, min(3000.0, target_scaling))

        center_ms = min_start_ms + (duration_ms / 2.0)

        current_scroll       = float(self.conductor.horizontalScrollBar().value())
        target_scroll        = round((center_ms / 1000.0) * target_scaling - viewport_width / 2.0)
        maximum_scroll       = float(self.conductor.horizontalScrollBar().maximum())
        expected_scroll      = max(0.0, min(maximum_scroll, float(target_scroll)))

        scale_matches        = abs(self.px_per_sec - target_scaling) < 0.5
        scroll_matches       = abs(current_scroll - expected_scroll) <= 2.0
        is_already_targeting = abs(self.target_px_per_sec - target_scaling) < 0.5

        if (scale_matches and scroll_matches) or (self.scale_anim_active and is_already_targeting):
            warning_index = random.randint(1, 4)

            Player.ui_player.play_sound(
                f"Alerts/Warnings/Warning{warning_index}",
                lock_tag = "warning_already_zoomed"
            )

            self.conductor.tooltip.show_tooltip_at(
                "Already zoomed to selection.",
                plan_hide          = True,
                attach_to_selected = False
            )

            return

        self.target_px_per_sec      = target_scaling
        self.scale_anim_anchor_ms   = center_ms
        self.scale_anim_anchor_view = viewport_width / 2.0

        self.start_horizontal_scale_animation(target_scaling)

    def zoom_to_fit(self) -> None:
        total_duration_ms = self.conductor.playback_manager.duration_ms

        if total_duration_ms <= 0.0:
            return

        viewport_width     = float(self.conductor.viewport().width())
        total_duration_sec = total_duration_ms / 1000.0
        target_scaling     = max(viewport_width / total_duration_sec, 20.0)

        current_scroll       = float(self.conductor.horizontalScrollBar().value())
        scale_matches        = abs(self.px_per_sec - target_scaling) < 0.5
        scroll_matches       = current_scroll <= 2.0
        is_already_targeting = abs(self.target_px_per_sec - target_scaling) < 0.5

        if (scale_matches and scroll_matches) or (self.scale_anim_active and is_already_targeting):
            warning_index = random.randint(1, 4)

            Player.ui_player.play_sound(
                f"Alerts/Warnings/Warning{warning_index}",
                lock_tag = "warning_already_zoomed"
            )

            self.conductor.tooltip.show_tooltip_at(
                "Already zoomed to fit.",
                plan_hide          = True,
                attach_to_selected = False
            )

            return

        self.target_px_per_sec      = target_scaling
        self.scale_anim_anchor_ms   = total_duration_ms / 2.0
        self.scale_anim_anchor_view = viewport_width / 2.0
        self.start_horizontal_scale_animation(target_scaling)

    def on_tile_ready(
            self,
            tile_index: int,
            pixmap:     QPixmap
        ) -> None:

        if pixmap.isNull():
            return

        if self.scale_anim_active:
            return

        self.tile_fade_alphas[tile_index] = 0.0
        handle = self.tile_fade_handles.get(tile_index)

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

    # Animation Updates

    def apply_intermediate_scale(self, current_playhead_ms: float) -> None:
        self.conductor.update_scene_rect()
        self.synchronize_view_after_scale(current_playhead_ms)
        self.scale_updated.emit()
        self.conductor.viewport().update()

    def finish_scale_change(self, current_playhead_ms: float) -> None:
        self.tile_fade_alphas.clear()
        self.waveform_fade_opacity = 0.0

        self.conductor.update_scene_rect()
        self.synchronize_view_after_scale(current_playhead_ms)

        self.scale_finished.emit()
        self.conductor.viewport().update()

    def synchronize_view_after_scale(self, current_playhead_ms: float) -> None:
        self.update_scroll_to_anchor()
        self.conductor.set_playhead_position_ms(current_playhead_ms)
        self.view_synchronized.emit()

        if not self.conductor.playback_manager.is_playing:
            self.update_scroll_to_anchor()
            self.conductor.set_playhead_position_ms(current_playhead_ms)

    def update_scroll_to_anchor(self) -> None:
        new_anchor_scene_px = (self.scale_anim_anchor_ms / 1000.0) * self.px_per_sec
        new_scroll_value    = round(new_anchor_scene_px - self.scale_anim_anchor_view)

        self.conductor.horizontalScrollBar().setValue(new_scroll_value)

    def start_horizontal_scale_animation(self, target_scaling: float) -> None:
        self.clear_tile_fades()

        if not self.scale_anim_active:
            self.scale_started.emit()
            self.waveform_fade_opacity = 1.0
            self.waveform_fade_start = time.perf_counter()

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

        current_playhead_ms = self.conductor.get_playhead_position_ms()
        self.px_per_sec = float(value)
        fade_progress = min(
            1.0,
            (time.perf_counter() - self.waveform_fade_start) / 0.18
        )
        self.waveform_fade_opacity = 1.0 - fade_progress

        self.apply_intermediate_scale(current_playhead_ms)

    def on_scale_animation_finished(self) -> None:
        current_playhead_ms = self.conductor.get_playhead_position_ms()
        self.px_per_sec = self.target_px_per_sec
        self.scale_anim_active = False
        self.waveform_fade_opacity = 0.0

        self.emit_zoom_animation_state()
        self.finish_scale_change(current_playhead_ms)

    def clear_tile_fades(self) -> None:
        for handle in list(self.tile_fade_handles.values()):
            handle.stop()
            handle.release()

        self.tile_fade_handles.clear()
        self.tile_fade_alphas.clear()

    def on_tile_fade_updated(
            self,
            tile_index: int,
            alpha:      float
        ) -> None:

        self.tile_fade_alphas[tile_index] = float(alpha)
        self.conductor.viewport().update()

    def on_tile_fade_finished(self, tile_index: int) -> None:
        self.tile_fade_alphas.pop(tile_index, None)

        handle = self.tile_fade_handles.pop(tile_index, None)
        if handle is not None:
            handle.release()

        self.conductor.viewport().update()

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