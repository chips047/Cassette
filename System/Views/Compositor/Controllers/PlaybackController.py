from __future__ import annotations

import time

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Interface           import Timing
from System.Common              import Constants
from System.Interface.Animation import LoomEngine

# Playback Controller

class PlaybackController(QObject):
    playhead_moved_ms            = pyqtSignal(float)
    playback_started             = pyqtSignal()
    playback_stopped             = pyqtSignal()
    ruler_scrub_ended            = pyqtSignal()
    playhead_updated_px          = pyqtSignal(float)
    ruler_scrub_started          = pyqtSignal(float)
    ruler_scrub_updated          = pyqtSignal(float)
    syncer_play_requested        = pyqtSignal(float)
    syncer_stop_requested        = pyqtSignal()
    playhead_target_set_px       = pyqtSignal(float, bool)
    playhead_moved_normalized    = pyqtSignal(float)
    visualizer_play_requested    = pyqtSignal(float)
    visualizer_stop_requested    = pyqtSignal()

    def __init__(
            self,
            playback_manager: object,
            parent:           QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.playback_manager = playback_manager

        self.px_per_sec                   = 300.0
        self.total_content_width          = 0.0
        self.current_playhead_px          = 0.0
        self.target_playhead_px           = 0.0

        self.pending_start_position_ms    = 0.0
        self.playhead_start_ms            = 0.0
        self.playhead_start_time          = 0.0
        self.initial_start_position_ms    = 0.0

        self.playhead_tick_connected      = False
        self.is_ruler_scrubbing           = False
        self.scrub_was_playing            = False
        self.ruler_seek_animation_pending = False

        self.delay_timer = Timing.Timer(
            callback    = self.on_delay_finished,
            single_shot = True,
            parent      = self
        )

    # Configuration

    def set_px_per_sec(self, value: float) -> None:
        new_px_per_sec = max(0.001, float(value))

        if new_px_per_sec == self.px_per_sec:
            return

        ratio           = new_px_per_sec / self.px_per_sec
        self.px_per_sec = new_px_per_sec

        if not self.is_ruler_scrubbing:
            self.current_playhead_px *= ratio
            self.target_playhead_px  *= ratio
            self.playhead_target_set_px.emit(self.target_playhead_px, False)

    def set_total_content_width(self, width: float) -> None:
        self.total_content_width = max(0.0, float(width))

    def get_audio_delay_ms(self) -> float:
        return float(Constants.current_settings.get("audio_delay_ms", 0))

    # Position Management

    def get_playhead_position_px(self) -> float:
        return self.current_playhead_px

    def get_target_playhead_position_px(self) -> float:
        return self.target_playhead_px

    def set_playhead_position_px(
            self,
            position_px: float,
            animate:     bool = False
        ) -> None:

        target_position_x        = max(0.0, min(position_px, self.total_content_width))
        self.target_playhead_px  = target_position_x
        self.current_playhead_px = target_position_x

        self.playhead_target_set_px.emit(target_position_x, animate)

        position_ms = (target_position_x / self.px_per_sec) * 1000.0
        self.playhead_moved_ms.emit(position_ms)

        normalized = (target_position_x / self.total_content_width) if self.total_content_width > 0.0 else 0.0
        self.playhead_moved_normalized.emit(normalized)

    def get_playhead_position_ms(self) -> float:
        return (self.current_playhead_px / self.px_per_sec) * 1000.0

    def set_playhead_position_ms(
            self,
            position_ms: float,
            animate:     bool = False
        ) -> None:

        position_px = (position_ms / 1000.0) * self.px_per_sec
        self.set_playhead_position_px(position_px, animate)

    # Ruler Scrubbing

    def begin_ruler_scrub(
            self,
            position_ms:      float,
            animate_playhead: bool = False
        ) -> None:

        target_position_px = (position_ms / 1000.0) * self.px_per_sec
        
        self.ruler_seek_animation_pending = (
            animate_playhead and
            Constants.current_settings.get("playhead_animations", True) and
            abs(target_position_px - self.current_playhead_px) > 1.0
        )

        self.set_playhead_position_ms(position_ms, animate = animate_playhead)

        if self.playback_manager.data is None:
            self.ruler_seek_animation_pending = False
            return

        if self.delay_timer.isActive():
            self.delay_timer.stop()

        self.scrub_was_playing  = self.playback_manager.is_playing
        self.is_ruler_scrubbing = True
        self.ruler_scrub_started.emit(position_ms)
        self.stop_playhead_tracking()

        self.playback_manager.start_scrubbing(position_ms)

    def update_ruler_scrub(self, position_ms: float) -> None:
        if not self.is_ruler_scrubbing:
            return

        self.ruler_seek_animation_pending = False
        self.playback_manager.update_scrubbing(position_ms)
        self.set_playhead_position_ms(position_ms)
        self.ruler_scrub_updated.emit(position_ms)

    def end_ruler_scrub(self) -> None:
        if not self.is_ruler_scrubbing:
            return

        was_playing             = self.scrub_was_playing
        self.is_ruler_scrubbing = False

        self.playback_manager.stop_scrubbing()

        if not was_playing:
            self.stop_playhead_tracking()

        self.ruler_scrub_ended.emit()

    # Playhead Tracking

    def start_playhead_tracking(self) -> None:
        if self.playhead_tick_connected:
            return

        LoomEngine.ui_engine.updated.connect(self.on_playback_position_updated)
        self.playhead_tick_connected = True

    def stop_playhead_tracking(self) -> None:
        if not self.playhead_tick_connected:
            return

        LoomEngine.ui_engine.updated.disconnect(self.on_playback_position_updated)
        self.playhead_tick_connected = False

    def compute_playhead_position_ms(self) -> float:
        if self.playback_manager.is_scrubbing:
            return self.playback_manager.scrub_target_position_ms

        elapsed_sec = time.perf_counter() - self.playhead_start_time
        position_ms = self.playhead_start_ms + (elapsed_sec * 1000.0 * self.playback_manager.speed)
        duration_ms = self.playback_manager.duration_ms

        if duration_ms > 0:
            if self.playback_manager.loop and position_ms >= duration_ms:
                overshoot = position_ms - duration_ms
                speed     = max(0.01, self.playback_manager.speed)

                self.playhead_start_ms   = 0.0
                self.playhead_start_time = time.perf_counter() - (overshoot / (1000.0 * speed))
                position_ms              = overshoot

                self.syncer_play_requested.emit(0.0)
                self.visualizer_play_requested.emit(0.0)

            else:
                position_ms = min(duration_ms, position_ms)

        return max(0.0, position_ms)

    def on_playback_position_updated(self) -> None:
        if (
            self.ruler_seek_animation_pending and
            abs(self.target_playhead_px - self.current_playhead_px) > 0.5
        ):
            return

        self.ruler_seek_animation_pending = False
        position_ms        = self.compute_playhead_position_ms()
        true_position_x_px = (position_ms / 1000.0) * self.px_per_sec

        self.set_playhead_position_px(true_position_x_px)
        self.playhead_updated_px.emit(true_position_x_px)

    def handle_view_synchronized(self) -> None:
        if not self.playback_manager.is_playing or self.is_ruler_scrubbing:
            return

        self.on_playback_position_updated()

    # Playback Control

    def on_playback_state_changed(self, is_playing: bool) -> None:
        if self.is_ruler_scrubbing:
            if self.playback_manager.is_scrubbing:
                return

            self.is_ruler_scrubbing = False

            if not is_playing:
                self.ruler_seek_animation_pending = False
                self.stop_playhead_tracking()
                self.playback_stopped.emit()
                return

            position_ms              = self.playback_manager.scrub_target_position_ms
            self.playhead_start_ms   = position_ms
            self.playhead_start_time = time.perf_counter()

            self.syncer_play_requested.emit(position_ms)
            self.visualizer_play_requested.emit(position_ms)

            self.start_playhead_tracking()
            self.playback_started.emit()
            
            return

        if not is_playing:
            self.stop_playback()
            return

        duration_ms = self.playback_manager.duration_ms

        if duration_ms > 0 and self.get_playhead_position_ms() >= (duration_ms - 50.0):
            self.set_playhead_position_ms(0.0)

        self.initial_start_position_ms = self.get_playhead_position_ms()
        self.start_playback()
        self.playback_started.emit()

    def start_playback(self) -> None:
        if self.delay_timer.isActive():
            self.delay_timer.stop()

        position_ms = self.get_playhead_position_ms()
        delay_ms    = self.get_audio_delay_ms()

        self.pending_start_position_ms = position_ms

        if delay_ms > 0:
            self.delay_timer.setInterval(int(delay_ms))
            self.delay_timer.start()

        else:
            self.on_delay_finished()

    def on_delay_finished(self) -> None:
        position_ms = self.pending_start_position_ms

        self.playhead_start_ms   = position_ms
        self.playhead_start_time = time.perf_counter()

        self.start_playhead_tracking()
        self.syncer_play_requested.emit(position_ms)
        self.visualizer_play_requested.emit(position_ms)

    def stop_playback(self) -> None:
        self.playback_manager.loop = False

        if self.delay_timer.isActive():
            self.delay_timer.stop()

        self.ruler_seek_animation_pending = False
        self.stop_playhead_tracking()

        self.visualizer_stop_requested.emit()
        self.syncer_stop_requested.emit()

        stop_mode = Constants.current_settings.get("playback_stop_mode", "pause")

        if stop_mode == "return":
            self.set_playhead_position_ms(self.initial_start_position_ms)

        else:
            duration_ms = self.playback_manager.duration_ms

            if duration_ms > 0:
                engine_position_ms = self.playback_manager.get_position()
                current_ms         = self.get_playhead_position_ms()

                if engine_position_ms >= (duration_ms - 5.0) or (duration_ms - current_ms) <= 60.0:
                    self.set_playhead_position_ms(duration_ms)

        self.playback_stopped.emit()

    def on_playback_speed_changed(self, speed: float) -> None:
        if not self.playhead_tick_connected:
            return

        self.playhead_start_ms   = self.compute_playhead_position_ms()
        self.playhead_start_time = time.perf_counter()

    # Lifecycle

    def attach_playback_signals(self) -> None:
        self.playback_manager.playback_state_changed.connect(self.on_playback_state_changed)
        self.playback_manager.speed_changed.connect(self.on_playback_speed_changed)

    def suspend_for_unload(self) -> None:
        self.is_ruler_scrubbing = False
        self.scrub_was_playing  = False

        if self.delay_timer.isActive():
            self.delay_timer.stop()

        self.stop_playhead_tracking()

        try:
            self.playback_manager.playback_state_changed.disconnect(self.on_playback_state_changed)

        except (TypeError, RuntimeError):
            pass

        try:
            self.playback_manager.speed_changed.disconnect(self.on_playback_speed_changed)

        except (TypeError, RuntimeError):
            pass

    def cleanup(self) -> None:
        self.suspend_for_unload()
        self.set_playhead_position_px(0.0)