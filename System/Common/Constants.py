from __future__ import annotations

import os
import sys
import json
import getpass

from pathlib import Path
from loguru  import logger

from PyQt6.QtGui import QGuiApplication

from System.Common import Utils

from System.Devices import (
    DEVICES,
    PORT_MAPS,
    make_ranges,
    DeviceConfig,
    NUMBER_TO_CODE,
    MasterTrackMode,
    MASTER_TRACK_IDENTIFIER,
    STRIP_MASTER_TRACK_IDENTIFIER
)

# Settings Controller

current_settings = Utils.SettingsController("chips047", "Cassette")

def get_default_value(parameters: dict[str, object]) -> int | float | str | bool | None:
    element_type = parameters["type"]

    if element_type == "selector":
        options_map = parameters["map"]
        default_key = parameters["default"]

        return options_map[default_key]

    return parameters["default"]

def validate_checkbox(current_value: object, default_value: object) -> tuple[bool, object]:
    if not isinstance(current_value, bool):
        return True, default_value
    
    return False, current_value

def validate_slider(
    current_value: object,
    default_value: object,
    parameters:    dict[str, object],
) -> tuple[bool, object]:
    
    min_value = parameters["min"]
    max_value = parameters["max"]
    step_value = parameters.get("step", 1)

    if isinstance(current_value, bool) or not isinstance(current_value, (int, float)):
        return True, default_value

    if current_value < min_value or current_value > max_value:
        return True, default_value

    if step_value > 1 and (current_value - min_value) % step_value != 0:
        snapped_steps = round((current_value - min_value) / step_value)
        snapped_value = max(min_value, min(max_value, min_value + snapped_steps * step_value))

        return True, snapped_value

    return False, current_value

def validate_selector(
    current_value: object,
    default_value: object,
    parameters:    dict[str, object],
) -> tuple[bool, object]:
    
    options_map = parameters["map"]
    matched_value = None

    for option_title, option_value in options_map.items():
        if Utils.values_match(current_value, option_value) or Utils.values_match(current_value, option_title):
            matched_value = option_value
            break

    if matched_value is None:
        return True, default_value

    if current_value != matched_value:
        return True, matched_value

    return False, current_value

def validate_delay_setup(current_value: object, default_value: object) -> tuple[bool, object]:
    if isinstance(current_value, bool) or not isinstance(current_value, (int, float)):
        return True, default_value
    
    return False, current_value

def repair_parameter(parameters: dict[str, object], settings: object) -> bool:
    key = parameters["key"]
    element_type = parameters["type"]

    current_value = current_settings.get(key)
    default_value = get_default_value(parameters)

    needs_repair = False
    repaired_value = current_value

    if element_type in ("checkbox", "tutorial_reset"):
        needs_repair, repaired_value = validate_checkbox(current_value, default_value)
    
    elif element_type == "slider":
        needs_repair, repaired_value = validate_slider(current_value, default_value, parameters)
    
    elif element_type == "selector":
        needs_repair, repaired_value = validate_selector(current_value, default_value, parameters)
    
    elif element_type == "delay_setup":
        needs_repair, repaired_value = validate_delay_setup(current_value, default_value)

    if needs_repair:
        current_settings.data[key] = repaired_value
        settings.setValue(key, repaired_value)

        return True

    return False

def validate_and_repair_settings(setting_components: dict[str, list[dict[str, object]]]) -> None:
    settings = current_settings.instance
    settings_repaired = False

    for components in setting_components.values():
        for parameters in components:
            if repair_parameter(parameters, settings):
                settings_repaired = True

    if settings_repaired:
        settings.sync()
        logger.warning("Repaired invalid or unaligned settings in chips047/Cassette")

def load_settings() -> None:
    current_settings.load()
    validate_and_repair_settings(SettingsDict())

    logger.debug("Loaded and verified settings from chips047/Cassette")

def prepare_default_settings(setting_components: dict[str, list]) -> None:
    settings      = current_settings.instance
    existing_keys = set(settings.allKeys())
    new_keys      = set()

    for components in setting_components.values():
        for parameters in components:
            key = parameters["key"]
            new_keys.add(key)

            if key in existing_keys:
                continue

            default_value = get_default_value(parameters)

            if default_value is not None:
                settings.setValue(key, default_value)

    for key in (existing_keys - new_keys):
        if key.startswith("_"):
            continue

        settings.remove(key)

    settings.sync()
    validate_and_repair_settings(setting_components)

    logger.success("Default settings prepared and synced.")

# About Window + Updates

CHECK_SWAY_FREQUENCY                 = 5.5
CHECK_SWAY_AMPLITUDE_YAW             = 8.0
CHECK_SWAY_AMPLITUDE_PITCH           = 2.5
CHECK_SWAY_AMPLITUDE_ROLL            = 1.5

FORWARD_DELAY_BUTTONS_OUT_MS         = 100
FORWARD_DELAY_TEXT_OUT_MS            = 265
FORWARD_DELAY_MODEL_PULSE_MS         = 400
FORWARD_DELAY_ACCELERATION_MS        = 700
FORWARD_DELAY_HIGH_SPEED_MS          = 1100
FORWARD_DELAY_IRIDESCENCE_MS         = 1100
FORWARD_DELAY_DECELERATION_MS        = 1690
FORWARD_DELAY_UPDATE_IN_MS           = 1670
FORWARD_DELAY_FINISH_SPIN_MS         = 2400

FORWARD_DURATION_BUTTONS_OUT_MS      = 120
FORWARD_DURATION_TEXT_OUT_MS         = 120
FORWARD_DURATION_TITLE_OUT_MS        = 120
FORWARD_DURATION_MODEL_PULSE_MS      = 200
FORWARD_DURATION_ACCELERATION_MS     = 400
FORWARD_DURATION_HIGH_SPEED_MS       = 590
FORWARD_DURATION_IRIDESCENCE_MS      = 450
FORWARD_DURATION_DECELERATION_MS     = 500
FORWARD_DURATION_SMEAR_OUT_MS        = 400
FORWARD_DURATION_TITLE_IN_MS         = 300
FORWARD_DURATION_INFO_IN_MS          = 350
FORWARD_DURATION_BUTTONS_IN_MS       = 350

FORWARD_TARGET_SCALE                 = 1.05
FORWARD_SPIN_STAGE_ONE_DEGREES       = 1080.0
FORWARD_SPIN_STAGE_TWO_DEGREES       = 2520.0
FORWARD_SPIN_FINAL_DEGREES           = 3600.0

REVERSE_DELAY_UPDATE_OUT_MS          = 100
REVERSE_DELAY_MODEL_SCALE_MS         = 300
REVERSE_DELAY_ACCELERATION_MS        = 500
REVERSE_DELAY_HIGH_SPEED_MS          = 900
REVERSE_DELAY_IRIDESCENCE_OUT_MS     = 700
REVERSE_DELAY_DECELERATION_MS        = 1200
REVERSE_DELAY_ABOUT_IN_MS            = 1600
REVERSE_DELAY_FINISH_SPIN_MS         = 1900

REVERSE_DELAY_BUTTONS_OUT_MS         = 100
REVERSE_DELAY_TEXT_OUT_MS            = 265

REVERSE_DURATION_BUTTONS_OUT_MS      = 120
REVERSE_DURATION_TEXT_OUT_MS         = 120
REVERSE_DURATION_TITLE_OUT_MS        = 120

REVERSE_DURATION_UPDATE_OUT_MS       = 120
REVERSE_DURATION_TITLE_OUT_MS        = 120
REVERSE_DURATION_MODEL_SCALE_MS      = 300
REVERSE_DURATION_ACCELERATION_MS     = 400
REVERSE_DURATION_HIGH_SPEED_MS       = 300
REVERSE_DURATION_IRIDESCENCE_MS      = 400
REVERSE_DURATION_DECELERATION_MS     = 780
REVERSE_DURATION_SMEAR_OUT_MS        = 480
REVERSE_DURATION_TITLE_IN_MS         = 300
REVERSE_DURATION_ABOUT_IN_MS         = 350
REVERSE_DURATION_BUTTONS_IN_MS       = 350

REVERSE_SPIN_STAGE_ONE_DEGREES       = 1080.0
REVERSE_SPIN_STAGE_TWO_DEGREES       = 1800.0
REVERSE_SPIN_FINAL_DEGREES           = 2880.0

FORWARD_DURATION_MODEL_SCALE_BACK_MS = 350

FORWARD_DELAY_ENABLE_BUTTONS_MS      = 2130
REVERSE_DELAY_ENABLE_BUTTONS_MS      = 2130

STATUS_BAR_DEFAULT = f"Cassette {open(Utils.get_resource_path('version')).read()}"

# Selectors

CORNER_RADIUS = 12

# Delay Setupper

METRONOME_BPM      = 120

WARMUP_TAP_COUNT   = 3
REQUIRED_TAP_COUNT = 6

TOO_FAST_TEXTS     = [
    "Too fast",
    "Slow down",
    "Too quick",
    "Ease up"
]

BEAT_TEXTS         = [
    "Tap",
    "More",
    "Even more",
    "Click",
    "Press",
    "Yo",
    "Good",
    "Perfect"
]

# Project Menu

WRONG_FILE_TEXTS = [
    "Uhhm, no.",
    "Huh?",
    "How do I read that?",
    "That's not music.",
    "I only eat audio and video files.",
    "Nice try, but no.",
    "Wrong tape.",
    "Maybe try a .wav?"
]

# Track Cards

FLIP_DURATION_MS = 340

# Deletion Animation

DELETION_FADE_IN_DURATION_MS  = 70
DELETION_HOLD_DURATION_MS     = 260
DELETION_FADE_OUT_DURATION_MS = 200

# Button Glitch

GLITCH_STEP_MS = 38

EMPTY_MESSAGES = [
    "FATALERROR",
    "SYSTEM_FAILURE",
    "CRITICAL_MISS",
    "NULL_POINTER",
    "VOID_DATA"
]

# Textboxes

MEGALOVANIA_NOTE_SPEEDS = {
    "0": 0.7127,
    "1": 0.8000,
    "2": 0.8980,
    "3": 0.9514,
    "4": 1.0679,
    "5": 1.1314,
    "6": 1.1986,
    "7": 1.4254,
    "8": 1.6000,
    "9": 1.9027
}

COCKS = {
    1: (
        "A small dick. You just typed a small dick. What the fuck are you doing?",
        "Microscopic. Genuinely impressive in the wrong direction.",
        "Shorter than my poop."
    ),
    
    2: (
        "Bro. You have spent your time to type a... dick. Dick in the searchbox.",
        "Below average. Shortie.",
        "Still not much to write home about.",
        "Shortie."
    ),
    
    3: (
        "Now we're talking. A respectable, median - sized dick.",
        "Solid effort.",
        "Confidence looks good on you.",
    ),
    
    4: (
        "Someone's feeling good about themselves.",
        "Bold. Statistically improbable, but bold.",
    ),
    
    5: (
        "Five. FIVE. Centimeters.",
        "You've fully left the realm of anatomy and entered fantasy."
    )
}

GIANT_COCKS = (
    "y̶̠̓o̶̗͐u̸̡͐ ̴̙͘d̷͙͝ị̴̈d̶͇̾ ̸̜̕n̷̙̈o̸̠͝t̴̬̒ ̶̙͘n̷̙̈ë̴̗́ë̷̠́d̶͇̾ ̸̜̕t̷̬̒ḧ̷̙ï̴̈s̸̠͝ ̴̙͘m̶̠̓ü̷̗c̸̡͐h̴̙͘",
    "t̶̠̓h̶̗͐ë̸̡͐ ̴̙͘s̷͙͝ë̴̈ȧ̶r̴̬̒c̷̙̈h̸͝ ̴̙͘b̶̠̓o̷̗x̸̡͐ ̴̙͘c̷͙͝ä̴̈ṅ̶n̴̬̒ö̷̙t̸fn̴̙͘",
    "1̸͓̈́̌̂̚1̸͔̼̭̙̲́̑0̵͎̕͟",
    "Longer than the Cassette's creator body height. Still shorter than his... Uhm. PEGI - 16."
)

RANDOM_TITLES = (
    "CYCLE",
    "BREAK",
    "THE",
    "BREx000",
    "stop",
    "the",
    "cycle",
    "b̷̦͓̞͛̾̊ŕ̷̮͝e̶̟͚͎̠̓̉a̶̙̓́̓̅k̴̥̎̋́͝ ̸̤̈̉̓̽͠t̷̹̞̼̹͗͂͋h̵̺̓̔͛̏ȩ̸͙̝̏͝ ̴̨̦̌͑͋̐c̶̠̙̻̔y̴̡̢̧̠̝͝c̴̡̛͓̬̝̈́͆l̵͚̗̦̺̂͝͠e̴̅͗͟",
    "TERMINATE",
    "1̸͓̈́̌̂̚0̸͔̼̭̙̲́̑7̵͎̕͟",
    "108",
    "1̷̡̽̄͛0̷̧͍̞̺̃͂͛̓9̸̧̖̮̝͐̈̂̏͡",
    "∞",
    "STAND DOWN",
    "HORIZON DID NOT LIE",
    "FIX IT"
)

# Glyphs

SIZE_ANIMATION_REFERENCE_PX = 220.0

# Star Rate

STAR_COUNT     = 5
STAR_SPACING   = 46.0
OUTER_RADIUS   = 14.0
LEFT_MARGIN_PX = 24.0

# Keybind Popup

SHAKE_RADIUS_PX      = 3.0
SHAKE_SMOOTHING_S    = 0.12
SHAKE_FREQUENCIES_HZ = (2.3, 5.1, 2.9, 4.3)
MORPH_DURATION_MS    = 320
FADE_IN_DURATION_MS  = 110
FADE_OUT_DURATION_MS = 160
ANCHOR_GAP_PX        = 8
BORDER_WIDTH_PX      = 1.2

# Compositor

DEFAULT_DURATION             = 100
DEFAULT_BRIGHTNESS           = 100

# Scroll and Zoom

PINCH_ZOOM_SENSITIVITY       = 400.0
USER_SCROLL_IDLE_TIMEOUT     = 150

# Cassette Close

EXIT_FADE_BASE_MS            = 3000
EXIT_EFFECTS_DELAY_MS        = 1700
EXIT_CLOSE_SOUND_DURATION_MS = 1500
NO_AUDIO_EXIT_DELAY_MS       = 1800
ENTRY_VERTICAL_OFFSET_PX     = 150

# Tutorial

UNDERWATER_FREQUENCY_HZ      = 550.0
UNDERWATER_Q                 = 0.9
UNDERWATER_BLIP_MS           = 260

MIN_AUDIO_MS                 = 30000.0
LOOP_GUARD_MS                = 220.0
LOOP_WATCHDOG_MS             = 150

BASELINE_SPEED               = 1.0
INTRO_RAMP_MS                = 2600
RELEASE_RAMP_MS              = 900

PAGE_PULSE_SPEED             = 0.8
PAGE_PULSE_DOWN_MS           = 120
PAGE_PULSE_UP_MS             = 160

PLAY_PAUSE_ACCEL_RAMP_MS     = 320
PLAY_PAUSE_HOLD_MS           = 1400
PLAY_PAUSE_STOP_RAMP_MS      = 400
PLAY_PAUSE_TEXT_HOLD_MS      = 1600

PLAY_PAUSE_GOOD_TEXT = (
    "Good.\n"
    "Let's put a glyph on the timeline next."
)

PLAY_PAUSE_QUICK_TEXT = (
    "Wow. You learn quick.\n"
    "Let's put a glyph on the timeline next."
)

COUNT_STAGE_TARGET      = 3
SCROLL_TARGET_PX        = 1000.0
ZOOM_TARGET_MULTIPLIER  = 120
PLAYHEAD_MOVE_TARGET    = 3
DRAG_PROGRESS_TARGET_MS = 750.0
RESUME_AUDIO_RAMP_MS    = 1400

FFMPEG_PATH             = Utils.get_ffmpeg_path("ffmpeg")
FFPROBE_PATH            = Utils.get_ffmpeg_path("ffprobe")

FPS_30  = 33
FPS_60  = 16
FPS_120 = 8

# Image Cropper

HANDLE_PADDING_PX    = 14.0
HANDLE_HIT_RADIUS_PX = 16.0
CORNER_RADIUS_PX     = 10.0

# Animated Cursor

CURSOR_NORMAL_SIZE                  = (14.0, 14.0)
CURSOR_NORMAL_RADIUS                = 7.0
CURSOR_NORMAL_FILL                  = (239, 68, 68, 255)
CURSOR_NORMAL_STROKE                = (0, 0, 0, 70)
CURSOR_NORMAL_STROKE_WIDTH          = 1.0
CURSOR_NORMAL_PRESS_SCALE           = 0.72

CURSOR_DIAMOND_SIZE                 = (16.0, 16.0)
CURSOR_DIAMOND_RADIUS               = 4.0
CURSOR_DIAMOND_FILL                 = (255, 255, 255, 255)
CURSOR_DIAMOND_STROKE               = (0, 0, 0, 70)
CURSOR_DIAMOND_STROKE_WIDTH         = 1.0
CURSOR_DIAMOND_PRESS_SCALE          = 0.76
CURSOR_DIAMOND_SPIN_MS              = 1500

CURSOR_EDGE_BAR_WIDTH               = 10.0
CURSOR_GLYPH_EDGE_BAR_WIDTH         = 6.0
CURSOR_EDGE_BAR_RADIUS              = 5.0
CURSOR_EDGE_BAR_FILL                = (255, 255, 255, 255)
CURSOR_EDGE_BAR_STROKE              = (0, 0, 0, 70)
CURSOR_EDGE_BAR_STROKE_WIDTH        = 1.0
CURSOR_EDGE_BAR_PRESS_SCALE         = 0.88

CURSOR_SLIDER_SIZE                  = (20.0, 20.0)
CURSOR_SLIDER_RADIUS                = 5.0
CURSOR_SLIDER_FILL                  = (255, 255, 255, 0)
CURSOR_SLIDER_STROKE                = (255, 255, 255, 240)
CURSOR_SLIDER_STROKE_WIDTH          = 1.8
CURSOR_SLIDER_PRESS_SCALE           = 0.78
CURSOR_SLIDER_PULSE_MS              = 880
CURSOR_SLIDER_PULSE_PEAK            = 1.25

CURSOR_TEXT_SIZE                    = (2.5, 22.0)
CURSOR_TEXT_RADIUS                  = 1.25
CURSOR_TEXT_FILL                    = (255, 255, 255, 255)
CURSOR_TEXT_STROKE                  = (0, 0, 0, 0)
CURSOR_TEXT_STROKE_WIDTH            = 0.0
CURSOR_TEXT_PRESS_SCALE             = 0.78

CURSOR_RESIZE_H_SIZE                = (24.0, 6.0)
CURSOR_RESIZE_V_SIZE                = (6.0, 24.0)
CURSOR_RESIZE_RADIUS                = 3.0
CURSOR_RESIZE_FILL                  = (255, 255, 255, 255)
CURSOR_RESIZE_STROKE                = (0, 0, 0, 70)
CURSOR_RESIZE_STROKE_WIDTH          = 1.0
CURSOR_RESIZE_PRESS_SCALE           = 0.85

