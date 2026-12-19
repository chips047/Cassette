from __future__ import annotations

from enum import Enum

from loguru import logger

from dataclasses import (
    field,
    dataclass
)

from System.Common import Utils

MASTER_TRACK_IDENTIFIER       = "A"
STRIP_MASTER_TRACK_IDENTIFIER = "B"

# Modes

class MasterTrackMode(Enum):
    MATRIX       = "matrix"
    ALL_LIT      = "all_lit"
    MERGED_ZONES = "merged_zones"
    MIRROR_ZONES = "mirror_zones"

# Device Configuration

@dataclass
class DeviceConfig:
    code_name:                     str
    short_name:                    str
    full_name:                     str
    hardware_codes:                list[str]
    composer_code_name:            str

    glyph_indexes:                 list[list[int]]                              = field(default_factory = list)
    zone_indexes:                  list[list[int]]                              = field(default_factory = list)
    segments_map:                  dict[str, int]                               = field(default_factory = dict)

    visualization_map:             dict                                         = field(default_factory = dict)
    port_variants:                 list[str]                                    = field(default_factory = list)
    port_map:                      dict                                         = field(default_factory = dict)

    matrix_rows:                   list[int]                                    = field(default_factory = list)
    matrix_position:               tuple[float, float]                          = (0.0, 0.0)
    matrix_size:                   tuple[float, float] | None                   = None
    matrix_column_offset:          int                 | None                   = None

    legacy_tracks:                 dict[int, dict[str, list[str]]]              = field(default_factory = dict)

    columns:                       int                                          = field(init = False)
    base_tracks:                   int                                          = field(init = False)
    custom_two_string:             str                                          = field(init = False)
    has_strips:                    bool                                         = field(init = False, default = False)
    is_hybrid:                     bool                                         = field(init = False, default = False)

    strip_glyph_indexes:           list[list[int]]                              = field(init = False, default_factory = list)
    strip_zone_indexes:            list[list[int]]                              = field(init = False, default_factory = list)
    strip_segments_map:            dict[str, int]                               = field(init = False, default_factory = dict)
    strip_base_tracks:             int                                          = field(init = False, default = 0)
    strip_tracks:                  list[str]                                    = field(init = False, default_factory = list)
    strip_master_mode:             MasterTrackMode                              = field(init = False, default = MasterTrackMode.ALL_LIT)
    strip_master_segments:         int | None                                   = field(init = False, default = None)
    strip_master_track_identifier: str                                          = field(init = False, default = MASTER_TRACK_IDENTIFIER)

    master_track_mode:             MasterTrackMode                              = field(init = False)
    master_track_segments:         int | None                                   = field(init = False)

    matrix_width:                  int                                          = field(init = False, default = 0)
    matrix_height:                 int                                          = field(init = False, default = 0)
    total_matrix_leds:             int                                          = field(init = False, default = 0)
    matrix_tracks:                 list[str]                                    = field(init = False, default_factory = list)
    matrix_row_glyph_indexes:      list[list[int]]                              = field(init = False, default_factory = list)
    matrix_led_coordinates:        list[tuple[float, float]]                    = field(init = False, default_factory = list)
    matrix_led_to_row_segment:     list[tuple[str, int]]                        = field(init = False, default_factory = list)
    matrix_led_to_grid_index:      list[int]                                    = field(init = False, default_factory = list)
    matrix_track_to_row:           dict[str, int]                               = field(init = False, default_factory = dict)
    track_glyph_indexes:           dict[str, list[int]]                         = field(init = False, default_factory = dict)
    track_zone_indexes:            dict[str, list[list[int]]]                   = field(init = False, default_factory = dict)
    strip_bounds_cache:            dict[str, tuple[float, float, float, float]] = field(init = False, default_factory = dict)

    def __post_init__(self) -> None:
        self.strip_glyph_indexes = [list(group) for group in self.glyph_indexes]
        self.strip_zone_indexes  = [list(group) for group in self.zone_indexes]
        self.strip_segments_map  = dict(self.segments_map)
        self.strip_base_tracks   = len(self.strip_glyph_indexes)
        self.has_strips          = self.strip_base_tracks > 0
        self.strip_tracks        = [str(index) for index in range(1, self.strip_base_tracks + 1)]

        if self.has_strips and not self.strip_zone_indexes:
            self.strip_zone_indexes = [
                [column_index]
                for group in self.strip_glyph_indexes
                for column_index in group
            ]

        strip_columns = (
            max((max(group) + 1 for group in self.strip_glyph_indexes if group), default = 0)
            if self.has_strips
            else 0
        )

        self.is_hybrid                     = self.has_strips and self.is_matrix

        self.strip_master_track_identifier = (
            STRIP_MASTER_TRACK_IDENTIFIER
            if self.is_hybrid
            else MASTER_TRACK_IDENTIFIER
        )

        self.strip_master_mode             = self.compute_strip_master_mode()
        self.strip_master_segments         = self.compute_strip_master_segments()

        if self.is_matrix:
            self.matrix_height     = len(self.matrix_rows)
            self.matrix_width      = max(self.matrix_rows)
            self.total_matrix_leds = sum(self.matrix_rows)

            if self.matrix_column_offset is None:
                self.matrix_column_offset = strip_columns

            self.matrix_tracks = (
                [f"M{row_index + 1}" for row_index in range(self.matrix_height)]
                if self.is_hybrid
                else [str(row_index + 1) for row_index in range(self.matrix_height)]
            )

            self.build_matrix_geometry()

        self.build_track_index_tables()

        matrix_columns = (
            self.matrix_column_offset + self.matrix_width * self.matrix_height
            if self.is_matrix and self.matrix_column_offset is not None
            else 0
        )

        self.columns               = max(strip_columns, matrix_columns)
        self.base_tracks           = self.strip_base_tracks + self.matrix_height
        self.custom_two_string     = f"{self.columns}cols"
        self.master_track_mode     = self.compute_master_track_mode()
        self.master_track_segments = self.compute_master_track_segments()

        logger.info(f"\n\nModel {self.full_name}")
        logger.debug(f"Total columns (Glyphs + Segments): {self.columns}")
        logger.debug(f"Base Tracks: {self.base_tracks}")
        logger.debug(f"Hardware: {self.hardware_codes[0]}")
        logger.debug(f"Glyph Indexes: {self.glyph_indexes}")
        logger.debug(f"Zone Indexes: {self.zone_indexes}")
        logger.debug(f"Master Track Mode: {self.master_track_mode} ({self.master_track_segments} zones)")

    # Matrix Geometry

    def build_matrix_geometry(self) -> None:
        row_count       = len(self.matrix_rows)
        maximum_columns = max(self.matrix_rows)
        radius_x        = (maximum_columns - 1) / 2.0 if maximum_columns > 1 else 1.0
        radius_y        = (row_count - 1) / 2.0 if row_count > 1 else 1.0
        column_offset   = self.matrix_column_offset or 0

        mapping           = []
        coordinates       = []
        grid_indices      = []
        matrix_zones      = []
        row_glyph_indexes = []

        for row_index, row_width in enumerate(self.matrix_rows):
            start_column           = (maximum_columns - row_width) // 2
            row_track              = self.matrix_tracks[row_index]
            y_normalized           = (row_index - radius_y) / radius_y
            row_columns            = []

            self.matrix_track_to_row[row_track] = row_index
            self.segments_map[row_track]        = row_width

            for segment_index in range(row_width):
                column_index = start_column + segment_index
                x_normalized = (column_index - radius_x) / radius_x
                grid_index   = column_offset + row_index * maximum_columns + column_index

                coordinates.append((round(x_normalized, 4), round(y_normalized, 4)))
                mapping.append((row_track, segment_index))
                grid_indices.append(grid_index)
                row_columns.append(grid_index)
                matrix_zones.append([grid_index])

            row_glyph_indexes.append(row_columns)

        self.matrix_row_glyph_indexes  = row_glyph_indexes
        self.glyph_indexes             = self.strip_glyph_indexes + row_glyph_indexes
        self.zone_indexes              = self.strip_zone_indexes + matrix_zones
        self.matrix_led_coordinates    = coordinates
        self.matrix_led_to_row_segment = mapping
        self.matrix_led_to_grid_index  = grid_indices

    def build_track_index_tables(self) -> None:
        for index, track_name in enumerate(self.strip_tracks):
            self.track_glyph_indexes[track_name] = self.strip_glyph_indexes[index]

            if track_name in self.strip_segments_map:
                segment_count = self.strip_segments_map[track_name]
                offset        = self.calculate_zone_offset(index)

                self.track_zone_indexes[track_name] = [
                    self.strip_zone_indexes[index + zone_index + offset]
                    for zone_index in range(segment_count)
                ]

            else:
                self.track_zone_indexes[track_name] = [self.strip_glyph_indexes[index]]

        for row_index, matrix_track in enumerate(self.matrix_tracks):
            row_columns = self.matrix_row_glyph_indexes[row_index]

            self.track_glyph_indexes[matrix_track] = row_columns
            self.track_zone_indexes[matrix_track]  = [[column_index] for column_index in row_columns]

    # Spatial Bounds

    def get_matrix_normalized_bounds(self) -> tuple[float, float, float, float]:
        view_size   = self.visualization_map.get("size", (260, 260))
        view_width  = max(1.0, float(view_size[0]))
        view_height = max(1.0, float(view_size[1]))
        origin_x    = float(self.matrix_position[0])
        origin_y    = float(self.matrix_position[1])
        box_width   = float(self.matrix_size[0]) if self.matrix_size is not None else view_width
        box_height  = float(self.matrix_size[1]) if self.matrix_size is not None else view_height

        return (
            max(0.0, min(1.0, origin_x / view_width)),
            max(0.0, min(1.0, origin_y / view_height)),
            max(0.0, min(1.0, (origin_x + box_width) / view_width)),
            max(0.0, min(1.0, (origin_y + box_height) / view_height))
        )

    def get_strip_normalized_bounds(self, track: str) -> tuple[float, float, float, float] | None:
        if track in self.strip_bounds_cache:
            return self.strip_bounds_cache[track]

        glyphs_map = self.visualization_map.get("glyphs", {})
        entry      = glyphs_map.get(track)

        if not entry or "svg" not in entry:
            return None

        view_size   = self.visualization_map.get("size", (260, 260))
        view_width  = max(1.0, float(view_size[0]))
        view_height = max(1.0, float(view_size[1]))
        path        = Utils.parse_svg_path_data(str(entry["svg"]))
        bounds      = path.boundingRect()
        offset_x, offset_y = entry.get("position", (0.0, 0.0))

        normalized = (
            max(0.0, min(1.0, (bounds.left()   + float(offset_x)) / view_width)),
            max(0.0, min(1.0, (bounds.top()    + float(offset_y)) / view_height)),
            max(0.0, min(1.0, (bounds.right()  + float(offset_x)) / view_width)),
            max(0.0, min(1.0, (bounds.bottom() + float(offset_y)) / view_height))
        )
        self.strip_bounds_cache[track] = normalized

        return normalized

    # Properties

    @property
    def is_matrix(self) -> bool:
        return bool(self.matrix_rows)

    @property
    def total_tracks_with_segments(self) -> int:
        strip_total = sum(
            self.strip_segments_map.get(track_name, 1)
            for track_name in self.strip_tracks
        )

        return strip_total + self.total_matrix_leds

    @property
    def track_names(self) -> list[str]:
        if self.is_hybrid:
            return [MASTER_TRACK_IDENTIFIER, STRIP_MASTER_TRACK_IDENTIFIER] + self.strip_tracks + self.matrix_tracks

        if self.is_matrix:
            return [MASTER_TRACK_IDENTIFIER] + self.matrix_tracks

        if self.master_track_mode is MasterTrackMode.MIRROR_ZONES:
            return [MASTER_TRACK_IDENTIFIER] + [str(index) for index in range(1, self.master_track_segments + 1)]

        return [MASTER_TRACK_IDENTIFIER] + self.strip_tracks

    # Track Resolution

    def calculate_zone_offset(self, glyph_index: int) -> int:
        if not self.strip_segments_map:
            return 0

        offset = 0

        for position_string, segment_count in sorted(self.strip_segments_map.items(), key = lambda item: int(item[0])):
            if glyph_index < int(position_string):
                continue

            offset += (segment_count - 1)

        return offset

    def compute_strip_master_mode(self) -> MasterTrackMode:
        if not self.has_strips:
            return MasterTrackMode.ALL_LIT

        if self.strip_base_tracks == 1 and "1" in self.strip_segments_map and not self.is_hybrid:
            return MasterTrackMode.MIRROR_ZONES

        all_strip_tracks_segmented = all(
            track_name in self.strip_segments_map
            for track_name in self.strip_tracks
        )

        if (self.strip_base_tracks > 1 or self.is_hybrid) and all_strip_tracks_segmented:
            return MasterTrackMode.MERGED_ZONES

        return MasterTrackMode.ALL_LIT

    def compute_strip_master_segments(self) -> int | None:
        if not self.has_strips:
            return None

        if self.strip_master_mode is MasterTrackMode.MIRROR_ZONES:
            return self.strip_segments_map["1"]

        if self.strip_master_mode is MasterTrackMode.MERGED_ZONES:
            return sum(
                self.strip_segments_map.get(track_name, 1)
                for track_name in self.strip_tracks
            )

        return None

    def compute_master_track_mode(self) -> MasterTrackMode:
        if self.is_matrix:
            return MasterTrackMode.MATRIX

        return self.strip_master_mode

    def compute_master_track_segments(self) -> int | None:
        if self.master_track_mode is MasterTrackMode.MATRIX:
            return self.total_matrix_leds

        return self.strip_master_segments

    def is_master_track(self, track: str) -> bool:
        if track == MASTER_TRACK_IDENTIFIER:
            return True

        return self.is_hybrid and track == STRIP_MASTER_TRACK_IDENTIFIER

    def is_matrix_master_track(self, track: str) -> bool:
        return self.is_matrix and track == MASTER_TRACK_IDENTIFIER

    def is_strip_master_track(self, track: str) -> bool:
        return self.has_strips and track == self.strip_master_track_identifier

    def is_matrix_track(self, track: str) -> bool:
        if not self.is_matrix:
            return False

        return track == MASTER_TRACK_IDENTIFIER or track in self.matrix_track_to_row

    def is_strip_track(self, track: str) -> bool:
        if not self.has_strips:
            return False

        return (
            track == self.strip_master_track_identifier or
            track in self.strip_tracks                  or
            self.is_segment_track(track)
        )

    def is_segment_track(self, track: str) -> bool:
        return (
            not self.is_hybrid                                  and
            self.strip_master_mode is MasterTrackMode.MIRROR_ZONES and
            track != MASTER_TRACK_IDENTIFIER
        )

    def resolve_segment_track(self, track: str) -> tuple[str, int]:
        if not self.is_segment_track(track):
            raise ValueError(f"'{track}' is not a segment track for {self.full_name}")

        return "1", int(track) - 1

    def get_track_segment_count(self, track: str) -> int | None:
        if self.is_matrix_master_track(track):
            return self.total_matrix_leds

        if self.is_strip_master_track(track):
            return self.strip_master_segments

        if self.is_segment_track(track):
            if self.strip_base_tracks == 1:
                return self.strip_master_segments

            return None

        return self.segments_map.get(track)

    def can_edit_track_segments(self, track: str) -> bool:
        return bool(self.get_track_segment_count(track))

    def resolve_master_zone(self, zone_index: int) -> tuple[str, int]:
        if self.strip_master_mode is MasterTrackMode.MIRROR_ZONES:
            return "1", zone_index

        if self.strip_master_mode is not MasterTrackMode.MERGED_ZONES:
            raise ValueError(f"{self.full_name} has no zone-mapped strip master track (mode is {self.strip_master_mode})")

        offset = 0

        for track in self.strip_tracks:
            track_segments = self.strip_segments_map[track]

            if zone_index < offset + track_segments:
                return track, zone_index - offset

            offset += track_segments

        raise IndexError(f"Master zone index {zone_index} is out of range for {self.full_name}")

    def resolve_master_track(self) -> list[tuple[str, int | None]]:
        if self.master_track_mode is MasterTrackMode.MATRIX:
            return [(row_track, None) for row_track in self.matrix_tracks]

        return self.resolve_strip_master_track()

    def resolve_strip_master_track(self) -> list[tuple[str, int | None]]:
        if self.strip_master_mode is MasterTrackMode.ALL_LIT:
            return [(track_name, None) for track_name in self.strip_tracks]

        return [
            self.resolve_master_zone(zone_index)
            for zone_index in range(self.strip_master_segments)
        ]

    def is_full_track_segments(
            self,
            track:    str,
            segments: list[int]
        ) -> bool:

        total = self.segments_map.get(track)

        if not total:
            return False

        return set(segments) == set(range(total))

    def expand_display_track(
            self,
            display_track: str,
            segments:      list[int] | None = None
        ) -> list[tuple[str, list[int] | None]]:

        if self.is_matrix_master_track(display_track):
            if segments is None:
                return [(row_track, None) for row_track in self.matrix_tracks]

            zones_by_real_track = {}

            for led_index in segments:
                if 0 <= led_index < len(self.matrix_led_to_row_segment):
                    real_track, real_zone = self.matrix_led_to_row_segment[led_index]
                    zones_by_real_track.setdefault(real_track, []).append(real_zone)

            return [
                (
                    real_track,
                    None if self.is_full_track_segments(real_track, real_zones) else sorted(real_zones)
                )
                for real_track, real_zones in zones_by_real_track.items()
            ]

        if self.is_strip_master_track(display_track):
            if self.strip_master_mode is MasterTrackMode.ALL_LIT and segments is None:
                return [(strip_track, None) for strip_track in self.strip_tracks]

            active_segments     = segments if segments is not None else range(self.strip_master_segments)
            zones_by_real_track = {}

            for virtual_zone in active_segments:
                real_track, real_zone = self.resolve_master_zone(virtual_zone)
                zones_by_real_track.setdefault(real_track, []).append(real_zone)

            return [
                (
                    real_track,
                    None if self.is_full_track_segments(real_track, real_zones) else sorted(real_zones)
                )
                for real_track, real_zones in zones_by_real_track.items()
            ]

        if self.is_segment_track(display_track):
            real_track, real_zone = self.resolve_segment_track(display_track)

            return [(real_track, [real_zone])]

        return [(display_track, segments)]

    def expand_display_track_with_levels(
            self,
            display_track:  str,
            segments:       list[int]   | None = None,
            segment_levels: list[float] | None = None
        ) -> list[tuple[str, list[int] | None, list[float] | None]]:

        if segment_levels is None or segments is None or len(segment_levels) != len(segments):
            return [
                (real_track, real_segments, None)
                for real_track, real_segments in self.expand_display_track(display_track, segments)
            ]

        level_by_virtual_zone = dict(zip(segments, segment_levels))

        if self.is_matrix_master_track(display_track):
            zones_by_real_track = {}

            for led_index in segments:
                if 0 <= led_index < len(self.matrix_led_to_row_segment):
                    real_track, real_zone = self.matrix_led_to_row_segment[led_index]
                    level                 = level_by_virtual_zone.get(led_index, 1.0)
                    zones_by_real_track.setdefault(real_track, []).append((real_zone, level))

            return self.finalize_expanded_zone_levels(zones_by_real_track)

        if self.is_strip_master_track(display_track):
            zones_by_real_track = {}

            for virtual_zone in segments:
                real_track, real_zone = self.resolve_master_zone(virtual_zone)
                level                 = level_by_virtual_zone.get(virtual_zone, 1.0)
                zones_by_real_track.setdefault(real_track, []).append((real_zone, level))

            return self.finalize_expanded_zone_levels(zones_by_real_track)

        if self.is_segment_track(display_track):
            real_track, real_zone = self.resolve_segment_track(display_track)
            level                 = level_by_virtual_zone.get(real_zone, 1.0)

            return [(real_track, [real_zone], [level])]

        return [(display_track, segments, segment_levels)]

    def finalize_expanded_zone_levels(self, zones_by_real_track: dict[str, list[tuple[int, float]]]) -> list[tuple[str, list[int] | None, list[float] | None]]:
        result = []

        for real_track, pairs in zones_by_real_track.items():
            pairs.sort(key = lambda pair: pair[0])

            real_zones  = [pair[0] for pair in pairs]
            real_levels = [pair[1] for pair in pairs]

            if self.is_full_track_segments(real_track, real_zones) and all(level >= 0.999 for level in real_levels):
                result.append((real_track, None, None))

            else:
                result.append((real_track, real_zones, real_levels))

        return result

    def get_master_array_indexes(self, active_segments: list[int] | None = None) -> list[int]:
        if self.master_track_mode is MasterTrackMode.MATRIX:
            if active_segments is None:
                return list(self.matrix_led_to_grid_index)

            return [
                self.matrix_led_to_grid_index[index]
                for index in active_segments
                if 0 <= index < len(self.matrix_led_to_grid_index)
            ]

        return self.get_strip_master_array_indexes(active_segments)

    def get_strip_master_array_indexes(self, active_segments: list[int] | None = None) -> list[int]:
        if self.strip_master_mode is MasterTrackMode.ALL_LIT:
            indexes = []

            for track_name in self.strip_tracks:
                indexes.extend(self.track_glyph_indexes[track_name])

            return indexes

        if active_segments is None:
            active_segments = range(self.strip_master_segments)

        return [
            self.track_zone_indexes[real_track][real_zone][0]
            for real_track, real_zone in (
                self.resolve_master_zone(virtual_zone)
                for virtual_zone in active_segments
            )
        ]

    def get_display_array_indexes(
            self,
            display_track: str,
            segments:      list[int] | None = None
        ) -> list[int]:

        if self.is_matrix_master_track(display_track):
            return self.get_master_array_indexes(segments)

        if self.is_strip_master_track(display_track):
            return self.get_strip_master_array_indexes(segments)

        if self.is_segment_track(display_track):
            real_track, real_zone = self.resolve_segment_track(display_track)

            return [self.track_zone_indexes[real_track][real_zone][0]]

        if display_track in self.track_glyph_indexes:
            if segments:
                zone_list = self.track_zone_indexes[display_track]

                return [
                    zone_list[segment_index][0]
                    for segment_index in segments
                    if 0 <= segment_index < len(zone_list)
                ]

            return list(self.track_glyph_indexes[display_track])

        real_track = int(display_track)

        if segments:
            return [self.get_array_indexes(real_track, segment + 1)[0] for segment in segments]

        return self.get_array_indexes(real_track, 0)

    def get_array_indexes(
            self,
            glyph_index: int,
            zone_index:  int
        ) -> list[int] | int:

        glyph_index -= 1
        zone_index  -= 1

        if zone_index == -1:
            return self.glyph_indexes[glyph_index]

        offset = self.calculate_zone_offset(glyph_index)

        return self.zone_indexes[glyph_index + zone_index + offset]

    def resolve_tracks(
            self,
            input_track:  str,
            total_tracks: int
        ) -> list[tuple[str, int | None]]:

        if self.is_matrix_master_track(input_track):
            return self.resolve_master_track()

        if self.is_strip_master_track(input_track):
            return self.resolve_strip_master_track()

        if total_tracks in self.legacy_tracks:
            mapping = self.legacy_tracks[total_tracks]

            if input_track in mapping:
                return [(track, None) for track in mapping[input_track]]

        if input_track in self.segments_map:
            count = self.segments_map[input_track]

            return [(input_track, index) for index in range(count)]

        return [(input_track, None)]

