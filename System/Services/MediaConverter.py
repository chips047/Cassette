from __future__ import annotations

import os
import json
import math
import zlib
import numpy
import base64
import platform
import tempfile
import threading
import subprocess

from collections import OrderedDict

from PyQt6.QtGui import (
    QImage,
    QPainter
)

from PyQt6.QtCore import (
    Qt,
    QRectF,
    QThread,
    pyqtSignal
)

from loguru import logger

from System.Common import Constants

IMAGE_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".gif"
)

VIDEO_EXTENSIONS = (
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".webm",
    ".m4v"
)

DEFAULT_VIDEO_FPS      = 12
MAX_CACHED_VIDEOS      = 100
MAX_CACHED_VIDEO_BYTES = 128 * 1024 * 1024
MAX_VIDEO_FRAMES       = 50000

DECODED_VIDEO_CACHE       = OrderedDict()
DECODED_VIDEO_CACHE_BYTES = 0
DECODED_VIDEO_CACHE_LOCK  = threading.RLock()

# File Detection

def is_image_file(file_path: str) -> bool:
    return file_path.lower().endswith(IMAGE_EXTENSIONS)

def is_video_file(file_path: str) -> bool:
    return file_path.lower().endswith(VIDEO_EXTENSIONS)

# Luminance and Contrast Calculations

def compute_otsu_balance_percent(normalized_values: numpy.ndarray) -> int:
    if normalized_values.size == 0:
        return 50

    histogram, _ = numpy.histogram(normalized_values, bins = 100, range = (0.0, 1.0))

    return compute_otsu_balance_percent_from_histogram(histogram)

def compute_otsu_balance_percent_from_histogram(histogram: numpy.ndarray) -> int:
    total_pixels = float(numpy.sum(histogram))

    if total_pixels <= 0.0:
        return 50

    bin_centers = numpy.arange(100, dtype = numpy.float32)
    total_sum   = float(numpy.sum(bin_centers * histogram))

    background_weight = 0.0
    background_sum    = 0.0
    best_variance     = -1.0
    best_threshold    = 50

    for bin_index in range(100):
        background_weight += float(histogram[bin_index])

        if background_weight <= 0.0:
            continue

        foreground_weight = total_pixels - background_weight

        if foreground_weight <= 0.0:
            break

        background_sum  += float(bin_index * histogram[bin_index])
        background_mean  = background_sum / background_weight
        foreground_mean  = (total_sum - background_sum) / foreground_weight
        variance         = background_weight * foreground_weight * ((background_mean - foreground_mean) ** 2)

        if variance > best_variance:
            best_variance  = variance
            best_threshold = bin_index

    return max(10, min(90, best_threshold))

def build_balance_lookup_table(balance_percent: int) -> numpy.ndarray:
    if balance_percent <= 0:
        return numpy.ones(256, dtype = numpy.float32)

    if balance_percent >= 100:
        return numpy.zeros(256, dtype = numpy.float32)

    balance_ratio = float(balance_percent) / 100.0
    cutoff        = max(0.0, (balance_ratio - 0.35) * 1.15)
    gamma         = 2.0 ** ((balance_ratio - 0.5) * 2.4)

    if cutoff >= 0.999:
        return numpy.zeros(256, dtype = numpy.float32)

    raw_values = numpy.arange(256, dtype = numpy.float32) / 255.0
    scaled     = numpy.clip((raw_values - cutoff) / (1.0 - cutoff), 0.0, 1.0)
    adjusted   = numpy.round(numpy.power(scaled, gamma), 2)

    adjusted[raw_values <= cutoff] = 0.0
    adjusted[adjusted < 0.04]      = 0.0

    return adjusted.astype(numpy.float32)

