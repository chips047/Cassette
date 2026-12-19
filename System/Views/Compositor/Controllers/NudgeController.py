from __future__ import annotations

import copy
import time

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Services import (
    Player,
    ProjectSaver
)

from System.Interface import Timing

class NudgeController(QObject):
    glyphs_nudged          = pyqtSignal(list, bool)
    tooltip_requested      = pyqtSignal(str)
    nudge_action_committed = pyqtSignal(dict, dict, set)
    glyph_property_changed = pyqtSignal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.conductor            = parent
        self.composition          = None
        self.nudge_before_state   = {}
        self.nudge_property_names = set()
        self.last_nudge_sound_at  = 0.0

        self.nudge_commit_timer = Timing.Timer(
            interval    = 220,
            callback    = self.finish_nudge_session,
            single_shot = True,
            parent      = self
        )

    # Lifecycle

    def set_composition(self, composition: ProjectSaver.Composition | None) -> None:
        self.composition = composition

    def cleanup(self) -> None:
        if self.nudge_commit_timer.isActive():
            self.nudge_commit_timer.stop()

        self.nudge_before_state.clear()
        self.nudge_property_names.clear()
        self.last_nudge_sound_at = 0.0
        self.composition         = None

    # Audio Feedback

    def calculate_nudge_pan(self, glyph_ids: list[int]) -> float:
        if not self.composition or not glyph_ids or self.conductor is None:
            return 0.0

        centers = []

        for glyph_id in glyph_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if glyph_data is not None:
                centers.append(float(glyph_data["start"]) + float(glyph_data["duration"]) * 0.5)

        if not centers:
            return 0.0

        return self.conductor.calculate_viewport_pan_for_ms(sum(centers) / float(len(centers)))

    def play_nudge_sound(
            self,
            speed:     float,
            glyph_ids: list[int]
        ) -> None:

        now = time.monotonic()

        if now - self.last_nudge_sound_at < 0.055:
            return

        self.last_nudge_sound_at = now

        Player.ui_player.play_sound(
            name        = "Alerts/Clicks/Toggle3",
            speed       = speed,
            pan         = self.calculate_nudge_pan(glyph_ids),
            setting_key = "other_glyph_sounds"
        )

    # Session Management

    def begin_nudge_session(self, selected_glyph_ids: list[int]) -> None:
        if not self.composition:
            return

        if not self.nudge_before_state:
            self.nudge_before_state = {
                glyph_id: copy.deepcopy(glyph_data)
                for glyph_id in selected_glyph_ids
                if (glyph_data := self.composition.get_glyph(glyph_id)) is not None
            }
            
            self.nudge_property_names.clear()
            self.composition.start_batching()

        self.nudge_commit_timer.start()

    def finish_nudge_session(self) -> None:
        if self.nudge_commit_timer.isActive():
            self.nudge_commit_timer.stop()

        if not self.nudge_before_state or not self.composition:
            self.nudge_before_state.clear()
            self.nudge_property_names.clear()
            return

        before_state   = self.nudge_before_state
        property_names = set(self.nudge_property_names)

        self.nudge_before_state   = {}
        self.nudge_property_names.clear()

        after_state = {
            glyph_id: copy.deepcopy(glyph_data)
            for glyph_id in before_state
            if (glyph_data := self.composition.get_glyph(glyph_id)) is not None
        }

        changed_before = {
            glyph_id: before_state[glyph_id]
            for glyph_id in after_state
            if before_state[glyph_id] != after_state[glyph_id]
        }

        changed_after = {
            glyph_id: after_state[glyph_id]
            for glyph_id in after_state
            if before_state[glyph_id] != after_state[glyph_id]
        }

        try:
            if changed_after:
                self.nudge_action_committed.emit(changed_before, changed_after, property_names)

        finally:
            if self.composition.batching_mode:
                self.composition.stop_batching()

        if not changed_after:
            return

        for property_name in property_names:
            self.glyph_property_changed.emit(property_name)

    # Nudge Operations

    def nudge_horizontal(
            self,
            selected_glyph_ids: list[int],
            delta_ms:           int,
            audio_duration_ms:  float
        ) -> None:

        if not self.composition or not selected_glyph_ids:
            return

        self.begin_nudge_session(selected_glyph_ids)

        moved_glyph_ids = []

        for glyph_id in selected_glyph_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            current_start = glyph_data["start"]
            duration      = glyph_data["duration"]
            new_start     = max(0, current_start + delta_ms)

            if delta_ms > 0 and audio_duration_ms > 0:
                max_start = max(current_start, int(audio_duration_ms) - duration)
                new_start = min(new_start, max_start)

            if new_start == current_start:
                continue

            glyph_data["start"] = int(new_start)
            self.composition.glyphs.mark_dirty(glyph_id)
            moved_glyph_ids.append(glyph_id)

        if not moved_glyph_ids:
            return

        self.nudge_property_names.add("start")
        self.glyphs_nudged.emit(moved_glyph_ids, True)
        self.play_nudge_sound(1.1 if delta_ms > 0 else 0.9, moved_glyph_ids)

    def nudge_duration(
            self,
            selected_glyph_ids: list[int],
            delta_ms:           int,
            audio_duration_ms:  float
        ) -> None:

        if not self.composition or not selected_glyph_ids:
            return

        self.begin_nudge_session(selected_glyph_ids)

        resized_glyph_ids = []

        for glyph_id in selected_glyph_ids:
            glyph_data = self.composition.get_glyph(glyph_id)

            if not glyph_data:
                continue

            current_duration = glyph_data["duration"]
            current_start    = glyph_data["start"]
            new_duration     = max(10, current_duration + delta_ms)

            if delta_ms > 0 and audio_duration_ms > 0:
                max_duration = max(current_duration, int(audio_duration_ms) - current_start)
                new_duration = min(new_duration, max_duration)

            if new_duration == current_duration:
                continue

            glyph_data["duration"] = int(new_duration)
            self.composition.glyphs.mark_dirty(glyph_id)
            resized_glyph_ids.append(glyph_id)

        if not resized_glyph_ids:
            return

        self.nudge_property_names.add("duration")
        self.glyphs_nudged.emit(resized_glyph_ids, True)
        self.play_nudge_sound(1.2 if delta_ms > 0 else 0.8, resized_glyph_ids)