from __future__ import annotations

import copy
import random

from System.Common   import Constants
from System.Services import GlyphEffects

# Segment Utilities

def calculate_position_ratio(old_segments_count: int, new_segments_count: int) -> float:
    if old_segments_count <= 1:
        return 0.0

    return (new_segments_count - 1) / (old_segments_count - 1)

def scale_active_segments(
        active_segments:    list,
        position_ratio:     float,
        new_segments_count: int
    ) -> list:

    rounded_values = [round(active_value * position_ratio) for active_value in active_segments]

    return [max(0, min(new_segments_count - 1, value)) for value in rounded_values]

def resolve_unique_segments(rounded_values: list) -> list:
    unique_values = []

    for value in rounded_values:
        if unique_values and value == unique_values[-1]:
            continue

        unique_values.append(value)

    mapped_segments = [unique_values[0]]

    for index in range(1, len(unique_values)):
        gap = max(1, unique_values[index] - unique_values[index - 1])
        mapped_segments.append(mapped_segments[-1] + gap)

    return mapped_segments

def resolve_gap_segments(active_segments: list, position_ratio: float) -> list:
    mapped_segments = [round(active_segments[0] * position_ratio)]

    for index in range(1, len(active_segments)):
        gap_old_segments = active_segments[index] - active_segments[index - 1]
        gap_new_segments = max(1, round(gap_old_segments * position_ratio))
        mapped_segments.append(mapped_segments[-1] + gap_new_segments)

    return mapped_segments

def finalize_segments(mapped_segments: list, new_segments_count: int) -> list:
    overflow       = max(0, mapped_segments[-1] - (new_segments_count - 1))
    shifted_values = [max(0, value - overflow) for value in mapped_segments]
    final_segments = []

    for value in shifted_values:
        clamped_value = max(0, min(new_segments_count - 1, value))

        if not final_segments or clamped_value != final_segments[-1]:
            final_segments.append(clamped_value)

    return final_segments

def port_segments_function(
        old_segments_count:        int,
        new_segments_count:        int,
        active_segments:           list,
        duplicate_threshold_ratio: float = 0.5
    ) -> list:

    if not active_segments:
        return []

    position_ratio = calculate_position_ratio(old_segments_count, new_segments_count)
    rounded_values = scale_active_segments(active_segments, position_ratio, new_segments_count)

    duplicate_count = sum(1 for index in range(1, len(rounded_values)) if rounded_values[index] == rounded_values[index - 1])
    threshold       = duplicate_threshold_ratio * len(active_segments)

    if duplicate_count >= threshold:
        mapped_segments = resolve_unique_segments(rounded_values)

    if duplicate_count < threshold:
        mapped_segments = resolve_gap_segments(active_segments, position_ratio)

    return finalize_segments(mapped_segments, new_segments_count)

# Resampling Utilities

def find_nearest_coordinate_index(
        point_x:     float,
        point_y:     float,
        coordinates: list[tuple[float, float]]
    ) -> int:

    best_index    = 0
    best_distance = float("inf")

    for index, (candidate_x, candidate_y) in enumerate(coordinates):
        delta_x          = candidate_x - point_x
        delta_y          = candidate_y - point_y
        distance_squared = delta_x * delta_x + delta_y * delta_y

        if distance_squared < best_distance:
            best_distance = distance_squared
            best_index    = index

    return best_index

def map_band_indices(
        source_index: int,
        source_count: int,
        target_count: int
    ) -> list[int]:

    if source_count <= 0 or target_count <= 0:
        return []

    if source_count == target_count:
        return [source_index]

    if target_count > source_count:
        mapped_indices = [
            target_index
            for target_index in range(target_count)
            if min(source_count - 1, int((target_index + 0.5) * source_count / target_count)) == source_index
        ]

        if mapped_indices:
            return mapped_indices

    mapped_target = min(
        target_count - 1,
        int((source_index + 0.5) * target_count / source_count)
    )

    return [mapped_target]