def apply_bw_balance(normalized_values: numpy.ndarray, balance_percent: int) -> list[float]:
    if balance_percent <= 0:
        return [1.0] * len(normalized_values)

    if balance_percent >= 100:
        return [0.0] * len(normalized_values)

    balance_ratio = float(balance_percent) / 100.0
    cutoff        = max(0.0, (balance_ratio - 0.35) * 1.15)
    gamma         = 2.0 ** ((balance_ratio - 0.5) * 2.4)

    if cutoff >= 0.999:
        return [0.0] * len(normalized_values)

    scaled   = numpy.clip((normalized_values - cutoff) / (1.0 - cutoff), 0.0, 1.0)
    adjusted = numpy.round(numpy.power(scaled, gamma), 2)

    adjusted[normalized_values <= cutoff] = 0.0
    adjusted[adjusted < 0.04]             = 0.0

    return adjusted.tolist()

def levels_to_segments(levels: list[float]) -> tuple[list[int] | None, list[float] | None]:
    rounded       = [round(max(0.0, min(1.0, float(value))), 3) for value in levels]
    turned_on     = [index for index, level in enumerate(rounded) if level > 0.0]
    turned_levels = [rounded[index] for index in turned_on]

    if not turned_on:
        return [], []

    all_turned_on = len(turned_on) == len(rounded) and all(level >= 0.999 for level in turned_levels)

    if all_turned_on:
        return None, None

    all_binary = all(level in (0.0, 1.0) for level in turned_levels)

    if all_binary:
        return turned_on, None

    return turned_on, turned_levels

# Matrix Patch Geometry