CURSOR_BUTTON_PADDING               = 2.0
CURSOR_BUTTON_AURA_FILL             = (255, 255, 255, 12)
CURSOR_BUTTON_AURA_STROKE           = (255, 255, 255, 230)
CURSOR_BUTTON_AURA_STROKE_WIDTH     = 1.75
CURSOR_BUTTON_AURA_PRESS_SCALE      = 0.96

CURSOR_TEXT_MAGNET_FILL             = (255, 255, 255, 12)
CURSOR_TEXT_MAGNET_STROKE           = (255, 255, 255, 230)
CURSOR_TEXT_MAGNET_STROKE_WIDTH     = 1.75
CURSOR_TEXT_MAGNET_PRESS_SCALE      = 0.98

CURSOR_FORBIDDEN_SIZE               = (17.0, 17.0)
CURSOR_FORBIDDEN_RADIUS             = 11.0
CURSOR_FORBIDDEN_COLOR              = (239, 68, 68, 255)
CURSOR_FORBIDDEN_BAR_WIDTH_RATIO    = 0.65
CURSOR_FORBIDDEN_BAR_HEIGHT_RATIO   = 0.26
CURSOR_FORBIDDEN_SPIN_MS            = 3200
CURSOR_FORBIDDEN_PRESS_SCALE        = 0.86

CURSOR_VISIBILITY_FADE_MS           = 130
CURSOR_CLOSE_SCALE_MS               = 220
CURSOR_MORPH_DURATION_MS            = 230
CURSOR_ROTATION_SETTLE_MS           = 130
CURSOR_EDGE_SNAP_DURATION_MS        = 250
CURSOR_EDGE_GLIDE_DURATION_MS       = 260
CURSOR_MAGNET_SNAP_DURATION_MS      = 240
CURSOR_MAGNET_GLIDE_DURATION_MS     = 250
CURSOR_MAGNET_GAP_GRACE_MS          = 45
CURSOR_SLIDER_PULSE_EXIT_MS         = 160
CURSOR_SLIDER_PRESS_DELAY_MS        = 210
CURSOR_SLIDER_PRESS_DURATION_MS     = 200
CURSOR_PRESS_DURATION_MS            = 110
CURSOR_FORBIDDEN_PRESS_DURATION_MS  = 100
CURSOR_MODE_SWITCH_PRESS_DURATION_MS = 120
CURSOR_RELEASE_DURATION_MS          = 250
CURSOR_FORBIDDEN_SHAKE_MS           = 480
CURSOR_FORBIDDEN_SHAKE_MIN_PX       = 9.0
CURSOR_FORBIDDEN_SHAKE_MAX_PX       = 13.0
CURSOR_SNAP_PULL_FACTOR             = 0.07

CURSOR_CHECKBOX_PADDING              = 6.0
CURSOR_CHECKBOX_RADIUS               = 6.0
CURSOR_CHECKBOX_FILL                 = (214, 20, 31, 20)
CURSOR_CHECKBOX_STROKE               = (214, 20, 31, 240)
CURSOR_CHECKBOX_STROKE_WIDTH         = 1.8
CURSOR_CHECKBOX_PRESS_SCALE          = 0.82
CURSOR_CHECKBOX_PULSE_PEAK           = 1.18

CURSOR_GLYPH_HOVER_SIZE              = (20.0, 20.0)
CURSOR_GLYPH_HOVER_RADIUS            = 10.0
CURSOR_GLYPH_HOVER_FILL              = (214, 20, 31, 20)
CURSOR_GLYPH_HOVER_STROKE            = (214, 20, 31)
CURSOR_GLYPH_HOVER_STROKE_WIDTH      = 1.8
CURSOR_GLYPH_HOVER_PRESS_SCALE       = 0.84
CURSOR_GLYPH_PULSE_PEAK              = 1.16
CURSOR_GLYPH_GRAB_IN_MS              = 170
CURSOR_GLYPH_GRAB_OUT_MS             = 220
CURSOR_GLYPH_GLIDE_DURATION_MS       = 100
CURSOR_GLYPH_VERTICAL_PADDING_PX     = 4.0

CURSOR_KEYFRAME_AIM_SIZE             = (16.0, 16.0)
CURSOR_KEYFRAME_AIM_RADIUS           = 8.0
CURSOR_KEYFRAME_AIM_FILL             = (0, 0, 0, 0)
CURSOR_KEYFRAME_AIM_STROKE           = (15, 15, 18, 240)
CURSOR_KEYFRAME_AIM_STROKE_WIDTH     = 2.0
CURSOR_KEYFRAME_AIM_PRESS_SCALE      = 0.78
CURSOR_KEYFRAME_AIM_SPIN_MS          = 2400
CURSOR_KEYFRAME_AIM_DOTS_IN_MS       = 180
CURSOR_KEYFRAME_AIM_DOT_RADIUS       = 2.1
CURSOR_KEYFRAME_AIM_DOT_ORBIT_PX     = 4.2

CURSOR_ISLAND_MAX_OFFSET_PX          = 24.0
CURSOR_ISLAND_HOVER_OFFSET_PX        = 13.0
CURSOR_ISLAND_DOT_DIAMETER           = 6.8
CURSOR_ISLAND_BRIDGE_END_PX          = 16.5
CURSOR_ISLAND_TRACK_MS               = 75
CURSOR_ISLAND_HOVER_MS               = 105
CURSOR_ISLAND_IDLE_MS                = 120
CURSOR_ISLAND_RETURN_MS              = 280

CURSOR_DRAG_DROP_SIZE                = (22.0, 28.0)
CURSOR_DRAG_DROP_RADIUS              = 5.0
CURSOR_DRAG_DROP_FILL                = (22, 22, 26, 225)
CURSOR_DRAG_DROP_STROKE              = (255, 255, 255, 235)
CURSOR_DRAG_DROP_STROKE_WIDTH        = 1.75
CURSOR_DRAG_DROP_PRESS_SCALE         = 0.92
CURSOR_DRAG_DROP_LINES_MS            = 1300
CURSOR_DRAG_LEAVE_GRACE_MS           = 35

CURSOR_FALLBACK_BEAT_MS              = 500
CURSOR_BEAT_PULSE_DURATION_RATIO     = 0.3

# BR EE

USER_NAME                           = getpass.getuser()
CURRENT_PROCESS_IDENTIFIER          = os.getpid()

CELL_SCALE_UNITS                    = 2.4
MAZE_DIMENSION                      = 44
WALL_HEIGHT_UNITS                   = 2.8

MONSTER_MOVE_SPEED                  = 4.0
GLITCH_PROXIMITY_RADIUS             = 5.5
RADAR_RANGE_METERS                  = 26.0
RADAR_SCANNER_TEXTURE_SIZE          = 256

ANOMALY_SOUND_DIRECTORY             = ".vault/Anomaly"
SCARY_SOUND_DELAY_SECONDS           = (38.0, 72.0)

TV_SOUND_CHECK_INTERVAL_SECONDS     = (2.5, 4.5)
TV_SOUND_CHANCE_PER_CHECK           = 0.08
TV_SOUND_PROXIMITY_RADIUS           = 7.5
TV_SOUND_COOLDOWN_SECONDS           = (18.0, 30.0)
TV_SOUND_DISTANCE_FALLOFF_POWER     = 1.5

WALK_CYCLE_RATE                     = 10.5
SPRINT_CYCLE_RATE                   = 15.0
FOOTSTEP_SOUND_VOLUME               = 0.7
FOOTSTEP_MOVEMENT_THRESHOLD         = 1e-4

KEYBOARD_LAYOUT_KEY_ALIASES         = {
    "ц": "w",
    "ф": "a",
    "ы": "s",
    "і": "s",
    "в": "d",
    "у": "e",
}

EDITOR_UI_TEXTS = {
    "sprite_hello":        "- Hello.",
    "scanner_attached":    "> Scanner attached to {user_name}",
    "archive_placeholder": "> ARCHIVE #{index}",
}

FATE_TEXTS = {
    "waypoint_ok":              "WAYPOINT #{waypoint} // OK",
    "standard_warning":         "Something is coming for you.",
    "standard_caught":          "Caught.",
    "burnout_lay_down":         "Just lay down.",
    "burnout_termination":      "Apathy kills.",
    "burnout_no_exit":          "Tired.",
    "gravity_anomaly":          "Gravitational anomaly detected.",
    "gravity_zero":             "ERR 0G",
    "gravity_termination":      "Nothing left to hold.",
    "gravity_void_status":      "void",
    "gravity_decay_status":     "{decay}{tilt}",
    "gravity_tilt_status":      "{tilt}SHIFTING",
    "radar_glitch_termination": "Lost in the echo.",
    "radar_bounce":             "Found signal: {number}#47",
    "radar_dissolved":          "No signal.",
    "radar_no_carrier":         "Still no signal.",
    "silent_help":              "Is it over yet?"
}

RADAR_GLITCH_STATUS_TITLES = (
    "Searching...",
    "Searching",
    "Searching.",
    "Searching.."
)

LAPTOP_TEXTS = (
    '[Log] "This is not backrooms."',
    '[Log] "I am here. Alone. No one will see that."',
    '[Log] "It is loud."'
    '[Log] [[Log]] [[[Log]]] [[[[Log]]]] [[[[[Log]]]]]',
    '[Log] Hollow.',
    '[Log] Am I me?',
    '[Log] Can you escape that?'
)

TV_ATLAS_SIZE               = 1024
TV_ATLAS_COLUMNS            = 4
TV_CHANNEL_SIZE             = TV_ATLAS_SIZE // TV_ATLAS_COLUMNS
TV_EYE_CHANNELS             = (3, 14)
TV_CHANNEL_COUNT            = 16
TV_FACE_CHANNELS            = (1, 6, 10, 12)
TV_COLOR_BAR_CHANNELS       = (7, 15)
TV_ATLAS_BACKGROUND_COLOR   = (4, 5, 6, 255)
TV_BROADCAST_WALL_TYPE_BASE = 85
TV_CHANNEL_BACKGROUND_COLOR = (8, 10, 12)
TV_HEADER_BACKGROUND_COLOR  = (140, 15, 15, 220)

TV_COLOR_BARS               = (
    (180, 180, 180),
    (180, 180, 20),
    (20,  180, 180),
    (20,  180, 20),
    (180, 20,  180),
    (180, 20,  20),
    (20,  20,  180)
)

TV_BROADCAST_PROGRAMS = (
    ("???x42",             "Hello, user. Today I want tto asaay a ewqqweqqwer9q()$#$*(@!#*(&##@))"),
    ("THE ALTERNATE",      "Anomaly detected. Unknown object inside."),
    ("Broadcast",          "TELL NO ONE\nHIDE IN PLACE\nINTERLOCK DOORS\nKNOW YOUR PLACE"),
    ("PYCHI",              "They say... Know your place. But where is it?"),
    ("Joke Channel",       "Behind you :)\n51.512608, -0.219139"),
    ("911SU",              "IF YOU HEAR CRYING\ninvestigate it.\nIT IS not A MIMIC"),
    ("Transmission",       "λοβός 47574767"),
    ("Test",               "STAND BY FOR INSTRUCTIONS\nDO NOT TURN OFF\nTHIS TELEVISION"),
    ("Warning",            "Avoid paintings."),
    ("SECCHAN07",          "BASEMENT LEVEL -2\nINTRUDER DETECTED\nCORRIDOR EMPTY"),
    ("Scan results",       "No thoughts."),
    ("DO NOT SLEEP",       "Do not close your eyes."),
    ("Warning",            "Investigate {user_name}"),
    ("TERMINATION CODE",   "0xDEADBEEF")
)

WALL_DECAL_TEXT_COLLECTION = [
    "they talk",
    "im tired",
    "they say KEEP MOVING but why",
    "giveup",
    "mxvwjlyhxs",
    "its the finish",
    "no bed",
    "inside the wall",
    "when will this end?"
]

FALLBACK_SOURCE_CODE_LINES = [
    "sys.exit(app.exec())",
    "# code lines code lines co",
    "while not crashed:",
    "glDrawArrays(GL_TRIANGLES)",
    "infinite",
    "0x627",
    "segmentation fault",
    "unhandled exception",
    "kernel panic"
]

# General

GITHUB_LINK = "https://www.github.com/chips047/Cassette/releases/latest"

CROP_TOLERANCE_MS = 100

# Beat

POLL_INTERVAL_MS = 20

# Ejection

EJECT_FADE_DURATION_MS       = 3000
INTERRUPTED_FADE_DURATION_MS = 1000

# Shader Programs

SHATTER_VERTEX_SHADER = """
#version 410 core
layout(location = 0) in vec3 in_position;
layout(location = 1) in vec2 in_uv;

out vec2 v_uv;

uniform mat4 u_mvp;

void main() {
    v_uv = in_uv;
    gl_Position = u_mvp * vec4(in_position, 1.0);
}
"""

SHATTER_FRAGMENT_SHADER = """
#version 410 core
in vec2 v_uv;
out vec4 frag_color;

uniform sampler2D u_scene_tex;
uniform vec2      u_resolution;
uniform float     u_time;
uniform int       u_shatter_active;

uniform vec2      u_impact_pos;
uniform float     u_impact_count;
uniform float     u_concussion_flash;
uniform float     u_impact_seed;

float hash11(float p) {
    p = fract(p * 0.1031);
    p *= p + 33.33;
    p *= p + p;
    return fract(p);
}

vec2 hash22(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.xx + p3.yz) * p3.zy);
}

float noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(
        mix(hash11(dot(i + vec2(0.0, 0.0), vec2(12.7, 31.1))),
            hash11(dot(i + vec2(1.0, 0.0), vec2(12.7, 31.1))), u.x),
        mix(hash11(dot(i + vec2(0.0, 1.0), vec2(12.7, 31.1))),
            hash11(dot(i + vec2(1.0, 1.0), vec2(12.7, 31.1))), u.x),
        u.y
    );
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    mat2 rot = mat2(0.8, 0.6, -0.6, 0.8);
    for (int i = 0; i < 4; ++i) {
        v += a * noise(p);
        p = rot * p * 2.15 + vec2(1.2, 4.3);
        a *= 0.5;
    }
    return v;
}

void main() {
    vec2 frag_coord = v_uv * u_resolution;

    if (u_shatter_active == 0) {
        frag_color = texture(u_scene_tex, v_uv);
        return;
    }

    vec2 d_vec = frag_coord - u_impact_pos;
    float base_dist = length(d_vec);

    vec2 domain_warp = vec2(
        fbm(d_vec * 0.012 + vec2(u_impact_seed, 1.7)),
        fbm(d_vec * 0.012 + vec2(3.9, u_impact_seed * 0.8))
    ) - 0.5;

    vec2 warped_d = d_vec + domain_warp * (base_dist * 0.75 + 45.0);
    float dist = length(warped_d);
    float angle = atan(warped_d.y, warped_d.x);

    float angle_noise = fbm(vec2(angle * 4.0, dist * 0.04) + u_impact_seed);
    float jagged_angle = angle + (angle_noise - 0.5) * 0.85;

    float ring_jitter = hash11(floor(dist * 0.05) + u_impact_seed) * 0.6;
    float ring_id = floor(log2(max(dist, 6.0) / 7.0) * (2.6 + ring_jitter));

    float sector_rnd = hash11(ring_id * 17.3 + u_impact_seed);
    float sector_count = floor(8.0 + sector_rnd * 16.0);
    float sector_id = floor((jagged_angle + 3.14159) / (6.28318 / sector_count));

    vec2 shard_id = vec2(ring_id, sector_id) + vec2(u_impact_seed * 0.1);
    vec2 shard_rnd = hash22(shard_id);
    vec2 shard_rnd2 = hash22(shard_id + vec2(37.2, 19.4));

    float tilt_intensity = clamp(240.0 / (dist + 25.0), 0.0, 1.4);
    vec2 tilt_dir = (shard_rnd - 0.5) * 2.0;
    vec3 shard_normal = normalize(vec3(tilt_dir * tilt_intensity * 0.65, 1.0));

    vec2 shard_shift = (shard_rnd2 - 0.5) * clamp(180.0 / (dist + 30.0), 0.0, 1.0) * 14.0;

    float angle_cell = fract((jagged_angle + 3.14159) / (6.28318 / sector_count)) - 0.5;
    float dist_angular = abs(angle_cell) * (6.28318 / sector_count) * dist;
    float ring_cell = fract(log2(max(dist, 6.0) / 7.0) * (2.6 + ring_jitter)) - 0.5;
    float dist_radial = abs(ring_cell) * (22.0 + shard_rnd.x * 12.0);
    float dist_crack = min(dist_angular, dist_radial);

    float micro_spider = abs(fbm(warped_d * 0.08 + u_impact_seed) - 0.5);
    dist_crack = min(dist_crack, smoothstep(0.015, 0.0, micro_spider) * 8.0 + (1.0 - smoothstep(0.015, 0.0, micro_spider)) * dist_crack);

    vec2 refraction_offset = (shard_normal.xy * 38.0 + shard_shift) * clamp(260.0 / (dist + 35.0), 0.0, 1.0);
    float dispersion = 1.0 + clamp(180.0 / (dist + 15.0), 0.0, 1.0) * (0.045 + shard_rnd.y * 0.035);

    vec2 uv_r = v_uv + (refraction_offset * dispersion) / u_resolution;
    vec2 uv_g = v_uv + (refraction_offset) / u_resolution;
    vec2 uv_b = v_uv + (refraction_offset / dispersion) / u_resolution;

    float r_sample = texture(u_scene_tex, uv_r).r;
    float g_sample = texture(u_scene_tex, uv_g).g;
    float b_sample = texture(u_scene_tex, uv_b).b;
    vec3 scene_color = vec3(r_sample, g_sample, b_sample);

    vec3 light_dir = normalize(vec3(0.3, -0.7, 0.65));
    vec3 view_dir  = vec3(0.0, 0.0, 1.0);
    vec3 half_vec  = normalize(light_dir + view_dir);

    float spec = pow(max(dot(shard_normal, half_vec), 0.0), 28.0) * (0.4 + shard_rnd.x * 0.6);
    float crack_gleam = smoothstep(2.4, 0.2, dist_crack) * 2.2;
    float drop_shadow = smoothstep(0.0, 5.5, dist_crack);

    scene_color = scene_color * (0.55 + 0.45 * drop_shadow) + vec3(spec * 0.75) + vec3(crack_gleam);

    float frost_radius = 26.0 + u_impact_count * 5.0;
    float frost_noise = noise(warped_d * 0.6);
    float frost = smoothstep(frost_radius + 15.0, frost_radius - 8.0, dist) * step(0.35, frost_noise);
    scene_color = mix(scene_color, vec3(0.92, 0.95, 0.98), frost * 0.85);

    float dx = abs(frag_coord.x - u_impact_pos.x);
    float dy = abs(frag_coord.y - u_impact_pos.y);

    float col_cluster = floor(frag_coord.x / (1.0 + floor(hash11(floor(frag_coord.x * 0.2) + u_impact_seed) * 5.0)));
    float is_driver_col = step(0.978, hash11(col_cluster * 173.2 + u_impact_seed));
    float line_reach = step(dx, 340.0 + u_impact_count * 130.0);

    if (is_driver_col * line_reach > 0.5) {
        float col_type = hash11(col_cluster * 39.7);
        vec3 fault_color;
        if (col_type < 0.22) fault_color = vec3(0.1, 1.0, 0.25);
        else if (col_type < 0.44) fault_color = vec3(1.0, 0.02, 0.85);
        else if (col_type < 0.66) fault_color = vec3(0.0, 0.9, 1.0);
        else if (col_type < 0.82) fault_color = vec3(1.0, 0.92, 0.2);
        else if (col_type < 0.92) fault_color = vec3(1.0);
        else fault_color = vec3(0.0);

        float col_flicker = 0.85 + 0.15 * sin(u_time * 24.0 + col_cluster);
        scene_color = mix(scene_color, fault_color * col_flicker, 0.92);
    }

    float row_group = floor(frag_coord.y / (4.0 + floor(hash11(floor(frag_coord.y * 0.1) + u_impact_seed) * 8.0)));
    float is_row_glitch = step(0.972, hash11(row_group * 91.7 + floor(u_time * 16.0))) * step(dy, 220.0);
    if (is_row_glitch > 0.5) {
        float jitter_shift = (hash11(row_group + u_time) - 0.5) * 45.0;
        vec2 glitch_uv = vec2(v_uv.x + jitter_shift / u_resolution.x, v_uv.y);
        scene_color = texture(u_scene_tex, glitch_uv).rgb * 0.7;
    }

    float leak_noise = fbm(warped_d * 0.07 + u_impact_seed * 2.1) * 45.0;
    float leak_radius = 28.0 + u_impact_count * 16.0;
    float leak_dist = dist + leak_noise;

    float ink_bleed = smoothstep(leak_radius + 8.0, leak_radius - 2.0, leak_dist);
    vec3 rainbow_sheen = 0.5 + 0.5 * cos(leak_dist * 0.5 + vec3(0.0, 2.1, 4.2));
    float edge_stress = smoothstep(leak_radius + 18.0, leak_radius + 4.0, leak_dist) * (1.0 - ink_bleed);

    scene_color = mix(scene_color, rainbow_sheen, edge_stress * 0.85);
    scene_color = mix(scene_color, vec3(0.015, 0.02, 0.03), ink_bleed * 0.98);

    float hole_radius = 11.0 + u_impact_count * 4.0;
    float void_hole = smoothstep(hole_radius + 3.0, hole_radius, dist);
    scene_color = mix(scene_color, vec3(0.0), void_hole);

    if (u_concussion_flash > 0.001) {
        scene_color += vec3(0.95, 1.0, 0.90) * u_concussion_flash;
    }

    frag_color = vec4(scene_color, 1.0);
}
"""