def finalize_ported_segment_levels(
        target_levels: dict[int, float]
    ) -> tuple[list[int], list[float] | None]:

    if not target_levels:
        return [], None

    ordered_segments = sorted(target_levels.keys())
    ordered_levels   = [round(target_levels[segment], 3) for segment in ordered_segments]

    if all(level >= 0.999 for level in ordered_levels):
        return ordered_segments, None

    return ordered_segments, ordered_levels

def resample_linear_segments(
        source_count:   int,
        target_count:   int,
        segments:       list[int],
        segment_levels: list[float] | None = None
    ) -> tuple[list[int], list[float] | None]:

    if source_count <= 0 or target_count <= 0 or not segments:
        return [], None

    source_levels = [0.0] * source_count

    for index, segment_index in enumerate(segments):
        if not (0 <= segment_index < source_count):
            continue

        level                        = float(segment_levels[index]) if (segment_levels is not None and index < len(segment_levels)) else 1.0
        source_levels[segment_index] = max(0.0, min(1.0, level))

    target_levels: dict[int, float] = {}

    if target_count >= source_count:
        for target_index in range(target_count):
            source_index = min(source_count - 1, int((target_index + 0.5) * source_count / target_count))
            level        = source_levels[source_index]

            if level >= 0.02:
                target_levels[target_index] = level

        return finalize_ported_segment_levels(target_levels)

    buckets: dict[int, list[float]] = {}

    for source_index in range(source_count):
        target_index = min(target_count - 1, int((source_index + 0.5) * target_count / source_count))
        buckets.setdefault(target_index, []).append(source_levels[source_index])

    for target_index, bucket_values in buckets.items():
        average_level = sum(bucket_values) / len(bucket_values)

        if average_level >= 0.02:
            target_levels[target_index] = average_level

    return finalize_ported_segment_levels(target_levels)

def resample_matrix_master_segments(
        source_device:  object,
        target_device:  object,
        segments:       list[int],
        segment_levels: list[float] | None = None
    ) -> tuple[list[int], list[float] | None]:

    source_total = source_device.total_matrix_leds
    target_total = target_device.total_matrix_leds

    if source_total <= 0 or target_total <= 0 or not segments:
        return [], None

    source_levels = [0.0] * source_total

    for index, segment_index in enumerate(segments):
        if not (0 <= segment_index < source_total):
            continue

        level                        = float(segment_levels[index]) if (segment_levels is not None and index < len(segment_levels)) else 1.0
        source_levels[segment_index] = max(0.0, min(1.0, level))

    source_coordinates              = source_device.matrix_led_coordinates
    target_coordinates              = target_device.matrix_led_coordinates
    target_levels: dict[int, float] = {}

    if target_total >= source_total:
        for target_index, (target_x, target_y) in enumerate(target_coordinates):
            source_index = find_nearest_coordinate_index(target_x, target_y, source_coordinates)
            level        = source_levels[source_index]

            if level >= 0.02:
                target_levels[target_index] = level

        return finalize_ported_segment_levels(target_levels)

    buckets: dict[int, list[float]] = {}

    for source_index, (source_x, source_y) in enumerate(source_coordinates):
        target_index = find_nearest_coordinate_index(source_x, source_y, target_coordinates)
        buckets.setdefault(target_index, []).append(source_levels[source_index])

    for target_index in range(target_total):
        bucket_values = buckets.get(target_index)

        if bucket_values:
            resolved_level = sum(bucket_values) / len(bucket_values)

        else:
            target_x, target_y = target_coordinates[target_index]
            source_index       = find_nearest_coordinate_index(target_x, target_y, source_coordinates)
            resolved_level     = source_levels[source_index]

        if resolved_level >= 0.02:
            target_levels[target_index] = resolved_level

    return finalize_ported_segment_levels(target_levels)

def scale_glyph_brightness(
        glyph:        dict,
        scale_factor: float
    ) -> dict:

    clamped_scale = max(0.0, min(1.0, float(scale_factor)))

    if clamped_scale >= 0.999:
        return glyph

    scaled_glyph = copy.deepcopy(glyph)

    if "brightness" in scaled_glyph:
        scaled_glyph["brightness"] = max(1, int(round(scaled_glyph["brightness"] * clamped_scale)))

    if "keyframes" in scaled_glyph:
        scaled_glyph["keyframes"] = [
            (
                time_fraction,
                max(0, int(round(brightness_value * clamped_scale)))
            )
            for time_fraction, brightness_value in scaled_glyph["keyframes"]
        ]

    return scaled_glyph

