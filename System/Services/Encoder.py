from __future__ import annotations

import os
import json
import math
import zlib
import base64
import shutil
import tempfile
import subprocess

from loguru import logger

from System.Common import (
    Utils,
    Constants
)

from System.Services import GlyphEffects

TIME_STEP_MS = 16.666  # 60 FPS

def glyphs_to_ogg(
        path_to_audio: str,
        destination:   str,
        glyphs:        dict,
        model_code:    str,
        watermark:     str = "Cassette"
    ) -> None:

    logger.info(f"--- [Encoder] Start glyphs_to_ogg ---")
    logger.info(f"Audio source: {path_to_audio}")
    logger.info(f"Destination: {destination}")
    logger.info(f"Model code: {model_code}, Watermark: {watermark}")
    logger.info(f"Total raw glyphs passed: {len(glyphs) if glyphs else 0}")

    device = Constants.DEVICES.get(model_code)
    if not device:
        logger.error(f"[Encoder] Unsupported device model: {model_code}")
        raise ValueError(f"Unsupported device model: {model_code}")

    try:
        audio_duration = get_audio_duration(path_to_audio) * 1000
        logger.debug(f"[Encoder] Audio duration parsed: {audio_duration} ms")
    except Exception as e:
        logger.exception(f"[Encoder] Failed to get audio duration from {path_to_audio}: {e}")
        raise

    author_lines   = math.ceil(float(audio_duration) / TIME_STEP_MS)
    author_data    = [[0 for _ in range(device.columns)] for _ in range(author_lines)]

    parsed_glyphs = parse_glyphs(glyphs, device)
    logger.debug(f"[Encoder] Parsed {len(parsed_glyphs)} glyphs for device columns ({device.columns})")

    author_data   = apply_glyphs_to_author(parsed_glyphs, author_data)
    custom1_data  = generate_point_list(audio_duration, watermark)[0]
    nglyph_data   = prepare_nglyph_data(device, author_data, custom1_data)

    author_base64, custom1_base64 = compress_and_encode_data(nglyph_data)
    logger.debug("[Encoder] Compression and base64 encoding completed successfully")

    metadata = prepare_metadata(device, author_base64, custom1_base64)

    run_ffmpeg(path_to_audio, destination, metadata)
    logger.info(f"--- [Encoder] Finished glyphs_to_ogg successfully ---")


def _escape_ffmetadata(value: str) -> str:
    """Экранирует спецсимволы согласно спецификации FFMETADATA1."""
    s = str(value)
    for char in ("\\", "=", ";", "#", "\n"):
        s = s.replace(char, f"\\{char}")
    return s