# Helpers

def make_ranges(*ranges: int | list[int]) -> list[list[int]]:
    result  = []
    current = 0

    for entry in ranges:
        if isinstance(entry, int):
            result.append(list(range(current, current + entry)))
            current += entry

        else:
            result.append(entry)
            current = max(entry) + 1 if entry else current

    return result

def generate_matrix_visualization_map(
        matrix_rows:     list[int],
        view_size:       tuple[int, int]            = (260, 260),
        thickness:       float                      = 6.0,
        matrix_position: tuple[float, float]        = (0.0, 0.0),
        matrix_size:     tuple[float, float] | None = None,
        track_prefix:    str                        = ""
    ) -> dict:

    row_count       = len(matrix_rows)
    maximum_columns = max(matrix_rows)
    box_width       = float(matrix_size[0]) if matrix_size is not None else float(view_size[0])
    box_height      = float(matrix_size[1]) if matrix_size is not None else float(view_size[1])
    margin_x        = box_width  * (40.0 / 260.0)
    margin_y        = box_height * (40.0 / 260.0)

    horizontal_step = (box_width  - margin_x) / float(maximum_columns)
    vertical_step   = (box_height - margin_y) / float(row_count)

    center_x        = float(matrix_position[0]) + box_width  / 2.0
    center_y        = float(matrix_position[1]) + box_height / 2.0

    glyphs_map      = {}

    for row_index, row_width in enumerate(matrix_rows):
        row_track_identifier = f"{track_prefix}{row_index + 1}"
        y_position           = center_y + (row_index - (row_count - 1) / 2.0) * vertical_step
        row_pixel_span       = (row_width - 1) * horizontal_step

        start_x = center_x - row_pixel_span / 2.0
        end_x   = center_x + row_pixel_span / 2.0

        if row_width == 1:
            end_x += 0.1

        svg_path = f"M{start_x:.2f},{y_position:.2f} L{end_x:.2f},{y_position:.2f}"

        glyphs_map[row_track_identifier] = {
            "svg":       svg_path,
            "position":  (0, 0),
            "segments":  row_width,
            "thickness": thickness
        }

    return {
        "glyphs":    glyphs_map,
        "size":      view_size,
        "thickness": thickness
    }

def generate_hybrid_visualization_map(
        strip_glyphs:     dict[str, dict[str, object]],
        matrix_rows:      list[int],
        view_size:        tuple[int, int]     = (260, 380),
        matrix_position:  tuple[float, float] = (146.0, 16.0),
        matrix_size:      tuple[float, float] = (98.0, 98.0),
        strip_thickness:  float               = 8.0,
        matrix_thickness: float               = 4.5
    ) -> dict:

    matrix_map = generate_matrix_visualization_map(
        matrix_rows     = matrix_rows,
        view_size       = view_size,
        thickness       = matrix_thickness,
        matrix_position = matrix_position,
        matrix_size     = matrix_size,
        track_prefix    = "M"
    )

    glyphs_map = {}

    for track_name, glyph_entry in strip_glyphs.items():
        entry = dict(glyph_entry)

        if "thickness" not in entry:
            entry["thickness"] = strip_thickness

        glyphs_map[track_name] = entry

    for track_name, matrix_entry in matrix_map["glyphs"].items():
        glyphs_map[track_name] = dict(matrix_entry)

    return {
        "glyphs":    glyphs_map,
        "size":      view_size,
        "thickness": strip_thickness
    }