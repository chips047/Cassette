from __future__ import annotations

import os
import copy
import random

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Common import Constants

from System.Services import (
    Player,
    Haptics,
    GlyphEffects,
    ProjectSaver
)

from System.Interface import Windows

from .. import Actions

class GlyphEditController(QObject):
    action_pushed               = pyqtSignal(object)
    elements_changed            = pyqtSignal()
    tooltip_requested           = pyqtSignal(str)
    scene_rect_requested        = pyqtSignal()
    glyph_property_changed      = pyqtSignal(str)
    occlusion_refresh_requested = pyqtSignal()

    def __init__(
            self,
            glyph_controller,
            parent: QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.glyph_controller           = glyph_controller
        self.composition                = None
        self.vertical_refusal_direction = None
        self.vertical_refusal_items     = []

    # Lifecycle

    def set_composition(
            self,
            composition: ProjectSaver.Composition | None
        ) -> None:

        self.composition = composition

    def cleanup(self) -> None:
        self.reset_vertical_refusal_lock()
        self.composition = None

    # Track Adaptation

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

    # Brightness Modifications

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
        if not self.composition:
            return

        selected_identifiers = self.glyph_controller.get_selected_glyph_ids()

        if not selected_identifiers:
            return

        before_state = {}
        after_state  = {}

        self.composition.start_batching()

        try:
            for glyph_id in selected_identifiers:
                glyph_data = self.composition.get_glyph(glyph_id)
                glyph_item = self.glyph_controller.glyph_items.get(glyph_id)

                if not glyph_data:
                    continue

                if glyph_item and glyph_item.keyframes:
                    new_keyframes = self.adjust_keyframes_brightness(glyph_item.keyframes, delta)

                    if new_keyframes is None:
                        continue

                    before_state[glyph_id] = copy.deepcopy(glyph_data)

                    if "effect" in glyph_data and glyph_data["effect"]["name"] == "Fade":
                        effect_settings = glyph_data["effect"].get("settings", {})
                        new_settings    = {**effect_settings, "keyframes": new_keyframes}

                        after_state[glyph_id] = GlyphEffects.apply_visual_effect(
                            copy.deepcopy(glyph_data),
                            "Fade",
                            new_settings
                        )

                    elif "keyframes" in glyph_data:
                        after_state[glyph_id] = {
                            **copy.deepcopy(glyph_data),
                            "keyframes": new_keyframes
                        }

                elif "brightness" in glyph_data:
                    current_brightness = glyph_data["brightness"]
                    new_brightness     = max(0, min(100, current_brightness + delta))

                    if new_brightness == current_brightness:
                        continue

                    before_state[glyph_id] = copy.deepcopy(glyph_data)
                    after_state[glyph_id]  = {
                        **copy.deepcopy(glyph_data),
                        "brightness": new_brightness
                    }

            if not after_state:
                return

            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state)

            for glyph_id in after_state:
                item = self.glyph_controller.glyph_items.get(glyph_id)

                if item:
                    item.update()

            self.elements_changed.emit()
            self.glyph_property_changed.emit("brightness")

            direction_sound = "Up" if delta > 0 else "Down"
            Player.ui_player.play_sound(
                f"Controls/Glyphs/Brightness{direction_sound}",
                setting_key = "brightness_adjustment_sounds"
            )

            delta_prefix = "+" if delta > 0 else ""

            if len(after_state) == 1:
                target_id   = next(iter(after_state))
                item_ref    = self.glyph_controller.glyph_items[target_id]
                target_data = after_state[target_id]
                tooltip_msg = (
                    f"Keyframes: {delta_prefix}{delta}%"
                    if item_ref.keyframes
                    else f"Brightness: {target_data.get('brightness', 100)}%"
                )
                self.tooltip_requested.emit(tooltip_msg)

            else:
                self.tooltip_requested.emit(f"Brightness: {delta_prefix}{delta}% ({len(after_state)} glyphs)")

        finally:
            self.composition.stop_batching()

    # Segment Modifications

    def shift_selected_glyph_segments(self, delta: int) -> None:
        if not self.composition:
            return

        device              = Constants.DEVICES[self.composition.model]
        before_state        = {}
        after_state         = {}
        deleted_glyphs      = {}
        skipped_glyph_count = 0

        for glyph_id in self.glyph_controller.get_selected_glyph_ids():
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

                self.tooltip_requested.emit(
                    f"Cannot shift segments: {skipped_glyph_count} selected glyph"
                    f"{'s have' if skipped_glyph_count != 1 else ' has'} no segments to shift."
                )

            return

        self.composition.start_batching()

        try:
            if after_state:
                self.composition.update_bunch_of_glyphs(after_state)
                self.glyph_controller.update_glyphs(after_state, animate_movement = True)

            if deleted_glyphs:
                self.glyph_controller.delete_glyphs(list(deleted_glyphs), push_undo = False)

            self.action_pushed.emit(
                Actions.ActionSegmentShift(
                    self.glyph_controller,
                    before_state,
                    after_state,
                    deleted_glyphs
                )
            )

            self.elements_changed.emit()
            self.glyph_property_changed.emit("segments")
            self.occlusion_refresh_requested.emit()

            if deleted_glyphs:
                direction_text = "right" if delta > 0 else "left"
                deleted_count  = len(deleted_glyphs)
                Player.ui_player.play_sound("Controls/Glyphs/Delete", setting_key = "glyph_deletion_sound")
                self.tooltip_requested.emit(
                    f"Deleted {deleted_count} glyph{'s' if deleted_count != 1 else ''}: "
                    f"shifting {direction_text} removed all active segments."
                )

            else:
                Player.ui_player.play_sound(
                    name        = "Alerts/Clicks/Toggle3",
                    speed       = 1.1 if delta > 0 else 0.9,
                    setting_key = "other_glyph_sounds"
                )

        finally:
            self.composition.stop_batching()

    def apply_segments_to_glyphs(
            self,
            selected_ids: list[int],
            segments:     list[bool] | list[float]
        ) -> None:

        if not self.composition or not selected_ids:
            return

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

        self.action_pushed.emit(
            Actions.ActionModify(self.glyph_controller, modified_before, modified_after)
        )

        if had_video:
            self.composition.syncer.full_load(self.composition.glyphs)
            self.scene_rect_requested.emit()

        self.glyph_controller.update_glyphs(selected_ids, animate_movement = had_video)

    def reset_selected_glyph_segments(self) -> None:
        if not self.composition:
            return

        selected_ids = self.glyph_controller.get_selected_glyph_ids()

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
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("segments")

            Player.ui_player.play_sound(
                name        = "Alerts/Clicks/Toggle1",
                speed       = 0.85,
                setting_key = "other_glyph_sounds"
            )

        finally:
            self.composition.stop_batching()

    # Alignment

    def align_selected_glyphs_to_playhead(
            self,
            align_end:         bool,
            playhead_ms:       float,
            audio_duration_ms: float
        ) -> None:

        if not self.composition:
            return

        selected_ids = self.glyph_controller.get_selected_glyph_ids()

        if not selected_ids:
            return

        resolved_playhead_ms = int(round(playhead_ms))

        if align_end and resolved_playhead_ms < 10:
            self.tooltip_requested.emit("Move the playhead to at least 10 ms to align glyph ends.")
            return

        if not align_end and resolved_playhead_ms > audio_duration_ms - 10:
            self.tooltip_requested.emit("Move the playhead at least 10 ms before the end of the audio.")
            return

        before_state = {}
        after_state  = {}

        for glyph_id in selected_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            if align_end:
                new_start    = min(glyph_data["start"], resolved_playhead_ms - 10)
                new_duration = resolved_playhead_ms - new_start

            else:
                old_end      = glyph_data["start"] + glyph_data["duration"]
                new_start    = resolved_playhead_ms
                new_duration = min(max(10, old_end - new_start), audio_duration_ms - new_start)

            if glyph_data["start"] == new_start and glyph_data["duration"] == new_duration:
                continue

            before_state[glyph_id]     = copy.deepcopy(glyph_data)
            new_glyph_data             = copy.deepcopy(glyph_data)
            new_glyph_data["start"]    = int(new_start)
            new_glyph_data["duration"] = int(new_duration)
            after_state[glyph_id]      = new_glyph_data

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)

            for glyph_id, updated_glyph in after_state.items():
                if updated_glyph.get("video"):
                    self.composition.start_video_expansion(glyph_id, updated_glyph)

            self.glyph_controller.update_glyphs(after_state, animate_movement = True)
            self.elements_changed.emit()
            self.glyph_property_changed.emit("start")
            self.glyph_property_changed.emit("duration")
            self.occlusion_refresh_requested.emit()

        finally:
            self.composition.stop_batching()

    # Media & Video

    def complete_media_glyph(
            self,
            glyph_id:          int,
            duration:          int,
            audio_duration_ms: float,
            video_data:        dict        | None = None,
            events:            list[dict]  | None = None,
            events_start_ms:   int         | None = None,
            segments:          list[int]   | None = None,
            levels:            list[float] | None = None
        ) -> None:

        if not self.composition:
            return

        current_data = self.composition.get_glyph(glyph_id)

        if not current_data:
            return

        updated_data      = copy.deepcopy(current_data)
        resolved_duration = max(10, int(duration))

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

        self.action_pushed.emit(Actions.ActionAdd(self.glyph_controller, {glyph_id: updated_data}))

        if video_data is not None:
            self.composition.syncer.full_load(self.composition.glyphs)

        self.scene_rect_requested.emit()
        self.glyph_controller.update_glyphs([glyph_id], animate_movement = True)
        self.elements_changed.emit()

    def update_video_glyph(
            self,
            glyph_id:          int,
            settings:          dict,
            audio_duration_ms: float,
            video_data:        dict | None = None
        ) -> None:

        if not self.composition:
            return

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
            self.tooltip_requested.emit("The video file for this glyph is missing.")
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
        
        new_duration = max(10, end_ms - start_ms)

        if audio_duration_ms > 0:
            new_start    = min(new_start, max(0, int(audio_duration_ms) - 10))
            max_duration = max(10, int(audio_duration_ms) - new_start)
            new_duration = min(new_duration, max_duration)

        updated_data["start"]    = new_start
        updated_data["duration"] = new_duration
        updated_data["video"]    = resolved_video_data
        updated_data.pop("segments", None)
        updated_data.pop("segment_levels", None)

        self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, {glyph_id: before_state}, {glyph_id: updated_data}))
        self.composition.cached_video_effects.pop(glyph_id, None)
        self.composition.replace_glyph(glyph_id, updated_data)

        try:
            self.composition.start_video_expansion(glyph_id, updated_data)

        except FileNotFoundError as error:
            self.tooltip_requested.emit(str(error))

        self.scene_rect_requested.emit()
        self.glyph_controller.update_glyphs([glyph_id], animate_movement = True)
        self.elements_changed.emit()

    # Vertical Movement & General Property Edits

    def move_selected_glyphs_vertical(self, direction: int) -> None:
        if not self.composition:
            return

        selected_ids = self.glyph_controller.get_selected_glyph_ids()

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
                Player.ui_player.play_sound("Alerts/Deny", lock_tag = "warning_move_track")

                selected_items = [
                    item
                    for selected_id in selected_ids
                    if (item := self.glyph_controller.glyph_items.get(selected_id)) is not None
                ]

                if not any(item.is_bumping_vertically for item in selected_items):
                    Haptics.ui_haptics.step()

                self.vertical_refusal_items = selected_items

                for item in selected_items:
                    item.start_vertical_refusal(direction)

                return

        if self.vertical_refusal_items:
            self.reset_vertical_refusal_lock()

        else:
            self.vertical_refusal_direction = None

        before_state          = {}
        after_state           = {}
        removed_effects_count = 0
        device                = Constants.DEVICES[self.composition.model]

        for glyph_id in selected_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            current_index = track_names.index(glyph_data["track"])
            target_track  = track_names[current_index + direction]

            before_state[glyph_id]  = copy.deepcopy(glyph_data)
            new_glyph_data          = copy.deepcopy(glyph_data)
            new_glyph_data["track"] = target_track

            if self.adapt_glyph_for_track_change(new_glyph_data, target_track, device):
                removed_effects_count += 1

            after_state[glyph_id] = new_glyph_data

        self.composition.start_batching()

        try:
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state, animate_movement = True)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("track")
            self.occlusion_refresh_requested.emit()

            if removed_effects_count > 0:
                self.tooltip_requested.emit("Removed incompatible video or effect.")

            Player.ui_player.play_sound(
                name        = "Alerts/Clicks/Toggle1",
                speed       = 1.1 if direction < 0 else 0.9,
                setting_key = "other_glyph_sounds"
            )

        finally:
            self.composition.stop_batching()

    def reset_vertical_refusal_lock(self) -> None:
        self.vertical_refusal_direction = None

        for item in self.vertical_refusal_items:
            if item.scene() is not None:
                item.end_vertical_refusal()

        self.vertical_refusal_items.clear()

    def modify_selected_glyphs(
            self,
            property_name:     str,
            property_value:    object,
            audio_duration_ms: float
        ) -> None:

        if not self.composition:
            return

        selected_ids = self.glyph_controller.get_selected_glyph_ids()

        if not selected_ids:
            return

        before_state          = {}
        after_state           = {}
        animate_movement      = property_name in ("duration", "start", "track")
        removed_effects_count = 0
        device                = Constants.DEVICES[self.composition.model]

        for glyph_id in selected_ids:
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
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)

            if property_name == "duration":
                for glyph_id, updated_glyph in after_state.items():
                    if updated_glyph.get("video"):
                        self.composition.start_video_expansion(glyph_id, updated_glyph)

            self.glyph_controller.update_glyphs(after_state, animate_movement = animate_movement)
            self.elements_changed.emit()
            self.glyph_property_changed.emit(property_name)

            if property_name in ("start", "duration", "track"):
                self.occlusion_refresh_requested.emit()

            if removed_effects_count > 0:
                self.tooltip_requested.emit("Removed incompatible video or effect.")

        finally:
            self.composition.stop_batching()

    def apply_effect_to_glyphs(
            self,
            effect_name:  str,
            settings:     dict,
            selected_ids: list[int]
        ) -> None:

        if not self.composition:
            return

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

        self.action_pushed.emit(
            Actions.ActionModify(
                self.glyph_controller,
                before_state,
                after_state
            )
        )

        self.glyph_controller.update_glyphs(selected_ids)