from __future__ import annotations

import time
import random

from collections import deque

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

# History Controller

class HistoryController(QObject):
    undo_performed    = pyqtSignal(str)
    redo_performed    = pyqtSignal(str)
    history_changed   = pyqtSignal()
    tooltip_requested = pyqtSignal(str)

    maximum_history   = 1000

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.undo_stack        = []
        self.redo_stack        = []
        self.is_processing     = False
        self.undo_redo_history = deque(maxlen = 10)

    # State Queries

    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    # Stack Management

    def push_action(self, action: object) -> None:
        is_modify_noop = (
            hasattr(action, "glyphs_before_modify") and
            hasattr(action, "glyphs_after_modify") and
            action.glyphs_before_modify == action.glyphs_after_modify
        )

        if is_modify_noop:
            return

        self.undo_stack.append(action)
        self.redo_stack.clear()

        if len(self.undo_stack) > self.maximum_history:
            self.undo_stack.pop(0)

        self.history_changed.emit()

    def undo(self) -> None:
        if not self.undo_stack:
            self.tooltip_requested.emit("Nothing to undo.")
            return

        is_ping_pong = self.check_indecisive_ping_pong("undo")

        if self.is_processing:
            return

        self.is_processing = True

        try:
            action = self.undo_stack.pop()
            action.undo()
            self.redo_stack.append(action)
            self.history_changed.emit()

            if not is_ping_pong:
                description = action.get_description()
                self.undo_performed.emit(description)
                self.tooltip_requested.emit(f"Undo {description}")

        finally:
            self.is_processing = False

    def redo(self) -> None:
        if not self.redo_stack:
            self.tooltip_requested.emit("Nothing to redo.")
            return

        is_ping_pong = self.check_indecisive_ping_pong("redo")

        if self.is_processing:
            return

        self.is_processing = True

        try:
            action = self.redo_stack.pop()
            action.redo()
            self.undo_stack.append(action)
            self.history_changed.emit()

            if not is_ping_pong:
                description = action.get_description()
                self.redo_performed.emit(description)
                self.tooltip_requested.emit(f"Redo {description}")

        finally:
            self.is_processing = False

    def clear(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.undo_redo_history.clear()
        self.history_changed.emit()

    # Heuristics

    def check_indecisive_ping_pong(self, action_name: str) -> bool:
        current_time = time.monotonic()
        self.undo_redo_history.append((current_time, action_name))

        recent_actions = [
            action
            for timestamp, action in self.undo_redo_history
            if current_time - timestamp < 3.0
        ]

        if len(recent_actions) >= 5:
            sequence = recent_actions[-5:]

            if sequence in (
                ["undo", "redo", "undo", "redo", "undo"],
                ["redo", "undo", "redo", "undo", "redo"]
            ):
                self.undo_redo_history.clear()

                phrases = [
                    "Bro.",
                    "Please stop.",
                    "Make up your mind.",
                    "They both look good.",
                    "I will ban Undo keybind.",
                    "I don't like the amount of my movement."
                ]

                self.tooltip_requested.emit(random.choice(phrases))
                return True

        return False