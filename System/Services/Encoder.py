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

# Audio and Metadata Helpers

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

    if result.returncode != 0 or not result.stdout.strip():
        logger.error(f"FFprobe failed to get duration for {path_to_audio}: {result.stderr}")

    return float(result.stdout.strip())

def merge_uppercase_tags(target: dict, source_tags: dict) -> None:
    for key, value in source_tags.items():
        target[key.upper()] = value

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
        merge_uppercase_tags(tags, stream.get("tags", {}))

    merge_uppercase_tags(tags, data.get("format", {}).get("tags", {}))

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

def try_decode_author_data(author_base64: str) -> list[list[int]] | None:
    try:
        return decode_author_data(author_base64)

    except (ValueError, zlib.error, UnicodeDecodeError, TypeError):
        return None

def get_nearest_divisible_by(number: float, divisor: float) -> float:
    return round(number / divisor) * divisor

def remove_file_silently(file_path: str) -> None:
    if not os.path.exists(file_path):
        return

    try:
        os.remove(file_path)

    except Exception:
        pass

def decode_process_output(output: str | bytes | None) -> str:
    if not output:
        return ""

    if isinstance(output, str):
        return output

    return output.decode("utf-8", errors = "ignore")

# Text Watermark

def append_character_to_matrix(
        raw_matrix:    list[list[int]],
        character:     str,
        matrix_height: int
    ) -> None:

    font           = Constants.DOT_FONT
    character_data = font.get(character) or font.get(character.upper(), font[" "])

    for row_index in range(matrix_height):
        raw_matrix[row_index].extend(character_data[row_index])
        raw_matrix[row_index].append(0)

def get_text_matrix(text: str, minimum_width: int = 24) -> list[list[int]]:
    matrix_height = 5
    raw_matrix    = [[] for row in range(matrix_height)]

    for character in text:
        append_character_to_matrix(raw_matrix, character, matrix_height)

    current_width = len(raw_matrix[0])
    final_width   = max(current_width, minimum_width)
    pad_left      = (final_width - current_width) // 2
    pad_right     = final_width - current_width - pad_left

    return [
        [0] * pad_left + raw_matrix[row] + [0] * pad_right
        for row in range(matrix_height)
    ]

def collect_column_points(
        matrix:   list[list[int]],
        column:   int,
        start_ms: int
    ) -> list[str]:

    column_points = []

    for row in range(5):
        if matrix[row][column] != 1:
            continue

        column_points.append(f"{start_ms}-{row}")

    return column_points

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
        points_list.extend(collect_column_points(matrix, column, start_ms))

    return points_list, matrix

# Encoding and Export

def interpolate_keyframes(
        keyframes:       list[tuple[float, float | int]],
        progress:        float,
        easing_function: object
    ) -> float:

    if progress <= keyframes[0][0]:
        return float(keyframes[0][1])

    if progress >= keyframes[-1][0]:
        return float(keyframes[-1][1])

    for keyframe_index in range(len(keyframes) - 1):
        time_one, brightness_one = keyframes[keyframe_index]
        time_two, brightness_two = keyframes[keyframe_index + 1]

        if not (time_one <= progress <= time_two):
            continue

        duration       = time_two - time_one
        local_progress = (progress - time_one) / duration if duration > 0.0 else 1.0

        return float(brightness_one) + (float(brightness_two) - float(brightness_one)) * easing_function(local_progress)

    return 100.0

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

    return interpolate_keyframes(keyframes, progress, easing_function)