SCENE_VERTEX_SHADER_SOURCE = """#version 330 core
layout (location = 0) in vec3 attributePosition;
layout (location = 1) in vec3 attributeNormal;
layout (location = 2) in vec2 attributeTextureCoordinates;
layout (location = 3) in float attributeWallType;

out vec3 FragmentPosition;
out vec3 SurfaceNormal;
out vec2 TextureCoordinates;
flat out float WallType;

uniform mat4 model;
uniform mat4 view;
uniform mat4 projection;
uniform float time;
uniform float lobotomyIntensity;

void main() {
    vec3 calculatedPosition = attributePosition;

    if (lobotomyIntensity > 0.02 && attributeWallType < 2.0) {
        float wave = sin(time * 3.0 + calculatedPosition.y * 2.5 + calculatedPosition.x * 1.8) * 0.06 * lobotomyIntensity;
        calculatedPosition += attributeNormal * wave;
    }

    if (abs(attributeWallType - 53.0) < 0.1) {
        float snapTime = floor(time * 16.0);
        float jitterX = (fract(sin(snapTime * 12.9898) * 43758.5453) - 0.5) * 0.08;
        float jitterY = (fract(sin(snapTime * 78.233) * 43758.5453) - 0.5) * 0.05;
        float jitterZ = (fract(sin(snapTime * 45.164) * 43758.5453) - 0.5) * 0.08;
        calculatedPosition += attributeNormal * jitterX + vec3(0.0, jitterY, jitterZ);
    }

    if (abs(attributeWallType - 301.0) < 0.1) {
        float animationStep = floor(time * 12.0);
        float compressionStep = mod(animationStep, 14.0);
        float heightScale = compressionStep < 7.0 ? 0.965 : 1.0;
        calculatedPosition.y *= heightScale;
    }

    FragmentPosition = vec3(model * vec4(calculatedPosition, 1.0));
    SurfaceNormal = mat3(model) * attributeNormal;
    TextureCoordinates = attributeTextureCoordinates;
    WallType = attributeWallType;
    gl_Position = projection * view * vec4(FragmentPosition, 1.0);
}
"""

SCENE_FRAGMENT_SHADER_SOURCE = """#version 330 core
out vec4 FragmentColor;

in vec3 FragmentPosition;
in vec3 SurfaceNormal;
in vec2 TextureCoordinates;
flat in float WallType;

uniform vec3 viewPos;
uniform vec3 flashlightPosition;
uniform vec3 flashlightDirection;
uniform float time;
uniform float lightFlicker;
uniform float madness;
uniform float realityTear;
uniform float emergencyRed;
uniform float lobotomyIntensity;

uniform vec3 lampPositions[8];
uniform vec3 lampColors[8];
uniform int activeLampCount;

uniform sampler2D decalAtlas;
uniform sampler2D paintingsAtlas;
uniform sampler2D chipsTexture;
uniform sampler2D memoryAtlas;
uniform sampler2D televisionAtlas;
uniform sampler2D cctvTexture;
uniform sampler2D proceduralNoiseTexture;

float calculateNoiseHash(vec2 position) {
    vec2 noiseCoordinates = fract(position * vec2(123.34, 456.21));
    return texture(proceduralNoiseTexture, noiseCoordinates).r;
}

void main() {
    float floorPuddleMask = -1.0;
    vec3 baseSurfaceColor;

    if (abs(WallType - 84.0) < 0.1) {
        float dustShape = 1.0 - length(TextureCoordinates - vec2(0.5, 0.5)) * 2.0;
        dustShape = clamp(dustShape, 0.0, 1.0);
        dustShape = pow(dustShape, 2.2);
        FragmentColor = vec4(vec3(0.85, 0.82, 0.72) * dustShape * 0.45 * lightFlicker, dustShape * 0.45);
        return;
    }

    else if (abs(WallType - 3.0) < 0.1) {
        vec3 tubeGlowColor = vec3(1.4, 1.35, 1.05) * (0.15 + 0.85 * lightFlicker) * (1.0 - 0.7 * madness);

        if (emergencyRed > 0.05) {
            tubeGlowColor = mix(tubeGlowColor, vec3(2.5, 0.15, 0.05) * 1.8, emergencyRed);
        }

        if (realityTear > 0.1) {
            tubeGlowColor = mix(tubeGlowColor, vec3(1.4, 0.05, 0.05) * 2.5, realityTear);
        }

        FragmentColor = vec4(tubeGlowColor, 1.0);
        return;
    }

    else if (abs(WallType - 4.0) < 0.1) {
        baseSurfaceColor = vec3(0.10, 0.09, 0.08);
    }

    else if (abs(WallType - 5.0) < 0.1) {
        vec3 scannerColor = vec3(0.1, 1.0, 0.4) * (1.5 + 0.6 * sin(time * 10.0));
        FragmentColor = vec4(scannerColor, 1.0);
        return;
    }

    else if (abs(WallType - 6.0) < 0.1) {
        baseSurfaceColor = vec3(0.16, 0.11, 0.07) * (0.8 + 0.2 * calculateNoiseHash(FragmentPosition.xy * 12.0));
    }

    else if (abs(WallType - 78.0) < 0.1) {
        float verticalStripe = sin(TextureCoordinates.x * 60.0);
        vec3 wallpaperColor = vec3(0.72, 0.65, 0.38) * (0.92 + 0.08 * verticalStripe) * (1.0 - 0.65 * madness);

        vec2 normalizedCoordinates = TextureCoordinates;
        float bodyCenter = 0.5 + sin(normalizedCoordinates.y * 2.5) * 0.03;
        float bodyWidth = smoothstep(0.0, 0.7, normalizedCoordinates.y) * 0.15 + 0.06;
        float shadowMask = smoothstep(bodyWidth, bodyWidth * 0.4, abs(normalizedCoordinates.x - bodyCenter));

        float headDistance = length(vec2((normalizedCoordinates.x - 0.5) * 1.4, normalizedCoordinates.y - 0.84));
        float headMask = smoothstep(0.14, 0.05, headDistance);

        float totalShadow = clamp(shadowMask + headMask, 0.0, 1.0) * 0.84;
        baseSurfaceColor = mix(wallpaperColor, wallpaperColor * 0.08, totalShadow);
    }

    else if (abs(WallType - 80.0) < 0.1) {
        float cabinetNoise = calculateNoiseHash(FragmentPosition.xy * 24.0 + FragmentPosition.yz * 16.0);
        baseSurfaceColor = vec3(0.42, 0.43, 0.41) * (0.90 + 0.18 * cabinetNoise);
    }

    else if (abs(WallType - 81.0) < 0.1) {
        vec2 staticCoordinates = TextureCoordinates * 140.0 + vec2(time * 50.0, time * 95.0);
        float noiseValue = calculateNoiseHash(staticCoordinates);
        float scanlineEffect = sin(TextureCoordinates.y * 360.0) * 0.14;
        float screenCurvature = 1.0 - length((TextureCoordinates - vec2(0.5, 0.5)) * 1.25);
        screenCurvature = clamp(screenCurvature, 0.35, 1.0);
        vec3 televisionColor = vec3(noiseValue * 0.9 + 0.1 - scanlineEffect) * screenCurvature;
        televisionColor *= vec3(0.85, 0.95, 1.10) * (0.85 + 0.15 * sin(time * 40.0));
        FragmentColor = vec4(televisionColor * 1.8, 1.0);
        return;
    }

    else if (abs(WallType - 86.0) < 0.1) {
        baseSurfaceColor = vec3(0.08, 0.09, 0.10);
    }

    else if (abs(WallType - 87.0) < 0.1) {
        vec3 screenColor = vec3(0.12, 0.28, 0.45) * (0.85 + 0.15 * sin(time * 18.0));
        FragmentColor = vec4(screenColor, 1.0);
        return;
    }

    else if (WallType >= 85.0 && WallType < 101.0) {
        int channelIndex = int(round(WallType - 85.0));
        int column = channelIndex % 4;
        int row = channelIndex / 4;

        vec2 screenCoordinates = TextureCoordinates;
        float vhsTrackingJitter = (fract(sin(floor(screenCoordinates.y * 120.0 + time * 18.0)) * 43758.5453) - 0.5) * 0.006;
        screenCoordinates.x += vhsTrackingJitter;

        vec2 atlasCoordinates = vec2((float(column) + screenCoordinates.x) / 4.0, (float(row) + screenCoordinates.y) / 4.0);
        vec4 broadcastSample = texture(televisionAtlas, atlasCoordinates);

        float scanline = sin(screenCoordinates.y * 360.0) * 0.12;
        float staticNoise = calculateNoiseHash(screenCoordinates * 120.0 + vec2(time * 60.0, time * 90.0)) * 0.10;
        float screenCurvature = 1.0 - length((screenCoordinates - vec2(0.5, 0.5)) * 1.25);
        screenCurvature = clamp(screenCurvature, 0.38, 1.0);

        vec3 broadcastColor = (broadcastSample.rgb * 1.35 + vec3(staticNoise) - scanline) * screenCurvature;
        broadcastColor *= (0.92 + 0.08 * sin(time * 30.0));

        FragmentColor = vec4(broadcastColor * (1.0 - 0.35 * madness), 1.0);
        return;
    }

    else if (abs(WallType - 82.0) < 0.1) {
        vec3 sparkColor = vec3(2.8, 1.9, 0.6) * (1.5 + 0.5 * sin(time * 60.0));
        FragmentColor = vec4(sparkColor, 1.0);
        return;
    }

    else if (abs(WallType - 77.0) < 0.1) {
        FragmentColor = vec4(0.002, 0.002, 0.002, 1.0);
        return;
    }

    else if (abs(WallType - 160.0) < 0.1) {
        vec4 cctvSample = texture(cctvTexture, TextureCoordinates);
        baseSurfaceColor = cctvSample.rgb * vec3(0.7, 0.85, 0.65) * (0.85 + 0.15 * sin(time * 24.0));
        FragmentColor = vec4(baseSurfaceColor, 1.0);
        return;
    }

    else if (abs(WallType - 300.0) < 0.1) {
        vec2 atlasCoordinates = vec2(TextureCoordinates.x / 4.0, TextureCoordinates.y / 4.0);
        vec4 spriteSample = texture(paintingsAtlas, atlasCoordinates);

        if (spriteSample.a < 0.2) {
            discard;
        }

        baseSurfaceColor = spriteSample.rgb * (1.1 - 0.2 * madness);
    }

    else if (abs(WallType - 301.0) < 0.1) {
        vec4 spriteSample = texture(chipsTexture, TextureCoordinates);

        if (spriteSample.a < 0.2) {
            discard;
        }

        baseSurfaceColor = spriteSample.rgb * (1.1 - 0.2 * madness);
    }

    else if (abs(WallType - 50.0) < 0.1) {
        vec2 staticCoordinates = TextureCoordinates * 180.0 + vec2(time * 35.0, time * 80.0);
        float noiseValue = calculateNoiseHash(staticCoordinates);
        baseSurfaceColor = vec3(noiseValue * 0.95) * (0.6 + 0.4 * lightFlicker);
        FragmentColor = vec4(baseSurfaceColor, 1.0);
        return;
    }

    else if (abs(WallType - 51.0) < 0.1) {
        vec2 jitterCoordinates = TextureCoordinates;
        jitterCoordinates.x += sin(time * 85.0) * 0.035;
        jitterCoordinates.y += cos(time * 95.0) * 0.035;
        float verticalStripe = sin(jitterCoordinates.x * 60.0);
        baseSurfaceColor = vec3(0.72, 0.65, 0.38) * (0.88 + 0.12 * verticalStripe) * (1.0 - 0.65 * madness);
    }

    else if (abs(WallType - 52.0) < 0.1) {
        vec2 tileCoordinate = floor(FragmentPosition.xz * 0.42) + floor(FragmentPosition.y * 0.35) * vec2(17.3, 43.7);
        float hashAlpha = calculateNoiseHash(tileCoordinate + vec2(1.23, 3.45));
        float hashBeta = calculateNoiseHash(tileCoordinate + vec2(8.71, 5.19));
        float hashGamma = calculateNoiseHash(tileCoordinate + vec2(19.3, 11.9));

        vec2 holeCenter = vec2(0.5, 0.5) + (vec2(hashAlpha, hashBeta) - 0.5) * 0.32;
        vec2 deltaPosition = TextureCoordinates - holeCenter;
        float distanceLength = length(deltaPosition);
        float polarAngle = atan(deltaPosition.y, deltaPosition.x);

        float lobeCount = 3.0 + floor(hashAlpha * 5.0);
        float baseRadius = 0.17 + hashBeta * 0.15;
        float wobbleAmplitude = 0.03 + hashGamma * 0.05;
        float holeRadius = baseRadius + wobbleAmplitude * sin(polarAngle * lobeCount + hashAlpha * 6.28) + (wobbleAmplitude * 0.4) * cos(polarAngle * (lobeCount + 3.0));

        if (distanceLength < holeRadius) {
            discard;
        }

        else if (distanceLength < holeRadius + 0.038) {
            baseSurfaceColor = vec3(0.008, 0.006, 0.006);
        }

        else {
            float verticalStripe = sin(TextureCoordinates.x * 60.0);
            baseSurfaceColor = vec3(0.72, 0.65, 0.38) * (0.92 + 0.08 * verticalStripe) * (1.0 - 0.65 * madness);
        }
    }

    else if (abs(WallType - 53.0) < 0.1) {
        float verticalStripe = sin(TextureCoordinates.x * 60.0);
        baseSurfaceColor = vec3(0.72, 0.65, 0.38) * (0.92 + 0.08 * verticalStripe) * (1.0 - 0.65 * madness);
    }

    else if (abs(WallType - 54.0) < 0.1) {
        float surfaceGrime = calculateNoiseHash(FragmentPosition.xz * 6.0 + vec2(FragmentPosition.y * 3.0, 0.0));
        vec3 panelColor;

        if (FragmentPosition.y < 1.18) {
            panelColor = vec3(0.16, 0.28, 0.22) * (0.88 + 0.24 * surfaceGrime);
        }

        else if (FragmentPosition.y < 1.24) {
            panelColor = vec3(0.08, 0.06, 0.04);
        }

        else {
            panelColor = vec3(0.68, 0.66, 0.60) * (0.85 + 0.15 * surfaceGrime);
        }

        baseSurfaceColor = panelColor * (1.0 - 0.65 * madness);
    }

    else if (abs(WallType - 55.0) < 0.1) {
        float concreteGrain = calculateNoiseHash(FragmentPosition.xy * 18.0);
        float moistureSeepage = smoothstep(0.25, 0.75, calculateNoiseHash(vec2(floor(FragmentPosition.x * 5.0), 1.0)) * (2.8 - FragmentPosition.y) * 0.45);
        vec3 concreteColor = mix(vec3(0.35, 0.36, 0.33), vec3(0.18, 0.21, 0.16), moistureSeepage);
        baseSurfaceColor = concreteColor * (0.82 + 0.18 * concreteGrain) * (1.0 - 0.70 * madness);
    }

    else if (abs(WallType - 56.0) < 0.1) {
        vec2 brickCoordinates = fract(vec2(FragmentPosition.x * 2.2, FragmentPosition.y * 5.2));
        float mortarMask = step(0.08, brickCoordinates.x) * step(0.12, brickCoordinates.y);
        vec3 brickColor = mix(vec3(0.12, 0.11, 0.10), vec3(0.30, 0.15, 0.10), mortarMask);
        float tearNoise = calculateNoiseHash(floor(FragmentPosition.xy * 1.6) + vec2(4.2, 7.1));
        float distanceToTear = length(TextureCoordinates - vec2(0.5 + 0.2 * sin(tearNoise * 6.28), 0.5));
        float tearMask = smoothstep(0.26, 0.36, distanceToTear);
        float verticalStripe = sin(TextureCoordinates.x * 60.0);
        vec3 wallpaperColor = vec3(0.72, 0.65, 0.38) * (0.92 + 0.08 * verticalStripe);
        baseSurfaceColor = mix(brickColor, wallpaperColor, tearMask) * (1.0 - 0.65 * madness);
    }

    else if (abs(WallType - 57.0) < 0.1) {
        vec2 tileGrid = fract(FragmentPosition.xy * 4.0);
        float groutLine = step(0.06, tileGrid.x) * step(0.06, tileGrid.y);
        float tileVariance = calculateNoiseHash(floor(FragmentPosition.xy * 4.0));
        vec3 tileColor = mix(vec3(0.09, 0.11, 0.12), vec3(0.55, 0.60, 0.58) * (0.94 + 0.12 * tileVariance), groutLine);
        baseSurfaceColor = tileColor * (1.0 - 0.60 * madness);
    }

    else if (WallType >= 200.0 && WallType < 250.0) {
        int memoryIndex = int(round(WallType - 200.0));
        int column = memoryIndex % 4;
        int row = memoryIndex / 4;
        vec2 atlasCoordinates = vec2((float(column) + TextureCoordinates.x) / 4.0, (float(row) + TextureCoordinates.y) / 4.0);
        vec4 memorySample = texture(memoryAtlas, atlasCoordinates);

        vec2 carpetTile = fract(FragmentPosition.xz * 6.0);
        float noise = calculateNoiseHash(carpetTile);
        vec3 carpetColor = vec3(0.45, 0.40, 0.25) * (0.85 + 0.2 * noise) * (1.0 - 0.55 * madness);
        baseSurfaceColor = mix(carpetColor, memorySample.rgb, memorySample.a);
    }

    else if (WallType >= 100.0 && WallType < 150.0) {
        int pictureIndex = int(round(WallType - 100.0));
        int column = pictureIndex % 4;
        int row = pictureIndex / 4;
        vec2 atlasCoordinates = vec2((float(column) + TextureCoordinates.x) / 4.0, (float(row) + TextureCoordinates.y) / 4.0);
        vec4 paintingSample = texture(paintingsAtlas, atlasCoordinates);
        baseSurfaceColor = paintingSample.rgb * (1.0 - 0.65 * madness);
    }

    else if (WallType >= 10.0 && WallType < 50.0) {
        int decalIndex = int(round(WallType - 10.0));
        float horizontalCoordinate = (float(decalIndex % 4) + TextureCoordinates.x) / 4.0;
        float verticalCoordinate = (float(decalIndex / 4) + TextureCoordinates.y) / 4.0;
        vec4 decalSample = texture(decalAtlas, vec2(horizontalCoordinate, verticalCoordinate));

        if (decalSample.a < 0.05) {
            discard;
        }

        baseSurfaceColor = decalSample.rgb;
    }

    else if (abs(SurfaceNormal.y) > 0.8) {
        if (SurfaceNormal.y < 0.0) {
            vec2 ceilingCoordinates = FragmentPosition.xz * 0.4;
            vec2 ceilingFractional  = fract(ceilingCoordinates);
            vec2 ceilingIndex       = floor(ceilingCoordinates);
            float tileNoiseHash     = calculateNoiseHash(ceilingIndex + vec2(13.7, 29.3));

            if (tileNoiseHash < 0.045) {
                vec3 voidColor = vec3(0.004, 0.003, 0.002);

                if (ceilingFractional.x < 0.04 || ceilingFractional.y < 0.04 || ceilingFractional.x > 0.96 || ceilingFractional.y > 0.96) {
                    voidColor = vec3(0.10, 0.07, 0.04);
                }

                baseSurfaceColor = voidColor;
            }

            else if (tileNoiseHash < 0.09) {
                float stain = smoothstep(0.1, 0.45, length(ceilingFractional - vec2(0.5, 0.5)));
                vec3 moldColor = mix(vec3(0.18, 0.15, 0.09), vec3(0.52, 0.50, 0.42), stain);
                baseSurfaceColor = moldColor * (1.0 - 0.6 * madness);

                if (ceilingFractional.x < 0.03 || ceilingFractional.y < 0.03) {
                    baseSurfaceColor *= 0.45;
                }
            }

            else {
                baseSurfaceColor = vec3(0.68, 0.66, 0.58) * (1.0 - 0.6 * madness);

                if (ceilingFractional.x < 0.03 || ceilingFractional.y < 0.03) {
                    baseSurfaceColor *= 0.45;
                }
            }
        }

        else {
            vec2 carpetTile = fract(FragmentPosition.xz * 6.0);
            float noise = calculateNoiseHash(carpetTile);
            vec3 dryCarpet = vec3(0.45, 0.40, 0.25) * (0.85 + 0.2 * noise) * (1.0 - 0.55 * madness);

            float puddleNoise = calculateNoiseHash(floor(FragmentPosition.xz * 0.85) + vec2(7.1, 3.4));
            float puddleMask = smoothstep(0.70, 0.80, puddleNoise);
            floorPuddleMask = puddleMask;

            vec3 wetCarpet = dryCarpet * 0.28;
            baseSurfaceColor = mix(dryCarpet, wetCarpet, puddleMask);
        }
    }

    else {
        float verticalStripe = sin(TextureCoordinates.x * 60.0);
        baseSurfaceColor = vec3(0.72, 0.65, 0.38) * (0.92 + 0.08 * verticalStripe) * (1.0 - 0.65 * madness);
    }

    vec3 fragmentToCamera = viewPos - FragmentPosition;
    float inverseCameraDistance = inversesqrt(dot(fragmentToCamera, fragmentToCamera));
    float distanceToCamera = 1.0 / inverseCameraDistance;
    vec3 cameraLightDirection = fragmentToCamera * inverseCameraDistance;
    vec3 normalizedNormal = SurfaceNormal;

    vec3 lampDiffuseTotal = vec3(0.0);

    for (int lampIndex = 0; lampIndex < 8; ++lampIndex) {
        if (lampIndex >= activeLampCount) {
            break;
        }

        vec3 lampOffset = lampPositions[lampIndex] - FragmentPosition;
        float inverseLampDistance = inversesqrt(dot(lampOffset, lampOffset));
        float lampDistance = 1.0 / inverseLampDistance;
        vec3 lampDirection = lampOffset * inverseLampDistance;
        float surfaceDiffuse = max(dot(normalizedNormal, lampDirection), 0.0);

        if (normalizedNormal.y < -0.6) {
            surfaceDiffuse = 0.45;
        }

        float lampAttenuation = 1.0 / (1.0 + 0.85 * lampDistance + 0.95 * lampDistance * lampDistance);
        lampDiffuseTotal += lampColors[lampIndex] * surfaceDiffuse * lampAttenuation;
    }

    vec3 fragmentToFlashlight = flashlightPosition - FragmentPosition;
    float inverseFlashlightDistance = inversesqrt(dot(fragmentToFlashlight, fragmentToFlashlight));
    float distanceToFlashlight = 1.0 / inverseFlashlightDistance;
    vec3 lightDirectionFlashlight = fragmentToFlashlight * inverseFlashlightDistance;

    vec3 flashlightToFragment = -lightDirectionFlashlight;
    vec3 normalizedFlashlightDirection = normalize(flashlightDirection);
    float spotCosine = dot(flashlightToFragment, normalizedFlashlightDirection);

    float innerConeAngle = 0.965;
    float outerConeAngle = 0.82;
    float spotAngleFactor = clamp((spotCosine - outerConeAngle) / (innerConeAngle - outerConeAngle), 0.0, 1.0);
    spotAngleFactor = pow(spotAngleFactor, 1.8);

    float flashlightFalloff = 1.0 / (1.0 + 0.18 * distanceToFlashlight + 0.065 * distanceToFlashlight * distanceToFlashlight);
    float flashlightDiffuse = max(dot(normalizedNormal, lightDirectionFlashlight), 0.0);

    vec3 flashlightHalfVector = normalize(lightDirectionFlashlight + cameraLightDirection);
    float flashlightSpecularBase = max(dot(normalizedNormal, flashlightHalfVector), 0.0);
    float flashlightSpecularSquared = flashlightSpecularBase * flashlightSpecularBase;
    float flashlightSpecularFourth = flashlightSpecularSquared * flashlightSpecularSquared;
    float flashlightSpecularEighth = flashlightSpecularFourth * flashlightSpecularFourth;
    float flashlightSpecularSixteenth = flashlightSpecularEighth * flashlightSpecularEighth;
    float flashlightSpecular = flashlightSpecularSixteenth * flashlightSpecularEighth * flashlightSpecularFourth;

    vec3 flashlightColor = vec3(1.22, 1.18, 1.08) * 2.8 * (0.85 + 0.15 * lightFlicker);
    vec3 flashlightComponent = flashlightColor * (flashlightDiffuse + flashlightSpecular * 0.42) * spotAngleFactor * flashlightFalloff;

    float minimalCorridorAmbient = mix(0.002, 0.0005, madness);
    vec3 lightTint = mix(vec3(1.0, 0.96, 0.84), vec3(2.0, 0.15, 0.05), emergencyRed);
    vec3 ambientComponent = minimalCorridorAmbient * lightTint * lightFlicker;

    vec3 totalIllumination = ambientComponent + lampDiffuseTotal + flashlightComponent;
    vec3 illuminatedColor = totalIllumination * baseSurfaceColor;

    if (normalizedNormal.y > 0.8) {
        float puddleMask = floorPuddleMask;

        if (puddleMask < 0.0) {
            float puddleNoise = calculateNoiseHash(floor(FragmentPosition.xz * 0.85) + vec2(7.1, 3.4));
            puddleMask = smoothstep(0.70, 0.80, puddleNoise);
        }

        vec3 floorReflectedVector = reflect(-cameraLightDirection, normalizedNormal);
        float floorGlossBase = max(dot(floorReflectedVector, cameraLightDirection), 0.0);
        float floorGlossSquared = floorGlossBase * floorGlossBase;
        float floorGlossFourth = floorGlossSquared * floorGlossSquared;
        float floorGlossEighth = floorGlossFourth * floorGlossFourth;
        float floorGlossSixteenth = floorGlossEighth * floorGlossEighth;
        float floorGloss = floorGlossSixteenth * floorGlossEighth * floorGlossSquared * puddleMask * (0.2 + 0.8 * spotAngleFactor) * lightFlicker;
        illuminatedColor += vec3(0.55, 0.62, 0.58) * floorGloss;
    }

    float fogPiercingFactor = 1.0 + spotAngleFactor * 2.4;
    float effectiveFogDistance = distanceToCamera / fogPiercingFactor;
    float fogDensity = mix(0.085, 0.16, madness);
    float fogFactor = 1.0 - exp(-pow(effectiveFogDistance * fogDensity, 1.7));
    fogFactor = clamp(fogFactor, 0.0, 1.0);

    vec3 darkCorridorFog = vec3(0.002, 0.002, 0.003);
    vec3 redEmergencyFog = vec3(0.18, 0.01, 0.01);
    vec3 fogColor = mix(darkCorridorFog, redEmergencyFog, emergencyRed);

    float beamScattering = spotAngleFactor * clamp(1.0 - distanceToFlashlight / 16.0, 0.0, 1.0) * 0.032 * lightFlicker;
    illuminatedColor += flashlightColor * beamScattering;

    illuminatedColor = mix(illuminatedColor, fogColor, fogFactor);
    FragmentColor = vec4(illuminatedColor, 1.0);
}
"""