def build_matrix_patch_bounds(device: object, sample_side: int) -> list[tuple[int, int, int, int]]:
    matrix_side = len(device.matrix_rows) if device.matrix_rows else 25
    radius_px   = max(1, sample_side // (matrix_side * 2))
    bounds      = []

    for normalized_x, normalized_y in device.matrix_led_coordinates:
        center_x = int(round(((normalized_x + 1.0) * 0.5) * (sample_side - 1)))
        center_y = int(round(((normalized_y + 1.0) * 0.5) * (sample_side - 1)))

        min_x = max(0, center_x - radius_px)
        max_x = min(sample_side, center_x + radius_px + 1)
        min_y = max(0, center_y - radius_px)
        max_y = min(sample_side, center_y + radius_px + 1)

        bounds.append((min_y, max_y, min_x, max_x))

    return bounds

# Image Conversion

def pixelate_image_to_luminances(
        image:     QImage,
        device:    object,
        crop_rect: QRectF | None = None
    ) -> numpy.ndarray:

    matrix_side = len(device.matrix_rows) if device.matrix_rows else 25
    sample_side = matrix_side * 4

    if crop_rect is not None and crop_rect.isValid():
        aligned_rect = crop_rect.toAlignedRect().intersected(image.rect())

        if aligned_rect.isEmpty():
            return numpy.empty(0, dtype = numpy.float32)

        cropped_image = image.copy(aligned_rect)
        
        scaled_fitted = cropped_image.scaled(
            sample_side,
            sample_side,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        ).convertToFormat(QImage.Format.Format_RGBA8888)

        scaled_image = QImage(sample_side, sample_side, QImage.Format.Format_RGBA8888)
        scaled_image.fill(Qt.GlobalColor.transparent)

        draw_x = (sample_side - scaled_fitted.width()) // 2
        draw_y = (sample_side - scaled_fitted.height()) // 2

        painter = QPainter(scaled_image)
        painter.drawImage(draw_x, draw_y, scaled_fitted)
        painter.end()

    else:
        square_side = min(image.width(), image.height())

        if square_side <= 0:
            return numpy.empty(0, dtype = numpy.float32)

        crop_x       = (image.width() - square_side) // 2
        crop_y       = (image.height() - square_side) // 2
        square_image = image.copy(
            crop_x,
            crop_y,
            square_side,
            square_side
        )

        scaled_image = square_image.scaled(
            sample_side,
            sample_side,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        ).convertToFormat(QImage.Format.Format_RGBA8888)

    pointer = scaled_image.constBits()
    pointer.setsize(scaled_image.sizeInBytes())

    raw_array = numpy.frombuffer(bytes(pointer), dtype = numpy.uint8).reshape(
        (
            sample_side, sample_side,
            4
        )
    ).astype(numpy.float32)

    alpha_channel  = raw_array[:, :, 3] / 255.0
    
    luminance_grid = (
        0.299 * raw_array[:, :, 0] +
        0.587 * raw_array[:, :, 1] +
        0.114 * raw_array[:, :, 2]
    ) * alpha_channel

    patch_bounds   = build_matrix_patch_bounds(device, sample_side)
    
    sampled_values = [
        float(numpy.mean(luminance_grid[min_y:max_y, min_x:max_x]))
        for min_y, max_y, min_x, max_x in patch_bounds
    ]

    sampled_array = numpy.array(sampled_values, dtype = numpy.float32)
    min_luminance = float(numpy.min(sampled_array))
    max_luminance = float(numpy.max(sampled_array))

    if (max_luminance - min_luminance) > 1e-3:
        return (sampled_array - min_luminance) / (max_luminance - min_luminance)

    return sampled_array / 255.0

# Video Conversion

def build_hidden_subprocess_options() -> dict[str, object]:
    options = {
        "capture_output": True,
        "text":           False,
        "shell":          False
    }

    if platform.system() == "Windows":
        startup_info             = subprocess.STARTUPINFO()
        startup_info.dwFlags    |= subprocess.STARTF_USESHOWWINDOW
        startup_info.wShowWindow = subprocess.SW_HIDE

        options["creationflags"] = subprocess.CREATE_NO_WINDOW
        options["startupinfo"]   = startup_info

    return options

def probe_video_info(video_path: str) -> tuple[int, int, int]:
    if not os.path.exists(video_path):
        return 0, 0, 0

    command = [
        Constants.FFPROBE_PATH,
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,duration:format=duration",
        "-of", "json",
        video_path
    ]

    result = subprocess.run(command, **build_hidden_subprocess_options())

    if result.returncode != 0:
        return 0, 0, 0

    try:
        payload  = json.loads(result.stdout.decode("utf-8", errors = "ignore"))
        streams  = payload.get("streams", [])
        duration = None
        width    = 0
        height   = 0

        if streams:
            stream = streams[0]
            width  = int(stream.get("width", 0) or 0)
            height = int(stream.get("height", 0) or 0)

            if "duration" in stream:
                duration = float(stream["duration"])

        if duration is None and "duration" in payload.get("format", {}):
            duration = float(payload["format"]["duration"])

        duration_ms = int(round(duration * 1000.0)) if (duration is not None and duration > 0.0) else 0

        return duration_ms, width, height

    except Exception:
        return 0, 0, 0

def probe_video_duration_ms(video_path: str) -> int:
    duration_ms, _, _ = probe_video_info(video_path)

    return duration_ms

def convert_video_to_matrix_data(
        video_path:      str,
        device:          object,
        fps:             float      = DEFAULT_VIDEO_FPS,
        max_duration_ms: int | None = None,
        output_path:     str | None = None
    ) -> dict:

    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    source_duration_ms, source_width, source_height = probe_video_info(video_path)
    effective_fps = float(fps)

    if source_duration_ms > 0:
        effective_fps = min(effective_fps, MAX_VIDEO_FRAMES / (source_duration_ms / 1000.0))

    effective_fps = max(0.1, effective_fps)

    matrix_side = len(device.matrix_rows) if device.matrix_rows else 25
    sample_side = matrix_side * 3

    if source_width > 0 and source_height > 0:
        if source_width >= source_height:
            scaled_height = sample_side
            scaled_width  = max(sample_side, int(round(sample_side * (source_width / float(source_height)))))

        else:
            scaled_width  = sample_side
            scaled_height = max(sample_side, int(round(sample_side * (source_height / float(source_width)))))

    else:
        scaled_width  = sample_side
        scaled_height = sample_side

    filter_graph = f"scale={scaled_width}:{scaled_height}:flags=area,fps={effective_fps:g}"

    command = [
        Constants.FFMPEG_PATH,
        "-y",
        "-v", "error",
        "-i", video_path
    ]

    if max_duration_ms is not None and max_duration_ms > 0:
        command.extend(["-t", f"{max_duration_ms / 1000.0:.3f}"])

    command.extend(
        [
            "-an",
            "-vf", filter_graph,
            "-frames:v", str(MAX_VIDEO_FRAMES),
            "-f", "rawvideo",
            "-pix_fmt", "gray",
            "pipe:1"
        ]
    )

    frame_byte_size     = scaled_width * scaled_height
    patch_bounds        = build_matrix_patch_bounds(device, sample_side)
    crop_x              = (scaled_width - sample_side) // 2
    crop_y              = (scaled_height - sample_side) // 2
    compressor          = zlib.compressobj(level = 6)
    encoded_data        = bytearray()
    luminance_histogram = numpy.zeros(100, dtype = numpy.int64)
    temporary_path      = f"{output_path}.tmp" if output_path else None
    frame_count         = 0

    error_file      = tempfile.TemporaryFile()
    process_options = build_hidden_subprocess_options()
    process_options.pop("capture_output", None)
    process_options.pop("text", None)
    process_options.update({"stdout": subprocess.PIPE, "stderr": error_file})
    process = subprocess.Popen(command, **process_options)

    def read_frame(stream: object, frame_size: int) -> bytes:
        chunks = bytearray()

        while len(chunks) < frame_size:
            chunk = stream.read(frame_size - len(chunks))

            if not chunk:
                break

            chunks.extend(chunk)

        return bytes(chunks)

    try:
        output_handle = open(temporary_path, "wb") if temporary_path else None

        try:
            if process.stdout is None:
                raise RuntimeError("FFmpeg did not provide a video stream.")

            while frame_bytes := read_frame(process.stdout, frame_byte_size):
                if QThread.currentThread().isInterruptionRequested():
                    raise RuntimeError("Video conversion was cancelled.")

                if len(frame_bytes) != frame_byte_size:
                    break

                frame_grid = numpy.frombuffer(frame_bytes, dtype = numpy.uint8).reshape(
                    (scaled_height, scaled_width)
                )
                frame_grid = frame_grid[crop_y : crop_y + sample_side, crop_x : crop_x + sample_side]
                sampled_leds = numpy.clip(
                    numpy.round(
                        [
                            numpy.mean(frame_grid[min_y:max_y, min_x:max_x])
                            for min_y, max_y, min_x, max_x in patch_bounds
                        ]
                    ),
                    0.0,
                    255.0
                ).astype(numpy.uint8)
                histogram_indices = numpy.clip(
                    numpy.rint(sampled_leds.astype(numpy.float32) * (99.0 / 255.0)),
                    0,
                    99
                ).astype(numpy.intp)
                luminance_histogram += numpy.bincount(histogram_indices, minlength = 100)

                encoded_chunk = compressor.compress(sampled_leds.tobytes())

                if output_handle:
                    output_handle.write(encoded_chunk)

                else:
                    encoded_data.extend(encoded_chunk)

                frame_count += 1

        finally:
            if output_handle:
                output_handle.write(compressor.flush())
                output_handle.close()

        return_code = process.wait()
        error_file.seek(0)
        error_text = error_file.read().decode("utf-8", errors = "ignore").strip()
        error_file.close()

        if return_code != 0:
            raise RuntimeError(error_text or "FFmpeg video decoding failed.")

        if frame_count <= 0:
            raise ValueError("Video contains no decodable frames.")

        if temporary_path and output_path:
            os.replace(temporary_path, output_path)

        default_contrast = compute_otsu_balance_percent_from_histogram(luminance_histogram)
        duration_ms      = max(10, int(round((frame_count / effective_fps) * 1000.0)))

        result = {
            "fps":         effective_fps,
            "contrast":    default_contrast,
            "start_ms":    0,
            "end_ms":      duration_ms,
            "frame_count": frame_count,
            "led_count":   device.total_matrix_leds,
            "duration_ms": duration_ms
        }

        if output_path:
            result["frames_file"] = os.path.basename(output_path)

        else:
            encoded_data.extend(compressor.flush())
            result["frames_blob"] = base64.b64encode(encoded_data).decode("ascii")

        return result

    except Exception:
        if process.poll() is None:
            process.kill()
            process.wait()

        error_file.close()

        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)

        raise