def parse_single_glyph(glyph: dict, device: Constants.DeviceConfig) -> dict:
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

    item = {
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

    return item

def parse_glyphs(glyphs: list[dict] | dict, device: Constants.DeviceConfig) -> list[dict]:
    glyph_values = glyphs.values() if isinstance(glyphs, dict) else glyphs

    return [parse_single_glyph(glyph, device) for glyph in glyph_values]

def apply_row_brightness(
        row_data:           list[int],
        array_indexes:      list[int],
        brightness_percent: float,
        segment_levels:     list[float] | None
    ) -> None:

    if segment_levels is None:
        light_level = max(0, min(4095, round((brightness_percent / 100.0) * 4095.0)))

        for led_index in array_indexes:
            row_data[led_index] = max(row_data[led_index], light_level)

        return

    for led_index, level_multiplier in zip(array_indexes, segment_levels):
        light_level         = max(0, min(4095, round((brightness_percent * float(level_multiplier) / 100.0) * 4095.0)))
        row_data[led_index] = max(row_data[led_index], light_level)

def apply_single_glyph_to_author(glyph: dict, author_data: list[list[int]]) -> None:
    start_row = round(glyph["rastered_start"] / TIME_STEP_MS)
    end_row   = round(glyph["rastered_end"]   / TIME_STEP_MS)
    rows      = list(range(start_row, end_row))

    if not rows:
        return

    segment_levels = glyph.get("segment_levels")

    for index, row_index in enumerate(rows):
        if not (0 <= row_index < len(author_data)):
            continue

        brightness_percent = get_glyph_brightness(glyph, index, len(rows))
        apply_row_brightness(
            author_data[row_index],
            glyph["array_indexes"],
            brightness_percent,
            segment_levels
        )

def apply_glyphs_to_author(parsed_glyphs: list[dict], author_data: list[list[int]]) -> list[list[int]]:
    for glyph in parsed_glyphs:
        apply_single_glyph_to_author(glyph, author_data)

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

def write_ffmetadata_file(metadata: dict) -> str:
    with tempfile.NamedTemporaryFile(
        mode     = "w",
        encoding = "utf-8",
        suffix   = ".txt",
        delete   = False
    ) as metadata_file:
        metadata_file.write(";FFMETADATA1\n")

        for key, value in metadata.items():
            escaped_key   = escape_ffmetadata(key)
            escaped_value = escape_ffmetadata(value)
            metadata_file.write(f"{escaped_key}={escaped_value}\n")

        return metadata_file.name

def build_ffmpeg_export_command(
        path_to_audio:      str,
        metadata_file_path: str,
        output_path:        str
    ) -> list[str]:

    return [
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

def run_ffmpeg(
        path_to_audio: str,
        destination:   str,
        metadata:      dict
    ) -> None:

    if not os.path.exists(Constants.FFMPEG_PATH):
        raise FileNotFoundError(f"FFmpeg not found at {Constants.FFMPEG_PATH}")

    if not os.path.exists(path_to_audio):
        raise FileNotFoundError(f"Input audio not found at {path_to_audio}")

    is_inplace            = (os.path.abspath(path_to_audio) == os.path.abspath(destination))
    output_path           = destination + ".tmp.ogg" if is_inplace else destination
    destination_directory = os.path.dirname(destination)

    if destination_directory and not os.path.exists(destination_directory):
        os.makedirs(destination_directory, exist_ok = True)

    metadata_file_path = None

    try:
        metadata_file_path = write_ffmetadata_file(metadata)
        command            = build_ffmpeg_export_command(path_to_audio, metadata_file_path, output_path)
        result             = Utils.run_hidden(command)

        if result.returncode != 0:
            standard_output = decode_process_output(result.stdout)
            standard_error  = decode_process_output(result.stderr)
            error_output    = standard_error or standard_output or "Unknown error"
            raise RuntimeError(f"FFmpeg export failed (code {result.returncode}): {error_output}")

    except Exception:
        remove_file_silently(output_path)
        raise

    finally:
        if metadata_file_path:
            remove_file_silently(metadata_file_path)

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

    audio_duration                = get_audio_duration(path_to_audio) * 1000
    author_lines                  = math.ceil(float(audio_duration) / TIME_STEP_MS)
    author_data                   = [[0 for column in range(device.columns)] for row in range(author_lines)]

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

# BNGC and Labels Import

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

        if not glyph_list:
            continue

        first_item = glyph_list[0]

        return isinstance(first_item, dict) and "startTimeMilis" in first_item

    return has_any_list

def normalize_glyph_segments(glyph: dict, segments_map: dict) -> None:
    if "segments" not in glyph:
        return

    maximum_segments = segments_map.get(glyph["track"], 0)

    if len(glyph["segments"]) == maximum_segments and maximum_segments > 0:
        del glyph["segments"]
        return

    glyph["segments"].sort()

def finalize_glyphs(grouped_dictionary: dict, configuration: Constants.DeviceConfig) -> dict:
    if not grouped_dictionary:
        raise ZeroGlyphsError("No valid glyphs found.")

    segments_map = configuration.segments_map

    for glyph in grouped_dictionary.values():
        normalize_glyph_segments(glyph, segments_map)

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

def append_bngc_track_entries(
        flat_track_map: list[tuple[str, int | None]],
        track_string:   str,
        segments_map:   dict
    ) -> None:

    if track_string not in segments_map:
        flat_track_map.append((track_string, None))
        return

    for segment_index in range(segments_map[track_string]):
        flat_track_map.append((track_string, segment_index))

def build_bngc_flat_track_map(target_configuration: Constants.DeviceConfig, total_tracks: int) -> list[tuple[str, int | None]]:
    if total_tracks == target_configuration.total_tracks_with_segments:
        flat_track_map = []

        for track_number in range(1, target_configuration.base_tracks + 1):
            append_bngc_track_entries(flat_track_map, str(track_number), target_configuration.segments_map)

        return flat_track_map

    if total_tracks == target_configuration.base_tracks:
        return [
            (str(track_number), None)
            for track_number in range(1, target_configuration.base_tracks + 1)
        ]

    return []

def add_segment_to_grouped_glyph(
        grouped_glyphs: dict,
        time_key:       tuple,
        segment_index:  int | None
    ) -> bool:

    if time_key not in grouped_glyphs:
        return False

    existing = grouped_glyphs[time_key]

    if segment_index is not None and segment_index not in existing.get("segments", []):
        existing.setdefault("segments", []).append(segment_index)

    return True

def create_bngc_glyph(
        shifted_start_ms: int,
        duration_ms:      int,
        track_identifier: str,
        brightness:       int,
        fade_type:        str | None,
        easing_type:      str,
        segment_index:    int | None,
        is_complex:       bool
    ) -> dict:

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

    return new_glyph

def process_bngc_item(
        grouped_glyphs: dict,
        item:           dict[str, object],
        target_tracks:  list[tuple[str, int | None]],
        start_ms:       int | None,
        end_ms:         int | None
    ) -> None:

    item_start_ms = int(round(item["startTimeMilis"]))
    duration_ms   = int(round(item["durationMilis"]))

    if not is_glyph_within_time_range(
        item_start_ms,
        duration_ms,
        start_ms,
        end_ms
    ):
        return

    brightness                         = int(round(item["startingBrightness"] / 40.95))
    shifted_start_ms                   = item_start_ms - start_ms if start_ms and start_ms > 0 else item_start_ms
    fade_type, easing_type, is_complex = resolve_fade_info(item.get("effectData", []))

    for track_identifier, segment_index in target_tracks:
        time_key = (shifted_start_ms // 10, duration_ms // 10, track_identifier, brightness, fade_type)

        if add_segment_to_grouped_glyph(grouped_glyphs, time_key, segment_index):
            continue

        grouped_glyphs[time_key] = create_bngc_glyph(
            shifted_start_ms,
            duration_ms,
            track_identifier,
            brightness,
            fade_type,
            easing_type,
            segment_index,
            is_complex
        )

def process_bngc_track(
        grouped_glyphs:       dict,
        track_index_string:   str,
        glyph_list:           list[dict[str, object]],
        flat_track_map:       list[tuple[str, int | None]],
        target_configuration: Constants.DeviceConfig,
        total_tracks:         int,
        start_ms:             int | None,
        end_ms:               int | None
    ) -> None:

    try:
        track_index = int(track_index_string)

    except ValueError:
        return

    if flat_track_map and 0 <= track_index < len(flat_track_map):
        target_tracks = [flat_track_map[track_index]]

    else:
        target_tracks = target_configuration.resolve_tracks(str(track_index + 1), total_tracks)

    for item in glyph_list:
        process_bngc_item(
            grouped_glyphs,
            item,
            target_tracks,
            start_ms,
            end_ms
        )

def bngc_to_glyphs(
        json_data: dict[str, list[dict[str, object]]],
        start_ms:  int | None = None,
        end_ms:    int | None = None
    ) -> tuple[str, dict[int, dict[str, object]]]:

    total_tracks                     = len(json_data)
    model_name, target_configuration = resolve_bngc_target_configuration(total_tracks)
    flat_track_map                   = build_bngc_flat_track_map(target_configuration, total_tracks)
    grouped_glyphs                   = {}

    for track_index_string, glyph_list in json_data.items():
        process_bngc_track(
            grouped_glyphs,
            track_index_string,
            glyph_list,
            flat_track_map,
            target_configuration,
            total_tracks,
            start_ms,
            end_ms
        )

    return model_name, finalize_glyphs(grouped_glyphs, target_configuration)

def extract_model_name_from_labels(data: str) -> str | None:
    return next(
        (
            line.split("PHONE_MODEL=")[-1].strip()
            for line in data.splitlines() if "PHONE_MODEL=" in line
        ),
        None
    )

def extract_label_raw_lines(data: str) -> list[str]:
    return [
        line.strip() for line in data.splitlines()
        if line.strip() and not any(token in line for token in ["PHONE_MODEL", "LABEL_VERSION", "END"])
    ]

def count_unique_label_tracks(raw_lines: list[str]) -> int:
    return len(
        {
            line.split("\t")[2].split("-")[0].split(".")[0]
            for line in raw_lines if "\t" in line
        }
    )

def resolve_label_target_tracks(
        configuration:         Constants.DeviceConfig,
        legacy_track_map:      dict,
        segments_map:          dict,
        track_identifier_in:   str,
        manual_segment:        int | None,
        unique_tracks_in_file: int
    ) -> list[tuple[str, int | None]]:

    legacy_mapping = legacy_track_map.get(track_identifier_in)

    if not legacy_mapping or manual_segment is None:
        return configuration.resolve_tracks(track_identifier_in, unique_tracks_in_file)

    resolved_single = legacy_mapping[0] if len(legacy_mapping) == 1 else None

    if resolved_single and segments_map.get(resolved_single, 1) > 1:
        return [(resolved_single, manual_segment)]

    if manual_segment >= len(legacy_mapping):
        return []

    return [(legacy_mapping[manual_segment], None)]

def create_label_glyph(
        shifted_start_ms: int,
        duration_ms:      int,
        track_identifier: str,
        brightness:       int,
        end_brightness:   int | None,
        final_segment:    int | None
    ) -> dict:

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

    if final_segment is not None:
        glyph["segments"] = [final_segment]

    return glyph

def process_label_line(
        grouped_glyphs:        dict,
        line:                  str,
        configuration:         Constants.DeviceConfig,
        legacy_track_map:      dict,
        segments_map:          dict,
        unique_tracks_in_file: int,
        start_ms:              int | None,
        end_ms:                int | None
    ) -> None:

    parts_tab = line.split("\t")

    if len(parts_tab) < 3:
        return

    try:
        item_start_ms  = int(float(parts_tab[0]) * 1000)
        duration_ms    = int(float(parts_tab[1]) * 1000) - item_start_ms
        label_parts    = parts_tab[2].strip().split("-")
        track_part     = label_parts[0]
        brightness     = int(label_parts[1])
        end_brightness = int(label_parts[2]) if len(label_parts) >= 3 else None

        track_identifier_in = track_part.split(".")[0]
        manual_segment      = int(track_part.split(".")[1]) - 1 if "." in track_part else None

    except Exception:
        return

    if not is_glyph_within_time_range(
        item_start_ms,
        duration_ms,
        start_ms,
        end_ms
    ):
        return

    shifted_start_ms = item_start_ms - start_ms if start_ms and start_ms > 0 else item_start_ms
    target_tracks    = resolve_label_target_tracks(
        configuration,
        legacy_track_map,
        segments_map,
        track_identifier_in,
        manual_segment,
        unique_tracks_in_file
    )

    for track_identifier, automatic_segment in target_tracks:
        time_key = (shifted_start_ms // 10, duration_ms // 10, track_identifier, brightness, end_brightness)

        if add_segment_to_grouped_glyph(grouped_glyphs, time_key, automatic_segment):
            continue

        final_segment = automatic_segment

        if final_segment is None and manual_segment is not None and segments_map.get(str(track_identifier), 1) > 1:
            final_segment = manual_segment

        grouped_glyphs[time_key] = create_label_glyph(
            shifted_start_ms,
            duration_ms,
            track_identifier,
            brightness,
            end_brightness,
            final_segment
        )

def labels_to_glyphs(
        data:     str,
        start_ms: int | None = None,
        end_ms:   int | None = None
    ) -> tuple[str, dict[int, dict]]:

    model_name    = extract_model_name_from_labels(data)
    configuration = Constants.DEVICES.get(model_name)

    if not configuration:
        raise LabelsNoModelError(f"Unknown model: {model_name}")

    raw_lines             = extract_label_raw_lines(data)
    unique_tracks_in_file = count_unique_label_tracks(raw_lines)
    legacy_track_map      = configuration.legacy_tracks.get(unique_tracks_in_file, {})
    segments_map          = configuration.segments_map
    grouped_glyphs        = {}

    for line in raw_lines:
        process_label_line(
            grouped_glyphs,
            line,
            configuration,
            legacy_track_map,
            segments_map,
            unique_tracks_in_file,
            start_ms,
            end_ms
        )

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

def resolve_model_from_ogg_metadata(metadata: dict, column_count: int) -> str | None:
    composer_text = str(metadata.get("COMPOSER", "")).lower()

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

    author_data = try_decode_author_data(author_base64)

    if not author_data or not author_data[0]:
        return False

    column_count = len(author_data[0])

    if any(len(row) != column_count for row in author_data):
        return False

    return resolve_model_from_ogg_metadata(metadata, column_count) is not None

def is_discontinuity_at_index(values: numpy.ndarray, index: int) -> bool:
    length         = len(values)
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

    return is_initial_spike or is_pulse_jump or is_plateau_step

def split_curve_discontinuities(values: numpy.ndarray) -> list[tuple[int, int]]:
    length = len(values)

    if length <= 2:
        return [(0, length)]

    splits = [0]

    for index in range(1, length):
        if is_discontinuity_at_index(values, index):
            splits.append(index)

    splits.append(length)

    return [
        (splits[step], splits[step + 1])
        for step in range(len(splits) - 1)
        if splits[step + 1] > splits[step]
    ]

def simplify_keyframes_rdp(points: list[tuple[float, float]], epsilon: float) -> list[tuple[float, float]]:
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

    times     = numpy.linspace(0.0, 1.0, frame_count, dtype = numpy.float64)
    predicted = numpy.array(
        [interpolate_keyframes(keyframes, float(progress), easing_function) for progress in times],
        dtype = numpy.float64
    )

    differences = numpy.abs(values.astype(numpy.float64) - predicted)
    rmse_value  = float(numpy.sqrt(numpy.mean(differences * differences)))
    max_error   = float(numpy.max(differences))

    return rmse_value, max_error

def should_replace_easing(
        rmse_value:  float,
        best_rmse:   float,
        easing_name: str
    ) -> bool:

    tie_break = best_rmse - rmse_value

    return rmse_value < best_rmse - 0.15 or (abs(tie_break) <= 0.15 and easing_name == "linear")

def evaluate_candidate_easings(
        values:              numpy.ndarray,
        candidate_keyframes: list[tuple[float, int]]
    ) -> tuple[str, float, float]:

    best_easing    = "linear"
    best_rmse      = float("inf")
    best_max_error = float("inf")

    for easing_name, easing_function in Constants.VISUAL_EASINGS.items():
        rmse_value, max_error = evaluate_keyframes_rmse(values, candidate_keyframes, easing_function)

        if not should_replace_easing(rmse_value, best_rmse, easing_name):
            continue

        best_rmse      = rmse_value
        best_max_error = max_error
        best_easing    = easing_name

    return best_easing, best_rmse, best_max_error

def find_best_easing_fit(values: numpy.ndarray, keyframes_list: list[list[tuple[float, int]]]) -> tuple[str, list[tuple[float, int]], float, float]:
    best_easing    = "linear"
    best_keyframes = keyframes_list[0]
    best_rmse      = float("inf")
    best_max_error = float("inf")

    for candidate_keyframes in keyframes_list:
        easing_name, rmse_value, max_error = evaluate_candidate_easings(values, candidate_keyframes)

        if not should_replace_easing(rmse_value, best_rmse, easing_name):
            continue

        best_rmse      = rmse_value
        best_max_error = max_error
        best_easing    = easing_name
        best_keyframes = candidate_keyframes

    return best_easing, best_keyframes, best_rmse, best_max_error

def fit_monotonic_fade(
        values:           numpy.ndarray,
        start_brightness: int,
        end_brightness:   int
    ) -> dict | None:

    length            = len(values)
    is_non_increasing = all(float(values[index]) <= float(values[index - 1]) + 1.8 for index in range(1, length))
    is_non_decreasing = all(float(values[index]) >= float(values[index - 1]) - 1.8 for index in range(1, length))

    if is_non_increasing and start_brightness > end_brightness:
        mode = "fade_out"

    elif is_non_decreasing and end_brightness > start_brightness:
        mode = "fade_in"

    else:
        return None

    keyframes                                              = [(0.0, start_brightness), (1.0, end_brightness)]
    easing_name, resolved_keyframes, rmse_value, max_error = find_best_easing_fit(values, [keyframes])

    if rmse_value > 4.5 or max_error > 10.0:
        return None

    return {
        "mode":      mode,
        "easing":    easing_name,
        "keyframes": resolved_keyframes
    }

def fit_peak_fade(
        values:           numpy.ndarray,
        start_brightness: int,
        end_brightness:   int,
        peak_brightness:  int,
        maximum_value:    float
    ) -> dict | None:

    length       = len(values)
    peak_indices = numpy.flatnonzero(values >= maximum_value - 1.5)
    peak_center  = (int(peak_indices[0]) + int(peak_indices[-1])) / 2.0
    peak_index   = int(round(peak_center))

    if not (0 < peak_index < length - 1):
        return None

    left_increasing  = all(float(values[index]) >= float(values[index - 1]) - 1.8 for index in range(1, peak_index + 1))
    right_decreasing = all(float(values[index]) <= float(values[index - 1]) + 1.8 for index in range(peak_index + 1, length))

    if not (left_increasing and right_decreasing):
        return None

    peak_time      = max(0.01, min(0.99, round(peak_center / float(length - 1), 2)))
    candidate_sets = [[(0.0, start_brightness), (peak_time, peak_brightness), (1.0, end_brightness)]]

    if abs(peak_time - 0.5) <= 0.12:
        candidate_sets.insert(0, [(0.0, start_brightness), (0.5, peak_brightness), (1.0, end_brightness)])

    easing_name, resolved_keyframes, rmse_value, max_error = find_best_easing_fit(values, candidate_sets)

    if rmse_value > 6.0 or max_error > 14.0:
        return None

    return {
        "mode":      "fade_in_out",
        "easing":    easing_name,
        "keyframes": resolved_keyframes
    }

def fit_custom_fade(
        values:           numpy.ndarray,
        start_brightness: int,
        end_brightness:   int
    ) -> dict:

    length            = len(values)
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

    monotonic_result = fit_monotonic_fade(values, start_brightness, end_brightness)

    if monotonic_result is not None:
        return monotonic_result

    peak_result = fit_peak_fade(
        values,
        start_brightness,
        end_brightness,
        peak_brightness,
        maximum_value
    )

    if peak_result is not None:
        return peak_result

    return fit_custom_fade(values, start_brightness, end_brightness)

def collect_raw_subruns(column_values: numpy.ndarray, column_lit: numpy.ndarray) -> list[tuple[int, int]]:
    padded_lit  = numpy.concatenate(([False], column_lit, [False]))
    transitions = numpy.flatnonzero(padded_lit[1:] != padded_lit[:-1])
    raw_subruns = []

    for pair_index in range(0, len(transitions), 2):
        run_start = int(transitions[pair_index])
        run_end   = int(transitions[pair_index + 1])

        for sub_start, sub_end in split_curve_discontinuities(column_values[run_start:run_end]):
            raw_subruns.append((run_start + sub_start, run_start + sub_end))

    return raw_subruns

def extend_single_run(
        column_values: numpy.ndarray,
        column_lit:    numpy.ndarray,
        sub_start:     int,
        sub_end:       int,
        previous_end:  int,
        next_start:    int
    ) -> tuple[int, int, numpy.ndarray]:

    sub_values     = column_values[sub_start:sub_end]
    max_value      = float(numpy.max(sub_values))
    extended_start = sub_start
    extended_end   = sub_end

    can_extend_start = (
        len(sub_values) >= 2                                 and
        float(sub_values[0]) <= max(10.0, max_value * 0.25)  and
        (max_value - float(sub_values[0])) >= 5.0            and
        float(sub_values[1]) >= float(sub_values[0]) - 1.5   and
        sub_start > previous_end                             and
        not bool(column_lit[sub_start - 1])
    )

    if can_extend_start:
        extended_start = sub_start - 1
        sub_values     = numpy.concatenate((numpy.array([0.0], dtype = numpy.float32), sub_values))

    can_extend_end = (
        len(sub_values) >= 2                                  and
        float(sub_values[-1]) <= max(10.0, max_value * 0.25)  and
        (max_value - float(sub_values[-1])) >= 5.0            and
        float(sub_values[-2]) >= float(sub_values[-1]) - 1.5  and
        sub_end < next_start                                  and
        not bool(column_lit[sub_end])
    )

    if can_extend_end:
        extended_end = sub_end + 1
        sub_values   = numpy.concatenate((sub_values, numpy.array([0.0], dtype = numpy.float32)))

    return extended_start, extended_end, sub_values

def extract_column_runs(column_values: numpy.ndarray, column_lit: numpy.ndarray) -> list[tuple[int, int, numpy.ndarray]]:
    raw_subruns   = collect_raw_subruns(column_values, column_lit)
    extended_runs = []
    total_frames  = len(column_values)

    for run_index, (sub_start, sub_end) in enumerate(raw_subruns):
        previous_end = extended_runs[-1][1] if extended_runs else 0
        next_start   = raw_subruns[run_index + 1][0] if run_index + 1 < len(raw_subruns) else total_frames

        extended_runs.append(
            extend_single_run(
                column_values,
                column_lit,
                sub_start,
                sub_end,
                previous_end,
                next_start
            )
        )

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

    if segments is None:
        return glyph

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

def find_matching_cluster(
        clusters:     list[list],
        curve:        numpy.ndarray,
        curve_getter: object
    ) -> list | None:

    for cluster in clusters:
        if curves_match_normalized(curve, curve_getter(cluster[0]), 0.05):
            return cluster

    return None

def cluster_items_by_curve(items: list, curve_getter: object) -> list[list]:
    clusters = []

    for item in items:
        matched_cluster = find_matching_cluster(clusters, curve_getter(item), curve_getter)

        if matched_cluster is not None:
            matched_cluster.append(item)
            continue

        clusters.append([item])

    return clusters

def resolve_segments_and_levels(index_level_pairs: list[tuple[int, float]], total_segment_count: int) -> tuple[list[int] | None, list[float] | None]:
    sorted_pairs      = sorted(index_level_pairs, key = lambda pair: pair[0])
    segments          = [pair[0] for pair in sorted_pairs]
    levels            = [pair[1] for pair in sorted_pairs]
    has_levels        = any(level < 0.98 for level in levels)
    resolved_segments = None if (len(segments) == total_segment_count and not has_levels) else segments
    resolved_levels   = levels if has_levels else None

    return resolved_segments, resolved_levels

def group_entries_by_time_span(entries: list[tuple[dict, numpy.ndarray]]) -> dict[tuple[int, int], list[tuple[dict, numpy.ndarray]]]:
    grouped_by_time = {}

    for entry in entries:
        glyph = entry[0]
        grouped_by_time.setdefault((glyph["start"], glyph["duration"]), []).append(entry)

    return grouped_by_time

def build_master_glyph_from_envelope(
        track_name:        str,
        start_ms:          int,
        duration_ms:       int,
        combined_envelope: numpy.ndarray,
        segments:          list[int]   | None = None,
        segment_levels:    list[float] | None = None
    ) -> dict:

    start_frame = round(start_ms / TIME_STEP_MS)
    end_frame   = round((start_ms + duration_ms) / TIME_STEP_MS)

    return build_glyph_from_envelope(
        track_name,
        start_frame,
        end_frame,
        combined_envelope,
        segments,
        segment_levels
    )

def decompile_single_column(
        track_name:   str,
        column_index: int,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[tuple[dict, numpy.ndarray]]:

    runs = extract_column_runs(percent_grid[:, column_index], lit_mask[:, column_index])

    return [
        (
            build_glyph_from_envelope(
                track_name,
                start_frame,
                end_frame,
                values
            ),
            values
        )
        for start_frame, end_frame, values in runs
    ]

def decompile_uniform_columns(
        track_name:  str,
        sub_percent: numpy.ndarray,
        sub_lit:     numpy.ndarray
    ) -> list[tuple[dict, numpy.ndarray]]:

    row_values = numpy.mean(sub_percent, axis = 1)
    row_lit    = numpy.any(sub_lit, axis = 1)
    runs       = extract_column_runs(row_values, row_lit)

    return [
        (
            build_glyph_from_envelope(
                track_name,
                start_frame,
                end_frame,
                values
            ),
            values
        )
        for start_frame, end_frame, values in runs
    ]

def group_column_runs_by_span(
        column_indices: list[int],
        percent_grid:   numpy.ndarray,
        lit_mask:       numpy.ndarray
    ) -> dict[tuple[int, int], list[tuple[int, numpy.ndarray, float]]]:

    runs_by_span = {}

    for segment_index, column_index in enumerate(column_indices):
        runs = extract_column_runs(percent_grid[:, column_index], lit_mask[:, column_index])

        for start_frame, end_frame, values in runs:
            peak_value = max(float(numpy.max(values)), 1e-6)
            runs_by_span.setdefault((start_frame, end_frame), []).append((segment_index, values, peak_value))

    return runs_by_span

def build_cluster_glyph(
        track_name:    str,
        start_frame:   int,
        end_frame:     int,
        segment_count: int,
        cluster:       list[tuple[int, numpy.ndarray, float]]
    ) -> tuple[dict, numpy.ndarray]:

    stacked_values                    = numpy.stack([entry[1] for entry in cluster], axis = 0)
    envelope                          = numpy.max(stacked_values, axis = 0)
    global_peak                       = max(float(numpy.max(envelope)), 1e-6)
    index_level_pairs                 = [(entry[0], round(max(0.0, min(1.0, entry[2] / global_peak)), 3)) for entry in cluster]
    resolved_segments, resolved_levels = resolve_segments_and_levels(index_level_pairs, segment_count)

    glyph = build_glyph_from_envelope(
        track_name,
        start_frame,
        end_frame,
        envelope,
        resolved_segments,
        resolved_levels
    )

    return glyph, envelope

def decompile_span_entries(
        track_name:    str,
        start_frame:   int,
        end_frame:     int,
        segment_count: int,
        entries:       list[tuple[int, numpy.ndarray, float]]
    ) -> list[tuple[dict, numpy.ndarray]]:

    entries.sort(key = lambda entry: entry[2], reverse = True)
    clusters = cluster_items_by_curve(entries, lambda entry: entry[1])

    return [
        build_cluster_glyph(
            track_name,
            start_frame,
            end_frame,
            segment_count,
            cluster
        )
        for cluster in clusters
    ]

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
        return decompile_single_column(
            track_name,
            column_indices[0],
            percent_grid,
            lit_mask
        )

    sub_percent   = percent_grid[:, column_indices]
    sub_lit       = lit_mask[:, column_indices]
    active_frames = numpy.any(sub_lit, axis = 1)

    if not numpy.any(active_frames):
        return []

    active_slice = sub_percent[active_frames]
    is_uniform   = float(numpy.max(numpy.max(active_slice, axis = 1) - numpy.min(active_slice, axis = 1))) <= 1.8

    if is_uniform:
        return decompile_uniform_columns(track_name, sub_percent, sub_lit)

    runs_by_span = group_column_runs_by_span(column_indices, percent_grid, lit_mask)
    results      = []

    for (start_frame, end_frame), entries in runs_by_span.items():
        results.extend(
            decompile_span_entries(
                track_name,
                start_frame,
                end_frame,
                segment_count,
                entries
            )
        )

    return results

def normalize_mirror_zone_glyph(glyph: dict) -> dict:
    if "segments" in glyph and len(glyph["segments"]) == 1 and "segment_levels" not in glyph:
        glyph["track"] = str(glyph["segments"][0] + 1)
        del glyph["segments"]

    return glyph

def merge_mirror_zones_glyphs(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[dict]:

    strip_master   = device.strip_master_track_identifier
    column_indices = device.get_display_array_indexes(strip_master, None)
    entries        = decompile_track_columns(
        strip_master,
        column_indices,
        percent_grid,
        lit_mask
    )

    return [normalize_mirror_zone_glyph(entry[0]) for entry in entries]

def collect_strip_entries(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[tuple[dict, numpy.ndarray]]:

    all_entries = []

    for track_name in device.strip_tracks:
        column_indices = device.get_display_array_indexes(track_name, None)

        all_entries.extend(
            decompile_track_columns(
                track_name,
                column_indices,
                percent_grid,
                lit_mask
            )
        )

    return all_entries

def build_strip_zone_offsets(device: Constants.DeviceConfig) -> dict[str, int]:
    zone_offsets   = {}
    current_offset = 0

    for track_name in device.strip_tracks:
        zone_offsets[track_name] = current_offset
        current_offset          += device.strip_segments_map.get(track_name, 1)

    return zone_offsets

def try_merge_all_lit_strip_entries(
        entries:      list[tuple[dict, numpy.ndarray]],
        strip_master: str,
        strip_count:  int,
        start_ms:     int,
        duration_ms:  int
    ) -> list[dict]:

    all_full = (
        bool(entries)                                                                             and
        len(entries) == strip_count                                                               and
        len({entry[0]["track"] for entry in entries}) == strip_count                              and
        all("segments" not in entry[0] and "segment_levels" not in entry[0] for entry in entries)
    )

    if not all_full:
        return [entry[0] for entry in entries]

    reference_envelope = entries[0][1]
    reference_peak     = float(numpy.max(reference_envelope))
    peaks              = [float(numpy.max(entry[1])) for entry in entries]

    curves_equal = all(
        curves_match_normalized(entry[1], reference_envelope, 0.05) and abs(peak - reference_peak) <= 2.5
        for entry, peak in zip(entries, peaks)
    )

    if not curves_equal:
        return [entry[0] for entry in entries]

    combined_envelope = numpy.max(numpy.stack([entry[1] for entry in entries], axis = 0), axis = 0)

    return [
        build_master_glyph_from_envelope(
            strip_master,
            start_ms,
            duration_ms,
            combined_envelope
        )
    ]

def append_strip_track_zone_pairs(
        zone_pairs:   list[tuple[int, float]],
        glyph:        dict,
        envelope:     numpy.ndarray,
        device:       Constants.DeviceConfig,
        zone_offsets: dict[str, int],
        global_peak:  float
    ) -> None:

    track_name  = glyph["track"]
    track_peak  = float(numpy.max(envelope))
    track_scale = track_peak / global_peak
    base_offset = zone_offsets[track_name]
    track_count = device.strip_segments_map.get(track_name, 1)
    segments    = glyph["segments"] if "segments" in glyph else list(range(track_count))
    levels      = glyph["segment_levels"] if "segment_levels" in glyph else [1.0] * len(segments)

    for segment_index, level in zip(segments, levels):
        zone_pairs.append((base_offset + segment_index, round(track_scale * level, 3)))

def collect_strip_zone_pairs(
        cluster:      list[tuple[dict, numpy.ndarray]],
        device:       Constants.DeviceConfig,
        zone_offsets: dict[str, int],
        global_peak:  float
    ) -> list[tuple[int, float]]:

    zone_pairs = []

    for glyph, envelope in cluster:
        append_strip_track_zone_pairs(
            zone_pairs,
            glyph,
            envelope,
            device,
            zone_offsets,
            global_peak
        )

    return zone_pairs

def merge_non_matrix_cluster(
        cluster:      list[tuple[dict, numpy.ndarray]],
        device:       Constants.DeviceConfig,
        zone_offsets: dict[str, int],
        start_ms:     int,
        duration_ms:  int
    ) -> list[dict]:

    strip_master   = device.strip_master_track_identifier
    strip_count    = device.strip_base_tracks
    unique_tracks  = {entry[0]["track"] for entry in cluster}
    full_count     = sum(1 for entry in cluster if "segments" not in entry[0] and "segment_levels" not in entry[0])
    peaks          = [float(numpy.max(entry[1])) for entry in cluster]
    is_all_full    = len(cluster) == strip_count and len(unique_tracks) == strip_count and full_count == len(cluster)
    is_equal_peaks = (max(peaks) - min(peaks)) <= 2.5

    if is_all_full and is_equal_peaks:
        combined_envelope = numpy.max(numpy.stack([entry[1] for entry in cluster], axis = 0), axis = 0)

        return [
            build_master_glyph_from_envelope(
                strip_master,
                start_ms,
                duration_ms,
                combined_envelope
            )
        ]

    if len(unique_tracks) == strip_count and len(cluster) == strip_count and full_count < len(cluster):
        combined_envelope                  = numpy.max(numpy.stack([entry[1] for entry in cluster], axis = 0), axis = 0)
        global_peak                        = max(float(numpy.max(combined_envelope)), 1e-6)
        zone_pairs                         = collect_strip_zone_pairs(cluster, device, zone_offsets, global_peak)
        resolved_segments, resolved_levels = resolve_segments_and_levels(zone_pairs, device.strip_master_segments)

        return [
            build_master_glyph_from_envelope(
                strip_master,
                start_ms,
                duration_ms,
                combined_envelope,
                resolved_segments,
                resolved_levels
            )
        ]

    return [entry[0] for entry in cluster]

def process_non_matrix_time_group(
        entries:      list[tuple[dict, numpy.ndarray]],
        device:       Constants.DeviceConfig,
        zone_offsets: dict[str, int],
        start_ms:     int,
        duration_ms:  int
    ) -> list[dict]:

    if device.strip_master_mode is Constants.MasterTrackMode.ALL_LIT:
        return try_merge_all_lit_strip_entries(
            entries,
            device.strip_master_track_identifier,
            device.strip_base_tracks,
            start_ms,
            duration_ms
        )

    clusters = cluster_items_by_curve(entries, lambda entry: entry[1])
    output   = []

    for cluster in clusters:
        output.extend(
            merge_non_matrix_cluster(
                cluster,
                device,
                zone_offsets,
                start_ms,
                duration_ms
            )
        )

    return output

def merge_non_matrix_master_glyphs(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[dict]:

    all_entries     = collect_strip_entries(device, percent_grid, lit_mask)
    zone_offsets    = build_strip_zone_offsets(device)
    grouped_by_time = group_entries_by_time_span(all_entries)
    output          = []

    for (start_ms, duration_ms), entries in grouped_by_time.items():
        output.extend(
            process_non_matrix_time_group(
                entries,
                device,
                zone_offsets,
                start_ms,
                duration_ms
            )
        )

    return output

def collect_matrix_entries(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[tuple[dict, numpy.ndarray]]:

    all_entries = []

    for row_index in range(device.matrix_height):
        track_name     = device.matrix_tracks[row_index]
        column_indices = device.matrix_row_glyph_indexes[row_index]

        all_entries.extend(
            decompile_track_columns(
                track_name,
                column_indices,
                percent_grid,
                lit_mask
            )
        )

    return all_entries

def append_matrix_row_led_pairs(
        led_pairs:          list[tuple[int, float]],
        glyph:              dict,
        envelope:           numpy.ndarray,
        device:             Constants.DeviceConfig,
        row_segment_to_led: dict[tuple[str, int], int],
        global_peak:        float
    ) -> None:

    track_name = glyph["track"]
    row_index  = device.matrix_track_to_row[track_name]
    row_width  = device.matrix_rows[row_index]
    row_peak   = float(numpy.max(envelope))
    row_scale  = row_peak / global_peak

    segments = glyph["segments"] if "segments" in glyph else list(range(row_width))
    levels   = glyph["segment_levels"] if "segment_levels" in glyph else [1.0] * len(segments)

    for segment_index, level in zip(segments, levels):
        led_index = row_segment_to_led.get((track_name, segment_index))

        if led_index is None:
            continue

        led_pairs.append((led_index, round(row_scale * level, 3)))

def collect_matrix_led_pairs(
        cluster:            list[tuple[dict, numpy.ndarray]],
        device:             Constants.DeviceConfig,
        row_segment_to_led: dict[tuple[str, int], int],
        global_peak:        float
    ) -> list[tuple[int, float]]:

    led_pairs = []

    for glyph, envelope in cluster:
        append_matrix_row_led_pairs(
            led_pairs,
            glyph,
            envelope,
            device,
            row_segment_to_led,
            global_peak
        )

    return led_pairs

def merge_matrix_cluster(
        cluster:            list[tuple[dict, numpy.ndarray]],
        device:             Constants.DeviceConfig,
        row_segment_to_led: dict[tuple[str, int], int],
        start_ms:           int,
        duration_ms:        int
    ) -> list[dict]:

    full_uniform_count = sum(
        1 for entry in cluster
        if "segments" not in entry[0] and "segment_levels" not in entry[0]
    )
    partial_or_leveled = len(cluster) - full_uniform_count
    peaks              = [float(numpy.max(entry[1])) for entry in cluster]
    is_equal_peaks     = (max(peaks) - min(peaks)) <= 2.5

    is_full_matrix = (
        len(cluster) == device.matrix_height and
        partial_or_leveled == 0              and
        is_equal_peaks
    )

    if is_full_matrix:
        combined_envelope = numpy.max(numpy.stack([entry[1] for entry in cluster], axis = 0), axis = 0)

        return [
            build_master_glyph_from_envelope(
                Constants.MASTER_TRACK_IDENTIFIER,
                start_ms,
                duration_ms,
                combined_envelope
            )
        ]

    is_two_dimensional_shape = (
        partial_or_leveled >= 2 or
        (len(cluster) >= 3 and partial_or_leveled >= 1)
    )

    if is_two_dimensional_shape:
        combined_envelope                  = numpy.max(numpy.stack([entry[1] for entry in cluster], axis = 0), axis = 0)
        global_peak                        = max(float(numpy.max(combined_envelope)), 1e-6)
        led_pairs                          = collect_matrix_led_pairs(cluster, device, row_segment_to_led, global_peak)
        resolved_segments, resolved_levels = resolve_segments_and_levels(led_pairs, device.total_matrix_leds)

        return [
            build_master_glyph_from_envelope(
                Constants.MASTER_TRACK_IDENTIFIER,
                start_ms,
                duration_ms,
                combined_envelope,
                resolved_segments,
                resolved_levels
            )
        ]

    return [entry[0] for entry in cluster]

def merge_matrix_master_glyphs(
        device:       Constants.DeviceConfig,
        percent_grid: numpy.ndarray,
        lit_mask:     numpy.ndarray
    ) -> list[dict]:

    all_entries        = collect_matrix_entries(device, percent_grid, lit_mask)
    row_segment_to_led = {
        pair: led_index
        for led_index, pair in enumerate(device.matrix_led_to_row_segment)
    }
    grouped_by_time    = group_entries_by_time_span(all_entries)
    output             = []

    for (start_ms, duration_ms), entries in grouped_by_time.items():
        clusters = cluster_items_by_curve(entries, lambda entry: entry[1])

        for cluster in clusters:
            output.extend(
                merge_matrix_cluster(
                    cluster,
                    device,
                    row_segment_to_led,
                    start_ms,
                    duration_ms
                )
            )

    return output

def author_data_to_glyphs(author_data: list[list[int]], model_name: str) -> list[dict]:
    if not author_data:
        return []

    device       = Constants.DEVICES[model_name]
    raw_grid     = numpy.array(author_data, dtype = numpy.float32)
    percent_grid = numpy.clip(raw_grid / 40.95, 0.0, 100.0)
    lit_mask     = raw_grid > 0.0

    if device.is_hybrid:
        strip_glyphs  = merge_non_matrix_master_glyphs(device, percent_grid, lit_mask)
        matrix_glyphs = merge_matrix_master_glyphs(device, percent_grid, lit_mask)

        return strip_glyphs + matrix_glyphs

    if device.is_matrix:
        return merge_matrix_master_glyphs(device, percent_grid, lit_mask)

    if device.master_track_mode is Constants.MasterTrackMode.MIRROR_ZONES:
        return merge_mirror_zones_glyphs(device, percent_grid, lit_mask)

    return merge_non_matrix_master_glyphs(device, percent_grid, lit_mask)

def resolve_ogg_frame_range(
        total_frames: int,
        start_ms:     int | None,
        end_ms:       int | None
    ) -> tuple[int, int]:

    total_audio_ms = total_frames * TIME_STEP_MS
    start_frame    = max(0, min(total_frames, round(start_ms / TIME_STEP_MS))) if (start_ms and start_ms > 0) else 0

    if end_ms is None or end_ms <= 0 or end_ms >= total_audio_ms - TIME_STEP_MS:
        return start_frame, total_frames

    end_frame = max(start_frame, min(total_frames, round(end_ms / TIME_STEP_MS)))

    return start_frame, end_frame

def clamp_glyphs_to_duration(glyph_list: list[dict], max_duration_ms: int) -> list[dict]:
    clamped_list = []

    for glyph in glyph_list:
        if glyph["start"] >= max_duration_ms:
            continue

        if glyph["start"] + glyph["duration"] > max_duration_ms:
            glyph["duration"] = max_duration_ms - glyph["start"]

        if glyph["duration"] >= 10:
            clamped_list.append(glyph)

    return clamped_list

def ogg_to_glyphs(
        path:     str,
        start_ms: int | None = None,
        end_ms:   int | None = None
    ) -> tuple[str, dict[int, dict]]:

    metadata      = get_ogg_metadata(path)
    author_base64 = metadata.get("AUTHOR")

    if not author_base64:
        raise UnknownFileFormatError(f"No AUTHOR glyph data found in: {path}")

    author_data = try_decode_author_data(author_base64)

    if author_data is None:
        raise UnknownFileFormatError(f"Invalid AUTHOR glyph data in: {path}")

    if not author_data or not author_data[0]:
        raise ZeroGlyphsError("No valid glyphs found.")

    column_count = len(author_data[0])
    model_name   = resolve_model_from_ogg_metadata(metadata, column_count)

    if not model_name:
        raise LabelsNoModelError(f"No device matches OGG column count: {column_count}")

    total_frames           = len(author_data)
    start_frame, end_frame = resolve_ogg_frame_range(total_frames, start_ms, end_ms)
    sliced_data            = author_data[start_frame:end_frame]
    glyph_list             = author_data_to_glyphs(sliced_data, model_name)

    if not glyph_list:
        raise ZeroGlyphsError("No valid glyphs found.")

    if end_ms is not None and end_ms > 0:
        max_duration_ms = max(10, int(round((end_frame - start_frame) * TIME_STEP_MS)))
        glyph_list      = clamp_glyphs_to_duration(glyph_list, max_duration_ms)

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

def shift_custom1_points(
        custom1_base64: str,
        start_ms:       int,
        end_ms:         int
    ) -> str:

    custom1_raw     = zlib.decompress(decode_base64_padded(custom1_base64))
    original_points = [point for point in custom1_raw.decode("utf-8").rstrip(",").split(",") if point]
    shifted_points  = []

    for point in original_points:
        time_string, row_string = point.split("-")
        point_ms                = int(time_string)

        if not (start_ms <= point_ms <= end_ms):
            continue

        shifted_points.append(f"{round(point_ms - start_ms)}-{row_string}")

    new_custom1_raw = (",".join(shifted_points) + ",").encode("utf-8")

    return encode_base64(zlib.compress(new_custom1_raw, zlib.Z_BEST_COMPRESSION))

def build_trim_ffmpeg_command(
        path:               str,
        target_output:      str,
        start_ms:           int,
        clip_duration_sec:  float,
        new_author_base64:  str,
        new_custom1_base64: str | None,
        fade_filters:       str | None,
        audio_codec:        str | None
    ) -> list[str]:

    command = [
        Constants.FFMPEG_PATH,
        "-y",
        "-v", "error",
        "-ss", str(start_ms / 1000.0),
        "-t", str(clip_duration_sec),
        "-i", path,
        "-vn",
        "-map_metadata", "0",
        "-metadata", f"AUTHOR={new_author_base64}",
        "-metadata:s:a:0", f"AUTHOR={new_author_base64}"
    ]

    if new_custom1_base64:
        command.extend(
            [
                "-metadata", f"CUSTOM1={new_custom1_base64}",
                "-metadata:s:a:0", f"CUSTOM1={new_custom1_base64}"
            ]
        )

    if fade_filters:
        command += ["-af", fade_filters, "-c:a", audio_codec or "libopus"]

    else:
        command += ["-c:a", "copy"]

    command.append(target_output)

    return command

def trim_glyphs_ogg(
        path:        str,
        output:      str,
        start_ms:    int,
        end_ms:      int,
        fade_in_ms:  int = 0,
        fade_out_ms: int = 0
    ) -> None:

    metadata       = get_ogg_metadata(path)
    author_base64  = metadata.get("AUTHOR")
    custom1_base64 = metadata.get("CUSTOM1")

    if not author_base64:
        raise ValueError(f"No AUTHOR glyph data found in: {path}")

    author_data       = decode_author_data(author_base64)
    start_frame       = round(start_ms / TIME_STEP_MS)
    end_frame         = round(end_ms   / TIME_STEP_MS)
    trimmed_data      = author_data[start_frame:end_frame]
    author_lines      = [f"{','.join(str(element) for element in line)}," for line in trimmed_data]
    new_author_raw    = ("\r\n".join(author_lines) + "\r\n").encode("utf-8")
    new_author_base64 = encode_base64(zlib.compress(new_author_raw, zlib.Z_BEST_COMPRESSION))

    new_custom1_base64 = (
        shift_custom1_points(custom1_base64, start_ms, end_ms)
        if custom1_base64
        else custom1_base64
    )

    clip_duration_sec         = max(0.0, (end_ms - start_ms) / 1000.0)
    fade_filters, audio_codec = build_audio_fade_filters(clip_duration_sec, fade_in_ms, fade_out_ms)

    is_inplace    = (os.path.abspath(path) == os.path.abspath(output))
    target_output = output + ".tmp.ogg" if is_inplace else output

    command = build_trim_ffmpeg_command(
        path,
        target_output,
        start_ms,
        clip_duration_sec,
        new_author_base64,
        new_custom1_base64,
        fade_filters,
        audio_codec
    )

    result = Utils.run_hidden(command)

    if result.returncode != 0:
        if is_inplace:
            remove_file_silently(target_output)

        error_message = (result.stderr or "").strip()
        raise RuntimeError(error_message or "ffmpeg trimming failed")

    if is_inplace:
        shutil.move(target_output, output)