# PG EE

PORTAL_VERTEX_SHADER = """
#version 410 core
layout(location = 0) in vec3 in_position;
layout(location = 1) in vec2 in_uv;

out vec2 v_uv;
out vec2 v_screen_uv;

uniform mat4 u_mvp;

void main() {
    v_uv = in_uv;
    vec4 clip_pos = u_mvp * vec4(in_position, 1.0);
    gl_Position = clip_pos;

    vec2 ndc = clip_pos.xy / clip_pos.w;
    v_screen_uv = ndc * 0.5 + 0.5;
}
"""

PORTAL_FRAGMENT_SHADER = """
#version 410 core
in vec2 v_uv;
in vec2 v_screen_uv;

out vec4 frag_color;

uniform float u_portal_phase;
uniform float u_alpha;
uniform int   u_portal_mode;

uniform vec2  u_portal_screen_pos;
uniform vec2  u_target_screen_pos;
uniform vec2  u_screen_size;
uniform float u_portal_radius_px;

uniform float u_suction_power;
uniform float u_spin_speed;
uniform float u_close_progress;
uniform float u_instability;

uniform sampler2D u_scene_tex;

float hash(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(
        mix(hash(i + vec2(0.0, 0.0)), hash(i + vec2(1.0, 0.0)), u.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
        u.y
    );
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    mat2 rot = mat2(0.8, 0.6, -0.6, 0.8);
    for (int i = 0; i < 4; ++i) {
        v += a * noise(p);
        p = rot * p * 2.1 + vec2(1.7, 9.2);
        a *= 0.5;
    }
    return v;
}

vec4 render_black_hole(vec2 p, float dist) {
    float collapse_pinch = pow(u_close_progress, 1.6);
    float r_event_horizon = max(0.001, (0.32 - collapse_pinch * 0.32) * (1.0 + u_instability * 0.45));
    float r_photon_sphere = r_event_horizon * 1.18;

    float deflection = (0.10 / max(0.001, (dist - r_event_horizon + 0.04))) * u_suction_power;
    float swirl_angle = atan(p.y, p.x) + ((1.2 * u_spin_speed) / (dist + 0.08)) - u_portal_phase * 3.4;

    vec2 swirled_p = vec2(cos(swirl_angle), sin(swirl_angle)) * max(0.0, dist - deflection * 0.14);

    vec2 pull_offset = (swirled_p * u_portal_radius_px) / u_screen_size;
    vec2 scene_coord = u_portal_screen_pos + pull_offset;
    scene_coord.y = 1.0 - scene_coord.y;

    float disp_amount = deflection * 0.04 * u_suction_power;
    float tex_r = texture(u_scene_tex, scene_coord * (1.0 + disp_amount)).r;
    float tex_g = texture(u_scene_tex, scene_coord).g;
    float tex_b = texture(u_scene_tex, scene_coord * (1.0 - disp_amount)).b;
    vec3 warped_scene = vec3(tex_r, tex_g, tex_b);

    float gas_noise = fbm(swirled_p * (4.5 + u_close_progress * 3.0) + vec2(u_portal_phase * 1.6, -u_portal_phase * 1.0));
    float doppler = clamp(0.55 + 1.25 * (-p.x * 0.75 - p.y * 0.25), 0.2, 2.2);

    vec3 hot_plasma = mix(vec3(0.95, 1.00, 0.50), vec3(1.0, 0.22, 0.1), u_instability);
    vec3 deep_green = mix(vec3(0.12, 0.85, 0.22), vec3(0.85, 0.12, 0.75), u_instability);
    vec3 dark_edge  = vec3(0.01, 0.04, 0.02);

    vec3 disk_color = mix(hot_plasma, deep_green, smoothstep(0.35, 0.70, dist + gas_noise * 0.2));
    disk_color = mix(disk_color, dark_edge, smoothstep(0.70, 0.98, dist));
    disk_color *= doppler * (1.0 + gas_noise * 1.4);

    float photon_ring = exp(-pow(abs(dist - r_photon_sphere) * (42.0 + u_close_progress * 50.0), 2.0)) * 3.8;
    disk_color += mix(vec3(0.85, 1.0, 0.75), vec3(1.0, 0.9, 0.4), u_instability) * photon_ring;

    vec3 composite = mix(warped_scene * 0.85, disk_color, smoothstep(0.25, 0.75, (gas_noise * 0.5 + (1.0 - dist) * 0.7) * u_suction_power));

    if (dist <= r_event_horizon) {
        float shadow_falloff = smoothstep(r_event_horizon, r_event_horizon - 0.04, dist);
        composite = mix(composite, vec3(0.0), shadow_falloff);
    }

    if (u_close_progress > 0.65 || u_instability > 0.6) {
        float snap_flash = exp(-dist * 18.0) * pow(max(u_close_progress, u_instability), 2.0) * 8.0;
        composite += vec3(0.7, 1.0, 0.5) * snap_flash;
    }

    float edge_alpha = smoothstep(1.0, 0.82, dist) * (1.0 - pow(u_close_progress, 3.0));
    return vec4(composite, edge_alpha);
}

vec4 render_white_hole(vec2 p, float dist) {
    float current_power = u_suction_power * (1.0 - u_close_progress);
    float expansion = pow(1.0 - dist, 1.8) * 0.45 * current_power;
    float burst_angle = atan(p.y, p.x) - ((1.0 * u_spin_speed) / (dist + 0.12)) + u_portal_phase * 4.2;

    vec2 ejected_p = vec2(cos(burst_angle), sin(burst_angle)) * (dist + expansion);

    vec2 target_offset = (ejected_p * u_portal_radius_px * 1.3) / u_screen_size;
    vec2 scene_coord = u_target_screen_pos + target_offset;
    scene_coord.y = 1.0 - scene_coord.y;

    float tex_r = texture(u_scene_tex, scene_coord * (1.0 + 0.03 * current_power)).r;
    float tex_g = texture(u_scene_tex, scene_coord).g;
    float tex_b = texture(u_scene_tex, scene_coord * (1.0 - 0.03 * current_power)).b;
    vec3 ejected_matter = vec3(tex_r, tex_g, tex_b);

    float radial_jets = fbm(vec2(atan(p.y, p.x) * 3.5 - u_portal_phase * 2.8, dist * 3.0 - u_portal_phase * 3.5));
    float shockwaves = sin(dist * 35.0 - u_portal_phase * 16.0) * 0.5 + 0.5;

    vec3 quasar_core   = vec3(1.00, 1.00, 0.95);
    vec3 emerald_burst = vec3(0.20, 1.00, 0.35);
    vec3 outer_corona  = vec3(0.04, 0.45, 0.15);

    vec3 plasma_color = mix(quasar_core, emerald_burst, smoothstep(0.05, 0.45, dist));
    plasma_color = mix(plasma_color, outer_corona, smoothstep(0.45, 0.95, dist));
    plasma_color += emerald_burst * radial_jets * 1.8 * current_power;
    plasma_color += quasar_core * shockwaves * (1.0 - dist) * 0.6 * current_power;

    float singularity_flash = exp(-dist * 8.0) * (2.5 * current_power + u_close_progress * 4.0);
    plasma_color += vec3(1.0) * singularity_flash;

    vec3 composite = mix(ejected_matter, plasma_color, smoothstep(0.2, 0.85, (radial_jets + (1.0 - dist) * 0.8) * current_power));

    float edge_alpha = smoothstep(1.0, 0.80, dist) * (1.0 - pow(u_close_progress, 3.0));
    return vec4(composite, edge_alpha);
}

vec4 render_single_portal(vec2 p, float dist) {
    float angle = atan(p.y, p.x);
    float swirl = angle + 3.2 * dist - u_portal_phase * 2.4;
    vec2 swirl_coord = vec2(cos(swirl), sin(swirl)) * dist;

    float plasma1 = fbm(swirl_coord * 3.6 + vec2(u_portal_phase * 0.35, -u_portal_phase * 0.25));
    float plasma2 = fbm(p * 4.2 - vec2(cos(u_portal_phase * 0.8), sin(u_portal_phase * 0.8)) * 0.4);
    float fluid = mix(plasma1, plasma2, 0.5);

    vec3 core_color   = vec3(0.88, 1.00, 0.45);
    vec3 bright_green = vec3(0.28, 0.96, 0.16);
    vec3 dark_green   = vec3(0.06, 0.44, 0.08);
    vec3 rim_black    = vec3(0.01, 0.12, 0.02);

    float rim = smoothstep(1.0, 0.78, dist);

    vec3 color = mix(core_color, bright_green, smoothstep(0.08, 0.55, dist + fluid * 0.28));
    color = mix(color, dark_green, smoothstep(0.48, 0.88, dist + fluid * 0.2));
    color = mix(color, rim_black, smoothstep(0.82, 1.0, dist));

    float filaments = pow(fluid, 2.8) * 2.0;
    color += bright_green * filaments * rim;

    float alpha = rim * (1.0 - pow(u_close_progress, 2.5));
    return vec4(color, alpha);
}

void main() {
    vec2 centered = (v_uv - 0.5) * 2.0;
    float dist = length(centered);

    if (dist > 1.0) {
        discard;
    }

    vec4 portal_output;

    if (u_portal_mode == 1) {
        portal_output = render_black_hole(centered, dist);
    } else if (u_portal_mode == 2) {
        portal_output = render_white_hole(centered, dist);
    } else {
        portal_output = render_single_portal(centered, dist);
    }

    frag_color = vec4(portal_output.rgb, portal_output.a * u_alpha);
}
"""

