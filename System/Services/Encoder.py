from __future__ import annotations

import os
import json
import math
import zlib
import numpy
import base64
import shutil
import tempfile

from loguru import logger

from System.Common import (
    Utils,
    Constants
)

from System.Services import GlyphEffects

TIME_STEP_MS = 16.666

# Exceptions

class LabelsNoModelError(Exception):
    pass

class ZeroGlyphsError(Exception):
    pass

class UnknownFileFormatError(Exception):
    pass

# Audio & Metadata Helpers

def escape_ffmetadata(value: str) -> str:
    text = str(value)

    for character in ("\\", "=", ";", "#", "\n"):
        text = text.replace(character, f"\\{character}")

    return text

def get_audio_duration(path_to_audio: str) -> float:
    ffprobe_path = Constants.FFPROBE_PATH

    command = [
        ffprobe_path,
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path_to_audio
    ]

    result = Utils.run_hidden(command)

    return float(result.stdout.strip())

def get_ogg_metadata(path: str) -> dict:
    ffprobe_path = Constants.FFPROBE_PATH

    command = [
        ffprobe_path,
        "-v", "error",
        "-show_entries", "format_tags:stream_tags",
        "-of", "json",
        path
    ]

    result = Utils.run_hidden(command)

    if result.returncode != 0:
        return {}

    try:
        data = json.loads(result.stdout)

    except Exception:
        return {}

    tags = {}

    for stream in data.get("streams", []):
        for key, value in stream.get("tags", {}).items():
            tags[key.upper()] = value

    for key, value in data.get("format", {}).get("tags", {}).items():
        tags[key.upper()] = value

    return tags

def encode_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("utf-8").removesuffix("==").removesuffix("=")

def decode_base64_padded(data: str) -> bytes:
    remainder = len(data) % 4

    if remainder:
        data += "=" * (4 - remainder)

    return base64.b64decode(data)

def decode_author_data(author_base64: str) -> list[list[int]]:
    author_raw   = zlib.decompress(decode_base64_padded(author_base64))
    author_lines = author_raw.decode("utf-8").splitlines()

    return [
        [int(value) for value in line.rstrip(",").split(",") if value]
        for line in author_lines
        if line.strip()
    ]

def get_nearest_divisible_by(
        number:  float,
        divisor: float
    ) -> float:

    return round(number / divisor) * divisor

# Text Watermark

def get_text_matrix(
        text:          str,
        minimum_width: int = 24
    ) -> list[list[int]]:

    font          = Constants.DOT_FONT
    matrix_height = 5
    raw_matrix    = [[] for _ in range(matrix_height)]

    for character in text:
        character_data = font.get(character) or font.get(character.upper(), font[" "])

        for row_index in range(matrix_height):
            raw_matrix[row_index].extend(character_data[row_index])
            raw_matrix[row_index].append(0)

    current_width = len(raw_matrix[0])
    final_width   = max(current_width, minimum_width)
    pad_left      = (final_width - current_width) // 2
    pad_right     = final_width - current_width - pad_left

    return [
        [0] * pad_left + raw_matrix[row] + [0] * pad_right
        for row in range(matrix_height)
    ]

def generate_point_list(
        duration_ms: float,
        text:        str,
        view_width:  int = 24
    ) -> tuple[list[str], list[list[int]]]:

    matrix        = get_text_matrix(text, view_width)
    actual_width  = len(matrix[0])
    ms_per_column = duration_ms / (actual_width - 1) if actual_width > 1 else 0
    points_list   = []

    for column in range(actual_width):
        start_ms = int(column * ms_per_column)

        for row in range(5):
            if matrix[row][column] == 1:
                points_list.append(f"{start_ms}-{row}")

    return points_list, matrix

# Encoding & Export

def get_glyph_brightness(
        parsed_glyph: dict,
        step_index:   int,
        total_steps:  int
    ) -> float:

    if "keyframes" not in parsed_glyph:
        return parsed_glyph["brightness"]

    keyframes       = parsed_glyph["keyframes"]
    easing_function = Constants.VISUAL_EASINGS[parsed_glyph["easing"]]
    progress        = step_index / (total_steps - 1) if total_steps > 1 else 1.0

    if progress <= keyframes[0][0]:
        return keyframes[0][1]

    if progress >= keyframes[-1][0]:
        return keyframes[-1][1]

    for keyframe_index in range(len(keyframes) - 1):
        (time_one, brightness_one), (time_two, brightness_two) = keyframes[keyframe_index], keyframes[keyframe_index + 1]

        if not (time_one <= progress <= time_two):
            continue

        duration = time_two - time_one
        local_t  = (progress - time_one) / duration if duration > 0 else 1.0

        return brightness_one + (brightness_two - brightness_one) * easing_function(local_t)

    return 100.0

def parse_glyphs(
        glyphs: list[dict] | dict,
        device: Constants.DeviceConfig
    ) -> list[dict]:

    parsed_list  = []
    glyph_values = glyphs.values() if isinstance(glyphs, dict) else glyphs

    for glyph in glyph_values:
        start         = round(glyph["start"])
        duration      = round(glyph["duration"])
        rounded_start = get_nearest_divisible_by(start, TIME_STEP_MS)
        rounded_end   = get_nearest_divisible_by(start + duration, TIME_STEP_MS)

        if rounded_end <= rounded_start:
            rounded_end = rounded_start + TIME_STEP_MS

        track_identifier = glyph["track"]
        segments         = glyph.get("segments")
        segment_levels   = glyph.get("segment_levels")
        indices          = device.get_display_array_indexes(track_identifier, segments)

        item: dict = {
            "rastered_start": rounded_start,
            "rastered_end":   rounded_end,
            "array_indexes":  indices
        }

        if segment_levels is not None and segments is not None and len(segment_levels) == len(indices):
            item["segment_levels"] = segment_levels

        if "keyframes" in glyph:
            item["keyframes"] = glyph["keyframes"]
            item["easing"]    = glyph["easing"]

        else:
            item["brightness"] = glyph["brightness"]

        parsed_list.append(item)

    return parsed_list

def apply_glyphs_to_author(
        parsed_glyphs: list[dict],
        author_data:   list[list[int]]
    ) -> list[list[int]]:

    for glyph in parsed_glyphs:
        start_row = round(glyph["rastered_start"] / TIME_STEP_MS)
        end_row   = round(glyph["rastered_end"]   / TIME_STEP_MS)
        rows      = list(range(start_row, end_row))

        if not rows:
            continue

        for index, row_index in enumerate(rows):
            if not (0 <= row_index < len(author_data)):
                continue

            brightness_percent = get_glyph_brightness(glyph, index, len(rows))
            segment_levels     = glyph.get("segment_levels")

            if segment_levels is not None:
                for led_index, level_multiplier in zip(glyph["array_indexes"], segment_levels):
                    light_level                       = max(0, min(4095, round((brightness_percent * float(level_multiplier) / 100.0) * 4095.0)))
                    author_data[row_index][led_index] = max(author_data[row_index][led_index], light_level)

                continue

            light_level = max(0, min(4095, round((brightness_percent / 100.0) * 4095.0)))

            for led_index in glyph["array_indexes"]:
                author_data[row_index][led_index] = max(author_data[row_index][led_index], light_level)

    return author_data

