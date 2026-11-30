from __future__ import annotations

from PyQt6.QtCore import (
    QObject,
    pyqtSignal
)

from System.Services            import Player
from System.Interface.Animation import LoomEngine

# Stack Controller

class StackController(QObject):
    stack_expanded             = pyqtSignal(object)
    stack_collapsed            = pyqtSignal()
    viewport_update_requested  = pyqtSignal()
    occlusion_reveal_requested = pyqtSignal(list)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.expanded_stack       = None
        self.expanded_stack_track = None
        self.collapsing_stack     = []
        self.expand_animations    = []
        self.collapse_animations  = []

        self.composition    = None
        self.glyph_items    = {}
        self.box_height     = 32.0
        self.box_spacing    = 3.0
        self.visible_top    = 0.0
        self.visible_bottom = 0.0

    # Stack Group Calculation

    def get_overlapping_group(
            self,
            glyph_id:         int,
            all_glyph_ids:    list[int],
            composition:      object
        ) -> list[int]:

        data = composition.get_glyph(glyph_id)

        if not data:
            return [glyph_id]

        target_track = data["track"]
        target_start = data["start"]
        target_end   = target_start + data["duration"]
        group        = [glyph_id]

        for candidate_id in all_glyph_ids:
            if candidate_id == glyph_id:
                continue

            other = composition.get_glyph(candidate_id)

            if not other or other["track"] != target_track:
                continue

            other_start = other["start"]
            other_end   = other_start + other["duration"]

            if other_start < target_end and other_end > target_start:
                group.append(candidate_id)

        return group

    def sort_stack_group(
            self,
            group:       list[int],
            composition: object
        ) -> None:

        def sort_key(identifier: int) -> tuple[int, int]:
            glyph = composition.get_glyph(identifier)

            return (glyph["start"] if glyph else 0, identifier)

        group.sort(key = sort_key)

    # Indicator Refresh

    def refresh_stack_indicators(
            self,
            glyph_items: dict[int, object],
            composition: object,
            force:       bool = False
        ) -> None:

        if self.expanded_stack and not force:
            return

        by_track = {}

        for glyph_id in glyph_items:
            data = composition.get_glyph(glyph_id)

            if not data:
                continue

            start = data["start"]
            end   = start + data["duration"]
            by_track.setdefault(data["track"], []).append((start, end, glyph_id))

        stacks: dict[int, int] = {glyph_id: 0 for glyph_id in glyph_items}

        for entries in by_track.values():
            entries.sort()
            count = len(entries)

            for first_index in range(count):
                start_a, end_a, glyph_id_a = entries[first_index]

                for second_index in range(first_index + 1, count):
                    start_b, end_b, glyph_id_b = entries[second_index]

                    if start_b >= end_a:
                        break

                    stacks[glyph_id_a] += 1
                    stacks[glyph_id_b] += 1

        for glyph_id, item in glyph_items.items():
            depth = stacks.get(glyph_id, 0)
            item.set_stack_depth(depth)
            item.update()

        self.viewport_update_requested.emit()

    # Expansion Parameters

    def calculate_expansion_params(
            self,
            group_size:           int,
            base_y_px:            float,
            box_height_px:        float,
            box_spacing_px:       float,
            visible_top_scene_px: float,
            visible_bottom_px:    float
        ) -> tuple[float, float]:

        base_step_px    = box_height_px + box_spacing_px + 6.0
        boundary_margin = 20.0

        space_below   = max(0.0, visible_bottom_px - (base_y_px + box_height_px) - boundary_margin)
        space_above   = max(0.0, base_y_px - visible_top_scene_px - boundary_margin)
        required_span = float(max(1, group_size - 1)) * base_step_px

        minimum_space = min(required_span, box_height_px * 1.5)

        if space_below < minimum_space and space_above > space_below:
            direction      = -1.0
            available_span = space_above

        else:
            direction      = 1.0
            available_span = space_below

        if group_size > 1:
            max_step = available_span / float(group_size - 1) if available_span > 0.0 else base_step_px
            step     = min(base_step_px, max(4.0, max_step))

        else:
            step = 0.0

        return direction, step

    # Animation Control

    def refresh_indicators_from_environment(self) -> None:
        if not self.composition or not self.glyph_items:
            return

        self.refresh_stack_indicators(self.glyph_items, self.composition, force = True)

    def stop_running_stack_animations(self) -> None:
        for handle in self.expand_animations + self.collapse_animations:
            try:
                handle.stop_targeting()
                handle.stop()

            except Exception:
                pass

        self.expand_animations.clear()
        self.collapse_animations.clear()
        self.collapsing_stack.clear()

    def restore_collapsed_stack_z_order(
            self,
            group:         list[int],
            all_glyph_ids: list[int],
            glyph_items:   dict[int, object],
            composition:   object
        ) -> None:

        remaining_ids = set(group)

        while remaining_ids:
            glyph_id    = next(iter(remaining_ids))
            overlapping = self.get_overlapping_group(glyph_id, all_glyph_ids, composition)
            self.sort_stack_group(overlapping, composition)
            group_size  = len(overlapping)

            for index, overlapping_id in enumerate(overlapping):
                item = glyph_items.get(overlapping_id)

                if item is not None:
                    item.setZValue(float(group_size - index))

            remaining_ids.difference_update(overlapping)

    def expand_stack(
            self,
            glyph_id:             int,
            all_glyph_ids:        list[int],
            glyph_items:          dict[int, object],
            composition:          object,
            box_height_px:        float,
            box_spacing_px:       float,
            visible_top_scene_px: float,
            visible_bottom_px:    float,
            play_sound:           bool             = True,
            group_override:       list[int] | None = None
        ) -> None:

        group = list(group_override) if group_override is not None else self.get_overlapping_group(glyph_id, all_glyph_ids, composition)

        if len(group) <= 1:
            return

        self.stop_running_stack_animations()
        self.sort_stack_group(group, composition)
        first_data                = composition.get_glyph(group[0])
        self.expanded_stack       = frozenset(group)
        self.expanded_stack_track = first_data["track"] if first_data else None

        revealed_items = [glyph_items[target_id] for target_id in group if target_id in glyph_items]
        self.occlusion_reveal_requested.emit(revealed_items)

        first_item = glyph_items.get(group[0])

        if first_item is None:
            return

        base_y_px       = float(first_item.fixed_y_px)
        group_size      = len(group)
        direction, step = self.calculate_expansion_params(
            group_size,
            base_y_px,
            box_height_px,
            box_spacing_px,
            visible_top_scene_px,
            visible_bottom_px
        )

        for index, target_id in enumerate(group):
            item = glyph_items.get(target_id)

            if not item:
                continue

            target_offset  = direction * float(index * step)
            current_offset = float(item.stack_y_offset_handle.value)
            distance       = abs(target_offset - current_offset)
            duration_ms    = max(180, int((distance / 500.0) * 1000.0))

            item.setZValue(float(group_size - index))

            handle = item.stack_y_offset_handle
            handle.set_target(
                value                      = target_offset,
                duration_ms                = duration_ms,
                easing_function            = LoomEngine.Easing.ease_out_expo,
                multiply_duration_by_speed = False
            )
            
            self.expand_animations.append(handle)

        if play_sound:
            Player.ui_player.play_sound("Controls/Glyphs/Expand", setting_key = "glyph_stack_sounds")

        self.stack_expanded.emit(self.expanded_stack)

    def sync_expanded_stack(self) -> None:
        if not self.expanded_stack or not self.composition or not self.glyph_items:
            return

        all_ids   = list(self.glyph_items.keys())
        surviving = []
        detached  = []

        for gid in self.expanded_stack:
            if gid not in self.glyph_items:
                continue

            glyph_data = self.composition.get_glyph(gid)

            if glyph_data and (self.expanded_stack_track is None or glyph_data["track"] == self.expanded_stack_track):
                surviving.append(gid)

            else:
                detached.append(gid)

        if detached:
            self.stop_running_stack_animations()

            for gid in detached:
                item = self.glyph_items.get(gid)

                if not item:
                    continue

                item.setZValue(1.0)
                handle = item.stack_y_offset_handle
                handle.stop_targeting()
                handle.stop()
                handle.set_target(
                    value                      = 0.0,
                    duration_ms                = 180,
                    easing_function            = LoomEngine.Easing.ease_out_cubic,
                    multiply_duration_by_speed = False
                )

        if not surviving:
            self.expanded_stack       = None
            self.expanded_stack_track = None
            self.stack_collapsed.emit()
            return

        new_group_set: set[int] = set()

        for gid in surviving:
            new_group_set.update(self.get_overlapping_group(gid, all_ids, self.composition))

        new_group = list(new_group_set)

        if len(new_group) <= 1:
            self.expanded_stack = frozenset(surviving)
            self.collapse_stack(all_ids, self.glyph_items, self.composition)
            return

        if frozenset(new_group) == self.expanded_stack:
            return

        self.expand_stack(
            surviving[0],
            all_ids,
            self.glyph_items,
            self.composition,
            self.box_height,
            self.box_spacing,
            self.visible_top,
            self.visible_bottom,
            play_sound     = False,
            group_override = new_group
        )

    def collapse_stack(
            self,
            all_glyph_ids: list[int],
            glyph_items:   dict[int, object],
            composition:   object
        ) -> None:

        if not self.expanded_stack:
            return

        self.stop_running_stack_animations()

        group                 = list(self.expanded_stack)
        self.expanded_stack   = None
        self.collapsing_stack = group

        collapse_duration = 220
        finished_assigned = False

        def on_collapse_done() -> None:
            self.restore_collapsed_stack_z_order(self.collapsing_stack, all_glyph_ids, glyph_items, composition)
            self.collapsing_stack.clear()
            self.refresh_stack_indicators(glyph_items, composition)
            self.stack_collapsed.emit()

        for target_id in group:
            item = glyph_items.get(target_id)

            if not item:
                continue

            handle            = item.stack_y_offset_handle
            finished_callback = None if finished_assigned else on_collapse_done
            finished_assigned = True

            handle.play_curve(
                keyframes                  = [(0.0, float(handle.value)), (1.0, 0.0)],
                duration_ms                = collapse_duration,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False,
                finished                   = finished_callback
            )
            self.collapse_animations.append(handle)

        if not finished_assigned:
            on_collapse_done()

        Player.ui_player.play_sound("Controls/Glyphs/Collapse", setting_key = "glyph_stack_sounds")

    def set_environment(
            self,
            composition:    object,
            glyph_items:    dict[int, object],
            box_height:     float,
            box_spacing:    float,
            visible_top:    float,
            visible_bottom: float
        ) -> None:

        self.composition    = composition
        self.glyph_items    = glyph_items
        self.box_height     = box_height
        self.box_spacing    = box_spacing
        self.visible_top    = visible_top
        self.visible_bottom = visible_bottom

    def collapse_if_outside(self, glyph_id: int) -> None:
        if not self.expanded_stack or glyph_id in self.expanded_stack:
            return

        self.collapse_stack(
            list(self.glyph_items.keys()),
            self.glyph_items,
            self.composition
        )

    def toggle_stack(self, glyph_id: int) -> None:
        all_ids = list(self.glyph_items.keys())

        if self.expanded_stack and glyph_id in self.expanded_stack:
            self.collapse_stack(all_ids, self.glyph_items, self.composition)
            return

        group = self.get_overlapping_group(glyph_id, all_ids, self.composition)

        if len(group) <= 1:
            return

        self.expand_stack(
            glyph_id,
            all_ids,
            self.glyph_items,
            self.composition,
            self.box_height,
            self.box_spacing,
            self.visible_top,
            self.visible_bottom
        )

    def cleanup(self) -> None:
        self.stop_running_stack_animations()
        self.expanded_stack = None
        self.composition    = None
        self.glyph_items    = {}