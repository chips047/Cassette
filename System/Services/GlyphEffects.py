from __future__ import annotations

import math
import random

from loguru import logger

from System.Common import Constants

# Data Extraction and Parsing

def parse_effect_arguments(configuration: dict, settings_metadata: list[dict]) -> dict:
    arguments = {}

    for metadata in settings_metadata:
        argument_name = metadata.get("key")
        if not argument_name:
            continue

        try:
            default_value            = metadata.get("default", 1)
            arguments[argument_name] = configuration.get(argument_name, default_value)

        except Exception as error:
            logger.error(f"Couldn't parse effect arguments: {error}. Effect: {configuration}, {settings_metadata}")

    return arguments

def extract_glyph_data(glyph: dict, model: str | None) -> dict:
    start           = glyph["start"]
    duration        = glyph["duration"]
    end             = start + duration
    track           = glyph["track"]
    brightness      = glyph.get("brightness", 100)
    active_segments = glyph.get("segments")
    segment_levels  = glyph.get("segment_levels")

    device = Constants.DEVICES.get(model) if model else None

    if not device:
        total_segments = 30

    else:
        total_segments = device.get_track_segment_count(track)

    return {
        "start":           start,
        "end":             end,
        "duration":        duration,
        "track":           track,
        "brightness":      brightness,
        "total_segments":  total_segments,
        "active_segments": active_segments,
        "segment_levels":  segment_levels
    }

def resolve_target_segments(glyph_data: dict) -> list[int]:
    if glyph_data.get("active_segments"):
        return sorted(list(glyph_data["active_segments"]))

    total = glyph_data.get("total_segments")
    
    if not total:
        return []

    return list(range(total))

# Event Creation

def create_glyph_event(
        track:          str,
        start:          float,
        duration:       float,
        segments:       list[int]                       | None = None,
        brightness:     int                             | None = None,
        keyframes:      list[tuple[float, int | float]] | None = None,
        easing:         str                             | None = None,
        segment_levels: list[float]                     | None = None
    ) -> dict:

    event = {
        "start":    start,
        "duration": duration,
        "track":    track
    }

    if segments is not None:
        event["segments"] = segments

        if segment_levels is not None and len(segment_levels) == len(segments):
            event["segment_levels"] = segment_levels

    if keyframes is not None:
        event["keyframes"] = keyframes

        if easing is not None:
            event["easing"] = easing

    elif brightness is not None:
        event["brightness"] = brightness

    return event

# Effect Application

def apply_visual_effect(
        glyph:    dict,
        name:     str,
        settings: dict
    ) -> dict:

    if name == "None":
        glyph.pop("effect", None)
        return glyph

    glyph["effect"] = {
        "name":     name,
        "settings": settings
    }

    if name != "Fade":
        return glyph

    brightness = glyph.get("brightness", 100)
    mode       = settings.get("mode", "fade_out")

    if "keyframes" in settings:
        glyph["effect"]["settings"]["keyframes"] = settings["keyframes"]
        return glyph

    keyframes_map = {
        "custom":      [(0.0, brightness), (1.0, brightness)],
        "fade_out":    [(0.0, brightness), (1.0, 0)],
        "fade_in":     [(0.0, 0),          (1.0, brightness)],
        "fade_in_out": [(0.0, 0),          (0.5, brightness), (1.0, 0)]
    }

    glyph["effect"]["settings"]["keyframes"] = keyframes_map.get(mode, keyframes_map["fade_out"])

    return glyph

def effect_to_glyph(
        glyph: dict,
        bpm:   int | float,
        model: str | None = None
    ) -> list[dict]:

    if "effect" not in glyph:
        return []

    name          = glyph["effect"]["name"]
    configuration = glyph["effect"]["settings"]

    effect_information = EffectsConfig.get(name)

    if not effect_information:
        return []

    effect_function   = effect_information["function"]
    settings_metadata = effect_information["settings"]
    keyword_arguments = parse_effect_arguments(configuration, settings_metadata)

    events = effect_function(
        glyph,
        model,
        bpm,
        **keyword_arguments
    )

    active_segments = glyph.get("segments")
    segment_levels  = glyph.get("segment_levels")

    if active_segments and segment_levels and len(active_segments) == len(segment_levels):
        level_map = dict(zip(active_segments, segment_levels))

        for event in events:
            event_segments = event.get("segments")

            if event_segments is not None:
                effect_levels = event.get("segment_levels", [])

                event["segment_levels"] = [
                    level_map.get(segment_index, 1.0) *
                    (effect_levels[index] if index < len(effect_levels) else 1.0)
                    for index, segment_index in enumerate(event_segments)
                ]

            else:
                event["segments"]       = list(active_segments)
                event["segment_levels"] = list(segment_levels)

    return events

# Simple Effects

def fade_effect(
        glyph:  dict,
        model:  str | None,
        bpm:    int | float,
        mode:   str,
        easing: str
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)

    if glyph_data["duration"] <= 0:
        return []

    event = create_glyph_event(
        track     = glyph_data["track"],
        start     = glyph_data["start"],
        duration  = glyph_data["duration"],
        segments  = glyph_data["active_segments"],
        keyframes = glyph["effect"]["settings"]["keyframes"],
        easing    = easing
    )

    event["mode"] = mode

    return [event]


def strobe_effect(
        glyph:             dict,
        model:             str | None,
        bpm:               int | float,
        frequency:         int | float        = 1,
        duty_cycle:        int | float        = 50,
        first_brightness:  int                = 100,
        second_brightness: int                = 0,
        bpm_snap:          int | float | bool = False
    ) -> list[dict]:

    if bpm_snap:
        frequency = (bpm / 60) * float(bpm_snap)

    glyph_data = extract_glyph_data(glyph, model)

    if frequency <= 0 or glyph_data["duration"] <= 0:
        return []

    duty_ratio   = max(0.05, min(0.95, float(duty_cycle) / 100.0))
    interval     = 1000.0 / frequency
    current_time = glyph_data["start"]
    output       = []

    while current_time < glyph_data["end"]:
        first_duration  = min(interval * duty_ratio, glyph_data["end"] - current_time)
        time_off        = current_time + first_duration
        second_duration = min(interval * (1.0 - duty_ratio), glyph_data["end"] - time_off)

        if first_duration > 0:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time,
                    duration   = first_duration,
                    segments   = glyph_data["active_segments"],
                    brightness = first_brightness
                )
            )

        if second_duration > 0:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = time_off,
                    duration   = second_duration,
                    segments   = glyph_data["active_segments"],
                    brightness = second_brightness
                )
            )

        current_time += interval

    return output

# Tempo Effects