# Glyph Factory

def make_glyph(
        base_glyph:     dict,
        track_name:     str,
        segments:       list = None,
        copy_effects:   bool = False,
        segment_levels: list = None
    ) -> dict:

    new_glyph          = copy.deepcopy(base_glyph)
    new_glyph["track"] = track_name

    if segments is None:
        new_glyph.pop("segments", None)
        new_glyph.pop("segment_levels", None)

    else:
        new_glyph["segments"] = list(segments)

        if segment_levels is not None and len(segment_levels) == len(segments):
            new_glyph["segment_levels"] = list(segment_levels)

        else:
            new_glyph.pop("segment_levels", None)

    if not copy_effects:
        new_glyph.pop("effect", None)
        new_glyph.pop("effects", None)

    return new_glyph

def expand_display_track_glyph(glyph: dict, model: str) -> list[dict]:
    device        = Constants.DEVICES[model]
    display_track = glyph["track"]

    if display_track == Constants.MASTER_TRACK_IDENTIFIER or device.is_segment_track(display_track):
        return [
            make_glyph(
                glyph,
                real_track,
                segments       = real_segments,
                copy_effects   = True,
                segment_levels = real_levels
            )
            for real_track, real_segments, real_levels in device.expand_display_track_with_levels(
                display_track,
                glyph.get("segments"),
                glyph.get("segment_levels")
            )
        ]

    return [glyph]

# Matrix To Matrix Strategy

def build_matrix_to_matrix_instances(
        glyph:         dict,
        source_device: object,
        target_device: object,
        copy_effects:  bool
    ) -> list[dict]:

    track = glyph["track"]

    if source_device.is_master_track(track):
        if "effect" in glyph and glyph["effect"]["name"] in GlyphEffects.get_matrix_effects():
            return [
                make_glyph(
                    glyph,
                    Constants.MASTER_TRACK_IDENTIFIER,
                    segments     = None,
                    copy_effects = copy_effects
                )
            ]

        if "segments" not in glyph:
            return [
                make_glyph(
                    glyph,
                    Constants.MASTER_TRACK_IDENTIFIER,
                    segments     = None,
                    copy_effects = copy_effects
                )
            ]

        ported_segments, ported_levels = resample_matrix_master_segments(
            source_device,
            target_device,
            glyph["segments"],
            glyph.get("segment_levels")
        )

        if not ported_segments:
            return []

        return [
            make_glyph(
                glyph,
                Constants.MASTER_TRACK_IDENTIFIER,
                segments       = ported_segments,
                copy_effects   = copy_effects,
                segment_levels = ported_levels
            )
        ]

    source_row  = int(track) - 1
    target_rows = map_band_indices(
        source_row,
        source_device.matrix_height,
        target_device.matrix_height
    )

    instances: list[dict] = []

    for target_row in target_rows:
        target_track = str(target_row + 1)

        if "segments" not in glyph:
            instances.append(
                make_glyph(
                    glyph,
                    target_track,
                    segments     = None,
                    copy_effects = copy_effects
                )
            )
            continue

        source_count                   = source_device.matrix_rows[source_row]
        target_count                   = target_device.matrix_rows[target_row]
        ported_segments, ported_levels = resample_linear_segments(
            source_count,
            target_count,
            glyph["segments"],
            glyph.get("segment_levels")
        )

        if not ported_segments:
            continue

        instances.append(
            make_glyph(
                glyph,
                target_track,
                segments       = ported_segments,
                copy_effects   = copy_effects,
                segment_levels = ported_levels
            )
        )

    return instances

