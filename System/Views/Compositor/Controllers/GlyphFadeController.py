from __future__ import annotations

import copy
import math
import time
import bisect

from PyQt6.QtCore import (
    QPointF,
    QObject,
    pyqtSignal
)

from System.Services import (
    Player,
    Haptics,
    GlyphEffects,
    ProjectSaver
)

from System.Interface import Widgets

from .. import Actions

# Keyframe Mathematical Interpolation

def sample_keyframe_value(keyframes: list[tuple[float, float | int]], time_fraction: float) -> float:
    if not keyframes:
        return 100.0

    if time_fraction <= keyframes[0][0]:
        return float(keyframes[0][1])

    if time_fraction >= keyframes[-1][0]:
        return float(keyframes[-1][1])

    for index in range(len(keyframes) - 1):
        time_start, value_start = keyframes[index]
        time_end, value_end     = keyframes[index + 1]

        if not (time_start <= time_fraction <= time_end):
            continue

        duration = time_end - time_start

        if duration <= 0.0:
            return float(value_end)

        progress = (time_fraction - time_start) / duration

        return float(value_start + (value_end - value_start) * progress)

    return float(keyframes[-1][1])

def interpolate_keyframe_lists(
        start_keyframes:  list[tuple[float, float | int]],
        target_keyframes: list[tuple[float, float | int]],
        progress:         float
    ) -> list[tuple[float, float]]:

    if not start_keyframes and not target_keyframes:
        return []

    resolved_start  = list(start_keyframes)
    resolved_target = list(target_keyframes)

    if not resolved_start:
        resolved_start = [(time_value, 100.0) for time_value, _ in resolved_target]

    elif not resolved_target:
        resolved_target = [(time_value, 100.0) for time_value, _ in resolved_start]

    if len(resolved_start) == len(resolved_target):
        return [
            (
                start_time + (target_time - start_time) * progress,
                start_value + (target_value - start_value) * progress
            )
            for (start_time, start_value), (target_time, target_value) in zip(resolved_start, resolved_target)
        ]

    all_times = sorted(set([point[0] for point in resolved_start] + [point[0] for point in resolved_target]))

    return [
        (
            time_fraction,
            sample_keyframe_value(resolved_start, time_fraction) +
            (sample_keyframe_value(resolved_target, time_fraction) - sample_keyframe_value(resolved_start, time_fraction)) * progress
        )
        for time_fraction in all_times
    ]

# Glyph Fade Controller

