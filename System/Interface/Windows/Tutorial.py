from __future__ import annotations

import time
import platform

from PyQt6.QtCore    import QTimer
from PyQt6.QtGui     import QCloseEvent
from PyQt6.QtWidgets import (
    QWidget,
    QSizePolicy
)

from System.Services import Player
from System.Common   import Constants

from System.Interface import (
    Timing,
    Widgets
)

from System.Interface.Animation import LoomEngine
from System.Interface.Windows   import FloatingWindowGPU

# Tutorial Window

class Tutorial(FloatingWindowGPU):
    def __init__(
            self,
            path:      str,
            conductor: object  | None = None,
            parent:    QWidget | None = None
        ) -> None:

        self.conductor                 = conductor
        self.audio_path                = path
        self.player                    = Player.player

        super().__init__(
            "Tutorial",
            parent                     = parent,
            enable_audioplayer_effects = False
        )

        self.is_torn_down              = False
        self.stage                     = 0
        self.audio_enabled             = False
        self.audio_wind_down_sent      = False

        self.active_signal             = None
        self.active_signal_slot        = None
        self.play_pause_pause_slot     = None
        self.original_set_bank         = None
        self.feedback_connections      = []
        self.loop_watchdog             = None

        self.progress_connections      = []
        self.progress_steps            = {}
        self.progress_total            = 0.0

        self.progress_speed_current    = 0.0
        self.progress_speed_target     = 0.0

        self.vertical_zoom_last        = None

        self.active_cancel_hint_signal = None
        self.active_cancel_hint_slot   = None

        self.driving_speed_until       = 0.0
        self.user_took_speed_control   = False
        self.user_baseline_speed       = 1.0

        self.build_pages()
        self.initialize_ui()
        self.initialize_audio()
        self.setup_feedback_audio()
        self.set_bpm_peak_size(1.02)

        self.player.speed_changed.connect(self.on_external_speed_change)

        if self.conductor is not None:
            self.conductor.speed_control_used.connect(self.on_speed_control_used)
            self.conductor.destroyed.connect(self.on_conductor_destroyed)

        self.make_page()
        self.arm_current_stage()

    # Device Checks

    def is_matrix_device(self) -> bool:
        if self.conductor is None or self.conductor.composition is None:
            return False

        device = Constants.DEVICES.get(self.conductor.composition.model)

        return bool(device and device.is_matrix)

    def total_tracks_count(self) -> int:
        if self.conductor is None:
            return 0

        master_tracks = (
            Constants.MASTER_TRACK_IDENTIFIER,
            Constants.STRIP_MASTER_TRACK_IDENTIFIER
        )

        return len(
            [
                track for track in self.conductor.track_names
                if track not in master_tracks
            ]
        )

    # Pages

    def build_pages(self) -> None:
        command_key = "Cmd" if platform.system() == "Darwin" else "Ctrl"
        is_matrix   = self.is_matrix_device()
        has_banks   = is_matrix and self.total_tracks_count() > 11

        pages_list = [
            {
                "label":      "Welcome to Cassette",
                "text":       "Get ready. We'll learn everything hands - on.",
                "keep_focus": True
            },
            {
                "label": "Play / Pause",
                "text":  "Press `Space` to play the track.",
                "wait":  {"kind": "play_pause"}
            },
            {
                "label": "Loop playback",
                "text":  f"Press `{command_key} + Space` to start looping playback.",
                "wait":  {"kind": "loop_playback"}
            },
            {
                "label": "Placing a glyph",
                "text":  "Press `1` to `9`, `0`, or `Minus` to place a glyph on a track.",
                "wait":  {
                    "kind":  "progress",
                    "steps": [
                        {
                            "identifier": "spawn",
                            "get":        lambda tutorial: tutorial.conductor.glyph_controller.glyph_spawned,
                            "target":     3
                        }
                    ]
                }
            },
            {
                "label": "Mouse spawning",
                "text":  "`Double - click` empty timeline space to place a glyph at the cursor, or click a track label on the left to spawn at the playhead.",
                "wait":  {
                    "kind":  "progress",
                    "steps": [
                        {
                            "identifier": "spawn_mouse",
                            "get":        lambda tutorial: tutorial.conductor.glyph_controller.glyph_spawned,
                            "target":     2
                        }
                    ]
                }
            }
        ]

        if is_matrix:
            pages_list.append(
                {
                    "label":      "Glyph Matrix",
                    "text":       "Each track represents a horizontal row of LEDs from top to bottom.\nTrack `A` is the Master track controlling the entire matrix.",
                    "keep_focus": True
                }
            )

        if has_banks:
            pages_list.append(
                {
                    "label": "Track banks",
                    "text":  "Press `=` (or `Page Up` / `Page Down`) to switch number hotkeys to the next bank of rows.",
                    "wait":  {"kind": "bank"}
                }
            )

        pages_list.extend(
            [
                {
                    "label":    "Switching tracks",
                    "text":     "Press `Up` or `Down` arrow keys to move selected glyphs between tracks.\nIncompatible effects or out - of - range segments adapt automatically.",
                    "bpm_peak": 1.04,
                    "wait":     {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "track",
                                "get":        lambda tutorial: tutorial.conductor.glyph_edit_controller.glyph_property_changed,
                                "predicate":  lambda key: key == "track",
                                "target":     3
                            }
                        ]
                    }
                },
                {
                    "label":    "Nudging position",
                    "text":     "Press `Left` or `Right` arrow keys to nudge selected glyphs along the timeline.",
                    "bpm_peak": 1.04,
                    "wait":     {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "nudge",
                                "get":        lambda tutorial: tutorial.conductor.glyph_edit_controller.glyph_property_changed,
                                "predicate":  lambda key: key == "start",
                                "target":     3
                            }
                        ]
                    }
                },
                {
                    "label":    "Align to playhead",
                    "text":     f"Press `{command_key} + S` to snap selected glyph starts to the playhead, or `{command_key} + E` to snap ends.",
                    "bpm_peak": 1.04,
                    "wait":     {"kind": "align"}
                },
                {
                    "label":       "Duration",
                    "text":        "Press `D` to open the duration editor, or hold `Shift + Left / Right` to stretch.",
                    "bpm_peak":    1.04,
                    "wait":        {
                        "kind":            "signal",
                        "get":             lambda tutorial: tutorial.conductor.glyph_edit_controller.glyph_property_changed,
                        "predicate":       lambda key: key == "duration",
                        "cancel_hint":     "Closed it without typing anything? Press `D` again and just type a number in.",
                        "cancel_hint_key": "duration"
                    }
                },
                {
                    "label":    "Brightness",
                    "text":     "Press `B` for the brightness editor, or nudge it with `[` / `]`.",
                    "bpm_peak": 1.04,
                    "wait":     {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "brightness",
                                "get":        lambda tutorial: tutorial.conductor.glyph_edit_controller.glyph_property_changed,
                                "predicate":  lambda key: key == "brightness",
                                "target":     Constants.COUNT_STAGE_TARGET
                            }
                        ],
                        "cancel_hint":     "Closed the brightness editor empty - handed? No stress - type a number, or just tap `[` / `]` instead.",
                        "cancel_hint_key": "brightness"
                    }
                },
                {
                    "label":        "Speed",
                    "text":         "Press `S` to cycle the playback speed, or use the `button` at the top of window.",
                    "bpm_peak":     1.04,
                    "resume_audio": True,
                    "wait":         {"kind": "speed", "target": Constants.COUNT_STAGE_TARGET}
                },
                {
                    "label":        "Resize or move",
                    "text":         "`Grab` the side of a glyph to resize it, or `hold` its body to move it. Try both.",
                    "bpm_peak":     1.05,
                    "resume_audio": False,
                    "wait":         {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier":     "move",
                                "get":            lambda tutorial: tutorial.conductor.glyph_drag_controller.glyph_moved_or_resized,
                                "predicate":      lambda mode: mode == "move",
                                "target":         1,
                                "live_get":       lambda tutorial: tutorial.conductor.glyph_drag_controller.glyph_drag_progress,
                                "live_predicate": lambda mode, delta_ms: mode == "move",
                                "live_metric":    lambda mode, delta_ms: delta_ms,
                                "live_scale":     Constants.DRAG_PROGRESS_TARGET_MS
                            },
                            {
                                "identifier":     "resize",
                                "get":            lambda tutorial: tutorial.conductor.glyph_drag_controller.glyph_moved_or_resized,
                                "predicate":      lambda mode: mode in ("resize_left", "resize_right"),
                                "target":         1,
                                "live_get":       lambda tutorial: tutorial.conductor.glyph_drag_controller.glyph_drag_progress,
                                "live_predicate": lambda mode, delta_ms: mode in ("resize_left", "resize_right"),
                                "live_metric":    lambda mode, delta_ms: delta_ms,
                                "live_scale":     Constants.DRAG_PROGRESS_TARGET_MS
                            }
                        ]
                    }
                },
                {
                    "label": "Keyframes",
                    "text":  "Keyframes control brightness over time.\n1. `Alt + Click` to add a point.\n2. `Alt + Drag` to move it.\n3. `Alt + Right Click` to delete it.",
                    "wait":  {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "keyframe_add",
                                "get":        lambda tutorial: tutorial.conductor.glyph_fade_controller.glyph_keyframe_action,
                                "predicate":  lambda action: action == "add",
                                "target":     1
                            },
                            {
                                "identifier": "keyframe_move",
                                "get":        lambda tutorial: tutorial.conductor.glyph_fade_controller.glyph_keyframe_action,
                                "predicate":  lambda action: action == "move",
                                "target":     1
                            },
                            {
                                "identifier": "keyframe_delete",
                                "get":        lambda tutorial: tutorial.conductor.glyph_fade_controller.glyph_keyframe_action,
                                "predicate":  lambda action: action == "delete",
                                "target":     1
                            }
                        ]
                    }
                },
                {
                    "label":    "Undo & Redo",
                    "text":     f"Made a mistake? Press `{command_key} + Z` to undo, or `{command_key} + Shift + Z` to redo.",
                    "bpm_peak": 1.04,
                    "wait":     {
                        "kind": "signal",
                        "get":  lambda tutorial: tutorial.conductor.keyboard_controller.undo_requested
                    }
                },
                {
                    "label": "Deleting a glyph",
                    "text":  "Select a glyph and press `Del` or `Backspace` to delete it.",
                    "wait":  {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "delete",
                                "get":        lambda tutorial: tutorial.conductor.glyph_controller.glyph_deleted,
                                "target":     3
                            }
                        ]
                    }
                },
                {
                    "label": "Horizontal zoom",
                    "text":  f"Use `{command_key} + Plus / Minus`, or pinch on a trackpad, to zoom horizontally.",
                    "wait":  {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "zoom",
                                "get":        lambda tutorial: tutorial.conductor.zoom_changed,
                                "amount":     lambda magnitude: magnitude,
                                "target":     self.zoom_stage_target()
                            }
                        ]
                    }
                },
                {
                    "label": "Vertical zoom",
                    "text":  f"Hold `{command_key} + Shift` and scroll `Wheel` (or press `{command_key} + Shift + +/-`) to scale track heights. `{command_key} + Shift + 0` resets.",
                    "wait":  {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "vertical_zoom",
                                "get":        lambda tutorial: tutorial.conductor.scale_controller.vertical_scale_changed,
                                "amount":     lambda value: self.vertical_zoom_delta(value),
                                "target":     0.4
                            }
                        ]
                    }
                },
                {
                    "label":    "Zoom to fit",
                    "text":     "Press `F` to fit the whole timeline in view, or `Shift + F` to zoom straight to selected glyphs.",
                    "bpm_peak": 1.04,
                    "wait":     {"kind": "zoom_fit_selection"}
                },
                {
                    "label":    "Select all",
                    "text":     f"Press `{command_key} + A` to select all glyphs on the timeline.",
                    "bpm_peak": 1.04,
                    "wait":     {
                        "kind": "signal",
                        "get":  lambda tutorial: tutorial.conductor.keyboard_controller.select_all_requested
                    }
                },
                {
                    "label": "Context menu",
                    "text":  "Click `Right Mouse Button` on a glyph to open the context menu.",
                    "wait":  {
                        "kind": "signal",
                        "get":  lambda tutorial: tutorial.conductor.context_menu_opened
                    }
                },
                {
                    "label": "Applying an effect",
                    "text":  "Right - click a glyph, choose an effect in the `Effect` submenu, and click `Apply` to attach it.",
                    "wait":  {
                        "kind": "signal",
                        "get":  lambda tutorial: tutorial.conductor.context_menu_controller.apply_effect_requested
                    }
                }
            ]
        )

        if is_matrix:
            pages_list.append(
                {
                    "label":       "Matrix Segment Editor",
                    "text":        "Press `Shift + S` on a glyph to open the Matrix Segment Editor.\nPaint with LMB, erase with RMB, dim with Wheel, or drop an image. Pick a custom pattern and click `Apply`.",
                    "cancel_hint": "Closed without picking segments? Press `Shift + S` and choose a custom pattern before clicking Apply.",
                    "wait":        {
                        "kind":            "custom_segments",
                        "cancel_hint":     "Closed without picking segments? Press `Shift + S` and choose a custom pattern before clicking Apply.",
                        "cancel_hint_key": "segments"
                    }
                }
            )

        else:
            pages_list.append(
                {
                    "label":       "Segment Editor",
                    "text":        "Press `Shift + S` on a segmented glyph to open the Segment Editor.\nToggle segments or dim with Wheel. Pick a custom pattern and click `Apply`.",
                    "cancel_hint": "Closed without picking segments? Press `Shift + S` and choose a custom pattern before clicking Apply.",
                    "wait":        {
                        "kind":            "custom_segments",
                        "cancel_hint":     "Closed without picking segments? Press `Shift + S` and choose a custom pattern before clicking Apply.",
                        "cancel_hint_key": "segments"
                    }
                }
            )

        pages_list.append(
            {
                "label": "Shifting segments",
                "text":  "Press `Alt + Left` or `Alt + Right` arrow keys to shift your active segments along the track.",
                "wait":  {
                    "kind":  "progress",
                    "steps": [
                        {
                            "identifier": "shift_segments",
                            "get":        lambda tutorial: tutorial.conductor.keyboard_controller.shift_segments_requested,
                            "target":     2
                        }
                    ]
                }
            }
        )

        if is_matrix:
            pages_list.append(
                {
                    "label":      "2D Matrix Effects",
                    "text":       "Right - click a glyph on track `A` to apply full - matrix 2D effects.",
                    "keep_focus": True
                }
            )

        pages_list.extend(
            [
                {
                    "label": "Playhead",
                    "text":  "Press on the waveform to set the playback position.",
                    "wait":  {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "playhead",
                                "get":        lambda tutorial: tutorial.conductor.playhead.playhead_pressed,
                                "target":     Constants.PLAYHEAD_MOVE_TARGET
                            }
                        ]
                    }
                },
                {
                    "label": "Scrolling",
                    "text":  "Use `Wheel` to scroll horizontally, `Shift + Wheel` to scroll vertically.",
                    "wait":  {
                        "kind":  "progress",
                        "steps": [
                            {
                                "identifier": "scroll",
                                "get":        lambda tutorial: tutorial.conductor.content_scrolled,
                                "amount":     lambda magnitude: magnitude,
                                "target":     Constants.SCROLL_TARGET_PX
                            }
                        ]
                    }
                },
                {
                    "label":        "Visualizator",
                    "text":         "Drag the visualizator with `Left Mouse Button` to move it. Scroll `Wheel` over it to resize it.",
                    "resume_audio": True,
                    "keep_focus":   True
                },
                {
                    "label":      "Effects - Stacking",
                    "text":       "Combine effects by stacking glyphs on the same track. Double - click an overlapping glyph to expand the stack.",
                    "keep_focus": True
                },
                {
                    "label":      "Navigation",
                    "text":       "Click `Eject` to go back to the main menu whenever you like.",
                    "keep_focus": True
                },
                {
                    "label":      "Shall we?",
                    "text":       "Now, try yourself in glyphtones creation.",
                    "keep_focus": True
                }
            ]
        )

        self.pages     = pages_list
        self.max_stage = len(self.pages)

    # Layout Sizing

    def zoom_stage_target(self) -> float:
        if self.conductor is not None:
            zoom_step = float(self.conductor.scroll_controller.zoom_step)
            return zoom_step * 25.0

        zoom_step = 20 * (Constants.current_settings["zoom_step_percent"] / 100.0)
        return zoom_step * 25.0

    def vertical_zoom_delta(self, current_zoom: float) -> float:
        last                    = self.vertical_zoom_last
        self.vertical_zoom_last = current_zoom

        if last is None:
            return 0.0

        return abs(current_zoom - last)

    # User Interface

    def initialize_ui(self) -> None:
        self.text_label = Widgets.DescriptionLabel("Hello.")
        self.text_label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        self.text_label.setMinimumWidth(340)

        self.progress_bar = Widgets.TutorialProgressBar()
        self.progress_bar.setVisible(False)

        self.next_button = Widgets.NothingButton("Next?")
        self.next_button.clicked.connect(self.next_button_callback)

        self.skip_button = Widgets.ConfirmButton("Skip tutorial", "Press again to confirm")
        self.skip_button.confirmed.connect(self.skip_tutorial)

        self.content_layout.addWidget(self.text_label)
        self.content_layout.addWidget(self.progress_bar)
        self.content_layout.addWidget(self.skip_button)
        self.content_layout.addWidget(self.next_button)

    def make_page(self) -> None:
        self.return_focus_to_tutorial()

        if not (0 <= self.stage < self.max_stage):
            return

        page = self.pages[self.stage]
        self.title_label.setText(page["label"])

        text = page["text"]

        if page.get("wait"):
            text = f"{text}\n\nDo it now to continue."

        self.text_label.setText(text)
        self.next_button.setVisible(self.is_next_button_stage())

        QTimer.singleShot(0, self.adjustSize)

        if not page.get("keep_focus"):
            QTimer.singleShot(1500, self.return_focus_to_main_window)

    def is_next_button_stage(self) -> bool:
        if not (0 <= self.stage < self.max_stage):
            return False

        return not self.pages[self.stage].get("wait")

    # Focus Management

    def return_focus_to_main_window(self) -> None:
        window = self.conductor.window()

        window.activateWindow()
        window.raise_()

    def return_focus_to_tutorial(self) -> None:
        window = self.window()

        window.activateWindow()
        window.raise_()

    # Progression

    def next_button_callback(self) -> None:
        self.advance_stage()

    def advance_stage(self) -> None:
        self.disarm_current_stage()

        self.stage += 1
        self.animation_random_rotate()

        if self.stage >= self.max_stage:
            self.finish_tutorial()
            return

        self.make_page()
        self.arm_current_stage()

        resume_audio = self.pages[self.stage].get("resume_audio")

        if resume_audio is None:
            self.play_page_transition_pulse()
            return

        if resume_audio:
            self.resume_tutorial_audio()
            return

        self.stop_tutorial_audio()

    def finish_tutorial(self) -> None:
        if self.player.is_playing:
            self.player.reset_effects(duration_ms = 400, reset_speed = False, reset_volume = True)
        
        else:
            self.stop_tutorial_audio()
            self.apply_cycle_button_speed()
            self.player.reset_effects(duration_ms = 0, reset_speed = False, reset_volume = True)

        self.on_ok()

    def skip_tutorial(self) -> None:
        self.text_label.setText("Hm, good luck.")
        self.disarm_current_stage()
        self.finish_tutorial()

    def on_action_completed(self) -> None:
        self.advance_stage()

    # Stage Waiting

    def current_page_wait(self) -> dict | None:
        if not (0 <= self.stage < self.max_stage):
            return None

        return self.pages[self.stage].get("wait")

    def arm_current_stage(self) -> None:
        if self.conductor is None:
            return

        wait = self.current_page_wait()

        if not wait:
            return

        self.arm_dialog_cancel_hint(wait)

        if wait["kind"] == "play_pause":
            self.arm_play_pause_stage()
            return

        if wait["kind"] == "loop_playback":
            self.arm_loop_playback_stage()
            return

        if wait["kind"] == "speed":
            self.arm_speed_stage(wait)
            return

        if wait["kind"] == "align":
            self.arm_any_signal_stage(
                self.conductor.keyboard_controller.align_glyph_starts_requested,
                self.conductor.keyboard_controller.align_glyph_ends_requested
            )
            
            return

        if wait["kind"] == "zoom_fit_selection":
            self.arm_any_signal_stage(
                self.conductor.keyboard_controller.zoom_fit_requested,
                self.conductor.keyboard_controller.zoom_selection_requested
            )

            return

        if wait["kind"] == "bank":
            self.arm_bank_stage()
            return

        if wait["kind"] == "custom_segments":
            self.arm_custom_segments_stage(wait)
            return

        if wait["kind"] == "progress":
            self.arm_progress_stage(wait["steps"])
            return

        signal    = wait["get"](self)
        predicate = wait.get("predicate")

        def slot(*arguments: object) -> None:
            if predicate and not predicate(*arguments):
                return

            self.on_action_completed()

        signal.connect(slot)

        self.active_signal      = signal
        self.active_signal_slot = slot

    def arm_progress_stage(self, steps: list) -> None:
        self.progress_steps = {
            step["identifier"]: {
                "current":   0.0,
                "target":    float(step.get("target", 1)),
                "live_last": None
            }
            for step in steps
        }

        self.progress_total = sum(entry["target"] for entry in self.progress_steps.values())

        self.progress_bar.set_total(self.progress_total)
        self.progress_bar.set_completed(0.0)
        self.progress_bar.setVisible(True)

        self.vertical_zoom_last     = None

        for step in steps:
            self.arm_progress_completion_signal(step)
            self.arm_progress_live_signal(step)

    def arm_progress_completion_signal(self, step: dict) -> None:
        signal     = step["get"](self)
        predicate  = step.get("predicate")
        identifier = step["identifier"]

        default_amount  = (lambda *arguments: 0.0) if step.get("live_get") else (lambda *arguments: 1.0)
        amount_function = step.get("amount", default_amount)

        def slot(
                *arguments:      object,
                predicate:       object | None = predicate,
                amount_function: object        = amount_function,
                identifier:      str           = identifier
            ) -> None:

            if predicate and not predicate(*arguments):
                return

            entry            = self.progress_steps[identifier]
            entry["current"] = min(entry["target"], entry["current"] + amount_function(*arguments))

            self.update_progress_display()

            if all(step_entry["current"] >= step_entry["target"] for step_entry in self.progress_steps.values()):
                self.on_action_completed()

        signal.connect(slot)
        self.progress_connections.append((signal, slot))

    def arm_progress_live_signal(self, step: dict) -> None:
        live_get = step.get("live_get")

        if live_get is None:
            return

        signal         = live_get(self)
        live_predicate = step.get("live_predicate")
        live_function  = step["live_metric"]
        live_scale     = step.get("live_scale", 1.0)
        identifier     = step["identifier"]

        def slot(
                *arguments:     object,
                live_predicate: object | None = live_predicate,
                live_function:  object        = live_function,
                live_scale:     float         = live_scale,
                identifier:     str           = identifier
            ) -> None:

            if live_predicate and not live_predicate(*arguments):
                return

            entry     = self.progress_steps[identifier]
            raw_value = live_function(*arguments)
            last      = entry["live_last"]

            entry["live_last"] = raw_value

            if last is None:
                return

            traveled         = abs(raw_value - last) / live_scale
            entry["current"] = min(entry["target"], entry["current"] + traveled)

            self.update_progress_display()

        signal.connect(slot)
        self.progress_connections.append((signal, slot))

    def update_progress_display(self) -> None:
        self.progress_bar.set_completed(sum(entry["current"] for entry in self.progress_steps.values()))

    def arm_speed_stage(self, wait: dict) -> None:
        self.progress_speed_current = 0.0
        self.progress_speed_target  = float(wait.get("target", Constants.COUNT_STAGE_TARGET))

        self.progress_bar.set_total(self.progress_speed_target)
        self.progress_bar.set_completed(0.0)
        self.progress_bar.setVisible(True)

    def arm_any_signal_stage(self, *signals: object) -> None:
        def slot(*arguments: object) -> None:
            for signal in signals:
                self.safe_disconnect(signal, slot)

            self.on_action_completed()

        for signal in signals:
            signal.connect(slot)
            self.progress_connections.append((signal, slot))
    
    def arm_bank_stage(self) -> None:
        if self.conductor is None or self.conductor.keyboard_controller is None:
            return

        self.original_set_bank = self.conductor.keyboard_controller.set_bank

        def wrapped_set_bank(bank_index: int) -> None:
            self.disarm_bank_stage()
            self.conductor.keyboard_controller.set_bank(bank_index)
            self.on_action_completed()

        self.conductor.keyboard_controller.set_bank = wrapped_set_bank

    def disarm_bank_stage(self) -> None:
        if self.original_set_bank is None:
            return

        if self.conductor is not None and self.conductor.keyboard_controller is not None:
            self.conductor.keyboard_controller.set_bank = self.original_set_bank

        self.original_set_bank = None

    def arm_custom_segments_stage(self, wait: dict) -> None:
        signal = self.conductor.context_menu_controller.apply_segments_requested

        def slot(
                selected_ids: list,
                segments:     list,
                *arguments:   object
            ) -> None:

            has_active = any(level > 0.0 for level in segments)
            all_full   = all(level >= 0.999 for level in segments)
            is_custom  = has_active and not all_full

            if not is_custom:
                self.return_focus_to_tutorial()
                QTimer.singleShot(0, self.adjustSize)
                QTimer.singleShot(1500, self.return_focus_to_main_window)

                base_text = self.pages[self.stage]["text"]
                self.text_label.setText(
                    f"{base_text}\n\nDo it now to continue.\n\n"
                    "Select a few segments, but not all of them, to create a custom pattern."
                )

                return

            self.safe_disconnect(signal, slot)
            self.on_action_completed()

        signal.connect(slot)
        self.active_signal      = signal
        self.active_signal_slot = slot

    def arm_dialog_cancel_hint(self, wait: dict) -> None:
        hint = wait.get("cancel_hint")

        if not hint or self.conductor is None:
            return

        expected_key = wait.get("cancel_hint_key")

        def slot(key: str) -> None:
            if expected_key and key != expected_key:
                return

            if not (0 <= self.stage < self.max_stage):
                return

            self.return_focus_to_tutorial()

            QTimer.singleShot(0, self.adjustSize)
            QTimer.singleShot(1500, self.return_focus_to_main_window)

            base_text = self.pages[self.stage]["text"]
            self.text_label.setText(f"{base_text}\n\nDo it now to continue.\n\n{hint}")

        self.conductor.dialog_cancelled.connect(slot)

        self.active_cancel_hint_signal = self.conductor.dialog_cancelled
        self.active_cancel_hint_slot   = slot

    def disarm_current_stage(self) -> None:
        self.disarm_bank_stage()

        if self.active_signal is not None:
            self.safe_disconnect(self.active_signal, self.active_signal_slot)

        self.active_signal      = None
        self.active_signal_slot = None

        for signal, slot in self.progress_connections:
            self.safe_disconnect(signal, slot)

        self.progress_connections = []
        self.progress_steps       = {}
        self.progress_bar.setVisible(False)

        self.progress_speed_current = 0.0
        self.progress_speed_target  = 0.0

        if self.active_cancel_hint_signal is not None:
            self.safe_disconnect(self.active_cancel_hint_signal, self.active_cancel_hint_slot)

        self.active_cancel_hint_signal = None
        self.active_cancel_hint_slot   = None

        self.disarm_play_pause_watch()

    @staticmethod
    def safe_disconnect(signal: object, slot: object) -> None:
        try:
            signal.disconnect(slot)

        except (TypeError, RuntimeError):
            pass

    # Playback Control

    def prepare_playback_for_pickup(self) -> None:
        self.disarm_play_pause_watch()

        if self.player.is_playing:
            self.animate_speed(
                0.0,
                duration_ms = Constants.PLAY_PAUSE_STOP_RAMP_MS,
                on_finish   = self.finish_prepare_pickup
            )

            return

        self.finish_prepare_pickup()

    def finish_prepare_pickup(self) -> None:
        self.player.stop()

    def arm_play_pause_stage(self) -> None:
        self.prepare_playback_for_pickup()

        def slot(started: bool) -> None:
            if not started:
                return

            self.safe_disconnect(self.player.playback_state_changed, slot)

            self.active_signal      = None
            self.active_signal_slot = None

            self.on_play_pause_started()

        self.player.playback_state_changed.connect(slot)

        self.active_signal      = self.player.playback_state_changed
        self.active_signal_slot = slot

    def arm_loop_playback_stage(self) -> None:
        self.prepare_playback_for_pickup()

        def slot(started: bool) -> None:
            if not started or not self.player.loop:
                return

            self.safe_disconnect(self.player.playback_state_changed, slot)

            self.active_signal      = None
            self.active_signal_slot = None

            self.on_loop_playback_started()

        self.player.playback_state_changed.connect(slot)

        self.active_signal      = self.player.playback_state_changed
        self.active_signal_slot = slot

    def on_loop_playback_started(self) -> None:
        self.return_focus_to_tutorial()
        self.text_label.setText("Loop playback active. Peak.")

        def finish_loop() -> None:
            self.player.stop()
            self.player.loop = False
            self.on_action_completed()

        QTimer.singleShot(1000, finish_loop)

    def on_play_pause_started(self) -> None:
        self.return_focus_to_tutorial()
        self.text_label.setText(Constants.PLAY_PAUSE_GOOD_TEXT)

        baseline = self.target_speed_baseline()

        self.driving_speed_until = time.monotonic() + 5.0
        self.player.speed_property.set_base(0.0)

        sequence_finished = False

        def finish_play_pause_sequence() -> None:
            nonlocal sequence_finished

            if sequence_finished:
                return

            sequence_finished = True
            self.disarm_play_pause_watch()

            def complete_stop() -> None:
                self.player.stop()
                self.player.speed_property.set_base(baseline)
                self.on_action_completed()

            if self.player.is_playing:
                self.animate_speed(
                    0.0,
                    duration_ms = Constants.PLAY_PAUSE_STOP_RAMP_MS,
                    easing      = LoomEngine.Easing.ease_out_quad,
                    on_finish   = complete_stop
                )

                return

            complete_stop()

        def early_pause_slot(started: bool) -> None:
            if started:
                return

            finish_play_pause_sequence()

        self.player.playback_state_changed.connect(early_pause_slot)
        self.play_pause_pause_slot = early_pause_slot

        def on_hold_finished() -> None:
            if sequence_finished or self.play_pause_pause_slot is not early_pause_slot:
                return

            finish_play_pause_sequence()

        def on_ramp_up_finished() -> None:
            if sequence_finished or self.play_pause_pause_slot is not early_pause_slot:
                return

            remaining_ms = max(0.0, self.player.duration_ms - self.player.get_position())
            hold_ms      = min(float(Constants.PLAY_PAUSE_HOLD_MS), max(200.0, remaining_ms - float(Constants.PLAY_PAUSE_STOP_RAMP_MS)))

            QTimer.singleShot(int(hold_ms), on_hold_finished)

        self.animate_speed(
            baseline,
            duration_ms = Constants.PLAY_PAUSE_ACCEL_RAMP_MS,
            easing      = LoomEngine.Easing.ease_out_quad,
            on_finish   = on_ramp_up_finished
        )

    def disarm_play_pause_watch(self) -> None:
        if self.play_pause_pause_slot is None:
            return

        self.safe_disconnect(self.player.playback_state_changed, self.play_pause_pause_slot)
        self.play_pause_pause_slot = None

    def on_external_speed_change(self, new_speed: float) -> None:
        if time.monotonic() < self.driving_speed_until:
            return

        if new_speed <= 0.05:
            return

        self.user_took_speed_control = True
        self.user_baseline_speed     = new_speed

    def on_speed_control_used(self) -> None:
        wait = self.current_page_wait()

        if not wait or wait["kind"] != "speed":
            return

        self.progress_speed_current = min(self.progress_speed_target, self.progress_speed_current + 1.0)
        self.progress_bar.set_completed(self.progress_speed_current)

        if self.progress_speed_current >= self.progress_speed_target:
            self.on_action_completed()

    def target_speed_baseline(self) -> float:
        if self.is_next_button_stage() and self.stage > 0:
            return 1.0

        if self.user_took_speed_control:
            return self.user_baseline_speed

        return Constants.BASELINE_SPEED

    def apply_cycle_button_speed(self) -> None:
        if self.player.is_playing:
            return

        if self.conductor is None or self.conductor.parent() is None:
            return

        button       = self.conductor.parent().playspeed_button
        button_value = button.get_current_value()
        target_speed = float(button_value() if callable(button_value) else button_value)

        self.player.speed_property.set_base(target_speed)
        self.player.set_speed(target_speed)

    def animate_speed(
            self,
            value:       float,
            duration_ms: int           = 0,
            on_finish:   object | None = None,
            **keywords:  object
        ) -> None:

        guard_until              = time.monotonic() + (duration_ms / 1000.0) + 0.05
        self.driving_speed_until = max(self.driving_speed_until, guard_until)

        self.player.set_speed(
            value,
            duration_ms,
            on_finish = on_finish,
            **keywords
        )

    # Audio Control

    def initialize_audio(self) -> None:
        self.player.load_audio(self.audio_path)

        self.audio_enabled = self.player.duration_ms >= Constants.MIN_AUDIO_MS

        if not self.audio_enabled:
            return

        self.animate_speed(0.0)

        self.player.play()
        self.update_stage_audio_effects(is_ducked = True)

        self.animate_speed(self.target_speed_baseline(), Constants.INTRO_RAMP_MS)

        self.loop_watchdog = Timing.Timer(
            interval   = Constants.LOOP_WATCHDOG_MS,
            callback   = self.check_audio_loop,
            parent     = self,
            auto_start = True
        )

    def check_audio_loop(self) -> None:
        if not self.player.is_playing:
            return

        remaining = self.player.duration_ms - self.player.get_position()

        if remaining > Constants.LOOP_GUARD_MS:
            return

        self.player.set_volume(0.0, 120)

        QTimer.singleShot(120, self.restart_loop)

    def restart_loop(self) -> None:
        if self.is_torn_down:
            return

        self.player.play(0.0)
        self.player.set_volume(1.0, 220)

    def teardown(self) -> None:
        if self.is_torn_down:
            return

        self.is_torn_down = True

        self.disarm_current_stage()
        self.disconnect_feedback_audio()
        self.safe_disconnect(self.player.speed_changed, self.on_external_speed_change)

        self.player.loop = False

        if self.loop_watchdog is not None:
            self.loop_watchdog.stop()

        if self.player.is_stopping:
            self.player.stop()

        if not self.player.is_playing:
            self.stop_tutorial_audio()
            self.apply_cycle_button_speed()

        self.player.reset_effects(duration_ms = 0, reset_speed = False, reset_volume = True)

        if self.conductor is not None:
            self.safe_disconnect(self.conductor.destroyed, self.on_conductor_destroyed)
            self.safe_disconnect(self.conductor.speed_control_used, self.on_speed_control_used)

        self.conductor = None

    def update_stage_audio_effects(self, is_ducked: bool = False) -> None:
        if not self.audio_enabled:
            return

        total_stages  = max(1, self.max_stage - 1)
        progress      = min(1.0, max(0.0, self.stage / total_stages))

        min_frequency = 280.0
        max_frequency = 16000.0
        frequency     = min_frequency * ((max_frequency / min_frequency) ** progress)

        base_mix      = max(0.0, 0.95 * (1.0 - progress))
        filter_mix    = min(1.0, base_mix + 0.15) if is_ducked else base_mix

        self.player.set_passes(
            [frequency],
            q           = Constants.UNDERWATER_Q,
            mix         = filter_mix,
            duration_ms = Constants.RELEASE_RAMP_MS
        )

    def release_stage_effects(self) -> None:
        if not self.audio_enabled:
            return

        page = self.pages[self.stage] if 0 <= self.stage < self.max_stage else {}
        wait = page.get("wait")
        peak = page.get("bpm_peak")

        if peak:
            self.set_bpm_peak_size(peak)

        if wait and wait["kind"] in ("play_pause", "loop_playback"):
            return

        baseline = self.target_speed_baseline()
        self.animate_speed(baseline, Constants.RELEASE_RAMP_MS)

        self.update_stage_audio_effects(is_ducked = bool(wait))

    def resume_tutorial_audio(self) -> None:
        if not self.audio_enabled:
            return

        self.audio_wind_down_sent = False

        page  = self.pages[self.stage] if 0 <= self.stage < self.max_stage else {}
        peak  = page.get("bpm_peak", 1.02)
        speed = self.target_speed_baseline()

        self.set_bpm_peak_size(peak)

        resume_position_ms = self.conductor.get_playhead_position_ms()

        self.animate_speed(0.0)
        self.player.play(resume_position_ms)

        self.player.set_volume(0.0)
        self.player.set_volume(1.0, Constants.RESUME_AUDIO_RAMP_MS)

        self.animate_speed(speed, Constants.RESUME_AUDIO_RAMP_MS)
        self.update_stage_audio_effects(is_ducked = False)

    def stop_tutorial_audio(self) -> None:
        if self.audio_wind_down_sent:
            return

        self.audio_wind_down_sent = True

        baseline = self.target_speed_baseline()

        def finish_stop() -> None:
            self.player.stop()
            self.player.speed_property.set_base(baseline)

        if self.player.is_playing:
            self.animate_speed(0.0, Constants.PLAY_PAUSE_STOP_RAMP_MS, on_finish = finish_stop)
            return

        finish_stop()

    def play_page_transition_pulse(self) -> None:
        if not self.audio_enabled:
            return

        wait = self.current_page_wait()

        if wait and wait["kind"] in ("play_pause", "loop_playback"):
            return

        baseline = self.target_speed_baseline()

        def pulse_up() -> None:
            self.animate_speed(baseline, Constants.PAGE_PULSE_UP_MS, on_finish = self.release_stage_effects)

        self.animate_speed(Constants.PAGE_PULSE_SPEED, Constants.PAGE_PULSE_DOWN_MS, on_finish = pulse_up)

    def setup_feedback_audio(self) -> None:
        if not self.audio_enabled:
            return

        glyph_controller      = self.conductor.glyph_controller
        glyph_drag_controller = self.conductor.glyph_drag_controller
        glyph_edit_controller = self.conductor.glyph_edit_controller

        for signal in (
            glyph_controller.glyph_spawned,
            glyph_controller.glyph_deleted,
            glyph_drag_controller.glyph_moved_or_resized,
            glyph_edit_controller.glyph_property_changed
        ):
            signal.connect(self.underwater_blip)
            self.feedback_connections.append(signal)

    def disconnect_feedback_audio(self) -> None:
        for signal in self.feedback_connections:
            self.safe_disconnect(signal, self.underwater_blip)

        self.feedback_connections = []

    def underwater_blip(self, *arguments: object) -> None:
        if not self.audio_enabled:
            return

        self.player.set_passes(
            [Constants.UNDERWATER_FREQUENCY_HZ],
            q           = Constants.UNDERWATER_Q,
            mix         = 1.0,
            duration_ms = 0
        )

        self.update_stage_audio_effects(is_ducked = bool(self.current_page_wait()))

    # Teardown

    def on_conductor_destroyed(self, *arguments: object) -> None:
        self.teardown()
        self.close()

    def eject_close(self) -> None:
        self.text_label.setText("Oh well, see ya.")
        self.close()

    # Events

    def closeEvent(self, event: QCloseEvent) -> None:
        Constants.current_settings.set_value("_tutorial_shown", True)

        self.teardown()
        super().closeEvent(event)