DAMAGE_VERTEX_SHADER = """
#version 410 core
layout(location = 0) in vec3 in_position;
layout(location = 1) in vec2 in_uv;

out vec2 v_uv;

uniform mat4 u_mvp;

void main() {
    v_uv = in_uv;
    gl_Position = u_mvp * vec4(in_position, 1.0);
}
"""

DAMAGE_FRAGMENT_SHADER = """
#version 410 core
in vec2 v_uv;
out vec4 frag_color;

uniform sampler2D u_damage_tex;

void main() {
    vec4 damage_sample = texture(u_damage_tex, v_uv);
    if (damage_sample.a < 0.005) {
        discard;
    }
    frag_color = damage_sample;
}
"""

GUN_VERTEX_SHADER = """
#version 410 core
layout(location = 0) in vec3 in_position;
layout(location = 1) in vec3 in_normal;
layout(location = 2) in vec3 in_color;
layout(location = 3) in float in_emissive;

out vec3 v_normal;
out vec3 v_frag_pos;
out vec3 v_color;
out float v_emissive;

uniform mat4 u_mvp;
uniform mat4 u_model;

void main() {
    v_normal = mat3(transpose(inverse(u_model))) * in_normal;
    v_frag_pos = vec3(u_model * vec4(in_position, 1.0));
    v_color = in_color;
    v_emissive = in_emissive;

    gl_Position = u_mvp * vec4(in_position, 1.0);
}
"""

GUN_FRAGMENT_SHADER = """
#version 410 core
in vec3 v_normal;
in vec3 v_frag_pos;
in vec3 v_color;
in float v_emissive;

out vec4 frag_color;

uniform vec3  u_light_pos;
uniform vec3  u_view_pos;
uniform float u_bulb_glow;
uniform float u_alpha;

void main() {
    if (v_emissive > 0.5) {
        vec3 glow_color = vec3(0.28, 1.0, 0.18) * u_bulb_glow * 1.6;
        frag_color = vec4(glow_color, u_alpha);
        return;
    }

    vec3 normal = normalize(v_normal);
    vec3 light_dir = normalize(u_light_pos - v_frag_pos);
    float diff = max(dot(normal, light_dir), 0.0);

    vec3 view_dir = normalize(u_view_pos - v_frag_pos);
    vec3 reflect_dir = reflect(-light_dir, normal);
    float spec = pow(max(dot(view_dir, reflect_dir), 0.0), 16.0);

    vec3 ambient = 0.35 * v_color;
    vec3 diffuse = diff * v_color * 0.75;
    vec3 specular = spec * vec3(0.4);

    vec3 final_rgb = ambient + diffuse + specular;
    frag_color = vec4(final_rgb, u_alpha);
}
"""

BEAM_VERTEX_SHADER = """
#version 410 core
layout(location = 0) in vec3 in_position;

uniform mat4 u_mvp;

void main() {
    gl_Position = u_mvp * vec4(in_position, 1.0);
}
"""

BEAM_FRAGMENT_SHADER = """
#version 410 core
out vec4 frag_color;

uniform vec4 u_beam_color;

void main() {
    frag_color = u_beam_color;
}
"""

## BB EE

OVERLAY_QUAD_VERTEX_SHADER = """
#version 330 core
layout(location = 0) in vec2 in_position;
layout(location = 1) in vec2 in_uv;

out vec2 v_uv;

void main() {
    v_uv        = in_uv;
    gl_Position = vec4(in_position, 0.0, 1.0);
}
"""

OVERLAY_QUAD_FRAGMENT_SHADER = """
#version 330 core
in vec2 v_uv;
out vec4 frag_color;

uniform sampler2D sourceTexture;
uniform float     useTexture;
uniform vec3      solidColor;

void main() {
    if (useTexture > 0.5) {
        frag_color = vec4(texture(sourceTexture, v_uv).rgb, 1.0);
        return;
    }

    frag_color = vec4(solidColor, 1.0);
}
"""

# ??? Shader Definitions

QQQ_VERTEX_SHADER_SOURCE = """#version 330 core
layout (location = 0) in vec3 attributePosition;
layout (location = 1) in vec3 attributeNormal;
layout (location = 2) in float attributeMaterialType;

out vec3 FragmentPosition;
out vec3 SurfaceNormal;
flat out float MaterialType;

uniform mat4 model;
uniform mat4 view;
uniform mat4 projection;
uniform float time;
uniform float twitchIntensity;

void main() {
    vec3 calculatedPosition = attributePosition;
    float twitch = sin(time * 65.0 + calculatedPosition.y * 30.0) * 0.035 * twitchIntensity;
    float spasm = step(0.94, sin(time * 12.0 + calculatedPosition.y * 5.0)) * 0.08 * sin(time * 120.0);

    if (calculatedPosition.y > 0.8 && calculatedPosition.y < 2.0 && attributeMaterialType < 1.5) {
        float breathe = sin(time * 8.0) * 0.04;
        calculatedPosition.x += attributeNormal.x * breathe;
        calculatedPosition.z += attributeNormal.z * breathe;
    }

    calculatedPosition.x += twitch + spasm;
    calculatedPosition.z += cos(time * 55.0 + calculatedPosition.y * 22.0) * 0.035 * twitchIntensity;

    FragmentPosition = vec3(model * vec4(calculatedPosition, 1.0));
    SurfaceNormal = mat3(model) * attributeNormal;
    MaterialType = attributeMaterialType;

    gl_Position = projection * view * vec4(FragmentPosition, 1.0);
}
"""

QQQ_FRAGMENT_SHADER_SOURCE = """#version 330 core
out vec4 FragmentColor;

in vec3 FragmentPosition;
in vec3 SurfaceNormal;
flat in float MaterialType;

uniform vec3 viewPos;
uniform float time;

void main() {
    vec3 normalizedNormal = normalize(SurfaceNormal);
    vec3 viewDirection = normalize(viewPos - FragmentPosition);

    if (abs(MaterialType - 2.0) < 0.1) {
        FragmentColor = vec4(vec3(2.8, 0.2, 0.1) * (1.3 + 0.5 * sin(time * 25.0)), 1.0);
        return;
    }

    if (abs(MaterialType - 1.0) < 0.1) {
        float diffuseIntensity = max(dot(normalizedNormal, viewDirection), 0.0);
        FragmentColor = vec4(mix(vec3(0.85, 0.82, 0.70) * (0.2 + 0.8 * diffuseIntensity), vec3(0.4, 0.02, 0.02), 0.45), 1.0);
        return;
    }

    float diffuseIntensity = max(dot(normalizedNormal, viewDirection), 0.0);
    vec3 halfVector = normalize(viewDirection + viewDirection);
    float specularHighlight = pow(max(dot(normalizedNormal, halfVector), 0.0), 48.0);
    float fresnelFactor = pow(1.0 - max(dot(normalizedNormal, viewDirection), 0.0), 3.5);

    vec3 baseFlesh = vec3(0.04, 0.035, 0.03);
    vec3 slimeSpecular = vec3(0.7, 0.65, 0.6) * specularHighlight * 1.8;
    vec3 rimLight = vec3(0.2, 0.25, 0.22) * fresnelFactor * 2.2;

    FragmentColor = vec4(baseFlesh * (0.15 + 0.85 * diffuseIntensity) + slimeSpecular + rimLight, 1.0);
}
"""

# HUD Shader Definitions

HUD_VERTEX_SHADER_SOURCE = """#version 330 core
layout (location = 0) in vec2 attributePosition;
out vec2 TextureCoordinates;
uniform vec4 uRect;

void main() {
    TextureCoordinates = vec2(attributePosition.x, 1.0 - attributePosition.y);
    vec2 screenPosition = uRect.xy + attributePosition * uRect.zw;
    gl_Position = vec4(screenPosition, 0.0, 1.0);
}
"""

HUD_FRAGMENT_SHADER_SOURCE = """#version 330 core
out vec4 FragmentColor;
in vec2 TextureCoordinates;
uniform sampler2D hudTexture;

void main() {
    vec4 textureColor = texture(hudTexture, TextureCoordinates);

    if (textureColor.a < 0.02) {
        discard;
    }

    FragmentColor = textureColor;
}
"""

# Post Processing Shader Definitions

QUAD_VERTEX_SHADER_SOURCE = """#version 330 core
layout (location = 0) in vec2 attributePosition;
layout (location = 1) in vec2 attributeTextureCoordinates;
out vec2 TextureCoordinates;

void main() {
    TextureCoordinates = attributeTextureCoordinates;
    gl_Position = vec4(attributePosition.x, attributePosition.y, 0.0, 1.0);
}
"""

VHS_FRAGMENT_SHADER_SOURCE = """#version 330 core
out vec4 FragmentColor;
in vec2 TextureCoordinates;

uniform sampler2D screenTexture;
uniform float time;
uniform float glitchMultiplier;
uniform float introPhase;
uniform float cutToBlack;
uniform float realityTear;
uniform float jumpscareBlood;
uniform float derealization;
uniform float lobotomyIntensity;
uniform float heavyEyelids;
uniform float whiteBloom;
uniform float coldDesat;
uniform vec2 cameraTurnVector;
uniform float cameraTurnBlur;

float smoothMetaball(vec2 samplePoint, vec2 centerPoint, float radius) {
    float distanceLength = length(samplePoint - centerPoint);
    return smoothstep(radius, radius * 0.4, distanceLength);
}

vec3 cameraLensSample(vec2 coordinates) {
    vec3 centerSample = texture(screenTexture, clamp(coordinates, vec2(0.002), vec2(0.998))).rgb;
    vec2 motionOffset = cameraTurnVector * cameraTurnBlur * vec2(0.008, 0.008);
    vec3 motionBlurred = (
        texture(screenTexture, clamp(coordinates - motionOffset, vec2(0.002), vec2(0.998))).rgb +
        centerSample * 2.0 +
        texture(screenTexture, clamp(coordinates + motionOffset, vec2(0.002), vec2(0.998))).rgb
    ) * 0.25;

    return mix(centerSample, motionBlurred, cameraTurnBlur * 0.65);
}

void main() {
    if (cutToBlack > 0.5) {
        FragmentColor = vec4(0.0, 0.0, 0.0, 1.0);
        return;
    }

    vec2 coordinates = TextureCoordinates;

    if (lobotomyIntensity > 0.01) {
        coordinates.x += sin(coordinates.y * 14.0 + time * 3.5) * 0.012 * lobotomyIntensity;
        coordinates.y += cos(coordinates.x * 12.0 + time * 4.0) * 0.012 * lobotomyIntensity;
    }

    float totalGlitch = glitchMultiplier;

    if (totalGlitch > 1.2) {
        float rowJitter = step(0.92, fract(sin(floor(coordinates.y * 50.0) + time * 20.0) * 43758.5453));
        coordinates.x += (fract(sin(time * 30.0) * 43758.5453) - 0.5) * 0.04 * rowJitter * (totalGlitch - 1.0);
    }

    vec3 baseColor = (introPhase > 0.5) ? vec3(0.015, 0.02, 0.03) : cameraLensSample(coordinates);
    vec2 displacementDirection = coordinates - 0.5;
    float chromaticShift = 0.006 + 0.0015 * totalGlitch + lobotomyIntensity * 0.004;
    float redChannel = (introPhase > 0.5) ? baseColor.r :
                       mix(baseColor.r, texture(screenTexture, clamp(coordinates + displacementDirection * chromaticShift, vec2(0.002), vec2(0.998))).r, 0.88);
    float greenChannel = baseColor.g;
    float blueChannel = (introPhase > 0.5) ? baseColor.b :
                        mix(baseColor.b, texture(screenTexture, clamp(coordinates - displacementDirection * chromaticShift, vec2(0.002), vec2(0.998))).b, 0.88);
    vec3 resolvedColor = vec3(redChannel, greenChannel, blueChannel);

    if (coldDesat > 0.01) {
        float grayscale = dot(resolvedColor, vec3(0.299, 0.587, 0.114));
        vec3 coldTint = vec3(grayscale * 0.65, grayscale * 0.85, grayscale * 0.70);
        resolvedColor = mix(resolvedColor, coldTint, coldDesat);
    }

    if (derealization > 0.005) {
        vec3 shiftedColor = resolvedColor;
        shiftedColor.r = mix(resolvedColor.r, resolvedColor.r * 0.94 + resolvedColor.g * 0.09, derealization);
        shiftedColor.g = mix(resolvedColor.g, resolvedColor.g * 1.05 + resolvedColor.b * 0.05, derealization);
        shiftedColor.b = mix(resolvedColor.b, resolvedColor.b * 0.89 + resolvedColor.r * 0.11, derealization);
        shiftedColor = pow(shiftedColor, vec3(1.0 - 0.10 * derealization, 1.0 + 0.07 * derealization, 1.0 - 0.04 * derealization));
        resolvedColor = mix(resolvedColor, shiftedColor, clamp(derealization, 0.0, 1.0));
    }

    if (jumpscareBlood > 0.02) {
        vec2 bloodAspectCoordinates = coordinates;
        bloodAspectCoordinates.x *= 1.4;
        float bloodMetaballShape = smoothMetaball(bloodAspectCoordinates, vec2(0.7, 0.5), 0.38 * jumpscareBlood) +
                                   smoothMetaball(bloodAspectCoordinates, vec2(0.55, 0.65), 0.28 * jumpscareBlood);
        float dripEffect = smoothstep(0.7, 0.2, bloodAspectCoordinates.y + sin(bloodAspectCoordinates.x * 25.0) * 0.03) * 0.5 * jumpscareBlood;
        float totalBloodDensity = clamp(bloodMetaballShape + dripEffect, 0.0, 1.0);

        if (totalBloodDensity > 0.05) {
            resolvedColor = mix(resolvedColor, vec3(0.35, 0.01, 0.01) + vec3(0.3, 0.1, 0.1) * pow(totalBloodDensity, 4.0), totalBloodDensity * 0.95);
        }
    }

    if (heavyEyelids > 0.01) {
        float upperEyelid = smoothstep(0.0, 0.5, coordinates.y / (heavyEyelids * 0.75));
        float lowerEyelid = smoothstep(0.0, 0.5, (1.0 - coordinates.y) / (heavyEyelids * 0.75));
        resolvedColor *= clamp(upperEyelid * lowerEyelid, 0.0, 1.0);
    }

    if (whiteBloom > 0.01) {
        resolvedColor = mix(resolvedColor, vec3(1.15, 1.10, 1.02), whiteBloom);
    }

    if (int(gl_FragCoord.y) % 2 == 0) {
        resolvedColor *= 0.95;
    }

    float vignetteDistance = length((coordinates - 0.5) * vec2(1.0, 1.15));
    float vignetteFactor = 1.0 - 0.28 * smoothstep(0.30, 0.85, vignetteDistance);

    float distanceToRadarCorner = length(coordinates - vec2(1.0, 0.0));
    float radarProtectionMask = 1.0 - smoothstep(0.10, 0.88, distanceToRadarCorner);
    vignetteFactor = mix(vignetteFactor, 1.0, radarProtectionMask * 0.90);

    resolvedColor *= clamp(vignetteFactor, 0.0, 1.0);
    FragmentColor = vec4(pow(resolvedColor, vec3(1.0 / 1.05)), 1.0);
}
"""

GLYPH_VERTEX_SHADER = """#version 330 core
layout (location = 0) in vec2 aPos;
layout (location = 1) in vec2 aNormal;
layout (location = 2) in float aGlobalIdx;

uniform mat4 mvp;
uniform float uThickness;

flat out float vGlobalIdx;

void main() {
    gl_Position = mvp * vec4(aPos + (aNormal * uThickness * 0.5), 0.0, 1.0);
    vGlobalIdx = aGlobalIdx;
}
"""

GLYPH_FRAGMENT_SHADER = """#version 330 core

flat in float vGlobalIdx;
out vec4 FragColor;

uniform sampler1D uLevelsTex;

void main() {
    int idx         = int(vGlobalIdx + 0.5);
    vec2 texel      = texelFetch(uLevelsTex, idx, 0).rg;
    float level     = clamp(texel.r / 100.0, 0.0, 1.0);
    float highlight = clamp(texel.g, 0.0, 1.0);

    vec3 offColor       = vec3(0.2, 0.2, 0.2);
    vec3 onColor        = vec3(1.0, 1.0, 1.0);
    vec3 highlightColor = vec3(0.84, 0.08, 0.12);

    vec3 baseColor = mix(offColor, onColor, level);
    vec3 color     = mix(baseColor, highlightColor, highlight * (1.0 - level * 0.45));

    FragColor = vec4(color, 1.0);
}
"""

FLOATING_WINDOW_VERTEX_SHADER = """#version 410 core
layout (location = 0) in vec3 position;
layout (location = 1) in vec2 texCoord;

uniform mat4 u_curr_mvp;

out vec2 UV;

void main() {
    gl_Position = u_curr_mvp * vec4(position, 1.0);
    UV = texCoord;
}
"""

FLOATING_WINDOW_FRAGMENT_SHADER = """#version 410 core
in vec2 UV;
out vec4 color;

uniform vec4 u_rectColor;
uniform vec4 u_borderColor;
uniform float u_rectAlpha;
uniform float u_borderAlpha;
uniform float u_globalAlpha;
uniform float u_borderThicknessPixels;
uniform float u_radius;
uniform vec2 u_size;

float roundedBoxSDF(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + r;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

void main() {
    vec2 halfSize = u_size * 0.5;
    float dist_center = roundedBoxSDF((UV - 0.5) * u_size, halfSize, u_radius);
    
    float smoothing = fwidth(dist_center);
    
    float mask = smoothstep(smoothing, -smoothing, dist_center);
    
    if (mask * u_globalAlpha < 0.001) discard;

    float innerMask = smoothstep(smoothing, -smoothing, dist_center + u_borderThicknessPixels);

    vec4 borderCol = vec4(u_borderColor.rgb, u_borderColor.a * u_borderAlpha);
    vec4 rectCol = vec4(u_rectColor.rgb, u_rectColor.a * u_rectAlpha);

    vec4 finalColor = mix(borderCol, rectCol, innerMask);
    
    color = vec4(finalColor.rgb, finalColor.a * mask * u_globalAlpha);
}
"""