def bpm_effect(
        glyph:         dict,
        model:         str | None,
        bpm:           int | float,
        multiplier:    int | float,
        mode:          str         = "Standard",
        decay_length:  int | float = 50,
        enable_fading: bool        = True
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    
    if bpm <= 0 or multiplier <= 0 or glyph_data["duration"] <= 0:
        return []

    target_segments = resolve_target_segments(glyph_data)

    if mode == "Dispersion" and not target_segments:
        mode = "Standard"

    actual_bpm      = bpm * multiplier
    beat_interval   = 60000.0 / actual_bpm
    current_time    = glyph_data["start"]
    brightness      = glyph_data["brightness"]
    dim_brightness  = max(5, int(brightness * 0.2))
    decay_ratio     = max(0.1, min(1.0, float(decay_length) / 100.0))
    tick_counter    = 0
    output          = []

    segment_count   = len(target_segments) if target_segments else 1
    center_position = (segment_count - 1) / 2.0
    max_distance    = max(1.0, center_position)

    while current_time < glyph_data["end"]:
        beat_end     = min(current_time + beat_interval, glyph_data["end"])
        sub_duration = beat_end - current_time

        if sub_duration <= 0:
            break

        current_brightness = brightness

        if enable_fading and multiplier > 1:
            tick_counter += 1

            if tick_counter % int(multiplier) != 1:
                current_brightness = dim_brightness

        if mode == "Standard":
            pulse_duration = min(sub_duration * decay_ratio, beat_interval * decay_ratio)
            output.append(
                create_glyph_event(
                    track     = glyph_data["track"],
                    start     = current_time,
                    duration  = pulse_duration,
                    segments  = glyph_data["active_segments"],
                    keyframes = [(0.0, current_brightness), (1.0, 0)],
                    easing    = "linear"
                )
            )

        elif mode == "Punch":
            punch_ratio    = min(0.45, decay_ratio * 0.6)
            punch_duration = min(sub_duration * punch_ratio, beat_interval * punch_ratio)
            hold_point     = min(0.18, 25.0 / max(1.0, punch_duration))

            output.append(
                create_glyph_event(
                    track     = glyph_data["track"],
                    start     = current_time,
                    duration  = punch_duration,
                    segments  = glyph_data["active_segments"],
                    keyframes = [
                        (0.0, current_brightness),
                        (hold_point, current_brightness),
                        (0.45, int(current_brightness * 0.15)),
                        (1.0, 0)
                    ],
                    easing    = "linear"
                )
            )

        elif mode == "Dispersion":
            for index, segment_index in enumerate(target_segments):
                distance_ratio   = abs(index - center_position) / max_distance
                segment_duration = max(15.0, sub_duration * decay_ratio * (0.25 + 0.75 * distance_ratio))
                hold_ratio       = max(0.08, 0.35 * distance_ratio)

                output.append(
                    create_glyph_event(
                        track     = glyph_data["track"],
                        start     = current_time,
                        duration  = segment_duration,
                        segments  = [segment_index],
                        keyframes = [
                            (0.0, current_brightness),
                            (hold_ratio, current_brightness),
                            (1.0, 0)
                        ],
                        easing    = "linear"
                    )
                )

        elif mode == "Pumping":
            active_duration = min(sub_duration * decay_ratio, beat_interval * decay_ratio)
            active_start    = current_time + (sub_duration - active_duration)

            output.append(
                create_glyph_event(
                    track     = glyph_data["track"],
                    start     = active_start,
                    duration  = active_duration,
                    segments  = glyph_data["active_segments"],
                    keyframes = [
                        (0.0, 0),
                        (0.6, int(current_brightness * 0.25)),
                        (1.0, current_brightness)
                    ],
                    easing    = "linear"
                )
            )

        elif mode == "Heartbeat":
            first_pulse_duration  = min(sub_duration * 0.35 * decay_ratio, beat_interval * 0.35 * decay_ratio)
            second_pulse_duration = min(sub_duration * 0.45 * decay_ratio, beat_interval * 0.45 * decay_ratio)
            second_pulse_start    = current_time + sub_duration * 0.4

            output.append(
                create_glyph_event(
                    track     = glyph_data["track"],
                    start     = current_time,
                    duration  = first_pulse_duration,
                    segments  = glyph_data["active_segments"],
                    keyframes = [(0.0, int(current_brightness * 0.6)), (1.0, 0)],
                    easing    = "linear"
                )
            )

            if second_pulse_start < glyph_data["end"]:
                output.append(
                    create_glyph_event(
                        track     = glyph_data["track"],
                        start     = second_pulse_start,
                        duration  = min(second_pulse_duration, glyph_data["end"] - second_pulse_start),
                        segments  = glyph_data["active_segments"],
                        keyframes = [(0.0, current_brightness), (1.0, 0)],
                        easing    = "linear"
                    )
                )

        current_time += beat_interval

    return output

def sparkle_effect(
        glyph:      dict,
        model:      str | None,
        bpm:        int | float,
        multiplier: int | float,
        density:    int  = 1,
        fade_out:   bool = True
    ) -> list[dict]:

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)

    if not target_segments or bpm <= 0 or multiplier <= 0 or glyph_data["duration"] <= 0:
        return []

    frequency        = (bpm * multiplier) / 60.0
    interval         = 1000.0 / frequency
    current_time     = glyph_data["start"]
    sample_count     = max(1, min(density, len(target_segments)))
    keyframes_value  = [(0.0, glyph_data["brightness"]), (1.0, 0)] if fade_out else None
    brightness_value = None if fade_out else glyph_data["brightness"]
    easing_value     = "linear" if fade_out else None
    output           = []

    while current_time < glyph_data["end"] - 1e-9:
        next_time     = min(current_time + interval, glyph_data["end"])
        step_duration = next_time - current_time
        chosen_points = random.sample(target_segments, sample_count)

        output.append(
            create_glyph_event(
                track      = glyph_data["track"],
                start      = current_time,
                duration   = step_duration,
                segments   = sorted(chosen_points),
                brightness = brightness_value,
                keyframes  = keyframes_value,
                easing     = easing_value
            )
        )

        current_time = next_time

    return output

# Segment Effects

def sidebeat_effect(
        glyph: dict,
        model: str | None,
        bpm:   int | float,
        part:  str
    ) -> list[dict]:

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)
    total_count     = len(target_segments)

    if total_count == 0 or glyph_data["duration"] <= 0:
        return []

    if total_count < 3:
        return [
            create_glyph_event(
                track      = glyph_data["track"],
                start      = glyph_data["start"],
                duration   = glyph_data["duration"],
                segments   = target_segments,
                brightness = 100
            )
        ]

    segments_in_one_part = max(1, total_count // 3)
    time_per_segment     = glyph_data["duration"] / segments_in_one_part / 2.0

    left_part  = target_segments[:segments_in_one_part]
    right_part = list(reversed(target_segments[-segments_in_one_part:]))

    part_modes = {
        "left":  [left_part],
        "right": [right_part],
        "both":  [left_part, right_part]
    }

    segments_groups = part_modes.get(part, [left_part, right_part])
    output          = []

    for part_segments in segments_groups:
        for segment_step_index, segment_index in enumerate(part_segments):
            shrink_offset    = time_per_segment * segment_step_index
            segment_start    = glyph_data["start"] + shrink_offset
            segment_duration = glyph_data["duration"] - 2 * shrink_offset

            if segment_duration <= 0:
                continue

            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = segment_start,
                    duration   = segment_duration,
                    segments   = [segment_index],
                    brightness = 100
                )
            )

    return output

def fill_effect(
        glyph:  dict,
        model:  str | None,
        bpm:    int | float,
        side:   int  = 1,
        invert: bool = False
    ) -> list[dict]:

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)

    if not target_segments or glyph_data["duration"] <= 0:
        return []

    if side == 1:
        ordered_segments = target_segments

    else:
        ordered_segments = list(reversed(target_segments))

    segment_step = glyph_data["duration"] / len(ordered_segments)
    output       = []

    if invert:
        keyframes_value = [(0.0, glyph_data["brightness"]), (1.0, 0)]

    else:
        keyframes_value = [(0.0, 0), (1.0, glyph_data["brightness"])]

    for step_index, segment_index in enumerate(ordered_segments):
        step_start    = glyph_data["start"] + step_index * segment_step
        step_duration = glyph_data["end"] - step_start

        output.append(
            create_glyph_event(
                track     = glyph_data["track"],
                start     = step_start,
                duration  = step_duration,
                segments  = [segment_index],
                keyframes = keyframes_value,
                easing    = "linear"
            )
        )

    return output

def random_fill_effect(
        glyph:    dict,
        model:    str | None,
        bpm:      int | float,
        bpm_snap: int | float | bool = False,
        mode:     str                = "Fill"
    ) -> list[dict]:

    if bpm_snap and bpm <= 0:
        return []

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)

    if not target_segments or glyph_data["duration"] <= 0:
        return []

    shuffled_segments = list(target_segments)
    random.shuffle(shuffled_segments)

    if bpm_snap:
        step_duration = 60000.0 / (bpm * float(bpm_snap))

    else:
        step_duration = glyph_data["duration"] / len(shuffled_segments)

    output = []

    for step_index, segment_index in enumerate(shuffled_segments):
        step_start = glyph_data["start"] + step_index * step_duration

        if step_start >= glyph_data["end"]:
            break

        if mode == "Fill":
            start_time          = step_start
            calculated_duration = glyph_data["end"] - step_start

        else:
            start_time          = glyph_data["start"]
            calculated_duration = step_start - glyph_data["start"]

        if calculated_duration <= 0:
            continue

        output.append(
            create_glyph_event(
                track      = glyph_data["track"],
                start      = start_time,
                duration   = calculated_duration,
                segments   = [segment_index],
                brightness = glyph_data["brightness"]
            )
        )

    return output

# Pattern Effects

def glitch_effect(
        glyph:                dict,
        model:                str | None,
        bpm:                  int | float,
        fps:                  float              = 20.0,
        duty_cycle:           float              = 0.7,
        min_brightness_ratio: float              = 0.3,
        cluster_mode:         str                = "Scattered",
        bpm_snap:             int | float | bool = False,
        enable_fade_out:      bool               = False
    ) -> list[dict]:

    if bpm_snap:
        fps = (bpm / 60) * float(bpm_snap)

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)
    segment_count   = len(target_segments)

    if segment_count == 0 or fps <= 0 or glyph_data["duration"] <= 0:
        return []

    ratio_multiplier = min_brightness_ratio / 100.0
    frame_duration   = 1000.0 / fps
    current_time     = glyph_data["start"]
    min_brightness   = max(5, int(glyph_data["brightness"] * ratio_multiplier))
    count_to_sample  = max(1, min(segment_count, int(segment_count * duty_cycle)))
    output           = []

    while current_time < glyph_data["end"] - 1e-9:
        next_time     = min(current_time + frame_duration, glyph_data["end"])
        step_duration = next_time - current_time

        if cluster_mode == "Clustered":
            cluster_start = random.randint(0, max(0, segment_count - count_to_sample))
            chosen        = target_segments[cluster_start:cluster_start + count_to_sample]

        else:
            chosen = random.sample(target_segments, count_to_sample)

        if min_brightness >= glyph_data["brightness"]:
            current_brightness = glyph_data["brightness"]

        else:
            current_brightness = random.randint(min_brightness, glyph_data["brightness"])

        keyframes_value  = [(0.0, current_brightness), (1.0, 0)] if enable_fade_out else None
        brightness_value = None if enable_fade_out else current_brightness
        easing_value     = "linear" if enable_fade_out else None

        output.append(
            create_glyph_event(
                track      = glyph_data["track"],
                start      = current_time,
                duration   = step_duration,
                segments   = sorted(list(set(chosen))),
                brightness = brightness_value,
                keyframes  = keyframes_value,
                easing     = easing_value
            )
        )

        current_time = next_time

    return output

