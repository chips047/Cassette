from __future__ import annotations

import math
import time
import random

from PyQt6.QtGui import (
    QShortcut,
    QKeySequence
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QObject,
    pyqtSignal
)

from System.Common            import Constants
from System.Services          import Player
from System.Interface.Windows import ErrorWindow

# Keyboard Controller

class KeyboardController(QObject):
    bank_changed                   = pyqtSignal(int)
    cut_requested                  = pyqtSignal()
    undo_requested                 = pyqtSignal()
    redo_requested                 = pyqtSignal()
    copy_requested                 = pyqtSignal()
    paste_requested                = pyqtSignal()
    delete_requested               = pyqtSignal()
    escape_requested               = pyqtSignal()
    tooltip_requested              = pyqtSignal(str)
    zoom_fit_requested             = pyqtSignal()
    duplicate_requested            = pyqtSignal()
    select_all_requested           = pyqtSignal()
    speed_cycle_requested          = pyqtSignal()
    select_track_requested         = pyqtSignal()
    effect_cycle_requested         = pyqtSignal()
    nudge_session_finished         = pyqtSignal()
    vertical_refusal_reset         = pyqtSignal()
    vertical_zoom_requested        = pyqtSignal(float)
    move_track_up_requested        = pyqtSignal()
    navigate_glyph_requested       = pyqtSignal(int)
    zoom_selection_requested       = pyqtSignal()
    shift_segments_requested       = pyqtSignal(int)
    shift_matrix_rows_requested   = pyqtSignal(int)
    scale_matrix_glyphs_requested = pyqtSignal(int)
    nudge_duration_requested       = pyqtSignal(int)
    duration_dialog_requested      = pyqtSignal()
    move_track_down_requested      = pyqtSignal()
    horizontal_zoom_requested      = pyqtSignal(float)
    segments_dialog_requested      = pyqtSignal()
    nudge_horizontal_requested     = pyqtSignal(int)
    align_glyph_ends_requested     = pyqtSignal()
    brightness_dialog_requested    = pyqtSignal()
    brightness_adjust_requested    = pyqtSignal(int)
    spawn_track_glyph_requested    = pyqtSignal(str)
    play_pause_toggle_requested    = pyqtSignal(bool)
    align_glyph_starts_requested   = pyqtSignal()
    vertical_zoom_reset_requested  = pyqtSignal()
    playhead_manual_jump_requested = pyqtSignal(float, str, str)
    playhead_manual_move_requested = pyqtSignal(int)

    def __init__(
            self,
            target_widget: QObject,
            parent:        QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.target_widget      = target_widget
        self.current_bank_index = 0
        self.bank_mode_active   = False
        self.shortcuts          = []
        self.track_names        = []
        self.has_selection      = False
        self.is_playing         = False

        self.space_press_times  = []
        self.ee_active          = False

        self.target_widget.installEventFilter(self)

        self.setup_hotkeys()

    # Track Environment

    def set_environment(
            self,
            track_names:   list[str],
            has_selection: bool,
            is_playing:    bool
        ) -> None:

        self.track_names   = track_names
        self.has_selection = has_selection
        self.is_playing    = is_playing

    # Banks

    def total_banks(self) -> int:
        numbered_tracks = self.get_numbered_tracks()

        if len(numbered_tracks) <= 11:
            return 1

        return max(1, int(math.ceil(len(numbered_tracks) / 10.0)))

    def cycle_bank(self) -> None:
        total = self.total_banks()

        if total <= 1:
            return

        self.bank_mode_active = True
        self.set_bank((self.current_bank_index + 1) % total)

    def next_bank(self) -> None:
        total = self.total_banks()

        if total <= 1:
            return

        self.bank_mode_active = True
        self.set_bank((self.current_bank_index + 1) % total)

    def previous_bank(self) -> None:
        total = self.total_banks()

        if total <= 1:
            return

        self.bank_mode_active = True
        self.set_bank((self.current_bank_index - 1) % total)

    def set_bank(self, bank_index: int) -> None:
        self.bank_mode_active   = True
        self.current_bank_index = bank_index

        numbered_tracks = self.get_numbered_tracks()
        total_numbered  = len(numbered_tracks)
        start_number    = bank_index * 10 + 1
        end_number      = min(total_numbered, (bank_index + 1) * 10)

        Player.ui_player.play_sound("Controls/Selector/Page")
        self.tooltip_requested.emit(f"Bank {bank_index + 1}: Tracks {start_number} -- {end_number}")
        self.bank_changed.emit(bank_index)

    def is_master_track_name(self, track_name: str) -> bool:
        return track_name in (
            Constants.MASTER_TRACK_IDENTIFIER,
            Constants.STRIP_MASTER_TRACK_IDENTIFIER
        )

    def get_numbered_tracks(self) -> list[str]:
        return [
            track for track in self.track_names
            if not self.is_master_track_name(track)
        ]

    def is_track_dimmed(self, track_name: str) -> bool:
        if not self.bank_mode_active:
            return False

        if self.is_master_track_name(track_name):
            return False

        numbered_tracks = self.get_numbered_tracks()

        if len(numbered_tracks) <= 11 or track_name not in numbered_tracks:
            return False

        track_index = numbered_tracks.index(track_name)
        bank_start  = self.current_bank_index * 10
        bank_end    = bank_start + 10

        return not (bank_start <= track_index < bank_end or track_index == bank_start + 10)

    def get_key_hint_for_track(self, track_name: str) -> str | None:
        if not self.bank_mode_active:
            return None

        if self.is_master_track_name(track_name):
            return None

        numbered_tracks = self.get_numbered_tracks()

        if len(numbered_tracks) <= 11 or track_name not in numbered_tracks:
            return None

        track_index = numbered_tracks.index(track_name)
        bank_start  = self.current_bank_index * 10
        bank_end    = bank_start + 10

        digit_labels = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]

        if bank_start <= track_index < bank_end:
            return digit_labels[track_index - bank_start]

        if track_index == bank_start + 10:
            return "-"

        return None

    def get_track_for_key(self, key: Qt.Key) -> str | None:
        if key == Qt.Key.Key_A:
            return Constants.MASTER_TRACK_IDENTIFIER

        if key == Qt.Key.Key_G:
            if Constants.STRIP_MASTER_TRACK_IDENTIFIER in self.track_names:
                return Constants.STRIP_MASTER_TRACK_IDENTIFIER

            return None

        numbered_tracks = self.get_numbered_tracks()
        total_numbered  = len(numbered_tracks)

        digit_slots = {
            Qt.Key.Key_1:     0,
            Qt.Key.Key_2:     1,
            Qt.Key.Key_3:     2,
            Qt.Key.Key_4:     3,
            Qt.Key.Key_5:     4,
            Qt.Key.Key_6:     5,
            Qt.Key.Key_7:     6,
            Qt.Key.Key_8:     7,
            Qt.Key.Key_9:     8,
            Qt.Key.Key_0:     9,
            Qt.Key.Key_Minus: 10
        }

        if key not in digit_slots:
            return None

        slot_offset = digit_slots[key]

        if total_numbered <= 11:
            return numbered_tracks[slot_offset] if slot_offset < total_numbered else None

        target_index = self.current_bank_index * 10 + slot_offset

        return numbered_tracks[target_index] if target_index < total_numbered else None

    # Hotkey Binding

    def bind(
            self,
            key:         QKeySequence | Qt.Key | int,
            action:      object,
            auto_repeat: bool = True
        ) -> None:

        shortcut = QShortcut(QKeySequence(key), self.target_widget)
        shortcut.setAutoRepeat(auto_repeat)
        shortcut.activated.connect(action)

        self.shortcuts.append(shortcut)

    def setup_hotkeys(self) -> None:
        zoom_step = 10 * (Constants.current_settings["zoom_step_percent"] / 100.0)

        base_shortcuts = [
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Z,                                         self.undo_requested.emit,                                                                             True),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Y,                                         self.redo_requested.emit,                                                                             True),
            (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_Z,     self.redo_requested.emit,                                                                             True),

            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_C,                                         self.copy_requested.emit,                                                                             False),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_V,                                         self.paste_requested.emit,                                                                            True),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_X,                                         self.cut_requested.emit,                                                                              False),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_D,                                         self.handle_duplicate,                                                                                False),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_E,                                         self.handle_align_glyph_ends,                                                                         False),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_S,                                         self.handle_align_glyph_starts,                                                                       False),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Left,                                      lambda: self.handle_navigate_glyph(-1),                                                               False),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Right,                                     lambda: self.handle_navigate_glyph(1),                                                                False),

            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_A,                                         self.handle_select_all,                                                                               False),
            (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_A,     self.handle_select_track,                                                                             False),

            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Equal,                                     lambda: self.horizontal_zoom_requested.emit(zoom_step * 5.0),                                         True),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Minus,                                     lambda: self.horizontal_zoom_requested.emit(-zoom_step * 5.0),                                        True),

            (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_Equal, lambda: self.vertical_zoom_requested.emit(0.05),                                                      True),
            (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_Minus, lambda: self.vertical_zoom_requested.emit(-0.05),                                                     True),
            (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_0,     self.vertical_zoom_reset_requested.emit,                                                              False),

            (Qt.Key.Key_Equal,                                                                           self.cycle_bank,                                                                                      False),
            (Qt.Key.Key_PageDown,                                                                        self.next_bank,                                                                                       False),
            (Qt.Key.Key_PageUp,                                                                          self.previous_bank,                                                                                   False),

            (Qt.Key.Key_F,                                                                               self.handle_zoom_fit,                                                                                 False),
            (Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_F,                                           self.handle_zoom_selection,                                                                           False),

            (Qt.Key.Key_Up,                                                                              self.handle_move_track_up,                                                                            True),
            (Qt.Key.Key_Down,                                                                            self.handle_move_track_down,                                                                          True),

            (Qt.Key.Key_Space,                                                                           lambda: self.handle_playback_toggle(False),                                                           False),
            (Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Space,                                     lambda: self.handle_playback_toggle(True),                                                            False),
            (Qt.Key.Key_Left,                                                                            self.handle_arrow_left,                                                                               True),
            (Qt.Key.Key_Right,                                                                           self.handle_arrow_right,                                                                              True),
            (Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_Left,                                        self.handle_shift_arrow_left,                                                                         True),
            (Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_Right,                                       self.handle_shift_arrow_right,                                                                        True),
            (Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Left,                                          lambda: self.shift_segments_requested.emit(-1),                                                       True),
            (Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Right,                                         lambda: self.shift_segments_requested.emit(1),                                                        True),
            (Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Up,                                            lambda: self.shift_matrix_rows_requested.emit(-1),                                                    True),
            (Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Down,                                          lambda: self.shift_matrix_rows_requested.emit(1),                                                     True),
            (Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Equal,                                         lambda: self.scale_matrix_glyphs_requested.emit(1),                                                  True),
            (Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Minus,                                         lambda: self.scale_matrix_glyphs_requested.emit(-1),                                                 True),
            (Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_S,                                           self.segments_dialog_requested.emit,                                                                  False),

            (Qt.Key.Key_Delete,                                                                          self.handle_deletion,                                                                                 True),
            (Qt.Key.Key_Backspace,                                                                       self.handle_deletion,                                                                                 True),

            (Qt.Key.Key_S,                                                                               self.speed_cycle_requested.emit,                                                                      False),
            (Qt.Key.Key_E,                                                                               self.effect_cycle_requested.emit,                                                                     False),
            (Qt.Key.Key_B,                                                                               self.open_brightness_editor,                                                                          False),
            (Qt.Key.Key_D,                                                                               self.open_duration_editor,                                                                            False),
            (Qt.Key.Key_BracketLeft,                                                                     lambda: self.adjust_brightness_by_step(-1),                                                           True),
            (Qt.Key.Key_BracketRight,                                                                    lambda: self.adjust_brightness_by_step(1),                                                            True),

            (Qt.Key.Key_Escape,                                                                          self.escape_requested.emit,                                                                           False),

            (Qt.Key.Key_Home,                                                                            lambda: self.playhead_manual_jump_requested.emit(0.0, "Controls/Playhead/Forward", "playhead_home"),  False),
            (Qt.Key.Key_End,                                                                             lambda: self.playhead_manual_jump_requested.emit(-1.0, "Controls/Playhead/Backward", "playhead_end"), False)
        ]

        for key_combination, callback, auto_repeat in base_shortcuts:
            self.bind(
                key_combination,
                callback,
                auto_repeat = auto_repeat
            )

        track_keys = [
            Qt.Key.Key_A,
            Qt.Key.Key_G,
            Qt.Key.Key_1,
            Qt.Key.Key_2,
            Qt.Key.Key_3,
            Qt.Key.Key_4,
            Qt.Key.Key_5,
            Qt.Key.Key_6,
            Qt.Key.Key_7,
            Qt.Key.Key_8,
            Qt.Key.Key_9,
            Qt.Key.Key_0,
            Qt.Key.Key_Minus
        ]

        for key in track_keys:
            self.bind(
                key,
                lambda key_code = key: self.spawn_track_glyph_requested.emit(self.get_track_for_key(key_code) or ""),
                auto_repeat = False
            )

        self.bind(
            Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_A,
            lambda: self.spawn_track_glyph_requested.emit(
                Constants.STRIP_MASTER_TRACK_IDENTIFIER
                if Constants.STRIP_MASTER_TRACK_IDENTIFIER in self.track_names
                else ""
            ),
            auto_repeat = False
        )

    # Action Handlers

    def handle_arrow_left(self) -> None:
        if self.has_selection:
            step = int(Constants.current_settings.get("glyph_nudge_step_ms", 10))
            self.nudge_horizontal_requested.emit(-step)
            return

        increment = int(Constants.current_settings.get("arrow_increment", 1))
        self.playhead_manual_move_requested.emit(-increment)

    def handle_arrow_right(self) -> None:
        if self.has_selection:
            step = int(Constants.current_settings.get("glyph_nudge_step_ms", 10))
            self.nudge_horizontal_requested.emit(step)
            return

        increment = int(Constants.current_settings.get("arrow_increment", 1))
        self.playhead_manual_move_requested.emit(increment)

    def handle_shift_arrow_left(self) -> None:
        if self.has_selection:
            step = int(Constants.current_settings.get("glyph_nudge_step_ms", 10))
            self.nudge_duration_requested.emit(-step)
            return

        increment = int(Constants.current_settings.get("arrow_increment", 1)) * 10
        self.playhead_manual_move_requested.emit(-increment)

    def handle_shift_arrow_right(self) -> None:
        if self.has_selection:
            step = int(Constants.current_settings.get("glyph_nudge_step_ms", 10))
            self.nudge_duration_requested.emit(step)
            return

        increment = int(Constants.current_settings.get("arrow_increment", 1)) * 10
        self.playhead_manual_move_requested.emit(increment)

    def handle_deletion(self) -> None:
        if not self.has_selection:
            return

        self.delete_requested.emit()

    def handle_move_track_up(self) -> None:
        if not self.ensure_selection("warning_move_track"):
            return

        self.move_track_up_requested.emit()

    def handle_move_track_down(self) -> None:
        if not self.ensure_selection("warning_move_track"):
            return

        self.move_track_down_requested.emit()

    def handle_duplicate(self) -> None:
        if not self.ensure_selection("warning_duplicate"):
            return

        self.duplicate_requested.emit()

    def handle_zoom_selection(self) -> None:
        if not self.ensure_selection("warning_zoom_selection"):
            return

        self.zoom_selection_requested.emit()

    def handle_zoom_fit(self) -> None:
        self.zoom_fit_requested.emit()

    def handle_align_glyph_ends(self) -> None:
        if not self.ensure_selection("warning_align_ends"):
            return

        self.align_glyph_ends_requested.emit()

    def handle_align_glyph_starts(self) -> None:
        if not self.ensure_selection("warning_align_starts"):
            return

        self.align_glyph_starts_requested.emit()

    def open_brightness_editor(self) -> None:
        if not self.ensure_selection("warning_brightness"):
            return

        self.brightness_dialog_requested.emit()

    def open_duration_editor(self) -> None:
        if not self.ensure_selection("warning_duration"):
            return

        self.duration_dialog_requested.emit()

    def adjust_brightness_by_step(self, direction_factor: int) -> None:
        if not self.ensure_selection("warning_brightness"):
            return

        step = int(Constants.current_settings.get("brightness_step", 5))
        self.brightness_adjust_requested.emit(direction_factor * step)

    def ensure_selection(self, lock_tag: str = "warning") -> bool:
        if not self.has_selection:
            Player.ui_player.play_sound(
                name     = f"Alerts/Warnings/Warning{random.randint(1, 4)}",
                lock_tag = lock_tag
            )
            self.tooltip_requested.emit("No glyphs selected.")
            return False

        return True

    def handle_navigate_glyph(self, direction: int) -> None:
        if self.is_playing:
            return

        self.navigate_glyph_requested.emit(direction)

    def handle_select_all(self) -> None:
        if self.is_playing:
            return

        self.select_all_requested.emit()

    def handle_select_track(self) -> None:
        if self.is_playing:
            return

        self.select_track_requested.emit()

    def handle_playback_toggle(self, loop_mode: bool) -> None:
        current_time           = time.time()
        
        self.space_press_times = [
            press_time
            for press_time in self.space_press_times
            if current_time - press_time <= 1.5
        ]

        self.space_press_times.append(current_time)

        if len(self.space_press_times) >= 10:
            if not self.ee_active:
                self.ee_active = True
                self.space_press_times.clear()

                if self.is_playing:
                    self.play_pause_toggle_requested.emit(False)

                try:
                    ErrorWindow("Uhm", "Why?").exec()

                finally:
                    self.ee_active = False
                    self.space_press_times.clear()

            return

        self.play_pause_toggle_requested.emit(loop_mode)

    # Event Filter

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if event.type() == QEvent.Type.KeyRelease and not event.isAutoRepeat():
            key_code = event.key()

            if key_code == Qt.Key.Key_Home:
                Player.ui_player.release_sound("playhead_home")

            elif key_code == Qt.Key.Key_End:
                Player.ui_player.release_sound("playhead_end")

            elif key_code == Qt.Key.Key_B:
                Player.ui_player.release_sound("warning_brightness")

            elif key_code == Qt.Key.Key_D:
                Player.ui_player.release_sound("warning_duration")
                Player.ui_player.release_sound("warning_duplicate")

            elif key_code in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                Player.ui_player.release_sound("glyph_deletion")

            elif key_code in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                Player.ui_player.release_sound("warning_move_track")
                self.vertical_refusal_reset.emit()

            elif key_code in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight):
                Player.ui_player.release_sound("warning_brightness")

            elif key_code == Qt.Key.Key_F:
                Player.ui_player.release_sound("warning_zoom_selection")
                Player.ui_player.release_sound("warning_already_zoomed")

            elif key_code == Qt.Key.Key_S:
                Player.ui_player.release_sound("warning_segments")

            elif key_code in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                self.nudge_session_finished.emit()

        return super().eventFilter(watched, event)

    # Cleanup

    def cleanup(self) -> None:
        self.target_widget.removeEventFilter(self)

        for shortcut in self.shortcuts:
            shortcut.activated.disconnect()
            shortcut.deleteLater()

        self.shortcuts.clear()