def decode_video_frames(
        frames_blob: str               = "",
        frame_count: int               = 0,
        led_count:   int               = 0,
        frames_path: str | None        = None
    ) -> numpy.ndarray:

    if (not frames_blob and not frames_path) or frame_count <= 0 or led_count <= 0:
        return numpy.empty((0, max(0, led_count)), dtype = numpy.uint8)

    if frames_path and not os.path.isfile(frames_path):
        logger.error(f"Video frames asset file does not exist on disk: {frames_path}")

        if not frames_blob:
            return numpy.empty((0, max(0, led_count)), dtype = numpy.uint8)

        frames_path = None

    if frames_path:
        cache_key = f"{frames_path}:{os.path.getmtime(frames_path)}:{frame_count}:{led_count}"

    else:
        cache_key = f"{frame_count}:{led_count}:{len(frames_blob)}:{frames_blob[:24]}:{frames_blob[-24:]}"

    with DECODED_VIDEO_CACHE_LOCK:
        if cache_key in DECODED_VIDEO_CACHE:
            DECODED_VIDEO_CACHE.move_to_end(cache_key)

            return DECODED_VIDEO_CACHE[cache_key]

    raw_bytes = None

    if frames_path:
        try:
            with open(frames_path, "rb") as file_handle:
                raw_bytes = zlib.decompress(file_handle.read())

        except (OSError, zlib.error) as read_error:
            logger.error(f"Failed to read and decompress video frames from {frames_path}: {read_error}")

            if not frames_blob:
                return numpy.empty((0, max(0, led_count)), dtype = numpy.uint8)

    if raw_bytes is None and frames_blob:
        try:
            raw_compressed = base64.b64decode(frames_blob.encode("ascii"))
            raw_bytes      = zlib.decompress(raw_compressed)

        except Exception as decode_error:
            logger.error(f"Failed to decompress video frames blob: {decode_error}")

            return numpy.empty((0, max(0, led_count)), dtype = numpy.uint8)

    if raw_bytes is None:
        return numpy.empty((0, max(0, led_count)), dtype = numpy.uint8)

    expected_bytes = frame_count * led_count

    if len(raw_bytes) < expected_bytes:
        return numpy.empty((0, max(0, led_count)), dtype = numpy.uint8)

    decoded = numpy.frombuffer(raw_bytes[:expected_bytes], dtype = numpy.uint8).reshape(
        (frame_count, led_count)
    )

    global DECODED_VIDEO_CACHE_BYTES

    if decoded.nbytes <= MAX_CACHED_VIDEO_BYTES:
        with DECODED_VIDEO_CACHE_LOCK:
            cached = DECODED_VIDEO_CACHE.get(cache_key)

            if cached is not None:
                DECODED_VIDEO_CACHE.move_to_end(cache_key)

                return cached

            while DECODED_VIDEO_CACHE and (
                    len(DECODED_VIDEO_CACHE) >= MAX_CACHED_VIDEOS
                    or DECODED_VIDEO_CACHE_BYTES + decoded.nbytes > MAX_CACHED_VIDEO_BYTES
                ):
                _, removed = DECODED_VIDEO_CACHE.popitem(last = False)
                DECODED_VIDEO_CACHE_BYTES -= removed.nbytes

            DECODED_VIDEO_CACHE[cache_key] = decoded
            DECODED_VIDEO_CACHE_BYTES     += decoded.nbytes

    return decoded