def run_ffmpeg(
        path_to_audio: str,
        destination:   str,
        metadata:      dict
    ) -> None:

    logger.info(f"--- [Encoder] Starting FFmpeg execution ---")
    logger.info(f"FFmpeg path: {Constants.FFMPEG_PATH}")
    
    if not os.path.exists(Constants.FFMPEG_PATH):
        logger.critical(f"[Encoder] FFmpeg binary not found at path: {Constants.FFMPEG_PATH}")
        raise FileNotFoundError(f"FFmpeg not found at {Constants.FFMPEG_PATH}")

    if not os.path.exists(path_to_audio):
        logger.critical(f"[Encoder] Input audio path does not exist: {path_to_audio}")
        raise FileNotFoundError(f"Input audio not found at {path_to_audio}")

    is_inplace  = (path_to_audio == destination)
    output_path = destination + ".tmp.ogg" if is_inplace else destination

    dest_dir = os.path.dirname(destination)
    if dest_dir and not os.path.exists(dest_dir):
        os.makedirs(dest_dir, exist_ok=True)
        logger.debug(f"[Encoder] Created destination directory: {dest_dir}")

    meta_file_path = None

    try:
        # Записываем метаданные во временный файл формата FFMETADATA1
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".txt", delete=False) as meta_file:
            meta_file_path = meta_file.name
            meta_file.write(";FFMETADATA1\n")
            for key, value in metadata.items():
                escaped_key = _escape_ffmetadata(key)
                escaped_val = _escape_ffmetadata(value)
                meta_file.write(f"{escaped_key}={escaped_val}\n")

        # Подключаем файл метаданных как вход #1 и копируем теги в контейнер и аудиопоток
        cmd = [
            Constants.FFMPEG_PATH,
            "-y",
            "-v", "info",
            "-i", path_to_audio,
            "-i", meta_file_path,
            "-map", "0:a",
            "-map_metadata", "1",
            "-map_metadata:s:a:0", "1",
            "-vn",
            "-c:a", "copy",
            output_path
        ]

        logger.debug(f"[Encoder] Running command: {' '.join(cmd)}")
        result = Utils.run_hidden(cmd)
        
        stdout_str = result.stdout if isinstance(result.stdout, str) else result.stdout.decode('utf-8', errors='ignore') if result.stdout else ""
        stderr_str = result.stderr if isinstance(result.stderr, str) else result.stderr.decode('utf-8', errors='ignore') if result.stderr else ""

        logger.info(f"[Encoder] FFmpeg finished with return code: {result.returncode}")
        if stdout_str:
            logger.debug(f"[Encoder] FFmpeg stdout:\n{stdout_str}")
        if stderr_str:
            logger.debug(f"[Encoder] FFmpeg stderr:\n{stderr_str}")

        if result.returncode != 0:
            error_output = stderr_str or stdout_str or "Unknown error"
            logger.error(f"[Encoder] FFmpeg process failed! Exit code: {result.returncode}. Error: {error_output}")
            raise RuntimeError(f"FFmpeg export failed (code {result.returncode}): {error_output}")

    except Exception as e:
        logger.exception(f"[Encoder] Exception caught during run_ffmpeg: {e}")
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except Exception:
                pass
        raise
    finally:
        # Обязательно удаляем временный файл метаданных
        if meta_file_path and os.path.exists(meta_file_path):
            try:
                os.remove(meta_file_path)
            except Exception:
                pass

    if is_inplace:
        shutil.move(output_path, destination)
        logger.debug(f"[Encoder] Moved inplace file from {output_path} to {destination}")

    if os.path.exists(destination):
        logger.success(f"[Encoder] Output file successfully verified on disk: {destination} (Size: {os.path.getsize(destination)} bytes)")
    else:
        logger.error(f"[Encoder] CRITICAL: FFmpeg reported success, but output file does not exist at {destination}!")

def convert_to_glyphs(
        path:     str,
        start_ms: int,
        end_ms:   int
    ) -> tuple[str | None, dict[int, dict] | None]:

    with open(path, "r", encoding = "utf-8") as f:
        file = f.read()

    if "\t" in file:
        return labels_to_glyphs(file, start_ms, end_ms)

    try:
        file = json.loads(file)
    
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise UnknownFileFormatError(f"File is neither a valid Labels file nor a JSON.")

    if is_bngc_file(file):
        return bngc_to_glyphs(file, start_ms, end_ms)

    logger.error(f"{path}: Unknown format")

    raise UnknownFileFormatError(f"Unknown file format for: {path}")

def get_audio_duration(path_to_audio: str) -> float:
    ffprobe_path = Constants.FFPROBE_PATH
    
    cmd = [
        ffprobe_path,
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path_to_audio
    ]
    
    result = Utils.run_hidden(cmd)
    return float(result.stdout.strip())

def get_ogg_metadata(path: str) -> dict:
    ffprobe_path = Constants.FFPROBE_PATH

    cmd = [
        ffprobe_path,
        "-v", "error",
        "-show_entries", "format_tags:stream_tags",
        "-of", "json",
        path
    ]

    result = Utils.run_hidden(cmd)
    if result.returncode != 0:
        return {}

    try:
        data = json.loads(result.stdout)
    
    except Exception:
        return {}

    tags = {}

    for stream in data.get("streams", []):
        for k, v in stream.get("tags", {}).items():
            tags[k.upper()] = v

    for k, v in data.get("format", {}).get("tags", {}).items():
        tags[k.upper()] = v

    return tags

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

def parse_glyphs(glyphs: dict, device: Constants.DeviceConfig) -> list[dict]:
    parsed = []

    for glyph in glyphs:
        start         = round(glyph["start"])
        duration      = round(glyph["duration"])
        rounded_start = get_nearest_divisable_by(start, TIME_STEP_MS)
        rounded_end   = get_nearest_divisable_by(start + duration, TIME_STEP_MS)

        if rounded_end <= rounded_start:
            rounded_end = rounded_start + TIME_STEP_MS

        track_id       = glyph["track"]
        segments       = glyph.get("segments")
        segment_levels = glyph.get("segment_levels")
        indices        = device.get_display_array_indexes(track_id, segments)

        item: dict = {
            "rastered_start": rounded_start,
            "rastered_end":   rounded_end,
            "array_indexes":  indices,
        }

        if segment_levels is not None and segments is not None and len(segment_levels) == len(indices):
            item["segment_levels"] = segment_levels

        if "keyframes" in glyph:
            item["keyframes"] = glyph["keyframes"]
            item["easing"]    = glyph["easing"]

        else:
            item["brightness"] = glyph["brightness"]

        parsed.append(item)

    return parsed