def port_matrix_to_matrix(
        port_to:     str,
        composition: object
    ) -> list:

    source_device    = Constants.DEVICES[composition.model]
    target_device    = Constants.DEVICES[port_to]
    singles, effects = composition.sorted_glyphs()
    ported_glyphs    = []

    for effect in effects:
        target_instances = build_matrix_to_matrix_instances(
            effect,
            source_device,
            target_device,
            copy_effects = True
        )

        for instance in target_instances:
            ported_glyphs.extend(
                GlyphEffects.effect_to_glyph(
                    instance,
                    composition.bpm,
                    port_to
                )
            )

    for single in singles:
        ported_glyphs.extend(
            build_matrix_to_matrix_instances(
                single,
                source_device,
                target_device,
                copy_effects = False
            )
        )

    return ported_glyphs

# Matrix To Glyph Strategy

def extract_matrix_event_points(
        event:         dict,
        source_device: object
    ) -> list[tuple[int, int, float]]:

    track          = event["track"]
    segment_levels = event.get("segment_levels")
    points: list[tuple[int, int, float]] = []

    if source_device.is_master_track(track):
        active_leds = event.get("segments")

        if active_leds is None:
            active_leds = list(range(source_device.total_matrix_leds))

        for index, led_index in enumerate(active_leds):
            if not (0 <= led_index < len(source_device.matrix_led_to_row_segment)):
                continue

            row_str, segment_index = source_device.matrix_led_to_row_segment[led_index]
            row_index              = int(row_str) - 1
            row_width              = source_device.matrix_rows[row_index]
            start_column           = (source_device.matrix_width - row_width) // 2
            column_index           = start_column + segment_index
            level                  = float(segment_levels[index]) if (segment_levels is not None and index < len(segment_levels)) else 1.0

            points.append((row_index, column_index, max(0.0, min(1.0, level))))

        return points

    row_index    = int(track) - 1
    row_width    = source_device.matrix_rows[row_index]
    start_column = (source_device.matrix_width - row_width) // 2
    active_segs  = event.get("segments")

    if active_segs is None:
        active_segs = list(range(row_width))

    for index, segment_index in enumerate(active_segs):
        if not (0 <= segment_index < row_width):
            continue

        column_index = start_column + segment_index
        level        = float(segment_levels[index]) if (segment_levels is not None and index < len(segment_levels)) else 1.0

        points.append((row_index, column_index, max(0.0, min(1.0, level))))

    return points

def project_matrix_event_to_glyph(
        event:         dict,
        source_device: object,
        target_device: object
    ) -> list[dict]:

    points = extract_matrix_event_points(event, source_device)

    if not points:
        return []

    source_height = source_device.matrix_height
    source_width  = source_device.matrix_width

    if target_device.master_track_mode is Constants.MasterTrackMode.MIRROR_ZONES:
        bar_count                    = target_device.master_track_segments
        bar_buckets: dict[int, list] = {}

        for row_index, _, level in points:
            if level <= 0.0:
                continue

            target_segment = min(bar_count - 1, int((row_index + 0.5) * bar_count / source_height))
            bar_buckets.setdefault(target_segment, []).append(level)

        if not bar_buckets:
            return []

        target_levels = {
            segment_index: sum(values) / len(values)
            for segment_index, values in bar_buckets.items()
        }
        ported_segments, ported_levels = finalize_ported_segment_levels(target_levels)

        return [
            make_glyph(
                event,
                "1",
                segments       = ported_segments,
                copy_effects   = False,
                segment_levels = ported_levels
            )
        ]

    track_segment_buckets: dict[str, dict[int, list[float]]] = {}
    track_flat_buckets:    dict[str, list[float]]           = {}
    target_track_count                                      = target_device.base_tracks

    for row_index, column_index, level in points:
        if level <= 0.0:
            continue

        target_track_index = min(target_track_count - 1, int((row_index + 0.5) * target_track_count / source_height))
        target_track       = str(target_track_index + 1)

        if target_track in target_device.segments_map:
            segment_count  = target_device.segments_map[target_track]
            target_segment = min(segment_count - 1, int((column_index + 0.5) * segment_count / source_width))
            track_segment_buckets.setdefault(target_track, {}).setdefault(target_segment, []).append(level)

        else:
            track_flat_buckets.setdefault(target_track, []).append(level)

    output_glyphs: list[dict] = []

    for target_track, segment_buckets in track_segment_buckets.items():
        target_levels = {
            segment_index: sum(values) / len(values)
            for segment_index, values in segment_buckets.items()
        }
        ported_segments, ported_levels = finalize_ported_segment_levels(target_levels)

        if not ported_segments:
            continue

        output_glyphs.append(
            make_glyph(
                event,
                target_track,
                segments       = ported_segments,
                copy_effects   = False,
                segment_levels = ported_levels
            )
        )

    for target_track, flat_values in track_flat_buckets.items():
        average_level = sum(flat_values) / len(flat_values)

        if average_level < 0.02:
            continue

        flat_glyph = make_glyph(
            event,
            target_track,
            segments     = None,
            copy_effects = False
        )
        output_glyphs.append(scale_glyph_brightness(flat_glyph, average_level))

    return output_glyphs