def prepare_nglyph_data(
        device:       Constants.DeviceConfig,
        author_data:  list[list[int]],
        custom1_data: list[str]
    ) -> dict:

    return {
        "VERSION":     1,
        "PHONE_MODEL": device.code_name,
        "AUTHOR":      [f"{','.join(str(element) for element in line)}," for line in author_data],
        "CUSTOM1":     custom1_data
    }

def compress_and_encode_data(nglyph_data: dict) -> tuple[str, str]:
    author_raw  = ("\r\n".join(nglyph_data["AUTHOR"]) + "\r\n").encode("utf-8")
    custom1_raw = (",".join(nglyph_data["CUSTOM1"])   + ",").encode("utf-8")

    author_compressed  = zlib.compress(author_raw,  zlib.Z_BEST_COMPRESSION)
    custom1_compressed = zlib.compress(custom1_raw, zlib.Z_BEST_COMPRESSION)

    return encode_base64(author_compressed), encode_base64(custom1_compressed)

def prepare_metadata(
        device:         Constants.DeviceConfig,
        author_base64:  str,
        custom1_base64: str
    ) -> dict:

    return {
        "TITLE":    "Made with Cassette",
        "ALBUM":    "Made with Cassette",
        "AUTHOR":   author_base64,
        "COMPOSER": f"v1-{device.composer_code_name} Glyph Composer",
        "CUSTOM1":  custom1_base64,
        "CUSTOM2":  device.custom_two_string
    }

def run_ffmpeg(
        path_to_audio: str,
        destination:   str,
        metadata:      dict
    ) -> None:

    if not os.path.exists(Constants.FFMPEG_PATH):
        raise FileNotFoundError(f"FFmpeg not found at {Constants.FFMPEG_PATH}")

    if not os.path.exists(path_to_audio):
        raise FileNotFoundError(f"Input audio not found at {path_to_audio}")

    is_inplace            = (path_to_audio == destination)
    output_path           = destination + ".tmp.ogg" if is_inplace else destination
    destination_directory = os.path.dirname(destination)

    if destination_directory and not os.path.exists(destination_directory):
        os.makedirs(destination_directory, exist_ok = True)

    metadata_file_path = None

    try:
        with tempfile.NamedTemporaryFile(mode = "w", encoding = "utf-8", suffix = ".txt", delete = False) as metadata_file:
            metadata_file_path = metadata_file.name
            metadata_file.write(";FFMETADATA1\n")

            for key, value in metadata.items():
                escaped_key   = escape_ffmetadata(key)
                escaped_value = escape_ffmetadata(value)
                metadata_file.write(f"{escaped_key}={escaped_value}\n")

        command = [
            Constants.FFMPEG_PATH,
            "-y",
            "-v", "info",
            "-i", path_to_audio,
            "-i", metadata_file_path,
            "-map", "0:a",
            "-map_metadata", "1",
            "-map_metadata:s:a:0", "1",
            "-vn",
            "-c:a", "copy",
            output_path
        ]

        result = Utils.run_hidden(command)

        standard_output = result.stdout if isinstance(result.stdout, str) else result.stdout.decode("utf-8", errors = "ignore") if result.stdout else ""
        standard_error  = result.stderr if isinstance(result.stderr, str) else result.stderr.decode("utf-8", errors = "ignore") if result.stderr else ""

        if result.returncode != 0:
            error_output = standard_error or standard_output or "Unknown error"
            raise RuntimeError(f"FFmpeg export failed (code {result.returncode}): {error_output}")

    except Exception:
        if os.path.exists(output_path):
            try:
                os.remove(output_path)

            except Exception:
                pass

        raise

    finally:
        if metadata_file_path and os.path.exists(metadata_file_path):
            try:
                os.remove(metadata_file_path)

            except Exception:
                pass

    if is_inplace:
        shutil.move(output_path, destination)

def glyphs_to_ogg(
        path_to_audio: str,
        destination:   str,
        glyphs:        list[dict] | dict,
        model_code:    str,
        watermark:     str = "Cassette"
    ) -> None:

    device = Constants.DEVICES.get(model_code)

    if not device:
        raise ValueError(f"Unsupported device model: {model_code}")

    audio_duration = get_audio_duration(path_to_audio) * 1000
    author_lines   = math.ceil(float(audio_duration) / TIME_STEP_MS)
    author_data    = [[0 for _ in range(device.columns)] for _ in range(author_lines)]

    parsed_glyphs                 = parse_glyphs(glyphs, device)
    author_data                   = apply_glyphs_to_author(parsed_glyphs, author_data)
    custom1_data                  = generate_point_list(audio_duration, watermark)[0]
    nglyph_data                   = prepare_nglyph_data(device, author_data, custom1_data)
    author_base64, custom1_base64 = compress_and_encode_data(nglyph_data)
    metadata                      = prepare_metadata(device, author_base64, custom1_base64)

    run_ffmpeg(path_to_audio, destination, metadata)

# Fade Detection

def is_increasing(values: list[int]) -> bool:
    return all(left <= right for left, right in zip(values, values[1:]))

def is_decreasing(values: list[int]) -> bool:
    return all(left >= right for left, right in zip(values, values[1:]))

def is_peak_shape(values: list[int]) -> bool:
    if len(values) < 3:
        return False

    peak_index = values.index(max(values))

    if peak_index == 0 or peak_index == len(values) - 1:
        return False

    return is_increasing(values[:peak_index + 1]) and is_decreasing(values[peak_index:])

def detect_easing(data: list[int]) -> str:
    if len(data) < 3:
        return "linear"

    deltas = [current - previous for previous, current in zip(data, data[1:])]
    deltas = [delta for delta in deltas if delta != 0]

    if not deltas:
        return "linear"

    absolute_deltas = [abs(delta) for delta in deltas]
    increasing      = is_increasing(absolute_deltas)
    decreasing      = is_decreasing(absolute_deltas)

    if increasing and not decreasing:
        return "ease_in"

    if decreasing and not increasing:
        return "ease_out"

    if len(absolute_deltas) > 2 and is_peak_shape(absolute_deltas):
        return "ease_in_out"

    return "linear"

def resolve_fade_info(effect_data: list[int]) -> tuple[str | None, str, bool]:
    if len(effect_data) <= 1 or len(set(effect_data)) == 1:
        return None, "linear", False

    if is_increasing(effect_data):
        return "fade_in", detect_easing(effect_data), False

    if is_decreasing(effect_data):
        return "fade_out", detect_easing(effect_data), False

    if not is_peak_shape(effect_data):
        return None, "linear", True

    peak_index  = effect_data.index(max(effect_data))
    easing_type = "ease_in_out" if effect_data[peak_index] == effect_data[peak_index - 1] else "linear"

    return "fade_in_out", easing_type, False

# BNGC & Labels Import

def is_glyph_within_time_range(
        start_ms:    int,
        duration_ms: int,
        range_start: int | None,
        range_end:   int | None
    ) -> bool:

    glyph_end = start_ms + duration_ms

    if range_start is not None and start_ms < range_start:
        return False

    if range_end is not None and glyph_end > range_end:
        return False

    return True

