from __future__ import annotations

import json
import numpy
import traceback

from urllib.error import URLError

from urllib.request import (
    Request,
    urlopen
)

from PyQt6.QtGui     import QImage
from PyQt6.QtWidgets import QWidget

from PyQt6.QtCore import (
    QObject,
    QThread,
    QRunnable,
    pyqtSignal
)

from System.Common   import Utils
from System.Services import Audio

# Tile Workers

class TileWorkerSignals(QObject):
    tile_ready = pyqtSignal(int, QImage)

class TileWorker(QRunnable):
    def __init__(
            self,
            controller:         object,
            tile_index:         int,
            generation:         int,
            device_pixel_ratio: float
        ) -> None:

        super().__init__()

        self.controller         = controller
        self.tile_index         = tile_index
        self.generation         = generation
        self.device_pixel_ratio = device_pixel_ratio
        self.signals            = TileWorkerSignals()

        self.setAutoDelete(True)

    def run(self) -> None:
        if not self.controller.is_tile_needed(self.tile_index, self.generation):
            self.controller.discard_pending_tile(self.tile_index)
            return

        image = self.controller.compute_tile_image(
            self.tile_index,
            self.generation,
            self.device_pixel_ratio
        )

        if not self.controller.is_tile_needed(self.tile_index, self.generation):
            self.controller.discard_pending_tile(self.tile_index)
            return

        self.signals.tile_ready.emit(
            self.tile_index,
            image if image else QImage()
        )

# Audio Workers

class BaseAudioWorker(QObject):
    error = pyqtSignal(str)

    def __init__(self, file_path: str) -> None:
        super().__init__()

        self.audio_path = file_path

class PrepareWorker(BaseAudioWorker):
    finished = pyqtSignal(str)

    def run(self) -> None:
        try:
            cached_wav = Audio.ensure_wav(self.audio_path)
            self.finished.emit(cached_wav)

        except Audio.NoAudioStreams:
            self.error.emit("No audio streams found in the file.")

        except Audio.AudioPermissionError:
            self.error.emit("Permission error while accessing the file. Please check if the file is open in another application.")

        except Audio.CorruptedFileError:
            self.error.emit("The audio file is corrupted or in an unsupported format.")

        except FileNotFoundError:
            self.error.emit("The specified audio file was not found. Maybe it was moved or deleted while the loader was running?")

        except Exception:
            self.error.emit(f"Conversion failed: {traceback.format_exc()}")

class LoadAudioWorker(BaseAudioWorker):
    finished = pyqtSignal(object)

    def run(self) -> None:
        try:
            raw_data, sample_rate = Audio.load_audio(self.audio_path)

            stereo_data = numpy.column_stack((raw_data, raw_data)) if raw_data.ndim == 1 else raw_data
            stereo_data = numpy.ascontiguousarray(stereo_data, dtype = numpy.float32)

            peak_amplitude = max(float(numpy.max(numpy.abs(stereo_data))), 1e-6)

            mono_channel = numpy.mean(stereo_data, axis = 1)

            samples_per_pixel  = len(mono_channel) / 1000.0
            step_size          = max(1, int(numpy.ceil(samples_per_pixel)))
            padded_length      = ((len(mono_channel) + step_size - 1) // step_size) * step_size
            padding_difference = padded_length - len(mono_channel)

            padded_audio  = numpy.pad(mono_channel, (0, padding_difference), mode = "constant")
            reshaped_audio = padded_audio.reshape(-1, step_size)
            waveform_data  = numpy.mean(numpy.abs(reshaped_audio), axis = 1)
            waveform_data  = Utils.gaussian_filter1d_np(waveform_data, sigma = 2.0)

            self.finished.emit((stereo_data, sample_rate, waveform_data, peak_amplitude))

        except Audio.CorruptedFileError:
            self.error.emit("The audio file is corrupted or in an unsupported format.")

        except Exception:
            self.error.emit(traceback.format_exc())

class BPMWorker(BaseAudioWorker):
    finished = pyqtSignal(float, object)

    def run(self) -> None:
        try:
            beats_per_minute, peaks = Audio.analyze_bpm_and_beats(self.audio_path)
            self.finished.emit(beats_per_minute, peaks)

        except Exception:
            self.error.emit(traceback.format_exc())

class ReencodeAudioWorker(QObject):
    finished = pyqtSignal()
    error    = pyqtSignal(str)

    def __init__(
            self,
            composition:   object,
            start_ms:      int,
            end_ms:        int,
            fade_in:       int,
            fade_out:      int,
            fade_in_type:  str,
            fade_out_type: str
        ) -> None:

        super().__init__()

        self.composition   = composition
        self.start_ms      = start_ms
        self.end_ms        = end_ms
        self.fade_in       = fade_in
        self.fade_out      = fade_out
        self.fade_in_type  = fade_in_type
        self.fade_out_type = fade_out_type

    def run(self) -> None:
        try:
            self.composition.trim_audio(
                start_ms      = self.start_ms,
                end_ms        = self.end_ms,
                fade_in       = self.fade_in,
                fade_out      = self.fade_out,
                fade_in_type  = self.fade_in_type,
                fade_out_type = self.fade_out_type
            )

            self.finished.emit()

        except Exception:
            self.error.emit(traceback.format_exc())

# Network Workers

class NetworkReportWorker(QThread):
    request_succeeded = pyqtSignal()
    request_failed    = pyqtSignal(str)

    def __init__(
            self,
            endpoint_url:       str,
            payload_dictionary: dict,
            timeout_seconds:    float          = 8.0,
            parent:             QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.endpoint_url        = endpoint_url
        self.payload_dictionary = payload_dictionary
        self.timeout_seconds     = timeout_seconds

    def run(self) -> None:
        try:
            encoded_payload = json.dumps(self.payload_dictionary, ensure_ascii = False).encode("utf-8")

            request_headers = {
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent":   "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            }

            network_request = Request(
                self.endpoint_url,
                data    = encoded_payload,
                headers = request_headers,
                method  = "POST"
            )

            with urlopen(network_request, timeout = self.timeout_seconds) as network_response:
                response_code = network_response.getcode()

                if response_code != 200:
                    self.request_failed.emit(f"Server response code: {response_code}")

                    return

                self.request_succeeded.emit()

        except URLError:
            self.request_failed.emit("Network unreachable or blocked")

        except Exception as generic_exception:
            self.request_failed.emit(str(generic_exception))