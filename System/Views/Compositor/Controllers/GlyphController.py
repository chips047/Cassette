from __future__ import annotations

import copy
import random

from PyQt6.QtWidgets import QGraphicsScene

from PyQt6.QtCore import (
    QTimer,
    QObject,
    pyqtSignal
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

        self.scene       = scene
        self.conductor   = conductor
        self.composition = None

        self.copied_data    = []
        self.glyph_items    = {}
        self.caching_active = True

        self.hovered_item = None
        self.hover_timer  = Timing.Timer(
            interval    = 1000,
            callback    = self.on_hover_timeout,
            single_shot = True,
            parent      = self
        )

        self.occlusion_controller        = OcclusionController()
        self.pending_occlusion_tracks    = set()
        self.occlusion_refresh_scheduled = False
        self.bulk_selection_depth        = 0

    # Lifecycle

    def set_composition(
            self,
            composition: ProjectSaver.Composition | None
        ) -> None:

        self.composition = composition

    def cleanup(self) -> None:
        self.clear_hovered_item()
        self.clear_glyphs()

        self.copied_data.clear()
        self.pending_occlusion_tracks.clear()

        self.occlusion_refresh_scheduled = False
        self.bulk_selection_depth        = 0
        self.caching_active              = True
        self.composition                 = None

    # Hover Management

    def set_hovered_item(self, item: Widgets.GlyphItem) -> None:
        self.hovered_item = item
        self.hover_timer.start()

    def clear_hovered_item(self) -> None:
        self.hovered_item = None
        self.hover_timer.stop()

    def on_hover_timeout(self) -> None:
        if not self.hovered_item or not self.composition:
            return

        glyph = self.composition.get_glyph(self.hovered_item.glyph_id)

        if glyph is None:
            return

        effect_name = f"Effect: {glyph['effect']['name']}" if "effect" in glyph else "No effect"
        brightness  = glyph.get("brightness", 0)

        info = [
            f"Start: {glyph['start']} ms",
            f"Duration: {glyph['duration']} ms",
            f"Brightness: {brightness}%",
            effect_name
        ]

        self.tooltip_requested.emit("\n".join(info))

    # Selection Queries

    def get_selected_glyph_items(self) -> list[Widgets.GlyphItem]:
        valid_items = set(self.glyph_items.values())

        return [
            item for item in self.scene.selectedItems()
            if item in valid_items
        ]

    def get_selected_glyph_ids(self) -> list[int]:
        return [item.glyph_id for item in self.get_selected_glyph_items()]

    def select_all_on_same_track(self) -> None:
        selected = self.get_selected_glyph_items()

        if not selected:
            return

        target_track = selected[0].track
        self.begin_bulk_selection()

        try:
            for item in self.glyph_items.values():
                item.setSelected(item.track == target_track)

        finally:
            self.end_bulk_selection()

    def select_all_glyphs(self) -> None:
        self.begin_bulk_selection()

        try:
            for item in self.glyph_items.values():
                item.setSelected(True)

        finally:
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

        maximum_z_by_track = {}

        if not stagger_spawn:
            for existing in self.glyph_items.values():
                track_name  = existing.track
                z_value     = existing.zValue()
                current_max = maximum_z_by_track.get(track_name, 0.0)

                if z_value > current_max:
                    maximum_z_by_track[track_name] = z_value

        for glyph_id in glyph_ids:
            spawn_delay_ms = random.randint(100, 600) if (animate_spawn and stagger_spawn) else 0
            item           = Widgets.GlyphItem(glyph_id, self.conductor, animate_spawn, spawn_delay_ms)

            self.glyph_items[glyph_id] = item
            self.scene.addItem(item)

            if not stagger_spawn:
                next_z                         = maximum_z_by_track.get(item.track, 0.0) + 1.0
                maximum_z_by_track[item.track] = next_z
                item.setZValue(next_z)

            item.stack_toggle_requested.connect(self.stack_toggle_requested.emit)
            item.stack_outside_click_pressed.connect(self.stack_outside_click_pressed.emit)

            if not self.caching_active:
                item.set_caching_active(False)

            if set_selected:
                item.was_clicked = True
                item.setSelected(True)

            item.update()

        self.refresh_all_occlusion()
        self.selection_changed.emit()

    def delete_glyphs(
            self,
            glyph_ids: list[int],
            push_undo: bool = True
        ) -> None:

        if not glyph_ids or not self.composition:
            return

        deleted_batch   = {}
        affected_tracks = set()

        for glyph_id in glyph_ids:
            data = self.composition.get_glyph(glyph_id)

            if data:
                deleted_batch[glyph_id] = copy.deepcopy(data)
                affected_tracks.add(data["track"])

        deleted_items = [self.glyph_items.pop(glyph_id, None) for glyph_id in glyph_ids]

        for item in deleted_items:
            if item:
                item.remove_glyph()

        self.composition.delete_glyphs(glyph_ids)

        if push_undo and deleted_batch:
            self.action_pushed.emit(Actions.ActionDelete(self, deleted_batch))

        self.glyph_deleted.emit()
        self.elements_changed.emit()

        for track in affected_tracks:
            self.refresh_occlusion_for_track(track)

    def delete_selected_glyphs(self) -> None:
        self.delete_glyphs(self.get_selected_glyph_ids())

    def update_glyphs(
            self,
            glyph_ids:        dict[int, dict] | list[int] | None = None,
            animate_movement: bool                               = False
        ) -> None:

        if glyph_ids:
            for glyph_id in glyph_ids:
                if glyph_id in self.glyph_items:
                    self.glyph_items[glyph_id].update_geometry(animate_movement = animate_movement)

            return

        for glyph in self.glyph_items.values():
            glyph.update_geometry(animate_movement = animate_movement)

    def update_all_glyphs(self, animate_movement: bool = False) -> None:
        self.update_glyphs(animate_movement = animate_movement)

    def clear_glyphs(self) -> None:
        for item in self.glyph_items.values():
            item.remove_glyph(False)

        self.glyph_items.clear()
        self.occlusion_controller.clear()
        self.elements_changed.emit()

    def set_caching_active(self, active: bool) -> None:
        self.caching_active = active

        for item in self.glyph_items.values():
            if not item.is_occluded:
                item.set_caching_active(active)

    def trigger_pending_spawns(self) -> None:
        for item in self.glyph_items.values():
            item.start_pending_spawn()

    # Spawning & Navigation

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

        new_id, new_data = self.composition.new_glyph(
            track_name,
            start_ms,
            actual_duration
        )

        self.create_glyph_items([new_id])
        self.action_pushed.emit(Actions.ActionAdd(self, {new_id: new_data}))

        self.composition.syncer.pulse_track(track_name)
        self.glyph_spawned.emit()
        self.elements_changed.emit()

    def navigate_glyph(
            self,
            direction:           int,
            current_playhead_ms: float
        ) -> int | None:

        if not self.composition:
            return None

        ordered_glyphs = sorted(
            (
                (glyph_data["start"], glyph_id, glyph_item)
                for glyph_id, glyph_item in self.glyph_items.items()
                if (glyph_data := self.composition.get_glyph(glyph_id)) is not None
            ),
            key = lambda entry: (entry[0], entry[1])
        )

        if not ordered_glyphs:
            return None

        selected_ids = set(self.get_selected_glyph_ids())

        if selected_ids:
            selected_positions = [
                index
                for index, (_, glyph_id, _) in enumerate(ordered_glyphs)
                if glyph_id in selected_ids
            ]

        else:
            selected_positions = []

        if selected_positions:
            target_index = (
                max(selected_positions) + 1
                if direction > 0
                else min(selected_positions) - 1
            )

        else:
            candidates = [
                index
                for index, (start, _, _) in enumerate(ordered_glyphs)
                if (start > current_playhead_ms if direction > 0 else start < current_playhead_ms)
            ]

            if not candidates:
                return None

            target_index = candidates[0] if direction > 0 else candidates[-1]

        if not (0 <= target_index < len(ordered_glyphs)):
            return None

        start_ms, _, target_item = ordered_glyphs[target_index]
        self.clear_selection()
        target_item.setSelected(True)

        Player.ui_player.play_sound(
            "Controls/Playhead/Move",
            speed       = 1.1 if direction > 0 else 0.9,
            setting_key = "playhead_sounds"
        )

        return start_ms

    # Clipboard

    def copy_glyphs(self) -> None:
        if not self.composition:
            return

        selected_glyph_items = self.get_selected_glyph_items()
        self.copied_data     = []

        for item in selected_glyph_items:
            data = self.composition.get_glyph(item.glyph_id)

            if data:
                self.copied_data.append(copy.deepcopy(data))

    def cut_glyphs(self) -> None:
        self.copy_glyphs()
        self.delete_selected_glyphs()

    def duplicate_selected_glyphs(
            self,
            current_anchor_ms: float,
            audio_duration_ms: float
        ) -> None:

        self.copy_glyphs()
        Player.ui_player.play_sound("Controls/Glyphs/Duplicate", setting_key = "glyph_duplication_sound")
        self.paste_glyphs(
            current_anchor_ms = current_anchor_ms,
            audio_duration_ms = audio_duration_ms
        )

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

        new_added_glyphs = {}
        new_ids          = []

        self.composition.start_batching()

        for glyph_data in self.copied_data:
            result = self.composition.copy_glyph(glyph_data, time_offset, audio_duration_ms)

            if (new_id := result[0]) is not None:
                new_ids.append(new_id)
                new_added_glyphs[new_id] = result[1]

        self.composition.stop_batching()

        if not new_ids:
            return

        self.create_glyph_items(new_ids, reset_selection = False)
        self.action_pushed.emit(Actions.ActionAdd(self, new_added_glyphs))
        self.elements_changed.emit()

    # Occlusion Updates

    def refresh_occlusion_for_track(self, track_index: str) -> None:
        if not self.composition:
            return

        items_on_track = [
            item for glyph_id, item in self.glyph_items.items()
            if (data := self.composition.get_glyph(glyph_id)) and data["track"] == track_index
        ]

        self.occlusion_controller.update_track_occlusion(track_index, items_on_track)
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
            self.refresh_occlusion_for_track(track_index)

    def refresh_all_occlusion(self) -> None:
        if not self.composition:
            return

        by_track = {}

        for glyph_id, item in self.glyph_items.items():
            data = self.composition.get_glyph(glyph_id)

            if data:
                by_track.setdefault(data["track"], []).append(item)

        for track_id in self.composition.track_names:
            self.occlusion_controller.update_track_occlusion(track_id, by_track.get(track_id, []))

        self.occlusion_updated.emit()