def ripple_effect(
        glyph:         dict,
        model:         str | None,
        bpm:           int | float,
        tail:          int         = 4,
        center_offset: int | float = 50.0
    ) -> list[dict]:

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)
    segment_count   = len(target_segments)

    if segment_count == 0 or glyph_data["duration"] <= 0:
        return []

    offset_ratio    = max(0.0, min(100.0, float(center_offset))) / 100.0
    center_position = int(round(offset_ratio * (segment_count - 1)))
    center_indices  = [center_position]

    actual_duration  = glyph_data["duration"]
    max_radius_glyph = max(center_position, (segment_count - 1) - center_position)
    max_total_radius = max_radius_glyph + tail

    if max_radius_glyph <= 0:
        full_duration = actual_duration

    else:
        full_duration = (max_total_radius / max_radius_glyph) * actual_duration

    full_duration = min(full_duration, actual_duration)

    if full_duration <= 1e-12:
        return []

    frame_duration = 20.0
    current_time   = glyph_data["start"]
    end_time       = glyph_data["start"] + full_duration
    output         = []

    while current_time < end_time - 1e-9:
        next_time     = min(current_time + frame_duration, end_time)
        step_interval = next_time - current_time
        elapsed_time  = current_time - glyph_data["start"]
        progress      = elapsed_time / full_duration
        radius        = int(progress * max_total_radius)

        for offset in range(max(0, radius - tail), radius):
            distance       = radius - offset
            decay          = 1.0 - (distance / max(1, tail))
            decayed_bright = max(0, int(glyph_data["brightness"] * decay))
            left_index     = center_indices[0] - offset
            right_index    = center_indices[-1] + offset
            tail_segments  = []

            if 0 <= left_index < segment_count:
                tail_segments.append(target_segments[left_index])

            if 0 <= right_index < segment_count and right_index != left_index:
                tail_segments.append(target_segments[right_index])

            for segment_item in tail_segments:
                output.append(
                    create_glyph_event(
                        track      = glyph_data["track"],
                        start      = current_time,
                        duration   = step_interval,
                        segments   = [segment_item],
                        brightness = decayed_bright
                    )
                )

        head_segments = []
        left_head     = center_indices[0] - radius
        right_head    = center_indices[-1] + radius

        if 0 <= left_head < segment_count:
            head_segments.append(target_segments[left_head])

        if 0 <= right_head < segment_count and right_head != left_head:
            head_segments.append(target_segments[right_head])

        if head_segments:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time,
                    duration   = step_interval,
                    segments   = head_segments,
                    brightness = glyph_data["brightness"]
                )
            )

        current_time = next_time

    return output

def chase_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        width:     int  = 3,
        direction: int  = 1,
        gap:       int  = 0,
        tail_fade: bool = False,
        invert:    bool = False
    ) -> list[dict]:

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)
    segment_count   = len(target_segments)

    if segment_count == 0 or glyph_data["duration"] <= 0:
        return []

    width_clamped   = max(1, width)
    gap_clamped     = max(0, gap)
    effective_width = width_clamped + (width_clamped - 1) * gap_clamped
    total_steps     = segment_count + effective_width - 1

    if total_steps <= 0:
        return []

    step_time    = glyph_data["duration"] / total_steps
    current_time = glyph_data["start"]
    output       = []

    for step_index in range(total_steps):
        segments_ordered = []

        for width_index in range(width_clamped):
            offset = width_index * (1 + gap_clamped)

            if direction == 1:
                target_index = step_index - offset

            else:
                target_index = (segment_count - 1) - (step_index - offset)

            if 0 <= target_index < segment_count:
                segments_ordered.append((target_segments[target_index], width_index))

        if not segments_ordered:
            current_time += step_time
            continue

        active_indices = [segment_index for segment_index, _ in segments_ordered]

        if invert:
            inverted_set = [seg for seg in target_segments if seg not in active_indices]

            if inverted_set:
                output.append(
                    create_glyph_event(
                        track      = glyph_data["track"],
                        start      = current_time,
                        duration   = step_time,
                        segments   = sorted(inverted_set),
                        brightness = glyph_data["brightness"]
                    )
                )

        elif tail_fade:
            for segment_index, width_index in segments_ordered:
                decay_factor = 1.0 - (width_index / width_clamped) * 0.85
                segment_brightness = max(5, int(glyph_data["brightness"] * decay_factor))

                output.append(
                    create_glyph_event(
                        track      = glyph_data["track"],
                        start      = current_time,
                        duration   = step_time,
                        segments   = [segment_index],
                        brightness = segment_brightness
                    )
                )

        else:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time,
                    duration   = step_time,
                    segments   = sorted(list(set(active_indices))),
                    brightness = glyph_data["brightness"]
                )
            )

        current_time += step_time
        if current_time > glyph_data["end"]:
            break

    return output

def zebra_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        fps:       int | float        = 1,
        on_count:  int                = 1,
        off_count: int                = 1,
        side:      int                = 1,
        bpm_snap:  int | float | bool = False
    ) -> list[dict]:

    if bpm_snap:
        fps = (bpm / 60) * float(bpm_snap)

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)

    if not target_segments or fps <= 0 or glyph_data["duration"] <= 0:
        return []

    step_duration  = 1000.0 / fps
    total_steps    = max(1, int(glyph_data["duration"] / step_duration))
    pattern_length = on_count + off_count
    output         = []

    for step_index in range(total_steps):
        time_start    = glyph_data["start"] + step_index * step_duration
        time_end      = min(time_start + step_duration, glyph_data["end"])
        step_interval = time_end - time_start

        if step_interval <= 0:
            continue

        lit_segments = []

        for index, segment_index in enumerate(target_segments):
            shifted_index = (index - step_index * side) % pattern_length
            is_lit        = shifted_index < on_count

            if is_lit:
                lit_segments.append(segment_index)

        if lit_segments:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = time_start,
                    duration   = step_interval,
                    segments   = lit_segments,
                    brightness = glyph_data["brightness"]
                )
            )

    return output

def shocker_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        frequency: float              = 5.0,
        fade_out:  bool               = True,
        bpm_snap:  int | float | bool = False
    ) -> list[dict]:

    if bpm_snap:
        frequency = (bpm / 60) * float(bpm_snap)

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)

    if not target_segments or frequency <= 0 or glyph_data["duration"] <= 0:
        return []

    interval     = 1000.0 / frequency
    current_time = glyph_data["start"]
    output       = []

    even_segments = [segment for index, segment in enumerate(target_segments) if index % 2 == 0]
    odd_segments  = [segment for index, segment in enumerate(target_segments) if index % 2 == 1]

    if not odd_segments:
        odd_segments = even_segments

    while current_time < glyph_data["end"]:
        time_half     = min(current_time + interval / 2.0, glyph_data["end"])
        time_next     = min(current_time + interval, glyph_data["end"])
        first_period  = time_half - current_time
        second_period = time_next - time_half

        keyframes_value  = [(0.0, glyph_data["brightness"]), (1.0, 0)] if fade_out else None
        brightness_value = None if fade_out else glyph_data["brightness"]
        easing_value     = "linear" if fade_out else None

        if first_period > 0 and even_segments:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time,
                    duration   = first_period,
                    segments   = even_segments,
                    brightness = brightness_value,
                    keyframes  = keyframes_value,
                    easing     = easing_value
                )
            )

        if second_period > 0 and odd_segments:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = time_half,
                    duration   = second_period,
                    segments   = odd_segments,
                    brightness = brightness_value,
                    keyframes  = keyframes_value,
                    easing     = easing_value
                )
            )

        current_time = time_next

    return output