CASSETTE_VERTEX_SHADER_SOURCE = """#version 330 core
layout (location = 0) in vec3 attribute_position;
layout (location = 1) in vec3 attribute_normal;
layout (location = 2) in vec2 attribute_texture_coordinate;
layout (location = 3) in vec4 attribute_tangent;

uniform mat4 projection_matrix;
uniform mat4 view_matrix;
uniform mat4 model_matrix;
uniform float smear_intensity;
uniform float smear_phase;

out vec3 fragment_position;
out vec2 fragment_texture_coordinate;
out mat3 fragment_tangent_basis;

void main() {
    mat3 normal_matrix = mat3(transpose(inverse(model_matrix)));

    vec3 displaced_position = attribute_position;

    if (smear_intensity > 0.001) {
        float primary_wave = sin(displaced_position.y * 14.0 + smear_phase) * smear_intensity;
        float secondary_wave = cos(displaced_position.x * 10.0 - smear_phase * 1.6) * smear_intensity;

        displaced_position.x += primary_wave * 0.18;
        displaced_position.z += secondary_wave * 0.18;
        displaced_position.y += sin(displaced_position.z * 12.0 + smear_phase) * smear_intensity * 0.09;
    }

    vec4 world_position = model_matrix * vec4(displaced_position, 1.0);

    fragment_position = vec3(world_position);
    fragment_texture_coordinate = attribute_texture_coordinate;

    vec3 normal_vector = normalize(normal_matrix * attribute_normal);
    vec3 tangent_vector = normalize(normal_matrix * attribute_tangent.xyz);
    tangent_vector = normalize(tangent_vector - dot(tangent_vector, normal_vector) * normal_vector);
    vec3 bitangent_vector = cross(normal_vector, tangent_vector) * attribute_tangent.w;

    fragment_tangent_basis = mat3(tangent_vector, bitangent_vector, normal_vector);

    gl_Position = projection_matrix * view_matrix * world_position;
}
"""

CASSETTE_FRAGMENT_SHADER_SOURCE = """#version 330 core
in vec3 fragment_position;
in vec2 fragment_texture_coordinate;
in mat3 fragment_tangent_basis;

uniform vec3 camera_position;
uniform vec3 accent_color;
uniform vec3 button_light_position;
uniform float global_alpha;
uniform float iridescence_intensity;

uniform sampler2D base_color_sampler;
uniform sampler2D normal_sampler;
uniform sampler2D metallic_roughness_sampler;
uniform sampler2D emissive_sampler;

uniform int has_base_color_texture;
uniform int has_normal_texture;
uniform int has_metallic_roughness_texture;
uniform int has_emissive_texture;

out vec4 output_color;

void main() {
    vec4 base_sample = vec4(0.25, 0.25, 0.27, 1.0);

    if (has_base_color_texture == 1) {
        base_sample = texture(base_color_sampler, fragment_texture_coordinate);
    }

    if (base_sample.a < 0.1 || global_alpha < 0.001) {
        discard;
    }

    vec3 normal_vector = normalize(fragment_tangent_basis[2]);

    if (has_normal_texture == 1) {
        vec3 normal_map_sample = texture(normal_sampler, fragment_texture_coordinate).rgb * 2.0 - 1.0;
        normal_vector = normalize(fragment_tangent_basis * normal_map_sample);
    }

    float roughness_factor = 0.55;
    float metallic_factor = 0.15;

    if (has_metallic_roughness_texture == 1) {
        vec4 metallic_roughness_sample = texture(metallic_roughness_sampler, fragment_texture_coordinate);
        roughness_factor = clamp(metallic_roughness_sample.g, 0.04, 1.0);
        metallic_factor = clamp(metallic_roughness_sample.b, 0.0, 1.0);
    }

    vec3 emissive_color = vec3(0.0);

    if (has_emissive_texture == 1) {
        emissive_color = texture(emissive_sampler, fragment_texture_coordinate).rgb;
    }

    vec3 view_direction = normalize(camera_position - fragment_position);

    vec3 key_light_direction = normalize(vec3(0.7, 1.1, 1.4));
    vec3 fill_light_direction = normalize(vec3(-1.0, -0.4, 0.9));
    vec3 top_light_direction = normalize(vec3(0.0, 1.5, 0.2));

    float key_diffuse = max(dot(normal_vector, key_light_direction), 0.0);
    float fill_diffuse = max(dot(normal_vector, fill_light_direction), 0.0);
    float top_diffuse = max(dot(normal_vector, top_light_direction), 0.0);

    vec3 key_half_vector = normalize(key_light_direction + view_direction);
    float specular_power = mix(96.0, 4.0, roughness_factor);
    float specular_strength = pow(max(dot(normal_vector, key_half_vector), 0.0), specular_power);
    vec3 specular_tint = mix(vec3(0.04), base_sample.rgb, metallic_factor);
    vec3 specular_component = specular_tint * specular_strength * (1.2 - roughness_factor * 0.5);

    vec3 diffuse_albedo = base_sample.rgb * (1.0 - metallic_factor);
    vec3 button_light_vector = button_light_position - fragment_position;
    float button_light_distance = length(button_light_vector);
    vec3 button_light_direction = button_light_vector / max(button_light_distance, 0.0001);
    float button_light_diffuse = max(dot(normal_vector, button_light_direction), 0.0);
    float button_light_falloff = 1.0 - smoothstep(0.08, 1.15, button_light_distance);
    vec3 button_light_component = diffuse_albedo * accent_color
        * (0.12 + button_light_diffuse * 1.25)
        * pow(button_light_falloff, 1.6);

    vec3 ambient_component = diffuse_albedo * 0.52;
    vec3 diffuse_component = diffuse_albedo * (key_diffuse * 0.85 + fill_diffuse * 0.35 + top_diffuse * 0.25);

    vec3 resolved_rgb = (ambient_component + diffuse_component + specular_component + button_light_component + emissive_color * 1.6) * 0.78;

    if (iridescence_intensity > 0.001) {
        float fresnel_factor = 1.0 - clamp(dot(normal_vector, view_direction), 0.0, 1.0);
        vec3 rainbow_palette = 0.5 + 0.5 * cos(6.28318 * (vec3(0.0, 0.33, 0.67) + fresnel_factor * 2.2 + fragment_position.y * 0.4));
        vec3 rainbow_highlight = rainbow_palette * pow(fresnel_factor, 1.3) * 1.8;
        resolved_rgb = mix(resolved_rgb, resolved_rgb + rainbow_highlight, iridescence_intensity);
    }

    output_color = vec4(resolved_rgb, base_sample.a * global_alpha);
}
"""

# Settings Schema

class SettingsDictionaryMeta(type):
    def __getitem__(cls, item: str) -> list:
        return cls()[item]

    def items(cls) -> object:
        return cls().items()

    def values(cls) -> object:
        return cls().values()

    def keys(cls) -> object:
        return cls().keys()

    def get(
            cls,
            key:     str,
            default: object = None
        ) -> object:

        return cls().get(key, default)

    def __iter__(cls) -> object:
        return iter(cls())

class SettingsDict(dict, metaclass = SettingsDictionaryMeta):
    candidate_refresh_rates = [30, 60, 75, 90, 120, 144, 165, 240, 360, 480]

    def __init__(self) -> None:
        super().__init__(self.build())

    @staticmethod
    def get_maximum_screen_refresh_rate() -> int:
        application = QGuiApplication.instance()

        if not application:
            return 60

        screens = application.screens()

        if not screens and application.primaryScreen():
            screens = [application.primaryScreen()]

        refresh_rates = [
            round(screen.refreshRate())
            for screen in screens
            if screen and screen.refreshRate() > 0
        ]

        if not refresh_rates:
            return 60

        return max(refresh_rates)

    @classmethod
    def get_frames_per_second_options(cls) -> tuple[dict[str, int], str]:
        application = QGuiApplication.instance()

        if not application:
            frames_per_second_map = {str(rate): rate for rate in cls.candidate_refresh_rates}
            return frames_per_second_map, "60"

        maximum_rate = cls.get_maximum_screen_refresh_rate()
        valid_rates  = [rate for rate in cls.candidate_refresh_rates if rate <= maximum_rate]

        if maximum_rate > 30 and maximum_rate not in valid_rates:
            valid_rates.append(maximum_rate)
            valid_rates.sort()

        if not valid_rates:
            valid_rates = [30, 60]

        frames_per_second_map = {str(rate): rate for rate in valid_rates}
        default_selection     = str(maximum_rate) if str(maximum_rate) in frames_per_second_map else "60"

        return frames_per_second_map, default_selection

    @staticmethod
    def get_animation_styles() -> tuple[dict[str, str], str]:
        styles_map = {}

        from System.Interface.Windows.WindowAnimationStyles import WindowAnimationStyle
        styles_map = WindowAnimationStyle.get_available_styles()

        if not styles_map:
            candidate_paths = [
                Path(__file__).parent.parent / "Interface" / "Animation" / "Styles",
                Path(__file__).parent / "Animation" / "Styles",
                Path(Utils.get_resource_path("Animation/Styles"))
            ]

            for styles_directory in candidate_paths:
                if not styles_directory.is_dir():
                    continue

                for file_path in sorted(styles_directory.glob("*.json")):
                    try:
                        with file_path.open("r", encoding = "utf-8") as file:
                            data = json.load(file)

                        display_name             = data.get("title") or data.get("name") or file_path.stem.capitalize()
                        styles_map[display_name] = file_path.stem

                    except Exception:
                        continue

                if styles_map:
                    break

        styles_map    = {"Disabled": "disabled", **styles_map}
        default_style = "Bouncy" if "Bouncy" in styles_map else next(iter(styles_map.keys()))

        return styles_map, default_style

    @classmethod
    def build(cls) -> dict[str, list]:
        frames_per_second_map, default_frames_per_second = cls.get_frames_per_second_options()
        styles_map, default_style                        = cls.get_animation_styles()

        sections = {
            "Performance": [
                {
                    "type":    "selector",
                    "title":   "OpenGL MSAA: Requires restart.",
                    "key":     "msaa",
                    "map": {
                        "Off": 0,
                        "2x":  2,
                        "4x":  4,
                        "8x":  8
                    },
                    "default": "4x"
                },
                {
                    "type":        "checkbox",
                    "title":       "CPU Antialiasing",
                    "key":         "antialiasing",
                    "description": "Antialiasing on CPU rendered components.",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Compositor GPU Rendering",
                    "key":         "gpu",
                    "description": "May improve smoothness. Requires restart.",
                    "default":     True
                },
                {
                    "type":    "selector",
                    "title":   "Waveform Tile Width",
                    "key":     "tile_width",
                    "map": {
                        "256":  256,
                        "512":  512,
                        "1024": 1024
                    },
                    "default": "512"
                },
                {
                    "type":        "checkbox",
                    "title":       "Rounded Glyph Corners",
                    "description": "Draws glyphs with rounded corners. Disabling may slightly improve rendering performance.",
                    "key":         "glyph_rounded_corners",
                    "default":     True
                }
            ],

            "Scrolling and Zoom": [
                {
                    "type":    "selector",
                    "title":   "Trackpad Scroll Mode",
                    "key":     "trackpad_scroll_mode",
                    "map": {
                        "Classic":     "classic",
                        "Directional": "directional"
                    },
                    "default": "Classic"
                },
                {
                    "type":        "slider",
                    "title":       "Zoom Step",
                    "description": "Zoom sensitivity multiplier per wheel notch.",
                    "unit":        "pr",
                    "min":         10,
                    "max":         300,
                    "key":         "zoom_step_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Horizontal Scroll Acceleration",
                    "description": "Multiplier for horizontal scrolling acceleration.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         300,
                    "key":         "scroll_acceleration_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Scroll Smoothing",
                    "description": "0 disables smoothing entirely. 100 is standard fluid motion.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         200,
                    "key":         "scroll_smoothing_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Scroll Inertia",
                    "description": "0 disables swipe inertia. 100 is natural decay.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         200,
                    "key":         "scroll_inertia_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Menu Scroll Sensitivity",
                    "description": "Response speed in menus. 100 is standard.",
                    "unit":        "pr",
                    "min":         25,
                    "max":         250,
                    "key":         "wheel_scroll_sensitivity_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Menu Inertia Retention",
                    "description": "How long momentum stays in menus. 100 is standard deceleration.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         150,
                    "key":         "inertia_deceleration_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Spring Stiffness",
                    "description": "Spring stiffness multiplier. 100 is standard stiffness.",
                    "unit":        "pr",
                    "min":         20,
                    "max":         500,
                    "key":         "scroll_spring_stiffness_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Spring Damping",
                    "description": "Spring damping multiplier. 100 is standard damping.",
                    "unit":        "pr",
                    "min":         20,
                    "max":         300,
                    "key":         "scroll_spring_damping_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Overscroll Elasticity",
                    "description": "Elastic resistance at edges. 100 is standard resistance.",
                    "unit":        "pr",
                    "min":         25,
                    "max":         200,
                    "key":         "overscroll_elasticity_percent",
                    "default":     100
                }
            ],

            "Interface": [
                {
                    "type":    "selector",
                    "title":   "Window Animation Style",
                    "key":     "animation_style",
                    "map":     styles_map,
                    "default": default_style
                },
                {
                    "type":        "slider",
                    "title":       "Animation Duration Multiplier",
                    "unit":        "pr",
                    "min":         5,
                    "max":         300,
                    "key":         "animation_speed_percent",
                    "default":     100
                },
                {
                    "type":    "selector",
                    "title":   "Target FPS",
                    "key":     "target_fps",
                    "map":     frames_per_second_map,
                    "default": default_frames_per_second
                },
                {
                    "type":        "checkbox",
                    "title":       "Animated Custom Cursor",
                    "description": "Replaces the system cursor with an animated stylish cursor.",
                    "key":         "custom_cursor",
                    "default":     False
                },
                {
                    "type":        "checkbox",
                    "title":       "Limit Custom Cursor to 60 FPS",
                    "description": "Throttles the animated cursor updates to 60 FPS.",
                    "key":         "cursor_throttle_60fps",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Cursor Button Magnetism",
                    "description": "Snaps and morphs the cursor to buttons on hover.",
                    "key":         "cursor_magnetic_buttons",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Cursor Rubber Tail",
                    "description": "Enables the stretchy blob tail when moving the custom cursor.",
                    "key":         "cursor_rubber_tail",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Cursor Scroll Orbit",
                    "description": "Shows an orbiting dot around the custom cursor while scrolling.",
                    "key":         "cursor_scroll_orbit",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Floating Window Background Effects",
                    "key":         "floating_window_animations",
                    "description": "Enables floating background animations.",
                    "default":     True
                },
                {
                    "type":        "slider",
                    "title":       "Window 3D Hover Tilt",
                    "description": "0 disables tilt completely. 100 is standard tilt depth.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         250,
                    "key":         "window_hover_tilt_percent",
                    "default":     100
                },
                {
                    "type":        "checkbox",
                    "title":       "BPM Animations",
                    "description": "Enables all beat - synced animations across the application.",
                    "key":         "bpm_animations",
                    "default":     True
                },
                {
                    "type":        "selector",
                    "title":       "Window BPM Animation Style",
                    "description": "Beat animation style for floating windows during playback.",
                    "key":         "window_bpm_animation_style",
                    "map": {
                        "Disabled": "disabled",
                        "Pulse":    "pulse",
                        "Punch":    "punch"
                    },
                    "default":     "Pulse"
                },
                {
                    "type":        "slider",
                    "title":       "Glyph Animation Dosage",
                    "description": "Controls all glyph animations.",
                    "unit":        "üg",
                    "min":         0,
                    "max":         15,
                    "step":        5,
                    "key":         "glyph_animation",
                    "default":     10
                },
                {
                    "type":        "slider",
                    "title":       "Selector Animation Dosage",
                    "description": "Controls selector pill and hover animations.",
                    "unit":        "üg",
                    "min":         0,
                    "max":         15,
                    "step":        5,
                    "key":         "selector_animation",
                    "default":     10
                },
                {
                    "type":        "slider",
                    "title":       "Playhead Animation Dosage",
                    "description": "Controls playhead animations.",
                    "unit":        "üg",
                    "min":         0,
                    "max":         15,
                    "step":        5,
                    "key":         "playhead_animations",
                    "default":     10
                },
                {
                    "type":        "slider",
                    "title":       "Slider Animation Dosage",
                    "description": "Controls slider bar and value text animations.",
                    "unit":        "üg",
                    "min":         0,
                    "max":         15,
                    "step":        5,
                    "key":         "slider_animation",
                    "default":     10
                },
                {
                    "type":        "slider",
                    "title":       "Marquee Animation Dosage",
                    "description": "Controls marquee selection, damping, and hide animations.",
                    "unit":        "üg",
                    "min":         0,
                    "max":         15,
                    "step":        5,
                    "key":         "marquee_hide_animation",
                    "default":     10
                },
                {
                    "type":        "slider",
                    "title":       "Textbox Animation Dosage",
                    "key":         "textbox_animations",
                    "description": "Controls textbox typing, arrow, glitch, and pulse animations.",
                    "unit":        "üg",
                    "min":         0,
                    "max":         15,
                    "step":        5,
                    "default":     10
                },
                {
                    "type":        "slider",
                    "title":       "Button Animation Dosage",
                    "description": "Controls button hover, press, corruption, and refusal animations.",
                    "unit":        "üg",
                    "min":         0,
                    "max":         15,
                    "step":        5,
                    "key":         "button_animation",
                    "default":     10
                }
            ],

            "Audio": [
                {
                    "type":        "delay_setup",
                    "description": "Audio Latency.\nPress Space to the beat.",
                    "key":         "audio_delay_ms",
                    "default":     0
                },
                {
                    "type":    "selector",
                    "title":   "Audio Blocksize",
                    "key":     "audio_blocksize",
                    "map": {
                        "32":   32,
                        "64":   64,
                        "128":  128,
                        "256":  256,
                        "512":  512,
                        "1024": 1024,
                        "2048": 2048,
                        "4096": 4096
                    },
                    "default": "128"
                },
                {
                    "type":        "slider",
                    "title":       "Sound Effects Master Volume",
                    "description": "0 fully mutes all interface sounds.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "sound_effect_volume",
                    "default":     100
                },
                {
                    "type":        "checkbox",
                    "title":       "Sound Tone Variation",
                    "description": "Enables dynamic tonal variation for repeated UI sounds.",
                    "key":         "sound_tone_effects",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Stereo UI Sounds",
                    "description": "Enables stereo panning for timeline and interface sounds based on position.",
                    "key":         "sound_pan_effects",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Startup Sound",
                    "description": "Enables a sound effect on application startup.",
                    "key":         "startup_sound",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Shutdown Sound",
                    "description": "Enables a sound effect on application shutdown.",
                    "key":         "shutdown_sound",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Glyph Spawn Sound",
                    "description": "Enables a sound effect when a glyph is spawned.",
                    "key":         "glyph_spawn_sound",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Other Glyph Sounds",
                    "description": "Enables nudging and moving sounds.",
                    "key":         "other_glyph_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Glyph Deletion Sound",
                    "description": "Enables a sound effect when a glyph is deleted.",
                    "key":         "glyph_deletion_sound",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Glyph Copy Sound",
                    "description": "Enables a sound effect when glyphs are copied.",
                    "key":         "glyph_copy_sound",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Glyph Duplication Sound",
                    "description": "Enables a sound effect when a glyph is duplicated.",
                    "key":         "glyph_duplication_sound",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Glyph Stack Sounds",
                    "description": "Enables sound effects when stacking or unstacking glyphs.",
                    "key":         "glyph_stack_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Brightness Adjustment Sound",
                    "description": "Enables a sound effect when adjusting brightness.",
                    "key":         "brightness_adjustment_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Playhead Sounds",
                    "description": "Enables sound effects on playhead actions.",
                    "key":         "playhead_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Timeline Jump Sound",
                    "description": "Enables a sound effect when jumping to the start or end of a timeline.",
                    "key":         "timeline_jump_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Rewind Sounds",
                    "description": "Enables a sound effect when edge scrolling.",
                    "key":         "rewind_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Checkbox Sounds",
                    "description": "Enables sound effects when toggling checkboxes.",
                    "key":         "checkbox_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Selector Sounds",
                    "description": "Enables sound effects when changing selector values.",
                    "key":         "selector_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Textbox Sounds",
                    "description": "Enables sound effects on textbox actions.",
                    "key":         "textbox_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Context Menu Sounds",
                    "description": "Enables sound effects on context menu actions.",
                    "key":         "context_menu_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Floating Window Sounds",
                    "description": "Enables sound effects on floating window actions.",
                    "key":         "floating_window_sounds",
                    "default":     True
                },
                {
                    "type":        "checkbox",
                    "title":       "Drag and Drop Sounds",
                    "description": "Enables sound effects when dragging and dropping files.",
                    "key":         "drag_drop_sounds",
                    "default":     True
                }
            ],

            "User Experience": [
                {
                    "type":        "tutorial_reset",
                    "description": f"Interactive Tutorial.\n{'Show again on the next project load.' if current_settings['_tutorial_shown'] else '''You haven't seen the tutorial yet.'''}",
                    "key":         "_tutorial_shown",
                    "button_text": "Reset",
                    "default":     False
                },
                {
                    "type":        "checkbox",
                    "title":       "Enable Quit Dialog",
                    "description": "Enables confirmation dialog before closing.",
                    "default":     True,
                    "key":         "quit_dialog"
                },
                {
                    "type":    "selector",
                    "title":   "Mouse Click Behavior",
                    "key":     "mouse_click_behavior",
                    "map": {
                        "Normal": "normal",
                        "Fast":   "fast"
                    },
                    "default": "Normal"
                },
                {
                    "type":    "selector",
                    "title":   "Playhead Anchor Position",
                    "key":     "playhead_position",
                    "map": {
                        "Left":   0.25,
                        "Center": 0.50,
                        "Right":  0.75
                    },
                    "default": "Left"
                },
                {
                    "type":    "slider",
                    "title":   "Playhead Arrow Increment",
                    "min":     1,
                    "max":     10,
                    "key":     "arrow_increment",
                    "unit":    "ms",
                    "default": 1
                },
                {
                    "type":    "slider",
                    "title":   "Glyph Nudge Step",
                    "unit":    "ms",
                    "min":     1,
                    "max":     100,
                    "key":     "glyph_nudge_step_ms",
                    "unit":    "ms",
                    "default": 10
                },
                {
                    "type":        "slider",
                    "title":       "Default Timeline Scale",
                    "description": "Default timeline zoom factor. 100 is base scale.",
                    "unit":        "pr",
                    "min":         50,
                    "max":         300,
                    "key":         "default_scaling_percent",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Waveform Visual Smoothing",
                    "description": "0 is raw wave, 100 is standard balanced smoothing.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         200,
                    "key":         "waveform_smoothing_percent",
                    "default":     100
                },
                {
                    "type":    "slider",
                    "title":   "Brightness Step",
                    "min":     1,
                    "max":     25,
                    "key":     "brightness_step",
                    "unit":    "pr",
                    "default": 5
                },
                {
                    "type":    "slider",
                    "title":   "Default Glyph Duration",
                    "unit":    "ms",
                    "min":     5,
                    "max":     5000,
                    "step":    5,
                    "key":     "default_glyph_duration_ms",
                    "default": 100
                },
                {
                    "type":    "slider",
                    "title":   "Default Glyph Brightness",
                    "unit":    "pr",
                    "min":     5,
                    "max":     100,
                    "step":    5,
                    "key":     "default_glyph_brightness",
                    "default": 100
                },
                {
                    "type":    "slider",
                    "title":   "Glyph Resize Handle Width",
                    "unit":    "px",
                    "min":     4,
                    "max":     25,
                    "key":     "glyph_resize_handle_width",
                    "default": 10
                },
                {
                    "type":    "selector",
                    "title":   "Playback Stop Mode",
                    "key":     "playback_stop_mode",
                    "map": {
                        "Pause":  "pause",
                        "Return": "return"
                    },
                    "default": "Pause"
                }
            ],

            "Dev": [
                {
                    "type":        "checkbox",
                    "title":       "FloatingWindow Debugging",
                    "description": "Enables debugging for the FloatingWindow class. Slows down the app.",
                    "key":         "floating_window_debugging",
                    "default":     False
                },
                {
                    "type":        "checkbox",
                    "key":         "glyph_cache_debug_window",
                    "title":       "Glyph Cache Inspector",
                    "description": "Show floating window with live glyph cache states.",
                    "default":     False
                },
                {
                    "type":        "checkbox",
                    "key":         "adhd_mode",
                    "title":       "ADHD Mode",
                    "description": "Good luck focusing.",
                    "default":     False
                }
            ]
        }

        if sys.platform == "darwin":
            sections["Haptics"] = [
                {
                    "type":        "slider",
                    "title":       "Haptic Strength",
                    "description": "Overall trackpad vibration strength. 0 disables haptics.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "haptics_strength",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Checkbox Haptics",
                    "description": "Strength of checkbox toggle and settle feedback. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "checkbox_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Glyph Resize Haptics",
                    "description": "Strength of subtle ticks while resizing glyphs. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "glyph_resize_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Glyph Move Haptics",
                    "description": "Strength of subtle ticks while moving glyphs. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "glyph_move_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Keyframe Haptics",
                    "description": "Strength of keyframe edit and drag ticks. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "keyframe_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Marquee Haptics",
                    "description": "Strength of marquee start, drag, and beat ticks. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "marquee_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Playhead Haptics",
                    "description": "Strength of the landing tick when the playhead arrives. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "playhead_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Track Card Haptics",
                    "description": "Strength of track card tilt, open, and flip feedback. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "track_card_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Trimming Waveform Haptics",
                    "description": "Strength of trimming waveform handle, contour, and status feedback. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "trimming_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Segment Haptics",
                    "description": "Strength of segmented bar and matrix editing feedback. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "segment_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Image Cropper Haptics",
                    "description": "Strength of crop handle grab, drag, and reset feedback. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "cropper_haptics",
                    "default":     100
                },
                {
                    "type":        "slider",
                    "title":       "Deletion Feedback Haptics",
                    "description": "Strength of the snap-and-echo project deletion feedback. 0 disables it.",
                    "unit":        "pr",
                    "min":         0,
                    "max":         100,
                    "key":         "deletion_haptics",
                    "default":     100
                }
            ]

        return sections

