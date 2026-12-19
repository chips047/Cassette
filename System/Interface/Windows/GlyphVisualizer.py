from __future__ import annotations

import math
import numpy

from OpenGL    import GL
from OpenGL.GL import shaders

from PyQt6.QtCore import (
    Qt,
    QRect,
    QObject,
    QElapsedTimer
)

from PyQt6.QtGui import (
    QShowEvent,
    QWheelEvent
)

from PyQt6.QtWidgets import (
    QSizePolicy,
    QApplication
)

from System.Common import (
    Utils,
    Constants
)

from System.Interface import Timing

from System.Interface.Animation import LoomEngine
from System.Interface.Windows   import FloatingWindowGPU

# Glyph Visualizer

class GlyphVisualizer(FloatingWindowGPU):
    def __init__(
            self,
            parent: QObject | None,
            model:  str
        ) -> None:

        super().__init__(
            None,
            parent                  = parent,
            margin                  = 50,
            max_tilt_angle          = 9,
            stays_on_top            = True,
            enable_open_animation   = False,
            enable_close_animation  = False
        )

        self.parent                     = parent
        self.device                     = Constants.DEVICES[model]
        self.map_data                   = self.device.visualization_map
        self.map_width, self.map_height = self.map_data["size"]

        self.visual_scale               = 1.0
        self.target_scale               = 1.0
        self.scale_smoothing            = 0.15

        self.content_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )

        self.layout().setAlignment(self.content_widget, Qt.AlignmentFlag(0))

        self.glyphs_gpu               = []
        self.glyph_index_by_id        = {}
        self.total_segments           = 0
        self.last_highlight_entries   = []
        self.highlight_tick_connected = False
        self.highlight_stopwatch      = QElapsedTimer()

        self.is_playing               = False
        self.last_scrubbed_ms         = 0

        self.initialize_geometry()

    # Sizing and Expansion Animation

    def get_content_target_size(self) -> tuple[int, int]:
        target_w = int(self.map_width  * self.target_scale) + 80
        target_h = int(self.map_height * self.target_scale) + 80

        return target_w, target_h

    def get_window_size(self) -> tuple[int, int]:
        return self.get_content_target_size()

    def adjustSize(self) -> None:
        target_w, target_h = self.get_content_target_size()

        if self.is_ready:
            self.animate_resize(target_w, target_h)
            return

        screen_geometry  = QApplication.primaryScreen().availableGeometry()
        available_width  = screen_geometry.width()
        available_height = screen_geometry.height()

        max_possible_h = available_height - 120 - (self.target_margin * 2)

        if target_h > max_possible_h and self.map_height > 0:
            self.target_scale = max(0.2, (max_possible_h - 80) / self.map_height)
            self.visual_scale = self.target_scale
            target_w, target_h = self.get_content_target_size()

        max_margin_x = max(20, (available_width - 46 * 2 - target_w) // 2)
        max_margin_y = max(20, (available_height - 46 * 2 - target_h) // 2)

        self.margin_x = min(max_margin_x, self.target_margin)
        self.margin_y = min(max_margin_y, self.target_margin)

        self.layout().setContentsMargins(
            self.margin_x,
            self.margin_y,
            self.margin_x,
            self.margin_y
        )

        final_width  = target_w + (self.margin_x * 2)
        final_height = target_h + (self.margin_y * 2)

        start_w = min(final_width, 380)
        start_h = min(final_height, 130)

        window = QApplication.activeWindow()
        window_center = window.geometry().center() if window else QApplication.primaryScreen().geometry().center()

        initial_rect = QRect(
            window_center.x() - start_w // 2,
            window_center.y() - start_h // 2,
            start_w,
            start_h
        )

        self.setGeometry(initial_rect)

        if self.animations_active:
            self.window_geometry_property.set_base(initial_rect)

    def animate_resize(
            self,
            target_width:  int,
            target_height: int,
            duration_ms:   int = 400
        ) -> None:

        new_width  = target_width + (self.margin_x * 2)
        new_height = target_height + (self.margin_y * 2)

        current_center = self.geometry().center()
        target_rect    = QRect(
            current_center.x() - new_width // 2,
            current_center.y() - new_height // 2,
            new_width,
            new_height
        )

        if not self.animations_active or not self.animations_enabled:
            self.setGeometry(target_rect)
            return

        self.window_geometry_property.set_base(self.geometry())
        self.window_geometry_property.set_target(
            value           = target_rect,
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def sync_size_delayed(self) -> None:
        target_w, target_h = self.get_content_target_size()
        if self.is_ready:
            self.animate_resize(target_w, target_h, duration_ms = 400)

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        is_first_show = not self.is_ready

        super().showEvent(event)

        if is_first_show:
            target_w, target_h = self.get_content_target_size()
            self.animate_resize(target_w, target_h, duration_ms = 650)
            self.scale_in()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta             = 0.07 if event.angleDelta().y() > 0 else -0.07
        self.target_scale = float(numpy.clip(self.target_scale + delta, 0.3, 4.0))

        self.visual_scale_property.set_target(
            value                      = self.target_scale,
            duration_ms                = 220,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        self.resize_timer.start()

    # Setup

    def setup_timers(self) -> None:
        super().setup_timers()

        self.resize_timer = Timing.Timer(
            interval    = 200,
            callback    = self.sync_size_delayed,
            single_shot = True,
            parent      = self
        )

        self.schedule_connected = False
        self.elapsed            = QElapsedTimer()

        self.visual_scale_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "visual_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_scale_changed
        )

    def on_visual_scale_changed(self, value: float) -> None:
        self.visual_scale = float(value)
        self.update()

    def initialize_geometry(self) -> None:
        current_global_offset = 0

        for glyph_identifier, data in self.map_data["glyphs"].items():
            glyph = self.process_single_glyph(glyph_identifier, data, current_global_offset)
            self.glyphs_gpu.append(glyph)

            current_global_offset += glyph["segment_count"]

        self.glyph_index_by_id        = {glyph["id"]: glyph for glyph in self.glyphs_gpu}
        self.total_segments           = current_global_offset
        self.global_levels            = numpy.zeros((self.total_segments, 2), dtype = numpy.float32)
        self.target_highlight_levels  = numpy.zeros(self.total_segments, dtype = numpy.float32)
        self.current_highlight_levels = numpy.zeros(self.total_segments, dtype = numpy.float32)

    def initialize_shared_buffer(self) -> None:
        self.levels_texture = GL.glGenTextures(1)

        GL.glBindTexture(GL.GL_TEXTURE_1D, self.levels_texture)
        GL.glTexImage1D(
            GL.GL_TEXTURE_1D,
            0,
            GL.GL_RG32F,
            self.total_segments,
            0,
            GL.GL_RG,
            GL.GL_FLOAT,
            None
        )

        GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_1D, GL.GL_TEXTURE_WRAP_S,     GL.GL_CLAMP_TO_EDGE)

    def process_single_glyph(
            self,
            glyph_identifier: str,
            data:             dict,
            global_offset:    int
        ) -> dict:

        path                   = Utils.parse_svg_path_data(data["svg"])
        segment_count          = data.get("segments", 1)
        position_x, position_y = data["position"]
        points_per_segment     = 60

        total_length           = path.length()
        segment_length         = total_length / segment_count

        all_vertices           = []
        starts                 = []
        counts                 = []
        current_buffer_offset  = 0

        for segment_index in range(segment_count):
            start_distance = segment_index * segment_length
            end_distance   = (segment_index + 1) * segment_length

            points = []

            for point_index in range(points_per_segment):
                distance = start_distance + (point_index / (points_per_segment - 1)) * (end_distance - start_distance)
                progress = path.percentAtLength(distance)
                point    = path.pointAtPercent(progress)

                points.append(
                    [
                        point.x()   + position_x  - self.map_width  / 2,
                        -(point.y() + position_y) + self.map_height / 2
                    ]
                )

            points           = numpy.array(points, dtype = numpy.float32)
            segment_vertices = self.calculate_segment_geometry(points, global_offset + segment_index)

            all_vertices.append(segment_vertices)
            vertices_count = len(segment_vertices) // 5

            starts.append(current_buffer_offset)
            counts.append(vertices_count)

            current_buffer_offset += vertices_count

        return {
            "id":                glyph_identifier,
            "vbo_data":          numpy.concatenate(all_vertices).astype(numpy.float32),
            "starts":            numpy.array(starts, dtype = numpy.int32),
            "counts":            numpy.array(counts, dtype = numpy.int32),
            "segment_count":     segment_count,
            "global_base_index": global_offset,
            "thickness":         float(data.get("thickness", self.map_data.get("thickness", 2.2))),
            "schedule":          []
        }

    def calculate_segment_geometry(
            self,
            points:       numpy.ndarray,
            global_index: int
        ) -> numpy.ndarray:

        differences = numpy.diff(points, axis = 0)
        tangents    = numpy.vstack([differences, differences[-1:]])
        normals     = numpy.stack([-tangents[:, 1], tangents[:, 0]], axis = 1)
        lengths     = numpy.linalg.norm(normals, axis = 1, keepdims = True)
        normals    /= numpy.where(lengths == 0, 1.0, lengths)

        index_float = float(global_index)
        result      = numpy.zeros((len(points) * 2, 5), dtype = numpy.float32)

        for point_index, (point, normal) in enumerate(zip(points, normals)):
            result[point_index * 2]     = [point[0], point[1],  normal[0],  normal[1], index_float]
            result[point_index * 2 + 1] = [point[0], point[1], -normal[0], -normal[1], index_float]

        return result.flatten()

    # Render

    def initializeGL(self) -> None:
        super().initializeGL()

        self.initialize_shared_buffer()

        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE)

        self.shader_program = shaders.compileProgram(
            shaders.compileShader(Constants.GLYPH_VERTEX_SHADER,   GL.GL_VERTEX_SHADER),
            shaders.compileShader(Constants.GLYPH_FRAGMENT_SHADER, GL.GL_FRAGMENT_SHADER)
        )

        self.uniform_locations = {
            "mvp":        GL.glGetUniformLocation(self.shader_program, "mvp"),
            "thickness":  GL.glGetUniformLocation(self.shader_program, "uThickness"),
            "levels_tex": GL.glGetUniformLocation(self.shader_program, "uLevelsTex")
        }

        for glyph in self.glyphs_gpu:
            glyph["vao"] = GL.glGenVertexArrays(1)
            glyph["vbo"] = GL.glGenBuffers(1)

            GL.glBindVertexArray(glyph["vao"])
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, glyph["vbo"])
            GL.glBufferData(
                GL.GL_ARRAY_BUFFER,
                glyph["vbo_data"].nbytes,
                glyph["vbo_data"],
                GL.GL_STATIC_DRAW
            )

            stride = 20

            for attribute_index, size, offset in [(0, 2, 0), (1, 2, 8), (2, 1, 16)]:
                GL.glVertexAttribPointer(
                    attribute_index,
                    size,
                    GL.GL_FLOAT,
                    GL.GL_FALSE,
                    stride,
                    GL.ctypes.c_void_p(offset)
                )

                GL.glEnableVertexAttribArray(attribute_index)

    def paintGL(self) -> None:
        super().paintGL()

        GL.glUseProgram(self.shader_program)

        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_1D, self.levels_texture)
        
        GL.glTexSubImage1D(
            GL.GL_TEXTURE_1D,
            0,
            0,
            self.total_segments,
            GL.GL_RG,
            GL.GL_FLOAT,
            self.global_levels
        )
        
        GL.glUniform1i(self.uniform_locations["levels_tex"], 0)

        mvp = self.calculate_matrix(2.0, 2.0)
        mvp.scale(self.visual_scale, self.visual_scale, 1.0)

        GL.glUniformMatrix4fv(
            self.uniform_locations["mvp"],
            1,
            GL.GL_FALSE,
            mvp.data()
        )

        current_thickness = None

        for glyph in self.glyphs_gpu:
            if glyph["thickness"] != current_thickness:
                current_thickness = glyph["thickness"]
                GL.glUniform1f(self.uniform_locations["thickness"], current_thickness)

            GL.glBindVertexArray(glyph["vao"])
            
            GL.glMultiDrawArrays(
                GL.GL_TRIANGLE_STRIP,
                glyph["starts"],
                glyph["counts"],
                len(glyph["starts"])
            )

    # Animations

    def scale_in(self) -> None:
        if not self.animations_active:
            return

        self.scale_property.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 700,
            easing_function            = LoomEngine.Easing.ease_out_quart,
            multiply_duration_by_speed = False
        )

        self.scale_property.set_base(1.0)

    def scale_out(self, cleanup: bool) -> None:
        if not self.animations_active:
            if cleanup:
                self.really_close()
            
            return

        self.scale_property.play_curve(
            keyframes                  = [(0.0, 1.0), (1.0, 0.0)],
            duration_ms                = 500,
            easing_function            = LoomEngine.Easing.ease_in_quart,
            multiply_duration_by_speed = False,
            finished                   = self.really_close if cleanup else None
        )

    # Schedule

    def set_schedule(self, schedule_dict: dict) -> None:
        resolved = {}

        for display_track, items in schedule_dict.items():
            for real_track, real_items in self.expand_display_track_items(display_track, items).items():
                resolved.setdefault(real_track, {}).update(real_items)

        for glyph in self.glyphs_gpu:
            glyph["schedule"] = list(resolved.get(glyph["id"], {}).values())

    def expand_display_track_items(
            self,
            display_track: str,
            items:         dict
        ) -> dict:

        if not self.device.is_master_track(display_track) and not self.device.is_segment_track(display_track):
            return {display_track: items}

        expanded = {}

        for key, item in items.items():
            for real_track, real_segments, real_levels in self.device.expand_display_track_with_levels(
                display_track,
                item.get("segments"),
                item.get("segment_levels")
            ):
                
                item_copy = dict(item)

                if real_segments is None:
                    item_copy.pop("segments", None)
                    item_copy.pop("segment_levels", None)

                else:
                    item_copy["segments"] = real_segments

                    if real_levels is not None:
                        item_copy["segment_levels"] = real_levels

                    else:
                        item_copy.pop("segment_levels", None)

                expanded.setdefault(real_track, {})[f"{key}:{real_track}"] = item_copy

        return expanded

    # Highlighting

    def expand_highlight_entry(self, entry_data: dict) -> list[tuple[str, list[int] | None, list[float] | None]]:
        display_track  = entry_data["track"]
        segments       = entry_data.get("segments")
        segment_levels = entry_data.get("segment_levels")

        if not self.device.is_master_track(display_track) and not self.device.is_segment_track(display_track):
            return [(display_track, segments, segment_levels)]

        return self.device.expand_display_track_with_levels(
            display_track,
            segments,
            segment_levels
        )

    def apply_highlight_entry(
            self,
            entry_data: dict,
            weight:     float
        ) -> None:

        for real_track, real_segments, real_levels in self.expand_highlight_entry(entry_data):
            glyph_info = self.glyph_index_by_id.get(real_track)

            if glyph_info is None:
                continue

            base_index    = glyph_info["global_base_index"]
            segment_count = glyph_info["segment_count"]

            if real_segments is None:
                target_slice                               = slice(base_index, base_index + segment_count)
                self.target_highlight_levels[target_slice] = numpy.maximum(
                    self.target_highlight_levels[target_slice],
                    weight
                )

                continue

            has_levels = real_levels is not None and len(real_levels) == len(real_segments)

            for index, segment_index in enumerate(real_segments):
                if not (0 <= segment_index < segment_count):
                    continue

                level_multiplier = max(0.0, min(1.0, float(real_levels[index]))) if has_levels else 1.0
                target_index     = base_index + segment_index
                candidate_value  = weight * level_multiplier

                if candidate_value > self.target_highlight_levels[target_index]:
                    self.target_highlight_levels[target_index] = candidate_value

    def set_highlights(self, highlight_entries: list[tuple[dict, float]]) -> None:
        self.last_highlight_entries = list(highlight_entries)
        self.target_highlight_levels.fill(0.0)

        if not self.is_playing:
            for entry_data, weight in highlight_entries:
                self.apply_highlight_entry(entry_data, weight)

        self.start_highlight_animation()

    def start_highlight_animation(self) -> None:
        if self.total_segments <= 0:
            return

        difference = float(numpy.max(numpy.abs(self.target_highlight_levels - self.current_highlight_levels)))

        if difference <= 0.004:
            self.current_highlight_levels[:] = self.target_highlight_levels
            self.global_levels[:, 1]         = self.current_highlight_levels
            self.update()
            
            return

        self.highlight_stopwatch.restart()

        if self.highlight_tick_connected:
            return

        LoomEngine.ui_engine.updated.connect(self.process_highlight_tick)
        self.highlight_tick_connected = True

    def stop_highlight_animation(self) -> None:
        if not self.highlight_tick_connected:
            return

        LoomEngine.ui_engine.updated.disconnect(self.process_highlight_tick)
        self.highlight_tick_connected = False

    def process_highlight_tick(self) -> None:
        delta_sec = min(0.05, max(0.001, float(self.highlight_stopwatch.restart()) / 1000.0))
        blend     = 1.0 - math.exp(-delta_sec * 18.0)

        self.current_highlight_levels += (self.target_highlight_levels - self.current_highlight_levels) * blend
        difference                     = float(numpy.max(numpy.abs(self.target_highlight_levels - self.current_highlight_levels)))

        if difference <= 0.004:
            self.current_highlight_levels[:] = self.target_highlight_levels
            self.stop_highlight_animation()

        self.global_levels[:, 1] = self.current_highlight_levels
        self.update()

    # Playback

    def play_all(self, ms_start: int = 0) -> None:
        self.is_playing        = True
        self.virtual_time      = ms_start
        self.last_process_time = 0

        self.target_highlight_levels.fill(0.0)
        self.start_highlight_animation()
        self.elapsed.start()

        if not self.schedule_connected:
            LoomEngine.ui_engine.updated.connect(self.process_schedule)
            self.schedule_connected = True

    def stop_all(self) -> None:
        self.is_playing = False

        if self.schedule_connected:
            LoomEngine.ui_engine.updated.disconnect(self.process_schedule)
            self.schedule_connected = False

        self.virtual_time      = 0
        self.last_process_time = 0

        self.set_highlights(self.last_highlight_entries)
        self.update()

    def update_levels_for_time(self, now_ms: float) -> None:
        self.global_levels[:, 0].fill(0.0)

        for glyph in self.glyphs_gpu:
            base_index = glyph["global_base_index"]

            for item in glyph["schedule"]:
                if not (item["start"] <= now_ms <= item["start"] + item["duration"]):
                    continue

                brightness = self.get_item_brightness(item, now_ms)
                target     = self.get_target_slice(item, base_index, glyph["segment_count"])

                if "segment_levels" in item and "segments" in item and len(item["segment_levels"]) == len(item["segments"]):
                    scaled_levels                 = numpy.array(item["segment_levels"], dtype = numpy.float32) * brightness
                    self.global_levels[target, 0] = numpy.maximum(self.global_levels[target, 0], scaled_levels)

                else:
                    self.global_levels[target, 0] = numpy.maximum(self.global_levels[target, 0], brightness)

    def process_schedule(self) -> None:
        real_elapsed            = self.elapsed.elapsed()
        self.virtual_time      += (real_elapsed - self.last_process_time) * self.player.speed
        self.last_process_time  = real_elapsed

        now_ms = self.virtual_time
        self.update_levels_for_time(now_ms)
        self.update()

    def on_playhead_scrubbed(self, position_ms: float) -> None:
        if self.is_playing:
            return

        if abs(position_ms - self.last_scrubbed_ms) < 1:
            return

        self.last_scrubbed_ms = position_ms
        self.update_levels_for_time(position_ms)
        self.update()

    def on_visualizator_data_changed(self) -> None:
        if self.is_playing or not self.parent:
            return

        composition = self.parent.composition

        if not composition:
            return

        self.set_schedule(composition.glyphs.visualizator_data)
        self.update_levels_for_time(self.last_scrubbed_ms)
        self.update()

    def get_item_brightness(
            self,
            item:   dict,
            now_ms: float
        ) -> float:

        if "keyframes" in item:
            start_ms    = item["start"]
            duration_ms = item["duration"]
            progress    = (now_ms - start_ms) / duration_ms if duration_ms > 0 else 1.0

            easing_name = item.get("easing", "linear")
            easing_func = Constants.VISUAL_EASINGS.get(easing_name, Constants.VISUAL_EASINGS["linear"])

            return self.interpolate_keyframes(item["keyframes"], progress, easing_func)

        return float(item["brightness"])

    def get_target_slice(
            self,
            item:          dict,
            base_index:    int,
            segment_count: int
        ) -> slice | numpy.ndarray:

        if "segments" in item:
            return base_index + numpy.array(item["segments"], dtype = numpy.intp)

        return slice(base_index, base_index + segment_count)

    def interpolate_keyframes(
            self,
            keyframes:       list[tuple[float, float]],
            progress:        float,
            easing_function: object
        ) -> float:

        if not keyframes:
            return 0.0

        if progress <= keyframes[0][0]:
            return float(keyframes[0][1])

        if progress >= keyframes[-1][0]:
            return float(keyframes[-1][1])

        for (time_start, value_start), (time_end, value_end) in zip(keyframes, keyframes[1:]):
            if not (time_start <= progress <= time_end):
                continue

            segment_duration = time_end - time_start
            local_progress   = (progress - time_start) / segment_duration if segment_duration > 0 else 1.0

            return value_start + (value_end - value_start) * easing_function(local_progress)

        return float(keyframes[-1][1])

    # Utilities

    def exit(self, cleanup: bool = True) -> None:
        self.allow_exit = True
        self.stop_all()
        self.stop_highlight_animation()
        self.resize_timer.stop()
        self.scale_out(cleanup)

    def really_close(self) -> None:
        self.stop_highlight_animation()

        if self.isValid() and self.context() is not None:
            self.makeCurrent()

            try:
                for glyph in self.glyphs_gpu:
                    if "vao" in glyph and glyph["vao"]:
                        GL.glDeleteVertexArrays(1, [glyph["vao"]])
                        glyph["vao"] = None

                    if "vbo" in glyph and glyph["vbo"]:
                        GL.glDeleteBuffers(1, [glyph["vbo"]])
                        glyph["vbo"] = None

                if getattr(self, "levels_texture", None):
                    GL.glDeleteTextures(1, [self.levels_texture])
                    self.levels_texture = None

                if getattr(self, "shader_program", None):
                    GL.glDeleteProgram(self.shader_program)
                    self.shader_program = None

            except Exception:
                pass

            self.doneCurrent()

        super().really_close()