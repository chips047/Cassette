from __future__ import annotations

import copy

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Interface import Widgets
from System.Services  import ProjectSaver

from .. import Actions

class GlyphDragController(QObject):
    action_pushed               = pyqtSignal(object)
    tooltip_requested           = pyqtSignal(str)
    drag_state_changed          = pyqtSignal(bool)
    glyph_drag_progress         = pyqtSignal(str, float)
    scene_rect_requested        = pyqtSignal()
    glyph_moved_or_resized      = pyqtSignal(str)
    occlusion_refresh_requested = pyqtSignal()

    def __init__(
            self,
            glyph_controller,
            parent: QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.glyph_controller    = glyph_controller
        self.composition         = None
        self.drag_session        = {}
        self.temp_before_state   = {}
        self.current_drag_mode   = None
        self.drag_changes_marked = False

    # Properties

    @property
    def is_dragging(self) -> bool:
        return bool(self.drag_session)

    # Lifecycle

    def set_composition(self, composition: ProjectSaver.Composition | None) -> None:
        self.composition = composition

    def cleanup(self) -> None:
        self.reset_drag_state()
        self.composition = None

    # Drag Operations

    def reset_drag_state(self) -> None:
        self.drag_session.clear()
        self.temp_before_state.clear()

        self.current_drag_mode   = None
        self.drag_changes_marked = False

    def finish_drag_session(self) -> None:
        self.reset_drag_state()

        if self.composition and self.composition.batching_mode:
            self.composition.stop_batching()

        self.drag_state_changed.emit(False)

    def mark_drag_items_dirty(self) -> None:
        if self.drag_changes_marked:
            return

        for item in self.drag_session:
            self.composition.glyphs.mark_dirty(item.glyph_id)

        self.drag_changes_marked = True

    @staticmethod
    def apply_drag_to_glyph(
            target_data:       dict,
            initial:           dict,
            delta_ms:          float,
            mode:              str,
            audio_duration_ms: float
        ) -> int:

        initial_start    = initial["start"]
        initial_duration = initial["duration"]

        if mode == "move":
            new_start = max(0, initial_start + delta_ms)

            if audio_duration_ms > 0:
                new_start = min(new_start, max(0, int(audio_duration_ms) - initial_duration))

            new_start            = int(new_start)
            target_data["start"] = new_start
            
            return new_start

        if mode == "resize_right":
            new_duration = max(10, initial_duration + delta_ms)

            if audio_duration_ms > 0:
                new_duration = min(new_duration, max(10, int(audio_duration_ms) - initial_start))

            new_duration            = int(new_duration)
            target_data["duration"] = new_duration
            
            return new_duration

        if mode == "resize_left":
            original_end_ms = initial_start + initial_duration
            new_start       = int(max(0, min(initial_start + delta_ms, original_end_ms - 10)))
            new_duration    = original_end_ms - new_start

            target_data["start"]    = new_start
            target_data["duration"] = new_duration
            
            return new_duration

        return 0

    def finalize_moved_glyphs(self, after_state: dict) -> None:
        for glyph_identifier, glyph_data in after_state.items():
            if not glyph_data.get("video") or glyph_data["duration"] == self.temp_before_state[glyph_identifier]["duration"]:
                continue

            self.composition.start_video_expansion(glyph_identifier, glyph_data)

        self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, self.temp_before_state, after_state))
        self.scene_rect_requested.emit()

    def restore_drag_session_items(self) -> None:
        if not self.drag_session or not self.temp_before_state:
            return

        self.composition.update_bunch_of_glyphs(self.temp_before_state)

        for item in self.drag_session:
            item.update_geometry(animate_movement = True)

    def start_drag(self) -> None:
        if not self.composition:
            return

        self.reset_drag_state()
        selected_glyph_items = self.glyph_controller.get_selected_glyph_items()

        if not selected_glyph_items:
            return

        self.drag_state_changed.emit(True)
        self.composition.start_batching()

        for item in selected_glyph_items:
            self.drag_session[item] = {
                "start":    item.start_ms,
                "duration": item.duration_ms
            }

            glyph_data = self.composition.get_glyph(item.glyph_id)

            if glyph_data is not None:
                self.temp_before_state[item.glyph_id] = copy.deepcopy(glyph_data)

    def update_drag_state(
            self,
            delta_ms:          float,
            mode:              str,
            active_item:       Widgets.GlyphItem,
            audio_duration_ms: float
        ) -> None:

        if not self.composition:
            return

        popup_text             = ""
        self.current_drag_mode = mode
        self.glyph_drag_progress.emit(mode, delta_ms)
        
        self.mark_drag_items_dirty()

        for item, initial in self.drag_session.items():
            target_data = self.composition.get_glyph(item.glyph_id)

            if target_data is None:
                continue

            value_to_show = self.apply_drag_to_glyph(
                target_data,
                initial,
                delta_ms,
                mode,
                audio_duration_ms
            )

            if item == active_item:
                popup_text = f"{value_to_show} ms"

            if not item.is_occluded:
                item.update_drag_geometry()

        if popup_text:
            self.tooltip_requested.emit(popup_text)

    def end_drag(self) -> None:
        if not self.composition:
            return

        try:
            if not self.drag_session:
                return

            after_state = {
                item.glyph_id: copy.deepcopy(data)
                for item in self.drag_session
                if (data := self.composition.get_glyph(item.glyph_id)) is not None
            }

            actually_moved = any(
                after_state.get(glyph_identifier) != self.temp_before_state.get(glyph_identifier)
                for glyph_identifier in after_state
            )

            if actually_moved:
                self.finalize_moved_glyphs(after_state)

            drag_mode = self.current_drag_mode
            self.occlusion_refresh_requested.emit()

            if actually_moved and drag_mode:
                self.glyph_moved_or_resized.emit(drag_mode)

        finally:
            self.finish_drag_session()

    def cancel_drag(self) -> None:
        if not self.composition:
            return

        has_drag_session  = bool(self.drag_session)
        has_keyframe_drag = any(item.fade_is_dragging for item in self.glyph_controller.glyph_items.values())

        if not has_drag_session and not has_keyframe_drag:
            return

        self.restore_drag_session_items()

        for item in self.glyph_controller.glyph_items.values():
            item.reset_interaction_state()

        self.finish_drag_session()