def evaluate_video_frame_levels(frame_uint8: numpy.ndarray, contrast_percent: int) -> list[float]:
    lookup_table = build_balance_lookup_table(contrast_percent)

    return lookup_table[frame_uint8].tolist()

def expand_video_glyph(
        glyph:       dict,
        model:       str | None,
        frames_path: str | None = None
    ) -> list[dict]:

    video_data = glyph.get("video")

    if not video_data:
        return []

    device = Constants.DEVICES.get(model) if model else None

    if not device or not device.is_matrix or glyph["duration"] <= 0:
        return []

    fps         = max(0.1, float(video_data.get("fps", DEFAULT_VIDEO_FPS)))
    contrast    = int(video_data.get("contrast", 50))
    start_ms    = int(video_data.get("start_ms", 0))
    end_ms      = int(video_data.get("end_ms", 0))
    frame_count = int(video_data.get("frame_count", 0))
    led_count   = int(video_data.get("led_count", 0))
    frames_blob = str(video_data.get("frames_blob", ""))
    frames_path = frames_path or video_data.get("frames_path")

    decoded_frames = decode_video_frames(
        frames_blob,
        frame_count,
        led_count,
        frames_path
    )

    if decoded_frames.size == 0:
        return []

    frame_duration_ms = 1000.0 / float(fps)
    total_frames      = decoded_frames.shape[0]
    first_frame_index = max(0, min(total_frames - 1, int(start_ms / frame_duration_ms)))

    if end_ms > 0:
        last_frame_index = max(
            first_frame_index + 1,
            min(total_frames, int(math.ceil(end_ms / frame_duration_ms)))
        )

    else:
        last_frame_index = total_frames

    selected_frames = decoded_frames[first_frame_index:last_frame_index]

    if selected_frames.shape[0] == 0:
        return []

    subclip_frames_count = selected_frames.shape[0]
    lookup_table         = build_balance_lookup_table(contrast)
    glyph_start_ms       = float(glyph["start"])
    glyph_duration_ms    = float(glyph["duration"])
    glyph_end_ms         = glyph_start_ms + glyph_duration_ms
    brightness           = int(glyph.get("brightness", 100))
    track                = glyph["track"]

    total_steps = max(1, int(math.ceil(glyph_duration_ms / frame_duration_ms)))

    output_events = []
    previous_signature = None

    for step in range(total_steps):
        if QThread.currentThread().isInterruptionRequested():
            raise RuntimeError("Video expansion was cancelled.")

        event_start_ms = glyph_start_ms + step * frame_duration_ms

        if event_start_ms >= glyph_end_ms - 1e-6:
            break

        step_duration_ms = min(frame_duration_ms, glyph_end_ms - event_start_ms)

        if step_duration_ms <= 0.0:
            break

        frame_index_in_subclip = step % subclip_frames_count
        frame_levels           = lookup_table[selected_frames[frame_index_in_subclip]]
        active_indices         = numpy.flatnonzero(frame_levels > 0.0)

        if active_indices.size == 0:
            previous_signature = None
            continue

        active_list   = active_indices.tolist()
        active_levels = [round(float(value), 2) for value in frame_levels[active_indices].tolist()]
        signature     = (tuple(active_list), tuple(active_levels))

        if signature == previous_signature and output_events:
            output_events[-1]["duration"] += step_duration_ms
            continue

        previous_signature = signature
        output_events.append(
            {
                "start":          event_start_ms,
                "duration":       step_duration_ms,
                "track":          track,
                "segments":       active_list,
                "brightness":     brightness,
                "segment_levels": active_levels
            }
        )

    return output_events