def get_nearest_divisable_by(number: float, divisor: float) -> float:
    return round(number / divisor) * divisor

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

            else:
                light_level = max(0, min(4095, round((brightness_percent / 100.0) * 4095.0)))

                for led_index in glyph["array_indexes"]:
                    author_data[row_index][led_index] = max(author_data[row_index][led_index], light_level)

    return author_data

def get_glyph_brightness(
        parsed_glyph: dict,
        step_index:   int,
        total_steps:  int
    ) -> float:

    if "keyframes" not in parsed_glyph:
        return parsed_glyph["brightness"]

    keyframes   = parsed_glyph["keyframes"]
    easing_func = Constants.VISUAL_EASINGS[parsed_glyph["easing"]]
    progress    = step_index / (total_steps - 1) if total_steps > 1 else 1.0

    if progress <= keyframes[0][0]:
        return keyframes[0][1]

    if progress >= keyframes[-1][0]:
        return keyframes[-1][1]

    for keyframe_index in range(len(keyframes) - 1):
        (time_1, brightness_1), (time_2, brightness_2) = keyframes[keyframe_index], keyframes[keyframe_index + 1]

        if not (time_1 <= progress <= time_2):
            continue

        duration = time_2 - time_1
        local_t  = (progress - time_1) / duration if duration > 0 else 1.0

        return brightness_1 + (brightness_2 - brightness_1) * easing_func(local_t)

    return 100.0

def generate_point_list(
        duration_ms: float,
        text:        str,
        view_width:  int = 24
    ) -> tuple[list[str], list[list[int]]]:

    matrix           = get_text_matrix(text, view_width)
    actual_width     = len(matrix[0])
    ms_per_column    = duration_ms / (actual_width - 1) if actual_width > 1 else 0
    points_list      = []

    for column in range(actual_width):
        start_ms = int(column * ms_per_column)

        for row in range(5):
            if matrix[row][column] == 1:
                points_list.append(f"{start_ms}-{row}")

    return points_list, matrix

def get_text_matrix(text: str, min_width: int = 24) -> list[list[int]]:
    font          = Constants.DOT_FONT
    matrix_height = 5
    raw_matrix    = [[] for _ in range(matrix_height)]

    for char in text:
        char_data = font.get(char) or font.get(char.upper(), font[" "])

        for row_index in range(matrix_height):
            raw_matrix[row_index].extend(char_data[row_index])
            raw_matrix[row_index].append(0)

    current_width = len(raw_matrix[0])
    final_width   = max(current_width, min_width)
    pad_left      = (final_width - current_width) // 2
    pad_right     = final_width - current_width - pad_left

    return [
        [0] * pad_left + raw_matrix[row] + [0] * pad_right
        for row in range(matrix_height)
    ]

def prepare_nglyph_data(
        device:       Constants.DeviceConfig,
        author_data:  list[list[int]],
        custom1_data: list[str]
    ) -> dict:

    return {
        "VERSION":     1,
        "PHONE_MODEL": device.code_name,
        "AUTHOR":      [f"{','.join(str(e) for e in line)}," for line in author_data],
        "CUSTOM1":     custom1_data,
    }

def compress_and_encode_data(nglyph_data: dict) -> tuple[str, str]:
    author_raw  = ("\r\n".join(nglyph_data["AUTHOR"]) + "\r\n").encode("utf-8")
    custom1_raw = (",".join(nglyph_data["CUSTOM1"])   + ",").encode("utf-8")

    author_compressed  = zlib.compress(author_raw,  zlib.Z_BEST_COMPRESSION)
    custom1_compressed = zlib.compress(custom1_raw, zlib.Z_BEST_COMPRESSION)

    return encode_base64(author_compressed), encode_base64(custom1_compressed)

def encode_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("utf-8").removesuffix("==").removesuffix("=")

def decode_base64_padded(data: str) -> bytes:
    remainder = len(data) % 4

    if remainder:
        data += "=" * (4 - remainder)

    return base64.b64decode(data)

