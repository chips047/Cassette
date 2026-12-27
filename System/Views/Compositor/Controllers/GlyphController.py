from __future__ import annotations

import copy
import random

from PyQt6.QtWidgets import QGraphicsScene

from PyQt6.QtCore import (
    QTimer,
    QObject,
    pyqtSignal
)

from System.Common import (
    Styles,
    Constants
)

from System.Services import (
    Player,
    ProjectSaver
)

from System.Interface import (
    Timing,
    Widgets
)

from .. import Actions
from .OcclusionController import OcclusionController

class GlyphController(QObject):
    glyph_spawned               = pyqtSignal()
    glyph_deleted               = pyqtSignal()
    action_pushed               = pyqtSignal(object)
    elements_changed            = pyqtSignal()
    tooltip_requested           = pyqtSignal(str)
    selection_changed           = pyqtSignal()
    occlusion_updated           = pyqtSignal()
    hovered_item_changed        = pyqtSignal(object)
    scene_rect_requested        = pyqtSignal()
    stack_toggle_requested      = pyqtSignal(int)
    stack_outside_click_pressed = pyqtSignal(int)

    def __init__(
            self,
            scene:     QGraphicsScene,
            conductor,
            parent:    QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.scene          = scene
        self.conductor      = conductor
        self.composition    = None

        self.copied_data    = []
        self.glyph_items    = {}
        self.glyph_item_set = set()
        self.caching_active = True

        self.hovered_item   = None

        self.hover_timer = Timing.Timer(
            interval    = 1000,
            callback    = self.on_hover_timeout,
            single_shot = True,
            parent      = self
        )

        self.occlusion_controller        = OcclusionController()
        self.pending_occlusion_tracks    = set()
        self.occlusion_refresh_scheduled = False
        self.bulk_selection_depth        = 0
        self.active_scene_ids            = set()
        self.pinned_glyph_ids            = set()
        self.track_row_map               = {}
        self.geometry_version            = 0
        self.last_cull_signature         = None

    # Lifecycle

    def set_composition(self, composition: ProjectSaver.Composition | None) -> None:
        self.composition = composition

        if composition is None:
            self.track_row_map = {}
            return

        device = Constants.DEVICES[composition.model]

        self.track_row_map = {
            track_name: row_index
            for row_index, track_name in enumerate(device.track_names)
        }

    def cleanup(self) -> None:
        self.clear_hovered_item()
        self.clear_glyphs()

        self.copied_data.clear()
        self.pending_occlusion_tracks.clear()
        self.track_row_map.clear()
        self.active_scene_ids.clear()
        self.pinned_glyph_ids.clear()

        self.occlusion_refresh_scheduled = False
        self.bulk_selection_depth        = 0
        self.caching_active              = True
        self.geometry_version            = 0
        self.last_cull_signature         = None
        self.composition                 = None

    # Hover Management

    def set_hovered_item(self, glyph_item: Widgets.GlyphItem) -> None:
        previous_item     = self.hovered_item
        self.hovered_item = glyph_item
        self.hover_timer.start()

        if previous_item is not glyph_item:
            self.hovered_item_changed.emit(glyph_item)

    def clear_hovered_item(self) -> None:
        if self.hovered_item is None:
            self.hover_timer.stop()
            return

        self.hovered_item = None
        self.hover_timer.stop()
        self.hovered_item_changed.emit(None)

    def on_hover_timeout(self) -> None:
        if not self.hovered_item or not self.composition:
            return

        glyph_data = self.composition.get_glyph(self.hovered_item.glyph_id)

        if glyph_data is None:
            return

        effect_name = f"Effect: {glyph_data['effect']['name']}" if "effect" in glyph_data else "No effect"
        brightness  = glyph_data.get("brightness", 0)

        information = [
            f"Start: {glyph_data['start']} ms",
            f"Duration: {glyph_data['duration']} ms",
            f"Brightness: {brightness}%",
            effect_name
        ]

        self.tooltip_requested.emit("\n".join(information))

    # Selection Queries

    def get_selected_glyph_items(self) -> list[Widgets.GlyphItem]:
        valid_items = self.glyph_item_set

        return [
            glyph_item
            for glyph_item in self.scene.selectedItems()
            if glyph_item in valid_items
        ]

    def get_selected_glyph_ids(self) -> list[int]:
        return [glyph_item.glyph_id for glyph_item in self.get_selected_glyph_items()]

    def select_all_on_same_track(self) -> None:
        selected_items = self.get_selected_glyph_items()

        if not selected_items:
            return

        target_track     = selected_items[0].track
        saved_index_mode = self.scene.itemIndexMethod()

        self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.begin_bulk_selection()

        try:
            for glyph_item in self.glyph_items.values():
                should_select = glyph_item.track == target_track

                if should_select:
                    self.ensure_item_in_scene_visible(glyph_item)

                glyph_item.setSelected(should_select)

        finally:
            self.scene.setItemIndexMethod(saved_index_mode)
            self.end_bulk_selection()

    def select_all_glyphs(self) -> None:
        saved_index_mode = self.scene.itemIndexMethod()
        self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.begin_bulk_selection()

        try:
            for glyph_item in self.glyph_items.values():
                self.ensure_item_in_scene_visible(glyph_item)
                glyph_item.setSelected(True)

        finally:
            self.scene.setItemIndexMethod(saved_index_mode)
            self.end_bulk_selection()

    def begin_bulk_selection(self) -> None:
        self.bulk_selection_depth += 1

    def end_bulk_selection(self) -> None:
        if self.bulk_selection_depth == 0:
            return

        self.bulk_selection_depth -= 1

        if self.bulk_selection_depth > 0:
            return

        self.pending_occlusion_tracks.clear()
        self.refresh_all_occlusion()
        self.selection_changed.emit()

    def clear_selection(self) -> None:
        if not self.scene.selectedItems():
            return

        self.begin_bulk_selection()

        try:
            self.scene.clearSelection()

        finally:
            self.end_bulk_selection()

    # Glyph Items Lifecycle

    def get_maximum_z_by_track(self) -> dict[str, float]:
        maximum_z_by_track = {}

        for existing_item in self.glyph_items.values():
            track_name  = existing_item.track
            z_value     = existing_item.zValue()
            current_max = maximum_z_by_track.get(track_name, 0.0)

            if z_value > current_max:
                maximum_z_by_track[track_name] = z_value

        return maximum_z_by_track

    def create_single_glyph_item(
            self,
            glyph_identifier:   int,
            maximum_z_by_track: dict[str, float],
            set_selected:       bool,
            animate_spawn:      bool,
            stagger_spawn:      bool
        ) -> None:

        spawn_delay_ms = random.randint(100, 600) if (animate_spawn and stagger_spawn) else 0
        glyph_item     = Widgets.GlyphItem(
            glyph_identifier,
            self.conductor,
            animate_spawn,
            spawn_delay_ms
        )

        glyph_item.geometry_version        = self.geometry_version
        self.glyph_items[glyph_identifier] = glyph_item

        self.glyph_item_set.add(glyph_item)

        if not stagger_spawn:
            track_name                     = glyph_item.track
            next_z                         = maximum_z_by_track.get(track_name, 0.0) + 1.0
            maximum_z_by_track[track_name] = next_z

            glyph_item.setZValue(next_z)

        if not self.caching_active:
            glyph_item.set_caching_active(False)

        if set_selected:
            self.pinned_glyph_ids.add(glyph_identifier)
            self.ensure_item_in_scene_visible(glyph_item)
            glyph_item.was_clicked = True
            glyph_item.setSelected(True)

    def create_glyph_items(
            self,
            glyph_ids:       list[int],
            reset_selection: bool = True,
            set_selected:    bool = True,
            animate_spawn:   bool = True,
            stagger_spawn:   bool = False
        ) -> None:

        if reset_selection:
            self.clear_selection()

        maximum_z_by_track = {} if stagger_spawn else self.get_maximum_z_by_track()
        saved_index_mode   = None

        if set_selected and len(glyph_ids) > 1:
            saved_index_mode = self.scene.itemIndexMethod()
            self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)

        try:
            for glyph_identifier in glyph_ids:
                self.create_single_glyph_item(
                    glyph_identifier,
                    maximum_z_by_track,
                    set_selected,
                    animate_spawn,
                    stagger_spawn
                )

        finally:
            if saved_index_mode is not None:
                self.scene.setItemIndexMethod(saved_index_mode)

        self.refresh_all_occlusion()
        self.selection_changed.emit()

    def collect_deleted_glyph_batch(self, glyph_identifiers: list[int]) -> tuple[dict, set[str]]:
        deleted_batch   = {}
        affected_tracks = set()

        for glyph_identifier in glyph_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data:
                continue

            deleted_batch[glyph_identifier] = copy.deepcopy(glyph_data)
            affected_tracks.add(glyph_data["track"])

        return deleted_batch, affected_tracks

    def remove_deleted_glyph_items(self, glyph_identifiers: list[int]) -> None:
        deleted_items = []

        for glyph_identifier in glyph_identifiers:
            glyph_item = self.glyph_items.pop(glyph_identifier, None)

            if glyph_item is None:
                continue

            self.glyph_item_set.discard(glyph_item)
            self.active_scene_ids.discard(glyph_identifier)
            self.pinned_glyph_ids.discard(glyph_identifier)
            
            deleted_items.append(glyph_item)

        saved_index_mode = None

        if len(deleted_items) > 64:
            saved_index_mode = self.scene.itemIndexMethod()
            self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)

        try:
            for glyph_item in deleted_items:
                glyph_item.remove_glyph()

        finally:
            if saved_index_mode is not None:
                self.scene.setItemIndexMethod(saved_index_mode)

    def delete_glyphs(
            self,
            glyph_ids: list[int],
            push_undo: bool = True
        ) -> None:

        if not glyph_ids or not self.composition:
            return

        deleted_batch, affected_tracks = self.collect_deleted_glyph_batch(glyph_ids)

        self.remove_deleted_glyph_items(glyph_ids)
        self.composition.delete_glyphs(glyph_ids)

        if push_undo and deleted_batch:
            self.action_pushed.emit(Actions.ActionDelete(self, deleted_batch))

        self.glyph_deleted.emit()
        self.elements_changed.emit()

        for track_identifier in affected_tracks:
            self.refresh_occlusion_for_track(track_identifier)

    def delete_selected_glyphs(self, lock_sound: bool = False) -> None:
        selected_items = self.get_selected_glyph_items()

        if not selected_items:
            return

        pan      = self.conductor.calculate_viewport_pan_for_items(selected_items)
        lock_tag = "glyph_deletion" if lock_sound else None

        self.delete_glyphs([item.glyph_id for item in selected_items])

        Player.ui_player.play_sound(
            name        = "Controls/Glyphs/Delete",
            pan         = pan,
            setting_key = "glyph_deletion_sound",
            lock_tag    = lock_tag
        )

    def update_glyphs(
            self,
            glyph_ids:        dict[int, dict] | list[int] | None = None,
            animate_movement: bool                               = False
        ) -> None:

        if glyph_ids:
            for glyph_identifier in glyph_ids:
                glyph_item = self.glyph_items.get(glyph_identifier)

                if glyph_item is None:
                    continue

                if glyph_identifier in self.active_scene_ids or animate_movement:
                    glyph_item.update_geometry(animate_movement = animate_movement)

                else:
                    glyph_item.geometry_version = -1

            return

        self.geometry_version += 1

        for glyph_id in list(self.active_scene_ids):
            glyph_item = self.glyph_items.get(glyph_id)

            if glyph_item is not None and not glyph_item.is_occluded:
                glyph_item.update_geometry(animate_movement = animate_movement)

    def update_all_glyphs(self, animate_movement: bool = False) -> None:
        self.update_glyphs(animate_movement = animate_movement)

    def clear_glyphs(self) -> None:
        saved_index_mode = self.scene.itemIndexMethod()
        self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)

        try:
            for glyph_item in self.glyph_items.values():
                glyph_item.remove_glyph(False)

        finally:
            self.scene.setItemIndexMethod(saved_index_mode)

        self.glyph_items.clear()
        self.glyph_item_set.clear()
        self.active_scene_ids.clear()
        self.pinned_glyph_ids.clear()
        self.last_cull_signature = None
        self.occlusion_controller.clear()
        self.elements_changed.emit()

    def set_caching_active(self, active: bool) -> None:
        self.caching_active = active

        for glyph_id in list(self.active_scene_ids):
            glyph_item = self.glyph_items.get(glyph_id)

            if glyph_item is not None and not glyph_item.is_occluded:
                glyph_item.set_caching_active(active)

    def trigger_pending_spawns(self) -> None:
        for glyph_id in list(self.active_scene_ids):
            glyph_item = self.glyph_items.get(glyph_id)

            if glyph_item is not None:
                glyph_item.start_pending_spawn()

        for glyph_item in self.glyph_items.values():
            if glyph_item.has_pending_spawn:
                glyph_item.cancel_pending_spawn()

    # Spawning And Navigation

    def spawn_glyph_at(
            self,
            track_name:        str,
            start_ms:          int,
            audio_duration_ms: float
        ) -> None:

        if not self.composition or track_name not in self.composition.track_names:
            return

        remaining_time  = max(0, int(audio_duration_ms - start_ms)) if audio_duration_ms > 0 else self.composition.duration_ms
        actual_duration = min(self.composition.duration_ms, remaining_time)

        if actual_duration <= 0:
            return

        new_identifier, new_glyph_data = self.composition.new_glyph(
            track_name,
            start_ms,
            actual_duration
        )

        self.create_glyph_items([new_identifier])
        self.action_pushed.emit(Actions.ActionAdd(self, {new_identifier: new_glyph_data}))

        self.composition.syncer.pulse_track(track_name)
        self.glyph_spawned.emit()
        self.elements_changed.emit()

    def get_ordered_glyph_entries(self) -> list[tuple[int, int, Widgets.GlyphItem]]:
        return sorted(
            (
                (glyph_data["start"], glyph_identifier, glyph_item)
                for glyph_identifier, glyph_item in self.glyph_items.items()
                if (glyph_data := self.composition.get_glyph(glyph_identifier)) is not None
            ),
            key = lambda entry: (entry[0], entry[1])
        )

    def resolve_navigation_target_index(
            self,
            ordered_glyphs:      list[tuple[int, int, Widgets.GlyphItem]],
            direction:           int,
            current_playhead_ms: float
        ) -> int | None:

        selected_identifiers = set(self.get_selected_glyph_ids())

        if selected_identifiers:
            selected_positions = [
                index
                for index, (_, glyph_identifier, _) in enumerate(ordered_glyphs)
                if glyph_identifier in selected_identifiers
            ]

            if selected_positions:
                return (
                    max(selected_positions) + 1
                    if direction > 0
                    else min(selected_positions) - 1
                )

        candidates = [
            index
            for index, (start_ms, _, _) in enumerate(ordered_glyphs)
            if (start_ms > current_playhead_ms if direction > 0 else start_ms < current_playhead_ms)
        ]

        if not candidates:
            return None

        return candidates[0] if direction > 0 else candidates[-1]

    def navigate_glyph(
            self,
            direction:           int,
            current_playhead_ms: float
        ) -> int | None:

        if not self.composition:
            return None

        ordered_glyphs = self.get_ordered_glyph_entries()

        if not ordered_glyphs:
            return None

        target_index = self.resolve_navigation_target_index(
            ordered_glyphs,
            direction,
            current_playhead_ms
        )

        if target_index is None or not (0 <= target_index < len(ordered_glyphs)):
            return None

        start_ms, _, target_item = ordered_glyphs[target_index]

        self.clear_selection()
        self.ensure_item_in_scene_visible(target_item)

        target_item.setSelected(True)

        pan   = self.conductor.calculate_viewport_pan_for_ms(float(start_ms))
        speed = self.conductor.calculate_track_pitch(
            target_item.track,
            1.1 if direction > 0 else 0.9
        )

        Player.ui_player.play_sound(
            name        = "Controls/Playhead/Move",
            speed       = speed,
            pan         = pan,
            setting_key = "playhead_sounds"
        )

        return start_ms

    # Clipboard

    def play_copy_feedback(self, selected_glyph_items: list[Widgets.GlyphItem]) -> None:
        pan = self.conductor.calculate_viewport_pan_for_items(selected_glyph_items)

        Player.ui_player.play_sound(
            name        = "Controls/Glyphs/Copy",
            pan         = pan,
            setting_key = "glyph_copy_sound"
        )

        for glyph_item in selected_glyph_items:
            glyph_item.copy_feedback_animation()

    def copy_glyphs(self, feedback: bool = True) -> None:
        if not self.composition:
            return

        selected_glyph_items = self.get_selected_glyph_items()

        self.copied_data     = [
            copy.deepcopy(glyph_data)
            for glyph_item in selected_glyph_items
            if (glyph_data := self.composition.get_glyph(glyph_item.glyph_id))
        ]

        if feedback and self.copied_data:
            self.play_copy_feedback(selected_glyph_items)

    def cut_glyphs(self) -> None:
        self.copy_glyphs(feedback = False)
        self.delete_selected_glyphs()

    def duplicate_selected_glyphs(
            self,
            current_anchor_ms: float,
            audio_duration_ms: float
        ) -> None:

        self.copy_glyphs(feedback = False)

        self.paste_glyphs(
            current_anchor_ms = current_anchor_ms,
            audio_duration_ms = audio_duration_ms
        )

    def spawn_pasted_glyphs(
            self,
            time_offset:       int,
            audio_duration_ms: float
        ) -> tuple[list[int], dict]:

        new_added_glyphs = {}
        new_identifiers  = []

        self.composition.start_batching()

        try:
            for glyph_data in self.copied_data:
                result         = self.composition.copy_glyph(glyph_data, time_offset, audio_duration_ms)
                new_identifier = result[0]

                if new_identifier is None:
                    continue

                new_identifiers.append(new_identifier)
                new_added_glyphs[new_identifier] = result[1]

        finally:
            self.composition.stop_batching()

        return new_identifiers, new_added_glyphs

    def paste_glyphs(
            self,
            target_start_ms:   int | None = None,
            current_anchor_ms: float      = 0.0,
            audio_duration_ms: float      = 0.0
        ) -> None:

        if not self.copied_data or not self.composition:
            return

        anchor_ms       = float(target_start_ms) if target_start_ms is not None else current_anchor_ms
        copied_start_ms = min(glyph_data["start"] for glyph_data in self.copied_data)
        time_offset     = int(anchor_ms - copied_start_ms)

        self.clear_selection()
        new_identifiers, new_added_glyphs = self.spawn_pasted_glyphs(time_offset, audio_duration_ms)

        if not new_identifiers:
            return

        pan = self.conductor.calculate_viewport_pan_for_ms(anchor_ms)

        self.create_glyph_items(new_identifiers, reset_selection = False)

        Player.ui_player.play_sound(
            name        = "Controls/Glyphs/Duplicate",
            pan         = pan,
            setting_key = "glyph_duplication_sound"
        )
        
        self.action_pushed.emit(Actions.ActionAdd(self, new_added_glyphs))
        self.elements_changed.emit()

    # Viewport Visibility

    def is_item_in_viewport(self, glyph_item: Widgets.GlyphItem) -> bool:
        if not self.composition:
            return False

        conductor  = self.conductor
        px_per_sec = float(conductor.px_per_sec)

        if px_per_sec <= 0.0:
            return False

        viewport_width  = float(conductor.viewport().width())
        viewport_height = float(conductor.viewport().height())

        if viewport_width <= 0.0 or viewport_height <= 0.0:
            return False

        glyph_data = self.composition.glyphs.get(glyph_item.glyph_id)

        if glyph_data is None:
            return False

        margin_px     = 120.0
        scroll_x      = float(conductor.horizontalScrollBar().value())
        scroll_y      = float(conductor.verticalScrollBar().value())
        view_left_ms  = max(0.0, ((scroll_x - margin_px) / px_per_sec) * 1000.0)
        view_right_ms = ((scroll_x + viewport_width + margin_px) / px_per_sec) * 1000.0
        start_ms      = float(glyph_data["start"])
        end_ms        = start_ms + float(glyph_data["duration"])

        if end_ms < view_left_ms or start_ms > view_right_ms:
            return False

        row_index = self.track_row_map.get(glyph_data["track"])

        if row_index is None:
            return False

        row_height  = float(conductor.row_height)
        box_height  = float(conductor.box_height)
        box_spacing = float(conductor.box_spacing)
        top_header  = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height) + box_spacing
        row_stride  = row_height + box_spacing
        item_top_y  = top_header + float(row_index) * row_stride + (row_height - box_height) * 0.5
        item_bot_y  = item_top_y + box_height

        return item_bot_y >= (scroll_y - margin_px) and item_top_y <= (scroll_y + viewport_height + margin_px)

    def ensure_item_in_scene_visible(self, glyph_item: Widgets.GlyphItem) -> None:
        if glyph_item.caching_enabled != self.caching_active:
            glyph_item.set_caching_active(self.caching_active)

        if glyph_item.geometry_version != self.geometry_version and not glyph_item.is_despawning:
            glyph_item.update_geometry(animate_movement = False)

        if glyph_item.scene() is None:
            self.scene.addItem(glyph_item)

        if not glyph_item.isVisible():
            glyph_item.setVisible(True)

        self.active_scene_ids.add(glyph_item.glyph_id)

    def update_viewport_visibility(self, force: bool = False) -> None:
        if not self.composition or not self.glyph_items:
            return

        conductor  = self.conductor
        px_per_sec = float(conductor.px_per_sec)

        if px_per_sec <= 0.0:
            return

        viewport_width  = float(conductor.viewport().width())
        viewport_height = float(conductor.viewport().height())

        if viewport_width <= 0.0 or viewport_height <= 0.0:
            return

        scroll_x    = float(conductor.horizontalScrollBar().value())
        scroll_y    = float(conductor.verticalScrollBar().value())
        row_height  = float(conductor.row_height)
        box_height  = float(conductor.box_height)
        box_spacing = float(conductor.box_spacing)

        signature = (
            int(scroll_x),
            int(scroll_y),
            int(viewport_width),
            int(viewport_height),
            round(px_per_sec, 2),
            round(row_height, 2),
            self.geometry_version
        )

        if not force and signature == self.last_cull_signature:
            return

        self.last_cull_signature = signature

        margin_px       = 120.0
        view_left_ms    = max(0.0, ((scroll_x - margin_px) / px_per_sec) * 1000.0)
        view_right_ms   = ((scroll_x + viewport_width + margin_px) / px_per_sec) * 1000.0
        view_top_y      = scroll_y - margin_px
        view_bottom_y   = scroll_y + viewport_height + margin_px

        top_header      = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height) + box_spacing
        row_stride      = row_height + box_spacing
        offset_y        = (row_height - box_height) * 0.5
        track_names     = self.composition.track_names

        start_row       = max(0, int((view_top_y - top_header - offset_y - box_height) // row_stride))
        end_row         = min(len(track_names), int((view_bottom_y - top_header - offset_y) // row_stride) + 2)
        in_viewport_ids = set()
        occlusion       = self.occlusion_controller

        for row_index in range(start_row, end_row):
            occlusion.query_visible_glyph_ids(
                track_names[row_index],
                view_left_ms,
                view_right_ms,
                in_viewport_ids
            )

        desired_visible = in_viewport_ids | self.pinned_glyph_ids
        expanded_stack  = occlusion.expanded_stack

        if expanded_stack:
            desired_visible.update(expanded_stack)

        to_hide = self.active_scene_ids - desired_visible
        to_show = desired_visible - self.active_scene_ids

        if not to_hide and not to_show:
            return

        scene            = self.scene
        glyph_items      = self.glyph_items
        saved_index_mode = None

        if len(to_hide) + len(to_show) > 64:
            saved_index_mode = scene.itemIndexMethod()
            scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)

        try:
            for glyph_id in to_hide:
                glyph_item = glyph_items.get(glyph_id)

                if glyph_item is None:
                    self.active_scene_ids.discard(glyph_id)
                    continue

                glyph_item.in_viewport = False

                if glyph_item.should_stay_in_scene():
                    continue

                if glyph_item.isVisible():
                    glyph_item.setVisible(False)

                if glyph_item.scene() is not None:
                    scene.removeItem(glyph_item)

                self.active_scene_ids.discard(glyph_id)

            for glyph_id in to_show:
                glyph_item = glyph_items.get(glyph_id)

                if glyph_item is None:
                    continue

                glyph_item.in_viewport = glyph_id in in_viewport_ids
                
                self.ensure_item_in_scene_visible(glyph_item)

        finally:
            if saved_index_mode is not None:
                scene.setItemIndexMethod(saved_index_mode)

    # Occlusion Updates

    def refresh_occlusion_for_track(
            self,
            track_index:      str,
            defer_scene_sync: bool = False
        ) -> None:

        if not self.composition:
            return

        glyphs         = self.composition.glyphs
        items_on_track = [
            glyph_item
            for glyph_identifier, glyph_item in self.glyph_items.items()
            if (glyph_data := glyphs.get(glyph_identifier)) is not None and glyph_data["track"] == track_index
        ]

        self.occlusion_controller.update_track_occlusion(
            track_index,
            items_on_track,
            glyphs_data      = glyphs,
            defer_scene_sync = defer_scene_sync
        )

        if not defer_scene_sync:
            self.update_viewport_visibility(force = True)
            self.occlusion_updated.emit()

    def schedule_occlusion_refresh_for_track(self, track_index: str) -> None:
        if self.bulk_selection_depth > 0:
            return

        self.pending_occlusion_tracks.add(track_index)

        if self.occlusion_refresh_scheduled:
            return

        self.occlusion_refresh_scheduled = True
        QTimer.singleShot(0, self.flush_pending_occlusion_refreshes)

    def flush_pending_occlusion_refreshes(self) -> None:
        self.occlusion_refresh_scheduled = False

        if self.bulk_selection_depth > 0:
            return

        track_indices                 = self.pending_occlusion_tracks
        self.pending_occlusion_tracks = set()

        for track_index in track_indices:
            self.refresh_occlusion_for_track(track_index, defer_scene_sync = True)

        self.update_viewport_visibility(force = True)
        self.occlusion_updated.emit()

    def refresh_all_occlusion(self) -> None:
        if not self.composition:
            return

        glyphs               = self.composition.glyphs
        glyph_items_by_track = {}

        for glyph_identifier, glyph_item in self.glyph_items.items():
            glyph_data = glyphs.get(glyph_identifier)

            if glyph_data is not None:
                glyph_items_by_track.setdefault(glyph_data["track"], []).append(glyph_item)

        for track_identifier in self.composition.track_names:
            self.occlusion_controller.update_track_occlusion(
                track_identifier,
                glyph_items_by_track.get(track_identifier, []),
                glyphs_data      = glyphs,
                defer_scene_sync = True
            )

        self.update_viewport_visibility(force = True)
        self.occlusion_updated.emit()