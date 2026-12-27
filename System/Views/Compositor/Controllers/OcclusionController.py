from __future__ import annotations

from bisect import (
    bisect_left,
    bisect_right
)

from PyQt6.QtCore import QObject

from System.Interface import Widgets

class OcclusionController(QObject):
    def __init__(self) -> None:
        super().__init__()

        self.track_intervals       = {}
        self.track_interval_starts = {}
        self.track_spatial_index   = {}
        self.occluded_glyphs       = set()
        self.expanded_stack        = None

    # State

    def clear(self) -> None:
        self.track_intervals.clear()
        self.track_interval_starts.clear()
        self.track_spatial_index.clear()
        self.occluded_glyphs.clear()

    def reveal_glyphs(self, glyph_items: list[Widgets.GlyphItem]) -> None:
        for item in glyph_items:
            glyph_id = item.glyph_id

            self.occluded_glyphs.discard(glyph_id)
            item.set_is_occluded(False)

    # Spatial Index

    @staticmethod
    def build_spatial_index(entries: list[tuple[float, float, int]]) -> tuple[list[float], list[float], list[float], list[int]] | None:
        if not entries:
            return None

        entries.sort(key = lambda entry: entry[0])

        starts          = []
        ends            = []
        prefix_max_ends = []
        glyph_ids       = []
        running_max_end = -1.0

        for start_ms, end_ms, glyph_id in entries:
            if end_ms > running_max_end:
                running_max_end = end_ms

            starts.append(start_ms)
            ends.append(end_ms)
            prefix_max_ends.append(running_max_end)
            glyph_ids.append(glyph_id)

        return starts, ends, prefix_max_ends, glyph_ids

    def query_visible_glyph_ids(
            self,
            track_id:      str,
            view_left_ms:  float,
            view_right_ms: float,
            target_set:    set[int]
        ) -> None:

        spatial = self.track_spatial_index.get(track_id)

        if spatial is None:
            return

        starts, ends, prefix_max_ends, glyph_ids = spatial
        end_index                                = bisect_right(starts, view_right_ms)

        if end_index <= 0:
            return

        start_index = bisect_left(prefix_max_ends, view_left_ms, 0, end_index)

        for index in range(start_index, end_index):
            if ends[index] >= view_left_ms:
                target_set.add(glyph_ids[index])

    # Occlusion Calculation

    def update_track_occlusion(
            self,
            track_id:         str,
            glyph_items:      list[Widgets.GlyphItem],
            expanded_stack:   frozenset[int]  | None = None,
            glyphs_data:      dict[int, dict] | None = None,
            defer_scene_sync: bool                   = False
        ) -> None:

        if not glyph_items:
            self.track_intervals[track_id]       = []
            self.track_interval_starts[track_id] = []
            self.track_spatial_index[track_id]   = None

            return

        active_expanded_stack = expanded_stack if expanded_stack is not None else self.expanded_stack

        sorted_items = sorted(
            glyph_items,
            key     = lambda item: (item.zValue(), item.glyph_id),
            reverse = True
        )

        merged_intervals       = []
        merged_interval_starts = []
        unoccluded_entries     = []
        occluded_set           = self.occluded_glyphs

        for item in sorted_items:
            glyph_id = item.glyph_id

            if glyphs_data is not None:
                data     = glyphs_data.get(glyph_id)
                start_ms = float(data['start']) if data is not None else float(item.start_ms)
                end_ms   = start_ms + (float(data['duration']) if data is not None else float(item.duration_ms))

            else:
                start_ms = float(item.start_ms)
                end_ms   = start_ms + float(item.duration_ms)

            if active_expanded_stack and glyph_id in active_expanded_stack:
                occluded_set.discard(glyph_id)
                item.set_is_occluded(False, defer_scene_sync = defer_scene_sync)
                unoccluded_entries.append((start_ms, end_ms, glyph_id))
                
                self.insert_and_merge(
                    merged_intervals,
                    merged_interval_starts,
                    start_ms,
                    end_ms
                )
                
                continue

            if self.is_interval_covered(start_ms, end_ms, merged_intervals, merged_interval_starts):
                if item.is_moving_vertically:
                    occluded_set.discard(glyph_id)
                    item.set_is_occluded(False, defer_scene_sync = defer_scene_sync)
                    unoccluded_entries.append((start_ms, end_ms, glyph_id))

                else:
                    occluded_set.add(glyph_id)
                    item.set_is_occluded(True, defer_scene_sync = defer_scene_sync)

                continue

            occluded_set.discard(glyph_id)
            item.set_is_occluded(False, defer_scene_sync = defer_scene_sync)
            unoccluded_entries.append((start_ms, end_ms, glyph_id))

            self.insert_and_merge(
                merged_intervals,
                merged_interval_starts,
                start_ms,
                end_ms
            )

        self.track_intervals[track_id]       = merged_intervals
        self.track_interval_starts[track_id] = merged_interval_starts
        self.track_spatial_index[track_id]   = self.build_spatial_index(unoccluded_entries)

    @staticmethod
    def is_interval_covered(
            start_ms:        float,
            end_ms:          float,
            intervals:       list[tuple[float, float]],
            interval_starts: list[float]
        ) -> bool:

        insert_index = bisect_right(interval_starts, start_ms) - 1

        if insert_index < 0:
            return False

        return intervals[insert_index][1] >= end_ms

    @staticmethod
    def insert_and_merge(
            intervals:       list[tuple[float, float]],
            interval_starts: list[float],
            start_ms:        float,
            end_ms:          float
        ) -> None:

        index = bisect_left(interval_starts, start_ms)

        if index > 0 and intervals[index - 1][1] >= start_ms:
            index -= 1

        current_start   = start_ms
        current_end     = end_ms
        remove_end      = index
        intervals_count = len(intervals)

        while remove_end < intervals_count and intervals[remove_end][0] <= current_end:
            interval_start, interval_end = intervals[remove_end]

            if interval_start < current_start:
                current_start = interval_start

            if interval_end > current_end:
                current_end = interval_end

            remove_end += 1

        intervals[index:remove_end]       = [(current_start, current_end)]
        interval_starts[index:remove_end] = [current_start]

    def set_expanded_stack(self, expanded_stack: frozenset[int] | None) -> None:
        self.expanded_stack = expanded_stack