def random_walk_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        frequency: int   = 5,
        width:     int   = 1,
        bpm_snap:  int | float | bool = False
    ) -> list[dict]:

    if bpm_snap:
        if bpm <= 0:
            return []

        frequency = (bpm / 60.0) * float(bpm_snap)

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)

    if not target_segments or frequency <= 0 or glyph_data["duration"] <= 0:
        return []

    interval_ms  = 1000.0 / frequency
    cluster_size = max(1, min(int(width), len(target_segments)))
    head_position = random.randrange(len(target_segments))
    current_time  = glyph_data["start"]
    output        = []

    while current_time < glyph_data["end"] - 1e-9:
        step_duration = min(interval_ms, glyph_data["end"] - current_time)
        cluster_start = max(0, min(len(target_segments) - cluster_size, head_position - cluster_size // 2))
        cluster       = target_segments[cluster_start:cluster_start + cluster_size]

        output.append(
            create_glyph_event(
                track      = glyph_data["track"],
                start      = current_time,
                duration   = step_duration,
                segments   = cluster,
                brightness = glyph_data["brightness"]
            )
        )

        if len(target_segments) > 1:
            possible_steps = []

            if head_position > 0:
                possible_steps.append(-1)

            if head_position < len(target_segments) - 1:
                possible_steps.append(1)

            head_position += random.choice(possible_steps)

        current_time += step_duration

    return output

def binary_counter_effect(
        glyph:      dict,
        model:      str | None,
        bpm:        int | float,
        multiplier: int | float = 1
    ) -> list[dict]:

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)

    if not target_segments or bpm <= 0 or multiplier <= 0 or glyph_data["duration"] <= 0:
        return []

    interval_ms  = 60000.0 / (bpm * multiplier)
    step_count   = max(1, math.ceil((glyph_data["duration"] - 1e-9) / interval_ms))
    max_count    = (1 << len(target_segments)) - 1
    current_time = glyph_data["start"]
    output       = []

    for step_index in range(step_count):
        step_duration = min(interval_ms, glyph_data["end"] - current_time)

        if step_duration <= 0:
            break

        if step_count == 1:
            count = max_count

        else:
            progress = step_index / float(step_count - 1)
            count    = max(1, min(max_count, round(1 + (max_count - 1) * progress)))

        bit_values = [(count >> bit_index) & 1 for bit_index in range(len(target_segments))]

        output.append(
            create_glyph_event(
                track          = glyph_data["track"],
                start          = current_time,
                duration       = step_duration,
                segments       = target_segments,
                brightness     = glyph_data["brightness"],
                segment_levels = bit_values
            )
        )

        current_time += step_duration

    return output

# Motion Effects

def calculate_tail_brightness(
        head_brightness: int,
        tail_position:   int,
        tail_length:     int
    ) -> int:

    if tail_position == 0 or tail_length <= 1:
        return head_brightness

    min_brightness = max(5, int(head_brightness * 0.05))
    span           = head_brightness - min_brightness
    decay_factor   = tail_position / (tail_length - 1)

    return max(min_brightness, int(head_brightness - span * decay_factor))

def boomerang_effect(
        glyph: dict,
        model: str | None,
        bpm:   int | float,
        jumps: int
    ) -> list[dict]:

    glyph_data      = extract_glyph_data(glyph, model)
    target_segments = resolve_target_segments(glyph_data)
    segment_count   = len(target_segments)

    if segment_count == 0 or glyph_data["duration"] <= 0:
        return []

    actual_jumps  = jumps + 2
    growth_range  = segment_count - 1
    steps_to_grow = max(1, actual_jumps - 1)
    tail_step     = max(1, round(growth_range / steps_to_grow))

    output       = []
    tail_length  = 1
    direction    = -1
    virtual_head = segment_count - 1
    current_time = glyph_data["start"]

    while current_time < glyph_data["end"] - 1e-9:
        step_time = glyph_data["duration"] / (actual_jumps * (segment_count + tail_length))
        next_time = current_time + step_time

        segments_to_light = [
            (virtual_head + position if direction == -1 else virtual_head - position, position)
            for position in range(tail_length)
        ]

        for segment_position, tail_position in segments_to_light:
            if 0 <= segment_position < segment_count:
                calculated_brightness = calculate_tail_brightness(
                    glyph_data["brightness"],
                    tail_position,
                    tail_length
                )

                output.append(
                    create_glyph_event(
                        track      = glyph_data["track"],
                        start      = current_time,
                        duration   = step_time,
                        segments   = [target_segments[segment_position]],
                        brightness = calculated_brightness
                    )
                )

        virtual_head += direction

        is_left_turn  = direction == -1 and (virtual_head + tail_length - 1 < 0)
        is_right_turn = direction == 1 and (virtual_head - tail_length + 1 >= segment_count)

        if is_left_turn or is_right_turn:
            remaining_time = glyph_data["end"] - next_time
            estimated_step = step_time * (segment_count + tail_length + tail_step)

            if remaining_time > estimated_step:
                tail_length  = min(tail_length + tail_step, segment_count)
                direction   *= -1
                virtual_head = (segment_count - 1) if direction == -1 else 0

        current_time = next_time

    return output

# Matrix 2D Effects

def matrix_x_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        bpm_snap:  int | float | bool = 1,
        fps:       int | float        = 4,
        quantity:  int                = 1,
        size:      int                = 5,
        thickness: int                = 1,
        fade_out:  bool               = True,
        placement: str                = "Random"
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    coordinates = device.matrix_led_coordinates

    if not coordinates:
        return []

    if bpm_snap and bpm > 0:
        beat_interval = 60000.0 / (float(bpm) * max(0.01, float(bpm_snap)))

    else:
        beat_interval = 1000.0 / max(0.1, float(fps))

    start               = glyph_data["start"]
    end                 = glyph_data["end"]
    brightness          = glyph_data["brightness"]
    radius_x            = max(1.0, (device.matrix_width - 1) / 2.0)
    radius_y            = max(1.0, (device.matrix_height - 1) / 2.0)
    points              = [(point_x * radius_x, point_y * radius_y) for point_x, point_y in coordinates]
    x_radius            = max(0.5, (max(1, int(size)) - 1) / 2.0)
    thickness_threshold = (max(1, int(thickness)) - 1) * 0.5 + 0.35
    diagonal_scale      = 0.70710678
    x_shapes            = {}

    for center_index, (center_x, center_y) in enumerate(points):
        shape_leds = []

        for led_index, (point_x, point_y) in enumerate(points):
            delta_x = point_x - center_x
            delta_y = point_y - center_y

            if max(abs(delta_x), abs(delta_y)) > x_radius + 0.15:
                continue

            distance_to_diagonals = min(abs(delta_x - delta_y), abs(delta_x + delta_y)) * diagonal_scale

            if distance_to_diagonals <= thickness_threshold:
                shape_leds.append(led_index)

        if shape_leds:
            x_shapes[center_index] = shape_leds

    center_order = list(x_shapes)

    if not center_order:
        return []

    requested_count = max(1, min(int(quantity), len(center_order)))

    if placement == "Sweep":
        center_order.sort(key = lambda index: (points[index][1], points[index][0]))

    elif placement == "Center Out":
        center_order.sort(key = lambda index: math.hypot(*points[index]))

    elif placement == "Edges In":
        center_order.sort(key = lambda index: math.hypot(*points[index]), reverse = True)

    keyframes_value  = [(0.0, brightness), (1.0, 0)] if fade_out else None
    brightness_value = None if fade_out else brightness
    easing_value     = "linear" if fade_out else None
    output_events    = []
    current_time     = start
    beat_index       = 0

    while current_time < end - 1e-9:
        step_duration = min(beat_interval, end - current_time)

        if placement == "Random":
            center_indices = random.sample(center_order, requested_count)

        else:
            first_center   = (beat_index * requested_count) % len(center_order)
            center_indices = [
                center_order[(first_center + index) % len(center_order)]
                for index in range(requested_count)
            ]

        lit_leds = {
            led_index
            for center_index in center_indices
            for led_index in x_shapes[center_index]
        }

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time,
                    duration   = step_duration + 0.5,
                    segments   = sorted(lit_leds),
                    brightness = brightness_value,
                    keyframes  = keyframes_value,
                    easing     = easing_value
                )
            )

        current_time += beat_interval
        beat_index   += 1

    return output_events

def matrix_rotate_effect(
        glyph:       dict,
        model:       str | None,
        bpm:         int | float,
        shape:       str = "Line",
        size:        int = 7,
        thickness:   int = 1,
        direction:   str = "Clockwise",
        start_angle: int = 0
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    coordinates = device.matrix_led_coordinates
    if not coordinates:
        return []

    radius_x       = max(1.0, (device.matrix_width - 1) / 2.0)
    radius_y       = max(1.0, (device.matrix_height - 1) / 2.0)
    points         = [(x * radius_x, y * radius_y) for x, y in coordinates]
    shape_radius   = max(0.5, (max(1, int(size)) - 1) / 2.0)
    line_thickness = max(0.5, float(thickness) / 2.0)
    start_radians  = math.radians(float(start_angle) % 360.0)
    turn_direction = -1.0 if direction == "Counter-Clockwise" else 1.0
    start_time     = glyph_data["start"]
    end_time       = glyph_data["end"]
    duration       = glyph_data["duration"]
    brightness     = glyph_data["brightness"]
    step_interval  = 25.0
    output_events  = []
    current_time   = start_time

    while current_time < end_time - 1e-9:
        step_duration = min(step_interval, end_time - current_time)
        progress      = (current_time - start_time) / duration
        angle         = start_radians + turn_direction * math.tau * progress
        cosine        = math.cos(angle)
        sine          = math.sin(angle)
        lit_leds      = []

        for led_index, (point_x, point_y) in enumerate(points):
            local_x = point_x * cosine + point_y * sine
            local_y = -point_x * sine + point_y * cosine
            abs_x   = abs(local_x)
            abs_y   = abs(local_y)

            if shape == "Diamond":
                is_lit = abs(abs_x + abs_y - shape_radius) <= line_thickness
            
            elif shape == "Square":
                is_lit = abs(max(abs_x, abs_y) - shape_radius) <= line_thickness
            
            else:
                is_lit = abs(local_y) <= line_thickness and abs(local_x) <= shape_radius

            if is_lit:
                lit_leds.append(led_index)

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time,
                    duration   = step_duration + 0.5,
                    segments   = lit_leds,
                    brightness = brightness
                )
            )

        current_time += step_interval

    return output_events