# Video Workers

class VideoConversionWorker(QThread):
    video_ready = pyqtSignal(int, dict, list)
    failed      = pyqtSignal(int, str)

    def __init__(
            self,
            glyph_id:    int,
            video_path:  str,
            device:      object,
            model:       str,
            start_ms:    int,
            output_path: str
        ) -> None:

        super().__init__()

        self.glyph_id    = glyph_id
        self.video_path  = video_path
        self.device      = device
        self.model       = model
        self.start_ms    = start_ms
        self.output_path = output_path

    def run(self) -> None:
        try:
            video_data = convert_video_to_matrix_data(
                self.video_path,
                self.device,
                output_path = self.output_path
            )
            
            video_data["frames_file"] = os.path.basename(self.output_path)

            glyph = {
                "start":    self.start_ms,
                "duration": video_data["duration_ms"],
                "track":    "A",
                "video":    video_data
            }
            
            events = expand_video_glyph(glyph, self.model, self.output_path)
            self.video_ready.emit(self.glyph_id, video_data, events)

        except (
            OSError,
            RuntimeError,
            ValueError,
            zlib.error
        ) as error:
        
            for path in (self.output_path, f"{self.output_path}.tmp"):
                if os.path.exists(path):
                    os.remove(path)

            self.failed.emit(self.glyph_id, str(error))

