from __future__ import annotations

import time
import random

from loguru   import logger
from datetime import datetime

from PyQt6.QtWidgets import QMainWindow

from System.Services import Player
from System.Common   import Constants

from System.Interface import (
    Timing,
    Windows
)

class WindowEffectManager:
    CHANCE = 0.005

    STARTUP_EASTER_EGGS = [
        {
            "name":    "bunny",
            "content": "System/Assets/Image/Woah.png"
        },
        {
            "name":    "walter",
            "content": "find the walter..."
        },
        {
            "name":     "anomaly_img",
            "content":  "System/Assets/Image/Anomaly.png",
            "sound":    ".vault/NOK/Anomaly",
            "duration": 7500,
            "fade":     200
        },
        {
            "name":    "ieytd2_img",
            "content": "System/Assets/Image/IEYTD2.png",
            "scale":   False
        },
        {
            "name":    "the_void_text",
            "content": "First, there was The Void"
        },
        {
            "name":    "die_like_rest_text",
            "content": "The best of the best, still die like the rest"
        },
        {
            "name":    "cake_lie_text",
            "content": "The cake is a lie The cake is a lie The cake is a lie"
        },
        {
            "name":    "please_text",
            "content": "Please",
            "sound":   ".vault/NOK/ThreeTone"
        }
    ]

    def __init__(self, window: QMainWindow) -> None:
        self.window = window

        self.last_shake_time                = 0.0
        self.shake_direction                = 0
        self.shake_sound_count              = 0
        self.shake_direction_changes        = 0
        self.last_shake_horizontal_position = 0

        self.last_window_area               = window.width() * window.height()
        self.resize_direction               = 0
        self.last_change_time               = 0.0
        self.direction_changes              = 0
        self.last_accordion_time            = 0.0
        self.is_accordion_active            = False

        self.accordion_stop_timer = Timing.Timer(
            interval    = 2000,
            callback    = self.reset_accordion_state,
            single_shot = True
        )

        self.shake_stop_timer = Timing.Timer(
            interval    = 2000,
            callback    = self.reset_shake_state,
            single_shot = True
        )

    def process_window_move(
            self,
            horizontal_position: int,
            vertical_position:   int
        ) -> None:

        current_time     = time.time()
        horizontal_delta = horizontal_position - self.last_shake_horizontal_position

        self.last_shake_horizontal_position = horizontal_position

        if abs(horizontal_delta) < 5:
            return

        current_direction = 1 if horizontal_delta > 0 else -1

        if current_direction == self.shake_direction:
            return

        if current_time - self.last_shake_time > 0.8:
            self.shake_direction_changes = 0

        self.shake_direction         = current_direction
        self.shake_direction_changes += 1
        self.last_shake_time         = current_time

        if self.shake_direction_changes < 10:
            return

        self.shake_stop_timer.stop()
        self.shake_stop_timer.start()

        sound_index = min(5, (self.shake_direction_changes - 10) // 2 + 1)

        if sound_index < 1:
            sound_index = random.randint(1, 5)

        Player.ui_player.play_sound(
            name        = f".vault/NOK/Shake{sound_index}",
            tone_spread = 0.35
        )

        self.shake_sound_count += 1

        if self.shake_sound_count > 50:
            logger.critical("Too much shaking! Emergency exit.")
            self.window.close()

    def process_window_resize(
            self,
            width:  int,
            height: int
        ) -> None:

        current_time     = time.time()
        current_area     = width * height
        delta_time       = max(0.001, current_time - self.last_accordion_time) if self.last_accordion_time > 0.0 else 0.01

        area_difference  = current_area - self.last_window_area
        velocity         = abs(area_difference) / delta_time

        minimum_velocity = 50000
        maximum_velocity = 2000000

        if abs(area_difference) < 200 or velocity < minimum_velocity:
            self.last_window_area    = current_area
            self.last_accordion_time = current_time
            
            return

        current_direction = 1 if area_difference > 0 else -1

        if current_direction != self.resize_direction:
            self.direction_changes += 1
            self.resize_direction   = current_direction

            if current_time - self.last_change_time > 1.0:
                self.direction_changes = 1

            self.last_change_time = current_time

            if self.direction_changes >= 10:
                self.is_accordion_active = True

        if not self.is_accordion_active:
            self.last_window_area    = current_area
            self.last_accordion_time = current_time

            return

        self.accordion_stop_timer.stop()
        self.accordion_stop_timer.start()

        volume = (velocity - minimum_velocity) / (maximum_velocity - minimum_velocity)
        volume = max(0.1, min(1.0, volume))

        sound_type = "Out" if current_direction > 0 else "In"

        Player.ui_player.play_sound(
            name   = f".vault/NOK/Accordion{sound_type}",
            volume = volume
        )

        self.last_window_area    = current_area
        self.last_accordion_time = current_time

    def reset_accordion_state(self) -> None:
        self.direction_changes   = 0
        self.is_accordion_active = False

    def reset_shake_state(self) -> None:
        self.shake_sound_count       = 0
        self.shake_direction_changes = 0

    def check_calendar_events(self) -> None:
        current_time = datetime.now()

        if current_time.day == 8 and current_time.month == 6:
            Windows.ErrorWindow(
                "Wow!",
                "Today is a vacuum cleaner day! Enjoy!"
            ).exec()

        elif current_time.day == 4 and current_time.month == 5:
            Windows.ErrorWindow(
                "><",
                "my birthady, 4 may `:)`"
            ).exec()

    @staticmethod
    def is_image(content: str) -> bool:
        return content.lower().endswith(".png")

    @staticmethod
    def choose_startup_ee() -> dict[str, object] | None:
        if random.random() > WindowEffectManager.CHANCE:
            return None

        available_ees = []

        for ee in WindowEffectManager.STARTUP_EASTER_EGGS:
            setting_key = f"_{ee['name']}_seen"

            if not Constants.current_settings.get(setting_key, False):
                available_ees.append(ee)

        if not available_ees:
            return None

        chosen_ee = random.choice(available_ees)
        setting_key       = f"_{chosen_ee['name']}_seen"

        Constants.current_settings.set_value(setting_key, True)

        return chosen_ee