def matrix_laser_effect(
        glyph:        dict,
        model:        str | None,
        bpm:          int | float,
        animation:    str                      = "Rotate",
        source_x:     int                      = -100,
        source_y:     int                      = 0,
        angle:        int                      = 0,
        direction:    str                      = "Clockwise",
        beam_length:  int                      = 120,
        thickness:    int                      = 2,
        brightness:   int                      = 100,
        falloff:      int                      = 0,
        sweep_range:  int                      = 90,
        pulse_min:    int                      = 20,
        cycles:       int                      = 1,
        bpm_snap:     int | float | bool | str = False
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    coordinates = device.matrix_led_coordinates

    if not coordinates:
        return []

    radius_x        = max(1.0, (device.matrix_width - 1) / 2.0)
    radius_y        = max(1.0, (device.matrix_height - 1) / 2.0)
    source_x_unit   = max(-150, min(150, int(source_x))) / 100.0 * radius_x
    source_y_unit   = max(-150, min(150, int(source_y))) / 100.0 * radius_y
    source          = (source_x_unit, source_y_unit)
    points          = [(point_x * radius_x, -point_y * radius_y) for point_x, point_y in coordinates]
    matrix_diagonal = math.hypot(device.matrix_width - 1, device.matrix_height - 1)
    maximum_length  = max(1.0, matrix_diagonal * max(10, min(200, int(beam_length))) / 100.0)
    base_width      = max(1, min(10, int(thickness)))
    brightness      = max(0, min(100, int(brightness)))
    falloff_ratio   = max(0, min(100, int(falloff))) / 100.0
    pulse_min_ratio = max(10, min(80, int(pulse_min))) / 100.0
    base_angle      = math.radians(float(angle) % 360.0)
    turn_direction  = 1.0 if direction == "Counter-Clockwise" else -1.0
    start_time      = glyph_data["start"]
    end_time        = glyph_data["end"]
    duration        = glyph_data["duration"]

    if isinstance(bpm_snap, str):
        bpm_snap = {
            "Disabled":   False,
            "Full Glyph": False,
            "BPM x0.5":   0.5,
            "BPM x1":     1,
            "BPM x2":     2,
            "BPM x4":     4,
            "1/4 Beat":   4,
            "1/2 Beat":   2,
            "1 Beat":     1,
            "2 Beats":    0.5,
            "4 Beats":    0.25
        }.get(bpm_snap, False)

    if bpm_snap and bpm > 0:
        cycle_duration = 60000.0 / (float(bpm) * max(0.01, float(bpm_snap)))

    else:
        cycle_duration = duration / max(1, int(cycles))

    step_interval = max(8.0, min(25.0, cycle_duration / 24.0))
    output_events = []
    current_time  = start_time

    while current_time < end_time - 1e-9:
        step_duration = min(step_interval, end_time - current_time)
        cycle_phase   = ((current_time - start_time) % cycle_duration) / cycle_duration
        current_angle = base_angle
        length_scale  = 1.0
        width_scale   = 1.0

        if animation == "Rotate":
            current_angle += turn_direction * math.tau * cycle_phase

        elif animation == "Sweep":
            sweep_amount   = math.radians(max(15, min(180, int(sweep_range)))) / 2.0
            current_angle += turn_direction * sweep_amount * math.sin(math.tau * cycle_phase)

        elif animation in {"Pulse Length", "Pulse Width", "Pulse Both"}:
            pulse_phase = pulse_min_ratio + (1.0 - pulse_min_ratio) * (0.5 + 0.5 * math.cos(math.tau * cycle_phase))

            if animation in {"Pulse Length", "Pulse Both"}:
                length_scale = pulse_phase

            if animation in {"Pulse Width", "Pulse Both"}:
                width_scale = pulse_phase

        direction_x    = math.cos(current_angle)
        direction_y    = math.sin(current_angle)
        active_length  = maximum_length * length_scale
        half_width     = max(0.1, base_width * width_scale / 2.0)
        lit_leds       = []
        segment_levels = []

        for led_index, (point_x, point_y) in enumerate(points):
            offset_x = point_x - source[0]
            offset_y = point_y - source[1]
            distance = offset_x * direction_x + offset_y * direction_y
            lateral  = -offset_x * direction_y + offset_y * direction_x

            if 0.0 <= distance <= active_length and abs(lateral) <= half_width:
                level = max(0.0, 1.0 - falloff_ratio * (distance / active_length))

                if level > 0.0:
                    lit_leds.append(led_index)
                    segment_levels.append(level)

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track          = glyph_data["track"],
                    start          = current_time,
                    duration       = duration if animation == "Fixed" else step_duration + 0.5,
                    segments       = lit_leds,
                    brightness     = brightness,
                    segment_levels = segment_levels
                )
            )

        if animation == "Fixed":
            break

        current_time += step_interval

    return output_events

def matrix_radar_effect(
        glyph:       dict,
        model:       str | None,
        bpm:         int | float,
        direction:   str = "Clockwise",
        beam_spread: int = 45
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    duration_ms        = glyph_data["duration"]
    start_ms           = glyph_data["start"]
    end_ms             = glyph_data["end"]
    brightness         = glyph_data["brightness"]
    rotation_period_ms = max(1.0, duration_ms)

    step_interval_ms = 25.0
    current_time_ms  = start_ms
    coordinates      = device.matrix_led_coordinates
    angles           = [math.atan2(point_y, point_x) % math.tau for point_x, point_y in coordinates]
    beam_width_rad   = math.radians(float(beam_spread))
    clockwise_factor = 1.0 if direction == "Clockwise" else -1.0
    output_events    = []

    while current_time_ms < end_ms - 1e-9:
        step_duration = min(step_interval_ms, end_ms - current_time_ms)
        elapsed_ms    = current_time_ms - start_ms

        cycle_progress = min(1.0, elapsed_ms / rotation_period_ms)
        current_angle  = (cycle_progress * math.tau * clockwise_factor) % math.tau
        lit_leds       = []

        for led_index, led_angle in enumerate(angles):
            angle_difference = abs(led_angle - current_angle)

            if angle_difference > math.pi:
                angle_difference = math.tau - angle_difference

            if angle_difference <= beam_width_rad:
                lit_leds.append(led_index)

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time_ms,
                    duration   = step_duration + 0.5,
                    segments   = lit_leds,
                    brightness = brightness
                )
            )

        current_time_ms += step_interval_ms

    return output_events

def matrix_spiral_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        arms:      int = 2,
        direction: str = "Clockwise"
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    duration_ms        = glyph_data["duration"]
    start_ms           = glyph_data["start"]
    end_ms             = glyph_data["end"]
    brightness         = glyph_data["brightness"]
    rotation_period_ms = max(1.0, duration_ms)

    step_interval_ms = 25.0
    current_time_ms  = start_ms
    coordinates      = device.matrix_led_coordinates
    distances        = [math.hypot(x, y) for x, y in coordinates]
    angles           = [math.atan2(y, x) % math.tau for x, y in coordinates]

    clockwise_factor = 1.0 if direction == "Clockwise" else -1.0
    arm_angle_step   = math.tau / max(1, arms)
    spiral_thickness = 0.38
    output_events    = []

    while current_time_ms < end_ms - 1e-9:
        step_duration  = min(step_interval_ms, end_ms - current_time_ms)
        elapsed_ms     = current_time_ms - start_ms
        cycle_progress = min(1.0, elapsed_ms / rotation_period_ms)
        base_rotation  = (cycle_progress * math.tau * clockwise_factor) % math.tau

        lit_leds = []

        for led_index, (distance, angle) in enumerate(zip(distances, angles)):
            spiral_angle_shift = distance * math.pi * 2.0
            effective_angle    = (angle - base_rotation - spiral_angle_shift) % math.tau

            for arm_index in range(arms):
                target_arm_angle = arm_index * arm_angle_step
                difference       = abs(effective_angle - target_arm_angle)

                if difference > math.pi:
                    difference = math.tau - difference

                if difference < spiral_thickness:
                    lit_leds.append(led_index)
                    break

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time_ms,
                    duration   = step_duration + 0.5,
                    segments   = lit_leds,
                    brightness = brightness
                )
            )

        current_time_ms += step_interval_ms

    return output_events

def matrix_diamond_effect(
        glyph: dict,
        model: str | None,
        bpm:   int | float,
        mode:  str = "Outward",
        angle: int = 0
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    duration_ms         = glyph_data["duration"]
    start_ms            = glyph_data["start"]
    end_ms              = glyph_data["end"]
    brightness          = glyph_data["brightness"]
    cycle_period_ms     = max(1.0, duration_ms)
    step_interval_ms    = 25.0
    current_time_ms     = start_ms
    coordinates         = device.matrix_led_coordinates
    angle_radians       = math.radians(float(angle) % 360.0)
    cosine              = math.cos(angle_radians)
    sine                = math.sin(angle_radians)
    
    rotated_coordinates = [
        (point_x * cosine - point_y * sine, point_x * sine + point_y * cosine)
        for point_x, point_y in coordinates
    ]

    metrics        = [abs(point_x) + abs(point_y) for point_x, point_y in rotated_coordinates]
    maximum_metric = max(metrics) if metrics else 1.0
    thickness      = 0.30
    total_span     = maximum_metric + 2.0 * thickness
    output_events  = []

    while current_time_ms < end_ms - 1e-9:
        step_duration = min(step_interval_ms, end_ms - current_time_ms)
        elapsed_ms    = current_time_ms - start_ms
        phase         = min(1.0, elapsed_ms / cycle_period_ms)

        if mode == "Inward":
            phase = 1.0 - phase

        target_metric = -thickness + phase * total_span
        lit_leds      = []

        for led_index, metric_value in enumerate(metrics):
            if abs(metric_value - target_metric) <= thickness:
                lit_leds.append(led_index)

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time_ms,
                    duration   = step_duration + 0.5,
                    segments   = lit_leds,
                    brightness = brightness
                )
            )

        current_time_ms += step_interval_ms

    return output_events

def matrix_wave_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        mode:      str = "Outward",
        thickness: int = 28
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    duration_ms      = glyph_data["duration"]
    start_ms         = glyph_data["start"]
    end_ms           = glyph_data["end"]
    brightness       = glyph_data["brightness"]
    wave_period_ms   = max(1.0, duration_ms)
    step_interval_ms = 25.0
    current_time_ms  = start_ms
    coordinates      = device.matrix_led_coordinates
    distances        = [math.hypot(point_x, point_y) for point_x, point_y in coordinates]
    maximum_distance = max(distances) if distances else 1.0
    wave_thickness   = max(0.05, float(thickness) / 100.0)
    total_span       = maximum_distance + 2.0 * wave_thickness
    output_events    = []

    while current_time_ms < end_ms - 1e-9:
        step_duration = min(step_interval_ms, end_ms - current_time_ms)
        elapsed_ms    = current_time_ms - start_ms
        phase         = min(1.0, elapsed_ms / wave_period_ms)

        if mode == "Inward":
            phase = 1.0 - phase

        wave_radius = -wave_thickness + phase * total_span
        lit_leds    = []

        for led_index, distance in enumerate(distances):
            if abs(distance - wave_radius) <= wave_thickness:
                lit_leds.append(led_index)

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time_ms,
                    duration   = step_duration + 0.5,
                    segments   = lit_leds,
                    brightness = brightness
                )
            )

        current_time_ms += step_interval_ms

    return output_events