class VideoAssetConversionWorker(QThread):
    asset_ready = pyqtSignal(dict)
    failed      = pyqtSignal(str)

    def __init__(
            self,
            video_path:  str,
            device:      object,
            output_path: str
        ) -> None:

        super().__init__()

        self.video_path  = video_path
        self.device      = device
        self.output_path = output_path

    def run(self) -> None:
        try:
            video_data = convert_video_to_matrix_data(
                self.video_path,
                self.device,
                output_path = self.output_path
            )

            video_data["frames_file"] = os.path.basename(self.output_path)
            self.asset_ready.emit(video_data)

        except (OSError, RuntimeError, ValueError, zlib.error) as error:
            if os.path.exists(self.output_path):
                os.remove(self.output_path)

            if not self.isInterruptionRequested():
                self.failed.emit(str(error))

class ImageConversionWorker(QThread):
    image_ready = pyqtSignal(int, object, object)
    failed      = pyqtSignal(int, str)

    def __init__(
            self,
            glyph_id:   int,
            image_path: str,
            device:     object
        ) -> None:

        super().__init__()

        self.glyph_id   = glyph_id
        self.image_path = image_path
        self.device     = device

    def run(self) -> None:
        try:
            image = QImage(self.image_path)

            if image.isNull():
                raise ValueError(f"Couldn't open image: {self.image_path}")

            luminances               = pixelate_image_to_luminances(image, self.device)
            balance                  = compute_otsu_balance_percent(luminances)
            levels                   = apply_bw_balance(luminances, balance)
            segments, segment_levels = levels_to_segments(levels)

            self.image_ready.emit(self.glyph_id, segments, segment_levels)

        except (OSError, ValueError) as error:
            self.failed.emit(self.glyph_id, str(error))

class VideoExpansionWorker(QThread):
    video_ready = pyqtSignal(int, int, list)
    failed      = pyqtSignal(int, int, str)

    def __init__(
            self,
            glyph_id:    int,
            generation:  int,
            glyph:       dict,
            model:       str | None,
            frames_path: str
        ) -> None:

        super().__init__()

        self.glyph_id    = glyph_id
        self.generation  = generation
        self.glyph       = glyph
        self.model       = model
        self.frames_path = frames_path

    def run(self) -> None:
        try:
            events = expand_video_glyph(self.glyph, self.model, self.frames_path)
            self.video_ready.emit(self.glyph_id, self.generation, events)

        except (OSError, RuntimeError, ValueError, zlib.error) as error:
            if not self.isInterruptionRequested():
                self.failed.emit(self.glyph_id, self.generation, str(error))