def port_matrix_to_glyph(
        port_to:     str,
        composition: object
    ) -> list:

    source_device    = Constants.DEVICES[composition.model]
    target_device    = Constants.DEVICES[port_to]
    singles, effects = composition.sorted_glyphs()
    ported_glyphs    = []

    for effect in effects:
        effect_name = effect["effect"]["name"]
        is_full_master = (
            source_device.is_master_track(effect["track"]) and
            "segments" not in effect and
            effect_name not in GlyphEffects.get_matrix_effects()
        )

        if is_full_master:
            master_copy = make_glyph(
                effect,
                Constants.MASTER_TRACK_IDENTIFIER,
                segments     = None,
                copy_effects = True
            )
            ported_glyphs.extend(
                GlyphEffects.effect_to_glyph(
                    master_copy,
                    composition.bpm,
                    port_to
                )
            )
            continue

        expanded_events = GlyphEffects.effect_to_glyph(
            effect,
            composition.bpm,
            composition.model
        )

        for event in expanded_events:
            ported_glyphs.extend(
                project_matrix_event_to_glyph(
                    event,
                    source_device,
                    target_device
                )
            )

    for single in singles:
        is_full_master = (
            source_device.is_master_track(single["track"]) and
            "segments" not in single
        )

        if is_full_master:
            ported_glyphs.append(
                make_glyph(
                    single,
                    Constants.MASTER_TRACK_IDENTIFIER,
                    segments     = None,
                    copy_effects = False
                )
            )
            continue

        ported_glyphs.extend(
            project_matrix_event_to_glyph(
                single,
                source_device,
                target_device
            )
        )

    return ported_glyphs

# Glyph To Matrix Strategy

def project_glyph_instance_to_matrix(
        glyph:         dict,
        source_device: object,
        target_device: object,
        copy_effects:  bool
    ) -> list[dict]:

    instances: list[dict] = []

    if source_device.master_track_mode is Constants.MasterTrackMode.MIRROR_ZONES:
        bar_count     = source_device.master_track_segments
        active_slots  = glyph.get("segments")
        source_levels = glyph.get("segment_levels")

        if active_slots is None:
            active_slots = list(range(bar_count))

        for index, slot_index in enumerate(active_slots):
            if not (0 <= slot_index < bar_count):
                continue

            level       = float(source_levels[index]) if (source_levels is not None and index < len(source_levels)) else 1.0
            target_rows = map_band_indices(slot_index, bar_count, target_device.matrix_height)

            for target_row in target_rows:
                row_glyph = make_glyph(
                    glyph,
                    str(target_row + 1),
                    segments     = None,
                    copy_effects = copy_effects
                )
                instances.append(scale_glyph_brightness(row_glyph, level))

        return instances

    track_index = int(glyph["track"]) - 1
    target_rows = map_band_indices(
        track_index,
        source_device.base_tracks,
        target_device.matrix_height
    )

    for target_row in target_rows:
        target_track = str(target_row + 1)

        if "segments" not in glyph:
            instances.append(
                make_glyph(
                    glyph,
                    target_track,
                    segments     = None,
                    copy_effects = copy_effects
                )
            )
            continue

        source_count                   = source_device.segments_map.get(glyph["track"], 1)
        target_count                   = target_device.matrix_rows[target_row]
        ported_segments, ported_levels = resample_linear_segments(
            source_count,
            target_count,
            glyph["segments"],
            glyph.get("segment_levels")
        )

        if not ported_segments:
            continue

        instances.append(
            make_glyph(
                glyph,
                target_track,
                segments       = ported_segments,
                copy_effects   = copy_effects,
                segment_levels = ported_levels
            )
        )

    return instances