def matrix_scan_effect(
        glyph:      dict,
        model:      str | None,
        bpm:        int | float,
        angle:      int = 0,
        line_width: int = 25,
        gap:        int = 0
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    duration_ms         = glyph_data["duration"]
    start_ms            = glyph_data["start"]
    end_ms              = glyph_data["end"]
    brightness          = glyph_data["brightness"]
    sweep_period_ms     = max(1.0, duration_ms)
    step_interval_ms    = 25.0
    current_time_ms     = start_ms
    coordinates         = device.matrix_led_coordinates
    angle_radians       = math.radians(float(angle) % 360.0)
    direction_x         = math.sin(angle_radians)
    direction_y         = math.cos(angle_radians)
    
    projected_positions = [
        point_x * direction_x + point_y * direction_y
        for point_x, point_y in coordinates
    ]

    min_position   = min(projected_positions)
    max_position   = max(projected_positions)
    range_span     = max_position - min_position if max_position > min_position else 2.0
    band_thickness = (float(line_width) / 100.0) * range_span
    total_span     = range_span + 2.0 * band_thickness
    period         = 1 + max(0, int(gap))
    step_x         = 2.0 / max(1, device.matrix_width - 1)
    step_y         = 2.0 / max(1, device.matrix_height - 1)
    step_scale     = abs(direction_x) + abs(direction_y)
    base_step      = abs(direction_x) * step_x + abs(direction_y) * step_y
    line_pitch     = base_step / max(1e-6, step_scale * step_scale)
    output_events  = []

    while current_time_ms < end_ms - 1e-9:
        step_duration   = min(step_interval_ms, end_ms - current_time_ms)
        elapsed_ms      = current_time_ms - start_ms
        cycle_progress  = min(1.0, elapsed_ms / sweep_period_ms)
        target_position = (min_position - band_thickness) + cycle_progress * total_span
        lit_leds        = []

        for led_index, projection in enumerate(projected_positions):
            if abs(projection - target_position) > band_thickness:
                continue

            if period > 1 and round((projection - target_position) / line_pitch) % period != 0:
                continue

            lit_leds.append(led_index)

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time_ms,
                    duration   = step_duration + 0.5,
                    segments   = lit_leds,
                    brightness = brightness
                )
            )

        current_time_ms += step_interval_ms

    return output_events

def matrix_clock_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        mode:      str = "Fill",
        direction: str = "Clockwise"
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    duration_ms     = glyph_data["duration"]
    start_ms        = glyph_data["start"]
    end_ms          = glyph_data["end"]
    brightness      = glyph_data["brightness"]
    cycle_period_ms = max(1.0, duration_ms)

    step_interval_ms = 25.0
    current_time_ms  = start_ms
    coordinates      = device.matrix_led_coordinates

    angles        = [(math.atan2(x, -y) % math.tau) for x, y in coordinates]
    output_events = []

    while current_time_ms < end_ms - 1e-9:
        step_duration  = min(step_interval_ms, end_ms - current_time_ms)
        elapsed_ms     = current_time_ms - start_ms

        cycle_progress = min(1.0, elapsed_ms / cycle_period_ms)
        sweep_angle    = cycle_progress * math.tau
        lit_leds       = []

        for led_index, angle in enumerate(angles):
            effective_angle = (math.tau - angle) % math.tau if direction == "Counter-Clockwise" else angle

            if mode == "Fill":
                if effective_angle <= sweep_angle:
                    lit_leds.append(led_index)

            elif effective_angle > sweep_angle:
                lit_leds.append(led_index)

        if lit_leds:
            output_events.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = current_time_ms,
                    duration   = step_duration + 0.5,
                    segments   = lit_leds,
                    brightness = brightness
                )
            )

        current_time_ms += step_interval_ms

    return output_events

def matrix_noise_effect(
        glyph:          dict,
        model:          str | None,
        bpm:            int | float,
        density:        int                = 30,
        fps:            int | float        = 15,
        bpm_snap:       int | float | bool = False,
        min_brightness: int                = 30,
        max_brightness: int                = 100
    ) -> list[dict]:

    if bpm_snap and bpm > 0:
        fps = (float(bpm) / 60.0) * float(bpm_snap)

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    low_brightness  = max(0, min(100, int(min(min_brightness, max_brightness))))
    high_brightness = max(0, min(100, int(max(min_brightness, max_brightness))))

    if high_brightness <= 0:
        return []

    start_ms         = glyph_data["start"]
    end_ms           = glyph_data["end"]
    step_interval_ms = 1000.0 / max(0.1, float(fps))
    current_time_ms  = start_ms
    total_leds       = device.total_matrix_leds
    sample_count     = max(1, int(total_leds * (density / 100.0)))
    output_events    = []

    while current_time_ms < end_ms - 1e-9:
        step_duration = min(step_interval_ms, end_ms - current_time_ms)
        chosen_leds   = sorted(random.sample(range(total_leds), sample_count))

        if low_brightness >= high_brightness:
            segment_levels = None

        else:
            segment_levels = [
                round(random.randint(low_brightness, high_brightness) / float(high_brightness), 3)
                for _ in chosen_leds
            ]

        output_events.append(
            create_glyph_event(
                track          = glyph_data["track"],
                start          = current_time_ms,
                duration       = step_duration + 0.5,
                segments       = chosen_leds,
                brightness     = high_brightness,
                segment_levels = segment_levels
            )
        )

        current_time_ms += step_interval_ms

    return output_events

