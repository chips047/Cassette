import sys
import time
import queue
import ctypes
import random
import plistlib
import threading
import ctypes.util

from enum          import Enum
from System.Common import Constants

# Enumerations

class HapticType(Enum):
    GENERIC   = 0
    ALIGNMENT = 1
    LEVEL     = 2

class HapticPerformanceTime(Enum):
    DEFAULT        = 0
    NOW            = 1
    DRAW_COMPLETED = 2

class WaveformType(Enum):
    SINE     = "Sine"
    SQUARE   = "Square"
    SAWTOOTH = "Sawtooth"

class HardwarePreset(Enum):
    SOFT_THUMP      = 1
    SHARP_RESONANCE = 2
    WEAK_CLICK      = 3
    MEDIUM_CLICK    = 4
    SOFT_CLICK      = 5
    STRONG_CLICK    = 6
    ALIGNMENT_TAP   = 15
    LEVEL_TAP       = 16

# Controller Engine

class MacHapticController:
    def __init__(self) -> None:
        self.is_darwin                = sys.platform == "darwin"
        self.has_multitouch           = False
        self.has_system_haptics       = False
        self.has_builtin_check        = False
        self.is_supported             = False
        self.global_strength          = 1.0
        self.core_foundation          = None
        self.multitouch               = None
        self.actuator_handle          = None
        self.performer                = None
        self.perform_function         = None
        self.selector                 = None
        self.actuator_lock            = threading.Lock()
        self.sequence_lock            = threading.Lock()
        self.sequence_identifier      = 0
        self.sequence_queue           = queue.Queue()
        self.worker_running           = False
        self.worker_thread            = None

        if not self.is_darwin:
            return

        self.has_multitouch     = self.setup_multitouch_bridge()
        self.has_system_haptics = self.setup_appkit_bridge()
        self.is_supported       = self.has_multitouch or self.has_system_haptics

        if self.has_multitouch:
            self.start_worker()

    def __del__(self) -> None:
        self.close()

    # Bridge Setup

    def setup_multitouch_bridge(self) -> bool:
        core_foundation_path = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        multitouch_path      = "/System/Library/PrivateFrameworks/MultitouchSupport.framework/MultitouchSupport"

        try:
            self.core_foundation = ctypes.CDLL(core_foundation_path)
            self.multitouch      = ctypes.CDLL(multitouch_path)

        except OSError:
            self.core_foundation = None
            self.multitouch      = None
            return False

        self.configure_multitouch_signatures()
        self.actuator_handle = self.open_multitouch_actuator()

        if not self.actuator_handle:
            return False

        return True

    def configure_multitouch_signatures(self) -> None:
        core_foundation = self.core_foundation
        multitouch      = self.multitouch

        core_foundation.CFArrayGetCount.argtypes                = [ctypes.c_void_p]
        core_foundation.CFArrayGetCount.restype                 = ctypes.c_long

        core_foundation.CFArrayGetValueAtIndex.argtypes         = [ctypes.c_void_p, ctypes.c_long]
        core_foundation.CFArrayGetValueAtIndex.restype          = ctypes.c_void_p

        core_foundation.CFDataCreate.argtypes                   = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long]
        core_foundation.CFDataCreate.restype                    = ctypes.c_void_p

        core_foundation.CFPropertyListCreateWithData.argtypes   = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_void_p
        ]
        core_foundation.CFPropertyListCreateWithData.restype    = ctypes.c_void_p

        core_foundation.CFRelease.argtypes                      = [ctypes.c_void_p]
        core_foundation.CFRelease.restype                       = None

        multitouch.MTDeviceCreateList.argtypes                  = []
        multitouch.MTDeviceCreateList.restype                   = ctypes.c_void_p

        multitouch.MTDeviceGetDeviceID.argtypes                 = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
        multitouch.MTDeviceGetDeviceID.restype                  = ctypes.c_int32

        try:
            multitouch.MTDeviceIsBuiltIn.argtypes               = [ctypes.c_void_p]
            multitouch.MTDeviceIsBuiltIn.restype                = ctypes.c_bool
            self.has_builtin_check                              = True

        except AttributeError:
            self.has_builtin_check                              = False

        multitouch.MTActuatorCreateFromDeviceID.argtypes        = [ctypes.c_uint64]
        multitouch.MTActuatorCreateFromDeviceID.restype         = ctypes.c_void_p

        multitouch.MTActuatorOpen.argtypes                      = [ctypes.c_void_p]
        multitouch.MTActuatorOpen.restype                       = ctypes.c_int32

        multitouch.MTActuatorClose.argtypes                     = [ctypes.c_void_p]
        multitouch.MTActuatorClose.restype                      = ctypes.c_int32

        multitouch.MTActuatorActuate.argtypes                   = [
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_uint32,
            ctypes.c_float,
            ctypes.c_float
        ]
        multitouch.MTActuatorActuate.restype                    = ctypes.c_int32

        multitouch.MTActuationCreateFromDictionary.argtypes     = [ctypes.c_void_p, ctypes.c_int32]
        multitouch.MTActuationCreateFromDictionary.restype      = ctypes.c_void_p

        multitouch.MTActuationActuate.argtypes                  = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_float,
            ctypes.c_float
        ]
        multitouch.MTActuationActuate.restype                   = ctypes.c_int32

    def open_multitouch_actuator(self) -> int | None:
        device_candidates = self.collect_device_identifiers()
        fallback_identifier = 0x200000001000000

        if fallback_identifier not in device_candidates:
            device_candidates.append(fallback_identifier)

        for device_identifier in device_candidates:
            actuator = self.multitouch.MTActuatorCreateFromDeviceID(device_identifier)

            if not actuator:
                continue

            if self.multitouch.MTActuatorOpen(actuator) == 0:
                return actuator

            self.core_foundation.CFRelease(actuator)

        return None

    def collect_device_identifiers(self) -> list[int]:
        device_list = self.multitouch.MTDeviceCreateList()

        if not device_list:
            return []

        devices = []

        try:
            count = self.core_foundation.CFArrayGetCount(device_list)

            for index in range(count):
                device            = self.core_foundation.CFArrayGetValueAtIndex(device_list, index)
                device_identifier = ctypes.c_uint64(0)

                if self.multitouch.MTDeviceGetDeviceID(device, ctypes.byref(device_identifier)) != 0:
                    continue

                is_builtin = True

                if self.has_builtin_check:
                    is_builtin = bool(self.multitouch.MTDeviceIsBuiltIn(device))

                devices.append((device_identifier.value, is_builtin))

        finally:
            self.core_foundation.CFRelease(device_list)

        devices.sort(key = lambda item: item[1], reverse = True)

        return [item[0] for item in devices]

    def setup_appkit_bridge(self) -> bool:
        objective_c_path = ctypes.util.find_library("objc")

        if not objective_c_path:
            return False

        application_kit_path = ctypes.util.find_library("AppKit")

        if not application_kit_path:
            return False

        objective_c = ctypes.cdll.LoadLibrary(objective_c_path)
        ctypes.cdll.LoadLibrary(application_kit_path)

        objective_c.objc_getClass.restype     = ctypes.c_void_p
        objective_c.objc_getClass.argtypes    = [ctypes.c_char_p]

        objective_c.sel_registerName.restype  = ctypes.c_void_p
        objective_c.sel_registerName.argtypes = [ctypes.c_char_p]

        manager_class = objective_c.objc_getClass(b"NSHapticFeedbackManager")

        if not manager_class:
            return False

        message_send_address = ctypes.cast(objective_c.objc_msgSend, ctypes.c_void_p).value

        if not message_send_address:
            return False

        get_performer_function = ctypes.CFUNCTYPE(
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p
        )(message_send_address)

        default_performer_selector = objective_c.sel_registerName(b"defaultPerformer")

        if not default_performer_selector:
            return False

        self.performer = get_performer_function(manager_class, default_performer_selector)

        if not self.performer:
            return False

        self.selector = objective_c.sel_registerName(b"performFeedbackPattern:performanceTime:")

        if not self.selector:
            return False

        self.perform_function = ctypes.CFUNCTYPE(
            None,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_long,
            ctypes.c_ulong
        )(message_send_address)

        return True

    def close(self) -> None:
        self.stop()
        self.worker_running = False

        if self.worker_thread is not None:
            self.sequence_queue.put(None)
            self.worker_thread = None

        if self.actuator_handle and self.multitouch and self.core_foundation:
            with self.actuator_lock:
                self.multitouch.MTActuatorClose(self.actuator_handle)
                self.core_foundation.CFRelease(self.actuator_handle)
                self.actuator_handle = None

    # Strength & State Control

    def is_enabled(self) -> bool:
        strength_percent = Constants.current_settings.get("haptics_strength", 100)

        return strength_percent > 0 and self.global_strength > 0.0

    def resolve_setting_scale(self, setting_key: str | None = None) -> float:
        if setting_key is None:
            return 1.0

        setting_value = Constants.current_settings.get(setting_key, None)

        if setting_value is None:
            return 0.0

        if isinstance(setting_value, bool):
            return 1.0 if setting_value else 0.0

        if isinstance(setting_value, (int, float)):
            if setting_value <= 0:
                return 0.0

            return max(0.0, min(1.0, float(setting_value) / 100.0))

        return 0.0

    def can_play(self, setting_key: str | None = None) -> bool:
        if not self.is_supported:
            return False

        if not self.is_enabled():
            return False

        return self.resolve_setting_scale(setting_key) > 0.0

    def set_global_strength(self, strength: float) -> None:
        self.global_strength = max(0.0, min(1.0, float(strength)))

    def get_global_strength(self) -> float:
        return self.global_strength

    def resolve_strength(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> float:

        if not self.is_supported:
            return 0.0

        strength_percent = Constants.current_settings.get("haptics_strength", 100)
        setting_scale    = self.resolve_setting_scale(setting_key)

        if strength_percent <= 0 or setting_scale <= 0.0 or self.global_strength <= 0.0 or strength <= 0.0:
            return 0.0

        combined_strength = (float(strength_percent) / 100.0) * setting_scale * self.global_strength * float(strength)

        return max(0.0, min(1.0, combined_strength))

    def stop(self) -> None:
        with self.sequence_lock:
            self.sequence_identifier += 1

    # Core Actuation & Timing

    def convert_dictionary_to_core_foundation(self, python_dictionary: dict[str, object]) -> int | None:
        if not self.core_foundation:
            return None

        binary_bytes = plistlib.dumps(python_dictionary, fmt = plistlib.FMT_BINARY)
        data_handle  = self.core_foundation.CFDataCreate(None, binary_bytes, len(binary_bytes))

        if not data_handle:
            return None

        try:
            dictionary_handle = self.core_foundation.CFPropertyListCreateWithData(
                None,
                data_handle,
                0,
                None,
                None
            )

        finally:
            self.core_foundation.CFRelease(data_handle)

        return dictionary_handle

    def build_actuation_shape(
            self,
            layers:               list[dict[str, object]],
            gaussian_amplitude:   float = 0.0,
            gaussian_duration_ms: float = 20.0
        ) -> dict[str, object]:

        total_amplitude = sum(float(layer["amplitude"]) for layer in layers)

        if total_amplitude <= 0.0:
            total_amplitude = 1.0

        tone_entries = []

        for layer in layers:
            waveform = layer["waveform"]

            if isinstance(waveform, WaveformType):
                waveform = waveform.value

            tone_entries.append({
                "Type":         waveform,
                "Amplitude":    float(layer["amplitude"]) / total_amplitude,
                "DurationMS":   float(layer["duration_ms"]),
                "DelayMS":      float(layer["delay_ms"]),
                "FrequencykHz": float(layer["frequency_hz"]) / 1000.0
            })

        return {
            "BaseWaveform": {
                "Type":       "Gaussian",
                "Amplitude":  float(gaussian_amplitude),
                "DurationMS": float(gaussian_duration_ms)
            },
            "Tones": tone_entries
        }

    def dispatch_layers(
            self,
            layers:               list[dict[str, object]],
            gaussian_amplitude:   float      = 0.0,
            gaussian_duration_ms: float      = 20.0,
            strength:             float      = 1.0,
            setting_key:          str | None = None
        ) -> None:

        if not self.has_multitouch or not self.actuator_handle or not layers:
            return

        effective_strength = self.resolve_strength(strength, setting_key)

        if effective_strength <= 0.0:
            return

        shape_dictionary = self.build_actuation_shape(
            layers,
            gaussian_amplitude,
            gaussian_duration_ms
        )
        shape_handle = self.convert_dictionary_to_core_foundation(shape_dictionary)

        if not shape_handle:
            return

        actuation_handle = self.multitouch.MTActuationCreateFromDictionary(shape_handle, 0)
        self.core_foundation.CFRelease(shape_handle)

        if not actuation_handle:
            return

        try:
            with self.actuator_lock:
                self.multitouch.MTActuationActuate(
                    actuation_handle,
                    self.actuator_handle,
                    0,
                    ctypes.c_float(effective_strength),
                    ctypes.c_float(0.0)
                )

        finally:
            self.core_foundation.CFRelease(actuation_handle)

    def dispatch_tones(
            self,
            tones:              list[tuple[float, float]],
            duration_ms:        float        = 20.0,
            strength:           float        = 1.0,
            waveform:           WaveformType = WaveformType.SINE,
            gaussian_amplitude: float        = 0.0,
            delay_ms:           float        = 0.0,
            setting_key:        str | None   = None
        ) -> None:

        layers = [
            {
                "frequency_hz": frequency_hz,
                "amplitude":    amplitude,
                "duration_ms":  duration_ms,
                "delay_ms":     delay_ms,
                "waveform":     waveform
            }
            for frequency_hz, amplitude in tones
        ]

        self.dispatch_layers(
            layers,
            gaussian_amplitude,
            duration_ms,
            strength,
            setting_key
        )

    # Background Sequence Worker

    def start_worker(self) -> None:
        if self.worker_running:
            return

        self.worker_running = True
        self.worker_thread  = threading.Thread(target = self.run_worker, daemon = True)
        self.worker_thread.start()

    def run_worker(self) -> None:
        while self.worker_running:
            try:
                item = self.sequence_queue.get(timeout = 0.25)

            except queue.Empty:
                continue

            if item is None:
                return

            target_identifier, steps, setting_key = item
            self.execute_sequence(steps, target_identifier, setting_key)

    def wait_until(self, target_time_sec: float, sequence_identifier: int) -> bool:
        spin_margin_sec = 0.0015

        while True:
            if sequence_identifier != self.sequence_identifier:
                return False

            remaining_sec = target_time_sec - time.perf_counter()

            if remaining_sec <= 0.0:
                return True

            if remaining_sec > spin_margin_sec:
                sleep_slice_sec = min(remaining_sec - spin_margin_sec, 0.015)
                time.sleep(sleep_slice_sec)

    def execute_sequence(
            self,
            steps:               list[dict[str, object]],
            sequence_identifier: int,
            setting_key:         str | None = None
        ) -> None:

        next_tick_sec = time.perf_counter()

        for step in steps:
            if sequence_identifier != self.sequence_identifier:
                return

            next_tick_sec = self.execute_step(step, next_tick_sec, sequence_identifier, setting_key)

            if next_tick_sec < 0.0:
                return

    def execute_step(
            self,
            step:                dict[str, object],
            start_time_sec:      float,
            sequence_identifier: int,
            setting_key:         str | None = None
        ) -> float:

        step_kind = step["kind"]

        if step_kind == "pause":
            target_time_sec = start_time_sec + (float(step["duration_ms"]) / 1000.0)

            if not self.wait_until(target_time_sec, sequence_identifier):
                return -1.0

            return target_time_sec

        if step_kind == "layers":
            self.dispatch_layers(
                step["layers"],
                float(step.get("gaussian_amplitude", 0.0)),
                float(step.get("gaussian_duration_ms", 20.0)),
                float(step.get("strength", 1.0)),
                setting_key
            )

            target_time_sec = start_time_sec + (float(step["duration_ms"]) / 1000.0)

            if not self.wait_until(target_time_sec, sequence_identifier):
                return -1.0

            return target_time_sec

        return self.execute_tone_duration(step, start_time_sec, sequence_identifier, setting_key)

    def execute_tone_duration(
            self,
            step:                dict[str, object],
            start_time_sec:      float,
            sequence_identifier: int,
            setting_key:         str | None = None
        ) -> float:

        total_duration_ms  = float(step["duration_ms"])
        tones              = step["tones"]
        strength           = float(step.get("strength", 1.0))
        waveform           = step.get("waveform", WaveformType.SINE)
        gaussian_amplitude = float(step.get("gaussian_amplitude", 0.0))

        if total_duration_ms <= 25.0:
            self.dispatch_tones(
                tones,
                total_duration_ms,
                strength,
                waveform,
                gaussian_amplitude,
                0.0,
                setting_key
            )

            target_time_sec = start_time_sec + (total_duration_ms / 1000.0)

            if not self.wait_until(target_time_sec, sequence_identifier):
                return -1.0

            return target_time_sec

        segment_ms       = 20.0
        remaining_ms     = total_duration_ms
        current_tick_sec = start_time_sec
        first_chunk      = True

        while remaining_ms > 1.5:
            if sequence_identifier != self.sequence_identifier:
                return -1.0

            chunk_ms       = min(segment_ms, remaining_ms)
            chunk_gaussian = gaussian_amplitude if first_chunk else 0.0
            first_chunk    = False

            self.dispatch_tones(
                tones,
                chunk_ms,
                strength,
                waveform,
                chunk_gaussian,
                0.0,
                setting_key
            )

            current_tick_sec += chunk_ms / 1000.0
            remaining_ms     -= chunk_ms

            if not self.wait_until(current_tick_sec, sequence_identifier):
                return -1.0

        return current_tick_sec

    def enqueue_sequence(
            self,
            steps:       list[dict[str, object]],
            interrupt:   bool       = True,
            setting_key: str | None = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_multitouch or not steps:
            return

        with self.sequence_lock:
            if interrupt:
                self.sequence_identifier += 1

            target_identifier = self.sequence_identifier

        self.sequence_queue.put((target_identifier, steps, setting_key))

    # General Synthesis & Playback

    def play_tone(
            self,
            frequency_hz:       float,
            duration_ms:        float        = 20.0,
            strength:           float        = 1.0,
            waveform:           WaveformType = WaveformType.SINE,
            gaussian_amplitude: float        = 0.0,
            setting_key:        str | None   = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_multitouch:
            return

        if duration_ms <= 25.0:
            self.dispatch_tones(
                [(frequency_hz, 1.0)],
                duration_ms,
                strength,
                waveform,
                gaussian_amplitude,
                0.0,
                setting_key
            )
            return

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(frequency_hz, 1.0)],
                    "duration_ms":        duration_ms,
                    "strength":           strength,
                    "waveform":           waveform,
                    "gaussian_amplitude": gaussian_amplitude
                }
            ],
            True,
            setting_key
        )

    def play_chord(
            self,
            tones:              list[tuple[float, float]],
            duration_ms:        float        = 40.0,
            strength:           float        = 1.0,
            waveform:           WaveformType = WaveformType.SINE,
            gaussian_amplitude: float        = 0.0,
            setting_key:        str | None   = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_multitouch or not tones:
            return

        if duration_ms <= 25.0:
            self.dispatch_tones(
                tones,
                duration_ms,
                strength,
                waveform,
                gaussian_amplitude,
                0.0,
                setting_key
            )
            return

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              tones,
                    "duration_ms":        duration_ms,
                    "strength":           strength,
                    "waveform":           waveform,
                    "gaussian_amplitude": gaussian_amplitude
                }
            ],
            True,
            setting_key
        )

    def play_layers(
            self,
            layers:               list[dict[str, object]],
            gaussian_amplitude:   float      = 0.0,
            gaussian_duration_ms: float      = 20.0,
            strength:             float      = 1.0,
            setting_key:          str | None = None
        ) -> None:

        if not self.can_play(setting_key):
            return

        self.dispatch_layers(
            layers,
            gaussian_amplitude,
            gaussian_duration_ms,
            strength,
            setting_key
        )

    def play_sweep(
            self,
            start_frequency_hz: float,
            end_frequency_hz:   float,
            duration_ms:        float        = 240.0,
            start_strength:     float        = 1.0,
            end_strength:       float        = 1.0,
            waveform:           WaveformType = WaveformType.SINE,
            exponential:        bool         = True,
            segment_ms:         float        = 16.0,
            setting_key:        str | None   = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_multitouch:
            return

        step_count = max(2, int(duration_ms / segment_ms))
        chunk_ms   = duration_ms / step_count
        steps      = []

        for index in range(step_count):
            progress = index / (step_count - 1)

            if exponential and start_frequency_hz > 0.0 and end_frequency_hz > 0.0:
                frequency_hz = start_frequency_hz * ((end_frequency_hz / start_frequency_hz) ** progress)

            else:
                frequency_hz = start_frequency_hz + ((end_frequency_hz - start_frequency_hz) * progress)

            current_strength = start_strength + ((end_strength - start_strength) * progress)

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        chunk_ms,
                "strength":           current_strength,
                "waveform":           waveform,
                "gaussian_amplitude": 0.0
            })

        self.enqueue_sequence(steps, True, setting_key)

    def play_preset(
            self,
            preset:      HardwarePreset = HardwarePreset.MEDIUM_CLICK,
            setting_key: str | None     = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_multitouch or not self.actuator_handle:
            return

        with self.actuator_lock:
            self.multitouch.MTActuatorActuate(
                self.actuator_handle,
                preset.value,
                0,
                ctypes.c_float(0.0),
                ctypes.c_float(0.0)
            )

    def trigger_system(
            self,
            feedback_type:    HapticType            = HapticType.ALIGNMENT,
            performance_time: HapticPerformanceTime = HapticPerformanceTime.NOW,
            setting_key:      str | None            = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_system_haptics:
            return

        if not self.performer or not self.perform_function or not self.selector:
            return

        pattern_identifier = feedback_type.value
        time_identifier    = performance_time.value

        self.perform_function(
            self.performer,
            self.selector,
            pattern_identifier,
            time_identifier
        )

    def trigger(
            self,
            feedback_type:    HapticType            = HapticType.ALIGNMENT,
            performance_time: HapticPerformanceTime = HapticPerformanceTime.NOW,
            strength:         float                 = 1.0,
            setting_key:      str | None            = None
        ) -> None:

        if not self.can_play(setting_key):
            return

        if not self.has_multitouch:
            self.trigger_system(feedback_type, performance_time, setting_key)
            return

        if feedback_type == HapticType.GENERIC:
            self.click(strength, setting_key)

        elif feedback_type == HapticType.LEVEL:
            self.step(strength, setting_key)

        else:
            self.snap(strength, setting_key)

    # Standard Triggers

    def click(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(150.0, 12.0, strength, WaveformType.SINE, 0.35, setting_key)

    def soft_click(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(115.0, 10.0, strength * 0.7, WaveformType.SINE, 0.2, setting_key)

    def heavy_click(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(145.0, 18.0, strength, WaveformType.SINE, 0.65, setting_key)

    def snap(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(185.0, 10.0, strength * 0.9, WaveformType.SINE, 0.45, setting_key)

    def step(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(210.0, 7.0, strength * 0.55, WaveformType.SINE, 0.25, setting_key)

    def hover(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(220.0, 6.0, strength * 0.28, WaveformType.SINE, 0.1, setting_key)

    def tick(
            self,
            frequency_hz: float      = 180.0,
            duration_ms:  float      = 8.0,
            strength:     float      = 1.0,
            setting_key:  str | None = None
        ) -> None:

        self.play_tone(frequency_hz, duration_ms, strength, WaveformType.SINE, 0.3, setting_key)

    def thump(
            self,
            frequency_hz: float      = 85.0,
            duration_ms:  float      = 24.0,
            strength:     float      = 1.0,
            setting_key:  str | None = None
        ) -> None:

        self.play_tone(frequency_hz, duration_ms, strength, WaveformType.SINE, 0.55, setting_key)

    def button_press(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(145.0, 12.0, strength * 0.85, WaveformType.SINE, 0.45, setting_key)

    def button_release(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(200.0, 7.0, strength * 0.45, WaveformType.SINE, 0.2, setting_key)

    def toggle(
            self,
            enabled:     bool       = True,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        if enabled:
            self.double_tap(130.0, 195.0, 26.0, strength, setting_key)
            return

        self.double_tap(185.0, 110.0, 26.0, strength, setting_key)

    def checkbox_toggle(
            self,
            checked:     bool       = True,
            duration_ms: float      = 180.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_multitouch:
            return

        total_duration_ms  = max(40.0, float(duration_ms))
        pop_duration_ms    = 12.0 if checked else 13.0
        lock_duration_ms   = 8.0
        glide_duration_ms  = max(16.0, total_duration_ms - pop_duration_ms - lock_duration_ms)
        start_frequency_hz = 195.0 if checked else 135.0
        end_frequency_hz   = 145.0 if checked else 95.0
        lock_frequency_hz  = 165.0 if checked else 110.0
        pop_strength       = 0.95 if checked else 0.85
        pop_gaussian       = 0.55 if checked else 0.45
        glide_start_power  = 0.26 if checked else 0.22
        glide_drop_power   = 0.18 if checked else 0.16
        lock_strength      = 0.42 if checked else 0.35
        lock_gaussian      = 0.25 if checked else 0.2
        segment_ms         = 18.0
        step_count         = max(2, int(glide_duration_ms / segment_ms))
        chunk_ms           = glide_duration_ms / step_count

        steps = [
            {
                "kind":               "tone",
                "tones":              [(start_frequency_hz, 1.0)],
                "duration_ms":        pop_duration_ms,
                "strength":           strength * pop_strength,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": pop_gaussian
            }
        ]

        for index in range(step_count):
            progress       = index / (step_count - 1)
            eased_progress = 1.0 - ((1.0 - progress) ** 2)
            frequency_hz   = start_frequency_hz + ((end_frequency_hz - start_frequency_hz) * eased_progress)
            glide_strength = strength * (glide_start_power - (glide_drop_power * eased_progress))

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        chunk_ms,
                "strength":           glide_strength,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.0
            })

        steps.append({
            "kind":               "tone",
            "tones":              [(lock_frequency_hz, 1.0)],
            "duration_ms":        lock_duration_ms,
            "strength":           strength * lock_strength,
            "waveform":           WaveformType.SINE,
            "gaussian_amplitude": lock_gaussian
        })

        self.enqueue_sequence(steps, True, setting_key)

    def playhead_arrive(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(165.0, 7.0, strength * 0.38, WaveformType.SINE, 0.22, setting_key)

    def glyph_resize_tick(
            self,
            speed_ratio: float      = 0.5,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(speed_ratio)))
        frequency_hz  = 195.0 + (60.0 * clamped_ratio)
        tick_strength = strength * (0.20 + (0.16 * clamped_ratio))

        self.play_tone(frequency_hz, 5.0, tick_strength, WaveformType.SINE, 0.16, setting_key)

    def glyph_move_tick(
            self,
            speed_ratio: float      = 0.5,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(speed_ratio)))
        frequency_hz  = 130.0 + (45.0 * clamped_ratio)
        tick_strength = strength * (0.22 + (0.16 * clamped_ratio))

        self.play_tone(frequency_hz, 6.0, tick_strength, WaveformType.SINE, 0.18, setting_key)

    def keyframe_tick(
            self,
            height_ratio: float      = 0.5,
            strength:     float      = 1.0,
            setting_key:  str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(height_ratio)))
        frequency_hz  = 115.0 + (130.0 * clamped_ratio)

        self.play_tone(frequency_hz, 5.0, strength * 0.28, WaveformType.SINE, 0.14, setting_key)

    def keyframe_snap(
            self,
            adding:      bool       = True,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        if adding:
            self.play_tone(205.0, 9.0, strength * 0.5, WaveformType.SINE, 0.32, setting_key)
            return

        self.play_tone(120.0, 9.0, strength * 0.45, WaveformType.SINE, 0.28, setting_key)

    def marquee_start(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(145.0, 1.0)],
                    "duration_ms":        10.0,
                    "strength":           strength * 0.52,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.32
                },
                {
                    "kind":        "pause",
                    "duration_ms": 28.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(190.0, 1.0)],
                    "duration_ms":        14.0,
                    "strength":           strength * 0.34,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.18
                }
            ],
            True,
            setting_key
        )

    def marquee_tick(
            self,
            intensity:   float      = 0.5,
            is_beat:     bool       = False,
            is_downbeat: bool       = False,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        if is_beat:
            if is_downbeat:
                self.play_tone(185.0, 8.0, strength * 0.48, WaveformType.SINE, 0.32, setting_key)
                return

            self.play_tone(150.0, 6.0, strength * 0.28, WaveformType.SINE, 0.18, setting_key)
            return

        clamped_ratio = max(0.0, min(1.0, float(intensity)))
        frequency_hz  = 160.0 + (65.0 * clamped_ratio)
        tick_strength = strength * (0.18 + (0.18 * clamped_ratio))

        self.play_tone(frequency_hz, 5.0, tick_strength, WaveformType.SINE, 0.15, setting_key)

    def card_tilt_tick(
            self,
            tilt_ratio:  float      = 0.5,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(tilt_ratio)))
        frequency_hz  = 135.0 + (70.0 * clamped_ratio)
        tick_strength = strength * (0.10 + (0.12 * clamped_ratio))

        self.play_tone(frequency_hz, 4.5, tick_strength, WaveformType.SINE, 0.08, setting_key)

    def card_open(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(155.0, 1.0)],
                    "duration_ms":        11.0,
                    "strength":           strength * 0.62,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.42
                },
                {
                    "kind":        "pause",
                    "duration_ms": 45.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(195.0, 1.0)],
                    "duration_ms":        10.0,
                    "strength":           strength * 0.36,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.22
                }
            ],
            True,
            setting_key
        )

    def card_flip(
            self,
            to_back:     bool       = True,
            duration_ms: float      = 340.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        if not self.can_play(setting_key) or not self.has_multitouch:
            return

        total_duration_ms = max(90.0, float(duration_ms))
        land_duration_ms  = 11.0
        glide_duration_ms = max(40.0, total_duration_ms - land_duration_ms)
        segment_ms        = 20.0
        step_count        = max(3, int(glide_duration_ms / segment_ms))
        chunk_ms          = glide_duration_ms / step_count
        start_frequency   = 115.0 if to_back else 150.0
        peak_frequency    = 175.0 if to_back else 205.0
        land_frequency    = 125.0 if to_back else 165.0
        steps             = []

        for index in range(step_count):
            progress       = index / (step_count - 1)
            midpoint_curve = 1.0 - abs((progress * 2.0) - 1.0)
            frequency_hz   = start_frequency + ((peak_frequency - start_frequency) * midpoint_curve)
            glide_strength = strength * (0.08 + (0.20 * midpoint_curve))

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        chunk_ms,
                "strength":           glide_strength,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.0
            })

        steps.append({
            "kind":               "tone",
            "tones":              [(land_frequency, 1.0)],
            "duration_ms":        land_duration_ms,
            "strength":           strength * (0.52 if to_back else 0.42),
            "waveform":           WaveformType.SINE,
            "gaussian_amplitude": 0.34 if to_back else 0.26
        })

        self.enqueue_sequence(steps, True, setting_key)

    def trimming_ready(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(135.0, 1.0)],
                    "duration_ms":        50.0,
                    "strength":           strength * 0.14,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(165.0, 1.0)],
                    "duration_ms":        50.0,
                    "strength":           strength * 0.24,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(195.0, 1.0)],
                    "duration_ms":        40.0,
                    "strength":           strength * 0.34,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(185.0, 1.0)],
                    "duration_ms":        9.0,
                    "strength":           strength * 0.42,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.26
                }
            ],
            True,
            setting_key
        )

    def trim_handle_grab(
            self,
            is_start:    bool       = True,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        frequency_hz = 155.0 if is_start else 190.0
        self.play_tone(frequency_hz, 8.0, strength * 0.42, WaveformType.SINE, 0.28, setting_key)

    def trim_handle_tick(
            self,
            amplitude_ratio: float      = 0.5,
            strength:        float      = 1.0,
            setting_key:     str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(amplitude_ratio)))
        frequency_hz  = 125.0 + (90.0 * clamped_ratio)
        tick_strength = strength * (0.14 + (0.22 * clamped_ratio))
        gaussian      = 0.10 + (0.16 * clamped_ratio)

        self.play_tone(frequency_hz, 5.5, tick_strength, WaveformType.SINE, gaussian, setting_key)

    def trim_limit_bump(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_tone(110.0, 14.0, strength * 0.58, WaveformType.SINE, 0.42, setting_key)

    def segment_toggle(
            self,
            tone_ratio:  float      = 0.5,
            is_active:   bool       = True,
            is_drag:     bool       = False,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(tone_ratio)))
        frequency_hz  = 120.0 + (115.0 * clamped_ratio)

        if not is_active:
            frequency_hz *= 0.85

        if is_drag:
            tick_strength = strength * (0.28 if is_active else 0.20)
            self.play_tone(frequency_hz, 5.0, tick_strength, WaveformType.SINE, 0.14, setting_key)
            return

        tick_strength = strength * (0.42 if is_active else 0.26)
        gaussian      = 0.28 if is_active else 0.18

        self.play_tone(frequency_hz, 7.0, tick_strength, WaveformType.SINE, gaussian, setting_key)

    def segment_shift(
            self,
            positive:    bool       = True,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        start_hz = 150.0 if positive else 175.0
        end_hz   = 195.0 if positive else 130.0

        self.play_sweep(
            start_hz,
            end_hz,
            55.0,
            strength * 0.35,
            strength * 0.48,
            WaveformType.SINE,
            True,
            18.0,
            setting_key
        )

    def segment_scale(
            self,
            expand:      bool       = True,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        first_hz  = 130.0 if expand else 200.0
        second_hz = 200.0 if expand else 130.0

        self.double_tap(first_hz, second_hz, 24.0, strength * 0.55, setting_key)

    def segment_bulk_action(
            self,
            action:      str        = "invert",
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        if action == "invert":
            self.double_tap(190.0, 135.0, 26.0, strength * 0.58, setting_key)
            return

        if action == "zebra":
            frequencies = (195.0, 135.0, 195.0, 135.0)
            steps       = []

            for index, frequency_hz in enumerate(frequencies):
                steps.append({
                    "kind":               "tone",
                    "tones":              [(frequency_hz, 1.0)],
                    "duration_ms":        7.0,
                    "strength":           strength * (0.42 if index % 2 == 0 else 0.28),
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.22
                })

                if index < len(frequencies) - 1:
                    steps.append({
                        "kind":        "pause",
                        "duration_ms": 28.0
                    })

            self.enqueue_sequence(steps, True, setting_key)
            return

        frequencies = (135.0, 175.0, 215.0) if action == "enable_all" else (195.0, 150.0, 110.0)
        steps       = []

        for index, frequency_hz in enumerate(frequencies):
            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        8.0,
                "strength":           strength * (0.34 + (0.08 * index)),
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.22
            })

            if index < len(frequencies) - 1:
                steps.append({
                    "kind":        "pause",
                    "duration_ms": 24.0
                })

        self.enqueue_sequence(steps, True, setting_key)

    def star_rating(
            self,
            rating:      int        = 5,
            max_rating:  int        = 5,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_rating = max(1, min(max_rating, int(rating)))

        if clamped_rating == 1:
            self.play_tone(95.0, 18.0, strength * 0.55, WaveformType.SINE, 0.35, setting_key)
            return

        if clamped_rating == 2:
            self.double_tap(120.0, 110.0, 36.0, strength * 0.55, setting_key)
            return

        gap_ms = max(22.0, 38.0 - (clamped_rating * 3.0))
        steps  = []

        for star_index in range(clamped_rating):
            progress     = star_index / max(1, clamped_rating - 1)
            frequency_hz = 140.0 + ((90.0 + (clamped_rating * 8.0)) * progress)
            tick_power   = strength * (0.36 + (0.28 * progress))

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        8.0,
                "strength":           tick_power,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.22 + (0.12 * progress)
            })

            if star_index < clamped_rating - 1:
                steps.append({
                    "kind":        "pause",
                    "duration_ms": gap_ms
                })

        if clamped_rating == max_rating:
            steps.append({
                "kind":        "pause",
                "duration_ms": 28.0
            })
            steps.append({
                "kind":               "tone",
                "tones":              [(215.0, 1.0)],
                "duration_ms":        14.0,
                "strength":           strength * 0.85,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.5
            })

        self.enqueue_sequence(steps, True, setting_key)

    def slider_tick(
            self,
            progress_ratio: float      = 0.5,
            strength:       float      = 1.0,
            setting_key:    str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(progress_ratio)))
        frequency_hz  = 125.0 + (110.0 * clamped_ratio)
        is_boundary   = clamped_ratio <= 0.001 or clamped_ratio >= 0.999

        if is_boundary:
            self.play_tone(frequency_hz, 8.0, strength * 0.56, WaveformType.SINE, 0.36, setting_key)
            return

        tick_strength = strength * (0.24 + (0.18 * clamped_ratio))
        self.play_tone(frequency_hz, 5.5, tick_strength, WaveformType.SINE, 0.16, setting_key)

    def slider_tick(
            self,
            progress_ratio: float      = 0.5,
            strength:       float      = 1.0,
            setting_key:    str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(progress_ratio)))
        frequency_hz  = 125.0 + (110.0 * clamped_ratio)
        is_boundary   = clamped_ratio <= 0.001 or clamped_ratio >= 0.999

        if is_boundary:
            self.play_tone(frequency_hz, 8.0, strength * 0.56, WaveformType.SINE, 0.36, setting_key)
            return

        tick_strength = strength * (0.24 + (0.18 * clamped_ratio))
        self.play_tone(frequency_hz, 5.5, tick_strength, WaveformType.SINE, 0.16, setting_key)

    def cycle_roll(
            self,
            duration_ms: float      = 220.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        total_ms = max(80.0, float(duration_ms))
        mid_gap  = total_ms * 0.42
        end_gap  = max(24.0, total_ms - mid_gap - 21.0)

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(155.0, 1.0)],
                    "duration_ms":        8.0,
                    "strength":           strength * 0.42,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.24
                },
                {
                    "kind":        "pause",
                    "duration_ms": mid_gap
                },
                {
                    "kind":               "tone",
                    "tones":              [(180.0, 1.0)],
                    "duration_ms":        6.0,
                    "strength":           strength * 0.20,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.12
                },
                {
                    "kind":        "pause",
                    "duration_ms": end_gap
                },
                {
                    "kind":               "tone",
                    "tones":              [(195.0, 1.0)],
                    "duration_ms":        7.0,
                    "strength":           strength * 0.36,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.22
                }
            ],
            True,
            setting_key
        )

    def crop_handle_grab(
            self,
            is_center:   bool       = False,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        if is_center:
            self.play_tone(135.0, 10.0, strength * 0.48, WaveformType.SINE, 0.35, setting_key)
            return

        self.play_tone(195.0, 8.0, strength * 0.45, WaveformType.SINE, 0.30, setting_key)

    def crop_drag_tick(
            self,
            speed_ratio: float      = 0.5,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(speed_ratio)))
        frequency_hz  = 155.0 + (75.0 * clamped_ratio)
        tick_strength = strength * (0.18 + (0.16 * clamped_ratio))

        self.play_tone(frequency_hz, 5.0, tick_strength, WaveformType.SINE, 0.14, setting_key)

    def crop_reset(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(125.0, 1.0)],
                    "duration_ms":        10.0,
                    "strength":           strength * 0.46,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.30
                },
                {
                    "kind":        "pause",
                    "duration_ms": 32.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(185.0, 1.0)],
                    "duration_ms":        12.0,
                    "strength":           strength * 0.38,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.22
                }
            ],
            True,
            setting_key
        )

    def deletion_snap_echo(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        steps = [
            {
                "kind":               "tone",
                "tones":              [(215.0, 1.0), (110.0, 0.55)],
                "duration_ms":        14.0,
                "strength":           strength,
                "waveform":           WaveformType.SQUARE,
                "gaussian_amplitude": 0.85
            }
        ]

        echo_entries = (
            (56.0,  195.0, 12.0, 0.56, 0.45),
            (93.0,  170.0, 11.0, 0.34, 0.28),
            (104.0, 145.0, 10.0, 0.19, 0.16),
            (120.0, 120.0, 9.0,  0.10, 0.08)
        )

        for pause_ms, frequency_hz, duration_ms, echo_strength, gaussian_amplitude in echo_entries:
            steps.append({
                "kind":        "pause",
                "duration_ms": pause_ms
            })
            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        duration_ms,
                "strength":           strength * echo_strength,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": gaussian_amplitude
            })

        self.enqueue_sequence(steps, True, setting_key)

    def rubber_step(
            self,
            step_index:  int        = 0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_step  = max(0, min(6, int(step_index)))
        frequency_hz  = 130.0 + (16.0 * clamped_step)
        step_strength = strength * max(0.14, 0.38 - (0.045 * clamped_step))

        self.play_tone(frequency_hz, 7.0, step_strength, WaveformType.SINE, 0.22, setting_key)

    def model_rotate_tick(
            self,
            pitch_ratio: float      = 0.5,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(pitch_ratio)))
        frequency_hz  = 150.0 + (60.0 * clamped_ratio)

        self.play_tone(frequency_hz, 4.5, strength * 0.22, WaveformType.SINE, 0.12, setting_key)

    def selector_switch(
            self,
            position_ratio: float      = 0.5,
            strength:       float      = 1.0,
            setting_key:    str | None = None
        ) -> None:

        clamped_ratio = max(0.0, min(1.0, float(position_ratio)))
        frequency_hz  = 140.0 + (80.0 * clamped_ratio)

        self.play_tone(frequency_hz, 9.0, strength * 0.52, WaveformType.SINE, 0.34, setting_key)

    def portal_fire(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_chord(
            [(220.0, 1.0), (80.0, 0.7)],
            16.0,
            strength * 0.9,
            WaveformType.SQUARE,
            0.72,
            setting_key
        )

    def double_tap(
            self,
            first_frequency_hz:  float      = 150.0,
            second_frequency_hz: float      = 190.0,
            gap_ms:              float      = 45.0,
            strength:            float      = 1.0,
            setting_key:         str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(first_frequency_hz, 1.0)],
                    "duration_ms":        12.0,
                    "strength":           strength * 0.75,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.35
                },
                {
                    "kind":        "pause",
                    "duration_ms": gap_ms
                },
                {
                    "kind":               "tone",
                    "tones":              [(second_frequency_hz, 1.0)],
                    "duration_ms":        14.0,
                    "strength":           strength,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.45
                }
            ],
            True,
            setting_key
        )

    # Feedback Effects

    def success(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(140.0, 1.0)],
                    "duration_ms":        14.0,
                    "strength":           strength * 0.55,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.3
                },
                {
                    "kind":        "pause",
                    "duration_ms": 55.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(190.0, 1.0)],
                    "duration_ms":        18.0,
                    "strength":           strength * 0.95,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.5
                }
            ],
            True,
            setting_key
        )

    def error(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        steps = []

        for index in range(3):
            steps.append({
                "kind":               "tone",
                "tones":              [(92.0, 1.0)],
                "duration_ms":        32.0,
                "strength":           strength * 0.9,
                "waveform":           WaveformType.SQUARE,
                "gaussian_amplitude": 0.4
            })

            if index < 2:
                steps.append({
                    "kind":        "pause",
                    "duration_ms": 38.0
                })

        self.enqueue_sequence(steps, True, setting_key)

    def warning(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(125.0, 1.0)],
                    "duration_ms":        38.0,
                    "strength":           strength * 0.85,
                    "waveform":           WaveformType.SAWTOOTH,
                    "gaussian_amplitude": 0.35
                },
                {
                    "kind":        "pause",
                    "duration_ms": 70.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(115.0, 1.0)],
                    "duration_ms":        45.0,
                    "strength":           strength * 0.85,
                    "waveform":           WaveformType.SAWTOOTH,
                    "gaussian_amplitude": 0.35
                }
            ],
            True,
            setting_key
        )

    def notification(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.enqueue_sequence(
            [
                {
                    "kind":               "tone",
                    "tones":              [(150.0, 1.0)],
                    "duration_ms":        12.0,
                    "strength":           strength * 0.55,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.25
                },
                {
                    "kind":        "pause",
                    "duration_ms": 42.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(180.0, 1.0)],
                    "duration_ms":        12.0,
                    "strength":           strength * 0.75,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.3
                },
                {
                    "kind":        "pause",
                    "duration_ms": 42.0
                },
                {
                    "kind":               "tone",
                    "tones":              [(225.0, 1.0)],
                    "duration_ms":        18.0,
                    "strength":           strength * 0.9,
                    "waveform":           WaveformType.SINE,
                    "gaussian_amplitude": 0.4
                }
            ],
            True,
            setting_key
        )

    # Dynamic & Textured Effects

    def buzz(
            self,
            frequency_hz: float        = 150.0,
            duration_ms:  float        = 120.0,
            strength:     float        = 1.0,
            waveform:     WaveformType = WaveformType.SQUARE,
            setting_key:  str | None   = None
        ) -> None:

        self.play_tone(frequency_hz, duration_ms, strength, waveform, 0.0, setting_key)

    def rumble(
            self,
            frequency_hz: float      = 55.0,
            duration_ms:  float      = 260.0,
            strength:     float      = 1.0,
            setting_key:  str | None = None
        ) -> None:

        self.play_chord(
            [(frequency_hz, 1.0), (frequency_hz * 2.0, 0.45)],
            duration_ms,
            strength,
            WaveformType.SAWTOOTH,
            0.2,
            setting_key
        )

    def purr(
            self,
            duration_ms: float      = 650.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        cycle_ms = 38.0
        cycles   = max(1, int(duration_ms / cycle_ms))
        steps    = []

        for index in range(cycles):
            phase         = (index / max(1, cycles - 1)) * 3.14159
            breath_factor = 0.45 + (0.55 * abs(pow(index % 14 - 7, 2) / 49.0 - 1.0))

            if cycles > 1:
                breath_factor *= 0.65 + (0.35 * (1.0 - abs(phase - 1.57) / 1.57))

            steps.append({
                "kind":               "tone",
                "tones":              [(60.0, 1.0), (120.0, 0.5)],
                "duration_ms":        22.0,
                "strength":           strength * breath_factor,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.15
            })
            steps.append({
                "kind":        "pause",
                "duration_ms": 16.0
            })

        self.enqueue_sequence(steps, True, setting_key)

    def heartbeat(
            self,
            beats:            int        = 2,
            beats_per_minute: float      = 72.0,
            strength:         float      = 1.0,
            setting_key:      str | None = None
        ) -> None:

        beat_period_ms = 60000.0 / max(30.0, beats_per_minute)
        lub_dub_gap_ms = 115.0
        rest_ms        = max(40.0, beat_period_ms - lub_dub_gap_ms - 48.0)
        steps          = []

        for index in range(max(1, beats)):
            steps.append({
                "kind":               "tone",
                "tones":              [(65.0, 1.0)],
                "duration_ms":        26.0,
                "strength":           strength * 0.72,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.4
            })
            steps.append({
                "kind":        "pause",
                "duration_ms": lub_dub_gap_ms
            })
            steps.append({
                "kind":               "tone",
                "tones":              [(88.0, 1.0)],
                "duration_ms":        22.0,
                "strength":           strength,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.58
            })

            if index < beats - 1:
                steps.append({
                    "kind":        "pause",
                    "duration_ms": rest_ms
                })

        self.enqueue_sequence(steps, True, setting_key)

    def spring_bounce(
            self,
            bounces:     int        = 5,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        steps = []

        for index in range(max(1, bounces)):
            decay        = 0.72 ** index
            frequency_hz = 125.0 + (index * 22.0)
            gap_ms       = 115.0 * (0.62 ** index)

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        14.0,
                "strength":           strength * decay,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.45 * decay
            })

            if index < bounces - 1:
                steps.append({
                    "kind":        "pause",
                    "duration_ms": gap_ms
                })

        self.enqueue_sequence(steps, True, setting_key)

    def glissando_up(
            self,
            duration_ms: float      = 220.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_sweep(
            95.0,
            260.0,
            duration_ms,
            strength * 0.45,
            strength,
            WaveformType.SINE,
            True,
            16.0,
            setting_key
        )

    def glissando_down(
            self,
            duration_ms: float      = 220.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        self.play_sweep(
            260.0,
            85.0,
            duration_ms,
            strength,
            strength * 0.35,
            WaveformType.SINE,
            True,
            16.0,
            setting_key
        )

    def glitch(
            self,
            duration_ms: float      = 180.0,
            intensity:   float      = 1.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        waveforms  = (WaveformType.SQUARE, WaveformType.SAWTOOTH, WaveformType.SINE)
        elapsed_ms = 0.0
        steps      = []

        while elapsed_ms < duration_ms:
            burst_ms     = random.uniform(10.0, 22.0)
            frequency_hz = random.uniform(55.0, 320.0)
            burst_power  = strength * random.uniform(0.35, 1.0) * max(0.2, min(1.0, intensity))
            waveform     = random.choice(waveforms)

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        burst_ms,
                "strength":           burst_power,
                "waveform":           waveform,
                "gaussian_amplitude": random.uniform(0.0, 0.5)
            })
            elapsed_ms += burst_ms

            if elapsed_ms < duration_ms:
                pause_ms = random.uniform(2.0, 18.0)
                steps.append({
                    "kind":        "pause",
                    "duration_ms": pause_ms
                })
                elapsed_ms += pause_ms

        self.enqueue_sequence(steps, True, setting_key)

    def shatter(
            self,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        steps = [
            {
                "kind":               "tone",
                "tones":              [(155.0, 1.0), (310.0, 0.6)],
                "duration_ms":        22.0,
                "strength":           strength,
                "waveform":           WaveformType.SQUARE,
                "gaussian_amplitude": 0.8
            }
        ]

        scatter_frequencies = (280.0, 215.0, 170.0, 120.0, 75.0)

        for index, frequency_hz in enumerate(scatter_frequencies):
            decay = 0.72 * (0.78 ** index)
            steps.append({
                "kind":        "pause",
                "duration_ms": 14.0 + (index * 8.0)
            })
            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        12.0,
                "strength":           strength * decay,
                "waveform":           WaveformType.SAWTOOTH,
                "gaussian_amplitude": 0.35 * decay
            })

        self.enqueue_sequence(steps, True, setting_key)

    def portal(
            self,
            duration_ms: float      = 420.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        segment_ms = 20.0
        step_count = max(2, int(duration_ms / segment_ms))
        chunk_ms   = duration_ms / step_count
        steps      = []

        for index in range(step_count):
            progress       = index / (step_count - 1)
            base_frequency = 105.0 * (2.2 ** progress)
            current_power  = strength * (0.4 + (0.6 * (1.0 - abs((progress * 2.0) - 1.0))))

            steps.append({
                "kind":               "tone",
                "tones":              [
                    (base_frequency, 1.0),
                    (base_frequency * 1.5, 0.65),
                    (base_frequency * 2.0, 0.35)
                ],
                "duration_ms":        chunk_ms,
                "strength":           current_power,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.0
            })

        self.enqueue_sequence(steps, True, setting_key)

    def countdown_pulse(
            self,
            steps_count: int        = 3,
            interval_ms: float      = 450.0,
            strength:    float      = 1.0,
            setting_key: str | None = None
        ) -> None:

        steps = []

        for index in range(max(1, steps_count)):
            progress     = index / max(1, steps_count - 1)
            frequency_hz = 130.0 + (70.0 * progress)
            power        = strength * (0.55 + (0.45 * progress))

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        16.0,
                "strength":           power,
                "waveform":           WaveformType.SINE,
                "gaussian_amplitude": 0.4
            })

            if index < steps_count - 1:
                steps.append({
                    "kind":        "pause",
                    "duration_ms": max(20.0, interval_ms - 16.0)
                })

        self.enqueue_sequence(steps, True, setting_key)

    # Musical Playback

    def parse_note_frequency(self, note_name: str) -> float:
        note_offsets = {
            "C":  0,
            "C#": 1,
            "DB": 1,
            "D":  2,
            "D#": 3,
            "EB": 3,
            "E":  4,
            "F":  5,
            "F#": 6,
            "GB": 6,
            "G":  7,
            "G#": 8,
            "AB": 8,
            "A":  9,
            "A#": 10,
            "BB": 10,
            "B":  11
        }

        cleaned = note_name.strip().upper()

        if len(cleaned) < 2:
            raise ValueError(f"Invalid note name: {note_name}")

        pitch_part      = cleaned[:-1]
        octave_part     = int(cleaned[-1])
        semitone_offset = note_offsets[pitch_part]
        midi_number     = ((octave_part + 1) * 12) + semitone_offset

        return 440.0 * (2.0 ** ((midi_number - 69) / 12.0))

    def play_note(
            self,
            note_name:   str,
            duration_ms: float        = 200.0,
            strength:    float        = 1.0,
            waveform:    WaveformType = WaveformType.SINE,
            setting_key: str | None   = None
        ) -> None:

        frequency_hz = self.parse_note_frequency(note_name)
        self.play_tone(frequency_hz, duration_ms, strength, waveform, 0.0, setting_key)

    def play_melody(
            self,
            notes:       list[tuple[str | float, float, float]],
            strength:    float        = 1.0,
            waveform:    WaveformType = WaveformType.SINE,
            setting_key: str | None   = None
        ) -> None:

        steps = []

        for note_value, duration_ms, pause_ms in notes:
            if isinstance(note_value, str):
                frequency_hz = self.parse_note_frequency(note_value)

            else:
                frequency_hz = float(note_value)

            steps.append({
                "kind":               "tone",
                "tones":              [(frequency_hz, 1.0)],
                "duration_ms":        float(duration_ms),
                "strength":           strength,
                "waveform":           waveform,
                "gaussian_amplitude": 0.0
            })

            if pause_ms > 0.0:
                steps.append({
                    "kind":        "pause",
                    "duration_ms": float(pause_ms)
                })

        self.enqueue_sequence(steps, True, setting_key)

ui_haptics = MacHapticController()