def port_glyph_to_matrix(
        port_to:     str,
        composition: object
    ) -> list:

    source_device    = Constants.DEVICES[composition.model]
    target_device    = Constants.DEVICES[port_to]
    singles, effects = composition.sorted_glyphs()
    ported_glyphs    = []

    for effect in effects:
        is_full_master = (
            source_device.is_master_track(effect["track"]) and
            "segments" not in effect
        )

        if is_full_master:
            master_copy = make_glyph(
                effect,
                Constants.MASTER_TRACK_IDENTIFIER,
                segments     = None,
                copy_effects = True
            )
            ported_glyphs.extend(
                GlyphEffects.effect_to_glyph(
                    master_copy,
                    composition.bpm,
                    port_to
                )
            )
            continue

        effect_name           = effect["effect"]["name"]
        effect_configuration  = GlyphEffects.EffectsConfig.get(effect_name, {})
        is_segmented_effect   = bool(effect_configuration.get("segmented", False))
        is_segment_bar_effect = source_device.is_segment_track(effect["track"]) or (
            source_device.master_track_mode is Constants.MasterTrackMode.MIRROR_ZONES and
            source_device.is_master_track(effect["track"])
        )

        if is_segmented_effect or is_segment_bar_effect:
            expanded_source_events = []

            for expanded in expand_display_track_glyph(effect, composition.model):
                expanded_source_events.extend(
                    GlyphEffects.effect_to_glyph(
                        expanded,
                        composition.bpm,
                        composition.model
                    )
                )

            for source_event in expanded_source_events:
                ported_glyphs.extend(
                    project_glyph_instance_to_matrix(
                        source_event,
                        source_device,
                        target_device,
                        copy_effects = False
                    )
                )
            continue

        for expanded in expand_display_track_glyph(effect, composition.model):
            target_instances = project_glyph_instance_to_matrix(
                expanded,
                source_device,
                target_device,
                copy_effects = True
            )

            for instance in target_instances:
                ported_glyphs.extend(
                    GlyphEffects.effect_to_glyph(
                        instance,
                        composition.bpm,
                        port_to
                    )
                )

    for single in singles:
        is_full_master = (
            source_device.is_master_track(single["track"]) and
            "segments" not in single
        )

        if is_full_master:
            ported_glyphs.append(
                make_glyph(
                    single,
                    Constants.MASTER_TRACK_IDENTIFIER,
                    segments     = None,
                    copy_effects = False
                )
            )
            continue

        for expanded in expand_display_track_glyph(single, composition.model):
            ported_glyphs.extend(
                project_glyph_instance_to_matrix(
                    expanded,
                    source_device,
                    target_device,
                    copy_effects = False
                )
            )

    return ported_glyphs

# Glyph To Glyph Strategy

def process_dictionary_track(
        track: dict
    ) -> dict:

    mode     = track.get("mode")
    variants = track.get("variants", [])

    if mode != "random" or not variants:
        return track

    chosen_variant = random.choice(variants)

    return chosen_variant

def get_target_track(
        port_from: str,
        port_to:   str,
        glyph:     dict
    ) -> list:

    glyph_track = glyph["track"]
    model_map   = Constants.PORT_MAPS[port_from]["to"][port_to]
    track_data  = model_map[glyph_track]

    if "effect" in glyph:
        effect_name = glyph["effect"]["name"]

        if effect_name in GlyphEffects.get_segmented_effects():
            return model_map["effects"]["segments"][glyph_track]

    if "segments" in glyph:
        return model_map["effects"]["segments"][glyph_track]

    if isinstance(track_data, list):
        if track_data and isinstance(track_data[0], dict):
            return process_dictionary_track(random.choice(track_data))

        return track_data

    if isinstance(track_data, dict):
        return process_dictionary_track(track_data)

    return track_data

