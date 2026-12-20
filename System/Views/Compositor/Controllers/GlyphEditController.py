from __future__ import annotations

import os
import copy
import math
import random

from PyQt6 import sip

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Services import (
    Player,
    Haptics,
    GlyphEffects,
    ProjectSaver
)

from System.Common import Constants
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
            glyph_controller: object,
            parent:           QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.glyph_controller           = glyph_controller
        self.composition                = None
        self.vertical_refusal_direction = None
        self.vertical_refusal_items     = []

    # Lifecycle

    def set_composition(self, composition: ProjectSaver.Composition | None) -> None:
        self.composition = composition

    def cleanup(self) -> None:
        self.vertical_refusal_direction = None
        self.vertical_refusal_items.clear()
        self.composition = None

    # Track Adaptation

    @staticmethod
    def clear_glyph_segments(glyph_data: dict) -> None:
        glyph_data.pop("segments", None)
        glyph_data.pop("segment_levels", None)
        glyph_data.pop("segment_layers", None)

    def apply_filtered_segments(
            self,
            updated_data:      dict,
            previous_segments: list[int],
            filtered_segments: list[int],
            filtered_levels:   list[float] | None
        ) -> None:

        if not filtered_segments:
            self.clear_glyph_segments(updated_data)
            return

        updated_data["segments"] = filtered_segments

        if len(filtered_segments) != len(previous_segments):
            updated_data.pop("segment_layers", None)

        if filtered_levels is not None and any(level < 0.999 for level in filtered_levels):
            updated_data["segment_levels"] = filtered_levels
            return

        updated_data.pop("segment_levels", None)

    def filter_segments_for_track(
            self,
            updated_data:          dict,
            target_segments_count: int
        ) -> None:

        if "segments" not in updated_data:
            updated_data.pop("segment_layers", None)
            return

        if not target_segments_count:
            self.clear_glyph_segments(updated_data)
            return

        previous_segments = list(updated_data["segments"])
        existing_levels   = updated_data.get("segment_levels")
        has_valid_levels  = existing_levels is not None and len(existing_levels) == len(previous_segments)

        if not has_valid_levels:
            filtered_segments = [
                segment
                for segment in previous_segments
                if segment < target_segments_count
            ]

            self.apply_filtered_segments(
                updated_data,
                previous_segments,
                filtered_segments,
                None
            )
            return

        filtered_pairs = [
            (segment, level)
            for segment, level in zip(previous_segments, existing_levels)
            if segment < target_segments_count
        ]

        filtered_segments = [pair[0] for pair in filtered_pairs]
        filtered_levels   = [pair[1] for pair in filtered_pairs]

        self.apply_filtered_segments(
            updated_data,
            previous_segments,
            filtered_segments,
            filtered_levels
        )

    def adapt_glyph_for_track_change(
            self,
            updated_data: dict,
            target_track: str,
            device:       object,
            source_track: str | None = None
        ) -> bool:

        effect_removed = False

        if not device.is_matrix_master_track(target_track) and "video" in updated_data:
            updated_data.pop("video", None)
            effect_removed = True

        crossing_matrix_master = (
            device.is_matrix and
            (
                not device.is_matrix_master_track(target_track)
                if source_track is None
                else device.is_matrix_master_track(target_track) != device.is_matrix_master_track(source_track)
            )
        )

        crossing_strip_master = (
            device.is_hybrid         and
            source_track is not None and
            device.is_strip_master_track(target_track) != device.is_strip_master_track(source_track)
        )

        crossing_subsystem = (
            device.is_hybrid         and
            source_track is not None and
            device.is_matrix_track(source_track) != device.is_matrix_track(target_track)
        )

        has_segment_data = (
            "segments"       in updated_data or
            "segment_levels" in updated_data or
            "segment_layers" in updated_data
        )

        if (crossing_matrix_master or crossing_strip_master or crossing_subsystem) and has_segment_data:
            self.clear_glyph_segments(updated_data)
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
        self.filter_segments_for_track(updated_data, target_segments_count)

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

    def build_adjusted_brightness_glyph(
            self,
            glyph_identifier: int,
            glyph_data:       dict,
            delta:            int
        ) -> dict | None:

        glyph_item = self.glyph_controller.glyph_items.get(glyph_identifier)

        if glyph_item and glyph_item.keyframes:
            new_keyframes = self.adjust_keyframes_brightness(glyph_item.keyframes, delta)

            if new_keyframes is None:
                return None

            if "effect" in glyph_data and glyph_data["effect"]["name"] == "Fade":
                effect_settings = glyph_data["effect"].get("settings", {})
                new_settings    = {**effect_settings, "keyframes": new_keyframes}

                return GlyphEffects.apply_visual_effect(
                    copy.deepcopy(glyph_data),
                    "Fade",
                    new_settings
                )

            if "keyframes" in glyph_data:
                return {
                    **copy.deepcopy(glyph_data),
                    "keyframes": new_keyframes
                }

            return None

        if "brightness" not in glyph_data:
            return None

        current_brightness = glyph_data["brightness"]
        new_brightness     = max(0, min(100, current_brightness + delta))

        if new_brightness == current_brightness:
            return None

        return {
            **copy.deepcopy(glyph_data),
            "brightness": new_brightness
        }

    def calculate_ids_pan(self, glyph_identifiers: list[int]) -> float:
        if not self.composition or not glyph_identifiers:
            return 0.0

        centers = []

        for glyph_identifier in glyph_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if glyph_data is not None:
                centers.append(float(glyph_data["start"]) + float(glyph_data["duration"]) * 0.5)

        if not centers:
            return 0.0

        return self.glyph_controller.conductor.calculate_viewport_pan_for_ms(
            sum(centers) / float(len(centers))
        )

    def emit_brightness_feedback(
            self,
            after_state: dict,
            delta:       int
        ) -> None:

        direction_sound = "Up" if delta > 0 else "Down"
        pan             = self.calculate_ids_pan(list(after_state.keys()))

        Player.ui_player.play_sound(
            name        = f"Controls/Glyphs/Brightness{direction_sound}",
            pan         = pan,
            setting_key = "brightness_adjustment_sounds"
        )

        delta_prefix = "+" if delta > 0 else ""

        if len(after_state) != 1:
            self.tooltip_requested.emit(f"Brightness: {delta_prefix}{delta}% ({len(after_state)} glyphs)")
            return

        target_identifier = next(iter(after_state))
        item_reference    = self.glyph_controller.glyph_items[target_identifier]
        target_data       = after_state[target_identifier]
        tooltip_message   = (
            f"Keyframes: {delta_prefix}{delta}%"
            if item_reference.keyframes
            else f"Brightness: {target_data.get('brightness', 100)}%"
        )

        self.tooltip_requested.emit(tooltip_message)

    def adjust_selected_brightness(self, delta: int) -> None:
        if not self.composition:
            return

        selected_identifiers = self.glyph_controller.get_selected_glyph_ids()

        if not selected_identifiers:
            return

        before_state = {}
        after_state  = {}

        for glyph_identifier in selected_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data:
                continue

            updated_glyph = self.build_adjusted_brightness_glyph(glyph_identifier, glyph_data, delta)

            if updated_glyph is None:
                continue

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)
            after_state[glyph_identifier]  = updated_glyph

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state)

            for glyph_identifier in after_state:
                item = self.glyph_controller.glyph_items.get(glyph_identifier)

                if item:
                    item.update()

            self.elements_changed.emit()
            self.glyph_property_changed.emit("brightness")
            self.emit_brightness_feedback(after_state, delta)

        finally:
            self.composition.stop_batching()

    # Segment Modifications

    @staticmethod
    def has_custom_layers(segment_layers: list[dict] | None) -> bool:
        if not segment_layers:
            return False

        if len(segment_layers) > 1:
            return True

        layer = segment_layers[0]

        if layer.get("type", "draw") != "draw":
            return True

        if int(layer.get("opacity", 100)) != 100 or str(layer.get("blend_mode", "normal")) != "normal":
            return True

        return "clip_rect" in layer

    @staticmethod
    def build_shifted_segment_glyph(
            glyph_data:    dict,
            delta:         int,
            segment_count: int
        ) -> tuple[bool, dict | None]:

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
            return False, None

        if not shifted_segments:
            return True, None

        new_glyph_data             = copy.deepcopy(glyph_data)
        new_glyph_data["segments"] = shifted_segments
        new_glyph_data.pop("segment_layers", None)

        if shifted_levels is not None and any(level < 0.999 for level in shifted_levels):
            new_glyph_data["segment_levels"] = shifted_levels

        else:
            new_glyph_data.pop("segment_levels", None)

        return True, new_glyph_data

    def shift_selected_glyph_segments(self, delta: int) -> None:
        if not self.composition:
            return

        device              = Constants.DEVICES[self.composition.model]
        before_state        = {}
        after_state         = {}
        deleted_glyphs      = {}
        skipped_glyph_count = 0

        for glyph_identifier in self.glyph_controller.get_selected_glyph_ids():
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data:
                continue

            if "segments" not in glyph_data:
                skipped_glyph_count += 1
                continue

            segment_count = device.get_track_segment_count(glyph_data["track"])

            if not segment_count:
                skipped_glyph_count += 1
                continue

            changed, new_glyph_data = self.build_shifted_segment_glyph(glyph_data, delta, segment_count)

            if not changed:
                continue

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)

            if new_glyph_data is not None:
                after_state[glyph_identifier] = new_glyph_data

            else:
                deleted_glyphs[glyph_identifier] = copy.deepcopy(glyph_data)

        if not before_state:
            if skipped_glyph_count:
                Player.ui_player.play_sound(
                    name     = f"Alerts/Warnings/Warning{random.randint(1, 4)}",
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
                pan            = self.calculate_ids_pan(list(deleted_glyphs))

                Player.ui_player.play_sound(
                    name        = "Controls/Glyphs/Delete",
                    pan         = pan,
                    setting_key = "glyph_deletion_sound"
                )

                self.tooltip_requested.emit(
                    f"Deleted {deleted_count} glyph{'s' if deleted_count != 1 else ''}: "
                    f"shifting {direction_text} removed all active segments."
                )

            else:
                pan = self.calculate_ids_pan(list(after_state))

                Player.ui_player.play_sound(
                    name        = "Alerts/Clicks/Toggle3",
                    speed       = 1.1 if delta > 0 else 0.9,
                    pan         = pan,
                    setting_key = "other_glyph_sounds"
                )

        finally:
            self.composition.stop_batching()

    def shift_matrix_master_glyph_segments(
            self,
            source_leds:        list[int],
            delta:              int,
            device:             object,
            row_segment_to_led: dict[tuple[str, int], int]
        ) -> list[int] | None:

        target_leds = []

        for led_index in source_leds:
            if not 0 <= led_index < len(device.matrix_led_to_row_segment):
                return None

            source_track, segment = device.matrix_led_to_row_segment[led_index]
            source_row            = device.matrix_track_to_row[source_track]
            target_row            = source_row + delta

            if not 0 <= target_row < device.matrix_height:
                return None

            target_track   = device.matrix_tracks[target_row]
            source_start   = (device.matrix_width - device.matrix_rows[source_row]) // 2
            target_start   = (device.matrix_width - device.matrix_rows[target_row]) // 2
            target_segment = source_start + segment - target_start
            target_led     = row_segment_to_led.get((target_track, target_segment))

            if target_led is None:
                return None

            target_leds.append(target_led)

        return target_leds

    def shift_matrix_row_glyph_segments(
            self,
            track:    str,
            segments: list[int],
            delta:    int,
            device:   object
        ) -> tuple[list[int], str] | None:

        source_row = device.matrix_track_to_row[track]
        target_row = source_row + delta

        if not 0 <= target_row < device.matrix_height:
            return None

        target_track = device.matrix_tracks[target_row]
        source_start = (device.matrix_width - device.matrix_rows[source_row]) // 2
        target_start = (device.matrix_width - device.matrix_rows[target_row]) // 2

        if any(not 0 <= segment < device.matrix_rows[source_row] for segment in segments):
            return None

        target_segments = [
            source_start + segment - target_start
            for segment in segments
        ]

        if any(not 0 <= segment < device.matrix_rows[target_row] for segment in target_segments):
            return None

        return target_segments, target_track

    def build_vertical_shifted_matrix_glyph(
            self,
            glyph_data:         dict,
            delta:              int,
            device:             object,
            row_segment_to_led: dict[tuple[str, int], int]
        ) -> tuple[dict | None, bool]:

        track = glyph_data["track"]

        if device.is_matrix_master_track(track):
            target_leds = self.shift_matrix_master_glyph_segments(
                glyph_data["segments"],
                delta,
                device,
                row_segment_to_led
            )

            if target_leds is None or not target_leds:
                return None, True

            updated_track = track

        elif track in device.matrix_track_to_row:
            shifted_result = self.shift_matrix_row_glyph_segments(
                track,
                glyph_data["segments"],
                delta,
                device
            )

            if shifted_result is None:
                return None, True

            target_leds, updated_track = shifted_result

            if not target_leds:
                return None, True

        else:
            return None, False

        new_glyph_data             = copy.deepcopy(glyph_data)
        new_glyph_data["segments"] = target_leds
        new_glyph_data["track"]    = updated_track
        new_glyph_data.pop("segment_layers", None)

        existing_levels = glyph_data.get("segment_levels")

        if existing_levels is not None and len(existing_levels) == len(target_leds):
            new_glyph_data["segment_levels"] = list(existing_levels)

        else:
            new_glyph_data.pop("segment_levels", None)

        if new_glyph_data == glyph_data:
            return None, False

        return new_glyph_data, False

    def shift_selected_matrix_glyphs_vertical(self, delta: int) -> None:
        if not self.composition or delta not in (-1, 1):
            return

        device = Constants.DEVICES[self.composition.model]

        if not device.is_matrix:
            return

        before_state  = {}
        after_state   = {}
        blocked_count = 0

        row_segment_to_led = {
            (track, segment): led_index
            for led_index, (track, segment) in enumerate(device.matrix_led_to_row_segment)
        }

        for glyph_identifier in self.glyph_controller.get_selected_glyph_ids():
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data or "segments" not in glyph_data:
                continue

            new_glyph_data, is_blocked = self.build_vertical_shifted_matrix_glyph(
                glyph_data,
                delta,
                device,
                row_segment_to_led
            )

            if is_blocked:
                blocked_count += 1
                continue

            if new_glyph_data is None:
                continue

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)
            after_state[glyph_identifier]  = new_glyph_data

        if not after_state:
            if blocked_count:
                Player.ui_player.play_sound(
                    name     = f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                    lock_tag = "warning_shift_matrix"
                )
                self.tooltip_requested.emit("Cannot shift the whole drawing beyond the matrix.")

            return

        self.composition.start_batching()

        try:
            self.action_pushed.emit(
                Actions.ActionModify(
                    self.glyph_controller,
                    before_state,
                    after_state
                )
            )

            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state, animate_movement = True)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("segments")

            if any(before_state[identifier]["track"] != after_state[identifier]["track"] for identifier in after_state):
                self.glyph_property_changed.emit("track")

            self.occlusion_refresh_requested.emit()

            pan = self.calculate_ids_pan(list(after_state))

            Player.ui_player.play_sound(
                name        = "Alerts/Clicks/Toggle3",
                speed       = 1.1 if delta < 0 else 0.9,
                pan         = pan,
                setting_key = "other_glyph_sounds"
            )

            if blocked_count:
                self.tooltip_requested.emit("Some drawings could not be shifted without changing their shape.")

        finally:
            self.composition.stop_batching()

    @staticmethod
    def sample_matrix_source(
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

    def build_scaled_matrix_glyph(
            self,
            glyph_data:    dict,
            scale:         float,
            led_positions: list[tuple[int, int]]
        ) -> dict | None:

        segments        = glyph_data["segments"]
        levels          = glyph_data.get("segment_levels")
        resolved_levels = levels if levels is not None and len(levels) == len(segments) else [1.0] * len(segments)
        source          = {
            led_positions[led_index]: max(0.0, min(1.0, float(level)))
            for led_index, level in zip(segments, resolved_levels)
            if 0 <= led_index < len(led_positions)
        }

        active_positions = [
            position
            for position, level in source.items()
            if level > 0.0
        ]

        if not active_positions:
            return None

        min_row       = min(position[0] for position in active_positions)
        max_row       = max(position[0] for position in active_positions)
        min_column    = min(position[1] for position in active_positions)
        max_column    = max(position[1] for position in active_positions)
        center_row    = (min_row + max_row) / 2.0
        center_column = (min_column + max_column) / 2.0

        scaled_segments = []
        scaled_levels   = []

        for led_index, (row, column) in enumerate(led_positions):
            source_row    = center_row    + (row - center_row)       / scale
            source_column = center_column + (column - center_column) / scale
            level         = self.sample_matrix_source(source, source_row, source_column)

            if level > 0.001:
                scaled_segments.append(led_index)
                scaled_levels.append(round(level, 4))

        if not scaled_segments:
            return None

        updated_glyph             = copy.deepcopy(glyph_data)
        updated_glyph["segments"] = scaled_segments
        updated_glyph.pop("segment_layers", None)

        if any(level < 0.999 for level in scaled_levels):
            updated_glyph["segment_levels"] = scaled_levels

        else:
            updated_glyph.pop("segment_levels", None)

        if updated_glyph == glyph_data:
            return None

        return updated_glyph

    def scale_selected_matrix_glyphs(self, direction: int) -> None:
        if not self.composition or direction not in (-1, 1):
            return

        device = Constants.DEVICES[self.composition.model]

        if not device.is_matrix:
            return

        scale         = 1.1 ** direction
        led_positions = [
            (
                device.matrix_track_to_row[track],
                (device.matrix_width - device.matrix_rows[device.matrix_track_to_row[track]]) // 2 + segment
            )
            for track, segment in device.matrix_led_to_row_segment
        ]

        before_state = {}
        after_state  = {}

        for glyph_identifier in self.glyph_controller.get_selected_glyph_ids():
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if (
                not glyph_data or
                not device.is_matrix_master_track(glyph_data["track"]) or
                "segments" not in glyph_data
            ):
                continue

            updated_glyph = self.build_scaled_matrix_glyph(glyph_data, scale, led_positions)

            if updated_glyph is None:
                continue

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)
            after_state[glyph_identifier]  = updated_glyph

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.action_pushed.emit(
                Actions.ActionModify(
                    self.glyph_controller,
                    before_state,
                    after_state
                )
            )
            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state, animate_movement = True)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("segments")
            self.occlusion_refresh_requested.emit()

            pan = self.calculate_ids_pan(list(after_state))

            Player.ui_player.play_sound(
                name        = "Alerts/Clicks/Toggle1",
                speed       = 1.1 if direction > 0 else 0.9,
                pan         = pan,
                setting_key = "other_glyph_sounds"
            )

        finally:
            self.composition.stop_batching()

    @staticmethod
    def reset_incompatible_effects(after_state: dict, available_effects: list[str]) -> bool:
        reset_any_effect = False

        for glyph_data in after_state.values():
            effect_data = glyph_data.get("effect")
            effect_name = effect_data.get("name") if effect_data else None

            if effect_name and effect_name not in available_effects:
                glyph_data.pop("effect", None)
                reset_any_effect = True

        return reset_any_effect

    def apply_segments_to_glyphs(
            self,
            selected_ids:   list[int],
            segments:       list[bool] | list[float],
            segment_layers: list[dict] | None = None
        ) -> None:

        if not self.composition or not selected_ids:
            return

        original_glyphs = {
            glyph_identifier: self.composition.get_glyph(glyph_identifier)
            for glyph_identifier in selected_ids
        }

        levels           = [round(max(0.0, min(1.0, float(value))), 3) for value in segments]
        turned_on        = [index for index, level in enumerate(levels) if level > 0.0]
        turned_levels    = [levels[index] for index in turned_on]
        all_turned_on    = len(turned_on) == len(levels) and all(level == 1.0 for level in turned_levels)
        all_binary       = all(level in (0.0, 1.0) for level in levels)
        keep_layer_state = bool(segment_layers) and (not all_turned_on or self.has_custom_layers(segment_layers))

        before_state = {
            glyph_identifier: copy.deepcopy(original_glyphs[glyph_identifier])
            for glyph_identifier in selected_ids
        }

        after_state = {}
        had_video   = False

        for glyph_identifier in selected_ids:
            new_glyph = copy.deepcopy(original_glyphs[glyph_identifier])

            if "video" in new_glyph:
                new_glyph.pop("video", None)
                self.composition.cached_video_effects.pop(glyph_identifier, None)
                self.composition.video_event_starts.pop(glyph_identifier, None)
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

            if keep_layer_state:
                new_glyph["segment_layers"] = copy.deepcopy(segment_layers)

            else:
                new_glyph.pop("segment_layers", None)

            after_state[glyph_identifier] = new_glyph

        first_glyph          = original_glyphs[selected_ids[0]]
        device               = Constants.DEVICES[self.composition.model]
        available_effects, _ = GlyphEffects.get_effects_for_track(
            device,
            first_glyph["track"],
            has_custom_segments = not all_turned_on
        )

        if self.reset_incompatible_effects(after_state, available_effects):
            Windows.ErrorWindow(
                "Effect has been reset",
                "Heads up: custom segmentation doesn't work with applied effect, so we reset the effect."
            ).exec()

        modified_before = {
            glyph_identifier: before_state[glyph_identifier]
            for glyph_identifier in selected_ids
            if before_state[glyph_identifier] != after_state[glyph_identifier]
        }

        modified_after = {
            glyph_identifier: after_state[glyph_identifier]
            for glyph_identifier in selected_ids
            if before_state[glyph_identifier] != after_state[glyph_identifier]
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

        selected_identifiers = self.glyph_controller.get_selected_glyph_ids()

        if not selected_identifiers:
            return

        before_state = {}
        after_state  = {}

        for glyph_identifier in selected_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data or ("segments" not in glyph_data and "segment_layers" not in glyph_data):
                continue

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)

            updated_glyph = copy.deepcopy(glyph_data)
            self.clear_glyph_segments(updated_glyph)
            after_state[glyph_identifier] = updated_glyph

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("segments")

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

        selected_identifiers = self.glyph_controller.get_selected_glyph_ids()

        if not selected_identifiers:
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

        for glyph_identifier in selected_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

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

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)
            new_glyph_data                 = copy.deepcopy(glyph_data)
            new_glyph_data["start"]        = int(new_start)
            new_glyph_data["duration"]     = int(new_duration)
            after_state[glyph_identifier]  = new_glyph_data

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)

            for glyph_identifier, updated_glyph in after_state.items():
                if updated_glyph.get("video"):
                    self.composition.start_video_expansion(glyph_identifier, updated_glyph)

            self.glyph_controller.update_glyphs(after_state, animate_movement = True)
            self.elements_changed.emit()
            self.glyph_property_changed.emit("start")
            self.glyph_property_changed.emit("duration")
            self.occlusion_refresh_requested.emit()

        finally:
            self.composition.stop_batching()

    # Media and Video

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
        self.clear_glyph_segments(updated_data)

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

    # Vertical Movement and General Property Edits

    def can_move_glyphs_vertical(
            self,
            selected_identifiers: list[int],
            track_names:          list[str],
            direction:            int
        ) -> bool:

        for glyph_identifier in selected_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data:
                continue

            current_index = track_names.index(glyph_data["track"])
            target_index  = current_index + direction

            if target_index < 0 or target_index >= len(track_names):
                return False

        return True

    def trigger_vertical_refusal(
            self,
            selected_identifiers: list[int],
            direction:            int
        ) -> None:

        if self.vertical_refusal_direction == direction:
            return

        self.vertical_refusal_direction = direction
        pan                             = self.calculate_ids_pan(selected_identifiers)

        Player.ui_player.play_sound(
            name     = "Alerts/Deny",
            pan      = pan,
            lock_tag = "warning_move_track"
        )

        selected_items = [
            item
            for selected_identifier in selected_identifiers
            if (item := self.glyph_controller.glyph_items.get(selected_identifier)) is not None
        ]

        if not any(item.is_bumping_vertically for item in selected_items):
            Haptics.ui_haptics.thump(
                frequency_hz = 95.0,
                duration_ms  = 18.0,
                strength     = 0.65
            )

        self.vertical_refusal_items = selected_items

        for item in selected_items:
            item.start_vertical_refusal(direction)

    def move_selected_glyphs_vertical(self, direction: int) -> None:
        if not self.composition:
            return

        selected_identifiers = self.glyph_controller.get_selected_glyph_ids()

        if not selected_identifiers:
            return

        track_names = self.composition.track_names

        if not self.can_move_glyphs_vertical(selected_identifiers, track_names, direction):
            self.trigger_vertical_refusal(selected_identifiers, direction)
            return

        if self.vertical_refusal_items:
            self.reset_vertical_refusal_lock()

        else:
            self.vertical_refusal_direction = None

        before_state          = {}
        after_state           = {}
        removed_effects_count = 0
        device                = Constants.DEVICES[self.composition.model]

        for glyph_identifier in selected_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data:
                continue

            current_index = track_names.index(glyph_data["track"])
            target_track  = track_names[current_index + direction]

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)
            new_glyph_data                 = copy.deepcopy(glyph_data)
            new_glyph_data["track"]        = target_track

            if self.adapt_glyph_for_track_change(
                new_glyph_data,
                target_track,
                device,
                source_track = glyph_data["track"]
            ):
                removed_effects_count += 1

            after_state[glyph_identifier] = new_glyph_data

        self.composition.start_batching()

        try:
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)
            self.glyph_controller.update_glyphs(after_state, animate_movement = True)

            for glyph_identifier in after_state:
                item = self.glyph_controller.glyph_items.get(glyph_identifier)

                if item is not None:
                    item.pulse_vertical_tilt(direction)

            self.elements_changed.emit()
            self.glyph_property_changed.emit("track")
            self.occlusion_refresh_requested.emit()

            if removed_effects_count > 0:
                self.tooltip_requested.emit("Removed incompatible video or effect.")

            first_track = next(iter(after_state.values()))["track"]
            pitch       = self.glyph_controller.conductor.calculate_track_pitch(
                first_track,
                1.06 if direction < 0 else 0.94
            )
            pan         = self.calculate_ids_pan(list(after_state))

            Player.ui_player.play_sound(
                name        = "Alerts/Clicks/Toggle1",
                speed       = pitch,
                pan         = pan,
                setting_key = "other_glyph_sounds"
            )

        finally:
            self.composition.stop_batching()

    def reset_vertical_refusal_lock(self) -> None:
        self.vertical_refusal_direction = None

        for item in self.vertical_refusal_items:
            if sip.isdeleted(item):
                continue

            try:
                if item.scene() is not None:
                    item.end_vertical_refusal()

            except RuntimeError:
                pass

        self.vertical_refusal_items.clear()

    @staticmethod
    def resolve_modified_property_value(
            glyph_data:        dict,
            property_name:     str,
            property_value:    object,
            audio_duration_ms: float
        ) -> tuple[object, object]:

        if property_name == "duration":
            requested_duration = max(10, int(property_value))

            if audio_duration_ms <= 0:
                return requested_duration, glyph_data["duration"]

            maximum_duration = max(10, int(audio_duration_ms) - glyph_data["start"])
            return min(maximum_duration, requested_duration), glyph_data["duration"]

        if property_name in ("start", "track"):
            return property_value, glyph_data[property_name]

        resolved_value = (
            int(property_value)
            if property_name == "brightness" and property_value is not None
            else property_value
        )

        return resolved_value, glyph_data.get(property_name)

    def modify_selected_glyphs(
            self,
            property_name:     str,
            property_value:    object,
            audio_duration_ms: float
        ) -> None:

        if not self.composition:
            return

        selected_identifiers = self.glyph_controller.get_selected_glyph_ids()

        if not selected_identifiers:
            return

        before_state          = {}
        after_state           = {}
        animate_movement      = property_name in ("duration", "start", "track")
        removed_effects_count = 0
        device                = Constants.DEVICES[self.composition.model]

        for glyph_identifier in selected_identifiers:
            glyph_data = self.composition.get_glyph(glyph_identifier)

            if not glyph_data:
                continue

            resolved_value, current_value = self.resolve_modified_property_value(
                glyph_data,
                property_name,
                property_value,
                audio_duration_ms
            )

            if current_value == resolved_value:
                continue

            before_state[glyph_identifier] = copy.deepcopy(glyph_data)

            updated_data                = copy.deepcopy(glyph_data)
            updated_data[property_name] = resolved_value

            if property_name == "track" and self.adapt_glyph_for_track_change(
                updated_data,
                str(resolved_value),
                device,
                source_track = glyph_data["track"]
            ):
                removed_effects_count += 1

            after_state[glyph_identifier] = updated_data

        if not after_state:
            return

        self.composition.start_batching()

        try:
            self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
            self.composition.update_bunch_of_glyphs(after_state)

            if property_name == "duration":
                for glyph_identifier, updated_glyph in after_state.items():
                    if updated_glyph.get("video"):
                        self.composition.start_video_expansion(glyph_identifier, updated_glyph)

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

        for glyph_identifier in selected_ids:
            element = self.composition.get_glyph(glyph_identifier)

            if not element or element.get("video"):
                continue

            before_state[glyph_identifier] = copy.deepcopy(element)
            after_state[glyph_identifier]  = GlyphEffects.apply_visual_effect(element, effect_name, settings)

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