# Dot Matrix Font

DOT_FONT = {
    'A': [[0,1,0],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'B': [[1,1,0],     [1,0,1],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'C': [[0,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [0,1,1]    ],
    'D': [[1,1,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,0]    ],
    'E': [[1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,1,1]    ],
    'F': [[1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,0,0]    ],
    'G': [[0,1,1],     [1,0,0],     [1,0,1],     [1,0,1],     [0,1,1]    ],
    'H': [[1,0,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'I': [[1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [1,1,1]    ],
    'J': [[0,0,1],     [0,0,1],     [0,0,1],     [1,0,1],     [0,1,0]    ],
    'K': [[1,0,1],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1]    ],
    'L': [[1,0,0],     [1,0,0],     [1,0,0],     [1,0,0],     [1,1,1]    ],
    'M': [[1,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'N': [[1,1,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'O': [[0,1,0],     [1,0,1],     [1,0,1],     [1,0,1],     [0,1,0]    ],
    'P': [[1,1,0],     [1,0,1],     [1,1,0],     [1,0,0],     [1,0,0]    ],
    'Q': [[0,1,0],     [1,0,1],     [1,0,1],     [1,1,1],     [0,1,1]    ],
    'R': [[1,1,0],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1]    ],
    'S': [[0,1,1],     [1,0,0],     [0,1,0],     [0,0,1],     [1,1,0]    ],
    'T': [[1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [0,1,0]    ],
    'U': [[1,0,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1]    ],
    'V': [[1,0,1],     [1,0,1],     [1,0,1],     [0,1,0],     [0,1,0]    ],
    'W': [[1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [1,0,1]    ],
    'X': [[1,0,1],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1]    ],
    'Y': [[1,0,1],     [1,0,1],     [0,1,0],     [0,1,0],     [0,1,0]    ],
    'Z': [[1,1,1],     [0,0,1],     [0,1,0],     [1,0,0],     [1,1,1]    ],

    'a': [[0,0,0],     [0,1,1],     [1,0,1],     [1,1,1],     [0,1,1]    ],
    'b': [[0,0,0],     [1,0,0],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'c': [[0,0,0],     [0,1,1],     [1,0,0],     [1,0,0],     [0,1,1]    ],
    'd': [[0,0,0],     [0,0,1],     [0,1,1],     [1,0,1],     [0,1,1]    ],
    'e': [[0,0,0],     [0,1,0],     [1,1,1],     [1,0,0],     [0,1,1]    ],
    'f': [[0,0,0],     [0,1,1],     [0,1,0],     [0,1,1],     [0,1,0]    ],
    'g': [[0,1,1],     [1,0,1],     [0,1,1],     [0,0,1],     [1,1,0]    ],
    'h': [[0,0,0],     [1,0,0],     [1,1,0],     [1,0,1],     [1,0,1]    ],
    'l': [[0],         [1],         [1],         [1],         [1]        ],
    'i': [[1],         [0],         [1],         [1],         [1]        ],
    'k': [[0,0,0],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1]    ],
    'm': [[0,0,0,0,0], [1,1,1,1,1], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1]],
    'n': [[0,0,0],     [1,1,0],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'o': [[0,0,0],     [0,1,0],     [1,0,1],     [1,0,1],     [0,1,0]    ],
    'p': [[0,0,0],     [1,1,0],     [1,0,1],     [1,1,0],     [1,0,0]    ],
    'r': [[0,0,0],     [1,1,0],     [1,0,1],     [1,0,0],     [1,0,0]    ],
    's': [[0,0,0],     [0,1,1],     [0,1,0],     [0,0,1],     [1,1,1]    ],
    'q': [[0,0,0],     [0,1,1],     [1,0,1],     [0,1,1],     [0,0,1]    ],
    't': [[0,0,0],     [0,1,0],     [1,1,1],     [0,1,0],     [0,1,1]    ],
    'u': [[0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [0,1,1]    ],
    'v': [[0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [0,1,0]    ],
    'w': [[0,0,0,0,0], [1,0,1,0,1], [1,0,1,0,1], [1,1,1,1,1], [1,0,1,0,1]],
    'x': [[0,0,0],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1]    ],
    'y': [[0,0,0],     [1,0,1],     [1,1,1],     [0,0,1],     [1,1,0]    ],
    'z': [[0,0,0],     [1,1,1],     [0,1,0],     [1,0,0],     [1,1,1]    ],
    'j': [[0,1],       [0,0],       [0,1],       [0,1],       [1,0]      ],

    'А': [[0,1,0],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'Б': [[1,1,1],     [1,0,0],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'В': [[1,1,0],     [1,0,1],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'Г': [[1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [1,0,0]    ],
    'Д': [[0,1,1],     [0,1,0],     [0,1,0],     [1,1,1],     [1,0,1]    ],
    'Е': [[1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,1,1]    ],
    'Ё': [[0,1,0],     [1,1,1],     [1,0,0],     [1,1,0],     [1,1,1]    ],
    'Ж': [[1,0,1],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1]    ],
    'З': [[1,1,0],     [0,0,1],     [0,1,0],     [0,0,1],     [1,1,0]    ],
    'И': [[1,0,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'Й': [[1,1,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'К': [[1,0,1],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1]    ],
    'Л': [[0,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'М': [[1,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'Н': [[1,0,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'О': [[0,1,0],     [1,0,1],     [1,0,1],     [1,0,1],     [0,1,0]    ],
    'П': [[1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'Р': [[1,1,0],     [1,0,1],     [1,1,0],     [1,0,0],     [1,0,0]    ],
    'С': [[0,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [0,1,1]    ],
    'Т': [[1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [0,1,0]    ],
    'У': [[1,0,1],     [1,0,1],     [0,1,1],     [0,0,1],     [0,1,1]    ],
    'Ф': [[0,1,0],     [1,1,1],     [1,1,1],     [0,1,0],     [0,1,0]    ],
    'Х': [[1,0,1],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1]    ],
    'Ц': [[1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,1]    ],
    'Ч': [[1,0,1],     [1,0,1],     [0,1,1],     [0,0,1],     [0,0,1]    ],
    'Ш': [[1,0,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1]    ],
    'Щ': [[1,0,1,0,0], [1,0,1,0,0], [1,0,1,0,0], [1,1,1,0,0], [0,0,0,1,1]],
    'Ъ': [[1,1,0],     [0,1,0],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'Ы': [[1,0,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,1,1]    ],
    'Ь': [[1,0,0],     [1,0,0],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'Э': [[1,1,0],     [0,0,1],     [0,1,1],     [0,0,1],     [1,1,0]    ],
    'Ю': [[1,1,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,1,1]    ],
    'Я': [[0,1,1],     [1,0,1],     [0,1,1],     [1,0,1],     [1,0,1]    ],

    'а': [[0,0,0],     [0,1,1],     [1,0,1],     [1,1,1],     [0,1,1]    ],
    'б': [[1,1,0],     [1,0,0],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'в': [[0,0,0],     [1,1,0],     [1,1,1],     [1,0,1],     [1,1,1]    ],
    'г': [[0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0]    ],
    'д': [[0,1,0],     [0,1,0],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'е': [[0,0,0],     [0,1,0],     [1,1,1],     [1,0,0],     [0,1,1]    ],
    'ё': [[0,1,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,1]    ],
    'ж': [[0,0,0],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1]    ],
    'з': [[0,0,0],     [1,1,1],     [0,1,1],     [0,0,1],     [1,1,1]    ],
    'и': [[0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1]    ],
    'й': [[1,0,1],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1]    ],
    'к': [[0,0,0],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1]    ],
    'л': [[0,0,0],     [0,1,1],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'м': [[0,0,0,0,0], [1,1,1,1,1], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1]],
    'н': [[0,0,0],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1]    ],
    'о': [[0,0,0],     [0,1,0],     [1,0,1],     [1,0,1],     [0,1,0]    ],
    'п': [[0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1]    ],
    'р': [[0,0,0],     [1,1,0],     [1,0,1],     [1,1,0],     [1,0,0]    ],
    'с': [[0,0,0],     [0,1,1],     [1,0,0],     [1,0,0],     [0,1,1]    ],
    'т': [[0,0,0,0,0], [1,1,1,1,1], [0,0,1,0,0], [0,0,1,0,0], [0,0,1,0,0]],
    'у': [[0,0,0],     [1,0,1],     [1,1,1],     [0,0,1],     [1,1,0]    ],
    'ф': [[0,1,0],     [1,1,1],     [1,1,1],     [0,1,0],     [0,1,0]    ],
    'х': [[0,0,0],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1]    ],
    'ц': [[0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,1]    ],
    'ч': [[0,0,0],     [1,0,1],     [0,1,1],     [0,0,1],     [0,0,1]    ],
    'ш': [[0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1]    ],
    'щ': [[0,0,0,0,0], [1,0,1,0,0], [1,0,1,0,0], [1,1,1,0,0], [0,0,0,1,1]],
    'ъ': [[0,1,0],     [0,1,0],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'ы': [[0,0,0],     [1,0,1],     [1,1,1],     [1,0,1],     [1,1,1]    ],
    'ь': [[0,0,0],     [1,0,0],     [1,1,0],     [1,0,1],     [1,1,0]    ],
    'э': [[0,0,0],     [1,1,0],     [0,1,1],     [0,0,1],     [1,1,0]    ],
    'ю': [[0,0,0,0,0], [1,0,1,1,0], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,1,0]],
    'я': [[0,0,0],     [0,1,1],     [1,0,1],     [0,1,1],     [1,0,1]    ],

    '1': [[0,1,0],     [1,1,0],     [0,1,0],     [0,1,0],     [1,1,1]    ],
    '2': [[1,1,1],     [0,0,1],     [1,1,1],     [1,0,0],     [1,1,1]    ],
    '3': [[1,1,1],     [0,0,1],     [0,1,1],     [0,0,1],     [1,1,1]    ],
    '4': [[1,0,1],     [1,0,1],     [1,1,1],     [0,0,1],     [0,0,1]    ],
    '5': [[1,1,1],     [1,0,0],     [1,1,1],     [0,0,1],     [1,1,1]    ],
    '6': [[1,1,1],     [1,0,0],     [1,1,1],     [1,0,1],     [1,1,1]    ],
    '7': [[1,1,1],     [0,0,1],     [0,1,0],     [0,1,0],     [0,1,0]    ],
    '8': [[1,1,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,1,1]    ],
    '9': [[1,1,1],     [1,0,1],     [1,1,1],     [0,0,1],     [1,1,1]    ],
    '0': [[1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1]    ],

    ',': [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,0],     [0,1,0]    ],
    '?': [[1,1,1],     [0,0,1],     [0,1,1],     [0,0,0],     [0,1,0]    ],
    '-': [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,0],     [0,0,0]    ],
    '+': [[0,0,0],     [0,1,0],     [1,1,1],     [0,1,0],     [0,0,0]    ],
    '.': [[0],         [0],         [0],         [0],         [1]        ],
    '!': [[1],         [1],         [1],         [0],         [1]        ],
    ':': [[0],         [1],         [0],         [1],         [0]        ],
    ' ': [[0],         [0],         [0],         [0],         [0]        ]
}

MATRIX_FONT = {
    " ": [[0,0],       [0,0],       [0,0],       [0,0],       [0,0],       [0,0],       [0,0],       [0,0]      ],
    "!": [[0],         [0],         [1],         [1],         [1],         [0],         [1],         [0]        ],
    "?": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [0,1,1],     [0,0,0],     [0,1,0],     [0,0,0]    ],
    ".": [[0],         [0],         [0],         [0],         [0],         [0],         [1],         [0]        ],
    ",": [[0,0],       [0,0],       [0,0],       [0,0],       [0,0],       [0,0],       [0,1],       [1,0]      ],
    ":": [[0],         [0],         [0],         [1],         [0],         [1],         [0],         [0]        ],
    ";": [[0,0],       [0,0],       [0,0],       [0,1],       [0,0],       [0,1],       [0,1],       [1,0]      ],
    "-": [[0,0,0],     [0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,0,0],     [0,0,0],     [0,0,0]    ],
    "_": [[0,0,0],     [0,0,0],     [0,0,0],     [0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,0,0]    ],
    "+": [[0,0,0],     [0,0,0],     [0,0,0],     [0,1,0],     [1,1,1],     [0,1,0],     [0,0,0],     [0,0,0]    ],
    "=": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,0,0],     [1,1,1],     [0,0,0],     [0,0,0]    ],
    "/": [[0,0,0],     [0,0,0],     [0,0,1],     [0,0,1],     [0,1,0],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "\\":[[0,0,0],     [0,0,0],     [1,0,0],     [1,0,0],     [0,1,0],     [0,0,1],     [0,0,1],     [0,0,0]    ],
    "(": [[0,0],       [0,0],       [1,1],       [1,0],       [1,0],       [1,0],       [1,1],       [0,0]      ],
    ")": [[0,0],       [0,0],       [1,1],       [0,1],       [0,1],       [0,1],       [1,1],       [0,0]      ],
    "[": [[0,0],       [0,0],       [1,1],       [1,0],       [1,0],       [1,0],       [1,1],       [0,0]      ],
    "]": [[0,0],       [0,0],       [1,1],       [0,1],       [0,1],       [0,1],       [1,1],       [0,0]      ],
    "{": [[0,0,0],     [0,0,0],     [0,1,1],     [0,1,0],     [1,1,0],     [0,1,0],     [0,1,1],     [0,0,0]    ],
    "}": [[0,0,0],     [0,0,0],     [1,1,0],     [0,1,0],     [0,1,1],     [0,1,0],     [1,1,0],     [0,0,0]    ],
    "<": [[0,0,0],     [0,0,0],     [0,0,1],     [0,1,0],     [1,0,0],     [0,1,0],     [0,0,1],     [0,0,0]    ],
    ">": [[0,0,0],     [0,0,0],     [1,0,0],     [0,1,0],     [0,0,1],     [0,1,0],     [1,0,0],     [0,0,0]    ],
    "*": [[0,0,0],     [0,0,0],     [1,0,1],     [0,1,0],     [1,1,1],     [0,1,0],     [1,0,1],     [0,0,0]    ],
    "#": [[0,0,0,0,0], [0,0,0,0,0], [0,1,0,1,0], [1,1,1,1,1], [0,1,0,1,0], [1,1,1,1,1], [0,1,0,1,0], [0,0,0,0,0]],
    "%": [[0,0,0,0],   [0,0,0,0],   [1,0,0,1],   [0,0,1,0],   [0,1,0,0],   [1,0,0,1],   [0,0,0,0],   [0,0,0,0]  ],
    "@": [[0,0,0,0],   [0,0,0,0],   [1,1,1,1],   [1,0,0,1],   [1,0,1,1],   [1,0,0,0],   [1,1,1,1],   [0,0,0,0]  ],
    "&": [[0,0,0,0],   [0,0,0,0],   [1,1,1,0],   [1,0,1,0],   [1,1,0,0],   [1,0,1,1],   [1,1,1,1],   [0,0,0,0]  ],
    "'": [[0],         [0],         [1],         [1],         [0],         [0],         [0],         [0]        ],
    '"': [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [0,0,0],     [0,0,0],     [0,0,0],     [0,0,0]    ],
    "~": [[0,0,0,0],   [0,0,0,0],   [0,0,0,0],   [0,1,0,1],   [1,0,1,0],   [0,0,0,0],   [0,0,0,0],   [0,0,0,0]  ],
    "^": [[0,0,0],     [0,0,0],     [0,1,0],     [1,0,1],     [0,0,0],     [0,0,0],     [0,0,0],     [0,0,0]    ],
    "|": [[0],         [0],         [1],         [1],         [1],         [1],         [1],         [0]        ],

    "0": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "1": [[0,0,0],     [0,0,0],     [0,1,0],     [1,1,0],     [0,1,0],     [0,1,0],     [1,1,1],     [0,0,0]    ],
    "2": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "3": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "4": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,1],     [0,0,1],     [0,0,0]    ],
    "5": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "6": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "7": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [0,0,1],     [0,0,1],     [0,0,1],     [0,0,0]    ],
    "8": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "9": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],

    "A": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "B": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,0],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "C": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "D": [[0,0,0],     [0,0,0],     [1,1,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,0],     [0,0,0]    ],
    "E": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "F": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "G": [[0,0,0,0],   [0,0,0,0],   [1,1,1,1],   [1,0,0,0],   [1,0,1,1],   [1,0,0,1],   [1,1,1,1],   [0,0,0,0]  ],
    "H": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "I": [[0,0,0],     [0,0,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [1,1,1],     [0,0,0]    ],
    "J": [[0,0,0],     [0,0,0],     [0,0,1],     [0,0,1],     [0,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "K": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "L": [[0,0,0],     [0,0,0],     [1,0,0],     [1,0,0],     [1,0,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "M": [[0,0,0,0,0], [0,0,0,0,0], [1,0,0,0,1], [1,1,0,1,1], [1,0,1,0,1], [1,0,0,0,1], [1,0,0,0,1], [0,0,0,0,0]],
    "N": [[0,0,0,0],   [0,0,0,0],   [1,0,0,1],   [1,1,0,1],   [1,0,1,1],   [1,0,0,1],   [1,0,0,1],   [0,0,0,0]  ],
    "O": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "P": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "Q": [[0,0,0,0],   [0,0,0,0],   [1,1,1,0],   [1,0,1,0],   [1,0,1,0],   [1,0,1,0],   [1,1,1,0],   [0,0,1,1]  ],
    "R": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "S": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "T": [[0,0,0],     [0,0,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [0,1,0],     [0,0,0]    ],
    "U": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "V": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,0,1],     [0,1,0],     [0,0,0]    ],
    "W": [[0,0,0,0,0], [0,0,0,0,0], [1,0,0,0,1], [1,0,0,0,1], [1,0,1,0,1], [1,1,0,1,1], [1,0,0,0,1], [0,0,0,0,0]],
    "X": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "Y": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [0,1,0],     [0,1,0],     [0,1,0],     [0,0,0]    ],
    "Z": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [0,1,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],

    "a": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [1,1,1],     [0,0,0]    ],
    "b": [[0,0,0],     [0,0,0],     [1,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "c": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "d": [[0,0,0],     [0,0,0],     [0,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "e": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,1,1],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "f": [[0,0,0],     [0,0,0],     [0,1,1],     [0,1,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,0,0]    ],
    "g": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [1,1,1]    ],
    "h": [[0,0,0],     [0,0,0],     [1,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "i": [[0],         [1],         [0],         [1],         [1],         [1],         [1],         [0]        ],
    "j": [[0,0],       [0,1],       [0,0],       [0,1],       [0,1],       [0,1],       [0,1],       [1,1]      ],
    "k": [[0,0,0],     [0,0,0],     [1,0,0],     [1,0,1],     [1,1,0],     [1,1,0],     [1,0,1],     [0,0,0]    ],
    "l": [[0,0],       [0,0],       [1,0],       [1,0],       [1,0],       [1,0],       [1,1],       [0,0]      ],
    "m": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,1,1,1,1], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [0,0,0,0,0]],
    "n": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "o": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "p": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [1,0,0]    ],
    "q": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,1]    ],
    "r": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "s": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,1,0],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "t": [[0,0,0],     [0,0,0],     [0,1,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,1,1],     [0,0,0]    ],
    "u": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "v": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [0,1,0],     [0,0,0]    ],
    "w": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,0,0,0,1], [1,0,1,0,1], [1,0,1,0,1], [1,1,1,1,1], [0,0,0,0,0]],
    "x": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [0,1,0],     [0,1,0],     [1,0,1],     [0,0,0]    ],
    "y": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [1,1,1]    ],
    "z": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,1,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],

    "А": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "Б": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "В": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,0],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "Г": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "Д": [[0,0,0,0,0], [0,0,0,0,0], [0,1,1,1,0], [0,1,0,1,0], [0,1,0,1,0], [0,1,0,1,0], [1,1,1,1,1], [1,0,0,0,1]],
    "Е": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "Ё": [[1,0,1],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "Ж": [[0,0,0,0,0], [0,0,0,0,0], [1,0,1,0,1], [1,0,1,0,1], [0,1,1,1,0], [1,0,1,0,1], [1,0,1,0,1], [0,0,0,0,0]],
    "З": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [0,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "И": [[0,0,0,0],   [0,0,0,0],   [1,0,0,1],   [1,0,1,1],   [1,1,1,1],   [1,1,0,1],   [1,0,0,1],   [0,0,0,0]  ],
    "Й": [[0,1,1,0],   [0,0,0,0],   [1,0,0,1],   [1,0,1,1],   [1,1,1,1],   [1,1,0,1],   [1,0,0,1],   [0,0,0,0]  ],
    "К": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,0],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "Л": [[0,0,0,0],   [0,0,0,0],   [0,1,1,1],   [0,1,0,1],   [0,1,0,1],   [0,1,0,1],   [1,0,0,1],   [0,0,0,0]  ],
    "М": [[0,0,0,0,0], [0,0,0,0,0], [1,0,0,0,1], [1,1,0,1,1], [1,0,1,0,1], [1,0,0,0,1], [1,0,0,0,1], [0,0,0,0,0]],
    "Н": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "О": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "П": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "Р": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "С": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "Т": [[0,0,0],     [0,0,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [0,1,0],     [0,0,0]    ],
    "У": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "Ф": [[0,0,0,0,0], [0,0,0,0,0], [0,0,1,0,0], [1,1,1,1,1], [1,0,1,0,1], [1,1,1,1,1], [0,0,1,0,0], [0,0,0,0,0]],
    "Х": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [0,1,0],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "Ц": [[0,0,0,0],   [0,0,0,0],   [1,0,1,0],   [1,0,1,0],   [1,0,1,0],   [1,0,1,0],   [1,1,1,1],   [0,0,0,1]  ],
    "Ч": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,1],     [0,0,1],     [0,0,0]    ],
    "Ш": [[0,0,0,0,0], [0,0,0,0,0], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [1,1,1,1,1], [0,0,0,0,0]],
    "Щ": [[0,0,0,0,0], [0,0,0,0,0], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [1,1,1,1,1], [0,0,0,0,1]],
    "Ъ": [[0,0,0,0],   [0,0,0,0],   [1,1,0,0],   [0,1,0,0],   [0,1,1,1],   [0,1,0,1],   [0,1,1,1],   [0,0,0,0]  ],
    "Ы": [[0,0,0,0,0], [0,0,0,0,0], [1,0,0,0,1], [1,0,0,0,1], [1,1,1,0,1], [1,0,1,0,1], [1,1,1,0,1], [0,0,0,0,0]],
    "Ь": [[0,0,0],     [0,0,0],     [1,0,0],     [1,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "Э": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "Ю": [[0,0,0,0,0], [0,0,0,0,0], [1,0,1,1,1], [1,0,1,0,1], [1,1,1,0,1], [1,0,1,0,1], [1,0,1,1,1], [0,0,0,0,0]],
    "Я": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,1,1],     [1,0,1],     [0,0,0]    ],

    "а": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [1,1,1],     [0,0,0]    ],
    "б": [[0,0,0],     [0,0,0],     [0,1,1],     [1,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "в": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "г": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "д": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [0,1,1,1,0], [0,1,0,1,0], [0,1,0,1,0], [1,1,1,1,1], [1,0,0,0,1]],
    "е": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,1,1],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "ё": [[0,0,0],     [1,0,1],     [0,0,0],     [1,1,1],     [1,1,1],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "ж": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,0,1,0,1], [0,1,1,1,0], [0,1,1,1,0], [1,0,1,0,1], [0,0,0,0,0]],
    "з": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "и": [[0,0,0,0],   [0,0,0,0],   [0,0,0,0],   [1,0,0,1],   [1,0,1,1],   [1,1,0,1],   [1,0,0,1],   [0,0,0,0]  ],
    "й": [[0,0,0,0],   [0,1,1,0],   [0,0,0,0],   [1,0,0,1],   [1,0,1,1],   [1,1,0,1],   [1,0,0,1],   [0,0,0,0]  ],
    "к": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,1,0],     [1,1,0],     [1,0,1],     [0,0,0]    ],
    "л": [[0,0,0,0],   [0,0,0,0],   [0,0,0,0],   [0,1,1,1],   [0,1,0,1],   [0,1,0,1],   [1,0,0,1],   [0,0,0,0]  ],
    "м": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,1,1,1,1], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [0,0,0,0,0]],
    "н": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,1,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "о": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "п": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "р": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,1,1],     [1,0,0]    ],
    "с": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "т": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [0,0,0]    ],
    "у": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,0,1],     [1,1,1],     [1,1,1]    ],
    "ф": [[0,0,0,0,0], [0,0,0,0,0], [0,0,1,0,0], [1,1,1,1,1], [1,0,1,0,1], [1,1,1,1,1], [0,0,1,0,0], [0,0,1,0,0]],
    "х": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [0,1,0],     [0,1,0],     [1,0,1],     [0,0,0]    ],
    "ц": [[0,0,0,0],   [0,0,0,0],   [0,0,0,0],   [1,0,1,0],   [1,0,1,0],   [1,0,1,0],   [1,1,1,1],   [0,0,0,1]  ],
    "ч": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [0,0,1],     [0,0,0]    ],
    "ш": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [1,1,1,1,1], [0,0,0,0,0]],
    "щ": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,0,1,0,1], [1,0,1,0,1], [1,0,1,0,1], [1,1,1,1,1], [0,0,0,0,1]],
    "ъ": [[0,0,0,0],   [0,0,0,0],   [0,0,0,0],   [1,1,0,0],   [0,1,1,1],   [0,1,0,1],   [0,1,1,1],   [0,0,0,0]  ],
    "ы": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,0,0,0,1], [1,1,1,0,1], [1,0,1,0,1], [1,1,1,0,1], [0,0,0,0,0]],
    "ь": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "э": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "ю": [[0,0,0,0,0], [0,0,0,0,0], [0,0,0,0,0], [1,0,1,1,1], [1,1,1,0,1], [1,1,1,0,1], [1,0,1,1,1], [0,0,0,0,0]],
    "я": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,1],     [1,1,1],     [1,0,1],     [0,0,0]    ],

    "І": [[0,0,0],     [0,0,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [1,1,1],     [0,0,0]    ],
    "і": [[0],         [1],         [0],         [1],         [1],         [1],         [1],         [0]        ],
    "Ї": [[1,0,1],     [0,0,0],     [1,1,1],     [0,1,0],     [0,1,0],     [0,1,0],     [1,1,1],     [0,0,0]    ],
    "ї": [[0,0,0],     [1,0,1],     [0,0,0],     [0,1,0],     [0,1,0],     [0,1,0],     [0,1,0],     [0,0,0]    ],
    "Є": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "є": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,1,0],     [1,0,0],     [1,1,1],     [0,0,0]    ],
    "Ґ": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "ґ": [[0,0,0],     [0,0,0],     [0,0,1],     [1,1,1],     [1,0,0],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "Ә": [[0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [1,0,1],     [1,1,1],     [0,0,0]    ],
    "ә": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [0,0,1],     [1,1,1],     [1,1,1],     [0,0,0]    ],
    "Ғ": [[0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,1],     [1,0,0],     [1,0,0],     [0,0,0]    ],
    "ғ": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,0,0],     [1,1,0],     [1,0,0],     [0,0,0]    ],
    "Қ": [[0,0,0,0],   [0,0,0,0],   [1,0,1,0],   [1,1,0,0],   [1,0,1,0],   [1,0,1,0],   [1,0,1,1],   [0,0,0,0]  ],
    "қ": [[0,0,0,0],   [0,0,0,0],   [0,0,0,0],   [1,0,1,0],   [1,1,0,0],   [1,0,1,0],   [1,0,1,1],   [0,0,0,0]  ],
    "Ң": [[0,0,0,0],   [0,0,0,0],   [1,0,1,0],   [1,0,1,0],   [1,1,1,0],   [1,0,1,0],   [1,0,1,1],   [0,0,0,0]  ],
    "ң": [[0,0,0,0],   [0,0,0,0],   [0,0,0,0],   [1,0,1,0],   [1,1,1,0],   [1,0,1,0],   [1,0,1,1],   [0,0,0,0]  ],
    "Ө": [[0,0,0],     [0,0,0],     [1,1,1],     [1,1,1],     [1,0,1],     [1,1,1],     [1,1,1],     [0,0,0]    ],
    "ө": [[0,0,0],     [0,0,0],     [0,0,0],     [1,1,1],     [1,1,1],     [1,1,1],     [1,1,1],     [0,0,0]    ],
    "Ұ": [[0,0,0],     [0,0,0],     [1,0,1],     [1,1,1],     [0,0,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "ұ": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,1,1],     [0,0,1],     [1,1,1],     [0,0,0]    ],
    "Ү": [[0,0,0],     [0,0,0],     [1,0,1],     [1,0,1],     [1,1,1],     [0,1,0],     [1,0,0],     [0,0,0]    ],
    "ү": [[0,0,0],     [0,0,0],     [0,0,0],     [1,0,1],     [1,1,1],     [0,1,0],     [1,0,0],     [0,0,0]    ],
    "Һ": [[0,0,0],     [0,0,0],     [1,0,0],     [1,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [0,0,0]    ],
    "һ": [[0,0,0],     [0,0,0],     [1,0,0],     [1,1,1],     [1,0,1],     [1,0,1],     [1,0,1],     [0,0,0]    ]
}