def is_bngc_file(data: dict) -> bool:
    if not isinstance(data, dict) or not data:
        return False

    has_any_list = False

    for glyph_list in data.values():
        if not isinstance(glyph_list, list):
            return False

        has_any_list = True

        if glyph_list:
            first_item = glyph_list[0]

            return isinstance(first_item, dict) and "startTimeMilis" in first_item

    return has_any_list

def finalize_glyphs(
        grouped_dictionary: dict,
        configuration:      Constants.DeviceConfig
    ) -> dict:

    if not grouped_dictionary:
        raise ZeroGlyphsError("No valid glyphs found.")

    segments_map = configuration.segments_map

    for glyph in grouped_dictionary.values():
        if "segments" not in glyph:
            continue

        maximum_segments = segments_map.get(glyph["track"], 0)

        if len(glyph["segments"]) == maximum_segments and maximum_segments > 0:
            del glyph["segments"]

        else:
            glyph["segments"].sort()

    sorted_list = sorted(grouped_dictionary.values(), key = lambda item: item["start"])

    return {index: glyph for index, glyph in enumerate(sorted_list)}

def resolve_bngc_target_configuration(total_tracks: int) -> tuple[str, Constants.DeviceConfig]:
    for name, configuration in Constants.DEVICES.items():
        if configuration.total_tracks_with_segments == total_tracks:
            return name, configuration

    for name, configuration in Constants.DEVICES.items():
        if configuration.base_tracks == total_tracks:
            return name, configuration

    for name, configuration in Constants.DEVICES.items():
        if total_tracks in configuration.legacy_tracks:
            return name, configuration

    raise LabelsNoModelError(f"No device matches track count: {total_tracks}")