def matrix_rain_effect(
        glyph:     dict,
        model:     str | None,
        bpm:       int | float,
        density:   int                = 50,
        speed:     int                = 3,
        tail:      int                = 4,
        direction: str                = "Down",
        bpm_snap:  int | float | bool = False
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    coordinates   = device.matrix_led_coordinates
    row_positions = sorted({point_y for _, point_y in coordinates})
    columns       = {}

    for led_index, (point_x, point_y) in enumerate(coordinates):
        row_index = row_positions.index(point_y)
        columns.setdefault(point_x, []).append((led_index, row_index))

    column_positions = sorted(columns)
    column_count     = max(1, min(len(column_positions), round(len(column_positions) * density / 100.0)))
    selected_columns = random.sample(column_positions, column_count)
    row_count        = len(row_positions)
    tail_length      = max(1, min(int(tail), row_count))
    use_bpm_snap     = bool(bpm_snap) and bpm > 0
    frame_interval   = (
        60000.0 / (float(bpm) * max(0.01, float(bpm_snap)))
        if use_bpm_snap
        else 50.0
    )
    start_ms        = glyph_data["start"]
    end_ms          = glyph_data["end"]
    current_time_ms = start_ms
    brightness      = glyph_data["brightness"]
    reverse         = direction == "Up"

    if use_bpm_snap:
        drops = {
            column: (float(random.randrange(row_count)), 1.0)
            for column in selected_columns
        }

    else:
        drops = {
            column: (
                random.uniform(0.0, row_count),
                random.uniform(0.65, 1.35) * max(0.1, float(speed))
            )
            for column in selected_columns
        }

    output_events = []
    step_index    = 0

    while current_time_ms < end_ms - 1e-9:
        elapsed_units = float(step_index) if use_bpm_snap else (current_time_ms - start_ms) / 1000.0
        lit_levels    = {}

        for column, (initial_head, drop_speed) in drops.items():
            head_position = (initial_head + elapsed_units * drop_speed) % row_count

            if reverse:
                head_position = (row_count - head_position) % row_count

            for led_index, row_index in columns[column]:
                distance = (
                    (row_index - head_position) % row_count
                    if reverse
                    else (head_position - row_index) % row_count
                )

                if distance < tail_length:
                    lit_levels[led_index] = max(0.05, 1.0 - distance / tail_length)

        if lit_levels:
            led_indices = sorted(lit_levels)
            output_events.append(
                create_glyph_event(
                    track          = glyph_data["track"],
                    start          = current_time_ms,
                    duration       = min(frame_interval, end_ms - current_time_ms) + 0.5,
                    segments       = led_indices,
                    brightness     = brightness,
                    segment_levels = [lit_levels[index] for index in led_indices]
                )
            )

        current_time_ms += frame_interval
        step_index      += 1

    return output_events

# Matrix A-Track Effects

def matrix_mirror_effect(
        glyph: dict,
        model: str | None,
        bpm:   int | float,
        axis:  str   = "Horizontal",
        width: float = 18.0
    ) -> list[dict]:

    glyph_data = extract_glyph_data(glyph, model)
    device     = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph_data["duration"] <= 0:
        return []

    coordinates = device.matrix_led_coordinates
    axis_index  = 1 if axis == "Vertical" else 0
    positions   = [point[axis_index] for point in coordinates]
    half_width  = max(0.02, min(1.0, float(width) / 100.0))
    interval_ms = max(40.0, glyph_data["duration"] / 10000.0)
    output      = []
    previous    = None
    time_ms     = glyph_data["start"]

    while time_ms < glyph_data["end"] - 1e-9:
        progress = ((time_ms - glyph_data["start"]) / glyph_data["duration"]) % 1.0
        offset   = (1.0 - abs(2.0 * progress - 1.0)) * 1.6 - 0.8
        lit      = [
            index
            for index, position in enumerate(positions)
            if abs(position - offset) <= half_width or abs(position + offset) <= half_width
        ]
        signature = tuple(lit)
        step      = min(interval_ms, glyph_data["end"] - time_ms)

        if signature and signature == previous and output:
            output[-1]["duration"] += step

        elif signature:
            output.append(
                create_glyph_event(
                    track      = glyph_data["track"],
                    start      = time_ms,
                    duration   = step,
                    segments   = lit,
                    brightness = glyph_data["brightness"]
                )
            )

        previous = signature
        time_ms += interval_ms

    return output

# Configuration and Utilities

EffectsConfig = {
    "None": {
        "segmented":             False,
        "supports_segmentation": True,
        "settings":              []
    },

    "Fade": {
        "segmented":             False,
        "supports_segmentation": True,
        "function":              fade_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Mode",
                "key":     "mode",
                "map": {
                    "Fade In":     "fade_in",
                    "Fade Out":    "fade_out",
                    "Fade In Out": "fade_in_out"
                },
                "default": "Fade Out"
            },
            {
                "type":    "selector",
                "title":   "Easing",
                "key":     "easing",
                "map": {
                    "Linear":         "linear",
                    "Ease In":        "ease_in",
                    "Ease Out":       "ease_out",
                    "Ease In Out":    "ease_in_out",
                    "Ease Out Cubic": "ease_out_cubic"
                },
                "default": "Linear"
            }
        ]
    },

    "Fill": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              fill_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Side",
                "key":     "side",
                "map":     {"To the left": -1, "To the right": 1},
                "default": "To the left"
            },
            {
                "type":    "checkbox",
                "title":   "Invert (Dark Fill)",
                "key":     "invert",
                "default": False
            }
        ]
    },

    "Random Fill": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              random_fill_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Mode",
                "key":     "mode",
                "map":     {"Fill": "Fill", "Clear": "Clear"},
                "default": "Fill"
            },
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            }
        ]
    },

    "Zebra": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              zebra_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            },
            {
                "type":    "selector",
                "title":   "Side",
                "key":     "side",
                "map":     {"To the left": -1, "To the right": 1},
                "default": "To the left"
            },
            {
                "type":    "slider",
                "title":   "Moves per second",
                "min":     1,
                "max":     20,
                "offset":  1,
                "key":     "fps",
                "default": 5
            },
            {
                "type":    "slider",
                "title":   "Lit segments in a row",
                "min":     1,
                "max":     5,
                "offset":  1,
                "key":     "on_count",
                "default": 3
            },
            {
                "type":    "slider",
                "title":   "Dark segments in a row",
                "min":     1,
                "max":     5,
                "offset":  1,
                "key":     "off_count",
                "default": 1
            }
        ]
    },

    "Sparkle": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              sparkle_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "BPM",
                "key":     "multiplier",
                "map": {
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "BPM x1"
            },
            {
                "type":    "slider",
                "title":   "Density",
                "key":     "density",
                "min":     1,
                "max":     5,
                "offset":  1,
                "default": 1
            },
            {
                "type":    "checkbox",
                "title":   "Enable fade out",
                "key":     "fade_out",
                "default": True
            }
        ]
    },

    "Strobe": {
        "segmented":             False,
        "supports_segmentation": True,
        "function":              strobe_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            },
            {
                "type":    "slider",
                "title":   "Strobes per second",
                "key":     "frequency",
                "min":     1,
                "max":     20,
                "default": 5
            },
            {
                "type":    "slider",
                "title":   "Duty Cycle (%)",
                "key":     "duty_cycle",
                "min":     5,
                "max":     95,
                "offset":  5,
                "default": 50
            },
            {
                "type":    "slider",
                "title":   "First brightness",
                "key":     "first_brightness",
                "min":     0,
                "max":     100,
                "default": 100
            },
            {
                "type":    "slider",
                "title":   "Second brightness",
                "key":     "second_brightness",
                "min":     0,
                "max":     100,
                "default": 0
            }
        ]
    },

    "Shocker": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              shocker_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            },
            {
                "type":    "slider",
                "title":   "Shocks per second",
                "key":     "frequency",
                "min":     1,
                "max":     15,
                "default": 3
            },
            {
                "type":    "checkbox",
                "title":   "Enable fade out",
                "key":     "fade_out",
                "default": True
            }
        ]
    },

    "Glitch": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              glitch_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            },
            {
                "type":    "selector",
                "title":   "Cluster Mode",
                "key":     "cluster_mode",
                "map": {
                    "Scattered": "Scattered",
                    "Clustered": "Clustered"
                },
                "default": "Scattered"
            },
            {
                "type":    "slider",
                "title":   "Glitches per second",
                "key":     "fps",
                "min":     1,
                "max":     30,
                "default": 10
            },
            {
                "type":    "slider",
                "title":   "Minimal brightness",
                "key":     "min_brightness_ratio",
                "min":     1,
                "max":     100,
                "default": 30
            },
            {
                "type":    "selector",
                "title":   "Glitch fill level",
                "key":     "duty_cycle",
                "map":     {"Less": 0.3, "More": 0.7},
                "default": "More"
            },
            {
                "type":    "checkbox",
                "title":   "Enable Fade out",
                "key":     "enable_fade_out",
                "default": True
            }
        ]
    },

    "BPM": {
        "segmented":             False,
        "supports_segmentation": True,
        "function":              bpm_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Mode",
                "key":     "mode",
                "map": {
                    "Standard":   "Standard",
                    "Punch":      "Punch",
                    "Dispersion": "Dispersion",
                    "Pumping":    "Pumping",
                    "Heartbeat":  "Heartbeat"
                },
                "default": "Standard"
            },
            {
                "type":    "slider",
                "title":   "Decay Length (%)",
                "key":     "decay_length",
                "min":     10,
                "max":     100,
                "offset":  5,
                "default": 50
            },
            {
                "type":    "selector",
                "title":   "Multiplier",
                "key":     "multiplier",
                "map": {
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "BPM x1"
            },
            {
                "type":    "checkbox",
                "title":   "Enable fading on sub - beats",
                "key":     "enable_fading",
                "default": True
            }
        ]
    },

    "Sidebeat": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              sidebeat_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Side",
                "key":     "part",
                "map": {
                    "Left":  "left",
                    "Both":  "both",
                    "Right": "right"
                },
                "default": "Both"
            }
        ]
    },

    "Boomerang": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              boomerang_effect,
        "settings": [
            {
                "type":    "slider",
                "title":   "Jumps",
                "key":     "jumps",
                "min":     4,
                "max":     12,
                "default": 4
            }
        ]
    },

    "Random Walk": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              random_walk_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            },
            {
                "type":    "slider",
                "title":   "Steps per second",
                "key":     "frequency",
                "min":     1,
                "max":     20,
                "default": 5
            },
            {
                "type":    "slider",
                "title":   "Cluster width",
                "key":     "width",
                "min":     1,
                "max":     8,
                "default": 1
            }
        ]
    },

    "Binary Counter": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              binary_counter_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "BPM",
                "key":     "multiplier",
                "map": {
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "BPM x1"
            }
        ]
    },

    "Chase": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              chase_effect,
        "settings": [
            {
                "type":    "slider",
                "title":   "Width",
                "key":     "width",
                "min":     1,
                "max":     10,
                "offset":  1,
                "default": 3
            },
            {
                "type":    "slider",
                "title":   "Gap",
                "key":     "gap",
                "min":     0,
                "max":     5,
                "offset":  1,
                "default": 0
            },
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "direction",
                "map":     {"To the left": -1, "To the right": 1},
                "default": "To the left"
            },
            {
                "type":    "checkbox",
                "title":   "Tail Gradient Fade",
                "key":     "tail_fade",
                "default": False
            },
            {
                "type":    "checkbox",
                "title":   "Invert (Dark Wave)",
                "key":     "invert",
                "default": False
            }
        ]
    },

    "Ripple": {
        "segmented":             True,
        "supports_segmentation": True,
        "function":              ripple_effect,
        "settings": [
            {
                "type":    "slider",
                "title":   "Tail",
                "key":     "tail",
                "min":     1,
                "max":     10,
                "offset":  1,
                "default": 5
            },
            {
                "type":    "slider",
                "title":   "Center Offset (%)",
                "key":     "center_offset",
                "min":     0,
                "max":     100,
                "offset":  5,
                "default": 50
            }
        ]
    },

    "Matrix Wave": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_wave_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "mode",
                "map": {
                    "Outward": "Outward",
                    "Inward":  "Inward"
                },
                "default": "Outward"
            },
            {
                "type":    "slider",
                "title":   "Wave Thickness (%)",
                "key":     "thickness",
                "min":     5,
                "max":     80,
                "default": 28
            }
        ]
    },

    "Matrix X": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_x_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "BPM x1"
            },
            {
                "type":    "slider",
                "title":   "Speed (FPS)",
                "key":     "fps",
                "min":     1,
                "max":     20,
                "default": 4
            },
            {
                "type":    "slider",
                "title":   "X Count",
                "key":     "quantity",
                "min":     1,
                "max":     10,
                "default": 1
            },
            {
                "type":    "slider",
                "title":   "X Size (LEDs)",
                "key":     "size",
                "min":     3,
                "max":     15,
                "default": 5
            },
            {
                "type":    "slider",
                "title":   "Thickness (LEDs)",
                "key":     "thickness",
                "min":     1,
                "max":     5,
                "default": 1
            },
            {
                "type":    "checkbox",
                "title":   "Enable fade out",
                "key":     "fade_out",
                "default": True
            },
            {
                "type":    "selector",
                "title":   "Placement",
                "key":     "placement",
                "map": {
                    "Random":     "Random",
                    "Sweep":      "Sweep",
                    "Center Out": "Center Out",
                    "Edges In":   "Edges In"
                },
                "default": "Random"
            }
        ]
    },

    "Matrix Rotate": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_rotate_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Shape",
                "key":     "shape",
                "map": {
                    "Diamond": "Diamond",
                    "Square":  "Square",
                    "Line":    "Line"
                },
                "default": "Line"
            },
            {
                "type":    "slider",
                "title":   "Size (LEDs)",
                "key":     "size",
                "min":     3,
                "max":     15,
                "offset":  2,
                "default": 7
            },
            {
                "type":    "slider",
                "title":   "Line Thickness",
                "key":     "thickness",
                "min":     1,
                "max":     5,
                "default": 1
            },
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "direction",
                "map": {
                    "Clockwise":         "Clockwise",
                    "Reverse":            "Counter-Clockwise"
                },
                "default": "Clockwise"
            },
            {
                "type":    "slider",
                "title":   "Start Angle",
                "key":     "start_angle",
                "min":     0,
                "max":     359,
                "default": 0
            }
        ]
    },

    "Matrix Laser": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_laser_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Animation",
                "key":     "animation",
                "map": {
                    "Fixed":        "Fixed",
                    "Rotate":       "Rotate",
                    "Sweep":        "Sweep",
                    "Pulse Length": "Pulse Length",
                    "Pulse Width":  "Pulse Width",
                    "Pulse Both":   "Pulse Both"
                },
                "default": "Rotate"
            },
            {
                "type":    "slider",
                "title":   "Source X (%)",
                "key":     "source_x",
                "min":     -150,
                "max":     150,
                "offset":  10,
                "default": -100
            },
            {
                "type":    "slider",
                "title":   "Source Y (%)",
                "key":     "source_y",
                "min":     -150,
                "max":     150,
                "offset":  10,
                "default": 0
            },
            {
                "type":    "slider",
                "title":   "Angle",
                "key":     "angle",
                "min":     0,
                "max":     359,
                "default": 0
            },
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "direction",
                "map": {
                    "Clockwise": "Clockwise",
                    "Reverse":   "Counter-Clockwise"
                },
                "default": "Clockwise"
            },
            {
                "type":    "slider",
                "title":   "Beam Length (%)",
                "key":     "beam_length",
                "min":     10,
                "max":     200,
                "offset":  5,
                "default": 120
            },
            {
                "type":    "slider",
                "title":   "Beam Width (LEDs)",
                "key":     "thickness",
                "min":     1,
                "max":     10,
                "default": 2
            },
            {
                "type":    "slider",
                "title":   "Brightness (%)",
                "key":     "brightness",
                "min":     0,
                "max":     100,
                "default": 100
            },
            {
                "type":    "slider",
                "title":   "Tip Falloff (%)",
                "key":     "falloff",
                "min":     0,
                "max":     100,
                "default": 0
            },
            {
                "type":    "slider",
                "title":   "Sweep Range (deg)",
                "key":     "sweep_range",
                "min":     15,
                "max":     180,
                "default": 90
            },
            {
                "type":    "slider",
                "title":   "Pulse Minimum (%)",
                "key":     "pulse_min",
                "min":     10,
                "max":     80,
                "default": 20
            },
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            },
            {
                "type":    "slider",
                "title":   "Cycles (when BPM off)",
                "key":     "cycles",
                "min":     1,
                "max":     10,
                "default": 1
            }
        ]
    },

    "Matrix Mirror": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "master_only":           True,
        "function":              matrix_mirror_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Axis",
                "key":     "axis",
                "map":     {"Horizontal": "Horizontal", "Vertical": "Vertical"},
                "default": "Horizontal"
            },
            {
                "type":    "slider",
                "title":   "Beam Width (%)",
                "min":     5,
                "max":     50,
                "key":     "width",
                "default": 18
            }
        ]
    },

    "Matrix Radar": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_radar_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "direction",
                "map": {
                    "Clockwise":         "Clockwise",
                    "Reverse":            "Counter-Clockwise"
                },
                "default": "Clockwise"
            },
            {
                "type":    "slider",
                "title":   "Beam Width (deg)",
                "min":     15,
                "max":     90,
                "key":     "beam_spread",
                "default": 45
            }
        ]
    },

    "Matrix Scan": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_scan_effect,
        "settings": [
            {
                "type":    "slider",
                "title":   "Angle",
                "key":     "angle",
                "min":     0,
                "max":     359,
                "default": 0
            },
            {
                "type":    "slider",
                "title":   "Beam Width (%)",
                "min":     10,
                "max":     50,
                "key":     "line_width",
                "default": 25
            },
            {
                "type":    "slider",
                "title":   "Empty lines",
                "min":     0,
                "max":     5,
                "key":     "gap",
                "default": 0
            }
        ]
    },

    "Matrix Spiral": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_spiral_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "direction",
                "map": {
                    "Clockwise":         "Clockwise",
                    "Reverse":            "Counter-Clockwise"
                },
                "default": "Clockwise"
            },
            {
                "type":    "slider",
                "title":   "Arms Count",
                "min":     1,
                "max":     4,
                "key":     "arms",
                "default": 2
            }
        ]
    },

    "Matrix Diamond": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_diamond_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "mode",
                "map": {
                    "Outward": "Outward",
                    "Inward":  "Inward"
                },
                "default": "Outward"
            },
            {
                "type":    "slider",
                "title":   "Angle",
                "key":     "angle",
                "min":     0,
                "max":     359,
                "default": 0
            }
        ]
    },

    "Matrix Clock": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_clock_effect,
        "settings": [
            {
                "type":    "selector",
                "title":   "Mode",
                "key":     "mode",
                "map": {
                    "Fill":  "Fill",
                    "Clear": "Clear"
                },
                "default": "Fill"
            },
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "direction",
                "map": {
                    "Clockwise":         "Clockwise",
                    "Reverse":            "Counter-Clockwise"
                },
                "default": "Clockwise"
            }
        ]
    },

    "Matrix Noise": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_noise_effect,
        "settings": [
            {
                "type":    "slider",
                "title":   "Density (%)",
                "min":     10,
                "max":     60,
                "key":     "density",
                "default": 30
            },
            {
                "type":    "slider",
                "title":   "Minimal brightness (%)",
                "min":     0,
                "max":     100,
                "key":     "min_brightness",
                "default": 30
            },
            {
                "type":    "slider",
                "title":   "Maximum brightness (%)",
                "min":     0,
                "max":     100,
                "key":     "max_brightness",
                "default": 100
            },
            {
                "type":    "slider",
                "title":   "FPS",
                "min":     5,
                "max":     30,
                "key":     "fps",
                "default": 15
            },
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            }
        ]
    },

    "Matrix Rain": {
        "segmented":             True,
        "supports_segmentation": True,
        "matrix_only":           True,
        "function":              matrix_rain_effect,
        "settings": [
            {
                "type":    "slider",
                "title":   "Column density (%)",
                "key":     "density",
                "min":     10,
                "max":     100,
                "default": 50
            },
            {
                "type":    "slider",
                "title":   "Speed (rows/s)",
                "key":     "speed",
                "min":     1,
                "max":     30,
                "default": 3
            },
            {
                "type":    "slider",
                "title":   "Tail length (rows)",
                "key":     "tail",
                "min":     1,
                "max":     10,
                "default": 4
            },
            {
                "type":    "selector",
                "title":   "Direction",
                "key":     "direction",
                "map": {
                    "Down": "Down",
                    "Up":   "Up"
                },
                "default": "Down"
            },
            {
                "type":    "selector",
                "title":   "Snap to BPM",
                "key":     "bpm_snap",
                "map": {
                    "Disabled": False,
                    "BPM x0.5": 0.5,
                    "BPM x1":   1,
                    "BPM x2":   2,
                    "BPM x4":   4
                },
                "default": "Disabled"
            }
        ]
    }
}