# Visual Easings

VISUAL_EASINGS = {
    "linear":         lambda time: time,
    "ease_in":        lambda time: time * time,
    "ease_out":       lambda time: 1 - (1 - time) ** 2,
    "ease_in_out":    lambda time: 2 * time * time if time < 0.5 else 1 - (-2 * time + 2) ** 2 / 2,
    "ease_out_cubic": lambda time: 1 - (1 - time) ** 3
}

# Interface Responses

OK_TEXTS = [
    "Ok",
    "Yeah",
    "YEAH",
    "Yep",
    "Sure",
    "Cool",
    "Right",
    "You bet",
    "Hell yeah"
]

NO_TEXTS = [
    "Nah",
    "Later",
    "Nope",
    "Pass",
    "Not now",
    "No thanks"
]

CLOSE_BUTTON_RATING_TEXTS = {
    1: [
        "Why do you keep me.",
        "You don't like Cassette :(",
        "I remember that one star..."
    ],

    2: [
        "Meh.",
        "I'm sad.",
        "One day you rated me... 2 stars..."
    ],
    
    3: [
        "3",
        "Close",
        "3 stars"
    ],

    4: [
        "Good app.",
        "Cassette is cool.",
        "You gave me 4 stars!!! :)"
    ],

    5: [
        "Peak app.",
        "#cassette",
        "I luv it!!!"
    ]
}