def decode_author_data(author_b64: str) -> list[list[int]]:
    author_raw   = zlib.decompress(decode_base64_padded(author_b64))
    author_lines = author_raw.decode("utf-8").splitlines()
    author_data  = [
        [int(v) for v in line.rstrip(",").split(",") if v]
        for line in author_lines
        if line.strip()
    ]

    return author_data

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
        "CUSTOM2":  device.custom_two_string,
    }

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

    return is_increasing(values[: peak_index + 1]) and is_decreasing(values[peak_index:])

def detect_easing(data: list[int]) -> str:
    if len(data) < 3:
        return "linear"

    deltas = [current - previous for previous, current in zip(data, data[1:])]
    deltas = [delta for delta in deltas if delta != 0]

    if not deltas:
        return "linear"

    abs_deltas = [abs(delta) for delta in deltas]
    increasing = is_increasing(abs_deltas)
    decreasing = is_decreasing(abs_deltas)

    if increasing and not decreasing:
        return "ease_in"

    if decreasing and not increasing:
        return "ease_out"

    if len(abs_deltas) > 2 and is_peak_shape(abs_deltas):
        return "ease_in_out"

    return "linear"

def resolve_fade_info(effect_data: list[int]) -> tuple[str | None, str, bool]:
    if len(effect_data) <= 1:
        return None, "linear", False

    if len(set(effect_data)) == 1:
        return None, "linear", False

    if is_increasing(effect_data):
        return "fade_in", detect_easing(effect_data), False

    if is_decreasing(effect_data):
        return "fade_out", detect_easing(effect_data), False

    if not is_peak_shape(effect_data):
        return None, "linear", True

    peak_index  = effect_data.index(max(effect_data))
    easing_type = "smooth" if effect_data[peak_index] == effect_data[peak_index - 1] else "sharp"

    return "fade_in_out", easing_type, False

def build_audio_fade_filters(
        duration_s:   float,
        fade_in_ms:   float = 120.0,
        fade_out_ms:  float = 120.0
    ) -> tuple[str | None, str | None]:

    if duration_s <= 0:
        return None, None

    fade_in_s  = min(max(0.0, fade_in_ms  / 1000.0), duration_s)
    fade_out_s = min(max(0.0, fade_out_ms / 1000.0), duration_s)

    filters = []

    if fade_in_s > 0:
        filters.append(f"afade=t=in:st=0:d={fade_in_s}")

    if fade_out_s > 0:
        fade_out_start = max(0.0, duration_s - fade_out_s)
        filters.append(f"afade=t=out:st={fade_out_start}:d={fade_out_s}")

    return ",".join(filters) if filters else None, ("libopus" if filters else None)

def finalize_glyphs(grouped_dict: dict, config: object) -> dict:
    if not grouped_dict:
        raise ZeroGlyphsError("No valid glyphs found.")

    segments_map = config.segments_map

    for glyph in grouped_dict.values():
        if "segments" not in glyph:
            continue

        maximum_segments = segments_map.get(glyph["track"], 0)

        if len(glyph["segments"]) == maximum_segments and maximum_segments > 0:
            del glyph["segments"]

        else:
            glyph["segments"].sort()

    sorted_list = sorted(grouped_dict.values(), key = lambda x: x["start"])

    return {index: glyph for index, glyph in enumerate(sorted_list)}

