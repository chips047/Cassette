from __future__ import annotations

import copy
import os
import time
import random

from collections import deque

from loguru import logger

from PyQt6.QtCore import (
    QTimer,
    QObject,
    pyqtSignal
)

from System.Common import Constants

from System.Services import (
    Player,
    Haptics,
    GlyphEffects
)

from System.Interface import (
    Timing,
    Widgets,
    Windows
)

from System.Interface.Animation import LoomEngine
from .OcclusionController       import OcclusionController

from .. import (
    Actions,
    Timeline
)

# Glyph Controller Class

class GlyphController(QObject):
    elements_changed       = pyqtSignal()
    glyph_changed          = pyqtSignal(int)
    glyph_spawned          = pyqtSignal()
    glyph_moved_or_resized = pyqtSignal(str)
    glyph_drag_progress    = pyqtSignal(str, float)
    glyph_deleted          = pyqtSignal()
    glyph_property_changed = pyqtSignal(str)
    glyph_keyframe_edited  = pyqtSignal()
    glyph_keyframe_action  = pyqtSignal(str)
    drag_state_changed     = pyqtSignal(bool)

    def __init__(self, conductor: Timeline.ScrollableContent) -> None:
        super().__init__()

        self.conductor   = conductor
        self.composition = conductor.composition

        self.copied_data     = []
        self.glyph_items     = {}
        self.drag_session    = {}
        self.expanded_stack  = None
        self.caching_active  = True

        self.collapsing_stack    = []
        self.expand_animations   = []
        self.collapse_animations = []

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
        self.vertical_refusal_direction  = None

        self.undo_stack           = []
        self.redo_stack           = []
        self.is_processing        = False
        self.max_history          = 1000
        self.temp_before_state    = {}
        self.current_drag_mode    = None
        self.drag_changes_marked  = False
        self.nudge_before_state   = {}
        self.nudge_property_names = set()
        self.last_nudge_sound_at  = 0.0

        self.nudge_commit_timer = Timing.Timer(
            interval    = 220,
            callback    = self.finish_nudge_session,
            single_shot = True,
            parent      = self
        )

        self.undo_redo_history = deque(maxlen = 10)

    # Hover Management

    def set_hovered_item(self, item: object) -> None:
        self.hovered_item = item
        self.hover_timer.start()

    def clear_hovered_item(self) -> None:
        self.hovered_item = None
        self.hover_timer.stop()

    def on_hover_timeout(self) -> None:
        if not self.hovered_item:
            return

        self.conductor.tooltip.show_hover_tooltip(self.hovered_item)

    # Selection Management

    def get_selected_glyph_items(self) -> list[Widgets.GlyphItem]:
        if self.conductor.playback_manager.is_playing:
            return []

        valid_items = set(self.glyph_items.values())

        return [
            item for item in self.conductor.scene.selectedItems()
            if item in valid_items
        ]

    def get_selected_glyph_ids(self) -> list[int]:
        return [item.glyph_id for item in self.get_selected_glyph_items()]

    def select_all_on_same_track(self) -> None:
        if self.conductor.playback_manager.is_playing:
            return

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
        if self.conductor.playback_manager.is_playing:
            return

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

    def clear_selection(self) -> None:
        if not self.conductor.scene.selectedItems():
            return

        self.begin_bulk_selection()

        try:
            self.conductor.scene.clearSelection()

        finally:
            self.end_bulk_selection()

    # Modification and History

    def modify_selected_glyphs(
            self,
            property_name:  str,
            property_value: object
        ) -> None:

        selected_glyph_ids = self.get_selected_glyph_ids()

        if not selected_glyph_ids:
            return

        before_state          = {}
        after_state           = {}
        audio_duration_ms     = self.conductor.playback_manager.duration_ms
        animate_movement      = property_name in ("duration", "start", "track")
        removed_effects_count = 0
        device                = Constants.DEVICES[self.composition.model]

        for glyph_id in selected_glyph_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            if property_name == "duration":
                requested_duration = max(10, int(property_value))

                if audio_duration_ms <= 0:
                    resolved_value = requested_duration

                else:
                    maximum_duration = max(10, int(audio_duration_ms) - glyph_data["start"])
                    resolved_value   = min(maximum_duration, requested_duration)

                current_value = glyph_data["duration"]

            elif property_name in ("start", "track"):
                resolved_value = property_value
                current_value  = glyph_data[property_name]

            else:
                resolved_value = int(property_value) if property_name == "brightness" and property_value is not None else property_value
                current_value  = glyph_data.get(property_name)

            if current_value == resolved_value:
                continue

            before_state[glyph_id] = copy.deepcopy(glyph_data)

            updated_data                = copy.deepcopy(glyph_data)
            updated_data[property_name] = resolved_value

            if property_name == "track":
                if self.adapt_glyph_for_track_change(updated_data, str(resolved_value), device):
                    removed_effects_count += 1

            after_state[glyph_id] = updated_data

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.push_action(Actions.ActionModify(self, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)

            if property_name == "duration":
                for glyph_id, updated_glyph in after_state.items():
                    if updated_glyph.get("video"):
                        self.composition.start_video_expansion(glyph_id, updated_glyph)

            if property_name == "track":
                self.reconcile_expanded_stack_after_track_change(set(after_state))

            self.update_glyphs(after_state, animate_movement = animate_movement)

            self.elements_changed.emit()
            self.glyph_property_changed.emit(property_name)

            if property_name in ("start", "duration", "track"):
                self.refresh_stack_indicators(force = True)
                self.refresh_all_occlusion()

            if removed_effects_count > 0:
                self.conductor.tooltip.show_tooltip_at(
                    "Removed incompatible video or effect.",
                    plan_hide          = True,
                    attach_to_selected = True
                )

        finally:
            self.composition.stop_batching()

    def apply_effect_to_glyphs(
            self,
            effect_name:  str,
            settings:     dict,
            selected_ids: list[int]
        ) -> None:

        before_state = {}
        after_state  = {}

        for glyph_id in selected_ids:
            element = self.composition.get_glyph(glyph_id)

            if not element or element.get("video"):
                continue

            before_state[glyph_id] = copy.deepcopy(element)
            after_state[glyph_id]  = GlyphEffects.apply_visual_effect(element, effect_name, settings)

        if not after_state:
            return

        self.composition.update_bunch_of_glyphs(after_state)

        self.push_action(
            Actions.ActionModify(
                self,
                before_state,
                after_state
            )
        )

        self.update_glyphs(selected_ids)

    def apply_segments_to_glyphs(
            self,
            selected_ids: list[int],
            segments:     list[bool] | list[float]
        ) -> None:

        original_glyphs = {
            glyph_id: self.composition.get_glyph(glyph_id)
            for glyph_id in selected_ids
        }

        levels        = [round(max(0.0, min(1.0, float(value))), 3) for value in segments]
        turned_on     = [index for index, level in enumerate(levels) if level > 0.0]
        turned_levels = [levels[index] for index in turned_on]
        all_turned_on = len(turned_on) == len(levels) and all(level == 1.0 for level in turned_levels)
        all_binary    = all(level in (0.0, 1.0) for level in levels)

        before_state = {
            glyph_id: copy.deepcopy(original_glyphs[glyph_id])
            for glyph_id in selected_ids
        }
        after_state = {}
        had_video   = False

        for glyph_id in selected_ids:
            new_glyph = copy.deepcopy(original_glyphs[glyph_id])

            if "video" in new_glyph:
                new_glyph.pop("video", None)
                self.composition.cached_video_effects.pop(glyph_id, None)
                self.composition.video_event_starts.pop(glyph_id, None)
                had_video = True

            if all_turned_on:
                new_glyph.pop("segments", None)
                new_glyph.pop("segment_levels", None)

            elif all_binary:
                new_glyph["segments"] = turned_on
                new_glyph.pop("segment_levels", None)

            else:
                new_glyph["segments"]       = turned_on
                new_glyph["segment_levels"] = turned_levels

            after_state[glyph_id] = new_glyph

        first_id    = selected_ids[0]
        first_glyph = original_glyphs[first_id]
        device      = Constants.DEVICES[self.composition.model]

        available_effects, _ = GlyphEffects.get_effects_for_track(
            device,
            first_glyph["track"],
            has_custom_segments = not all_turned_on
        )

        reset_any_effect = False

        for glyph_id in selected_ids:
            effect_data = after_state[glyph_id].get("effect")
            effect_name = effect_data.get("name") if effect_data else None

            if effect_name and effect_name not in available_effects:
                after_state[glyph_id].pop("effect", None)
                reset_any_effect = True

        if reset_any_effect:
            Windows.ErrorWindow(
                "Effect has been reset",
                "Heads up: custom segmentation doesn't work with applied effect, so we reset the effect."
            ).exec()

        modified_before = {
            glyph_id: before_state[glyph_id]
            for glyph_id in selected_ids
            if before_state[glyph_id] != after_state[glyph_id]
        }

        modified_after = {
            glyph_id: after_state[glyph_id]
            for glyph_id in selected_ids
            if before_state[glyph_id] != after_state[glyph_id]
        }

        if not modified_after:
            return

        self.composition.update_bunch_of_glyphs(modified_after)

        self.push_action(
            Actions.ActionModify(self, modified_before, modified_after)
        )

        if had_video:
            self.composition.syncer.full_load(self.composition.glyphs)
            self.conductor.update_scene_rect()

        self.update_glyphs(selected_ids, animate_movement = had_video)

    def reset_selected_glyph_segments(self) -> None:
        selected_ids = self.get_selected_glyph_ids()

        if not selected_ids:
            return

        before_state = {}
        after_state  = {}

        for glyph_id in selected_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data or "segments" not in glyph_data:
                continue

            before_state[glyph_id] = copy.deepcopy(glyph_data)

            updated_glyph = copy.deepcopy(glyph_data)
            updated_glyph.pop("segments", None)
            updated_glyph.pop("segment_levels", None)
            after_state[glyph_id] = updated_glyph

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.push_action(Actions.ActionModify(self, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.update_glyphs(after_state)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("segments")

            Player.ui_player.play_sound(
                name        = "Alerts/Clicks/Toggle1",
                speed       = 0.85,
                setting_key = "other_glyph_sounds"
            )

        finally:
            self.composition.stop_batching()

    def shift_selected_glyph_segments(self, delta: int) -> None:
        device = Constants.DEVICES[self.composition.model]

        before_state        = {}
        after_state         = {}
        deleted_glyphs      = {}
        skipped_glyph_count = 0

        for glyph_id in self.get_selected_glyph_ids():
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            if "segments" not in glyph_data:
                skipped_glyph_count += 1
                continue

            segment_count = device.get_track_segment_count(glyph_data["track"])

            if not segment_count:
                skipped_glyph_count += 1
                continue

            existing_levels = glyph_data.get("segment_levels")
            has_levels      = existing_levels is not None and len(existing_levels) == len(glyph_data["segments"])

            if has_levels:
                shifted_pairs = [
                    (segment + delta, level)
                    for segment, level in zip(glyph_data["segments"], existing_levels)
                    if 0 <= segment + delta < segment_count
                ]
                shifted_segments = [pair[0] for pair in shifted_pairs]
                shifted_levels   = [pair[1] for pair in shifted_pairs]

            else:
                shifted_segments = [
                    segment + delta
                    for segment in glyph_data["segments"]
                    if 0 <= segment + delta < segment_count
                ]
                shifted_levels = None

            if shifted_segments == glyph_data["segments"] and shifted_segments:
                continue

            before_state[glyph_id] = copy.deepcopy(glyph_data)

            if shifted_segments:
                new_glyph_data             = copy.deepcopy(glyph_data)
                new_glyph_data["segments"] = shifted_segments

                if shifted_levels is not None and any(level < 0.999 for level in shifted_levels):
                    new_glyph_data["segment_levels"] = shifted_levels

                else:
                    new_glyph_data.pop("segment_levels", None)

                after_state[glyph_id] = new_glyph_data

            else:
                deleted_glyphs[glyph_id] = copy.deepcopy(glyph_data)

        if not before_state:
            if skipped_glyph_count:
                Player.ui_player.play_sound(
                    f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                    lock_tag = "warning_shift_segments"
                )
                self.conductor.tooltip.show_tooltip_at(
                    f"Cannot shift segments: {skipped_glyph_count} selected glyph"
                    f"{'s have' if skipped_glyph_count != 1 else ' has'} no segments to shift.",
                    plan_hide          = True,
                    attach_to_selected = True
                )

            return

        self.composition.start_batching()

        try:
            if after_state:
                self.composition.update_bunch_of_glyphs(after_state)
                self.update_glyphs(after_state, animate_movement = True)

            if deleted_glyphs:
                self.delete_glyphs(list(deleted_glyphs), push_undo = False)

            self.push_action(
                Actions.ActionSegmentShift(
                    self,
                    before_state,
                    after_state,
                    deleted_glyphs
                )
            )
            self.elements_changed.emit()
            self.glyph_property_changed.emit("segments")
            self.refresh_all_occlusion()

            if deleted_glyphs:
                direction_text = "right" if delta > 0 else "left"
                deleted_count  = len(deleted_glyphs)

                message = (
                    f"Deleted {deleted_count} glyph"
                    f"{'s' if deleted_count != 1 else ''}: shifting {direction_text} "
                    "removed all active segments."
                )

                Player.ui_player.play_sound(
                    "Controls/Glyphs/Delete",
                    setting_key = "glyph_deletion_sound"
                )

                if skipped_glyph_count:
                    Player.ui_player.play_sound(
                        f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                        lock_tag = "warning_shift_segments"
                    )
                    message += (
                        f" Skipped {skipped_glyph_count} selected glyph"
                        f"{'s' if skipped_glyph_count != 1 else ''} with no segments to shift."
                    )

                self.conductor.tooltip.show_tooltip_at(
                    message,
                    plan_hide          = True,
                    attach_to_selected = False
                )

            elif skipped_glyph_count:
                Player.ui_player.play_sound(
                    name        = "Alerts/Clicks/Toggle3",
                    speed       = 1.1 if delta > 0 else 0.9,
                    setting_key = "other_glyph_sounds"
                )
                Player.ui_player.play_sound(
                    f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                    lock_tag = "warning_shift_segments"
                )
                self.conductor.tooltip.show_tooltip_at(
                    f"Shifted segments for {len(after_state)} glyphs. Skipped "
                    f"{skipped_glyph_count} selected glyph"
                    f"{'s with' if skipped_glyph_count != 1 else ' with'} no segments to shift.",
                    plan_hide          = True,
                    attach_to_selected = True
                )

            else:
                Player.ui_player.play_sound(
                    name        = "Alerts/Clicks/Toggle3",
                    speed       = 1.1 if delta > 0 else 0.9,
                    setting_key = "other_glyph_sounds"
                )

                if len(after_state) == 1:
                    glyph_id      = next(iter(after_state))
                    item          = self.glyph_items.get(glyph_id)
                    segments_text = ", ".join(
                        str(segment + 1)
                        for segment in after_state[glyph_id]["segments"]
                    )

                    if item:
                        self.conductor.tooltip.show_tooltip_at(
                            f"Segments: {segments_text}",
                            item,
                            True
                        )

                else:
                    self.conductor.tooltip.show_tooltip_at(
                        f"Shifted segments for {len(after_state)} glyphs.",
                        plan_hide          = True,
                        attach_to_selected = True
                    )

        finally:
            self.composition.stop_batching()

    def adapt_glyph_for_track_change(
            self,
            updated_data: dict,
            target_track: str,
            device:       object
        ) -> bool:

        effect_removed = False

        if not device.is_master_track(target_track) and "video" in updated_data:
            updated_data.pop("video", None)
            effect_removed = True

        if device.is_matrix and not device.is_master_track(target_track):
            if "segments" in updated_data or "segment_levels" in updated_data:
                updated_data.pop("segments", None)
                updated_data.pop("segment_levels", None)
                effect_removed = True

        if "effect" in updated_data:
            effect_name          = updated_data["effect"]["name"]
            available_effects, _ = GlyphEffects.get_effects_for_track(
                device,
                target_track,
                has_custom_segments = "segments" in updated_data
            )

            if effect_name not in available_effects:
                updated_data.pop("effect", None)
                effect_removed = True

        target_segments_count = device.get_track_segment_count(target_track)

        if "segments" not in updated_data:
            return effect_removed

        if not target_segments_count:
            updated_data.pop("segments", None)
            updated_data.pop("segment_levels", None)

            return effect_removed

        existing_levels = updated_data.get("segment_levels")

        if existing_levels is not None and len(existing_levels) == len(updated_data["segments"]):
            filtered_pairs = [
                (segment, level)
                for segment, level in zip(updated_data["segments"], existing_levels)
                if segment < target_segments_count
            ]

            if not filtered_pairs:
                updated_data.pop("segments", None)
                updated_data.pop("segment_levels", None)

            else:
                updated_data["segments"] = [pair[0] for pair in filtered_pairs]
                filtered_levels          = [pair[1] for pair in filtered_pairs]

                if any(level < 0.999 for level in filtered_levels):
                    updated_data["segment_levels"] = filtered_levels

                else:
                    updated_data.pop("segment_levels", None)

        else:
            filtered_segments = [
                segment
                for segment in updated_data["segments"]
                if segment < target_segments_count
            ]

            if not filtered_segments:
                updated_data.pop("segments", None)

            else:
                updated_data["segments"] = filtered_segments

            updated_data.pop("segment_levels", None)

        return effect_removed

    def adjust_keyframes_brightness(
            self,
            keyframes: list[tuple[float, int]],
            delta:     int
        ) -> list[tuple[float, int]] | None:

        adjusted_keyframes = [
            (
                round(float(time_fraction), 2),
                max(0, min(100, int(round(float(brightness_value))) + delta))
            )
            for time_fraction, brightness_value in keyframes
        ]

        normalized_keyframes = [
            (
                round(float(time_fraction), 2),
                int(round(float(brightness_value)))
            )
            for time_fraction, brightness_value in keyframes
        ]

        if adjusted_keyframes == normalized_keyframes:
            return None

        return adjusted_keyframes

    def adjust_selected_brightness(self, delta: int) -> None:
        selected_glyph_identifiers = self.get_selected_glyph_ids()

        if not selected_glyph_identifiers:
            return

        before_state = {}
        after_state  = {}

        self.composition.start_batching()

        try:
            for glyph_identifier in selected_glyph_identifiers:
                glyph_data = self.composition.get_glyph(glyph_identifier)
                glyph_item = self.glyph_items.get(glyph_identifier)

                if not glyph_data:
                    continue

                if glyph_item and glyph_item.keyframes:
                    new_keyframes = self.adjust_keyframes_brightness(glyph_item.keyframes, delta)

                    if new_keyframes is None:
                        continue

                    before_state[glyph_identifier] = copy.deepcopy(glyph_data)

                    if "effect" in glyph_data and glyph_data["effect"]["name"] == "Fade":
                        effect_settings = glyph_data["effect"].get("settings", {})
                        new_settings    = {**effect_settings, "keyframes": new_keyframes}

                        after_state[glyph_identifier] = GlyphEffects.apply_visual_effect(
                            copy.deepcopy(glyph_data),
                            "Fade",
                            new_settings
                        )

                    elif "keyframes" in glyph_data:
                        after_state[glyph_identifier] = {
                            **copy.deepcopy(glyph_data),
                            "keyframes": new_keyframes
                        }

                elif "brightness" in glyph_data:
                    current_brightness = glyph_data["brightness"]
                    new_brightness     = max(0, min(100, current_brightness + delta))

                    if new_brightness == current_brightness:
                        continue

                    before_state[glyph_identifier] = copy.deepcopy(glyph_data)
                    after_state[glyph_identifier]  = {
                        **copy.deepcopy(glyph_data),
                        "brightness": new_brightness
                    }

            if after_state:
                self.push_action(Actions.ActionModify(self, before_state, after_state))
                self.composition.update_bunch_of_glyphs(after_state)
                self.update_glyphs(after_state)

                for glyph_id in after_state:
                    if item := self.glyph_items.get(glyph_id):
                        item.update()

                self.elements_changed.emit()
                self.glyph_property_changed.emit("brightness")

                direction_sound = "Up" if delta > 0 else "Down"
                target_sound    = f"Controls/Glyphs/Brightness{direction_sound}"

                Player.ui_player.play_sound(target_sound, setting_key = "brightness_adjustment_sounds")

                delta_prefix = "+" if delta > 0 else ""

                if len(after_state) == 1:
                    target_glyph_id = next(iter(after_state))
                    item_ref        = self.glyph_items[target_glyph_id]
                    target_data     = after_state[target_glyph_id]

                    if item_ref.keyframes:
                        tooltip_message = f"Keyframes: {delta_prefix}{delta}%"

                    else:
                        tooltip_message = f"Brightness: {target_data.get('brightness', 100)}%"

                    self.conductor.tooltip.show_tooltip_at(
                        tooltip_message,
                        item_ref,
                        True
                    )

                else:
                    last_glyph_id = selected_glyph_identifiers[-1]
                    item_ref      = self.glyph_items.get(last_glyph_id)

                    if item_ref:
                        tooltip_message = f"Brightness: {delta_prefix}{delta}% ({len(after_state)} glyphs)"
                        self.conductor.tooltip.show_tooltip_at(
                            tooltip_message,
                            item_ref,
                            True
                        )

        finally:
            self.composition.stop_batching()

    def push_action(
            self,
            action: Actions.ActionAdd | Actions.ActionModify | Actions.ActionDelete | Actions.ActionSegmentShift | Actions.EditFadeKeyframesCommand
        ) -> None:

        if isinstance(action, Actions.ActionModify) and action.glyphs_before_modify == action.glyphs_after_modify:
            return

        self.undo_stack.append(action)
        self.redo_stack.clear()

        if len(self.undo_stack) > self.max_history:
            self.undo_stack.pop(0)

    def undo(self) -> None:
        if not self.undo_stack:
            self.conductor.tooltip.show_tooltip_at("Nothing to undo.", plan_hide = True, attach_to_selected = False)
            return

        is_pingpong = self.check_indecisive_pingpong("undo")

        if self.is_processing:
            return

        self.finish_nudge_session()
        self.cancel_drag()
        self.is_processing = True

        try:
            action = self.undo_stack.pop()
            action.undo()
            self.redo_stack.append(action)
            self.elements_changed.emit()

            if not is_pingpong:
                detail = action.get_description()
                self.conductor.tooltip.show_tooltip_at(f"Undo {detail}", plan_hide = True)

        finally:
            self.refresh_all_occlusion()
            self.is_processing = False
            self.conductor.update()

    def redo(self) -> None:
        if not self.redo_stack:
            self.conductor.tooltip.show_tooltip_at("Nothing to redo.", plan_hide = True, attach_to_selected = False)
            return

        is_pingpong = self.check_indecisive_pingpong("redo")

        if self.is_processing:
            return

        self.finish_nudge_session()
        self.cancel_drag()
        self.is_processing = True

        try:
            action = self.redo_stack.pop()
            action.redo()
            self.undo_stack.append(action)
            self.elements_changed.emit()

            if not is_pingpong:
                detail = action.get_description()
                self.conductor.tooltip.show_tooltip_at(f"Redo {detail}", plan_hide = True)

        finally:
            self.refresh_all_occlusion()
            self.is_processing = False
            self.conductor.update()

    # Glyph Management

    def begin_nudge_session(self, selected_glyph_ids: list[int]) -> None:
        if not self.nudge_before_state:
            self.nudge_before_state = {
                glyph_id: copy.deepcopy(glyph_data)
                for glyph_id in selected_glyph_ids
                if (glyph_data := self.composition.get_glyph(glyph_id)) is not None
            }
            self.nudge_property_names.clear()
            self.composition.start_batching()

        self.nudge_commit_timer.start()

    def finish_nudge_session(self) -> None:
        if self.nudge_commit_timer.isActive():
            self.nudge_commit_timer.stop()

        if not self.nudge_before_state:
            return

        before_state   = self.nudge_before_state
        property_names = set(self.nudge_property_names)

        self.nudge_before_state   = {}
        self.nudge_property_names.clear()

        after_state = {
            glyph_id: copy.deepcopy(glyph_data)
            for glyph_id in before_state
            if (glyph_data := self.composition.get_glyph(glyph_id)) is not None
        }

        changed_before = {
            glyph_id: before_state[glyph_id]
            for glyph_id in after_state
            if before_state[glyph_id] != after_state[glyph_id]
        }

        changed_after = {
            glyph_id: after_state[glyph_id]
            for glyph_id in after_state
            if before_state[glyph_id] != after_state[glyph_id]
        }

        try:
            if changed_after:
                self.push_action(Actions.ActionModify(self, changed_before, changed_after))

                if "duration" in property_names:
                    for glyph_id, updated_glyph in changed_after.items():
                        if updated_glyph.get("video"):
                            self.composition.start_video_expansion(glyph_id, updated_glyph)

        finally:
            if self.composition.batching_mode:
                self.composition.stop_batching()

        if not changed_after:
            return

        self.elements_changed.emit()

        for property_name in property_names:
            self.glyph_property_changed.emit(property_name)

        self.refresh_stack_indicators(force = True)
        self.refresh_all_occlusion()

    def play_nudge_sound(self, speed: float) -> None:
        now = time.monotonic()

        if now - self.last_nudge_sound_at < 0.055:
            return

        self.last_nudge_sound_at = now

        Player.ui_player.play_sound(
            name        = "Alerts/Clicks/Toggle3",
            speed       = speed,
            setting_key = "other_glyph_sounds"
        )

    def nudge_selected_glyphs_horizontal(self, delta_ms: int) -> None:
        selected_glyph_ids = self.get_selected_glyph_ids()

        if not selected_glyph_ids:
            return

        self.begin_nudge_session(selected_glyph_ids)

        audio_duration_ms = self.conductor.playback_manager.duration_ms
        moved_glyph_ids   = []

        for glyph_id in selected_glyph_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            current_start = glyph_data["start"]
            duration      = glyph_data["duration"]
            new_start     = max(0, current_start + delta_ms)

            if delta_ms > 0 and audio_duration_ms > 0:
                max_start = max(current_start, int(audio_duration_ms) - duration)
                new_start = min(new_start, max_start)

            if new_start == current_start:
                continue

            glyph_data["start"] = int(new_start)
            self.composition.glyphs.mark_dirty(glyph_id)
            moved_glyph_ids.append(glyph_id)

        if not moved_glyph_ids:
            return

        self.nudge_property_names.add("start")
        self.update_glyphs(moved_glyph_ids, animate_movement = True)
        self.play_nudge_sound(1.1 if delta_ms > 0 else 0.9)

    def nudge_selected_glyphs_duration(self, delta_ms: int) -> None:
        selected_glyph_ids = self.get_selected_glyph_ids()

        if not selected_glyph_ids:
            return

        self.begin_nudge_session(selected_glyph_ids)

        audio_duration_ms = self.conductor.playback_manager.duration_ms
        resized_glyph_ids = []

        for glyph_id in selected_glyph_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            current_duration = glyph_data["duration"]
            current_start    = glyph_data["start"]
            new_duration     = max(10, current_duration + delta_ms)

            if delta_ms > 0 and audio_duration_ms > 0:
                max_duration = max(current_duration, int(audio_duration_ms) - current_start)
                new_duration = min(new_duration, max_duration)

            if new_duration == current_duration:
                continue

            glyph_data["duration"] = int(new_duration)
            self.composition.glyphs.mark_dirty(glyph_id)
            resized_glyph_ids.append(glyph_id)

        if not resized_glyph_ids:
            return

        self.nudge_property_names.add("duration")
        self.update_glyphs(resized_glyph_ids, animate_movement = True)
        self.play_nudge_sound(1.2 if delta_ms > 0 else 0.8)

    def align_selected_glyphs_to_playhead(self, align_end: bool) -> None:
        selected_glyph_ids = self.get_selected_glyph_ids()

        if not selected_glyph_ids:
            return

        playhead_ms       = int(round(self.conductor.get_playhead_position_ms()))
        audio_duration_ms = self.conductor.playback_manager.duration_ms

        if align_end and playhead_ms < 10:
            self.conductor.tooltip.show_tooltip_at(
                "Move the playhead to at least 10 ms to align glyph ends.",
                plan_hide          = True,
                attach_to_selected = False
            )
            return

        if not align_end and playhead_ms > audio_duration_ms - 10:
            self.conductor.tooltip.show_tooltip_at(
                "Move the playhead at least 10 ms before the end of the audio.",
                plan_hide          = True,
                attach_to_selected = False
            )
            return

        before_state = {}
        after_state  = {}

        for glyph_id in selected_glyph_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            if align_end:
                new_start    = min(glyph_data["start"], playhead_ms - 10)
                new_duration = playhead_ms - new_start

            else:
                old_end      = glyph_data["start"] + glyph_data["duration"]
                new_start    = playhead_ms
                new_duration = min(max(10, old_end - new_start), audio_duration_ms - new_start)

            if glyph_data["start"] == new_start and glyph_data["duration"] == new_duration:
                continue

            before_state[glyph_id]     = copy.deepcopy(glyph_data)
            new_glyph_data             = copy.deepcopy(glyph_data)
            new_glyph_data["start"]    = new_start
            new_glyph_data["duration"] = new_duration
            after_state[glyph_id]      = new_glyph_data

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.push_action(Actions.ActionModify(self, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)

            for glyph_id, updated_glyph in after_state.items():
                if updated_glyph.get("video"):
                    self.composition.start_video_expansion(glyph_id, updated_glyph)

            self.update_glyphs(after_state, animate_movement = True)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("start")
            self.glyph_property_changed.emit("duration")
            self.refresh_stack_indicators(force = True)
            self.refresh_all_occlusion()

        finally:
            self.composition.stop_batching()

    def align_selected_glyph_ends_to_playhead(self) -> None:
        self.align_selected_glyphs_to_playhead(align_end = True)

    def align_selected_glyph_starts_to_playhead(self) -> None:
        self.align_selected_glyphs_to_playhead(align_end = False)

    def navigate_glyph(self, direction: int) -> None:
        if self.conductor.playback_manager.is_playing:
            return

        if direction not in (-1, 1):
            raise ValueError(f"Glyph navigation direction must be -1 or 1, got {direction}")

        ordered_glyphs = sorted(
            (
                (glyph_data["start"], glyph_id, glyph_item)
                for glyph_id, glyph_item in self.glyph_items.items()
                if (glyph_data := self.composition.get_glyph(glyph_id)) is not None
            ),
            key = lambda entry: (entry[0], entry[1])
        )

        if not ordered_glyphs:
            return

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
            playhead_ms = self.conductor.get_playhead_position_ms()
            candidates  = [
                index
                for index, (start, _, _) in enumerate(ordered_glyphs)
                if (start > playhead_ms if direction > 0 else start < playhead_ms)
            ]

            if not candidates:
                return

            target_index = candidates[0] if direction > 0 else candidates[-1]

        if not 0 <= target_index < len(ordered_glyphs):
            return

        start_ms, _, target_item = ordered_glyphs[target_index]
        self.clear_selection()
        target_item.setSelected(True)

        if self.conductor.total_content_width <= 0:
            return

        target_position_px  = start_ms / 1000.0 * self.conductor.px_per_sec
        normalized_position = target_position_px / self.conductor.total_content_width
        self.conductor.scroll_to_normalized_position(normalized_position)
        Player.ui_player.play_sound(
            "Controls/Playhead/Move",
            speed       = 1.1 if direction > 0 else 0.9,
            setting_key = "playhead_sounds"
        )

    def set_caching_active(self, active: bool) -> None:
        self.caching_active = active

        for item in self.glyph_items.values():
            if not item.is_occluded:
                item.set_caching_active(active)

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
        if self.conductor.scale_anim_active or self.conductor.scale_controller.vertical_anim_active:
            for glyph in self.glyph_items.values():
                if not glyph.is_occluded:
                    glyph.update_geometry(animate_movement = animate_movement)

            return

        self.update_glyphs(animate_movement = animate_movement)

    def clear_glyphs(self) -> None:
        for item in self.glyph_items.values():
            item.remove_glyph(False)

        self.glyph_items.clear()
        self.occlusion_controller.track_intervals.clear()
        self.occlusion_controller.occluded_glyphs.clear()

        self.elements_changed.emit()

    def delete_selected_glyphs(self) -> None:
        self.delete_glyphs(self.get_selected_glyph_ids())

    def delete_glyphs(
            self,
            glyph_ids: list[int],
            push_undo: bool = True
        ) -> None:

        if not glyph_ids:
            return

        deleted_batch   = {}
        affected_tracks = set()

        for glyph_id in glyph_ids:
            data = self.composition.get_glyph(glyph_id)

            if data:
                deleted_batch[glyph_id] = copy.deepcopy(data)
                affected_tracks.add(data["track"])

        deleted_items = [self.glyph_items.pop(glyph_id, None) for glyph_id in glyph_ids]
        deleted_items = [item for item in deleted_items if item]

        for item in deleted_items:
            item.remove_glyph()

        self.composition.delete_glyphs(glyph_ids)

        if push_undo and deleted_batch:
            self.push_action(Actions.ActionDelete(self, deleted_batch))

        self.glyph_deleted.emit()
        self.elements_changed.emit()
        self.refresh_stack_indicators(force = True)

        for track in affected_tracks:
            self.refresh_occlusion_for_track(track)

    def spawn_glyph_on_track(self, track_index: str) -> None:
        current_playhead_ms = int(self.conductor.get_playhead_position_ms())
        audio_delay_ms      = Constants.current_settings.get("audio_delay_ms", 0)

        if self.conductor.playback_manager.is_playing and audio_delay_ms != 0:
            current_playhead_ms = max(0, current_playhead_ms + audio_delay_ms)

        self.spawn_glyph_at(track_index, current_playhead_ms)

    def spawn_glyph_at(
            self,
            track_name: str,
            start_ms:   int
        ) -> None:

        if track_name not in self.composition.track_names:
            return

        audio_duration_ms = self.conductor.playback_manager.duration_ms
        remaining_time    = max(0, int(audio_duration_ms - start_ms)) if audio_duration_ms > 0 else self.composition.duration_ms
        actual_duration   = min(self.composition.duration_ms, remaining_time)

        if actual_duration <= 0:
            return

        new_id, new_data = self.composition.new_glyph(
            track_name,
            start_ms,
            actual_duration
        )

        self.create_glyph_items([new_id])
        self.push_action(Actions.ActionAdd(self, {new_id: new_data}))

        self.composition.syncer.pulse_track(track_name)

        self.glyph_spawned.emit()
        self.elements_changed.emit()

    def spawn_media_glyph(
            self,
            track_name:       str,
            start_ms:         int,
            initial_duration: int | None = None
        ) -> int | None:

        if track_name not in self.composition.track_names:
            return None

        clamped_start_ms  = max(0, int(start_ms))
        audio_duration_ms = self.conductor.playback_manager.duration_ms
        requested_ms      = max(10, int(initial_duration or self.composition.duration_ms))

        if audio_duration_ms > 0:
            remaining_ms = int(audio_duration_ms) - clamped_start_ms

            if remaining_ms < 10:
                return None

            placeholder_duration = min(requested_ms, remaining_ms)

        else:
            placeholder_duration = requested_ms

        glyph_id, _ = self.composition.new_glyph(
            track_name,
            clamped_start_ms,
            placeholder_duration,
            media_pending = True
        )

        self.create_glyph_items([glyph_id])
        self.composition.syncer.pulse_track(track_name)
        self.conductor.update_scene_rect()
        self.glyph_spawned.emit()
        self.elements_changed.emit()

        return glyph_id

    def complete_media_glyph(
            self,
            glyph_id:        int,
            duration:        int,
            video_data:      dict | None        = None,
            events:          list[dict] | None  = None,
            events_start_ms: int | None         = None,
            segments:        list[int] | None   = None,
            levels:          list[float] | None = None
        ) -> None:

        current_data = self.composition.get_glyph(glyph_id)

        if not current_data:
            return

        updated_data      = copy.deepcopy(current_data)
        resolved_duration = max(10, int(duration))
        audio_duration_ms = self.conductor.playback_manager.duration_ms

        if audio_duration_ms > 0:
            max_duration      = max(10, int(audio_duration_ms) - int(updated_data["start"]))
            resolved_duration = min(resolved_duration, max_duration)

        updated_data["duration"] = resolved_duration
        updated_data.pop("media_pending", None)

        if video_data is not None:
            updated_data["video"]                           = video_data
            self.composition.cached_video_effects[glyph_id] = events or []
            self.composition.video_event_starts[glyph_id]   = (
                int(events_start_ms)
                if events_start_ms is not None
                else int(updated_data["start"])
            )

        else:
            if segments is not None:
                updated_data["segments"] = segments

            if levels is not None and segments is not None and len(levels) == len(segments):
                updated_data["segment_levels"] = levels

        self.composition.replace_glyph(glyph_id, updated_data)
        self.composition.glyphs.sync_item_logic(glyph_id, updated_data)
        self.push_action(Actions.ActionAdd(self, {glyph_id: updated_data}))

        if video_data is not None:
            self.composition.syncer.full_load(self.composition.glyphs)

        self.conductor.update_scene_rect()
        self.update_glyphs([glyph_id], animate_movement = True)
        self.refresh_stack_indicators(force = True)
        self.elements_changed.emit()

    def update_video_glyph(
            self,
            glyph_id:   int,
            settings:   dict,
            video_data: dict | None = None
        ) -> None:

        glyph = self.composition.get_glyph(glyph_id)

        if not glyph:
            return

        before_state        = copy.deepcopy(glyph)
        updated_data        = copy.deepcopy(glyph)
        current_video_data  = updated_data.get("video")
        resolved_video_data = copy.deepcopy(video_data or current_video_data)

        if not resolved_video_data:
            return

        previous_source_start_ms = int((current_video_data or {}).get("start_ms", 0))
        start_ms                 = max(0, int(settings["start_ms"]))
        end_ms                   = min(int(resolved_video_data["duration_ms"]), int(settings["end_ms"]))
        asset_path               = self.composition.resolve_video_asset_path(
            {**glyph, "video": resolved_video_data}
        )

        if not asset_path or not os.path.isfile(asset_path):
            logger.error(f"Video asset for glyph {glyph_id} is missing.")
            self.conductor.tooltip.show_tooltip_at("The video file for this glyph is missing.", plan_hide = True)

            return

        if end_ms <= start_ms:
            return

        resolved_video_data["contrast"] = max(0, min(100, int(settings["contrast"])))
        resolved_video_data["start_ms"] = start_ms
        resolved_video_data["end_ms"]   = end_ms

        new_start = (
            max(0, int(glyph["start"]) + start_ms - previous_source_start_ms)
            if current_video_data
            and current_video_data.get("frames_file") == resolved_video_data.get("frames_file")
            else int(glyph["start"])
        )
        new_duration      = max(10, end_ms - start_ms)
        audio_duration_ms = self.conductor.playback_manager.duration_ms

        if audio_duration_ms > 0:
            new_start    = min(new_start, max(0, int(audio_duration_ms) - 10))
            max_duration = max(10, int(audio_duration_ms) - new_start)
            new_duration = min(new_duration, max_duration)

        updated_data["start"]    = new_start
        updated_data["duration"] = new_duration
        updated_data["video"]    = resolved_video_data
        updated_data.pop("segments", None)
        updated_data.pop("segment_levels", None)

        self.push_action(Actions.ActionModify(self, {glyph_id: before_state}, {glyph_id: updated_data}))
        self.composition.cached_video_effects.pop(glyph_id, None)
        self.composition.replace_glyph(glyph_id, updated_data)

        try:
            self.composition.start_video_expansion(glyph_id, updated_data)

        except FileNotFoundError as error:
            logger.error(str(error))
            self.conductor.tooltip.show_tooltip_at(str(error), plan_hide = True)

        self.conductor.update_scene_rect()
        self.update_glyphs([glyph_id], animate_movement = True)
        self.refresh_stack_indicators(force = True)
        self.elements_changed.emit()

    def reset_vertical_refusal_lock(self) -> None:
        self.vertical_refusal_direction = None

    def move_selected_glyphs_vertical(self, direction: int) -> None:
        selected_ids = self.get_selected_glyph_ids()

        if not selected_ids:
            return

        track_names = self.composition.track_names

        for glyph_id in selected_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            current_index = track_names.index(glyph_data["track"])
            target_index  = current_index + direction

            if target_index < 0 or target_index >= len(track_names):
                if self.vertical_refusal_direction == direction:
                    return

                self.vertical_refusal_direction = direction

                Player.ui_player.play_sound("Alerts/Warnings/Warning1", lock_tag = "warning_move_track")

                selected_items = [
                    item
                    for selected_id in selected_ids
                    if (item := self.glyph_items.get(selected_id)) is not None
                ]

                if not any(item.is_bumping_vertically for item in selected_items):
                    Haptics.ui_haptics.step()

                for item in selected_items:
                    item.animate_vertical_refusal(direction)

                return

        self.vertical_refusal_direction = None
        before_state                    = {}
        after_state                     = {}
        removed_effects_count           = 0
        device                          = Constants.DEVICES[self.composition.model]

        for glyph_id in selected_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            current_index = track_names.index(glyph_data["track"])
            target_track  = track_names[current_index + direction]

            before_state[glyph_id] = copy.deepcopy(glyph_data)

            new_glyph_data          = copy.deepcopy(glyph_data)
            new_glyph_data["track"] = target_track

            if self.adapt_glyph_for_track_change(new_glyph_data, target_track, device):
                removed_effects_count += 1

            after_state[glyph_id] = new_glyph_data

        self.composition.start_batching()

        try:
            self.push_action(Actions.ActionModify(self, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.reconcile_expanded_stack_after_track_change(set(after_state))
            self.update_glyphs(after_state, animate_movement = True)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("track")
            self.refresh_stack_indicators(force = True)
            self.refresh_all_occlusion()

            if removed_effects_count > 0:
                self.conductor.tooltip.show_tooltip_at(
                    "Removed incompatible video or effect.",
                    plan_hide          = True,
                    attach_to_selected = True
                )

            Player.ui_player.play_sound(
                name        = "Alerts/Clicks/Toggle1",
                speed       = 1.1 if direction < 0 else 0.9,
                setting_key = "other_glyph_sounds"
            )

        finally:
            self.composition.stop_batching()

    def copy_glyphs(self) -> None:
        selected_glyph_items = self.get_selected_glyph_items()
        self.copied_data     = []

        for item in selected_glyph_items:
            if data := self.composition.get_glyph(item.glyph_id):
                self.copied_data.append(copy.deepcopy(data))

    def cut_glyphs(self) -> None:
        self.copy_glyphs()
        self.delete_selected_glyphs()

    def duplicate_selected_glyphs(self) -> None:
        self.copy_glyphs()
        Player.ui_player.play_sound("Controls/Glyphs/Duplicate", setting_key = "glyph_duplication_sound")
        self.paste_glyphs()

    def paste_glyphs(self, target_start_ms: int | None = None) -> None:
        if not self.copied_data or self.is_processing:
            return

        self.is_processing = True

        try:
            anchor_ms = (
                float(target_start_ms)
                if target_start_ms is not None
                else self.conductor.get_playhead_position_ms()
            )
            copied_start_ms   = min(glyph_data["start"] for glyph_data in self.copied_data)
            time_offset       = int(anchor_ms - copied_start_ms)
            audio_duration_ms = self.conductor.playback_manager.duration_ms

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
            self.push_action(Actions.ActionAdd(self, new_added_glyphs))
            self.elements_changed.emit()

        finally:
            self.is_processing = False

    def trigger_pending_spawns(self) -> None:
        for item in self.glyph_items.values():
            item.start_pending_spawn()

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

        for glyph_id in glyph_ids:
            spawn_delay_ms = random.randint(100, 600) if (animate_spawn and stagger_spawn) else 0
            item           = Widgets.GlyphItem(glyph_id, self.conductor, animate_spawn, spawn_delay_ms)

            self.glyph_items[glyph_id] = item
            self.conductor.scene.addItem(item)

            if not self.caching_active:
                item.set_caching_active(False)

            if set_selected:
                item.was_clicked = True
                item.setSelected(True)

            item.update()

        QTimer.singleShot(0, lambda: self.refresh_stack_indicators(force = True))

        if self.expanded_stack:
            QTimer.singleShot(0, self.handle_spawned_while_expanded)

        self.refresh_all_occlusion()

    def handle_spawned_while_expanded(self) -> None:
        if not self.expanded_stack:
            return

        try:
            representative_id = next(iter(self.expanded_stack))

        except StopIteration:
            return

        group = self.get_overlapping_group(representative_id)

        if len(group) > 1:
            self.stop_running_stack_animations()
            self.sort_stack_group(group)
            self.expanded_stack = frozenset(group)

            stack_items = [self.glyph_items[glyph_id] for glyph_id in group if glyph_id in self.glyph_items]
            self.occlusion_controller.reveal_glyphs(stack_items)

            first_item = self.glyph_items.get(group[0])

            if first_item is None:
                return

            base_y     = float(first_item.fixed_y_px)
            box_height = float(self.conductor.box_height)

            direction, step = self.calculate_expansion_params(len(group), base_y, box_height)
            self.animate_stack_items(group, step, direction, len(group))

    def handle_escape(self) -> None:
        if self.expanded_stack:
            self.collapse_stack()

            return

        self.clear_selection()

    # Drag Operations

    def cancel_drag(self) -> None:
        has_drag_session  = bool(self.drag_session)
        has_keyframe_drag = any(item.fade_is_dragging for item in self.glyph_items.values())

        if not has_drag_session and not has_keyframe_drag:
            return

        if has_drag_session and self.temp_before_state:
            self.composition.update_bunch_of_glyphs(self.temp_before_state)

            for item in self.drag_session:
                item.update_geometry(animate_movement = True)

        for item in self.glyph_items.values():
            item.reset_interaction_state()

        self.drag_session.clear()
        self.temp_before_state.clear()

        self.current_drag_mode   = None
        self.drag_changes_marked = False

        if self.composition.batching_mode:
            self.composition.stop_batching()

        self.conductor.mouse_controller.drag_scroll_stopped.emit()
        self.conductor.tooltip.hide_tooltip()
        self.drag_state_changed.emit(False)

    def start_drag(self) -> None:
        self.drag_session        = {}
        self.temp_before_state   = {}
        self.current_drag_mode   = None
        self.drag_changes_marked = False
        selected_glyph_items     = self.get_selected_glyph_items()

        if not selected_glyph_items:
            return

        self.drag_state_changed.emit(True)
        self.composition.start_batching()

        for item in selected_glyph_items:
            self.drag_session[item] = {
                "start":    item.start_ms,
                "duration": item.duration_ms,
            }

            if data := self.composition.get_glyph(item.glyph_id):
                self.temp_before_state[item.glyph_id] = copy.deepcopy(data)

    def update_drag_state(
            self,
            delta_ms:        float,
            mode:            str,
            active_item_ref: Widgets.GlyphItem
        ) -> None:

        audio_duration  = self.conductor.playback_manager.duration_ms
        popup_text      = ""
        affected_tracks = set()

        self.current_drag_mode = mode
        self.glyph_drag_progress.emit(mode, delta_ms)

        if not self.drag_changes_marked:
            for item in self.drag_session:
                self.composition.glyphs.mark_dirty(item.glyph_id)

            self.drag_changes_marked = True

        for item, initial in self.drag_session.items():
            target_data = self.composition.get_glyph(item.glyph_id)

            if target_data is None:
                continue

            affected_tracks.add(target_data["track"])
            initial_start    = initial["start"]
            initial_duration = initial["duration"]

            if mode == "move":
                new_start = max(0, initial_start + delta_ms)

                if audio_duration > 0:
                    new_start = min(new_start, max(0, int(audio_duration) - initial_duration))

                new_start            = int(new_start)
                target_data["start"] = new_start
                value_to_show        = new_start

            elif mode == "resize_right":
                new_duration = max(10, initial_duration + delta_ms)

                if audio_duration > 0:
                    new_duration = min(new_duration, max(10, int(audio_duration) - initial_start))

                new_duration            = int(new_duration)
                target_data["duration"] = new_duration
                value_to_show           = new_duration

            elif mode == "resize_left":
                original_end_ms = initial_start + initial_duration
                new_start       = int(max(0, min(initial_start + delta_ms, original_end_ms - 10)))
                new_duration    = original_end_ms - new_start
                value_to_show   = new_duration

                target_data["start"]    = new_start
                target_data["duration"] = new_duration

            if item == active_item_ref:
                popup_text = f"{value_to_show} ms"

            if not item.is_occluded:
                item.update_drag_geometry()

        if popup_text:
            self.conductor.tooltip.show_tooltip_at(popup_text, active_item_ref)

    def end_drag(self) -> None:
        try:
            if not self.drag_session:
                return

            after_state = {
                item.glyph_id: copy.deepcopy(data)
                for item in self.drag_session
                if (data := self.composition.get_glyph(item.glyph_id)) is not None
            }

            actually_moved = any(
                after_state.get(glyph_id) != self.temp_before_state.get(glyph_id)
                for glyph_id in after_state
            )

            if actually_moved:
                for glyph_id, glyph_data in after_state.items():
                    if glyph_data.get("video") and glyph_data["duration"] != self.temp_before_state[glyph_id]["duration"]:
                        self.composition.start_video_expansion(glyph_id, glyph_data)

                self.push_action(Actions.ActionModify(self, self.temp_before_state, after_state))
                self.conductor.update_scene_rect()

            drag_mode = self.current_drag_mode

            self.refresh_stack_indicators(force = True)
            self.refresh_all_occlusion()

            if actually_moved and drag_mode:
                self.glyph_moved_or_resized.emit(drag_mode)

        finally:
            self.drag_session.clear()
            self.temp_before_state.clear()

            self.current_drag_mode   = None
            self.drag_changes_marked = False

            if self.composition.batching_mode:
                self.composition.stop_batching()

            self.drag_state_changed.emit(False)

    # Keyframes

    def commit_fade_keyframes_mutations(
            self,
            mutations: dict[int, tuple[list[tuple[float, int]], list[tuple[float, int]]]]
        ) -> None:

        for glyph_id, (_, new_keyframes) in mutations.items():
            glyph = self.composition.get_glyph(glyph_id)

            if glyph is None:
                continue

            clean_new = [
                (round(float(time_part), 2), int(round(float(brightness_part))))
                for time_part, brightness_part in new_keyframes
            ]

            if "effect" in glyph and glyph["effect"]["name"] == "Fade":
                new_settings = {**glyph["effect"]["settings"], "keyframes": clean_new}
                new_glyph    = GlyphEffects.apply_visual_effect(glyph, "Fade", new_settings)

                self.composition.replace_glyph(glyph_id, new_glyph)

            elif "keyframes" in glyph:
                new_glyph              = copy.deepcopy(glyph)
                new_glyph["keyframes"] = clean_new

                self.composition.replace_glyph(glyph_id, new_glyph)

        self.push_action(
            Actions.EditFadeKeyframesCommand(
                self,
                mutations
            )
        )

    def commit_fade_keyframes(
            self,
            glyph_id:      int,
            old_keyframes: list[tuple[float, int]],
            new_keyframes: list[tuple[float, int]]
        ) -> None:

        self.commit_fade_keyframes_mutations(
            {glyph_id: (old_keyframes, new_keyframes)}
        )

    # Stacking and Groups

    def get_overlapping_group(self, glyph_id: int) -> list[int]:
        data = self.composition.get_glyph(glyph_id)

        if not data:
            return [glyph_id]

        track = data["track"]
        start = data["start"]
        end   = start + data["duration"]
        group = [glyph_id]

        for candidate_id in self.glyph_items:
            if candidate_id == glyph_id:
                continue

            other = self.composition.get_glyph(candidate_id)

            if not other or other["track"] != track:
                continue

            other_start = other["start"]
            other_end   = other_start + other["duration"]

            if other_start < end and other_end > start:
                group.append(candidate_id)

        return group

    def refresh_stack_indicators(self, force: bool = False) -> None:
        if self.expanded_stack and not force:
            return

        by_track = {}

        for glyph_id in self.glyph_items:
            data = self.composition.get_glyph(glyph_id)

            if not data:
                continue

            start = data["start"]
            by_track.setdefault(data["track"], []).append((start, start + data["duration"], glyph_id))

        stacks = {glyph_id: 0 for glyph_id in self.glyph_items}

        for entries in by_track.values():
            entries.sort()
            count = len(entries)

            for first_index in range(count):
                start_a, end_a, glyph_id_a = entries[first_index]

                for second_index in range(first_index + 1, count):
                    start_b, end_b, glyph_id_b = entries[second_index]

                    if start_b >= end_a:
                        break

                    stacks[glyph_id_a] += 1
                    stacks[glyph_id_b] += 1

        for glyph_id, item in self.glyph_items.items():
            depth = stacks.get(glyph_id, 0)
            item.set_stack_depth(depth)

    def stop_running_stack_animations(self) -> None:
        for animation_handle in self.expand_animations + self.collapse_animations:
            try:
                animation_handle.stop_targeting()
                animation_handle.stop()

            except Exception:
                pass

        self.expand_animations.clear()
        self.collapse_animations.clear()

        self.restore_collapsed_stack_z_order(self.collapsing_stack)

        self.collapsing_stack.clear()

    def sort_stack_group(self, group: list[int]) -> None:
        def sort_key(glyph_id: int) -> tuple:
            glyph = self.composition.get_glyph(glyph_id)

            return (glyph["start"] if glyph else 0, glyph_id)

        group.sort(key = sort_key)

    def reconcile_expanded_stack_after_track_change(self, moved_glyph_ids: set[int]) -> None:
        if not self.expanded_stack:
            return

        previous_group = set(self.expanded_stack)
        self.stop_running_stack_animations()

        anchor_ids = [
            glyph_id
            for glyph_id in previous_group
            if glyph_id in self.glyph_items and self.composition.get_glyph(glyph_id)
        ]

        if not anchor_ids:
            self.expanded_stack = None

            return

        anchor_id = next(
            (glyph_id for glyph_id in anchor_ids if glyph_id not in moved_glyph_ids),
            anchor_ids[0]
        )
        group = self.get_overlapping_group(anchor_id)
        self.sort_stack_group(group)
        group_ids = set(group)

        for glyph_id in previous_group - group_ids:
            if item := self.glyph_items.get(glyph_id):
                item.stack_y_offset_handle.stop_targeting()
                item.stack_y_offset_handle.set_base(0.0)

        self.restore_collapsed_stack_z_order(list(previous_group | group_ids))

        self.expanded_stack = frozenset(group)

        stack_items = [self.glyph_items[glyph_id] for glyph_id in group if glyph_id in self.glyph_items]
        self.occlusion_controller.reveal_glyphs(stack_items)

        first_item = self.glyph_items.get(group[0])

        if first_item is None:
            return

        base_y     = float(first_item.calculate_y_pos())
        box_height = float(self.conductor.box_height)

        direction, step = self.calculate_expansion_params(len(group), base_y, box_height)
        self.animate_stack_items(group, step, direction, len(group))

    def restore_collapsed_stack_z_order(self, group: list[int]) -> None:
        remaining_ids = set(group)

        while remaining_ids:
            glyph_id    = next(iter(remaining_ids))
            overlapping = self.get_overlapping_group(glyph_id)
            self.sort_stack_group(overlapping)
            group_size  = len(overlapping)

            for index, overlapping_id in enumerate(overlapping):
                if item := self.glyph_items.get(overlapping_id):
                    item.setZValue(float(group_size - index))

            remaining_ids.difference_update(overlapping)

    def calculate_expansion_params(
            self,
            group_size: int,
            base_y:     float,
            box_height: float
        ) -> tuple[float, float]:

        base_step            = self.conductor.box_height + self.conductor.box_spacing + 6
        viewport             = self.conductor.viewport()
        viewport_rectangle   = viewport.rect()
        visible_top_scene    = self.conductor.mapToScene(0, 0).y()
        visible_bottom_scene = self.conductor.mapToScene(0, viewport_rectangle.height()).y()

        boundary_margin = 20.0

        space_below   = max(0.0, visible_bottom_scene - (base_y + box_height) - boundary_margin)
        space_above   = max(0.0, base_y - visible_top_scene - boundary_margin)
        required_span = float(max(1, group_size - 1)) * base_step

        min_required_space = min(required_span, box_height * 1.5)

        if space_below < min_required_space and space_above > space_below:
            direction      = -1.0
            available_span = space_above

        else:
            direction      = 1.0
            available_span = space_below

        if group_size > 1:
            max_step_by_space = available_span / float(group_size - 1) if available_span > 0 else base_step
            step              = min(base_step, max(4.0, max_step_by_space))

        else:
            step = 0.0

        return direction, step

    def animate_stack_items(
            self,
            group:      list[int],
            step:       float,
            direction:  float,
            group_size: int
        ) -> None:

        pixels_per_second = 500.0
        minimum_duration  = 180

        for index, glyph_id in enumerate(group):
            item = self.glyph_items.get(glyph_id)

            if not item:
                continue

            target_offset  = direction * float(index * step)
            current_offset = float(item.stack_y_offset_handle.value)
            distance       = abs(target_offset - current_offset)

            duration = max(minimum_duration, int((distance / pixels_per_second) * 1000.0))

            item.setZValue(float(group_size - index))

            handle = item.stack_y_offset_handle
            handle.set_target(
                value                      = target_offset,
                duration_ms                = duration,
                easing_function            = LoomEngine.Easing.ease_out_expo,
                multiply_duration_by_speed = False
            )

            self.expand_animations.append(handle)

    def expand_stack(self, glyph_id: int) -> None:
        group = self.get_overlapping_group(glyph_id)

        if len(group) <= 1:
            return

        self.stop_running_stack_animations()

        self.sort_stack_group(group)
        self.expanded_stack = frozenset(group)

        stack_items = [self.glyph_items[target_id] for target_id in group if target_id in self.glyph_items]
        self.occlusion_controller.reveal_glyphs(stack_items)

        group_size = len(group)

        if group_size <= 1:
            return

        first_item = self.glyph_items.get(group[0])

        if first_item is None:
            return

        base_y     = float(first_item.fixed_y_px)
        box_height = float(self.conductor.box_height)

        direction, step = self.calculate_expansion_params(group_size, base_y, box_height)

        self.animate_stack_items(group, step, direction, group_size)

        Player.ui_player.play_sound("Controls/Glyphs/Expand", setting_key = "glyph_stack_sounds")

    def collapse_stack_items(self, group: list[int]) -> None:
        collapse_duration = 220
        finished_assigned = False

        for glyph_id in group:
            item = self.glyph_items.get(glyph_id)

            if not item:
                continue

            handle            = item.stack_y_offset_handle
            finished_callback = None if finished_assigned else self.finish_stack_collapse
            finished_assigned = True

            handle.play_curve(
                keyframes                  = [(0.0, float(handle.value)), (1.0, 0.0)],
                duration_ms                = collapse_duration,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False,
                finished                   = finished_callback
            )

            self.collapse_animations.append(handle)

        if not finished_assigned:
            self.finish_stack_collapse()

    def collapse_stack(self) -> None:
        if not self.expanded_stack:
            return

        self.stop_running_stack_animations()

        group                 = list(self.expanded_stack)
        self.expanded_stack   = None
        self.collapsing_stack = group

        self.collapse_stack_items(group)

        Player.ui_player.play_sound("Controls/Glyphs/Collapse", setting_key = "glyph_stack_sounds")

    def finish_stack_collapse(self) -> None:
        self.restore_collapsed_stack_z_order(self.collapsing_stack)

        self.collapsing_stack.clear()

        self.refresh_stack_indicators()
        self.refresh_all_occlusion()

    # Occlusion Updates

    def refresh_occlusion_for_track(self, track_index: str) -> None:
        items_on_track = [
            item for glyph_id, item in self.glyph_items.items()
            if (data := self.composition.get_glyph(glyph_id)) and data["track"] == track_index
        ]

        self.occlusion_controller.update_track_occlusion(
            track_index,
            items_on_track,
            expanded_stack = self.expanded_stack
        )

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
        by_track = {}

        for glyph_id, item in self.glyph_items.items():
            if data := self.composition.get_glyph(glyph_id):
                by_track.setdefault(data["track"], []).append(item)

        for track_id in self.composition.track_names:
            self.occlusion_controller.update_track_occlusion(
                track_id,
                by_track.get(track_id, []),
                expanded_stack = self.expanded_stack
            )

        self.conductor.invalidate_track_grid_cache()
        self.conductor.viewport().update()

    def check_indecisive_pingpong(self, action_name: str) -> bool:
        now = time.monotonic()
        self.undo_redo_history.append((now, action_name))

        recent = [action for t, action in self.undo_redo_history if now - t < 3.0]

        if len(recent) >= 5:
            if recent[-5:] in (
                ["undo", "redo", "undo", "redo", "undo"],
                ["redo", "undo", "redo", "undo", "redo"]
            ):
                self.undo_redo_history.clear()

                phrases = [
                    "Bro.",
                    "Please stop.",
                    "Make up your mind.",
                    "They both look good.",
                    "I will ban Undo keybind.",
                    "I don't like the amount of my movement."
                ]

                self.conductor.tooltip.show_tooltip_at(
                    random.choice(phrases),
                    plan_hide          = True,
                    attach_to_selected = False
                )

                return True

        return False

    def apply_default_fade_to_glyphs(
            self,
            target_items: list[Widgets.GlyphItem],
            click_point:  tuple[float, int] | None = None
        ) -> None:

        before_state = {}
        after_state  = {}

        for item in target_items:
            current_glyph = item.data

            if current_glyph is None:
                continue

            before_state[item.glyph_id] = copy.deepcopy(current_glyph)

            current_brightness = current_glyph.get("brightness", 100)

            if click_point is not None:
                fraction_x, fraction_y = click_point
                new_keyframes          = [
                    (0.0, current_brightness),
                    (fraction_x, fraction_y),
                    (1.0, 0)
                ]

            else:
                new_keyframes = [
                    (0.0, current_brightness),
                    (0.5, current_brightness // 2),
                    (1.0, 0)
                ]

            faded_glyph = GlyphEffects.apply_visual_effect(
                copy.deepcopy(current_glyph),
                "Fade",
                {
                    "easing":    "linear",
                    "keyframes": new_keyframes
                }
            )

            after_state[item.glyph_id] = faded_glyph

        if not after_state:
            return

        self.composition.update_bunch_of_glyphs(after_state)
        self.push_action(
            Actions.ActionModify(
                self,
                before_state,
                after_state
            )
        )

        for item in target_items:
            clean_keyframes    = list(after_state[item.glyph_id]["effect"]["settings"]["keyframes"])
            current_brightness = before_state[item.glyph_id].get("brightness", 100)

            item.stop_keyframe_animation()

            item.pending_fade_keyframes = [(0.0, current_brightness), (1.0, current_brightness)]
            item.fade_initial_keyframes = list(clean_keyframes)

            item.animate_keyframes_transition(clean_keyframes)
            item.update_geometry(animate_movement = False)

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 1.15)
        Haptics.ui_haptics.step()

        self.glyph_keyframe_action.emit("add")

    def remove_fade_effect_from_glyphs(
            self,
            target_items: list[Widgets.GlyphItem]
        ) -> None:

        before_state = {}
        after_state  = {}

        for item in target_items:
            data = item.data

            if not data:
                continue

            before_state[item.glyph_id] = copy.deepcopy(data)

            new_data = copy.deepcopy(data)
            new_data.pop("effect", None)
            new_data.pop("keyframes", None)

            if "brightness" not in new_data:
                new_data["brightness"] = 100

            after_state[item.glyph_id] = new_data

            item.stop_keyframe_animation()
            item.pending_fade_keyframes = []
            item.fade_initial_keyframes = []
            item.update()

        if not after_state:
            return

        self.composition.update_bunch_of_glyphs(after_state)
        self.push_action(Actions.ActionModify(self, before_state, after_state))
        self.elements_changed.emit()