class GlyphFadeController(QObject):
    action_pushed         = pyqtSignal(object)
    elements_changed      = pyqtSignal()
    tooltip_requested     = pyqtSignal(str)
    glyph_keyframe_edited = pyqtSignal()
    glyph_keyframe_action = pyqtSignal(str)

    def __init__(
            self,
            glyph_controller,
            parent: QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.glyph_controller        = glyph_controller
        self.composition             = None
        self.last_fade_move_sound_at = 0.0
        self.last_fade_sound_point   = None

    # Lifecycle

    def set_composition(self, composition: ProjectSaver.Composition | None) -> None:
        self.composition = composition

    def cleanup(self) -> None:
        self.composition = None

    # Interpolation

    def interpolate_keyframes(
            self,
            start_keyframes:  list[tuple[float, float | int]],
            target_keyframes: list[tuple[float, float | int]],
            progress:         float
        ) -> list[tuple[float, float]]:

        return interpolate_keyframe_lists(start_keyframes, target_keyframes, progress)

    # Target Resolution

    def get_target_items(self, source_item: Widgets.GlyphItem) -> list[Widgets.GlyphItem]:
        if not source_item.isSelected():
            return [source_item]

        selected_items = self.glyph_controller.get_selected_glyph_items()

        if source_item not in selected_items:
            return [source_item]

        return selected_items

    @staticmethod
    def normalize_keyframes(keyframes: list[tuple[float, float | int]]) -> list[tuple[float, int]]:
        return [
            (round(float(time_fraction), 6), int(round(float(brightness_value))))
            for time_fraction, brightness_value in keyframes
        ]

    # Interactive Keyframe Editing

    def apply_default_fade_at_click(self, source_item: Widgets.GlyphItem) -> None:
        target_items = self.get_target_items(source_item)
        self.apply_default_fade_to_glyphs(target_items)

    def snapshot_initial_keyframes(self, target_items: list[Widgets.GlyphItem]) -> None:
        for item in target_items:
            if item.fade_is_dragging:
                continue

            item.fade_initial_keyframes = self.normalize_keyframes(item.get_logical_fade_keyframes())

    @staticmethod
    def find_hit_keyframe_index(
            keyframes:       list[tuple[float, float | int]],
            local_position:  QPointF,
            inner_width_px:  float,
            inner_height_px: float,
            border_width_px: int,
            padding_px:      int
        ) -> int | None:

        best_index    = None
        best_distance = 18.0

        for index, (time_fraction, brightness_value) in enumerate(keyframes):
            point_x_px = time_fraction * inner_width_px + padding_px
            point_y_px = (1.0 - brightness_value / 100.0) * inner_height_px + border_width_px
            delta_x    = local_position.x() - point_x_px
            delta_y    = local_position.y() - point_y_px
            distance   = math.hypot(delta_x, delta_y * 0.6)

            if distance < best_distance:
                best_distance = distance
                best_index    = index

        return best_index

    def insert_new_keyframe(
            self,
            target_items: list[Widgets.GlyphItem],
            new_point:    tuple[float, int]
        ) -> None:

        fraction_x = max(0.0001, min(0.9999, new_point[0]))

        for item in target_items:
            logical_keyframes = item.get_logical_fade_keyframes()

            if len(logical_keyframes) < 2:
                continue

            target_keyframes = list(logical_keyframes)
            insert_position  = bisect.bisect_left([point[0] for point in target_keyframes], fraction_x)

            if insert_position <= 0:
                insert_position = 1

            elif insert_position >= len(target_keyframes):
                insert_position = len(target_keyframes) - 1

            left_limit  = target_keyframes[insert_position - 1][0] + 0.0001
            right_limit = target_keyframes[insert_position][0] - 0.0001

            if left_limit > right_limit:
                continue

            resolved_point = (round(max(left_limit, min(right_limit, fraction_x)), 6), new_point[1])

            target_keyframes.insert(insert_position, resolved_point)

            item.fade_initial_keyframes = self.normalize_keyframes(logical_keyframes)
            item.fade_is_dragging       = True
            item.fade_is_inserting      = True
            item.fade_dragged_index     = insert_position
            item.fade_drag_origin       = resolved_point

            item.animate_keyframes_transition(target_keyframes, inserted_index = insert_position)

        pan = self.calculate_item_pan(target_items[0], fraction_x) if target_items else 0.0

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = 1.15,
            pan   = pan
        )

        Haptics.ui_haptics.keyframe_snap(
            adding      = True,
            setting_key = "keyframe_haptics"
        )
        self.glyph_keyframe_action.emit("add")

    def handle_fade_press(
            self,
            source_item:     Widgets.GlyphItem,
            local_position:  QPointF,
            width_px:        float,
            height_px:       float,
            border_width_px: int,
            padding_px:      int
        ) -> None:

        target_items = self.get_target_items(source_item)
        self.snapshot_initial_keyframes(target_items)

        inner_width_px  = max(1.0, width_px - padding_px * 2)
        inner_height_px = height_px - 2 * border_width_px
        hit_index       = self.find_hit_keyframe_index(
            source_item.get_logical_fade_keyframes(),
            local_position,
            inner_width_px,
            inner_height_px,
            border_width_px,
            padding_px
        )

        if hit_index is not None:
            self.begin_existing_keyframe_drag(source_item, target_items, hit_index)
            return

        fraction_x = round(max(0.0, min(1.0, (local_position.x() - padding_px) / inner_width_px)), 6)
        fraction_y = int(round((1.0 - max(0.0, min(1.0, (local_position.y() - border_width_px) / inner_height_px))) * 100.0))

        self.insert_new_keyframe(target_items, (fraction_x, fraction_y))

    def begin_existing_keyframe_drag(
            self,
            source_item:  Widgets.GlyphItem,
            target_items: list[Widgets.GlyphItem],
            hit_index:    int
        ) -> None:

        source_keyframes               = source_item.get_logical_fade_keyframes()
        source_item.fade_is_dragging   = True
        source_item.fade_is_inserting  = False
        source_item.fade_dragged_index = hit_index
        source_item.fade_drag_origin   = source_keyframes[hit_index]

        target_time = source_keyframes[hit_index][0]

        for item in target_items:
            item_keyframes = item.get_logical_fade_keyframes()

            if item == source_item or not item_keyframes:
                continue

            if len(item_keyframes) == len(source_keyframes):
                item.fade_dragged_index = hit_index

            else:
                item.fade_dragged_index = min(
                    range(len(item_keyframes)),
                    key = lambda candidate_index: abs(item_keyframes[candidate_index][0] - target_time)
                )

            item.fade_is_dragging  = True
            item.fade_is_inserting = False
            item.fade_drag_origin  = item_keyframes[item.fade_dragged_index]
            item.update()

        current_brightness = source_keyframes[hit_index][1]
        tone               = 0.85 + (current_brightness / 100.0) * 0.35
        pan                = self.calculate_item_pan(source_item, target_time)

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = tone,
            pan   = pan
        )

        Haptics.ui_haptics.keyframe_tick(
            height_ratio = float(current_brightness) / 100.0,
            strength     = 1.25,
            setting_key  = "keyframe_haptics"
        )
        source_item.update()

    @staticmethod
    def clamp_keyframe_point(
            keyframes: list[tuple[float, float | int]],
            index:     int,
            target_x:  float,
            target_y:  float
        ) -> tuple[float, int]:

        resolved_y = max(0, min(100, int(round(target_y))))

        if index == 0:
            return 0.0, resolved_y

        if index == len(keyframes) - 1:
            return 1.0, resolved_y

        clamped_x = max(
            keyframes[index - 1][0] + 0.0001,
            min(keyframes[index + 1][0] - 0.0001, target_x)
        )

        return round(clamped_x, 6), resolved_y

    def move_secondary_item_keyframe(
            self,
            item:             Widgets.GlyphItem,
            delta_fraction_x: float,
            delta_fraction_y: float
        ) -> None:

        item_index     = item.fade_dragged_index
        item_keyframes = item.get_logical_fade_keyframes()

        if item_index is None or not (0 <= item_index < len(item_keyframes)):
            return

        origin_point  = getattr(item, "fade_drag_origin", item_keyframes[item_index])
        target_x      = origin_point[0] + delta_fraction_x
        target_y      = origin_point[1] + delta_fraction_y
        clamped_point = self.clamp_keyframe_point(
            item_keyframes,
            item_index,
            target_x,
            target_y
        )

        if item.is_animating_keyframes:
            item.update_animated_keyframe_target(
                item_index,
                clamped_point,
                snap_start = not item.fade_is_inserting
            )
            return

        item.pending_fade_keyframes[item_index] = clamped_point
        item.update()

    def handle_fade_move(
            self,
            source_item:     Widgets.GlyphItem,
            local_position:  QPointF,
            width_px:        float,
            height_px:       float,
            border_width_px: int,
            padding_px:      int
        ) -> None:

        if not source_item.fade_is_dragging or source_item.fade_dragged_index is None:
            return

        target_items    = self.get_target_items(source_item)
        inner_width_px  = max(1.0, width_px - padding_px * 2)
        inner_height_px = height_px - 2 * border_width_px
        index           = source_item.fade_dragged_index

        raw_fraction_x = round(max(0.0, min(1.0, (local_position.x() - padding_px) / inner_width_px)), 6)
        raw_fraction_y = int(round((1.0 - max(0.0, min(1.0, (local_position.y() - border_width_px) / inner_height_px))) * 100.0))

        keyframes              = source_item.get_logical_fade_keyframes()
        new_self_x, new_self_y = self.clamp_keyframe_point(
            keyframes,
            index,
            raw_fraction_x,
            raw_fraction_y
        )

        origin_point     = getattr(source_item, "fade_drag_origin", keyframes[index])
        delta_fraction_x = new_self_x - origin_point[0]
        delta_fraction_y = new_self_y - origin_point[1]

        if source_item.is_animating_keyframes:
            source_item.update_animated_keyframe_target(
                index,
                (new_self_x, new_self_y),
                snap_start = not source_item.fade_is_inserting
            )

        else:
            source_item.pending_fade_keyframes[index] = (new_self_x, new_self_y)
            source_item.update()

        self.play_keyframe_drag_tick(source_item, new_self_x, new_self_y)

        for item in target_items:
            if item == source_item or not item.fade_is_dragging:
                continue

            self.move_secondary_item_keyframe(item, delta_fraction_x, delta_fraction_y)

    def handle_fade_release(self, source_item: Widgets.GlyphItem) -> None:
        target_items = self.get_target_items(source_item)
        mutations    = {}

        for item in target_items:
            if not item.fade_is_dragging:
                continue

            item.fade_is_dragging   = False
            item.fade_is_inserting  = False
            item.fade_dragged_index = None
            item.fade_drag_origin   = None

            formatted_keyframes = self.normalize_keyframes(item.get_logical_fade_keyframes())

            if item.fade_initial_keyframes != formatted_keyframes:
                mutations[item.glyph_id] = (
                    list(item.fade_initial_keyframes),
                    list(formatted_keyframes)
                )

            item.fade_initial_keyframes = list(formatted_keyframes)

        if mutations:
            self.commit_fade_keyframes_mutations(mutations)
            self.glyph_keyframe_action.emit("move")

    def calculate_item_pan(
            self,
            item:       Widgets.GlyphItem,
            fraction_x: float = 0.5
        ) -> float:

        conductor = self.glyph_controller.conductor
        target_ms = float(item.start_ms) + float(item.duration_ms) * max(0.0, min(1.0, fraction_x))

        return conductor.calculate_viewport_pan_for_ms(target_ms)

    def play_keyframe_drag_tick(
            self,
            source_item: Widgets.GlyphItem,
            fraction_x:  float,
            brightness:  int
        ) -> None:

        current_point = (round(fraction_x, 2), int(brightness))

        if current_point == self.last_fade_sound_point:
            return

        now = time.monotonic()

        if now - self.last_fade_move_sound_at < 0.055:
            return

        self.last_fade_sound_point   = current_point
        self.last_fade_move_sound_at = now

        tone = 0.8 + (float(brightness) / 100.0) * 0.45
        pan  = self.calculate_item_pan(source_item, fraction_x)

        Player.ui_player.play_sound(
            name                   = "Alerts/Clicks/Toggle3",
            speed                  = tone,
            volume                 = 0.35,
            pan                    = pan,
            enable_tone_randomizer = False,
            setting_key            = "other_glyph_sounds"
        )
        Haptics.ui_haptics.keyframe_tick(
            height_ratio = float(brightness) / 100.0,
            setting_key  = "keyframe_haptics"
        )

    def delete_entire_fade_effect(self, source_item: Widgets.GlyphItem) -> None:
        target_items = self.get_target_items(source_item)
        pan          = self.calculate_item_pan(source_item)

        self.remove_fade_effect_from_glyphs(target_items)
        self.glyph_keyframe_action.emit("delete")
        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = 0.8,
            pan   = pan
        )

    @staticmethod
    def find_matching_keyframe_index(
            item:          Widgets.GlyphItem,
            source_item:   Widgets.GlyphItem,
            closest_index: int,
            deleted_time:  float
        ) -> int | None:

        if item == source_item:
            return closest_index

        logical_keyframes = item.get_logical_fade_keyframes()
        item_last         = len(logical_keyframes) - 1

        for candidate_index in range(1, item_last):
            if abs(logical_keyframes[candidate_index][0] - deleted_time) <= 0.08:
                return candidate_index

        return None

    def remove_keyframe_from_item(
            self,
            item:          Widgets.GlyphItem,
            source_item:   Widgets.GlyphItem,
            closest_index: int,
            deleted_time:  float
        ) -> tuple[list[tuple[float, int]], list[tuple[float, int]]] | None:

        logical_keyframes = item.get_logical_fade_keyframes()

        if len(logical_keyframes) - 1 < 2:
            return None

        match_index = self.find_matching_keyframe_index(
            item,
            source_item,
            closest_index,
            deleted_time
        )

        if match_index is None:
            return None

        old_keyframes = self.normalize_keyframes(logical_keyframes)
        new_keyframes = self.normalize_keyframes([
            point
            for candidate_index, point in enumerate(logical_keyframes)
            if candidate_index != match_index
        ])

        item.fade_initial_keyframes = list(new_keyframes)
        item.animate_keyframes_transition(new_keyframes, deleted_index = match_index)

        return old_keyframes, new_keyframes

    def handle_fade_delete(
            self,
            source_item:    Widgets.GlyphItem,
            local_position: QPointF,
            width_px:       float,
            padding_px:     int
        ) -> None:

        inner_width_px    = max(1.0, width_px - padding_px * 2)
        logical_keyframes = source_item.get_logical_fade_keyframes()
        last_index        = len(logical_keyframes) - 1

        if last_index < 2:
            self.delete_entire_fade_effect(source_item)
            return

        candidate_distances = [
            (
                index,
                abs(local_position.x() - (time_fraction * inner_width_px + padding_px))
            )
            for index, (time_fraction, _) in enumerate(logical_keyframes)
            if 0 < index < last_index
        ]

        if not candidate_distances:
            self.delete_entire_fade_effect(source_item)
            return

        closest_index, minimum_delta_x = min(candidate_distances, key = lambda entry: entry[1])

        if minimum_delta_x > 24.0:
            return

        deleted_time = logical_keyframes[closest_index][0]
        target_items = self.get_target_items(source_item)
        mutations    = {}

        for item in target_items:
            mutation = self.remove_keyframe_from_item(
                item,
                source_item,
                closest_index,
                deleted_time
            )

            if mutation is not None:
                mutations[item.glyph_id] = mutation

        if not mutations:
            return

        pan = self.calculate_item_pan(source_item, deleted_time)

        self.commit_fade_keyframes_mutations(mutations)
        self.glyph_keyframe_action.emit("delete")
        
        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = 0.85,
            pan   = pan
        )
        
        Haptics.ui_haptics.keyframe_snap(
            adding      = False,
            setting_key = "keyframe_haptics"
        )

    # Composition Mutations

    def commit_fade_keyframes_mutations(self, mutations: dict[int, tuple[list[tuple[float, int]], list[tuple[float, int]]]]) -> None:
        if not self.composition:
            return

        for glyph_identifier, (_, new_keyframes) in mutations.items():
            glyph = self.composition.get_glyph(glyph_identifier)

            if glyph is None:
                continue

            clean_new = self.normalize_keyframes(new_keyframes)

            if "effect" in glyph and glyph["effect"]["name"] == "Fade":
                new_settings = {**glyph["effect"]["settings"], "keyframes": clean_new}
                new_glyph    = GlyphEffects.apply_visual_effect(glyph, "Fade", new_settings)
                self.composition.replace_glyph(glyph_identifier, new_glyph)

            elif "keyframes" in glyph:
                new_glyph              = copy.deepcopy(glyph)
                new_glyph["keyframes"] = clean_new
                self.composition.replace_glyph(glyph_identifier, new_glyph)

        self.action_pushed.emit(
            Actions.EditFadeKeyframesCommand(
                self.glyph_controller,
                mutations
            )
        )

    def apply_default_fade_to_glyphs(self, target_items: list[Widgets.GlyphItem]) -> None:
        if not self.composition:
            return

        before_state = {}
        after_state  = {}

        for item in target_items:
            current_glyph = item.data

            if current_glyph is None:
                continue

            before_state[item.glyph_id] = copy.deepcopy(current_glyph)

            current_brightness = current_glyph.get("brightness", 100)
            new_keyframes      = [
                (0.0, current_brightness),
                (1.0, 0)
            ]

            after_state[item.glyph_id] = GlyphEffects.apply_visual_effect(
                copy.deepcopy(current_glyph),
                "Fade",
                {
                    "easing":    "linear",
                    "keyframes": new_keyframes
                }
            )

        if not after_state:
            return

        self.composition.update_bunch_of_glyphs(after_state)

        self.action_pushed.emit(
            Actions.ActionModify(
                self.glyph_controller,
                before_state,
                after_state
            )
        )

        for item in target_items:
            if item.glyph_id not in after_state:
                continue

            clean_keyframes    = list(after_state[item.glyph_id]["effect"]["settings"]["keyframes"])
            current_brightness = before_state[item.glyph_id].get("brightness", 100)

            item.stop_keyframe_animation()
            item.prepareGeometryChange()

            item.pending_fade_keyframes  = [(0.0, current_brightness), (1.0, current_brightness)]
            item.pending_fade_dot_scales = [1.0, 1.0]
            item.fade_initial_keyframes  = list(clean_keyframes)

            item.animate_keyframes_transition(clean_keyframes)
            item.update_geometry(animate_movement = False)

        pan = self.calculate_item_pan(target_items[0]) if target_items else 0.0

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = 1.15,
            pan   = pan
        )
        Haptics.ui_haptics.keyframe_snap(
            adding      = True,
            setting_key = "keyframe_haptics"
        )

        self.glyph_keyframe_action.emit("add")

    def remove_fade_effect_from_glyphs(self, target_items: list[Widgets.GlyphItem]) -> None:
        if not self.composition:
            return

        before_state = {}
        after_state  = {}

        for item in target_items:
            data = item.data

            if not data:
                continue

            before_state[item.glyph_id] = copy.deepcopy(data)

            new_data = copy.deepcopy(data)
            new_data.pop("effect", None)
            new_data.pop("keyframes", None)

            if "brightness" not in new_data:
                new_data["brightness"] = 100

            after_state[item.glyph_id] = new_data

            item.stop_keyframe_animation()
            item.prepareGeometryChange()
            item.pending_fade_keyframes  = []
            item.pending_fade_dot_scales = []
            item.fade_initial_keyframes  = []
            item.update()

        if not after_state:
            return

        self.composition.update_bunch_of_glyphs(after_state)
        self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
        self.elements_changed.emit()