# Helper Functions

def is_segment_edited(glyph: dict) -> bool:
    return "segments" in glyph

def get_non_segmented_effects() -> dict:
    return {
        name: configuration
        for name, configuration in EffectsConfig.items()
        if not configuration.get("segmented", False)
        and not configuration.get("matrix_only", False)
        and not configuration.get("master_only", False)
    }


def get_segmented_effects() -> dict:
    return {
        name: configuration
        for name, configuration in EffectsConfig.items()
        if configuration.get("segmented", False) and not configuration.get("matrix_only", False)
    }

def get_matrix_effects() -> dict:
    return {
        name: configuration
        for name, configuration in EffectsConfig.items()
        if configuration.get("matrix_only", False)
    }

def get_effects_for_track(
        device:              object,
        track_identifier:    str,
        has_custom_segments: bool = False
    ) -> tuple[dict, bool]:

    is_matrix_master = device.is_matrix_master_track(track_identifier)
    is_master        = device.is_master_track(track_identifier)

    if is_matrix_master:
        if has_custom_segments:
            available = {
                name: configuration
                for name, configuration in EffectsConfig.items()
                if configuration.get("supports_segmentation", False)
                and not configuration.get("segmented", False)
                and not configuration.get("matrix_only", False)
            }

            return available, True

        available = {
            name: configuration
            for name, configuration in EffectsConfig.items()
            if configuration.get("matrix_only", False) or not configuration.get("segmented", False)
        }

        return available, True

    available = {
        name: configuration
        for name, configuration in EffectsConfig.items()
        if not configuration.get("matrix_only", False)
        and (is_master or not configuration.get("master_only", False))
    }

    has_segments = bool(device.get_track_segment_count(track_identifier))

    if not has_segments:
        available = {
            name: configuration
            for name, configuration in available.items()
            if not configuration.get("segmented", False)
        }

        return available, False

    if has_custom_segments:
        available = {
            name: configuration
            for name, configuration in available.items()
            if configuration.get("supports_segmentation", False)
        }

    return available, True