def bngc_to_glyphs(
        json_data:   dict[str, list[dict[str, object]]],
        start_ms:    int | None = None,
        end_ms:      int | None = None
    ) -> tuple[str, dict[int, dict[str, object]]]:

    total_tracks = len(json_data)

    target_config = None
    model_name = "UNKNOWN"

    for name, config in Constants.DEVICES.items():
        if config.total_tracks_with_segments == total_tracks:
            target_config = config
            model_name = name
            break

    if not target_config:
        for name, config in Constants.DEVICES.items():
            if config.base_tracks == total_tracks:
                target_config = config
                model_name = name
                break

    if not target_config:
        for name, config in Constants.DEVICES.items():
            if total_tracks in config.legacy_tracks:
                target_config = config
                model_name = name
                break

    if not target_config:
        raise LabelsNoModelError(f"No device matches track count: {total_tracks}")

    flat_track_map: list[tuple[str, int | None]] = []

    if total_tracks == target_config.total_tracks_with_segments:
        for track_num in range(1, target_config.base_tracks + 1):
            track_str = str(track_num)

            if track_str in target_config.segments_map:
                for seg_idx in range(target_config.segments_map[track_str]):
                    flat_track_map.append((track_str, seg_idx))

            else:
                flat_track_map.append((track_str, None))

    elif total_tracks == target_config.base_tracks:
        for track_num in range(1, target_config.base_tracks + 1):
            flat_track_map.append((str(track_num), None))

    grouped_glyphs = {}

    for track_index_str, glyph_list in json_data.items():
        try:
            track_idx = int(track_index_str)

        except ValueError:
            continue

        if flat_track_map and 0 <= track_idx < len(flat_track_map):
            target_tracks = [flat_track_map[track_idx]]

        else:
            track_id_in = str(track_idx + 1)
            target_tracks = target_config.resolve_tracks(track_id_in, total_tracks)

        for item in glyph_list:
            start_ms_item = int(round(item["startTimeMilis"]))
            duration_ms   = int(round(item["durationMilis"]))
            brightness    = int(round(item["startingBrightness"] / 40.95))

            if not is_glyph_within_time_range(start_ms_item, duration_ms, start_ms, end_ms):
                continue

            shifted_start_ms = start_ms_item - start_ms if start_ms and start_ms > 0 else start_ms_item

            fade_type, easing_type, is_complex = resolve_fade_info(item.get("effectData", []))

            for track_id, segment_index in target_tracks:
                time_key = (shifted_start_ms // 10, duration_ms // 10, track_id, brightness, fade_type)

                if time_key in grouped_glyphs:
                    existing = grouped_glyphs[time_key]

                    if segment_index is not None and segment_index not in existing.get("segments", []):
                        existing.setdefault("segments", []).append(segment_index)

                    continue

                new_glyph = {
                    "start":      shifted_start_ms,
                    "duration":   duration_ms,
                    "track":      track_id,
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

    return model_name, finalize_glyphs(grouped_glyphs, target_config)

def labels_to_glyphs(
        data:     str,
        start_ms: int | None = None,
        end_ms:   int | None = None
    ) -> tuple[str, dict[int, dict]]:

    model_name = next(
        (
            line.split("PHONE_MODEL=")[-1].strip()
            for line in data.splitlines() if "PHONE_MODEL=" in line
        ), None
    )

    config = Constants.DEVICES.get(model_name)

    if not config:
        raise LabelsNoModelError(f"Unknown model: {model_name}")

    raw_lines = [
        line.strip() for line in data.splitlines()
        if line.strip() and not any(x in line for x in ["PHONE_MODEL", "LABEL_VERSION", "END"])
    ]

    unique_tracks_in_file = len(
        {
            line.split("\t")[2].split("-")[0].split(".")[0]
            for line in raw_lines if "\t" in line
        }
    )

    legacy_track_map = config.legacy_tracks.get(unique_tracks_in_file, {})
    segments_map     = config.segments_map
    grouped_glyphs   = {}

    for line in raw_lines:
        parts_tab = line.split("\t")

        if len(parts_tab) < 3:
            continue

        try:
            start_ms_item = int(float(parts_tab[0]) * 1000)
            duration_ms   = int(float(parts_tab[1]) * 1000) - start_ms_item

            label_parts = parts_tab[2].strip().split("-")
            track_part  = label_parts[0]
            brightness  = int(label_parts[1])
            end_bright  = int(label_parts[2]) if len(label_parts) >= 3 else None

            track_id_in    = track_part.split(".")[0]
            manual_segment = int(track_part.split(".")[1]) - 1 if "." in track_part else None

            if not is_glyph_within_time_range(start_ms_item, duration_ms, start_ms, end_ms):
                continue

            shifted_start_ms = start_ms_item - start_ms if start_ms and start_ms > 0 else start_ms_item

            legacy_mapping = legacy_track_map.get(track_id_in)

            if legacy_mapping and manual_segment is not None:
                resolved_single = legacy_mapping[0] if len(legacy_mapping) == 1 else None

                if resolved_single and segments_map.get(resolved_single, 1) > 1:
                    target_tracks = [(resolved_single, manual_segment)]

                else:
                    if manual_segment >= len(legacy_mapping):
                        continue

                    target_tracks = [(legacy_mapping[manual_segment], None)]

            else:
                target_tracks = config.resolve_tracks(track_id_in, unique_tracks_in_file)

            for track_id, automatic_segment in target_tracks:
                time_key = (shifted_start_ms // 10, duration_ms // 10, track_id, brightness, end_bright)

                if time_key in grouped_glyphs:
                    existing = grouped_glyphs[time_key]

                    if automatic_segment is not None and automatic_segment not in existing.get("segments", []):
                        existing.setdefault("segments", []).append(automatic_segment)

                    continue

                glyph = {
                    "start":      shifted_start_ms,
                    "duration":   duration_ms,
                    "track":      track_id,
                    "brightness": brightness
                }

                if end_bright:
                    glyph = GlyphEffects.apply_visual_effect(
                        glyph,
                        "Fade",
                        {
                            "keyframes": [(0, brightness), (1, end_bright)],
                            "easing":    "linear"
                        }
                    )

                final_segment = automatic_segment

                if final_segment is None and manual_segment is not None and segments_map.get(str(track_id), 1) > 1:
                    final_segment = manual_segment

                if final_segment is not None:
                    glyph["segments"] = [final_segment]

                grouped_glyphs[time_key] = glyph

        except Exception:
            continue

    return model_name, finalize_glyphs(grouped_glyphs, config)

def trim_glyphs_ogg(
        path:         str,
        output:       str,
        start_ms:     int,
        end_ms:       int,
        fade_in_ms:   int = 0,
        fade_out_ms:  int = 0
    ) -> None:

    metadata = get_ogg_metadata(path)

    author_b64  = metadata.get("AUTHOR")
    custom1_b64 = metadata.get("CUSTOM1")

    if not author_b64:
        raise ValueError(f"No AUTHOR glyph data found in: {path}")

    author_data  = decode_author_data(author_b64)

    start_frame  = round(start_ms / TIME_STEP_MS)
    end_frame    = round(end_ms   / TIME_STEP_MS)
    trimmed_data = author_data[start_frame:end_frame]

    author_lines_new = [f"{','.join(str(e) for e in line)}," for line in trimmed_data]
    author_raw_new   = ("\r\n".join(author_lines_new) + "\r\n").encode("utf-8")
    author_b64_new   = encode_base64(zlib.compress(author_raw_new, zlib.Z_BEST_COMPRESSION))

    custom1_b64_new = custom1_b64

    if custom1_b64:
        custom1_raw     = zlib.decompress(decode_base64_padded(custom1_b64))
        original_points = [p for p in custom1_raw.decode("utf-8").rstrip(",").split(",") if p]
        shifted_points  = []

        for point in original_points:
            time_str, row_str = point.split("-")
            point_ms          = int(time_str)

            if not (start_ms <= point_ms <= end_ms):
                continue

            shifted_points.append(f"{round(point_ms - start_ms)}-{row_str}")

        custom1_raw_new = (",".join(shifted_points) + ",").encode("utf-8")
        custom1_b64_new = encode_base64(zlib.compress(custom1_raw_new, zlib.Z_BEST_COMPRESSION))

    clip_duration_s = max(0.0, (end_ms - start_ms) / 1000.0)
    
    fade_filters, audio_codec = build_audio_fade_filters(
        clip_duration_s,
        fade_in_ms,
        fade_out_ms
    )

    is_inplace = (os.path.abspath(path) == os.path.abspath(output))
    target_output = output + ".tmp.ogg" if is_inplace else output

    cmd = [
        Constants.FFMPEG_PATH,
        "-y",
        "-v", "error",
        "-ss", str(start_ms / 1000.0),
        "-t", str(clip_duration_s),
        "-i", path,
        "-vn",
        "-map_metadata", "0"
    ]

    cmd.extend([
        "-metadata", f"AUTHOR={author_b64_new}",
        "-metadata:s:a:0", f"AUTHOR={author_b64_new}"
    ])

    if custom1_b64_new:
        cmd.extend([
            "-metadata", f"CUSTOM1={custom1_b64_new}",
            "-metadata:s:a:0", f"CUSTOM1={custom1_b64_new}"
        ])

    if fade_filters:
        cmd += ["-af", fade_filters, "-c:a", audio_codec or "libopus"]

    else:
        cmd += ["-c:a", "copy"]

    cmd.append(target_output)

    result = Utils.run_hidden(cmd)

    if result.returncode != 0:
        if is_inplace and os.path.exists(target_output):
            os.remove(target_output)

        error_msg = (result.stderr or "").strip()
        raise RuntimeError(error_msg or "ffmpeg trimming failed")

    if is_inplace:
        shutil.move(target_output, output)

class LabelsNoModelError(Exception):
    pass

class ZeroGlyphsError(Exception):
    pass

class UnknownFileFormatError(Exception):
    pass