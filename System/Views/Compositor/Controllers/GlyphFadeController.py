from __future__ import annotations

import copy
import math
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

def sample_keyframe_value(
        keyframes:     list[tuple[float, float | int]],
        time_fraction: float
    ) -> float:

    if not keyframes:
        return 100.0

    if time_fraction <= keyframes[0][0]:
        return float(keyframes[0][1])

    if time_fraction >= keyframes[-1][0]:
        return float(keyframes[-1][1])

    for index in range(len(keyframes) - 1):
        time_start, value_start = keyframes[index]
        time_end, value_end     = keyframes[index + 1]

        if time_start <= time_fraction <= time_end:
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

        self.glyph_controller = glyph_controller
        self.composition      = None

    # Lifecycle

    def set_composition(
            self,
            composition: ProjectSaver.Composition | None
        ) -> None:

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

    def get_target_items(
            self,
            source_item: Widgets.GlyphItem
        ) -> list[Widgets.GlyphItem]:

        if not source_item.isSelected():
            return [source_item]

        selected_items = self.glyph_controller.get_selected_glyph_items()

        if source_item not in selected_items:
            return [source_item]

        return selected_items

    # Interactive Keyframe Editing

    def apply_default_fade_at_click(
            self,
            source_item:    Widgets.GlyphItem,
            local_position: QPointF,
            width_px:       float,
            height_px:      float,
            padding_px:     int
        ) -> None:

        target_items = self.get_target_items(source_item)
        inner_width  = max(1.0, width_px - padding_px * 2)

        fraction_x = round(max(0.01, min(0.99, (local_position.x() - padding_px) / inner_width)), 2)
        fraction_y = int(round((1.0 - max(0.0, min(1.0, local_position.y() / height_px))) * 100.0))

        self.apply_default_fade_to_glyphs(
            target_items,
            click_point = (fraction_x, fraction_y)
        )

        source_item.fade_is_dragging   = True
        source_item.fade_dragged_index = 1
        source_item.update()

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

        for item in target_items:
            if not item.fade_is_dragging:
                item.fade_initial_keyframes = [
                    (round(float(time_fraction), 2), int(round(float(brightness_value))))
                    for time_fraction, brightness_value in item.pending_fade_keyframes
                ]

        inner_width_px  = max(1.0, width_px - padding_px * 2)
        inner_height_px = height_px - 2 * border_width_px
        hit_index       = None

        for index, (time_fraction, brightness_value) in enumerate(source_item.pending_fade_keyframes):
            point_x_px = time_fraction * inner_width_px + padding_px
            point_y_px = (1.0 - brightness_value / 100.0) * inner_height_px + border_width_px

            delta_x = local_position.x() - point_x_px
            delta_y = local_position.y() - point_y_px

            if math.hypot(delta_x, delta_y * 0.6) < 18.0:
                hit_index = index
                break

        if hit_index is not None:
            self.begin_existing_keyframe_drag(source_item, target_items, hit_index)
            return

        fraction_x = round(max(0.0, min(1.0, (local_position.x() - padding_px) / inner_width_px)), 2)
        fraction_y = int(round((1.0 - max(0.0, min(1.0, local_position.y() / height_px))) * 100.0))
        new_point  = (fraction_x, fraction_y)

        for item in target_items:
            if not item.pending_fade_keyframes:
                continue

            start_keyframes  = list(item.pending_fade_keyframes)
            target_keyframes = list(start_keyframes)
            insert_position  = bisect.bisect_left([point[0] for point in target_keyframes], fraction_x)

            target_keyframes.insert(insert_position, new_point)

            item.fade_initial_keyframes = list(start_keyframes)
            item.fade_is_dragging       = True
            item.fade_dragged_index     = insert_position

            item.animate_keyframes_transition(target_keyframes)

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 1.15)
        Haptics.ui_haptics.step()
        self.glyph_keyframe_action.emit("add")

    def begin_existing_keyframe_drag(
            self,
            source_item:  Widgets.GlyphItem,
            target_items: list[Widgets.GlyphItem],
            hit_index:    int
        ) -> None:

        source_item.fade_is_dragging   = True
        source_item.fade_dragged_index = hit_index

        target_time = source_item.pending_fade_keyframes[hit_index][0]

        for item in target_items:
            if item == source_item or not item.pending_fade_keyframes:
                continue

            if len(item.pending_fade_keyframes) == len(source_item.pending_fade_keyframes):
                item.fade_dragged_index = hit_index

            else:
                item.fade_dragged_index = min(
                    range(len(item.pending_fade_keyframes)),
                    key = lambda candidate_index: abs(item.pending_fade_keyframes[candidate_index][0] - target_time)
                )

            item.fade_is_dragging = True
            item.update()

        current_brightness = source_item.pending_fade_keyframes[hit_index][1]
        tone               = 0.85 + (current_brightness / 100.0) * 0.35

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = tone)
        Haptics.ui_haptics.step()
        source_item.update()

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

        if source_item.is_animating_keyframes:
            source_item.stop_keyframe_animation()
            source_item.pending_fade_keyframes = list(source_item.keyframe_animation_target)

        target_items = self.get_target_items(source_item)

        for item in target_items:
            if item != source_item and item.is_animating_keyframes:
                item.stop_keyframe_animation()
                item.pending_fade_keyframes = list(item.keyframe_animation_target)

        inner_width_px  = max(1.0, width_px - padding_px * 2)
        inner_height_px = height_px - 2 * border_width_px
        index           = source_item.fade_dragged_index

        raw_fraction_x = round(max(0.0, min(1.0, (local_position.x() - padding_px) / inner_width_px)), 2)
        raw_fraction_y = int(round((1.0 - max(0.0, min(1.0, (local_position.y() - border_width_px) / inner_height_px))) * 100.0))

        keyframes = source_item.pending_fade_keyframes

        if index == 0:
            new_self_x = 0.0
            new_self_y = raw_fraction_y

        elif index == len(keyframes) - 1:
            new_self_x = 1.0
            new_self_y = raw_fraction_y

        else:
            clamped_fraction_x = max(
                keyframes[index - 1][0] + 0.01,
                min(keyframes[index + 1][0] - 0.01, raw_fraction_x)
            )

            new_self_x = round(clamped_fraction_x, 2)
            new_self_y = raw_fraction_y

        initial_self_point = (
            source_item.fade_initial_keyframes[index]
            if index < len(source_item.fade_initial_keyframes)
            else (new_self_x, new_self_y)
        )

        delta_fraction_x = new_self_x - initial_self_point[0]
        delta_fraction_y = new_self_y - initial_self_point[1]

        keyframes[index] = (new_self_x, new_self_y)
        source_item.update()

        for item in target_items:
            if item == source_item or not item.fade_is_dragging or item.fade_dragged_index is None:
                continue

            item_index     = item.fade_dragged_index
            item_keyframes = item.pending_fade_keyframes

            if not (0 <= item_index < len(item_keyframes)):
                continue

            item_initial_point = (
                item.fade_initial_keyframes[item_index]
                if item_index < len(item.fade_initial_keyframes)
                else item_keyframes[item_index]
            )

            target_x = item_initial_point[0] + delta_fraction_x
            target_y = item_initial_point[1] + delta_fraction_y

            if item_index == 0:
                resolved_x = 0.0
                resolved_y = max(0, min(100, int(round(target_y))))

            elif item_index == len(item_keyframes) - 1:
                resolved_x = 1.0
                resolved_y = max(0, min(100, int(round(target_y))))

            else:
                clamped_x = max(
                    item_keyframes[item_index - 1][0] + 0.01,
                    min(item_keyframes[item_index + 1][0] - 0.01, target_x)
                )

                resolved_x = round(clamped_x, 2)
                resolved_y = max(0, min(100, int(round(target_y))))

            item_keyframes[item_index] = (resolved_x, resolved_y)
            item.update()

    def handle_fade_release(
            self,
            source_item: Widgets.GlyphItem
        ) -> None:

        target_items = self.get_target_items(source_item)
        mutations    = {}

        for item in target_items:
            if not item.fade_is_dragging:
                continue

            item.fade_is_dragging   = False
            item.fade_dragged_index = None

            active_keyframes = (
                item.keyframe_animation_target
                if item.is_animating_keyframes
                else item.pending_fade_keyframes
            )

            formatted_keyframes = [
                (round(float(time_fraction), 2), int(round(float(brightness_value))))
                for time_fraction, brightness_value in active_keyframes
            ]

            if item.fade_initial_keyframes != formatted_keyframes:
                mutations[item.glyph_id] = (
                    list(item.fade_initial_keyframes),
                    list(formatted_keyframes)
                )

            item.fade_initial_keyframes = list(formatted_keyframes)

        if mutations:
            self.commit_fade_keyframes_mutations(mutations)
            self.glyph_keyframe_action.emit("move")

    def handle_fade_delete(
            self,
            source_item:    Widgets.GlyphItem,
            local_position: QPointF,
            width_px:       float,
            padding_px:     int
        ) -> None:

        inner_width_px = max(1.0, width_px - padding_px * 2)
        last_index     = len(source_item.pending_fade_keyframes) - 1

        if last_index < 2:
            target_items = self.get_target_items(source_item)
            self.remove_fade_effect_from_glyphs(target_items)
            self.glyph_keyframe_action.emit("delete")
            Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.8)
            return

        candidate_distances = [
            (
                index,
                abs(local_position.x() - (time_fraction * inner_width_px + padding_px))
            )
            for index, (time_fraction, _) in enumerate(source_item.pending_fade_keyframes)
            if 0 < index < last_index
        ]

        if not candidate_distances:
            target_items = self.get_target_items(source_item)
            self.remove_fade_effect_from_glyphs(target_items)
            self.glyph_keyframe_action.emit("delete")
            Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.8)
            return

        closest_index, minimum_dx = min(candidate_distances, key = lambda entry: entry[1])
        maximum_allowed_distance  = float("inf") if last_index == 2 else max(30.0, inner_width_px * 0.35)

        if minimum_dx > maximum_allowed_distance:
            return

        deleted_time = source_item.pending_fade_keyframes[closest_index][0]
        target_items = self.get_target_items(source_item)
        mutations    = {}

        for item in target_items:
            item_last = len(item.pending_fade_keyframes) - 1

            if item_last < 2:
                continue

            old_keyframes = [
                (round(float(time_part), 2), int(round(float(brightness_part))))
                for time_part, brightness_part in item.pending_fade_keyframes
            ]

            match_index = None

            if item == source_item:
                match_index = closest_index

            else:
                for candidate_index in range(1, item_last):
                    if abs(item.pending_fade_keyframes[candidate_index][0] - deleted_time) <= 0.08:
                        match_index = candidate_index
                        break

            if match_index is None:
                continue

            new_keyframes = [
                (round(float(time_part), 2), int(round(float(brightness_part))))
                for candidate_index, (time_part, brightness_part) in enumerate(item.pending_fade_keyframes)
                if candidate_index != match_index
            ]

            mutations[item.glyph_id]    = (old_keyframes, new_keyframes)
            item.fade_initial_keyframes = list(new_keyframes)
            item.animate_keyframes_transition(new_keyframes)

        if mutations:
            self.commit_fade_keyframes_mutations(mutations)
            self.glyph_keyframe_action.emit("delete")
            Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.85)
            Haptics.ui_haptics.step()

    # Composition Mutations

    def commit_fade_keyframes_mutations(
            self,
            mutations: dict[int, tuple[list[tuple[float, int]], list[tuple[float, int]]]]
        ) -> None:

        if not self.composition:
            return

        for glyph_id, (_, new_keyframes) in mutations.items():
            glyph = self.composition.get_glyph(glyph_id)

            if glyph is None:
                continue

            clean_new = [
                (round(float(time_part), 2), int(round(float(brightness_part))))
                for time_part, brightness_part in new_keyframes
            ]

            if "effect" in glyph and glyph["effect"]["name"] == "Fade":
                new_settings = {**glyph["effect"]["settings"], "keyframes": clean_new}
                new_glyph    = GlyphEffects.apply_visual_effect(glyph, "Fade", new_settings)
                self.composition.replace_glyph(glyph_id, new_glyph)

            elif "keyframes" in glyph:
                new_glyph              = copy.deepcopy(glyph)
                new_glyph["keyframes"] = clean_new
                self.composition.replace_glyph(glyph_id, new_glyph)

        self.action_pushed.emit(
            Actions.EditFadeKeyframesCommand(
                self.glyph_controller,
                mutations
            )
        )

    def apply_default_fade_to_glyphs(
            self,
            target_items: list[Widgets.GlyphItem],
            click_point:  tuple[float, int] | None = None
        ) -> None:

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

            if click_point is not None:
                fraction_x, fraction_y = click_point
                new_keyframes          = [
                    (0.0, current_brightness),
                    (fraction_x, fraction_y),
                    (1.0, 0)
                ]

            else:
                new_keyframes = [
                    (0.0, current_brightness),
                    (0.5, current_brightness // 2),
                    (1.0, 0)
                ]

            faded_glyph = GlyphEffects.apply_visual_effect(
                copy.deepcopy(current_glyph),
                "Fade",
                {
                    "easing":    "linear",
                    "keyframes": new_keyframes
                }
            )

            after_state[item.glyph_id] = faded_glyph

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
            clean_keyframes    = list(after_state[item.glyph_id]["effect"]["settings"]["keyframes"])
            current_brightness = before_state[item.glyph_id].get("brightness", 100)

            item.stop_keyframe_animation()

            item.pending_fade_keyframes = [(0.0, current_brightness), (1.0, current_brightness)]
            item.fade_initial_keyframes = list(clean_keyframes)

            item.animate_keyframes_transition(clean_keyframes)
            item.update_geometry(animate_movement = False)

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 1.15)
        Haptics.ui_haptics.step()

        self.glyph_keyframe_action.emit("add")

    def remove_fade_effect_from_glyphs(
            self,
            target_items: list[Widgets.GlyphItem]
        ) -> None:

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
            item.pending_fade_keyframes = []
            item.fade_initial_keyframes = []
            item.update()

        if not after_state:
            return

        self.composition.update_bunch_of_glyphs(after_state)
        self.action_pushed.emit(Actions.ActionModify(self.glyph_controller, before_state, after_state))
        self.elements_changed.emit()