def convert_effect_to_ported_glyphs(
        effect:            dict,
        target_tracks:     list,
        composition_model: str,
        port_to:           str,
        beats_per_minute:  float
    ) -> list:

    output_glyphs = []

    if "segments" in effect:
        source_map = Constants.DEVICES[composition_model].segments_map
        dest_map   = Constants.DEVICES[port_to].segments_map

        segment_source      = source_map.get(effect["track"])
        segment_destination = dest_map.get(target_tracks[0])

        if segment_source and segment_destination:
            ported_segments = port_segments_function(segment_source, segment_destination, effect["segments"])

            effect_for_conversion             = effect.copy()
            effect_for_conversion["track"]    = target_tracks[0]
            effect_for_conversion["segments"] = ported_segments

            output_glyphs.extend(GlyphEffects.effect_to_glyph(effect_for_conversion, beats_per_minute, port_to))
            return output_glyphs

    for track_item in target_tracks:
        if isinstance(track_item, tuple):
            track_name, segment = track_item
            effect_copy         = make_glyph(effect, track_name, segments = [segment], copy_effects = True)

        else:
            effect_copy = make_glyph(effect, track_item, segments = None, copy_effects = True)

        output_glyphs.extend(GlyphEffects.effect_to_glyph(effect_copy, beats_per_minute, port_to))

    return output_glyphs

def convert_single_to_ported_glyphs(
        single:            dict,
        target_tracks:     list,
        composition_model: str,
        port_to:           str
    ) -> list:

    output_glyphs = []

    if "segments" not in single:
        for track_item in target_tracks:
            if isinstance(track_item, tuple):
                track_name, segment = track_item
                new_glyph           = make_glyph(single, track_name, segments = [segment])

            else:
                new_glyph = make_glyph(single, track_item, segments = None)

            output_glyphs.append(new_glyph)

        return output_glyphs

    chosen_target      = target_tracks[0]
    port_segments_from = Constants.DEVICES[composition_model].segments_map[single["track"]]
    port_segments_to   = Constants.DEVICES[port_to].segments_map[chosen_target]

    ported_segments = port_segments_function(port_segments_from, port_segments_to, single["segments"])

    output_glyphs.append(make_glyph(single, chosen_target, segments = ported_segments))

    return output_glyphs

def port_glyph_to_glyph(
        port_to:     str,
        composition: object
    ) -> list:

    singles, effects = composition.sorted_glyphs()
    ported_glyphs    = []

    expanded_effects = [
        expanded
        for effect in effects
        for expanded in expand_display_track_glyph(effect, composition.model)
    ]

    expanded_singles = [
        expanded
        for single in singles
        for expanded in expand_display_track_glyph(single, composition.model)
    ]

    for effect in expanded_effects:
        target_tracks = get_target_track(composition.model, port_to, effect)

        ported_glyphs.extend(
            convert_effect_to_ported_glyphs(
                effect,
                target_tracks,
                composition.model,
                port_to,
                composition.bpm
            )
        )

    for single in expanded_singles:
        target_tracks = get_target_track(composition.model, port_to, single)

        ported_glyphs.extend(
            convert_single_to_ported_glyphs(
                single,
                target_tracks,
                composition.model,
                port_to
            )
        )

    return ported_glyphs

# Strategy Dispatcher

def port_glyphs(port_to: str, composition: object) -> list:
    source_device = Constants.DEVICES[composition.model]
    target_device = Constants.DEVICES[port_to]

    strategy_map = {
        (True,  True):  port_matrix_to_matrix,
        (True,  False): port_matrix_to_glyph,
        (False, True):  port_glyph_to_matrix,
        (False, False): port_glyph_to_glyph
    }

    porting_strategy = strategy_map[(source_device.is_matrix, target_device.is_matrix)]

    return porting_strategy(port_to, composition)