def bngc_to_glyphs(
        json_data: dict[str, list[dict[str, object]]],
        start_ms:  int | None = None,
        end_ms:    int | None = None
    ) -> tuple[str, dict[int, dict[str, object]]]:

    total_tracks                     = len(json_data)
    model_name, target_configuration = resolve_bngc_target_configuration(total_tracks)
    flat_track_map                   = []

    if total_tracks == target_configuration.total_tracks_with_segments:
        for track_number in range(1, target_configuration.base_tracks + 1):
            track_string = str(track_number)

            if track_string in target_configuration.segments_map:
                for segment_index in range(target_configuration.segments_map[track_string]):
                    flat_track_map.append((track_string, segment_index))

            else:
                flat_track_map.append((track_string, None))

    elif total_tracks == target_configuration.base_tracks:
        for track_number in range(1, target_configuration.base_tracks + 1):
            flat_track_map.append((str(track_number), None))

    grouped_glyphs = {}

    for track_index_string, glyph_list in json_data.items():
        try:
            track_index = int(track_index_string)

        except ValueError:
            continue

        if flat_track_map and 0 <= track_index < len(flat_track_map):
            target_tracks = [flat_track_map[track_index]]

        else:
            target_tracks = target_configuration.resolve_tracks(str(track_index + 1), total_tracks)

        for item in glyph_list:
            item_start_ms = int(round(item["startTimeMilis"]))
            duration_ms   = int(round(item["durationMilis"]))
            brightness    = int(round(item["startingBrightness"] / 40.95))

            if not is_glyph_within_time_range(item_start_ms, duration_ms, start_ms, end_ms):
                continue

            shifted_start_ms                   = item_start_ms - start_ms if start_ms and start_ms > 0 else item_start_ms
            fade_type, easing_type, is_complex = resolve_fade_info(item.get("effectData", []))

            for track_identifier, segment_index in target_tracks:
                time_key = (shifted_start_ms // 10, duration_ms // 10, track_identifier, brightness, fade_type)

                if time_key in grouped_glyphs:
                    existing = grouped_glyphs[time_key]

                    if segment_index is not None and segment_index not in existing.get("segments", []):
                        existing.setdefault("segments", []).append(segment_index)

                    continue

                new_glyph = {
                    "start":      shifted_start_ms,
                    "duration":   duration_ms,
                    "track":      track_identifier,
                    "brightness": brightness
                }

                if fade_type:
                    new_glyph = GlyphEffects.apply_visual_effect(
                        new_glyph,
                        "Fade",
                        {
                            "mode":   fade_type,
                            "easing": easing_type
                        }
                    )

                if segment_index is not None:
                    new_glyph["segments"] = [segment_index]

                if is_complex:
                    new_glyph["effect_type"] = "complex"

                grouped_glyphs[time_key] = new_glyph

    return model_name, finalize_glyphs(grouped_glyphs, target_configuration)

def labels_to_glyphs(
        data:     str,
        start_ms: int | None = None,
        end_ms:   int | None = None
    ) -> tuple[str, dict[int, dict]]:

    model_name = next(
        (
            line.split("PHONE_MODEL=")[-1].strip()
            for line in data.splitlines() if "PHONE_MODEL=" in line
        ),
        None
    )

    configuration = Constants.DEVICES.get(model_name)

    if not configuration:
        raise LabelsNoModelError(f"Unknown model: {model_name}")

    raw_lines = [
        line.strip() for line in data.splitlines()
        if line.strip() and not any(token in line for token in ["PHONE_MODEL", "LABEL_VERSION", "END"])
    ]

    unique_tracks_in_file = len(
        {
            line.split("\t")[2].split("-")[0].split(".")[0]
            for line in raw_lines if "\t" in line
        }
    )

    legacy_track_map = configuration.legacy_tracks.get(unique_tracks_in_file, {})
    segments_map     = configuration.segments_map
    grouped_glyphs   = {}

    for line in raw_lines:
        parts_tab = line.split("\t")

        if len(parts_tab) < 3:
            continue

        try:
            item_start_ms  = int(float(parts_tab[0]) * 1000)
            duration_ms    = int(float(parts_tab[1]) * 1000) - item_start_ms
            label_parts    = parts_tab[2].strip().split("-")
            track_part     = label_parts[0]
            brightness     = int(label_parts[1])
            end_brightness = int(label_parts[2]) if len(label_parts) >= 3 else None

            track_identifier_in = track_part.split(".")[0]
            manual_segment      = int(track_part.split(".")[1]) - 1 if "." in track_part else None

            if not is_glyph_within_time_range(item_start_ms, duration_ms, start_ms, end_ms):
                continue

            shifted_start_ms = item_start_ms - start_ms if start_ms and start_ms > 0 else item_start_ms
            legacy_mapping   = legacy_track_map.get(track_identifier_in)

            if legacy_mapping and manual_segment is not None:
                resolved_single = legacy_mapping[0] if len(legacy_mapping) == 1 else None

                if resolved_single and segments_map.get(resolved_single, 1) > 1:
                    target_tracks = [(resolved_single, manual_segment)]

                else:
                    if manual_segment >= len(legacy_mapping):
                        continue

                    target_tracks = [(legacy_mapping[manual_segment], None)]

            else:
                target_tracks = configuration.resolve_tracks(track_identifier_in, unique_tracks_in_file)

            for track_identifier, automatic_segment in target_tracks:
                time_key = (shifted_start_ms // 10, duration_ms // 10, track_identifier, brightness, end_brightness)

                if time_key in grouped_glyphs:
                    existing = grouped_glyphs[time_key]

                    if automatic_segment is not None and automatic_segment not in existing.get("segments", []):
                        existing.setdefault("segments", []).append(automatic_segment)

                    continue

                glyph = {
                    "start":      shifted_start_ms,
                    "duration":   duration_ms,
                    "track":      track_identifier,
                    "brightness": brightness
                }

                if end_brightness:
                    glyph = GlyphEffects.apply_visual_effect(
                        glyph,
                        "Fade",
                        {
                            "keyframes": [(0, brightness), (1, end_brightness)],
                            "easing":    "linear"
                        }
                    )

                final_segment = automatic_segment

                if final_segment is None and manual_segment is not None and segments_map.get(str(track_identifier), 1) > 1:
                    final_segment = manual_segment

                if final_segment is not None:
                    glyph["segments"] = [final_segment]

                grouped_glyphs[time_key] = glyph

        except Exception:
            continue

    return model_name, finalize_glyphs(grouped_glyphs, configuration)

def convert_to_glyphs(
        path:     str,
        start_ms: int,
        end_ms:   int
    ) -> tuple[str | None, dict[int, dict] | None]:

    with open(path, "r", encoding = "utf-8") as file_handle:
        content = file_handle.read()

    if "\t" in content:
        return labels_to_glyphs(content, start_ms, end_ms)

    try:
        parsed_json = json.loads(content)

    except (json.JSONDecodeError, UnicodeDecodeError):
        raise UnknownFileFormatError("File is neither a valid Labels file nor a JSON.")

    if is_bngc_file(parsed_json):
        return bngc_to_glyphs(parsed_json, start_ms, end_ms)

    logger.error(f"{path}: Unknown format")

    raise UnknownFileFormatError(f"Unknown file format for: {path}")

# Glyph OGG Decompilation

def resolve_model_from_ogg_metadata(
        metadata:     dict,
        column_count: int
    ) -> str | None:

    composer_text   = str(metadata.get("COMPOSER", "")).lower()
    ordered_devices = sorted(
        Constants.DEVICES.items(),
        key     = lambda entry: len(entry[1].composer_code_name),
        reverse = True
    )

    for model_code, configuration in ordered_devices:
        if configuration.composer_code_name.lower() in composer_text and configuration.columns == column_count:
            return model_code

    for model_code, configuration in ordered_devices:
        if configuration.columns == column_count:
            return model_code

    return None

def is_glyph_ogg(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False

    if not path.lower().endswith((".ogg", ".opus")):
        return False

    metadata      = get_ogg_metadata(path)
    author_base64 = metadata.get("AUTHOR")

    if not author_base64:
        return False

    try:
        author_data = decode_author_data(author_base64)

    except (ValueError, zlib.error, UnicodeDecodeError, TypeError):
        return False

    if not author_data or not author_data[0]:
        return False

    column_count = len(author_data[0])

    if any(len(row) != column_count for row in author_data):
        return False

    return resolve_model_from_ogg_metadata(metadata, column_count) is not None

def split_curve_discontinuities(values: numpy.ndarray) -> list[tuple[int, int]]:
    length = len(values)

    if length <= 2:
        return [(0, length)]

    splits = [0]

    for index in range(1, length):
        current_value  = float(values[index])
        previous_value = float(values[index - 1])

        is_initial_spike = (
            index == 1 and
            length >= 3 and
            (current_value - previous_value) >= 15.0 and
            previous_value <= current_value * 0.65 and
            current_value > float(values[2]) + 10.0
        )

        is_pulse_jump = (
            index >= 2 and
            (current_value - previous_value) >= 15.0 and
            previous_value <= current_value * 0.65 and
            previous_value <= float(values[index - 2]) + 1.5
        )

        is_plateau_step = (
            2 <= index <= length - 2 and
            abs(current_value - previous_value) >= 12.0 and
            abs(previous_value - float(values[index - 2])) <= 2.0 and
            abs(float(values[index + 1]) - current_value) <= 2.0
        )

        if is_initial_spike or is_pulse_jump or is_plateau_step:
            splits.append(index)

    splits.append(length)

    return [
        (splits[step], splits[step + 1])
        for step in range(len(splits) - 1)
        if splits[step + 1] > splits[step]
    ]

def simplify_keyframes_rdp(
        points:  list[tuple[float, float]],
        epsilon: float
    ) -> list[tuple[float, float]]:

    if len(points) <= 2:
        return points

    start_point   = points[0]
    end_point     = points[-1]
    time_span     = end_point[0] - start_point[0]
    maximum_error = -1.0
    split_index   = 0

    for index in range(1, len(points) - 1):
        point_time, point_brightness = points[index]
        local_fraction               = (point_time - start_point[0]) / time_span if time_span > 0.0 else 0.0
        predicted_brightness         = start_point[1] + (end_point[1] - start_point[1]) * local_fraction
        error_value                  = abs(point_brightness - predicted_brightness)

        if error_value > maximum_error:
            maximum_error = error_value
            split_index   = index

    if maximum_error > epsilon:
        left_points  = simplify_keyframes_rdp(points[:split_index + 1], epsilon)
        right_points = simplify_keyframes_rdp(points[split_index:], epsilon)

        return left_points[:-1] + right_points

    return [start_point, end_point]

def evaluate_keyframes_rmse(
        values:          numpy.ndarray,
        keyframes:       list[tuple[float, int]],
        easing_function: object
    ) -> tuple[float, float]:

    frame_count = len(values)

    if frame_count <= 1:
        return 0.0, 0.0

    times                         = numpy.linspace(0.0, 1.0, frame_count, dtype = numpy.float64)
    predicted                     = numpy.empty(frame_count, dtype = numpy.float64)
    first_time, first_brightness  = keyframes[0]
    last_time, last_brightness    = keyframes[-1]

    for index, progress in enumerate(times):
        if progress <= first_time:
            predicted[index] = float(first_brightness)
            continue

        if progress >= last_time:
            predicted[index] = float(last_brightness)
            continue

        for keyframe_index in range(len(keyframes) - 1):
            time_one, brightness_one = keyframes[keyframe_index]
            time_two, brightness_two = keyframes[keyframe_index + 1]

            if not (time_one <= progress <= time_two):
                continue

            segment_span     = time_two - time_one
            local_progress   = (progress - time_one) / segment_span if segment_span > 0.0 else 1.0
            predicted[index] = brightness_one + (brightness_two - brightness_one) * easing_function(local_progress)
            break

    differences = numpy.abs(values.astype(numpy.float64) - predicted)
    rmse_value  = float(numpy.sqrt(numpy.mean(differences * differences)))
    max_error   = float(numpy.max(differences))

    return rmse_value, max_error

def find_best_easing_fit(
        values:         numpy.ndarray,
        keyframes_list: list[list[tuple[float, int]]]
    ) -> tuple[str, list[tuple[float, int]], float, float]:

    best_easing    = "linear"
    best_keyframes = keyframes_list[0]
    best_rmse      = float("inf")
    best_max_error = float("inf")

    for candidate_keyframes in keyframes_list:
        for easing_name, easing_function in Constants.VISUAL_EASINGS.items():
            rmse_value, max_error = evaluate_keyframes_rmse(values, candidate_keyframes, easing_function)
            tie_break             = best_rmse - rmse_value

            if rmse_value < best_rmse - 0.15 or (abs(tie_break) <= 0.15 and easing_name == "linear"):
                best_rmse      = rmse_value
                best_max_error = max_error
                best_easing    = easing_name
                best_keyframes = candidate_keyframes

    return best_easing, best_keyframes, best_rmse, best_max_error

def fit_fade_settings(values: numpy.ndarray) -> dict | None:
    length = len(values)

    if length <= 1:
        return None

    minimum_value = float(numpy.min(values))
    maximum_value = float(numpy.max(values))

    if (maximum_value - minimum_value) <= 1.8:
        return None

    start_brightness = max(0, min(100, int(round(float(values[0])))))
    end_brightness   = max(0, min(100, int(round(float(values[-1])))))
    peak_brightness  = max(1, min(100, int(round(maximum_value))))

    if length == 2:
        mode = "fade_out" if start_brightness >= end_brightness else "fade_in"

        return {
            "mode":      mode,
            "easing":    "linear",
            "keyframes": [(0.0, start_brightness), (1.0, end_brightness)]
        }

    is_non_increasing = all(float(values[index]) <= float(values[index - 1]) + 1.8 for index in range(1, length))
    is_non_decreasing = all(float(values[index]) >= float(values[index - 1]) - 1.8 for index in range(1, length))

    if is_non_increasing and start_brightness > end_brightness:
        keyframes                                              = [(0.0, start_brightness), (1.0, end_brightness)]
        easing_name, resolved_keyframes, rmse_value, max_error = find_best_easing_fit(values, [keyframes])

        if rmse_value <= 4.5 and max_error <= 10.0:
            return {
                "mode":      "fade_out",
                "easing":    easing_name,
                "keyframes": resolved_keyframes
            }

    if is_non_decreasing and end_brightness > start_brightness:
        keyframes                                              = [(0.0, start_brightness), (1.0, end_brightness)]
        easing_name, resolved_keyframes, rmse_value, max_error = find_best_easing_fit(values, [keyframes])

        if rmse_value <= 4.5 and max_error <= 10.0:
            return {
                "mode":      "fade_in",
                "easing":    easing_name,
                "keyframes": resolved_keyframes
            }

    peak_indices = numpy.flatnonzero(values >= maximum_value - 1.5)
    peak_center  = (int(peak_indices[0]) + int(peak_indices[-1])) / 2.0
    peak_index   = int(round(peak_center))

    if 0 < peak_index < length - 1:
        left_increasing  = all(float(values[index]) >= float(values[index - 1]) - 1.8 for index in range(1, peak_index + 1))
        right_decreasing = all(float(values[index]) <= float(values[index - 1]) + 1.8 for index in range(peak_index + 1, length))

        if left_increasing and right_decreasing:
            peak_time      = max(0.01, min(0.99, round(peak_center / float(length - 1), 2)))
            candidate_sets = [[(0.0, start_brightness), (peak_time, peak_brightness), (1.0, end_brightness)]]

            if abs(peak_time - 0.5) <= 0.12:
                candidate_sets.insert(0, [(0.0, start_brightness), (0.5, peak_brightness), (1.0, end_brightness)])

            easing_name, resolved_keyframes, rmse_value, max_error = find_best_easing_fit(values, candidate_sets)

            if rmse_value <= 6.0 and max_error <= 14.0:
                return {
                    "mode":      "fade_in_out",
                    "easing":    easing_name,
                    "keyframes": resolved_keyframes
                }

    raw_points        = [(index / float(length - 1), float(values[index])) for index in range(length)]
    simplified_points = simplify_keyframes_rdp(raw_points, 2.5)
    cleaned_keyframes = [(0.0, start_brightness)]

    for point_time, point_brightness in simplified_points[1:-1]:
        rounded_time       = max(0.01, min(0.99, round(float(point_time), 2)))
        rounded_brightness = max(0, min(100, int(round(float(point_brightness)))))

        if rounded_time <= cleaned_keyframes[-1][0]:
            continue

        cleaned_keyframes.append((rounded_time, rounded_brightness))

    cleaned_keyframes.append((1.0, end_brightness))
    
    return {
        "mode":      "custom",
        "easing":    "linear",
        "keyframes": cleaned_keyframes
    }

def extract_column_runs(
        column_values: numpy.ndarray,
        column_lit:    numpy.ndarray
    ) -> list[tuple[int, int, numpy.ndarray]]:

    padded_lit  = numpy.concatenate(([False], column_lit, [False]))
    transitions = numpy.flatnonzero(padded_lit[1:] != padded_lit[:-1])
    raw_subruns = []

    for pair_index in range(0, len(transitions), 2):
        run_start = int(transitions[pair_index])
        run_end   = int(transitions[pair_index + 1])

        for sub_start, sub_end in split_curve_discontinuities(column_values[run_start:run_end]):
            raw_subruns.append((run_start + sub_start, run_start + sub_end))

    extended_runs = []
    total_frames  = len(column_values)

    for run_index, (sub_start, sub_end) in enumerate(raw_subruns):
        sub_values     = column_values[sub_start:sub_end]
        max_value      = float(numpy.max(sub_values))
        previous_end   = extended_runs[-1][1] if extended_runs else 0
        next_start     = raw_subruns[run_index + 1][0] if run_index + 1 < len(raw_subruns) else total_frames
        extended_start = sub_start
        extended_end   = sub_end

        if (
            len(sub_values) >= 2 and
            float(sub_values[0]) <= max(10.0, max_value * 0.25) and
            (max_value - float(sub_values[0])) >= 5.0 and
            float(sub_values[1]) >= float(sub_values[0]) - 1.5 and
            sub_start > previous_end and
            not bool(column_lit[sub_start - 1])
        ):
            extended_start = sub_start - 1
            sub_values     = numpy.concatenate((numpy.array([0.0], dtype = numpy.float32), sub_values))

        if (
            len(sub_values) >= 2 and
            float(sub_values[-1]) <= max(10.0, max_value * 0.25) and
            (max_value - float(sub_values[-1])) >= 5.0 and
            float(sub_values[-2]) >= float(sub_values[-1]) - 1.5 and
            sub_end < next_start and
            not bool(column_lit[sub_end])
        ):
            extended_end = sub_end + 1
            sub_values   = numpy.concatenate((sub_values, numpy.array([0.0], dtype = numpy.float32)))

        extended_runs.append((extended_start, extended_end, sub_values))

    return extended_runs

def build_glyph_from_envelope(
        track_name:      str,
        start_frame:     int,
        end_frame:       int,
        envelope_values: numpy.ndarray,
        segments:        list[int]   | None = None,
        segment_levels:  list[float] | None = None
    ) -> dict:

    start_ms        = int(round(start_frame * TIME_STEP_MS))
    end_ms          = int(round(end_frame * TIME_STEP_MS))
    duration_ms     = max(10, end_ms - start_ms)
    peak_brightness = max(1, min(100, int(round(float(numpy.max(envelope_values))))))

    glyph = {
        "start":      start_ms,
        "duration":   duration_ms,
        "track":      track_name,
        "brightness": peak_brightness
    }

    fade_settings = fit_fade_settings(envelope_values)

    if fade_settings is not None:
        glyph = GlyphEffects.apply_visual_effect(glyph, "Fade", fade_settings)

    if segments is not None:
        glyph["segments"] = segments

        if segment_levels is not None and len(segment_levels) == len(segments):
            glyph["segment_levels"] = segment_levels

    return glyph

def curves_match_normalized(
        first_values:  numpy.ndarray,
        second_values: numpy.ndarray,
        tolerance:     float = 0.05
    ) -> bool:

    if len(first_values) != len(second_values):
        return False

    first_peak  = max(float(numpy.max(first_values)), 1e-6)
    second_peak = max(float(numpy.max(second_values)), 1e-6)
    difference  = numpy.max(numpy.abs((first_values / first_peak) - (second_values / second_peak)))

    return float(difference) <= tolerance

def decompile_track_columns(
        track_name:     str,
        column_indices: list[int],
        percent_grid:   numpy.ndarray,
        lit_mask:       numpy.ndarray
    ) -> list[tuple[dict, numpy.ndarray]]:

    segment_count = len(column_indices)

    if segment_count == 0:
        return []

    if segment_count == 1:
        column_index = column_indices[0]
        runs         = extract_column_runs(percent_grid[:, column_index], lit_mask[:, column_index])

        return [
            (build_glyph_from_envelope(track_name, start_frame, end_frame, values), values)
            for start_frame, end_frame, values in runs
        ]

    sub_percent   = percent_grid[:, column_indices]
    sub_lit       = lit_mask[:, column_indices]
    active_frames = numpy.any(sub_lit, axis = 1)

    if not numpy.any(active_frames):
        return []

    active_slice = sub_percent[active_frames]
    is_uniform   = float(numpy.max(numpy.max(active_slice, axis = 1) - numpy.min(active_slice, axis = 1))) <= 1.8

    if is_uniform:
        row_values = numpy.mean(sub_percent, axis = 1)
        row_lit    = numpy.any(sub_lit, axis = 1)
        runs       = extract_column_runs(row_values, row_lit)

        return [
            (build_glyph_from_envelope(track_name, start_frame, end_frame, values), values)
            for start_frame, end_frame, values in runs
        ]

    runs_by_span: dict[tuple[int, int], list[tuple[int, numpy.ndarray, float]]] = {}

    for segment_index in range(segment_count):
        column_index = column_indices[segment_index]
        runs         = extract_column_runs(percent_grid[:, column_index], lit_mask[:, column_index])

        for start_frame, end_frame, values in runs:
            peak_value = max(float(numpy.max(values)), 1e-6)
            runs_by_span.setdefault((start_frame, end_frame), []).append((segment_index, values, peak_value))

    results: list[tuple[dict, numpy.ndarray]] = []

    for (start_frame, end_frame), entries in runs_by_span.items():
        entries.sort(key = lambda entry: entry[2], reverse = True)
        clusters: list[list[tuple[int, numpy.ndarray, float]]] = []

        for entry in entries:
            matched_cluster = None

            for cluster in clusters:
                if curves_match_normalized(entry[1], cluster[0][1], 0.05):
                    matched_cluster = cluster
                    break

            if matched_cluster is not None:
                matched_cluster.append(entry)

            else:
                clusters.append([entry])

        for cluster in clusters:
            cluster.sort(key = lambda entry: entry[0])

            stacked_values    = numpy.stack([entry[1] for entry in cluster], axis = 0)
            envelope          = numpy.max(stacked_values, axis = 0)
            global_peak       = max(float(numpy.max(envelope)), 1e-6)
            segments_list     = [entry[0] for entry in cluster]
            levels_list       = [round(max(0.0, min(1.0, entry[2] / global_peak)), 3) for entry in cluster]
            has_levels        = any(level < 0.98 for level in levels_list)
            resolved_segments = None if (len(segments_list) == segment_count and not has_levels) else segments_list
            resolved_levels   = levels_list if has_levels else None

            glyph = build_glyph_from_envelope(
                track_name,
                start_frame,
                end_frame,
                envelope,
                resolved_segments,
                resolved_levels
            )
            results.append((glyph, envelope))

    return results

def merge_mirror_zones_glyphs(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[dict]:

    column_indices = device.get_display_array_indexes(Constants.MASTER_TRACK_IDENTIFIER, None)
    entries        = decompile_track_columns(
        Constants.MASTER_TRACK_IDENTIFIER,
        column_indices,
        percent_grid,
        lit_mask
    )

    output: list[dict] = []

    for glyph, _ in entries:
        if "segments" in glyph and len(glyph["segments"]) == 1 and "segment_levels" not in glyph:
            glyph["track"] = str(glyph["segments"][0] + 1)
            del glyph["segments"]

        output.append(glyph)

    return output

def merge_non_matrix_master_glyphs(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[dict]:

    all_entries: list[tuple[dict, numpy.ndarray]] = []

    for track_number in range(1, device.base_tracks + 1):
        track_name = str(track_number)

        if track_name in device.segments_map:
            column_indices = [
                device.get_display_array_indexes(track_name, [segment_index])[0]
                for segment_index in range(device.segments_map[track_name])
            ]

        else:
            column_indices = device.get_display_array_indexes(track_name, None)

        all_entries.extend(
            decompile_track_columns(track_name, column_indices, percent_grid, lit_mask)
        )

    zone_offsets: dict[str, int] = {}
    current_offset               = 0

    for track_number in range(1, device.base_tracks + 1):
        track_name               = str(track_number)
        zone_offsets[track_name] = current_offset
        current_offset          += device.segments_map.get(track_name, 1)

    grouped_by_time: dict[tuple[int, int], list[tuple[dict, numpy.ndarray]]] = {}

    for entry in all_entries:
        glyph = entry[0]
        grouped_by_time.setdefault((glyph["start"], glyph["duration"]), []).append(entry)

    output: list[dict] = []

    for (start_ms, duration_ms), entries in grouped_by_time.items():
        if device.master_track_mode is Constants.MasterTrackMode.ALL_LIT:
            all_full = (
                len(entries) == device.base_tracks and
                len({entry[0]["track"] for entry in entries}) == device.base_tracks and
                all("segments" not in entry[0] and "segment_levels" not in entry[0] for entry in entries)
            )

            if all_full:
                reference_envelope = entries[0][1]
                reference_peak     = float(numpy.max(reference_envelope))
                peaks              = [float(numpy.max(entry[1])) for entry in entries]

                curves_equal = all(
                    curves_match_normalized(entry[1], reference_envelope, 0.05) and abs(peak - reference_peak) <= 2.5
                    for entry, peak in zip(entries, peaks)
                )

                if curves_equal:
                    combined_envelope = numpy.max(numpy.stack([entry[1] for entry in entries], axis = 0), axis = 0)
                    start_frame       = round(start_ms / TIME_STEP_MS)
                    end_frame         = round((start_ms + duration_ms) / TIME_STEP_MS)

                    output.append(
                        build_glyph_from_envelope(
                            Constants.MASTER_TRACK_IDENTIFIER,
                            start_frame,
                            end_frame,
                            combined_envelope
                        )
                    )
                    continue

            output.extend(entry[0] for entry in entries)
            continue

        clusters: list[list[tuple[dict, numpy.ndarray]]] = []

        for entry in entries:
            matched_cluster = None

            for cluster in clusters:
                if curves_match_normalized(entry[1], cluster[0][1], 0.05):
                    matched_cluster = cluster
                    break

            if matched_cluster is not None:
                matched_cluster.append(entry)

            else:
                clusters.append([entry])

        for cluster in clusters:
            unique_tracks  = {entry[0]["track"] for entry in cluster}
            full_count     = sum(1 for entry in cluster if "segments" not in entry[0] and "segment_levels" not in entry[0])
            peaks          = [float(numpy.max(entry[1])) for entry in cluster]
            is_all_full    = len(cluster) == device.base_tracks and len(unique_tracks) == device.base_tracks and full_count == len(cluster)
            is_equal_peaks = (max(peaks) - min(peaks)) <= 2.5

            if is_all_full and is_equal_peaks:
                combined_envelope = numpy.max(numpy.stack([entry[1] for entry in cluster], axis = 0), axis = 0)
                start_frame       = round(start_ms / TIME_STEP_MS)
                end_frame         = round((start_ms + duration_ms) / TIME_STEP_MS)

                output.append(
                    build_glyph_from_envelope(
                        Constants.MASTER_TRACK_IDENTIFIER,
                        start_frame,
                        end_frame,
                        combined_envelope
                    )
                )
                continue

            if len(unique_tracks) == device.base_tracks and len(cluster) == device.base_tracks and full_count < len(cluster):
                combined_envelope = numpy.max(numpy.stack([entry[1] for entry in cluster], axis = 0), axis = 0)
                global_peak       = max(float(numpy.max(combined_envelope)), 1e-6)
                zone_pairs        = []

                for glyph, envelope in cluster:
                    track_name  = glyph["track"]
                    track_peak  = float(numpy.max(envelope))
                    track_scale = track_peak / global_peak
                    base_offset = zone_offsets[track_name]
                    track_count = device.segments_map.get(track_name, 1)

                    segments = glyph["segments"] if "segments" in glyph else list(range(track_count))
                    levels   = glyph["segment_levels"] if "segment_levels" in glyph else [1.0] * len(segments)

                    for segment_index, level in zip(segments, levels):
                        zone_pairs.append((base_offset + segment_index, round(track_scale * level, 3)))

                zone_pairs.sort(key = lambda pair: pair[0])

                merged_segments = [pair[0] for pair in zone_pairs]
                merged_levels   = [pair[1] for pair in zone_pairs]
                has_levels      = any(level < 0.98 for level in merged_levels)
                start_frame     = round(start_ms / TIME_STEP_MS)
                end_frame       = round((start_ms + duration_ms) / TIME_STEP_MS)

                output.append(
                    build_glyph_from_envelope(
                        Constants.MASTER_TRACK_IDENTIFIER,
                        start_frame,
                        end_frame,
                        combined_envelope,
                        None if (len(merged_segments) == device.master_track_segments and not has_levels) else merged_segments,
                        merged_levels if has_levels else None
                    )
                )
                continue

            output.extend(entry[0] for entry in cluster)

    return output

def merge_matrix_master_glyphs(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[dict]:

    all_entries: list[tuple[dict, numpy.ndarray]] = []

    for row_index in range(device.matrix_height):
        track_name     = str(row_index + 1)
        column_indices = device.glyph_indexes[row_index]

        all_entries.extend(
            decompile_track_columns(track_name, column_indices, percent_grid, lit_mask)
        )

    row_segment_to_led = {
        pair: led_index
        for led_index, pair in enumerate(device.matrix_led_to_row_segment)
    }

    grouped_by_time: dict[tuple[int, int], list[tuple[dict, numpy.ndarray]]] = {}

    for entry in all_entries:
        glyph = entry[0]
        grouped_by_time.setdefault((glyph["start"], glyph["duration"]), []).append(entry)

    output: list[dict] = []

    for (start_ms, duration_ms), entries in grouped_by_time.items():
        clusters: list[list[tuple[dict, numpy.ndarray]]] = []

        for entry in entries:
            matched_cluster = None

            for cluster in clusters:
                if curves_match_normalized(entry[1], cluster[0][1], 0.05):
                    matched_cluster = cluster
                    break

            if matched_cluster is not None:
                matched_cluster.append(entry)

            else:
                clusters.append([entry])

        for cluster in clusters:
            full_uniform_count = sum(
                1 for glyph, _ in cluster
                if "segments" not in glyph and "segment_levels" not in glyph
            )
            partial_or_leveled = len(cluster) - full_uniform_count
            peaks              = [float(numpy.max(envelope)) for _, envelope in cluster]
            is_equal_peaks     = (max(peaks) - min(peaks)) <= 2.5

            is_full_matrix = (
                len(cluster) == device.matrix_height and
                partial_or_leveled == 0 and
                is_equal_peaks
            )

            if is_full_matrix:
                combined_envelope = numpy.max(numpy.stack([envelope for _, envelope in cluster], axis = 0), axis = 0)
                start_frame       = round(start_ms / TIME_STEP_MS)
                end_frame         = round((start_ms + duration_ms) / TIME_STEP_MS)

                output.append(
                    build_glyph_from_envelope(
                        Constants.MASTER_TRACK_IDENTIFIER,
                        start_frame,
                        end_frame,
                        combined_envelope
                    )
                )
                continue

            is_two_dimensional_shape = (
                partial_or_leveled >= 2 or
                (len(cluster) >= 3 and partial_or_leveled >= 1)
            )

            if is_two_dimensional_shape:
                combined_envelope = numpy.max(numpy.stack([envelope for _, envelope in cluster], axis = 0), axis = 0)
                global_peak       = max(float(numpy.max(combined_envelope)), 1e-6)
                led_pairs         = []

                for glyph, envelope in cluster:
                    track_name = glyph["track"]
                    row_index  = int(track_name) - 1
                    row_width  = device.matrix_rows[row_index]
                    row_peak   = float(numpy.max(envelope))
                    row_scale  = row_peak / global_peak

                    segments = glyph["segments"] if "segments" in glyph else list(range(row_width))
                    levels   = glyph["segment_levels"] if "segment_levels" in glyph else [1.0] * len(segments)

                    for segment_index, level in zip(segments, levels):
                        led_index = row_segment_to_led.get((track_name, segment_index))

                        if led_index is not None:
                            led_pairs.append((led_index, round(row_scale * level, 3)))

                led_pairs.sort(key = lambda pair: pair[0])

                merged_segments = [pair[0] for pair in led_pairs]
                merged_levels   = [pair[1] for pair in led_pairs]
                has_levels      = any(level < 0.98 for level in merged_levels)
                start_frame     = round(start_ms / TIME_STEP_MS)
                end_frame       = round((start_ms + duration_ms) / TIME_STEP_MS)

                output.append(
                    build_glyph_from_envelope(
                        Constants.MASTER_TRACK_IDENTIFIER,
                        start_frame,
                        end_frame,
                        combined_envelope,
                        None if (len(merged_segments) == device.total_matrix_leds and not has_levels) else merged_segments,
                        merged_levels if has_levels else None
                    )
                )
                continue

            output.extend(glyph for glyph, _ in cluster)

    return output

def author_data_to_glyphs(
        author_data: list[list[int]],
        model_name:  str
    ) -> list[dict]:

    if not author_data:
        return []

    device       = Constants.DEVICES[model_name]
    raw_grid     = numpy.array(author_data, dtype = numpy.float32)
    percent_grid = numpy.clip(raw_grid / 40.95, 0.0, 100.0)
    lit_mask     = raw_grid > 0.0

    if device.is_matrix:
        return merge_matrix_master_glyphs(device, percent_grid, lit_mask)

    if device.master_track_mode is Constants.MasterTrackMode.MIRROR_ZONES:
        return merge_mirror_zones_glyphs(device, percent_grid, lit_mask)

    return merge_non_matrix_master_glyphs(device, percent_grid, lit_mask)

def ogg_to_glyphs(
        path:     str,
        start_ms: int | None = None,
        end_ms:   int | None = None
    ) -> tuple[str, dict[int, dict]]:

    metadata      = get_ogg_metadata(path)
    author_base64 = metadata.get("AUTHOR")

    if not author_base64:
        raise UnknownFileFormatError(f"No AUTHOR glyph data found in: {path}")

    try:
        author_data = decode_author_data(author_base64)

    except (ValueError, zlib.error, UnicodeDecodeError, TypeError):
        raise UnknownFileFormatError(f"Invalid AUTHOR glyph data in: {path}")

    if not author_data or not author_data[0]:
        raise ZeroGlyphsError("No valid glyphs found.")

    column_count = len(author_data[0])
    model_name   = resolve_model_from_ogg_metadata(metadata, column_count)

    if not model_name:
        raise LabelsNoModelError(f"No device matches OGG column count: {column_count}")

    total_frames   = len(author_data)
    total_audio_ms = total_frames * TIME_STEP_MS
    start_frame    = max(0, min(total_frames, round(start_ms / TIME_STEP_MS))) if (start_ms and start_ms > 0) else 0

    if end_ms is None or end_ms <= 0 or end_ms >= total_audio_ms - TIME_STEP_MS:
        end_frame = total_frames

    else:
        end_frame = max(start_frame, min(total_frames, round(end_ms / TIME_STEP_MS)))

    sliced_data = author_data[start_frame:end_frame]
    glyph_list  = author_data_to_glyphs(sliced_data, model_name)

    if not glyph_list:
        raise ZeroGlyphsError("No valid glyphs found.")

    if end_ms is not None and end_ms > 0:
        max_duration_ms = max(10, int(round((end_frame - start_frame) * TIME_STEP_MS)))
        clamped_list    = []

        for glyph in glyph_list:
            if glyph["start"] >= max_duration_ms:
                continue

            if glyph["start"] + glyph["duration"] > max_duration_ms:
                glyph["duration"] = max_duration_ms - glyph["start"]

            if glyph["duration"] >= 10:
                clamped_list.append(glyph)

        glyph_list = clamped_list

    if not glyph_list:
        raise ZeroGlyphsError("No valid glyphs found.")

    glyph_list.sort(key = lambda item: (item["start"], item["track"]))

    return model_name, {index: glyph for index, glyph in enumerate(glyph_list)}

# Trimming

def build_audio_fade_filters(
        duration_sec: float,
        fade_in_ms:   float = 120.0,
        fade_out_ms:  float = 120.0
    ) -> tuple[str | None, str | None]:

    if duration_sec <= 0:
        return None, None

    fade_in_sec  = min(max(0.0, fade_in_ms  / 1000.0), duration_sec)
    fade_out_sec = min(max(0.0, fade_out_ms / 1000.0), duration_sec)
    filters      = []

    if fade_in_sec > 0:
        filters.append(f"afade=t=in:st=0:d={fade_in_sec}")

    if fade_out_sec > 0:
        fade_out_start = max(0.0, duration_sec - fade_out_sec)
        filters.append(f"afade=t=out:st={fade_out_start}:d={fade_out_sec}")

    return ",".join(filters) if filters else None, ("libopus" if filters else None)

def trim_glyphs_ogg(
        path:        str,
        output:      str,
        start_ms:    int,
        end_ms:      int,
        fade_in_ms:  int = 0,
        fade_out_ms: int = 0
    ) -> None:

    metadata      = get_ogg_metadata(path)
    author_base64 = metadata.get("AUTHOR")
    custom1_b64   = metadata.get("CUSTOM1")

    if not author_base64:
        raise ValueError(f"No AUTHOR glyph data found in: {path}")

    author_data     = decode_author_data(author_base64)
    start_frame     = round(start_ms / TIME_STEP_MS)
    end_frame       = round(end_ms   / TIME_STEP_MS)
    trimmed_data    = author_data[start_frame:end_frame]
    author_lines    = [f"{','.join(str(element) for element in line)}," for line in trimmed_data]
    author_raw_new  = ("\r\n".join(author_lines) + "\r\n").encode("utf-8")
    author_b64_new  = encode_base64(zlib.compress(author_raw_new, zlib.Z_BEST_COMPRESSION))
    custom1_b64_new = custom1_b64

    if custom1_b64:
        custom1_raw     = zlib.decompress(decode_base64_padded(custom1_b64))
        original_points = [point for point in custom1_raw.decode("utf-8").rstrip(",").split(",") if point]
        shifted_points  = []

        for point in original_points:
            time_string, row_string = point.split("-")
            point_ms                = int(time_string)

            if not (start_ms <= point_ms <= end_ms):
                continue

            shifted_points.append(f"{round(point_ms - start_ms)}-{row_string}")

        custom1_raw_new = (",".join(shifted_points) + ",").encode("utf-8")
        custom1_b64_new = encode_base64(zlib.compress(custom1_raw_new, zlib.Z_BEST_COMPRESSION))

    clip_duration_sec         = max(0.0, (end_ms - start_ms) / 1000.0)
    fade_filters, audio_codec = build_audio_fade_filters(clip_duration_sec, fade_in_ms, fade_out_ms)

    is_inplace    = (os.path.abspath(path) == os.path.abspath(output))
    target_output = output + ".tmp.ogg" if is_inplace else output

    command = [
        Constants.FFMPEG_PATH,
        "-y",
        "-v", "error",
        "-ss", str(start_ms / 1000.0),
        "-t", str(clip_duration_sec),
        "-i", path,
        "-vn",
        "-map_metadata", "0",
        "-metadata", f"AUTHOR={author_b64_new}",
        "-metadata:s:a:0", f"AUTHOR={author_b64_new}"
    ]

    if custom1_b64_new:
        command.extend([
            "-metadata", f"CUSTOM1={custom1_b64_new}",
            "-metadata:s:a:0", f"CUSTOM1={custom1_b64_new}"
        ])

    if fade_filters:
        command += ["-af", fade_filters, "-c:a", audio_codec or "libopus"]

    else:
        command += ["-c:a", "copy"]

    command.append(target_output)

    result = Utils.run_hidden(command)

    if result.returncode != 0:
        if is_inplace and os.path.exists(target_output):
            os.remove(target_output)

        error_message = (result.stderr or "").strip()
        raise RuntimeError(error_message or "ffmpeg trimming failed")

    if is_inplace:
        shutil.move(target_output, output)