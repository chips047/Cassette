from __future__ import annotations

import json
import math
import numpy
import random
import struct

from OpenGL    import GL
from OpenGL.GL import shaders

from PyQt6.QtCore import (
    Qt,
    QRect,
    QPointF,
    pyqtSignal,
    QElapsedTimer
)

from PyQt6.QtGui import (
    QImage,
    QCursor,
    QVector3D,
    QHideEvent,
    QMatrix4x4,
    QShowEvent,
    QMouseEvent,
    QWheelEvent,
    QResizeEvent,
    QSurfaceFormat
)

from PyQt6.QtWidgets       import QWidget
from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from System.Common import (
    Utils,
    Constants
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine,
    WindowAnimator
)

# Portal Instance Record

class PortalInstance:
    def __init__(
            self,
            position:    QVector3D,
            normal:      QVector3D,
            time_offset: float = 0.0
        ) -> None:

        self.position         = position
        self.normal           = normal
        self.scale            = 0.0
        self.alpha            = 1.0
        self.time_offset      = time_offset
        self.is_closing       = False
        self.closing_progress = 0.0
        self.mode             = 0
        self.suction_power    = 0.0
        self.spin_speed       = 0.20
        self.spin_phase       = time_offset
        self.instability      = 0.0
        self.target_suction   = -1.0

        self.setup_handles()

    # Setup

    def setup_handles(self) -> None:
        self.scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "portal_scale",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_scale_changed
        )

        self.suction_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "portal_suction",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_suction_changed
        )

        self.spin_speed_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "portal_spin_speed",
            base_value = 0.20,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_spin_speed_changed
        )

        self.closing_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "portal_closing",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_closing_changed
        )

    # Callbacks

    def on_scale_changed(self, value: float) -> None:
        self.scale = float(value)

    def on_suction_changed(self, value: float) -> None:
        self.suction_power = float(value)

    def on_spin_speed_changed(self, value: float) -> None:
        self.spin_speed = float(value)

    def on_closing_changed(self, value: float) -> None:
        self.closing_progress = float(value)

    # State Transitions

    def start_open(self) -> None:
        self.scale_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 400,
            easing_function            = LoomEngine.Easing.smooth,
            multiply_duration_by_speed = False
        )

        self.spin_speed_handle.set_target(
            value                      = 0.65,
            duration_ms                = 850,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def set_target_suction(self, target_suction: float) -> None:
        if self.target_suction == target_suction:
            return

        self.target_suction = target_suction

        self.suction_handle.set_target(
            value                      = target_suction,
            duration_ms                = 1200,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def start_close(self, on_finished: object) -> None:
        self.is_closing = True

        self.scale_handle.stop()
        self.suction_handle.stop()

        self.closing_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 460,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            finished                   = on_finished
        )

        self.scale_handle.play_curve(
            keyframes                  = [(0.0, float(self.scale)), (1.0, 0.0)],
            duration_ms                = 460,
            easing_function            = LoomEngine.Easing.ease_in_quad,
            multiply_duration_by_speed = False
        )

        self.suction_handle.set_target(
            value                      = 0.0,
            duration_ms                = 400,
            easing_function            = LoomEngine.Easing.ease_out_quad,
            multiply_duration_by_speed = False
        )

    def cleanup(self) -> None:
        LoomEngine.ui_engine.unbind_owner(self)

# Portal Gun Overlay Widget

class PortalGunOverlay(Lifecycle.LoomAnimationMixin, QOpenGLWidget):
    dismiss_requested = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.gun_position_x                = 0.0
        self.gun_position_y                = -200.0
        self.gun_velocity_x                = 0.0
        self.gun_velocity_y                = 0.0
        self.recoil_offset_x               = 0.0
        self.recoil_offset_y               = 0.0

        self.gun_rotation_x                = 0.0
        self.gun_rotation_y                = 0.0
        self.gun_rotation_z                = 0.0

        self.angular_velocity_x            = 0.0
        self.angular_velocity_y            = 0.0
        self.angular_velocity_z            = 0.0

        self.gun_is_falling                = True
        self.gun_is_equipped               = False
        self.gun_is_resting                = False

        self.drop_played                   = False

        self.portals                       = []
        self.closing_portal                = None
        self.portal_time                   = 0.0
        self.delta_seconds                 = 0.016
        self.is_capturing_scene            = False

        self.merger_in_progress            = False
        self.merger_progress               = 0.0
        self.merger_primary_portal         = None
        self.merger_start_position         = QVector3D()
        self.merger_impact_position        = QVector3D()
        self.merger_center_x               = 0.0
        self.merger_center_y               = 0.0

        self.clean_scene_array             = None
        self.damage_array                  = None
        self.has_damage                    = False
        self.transfer_timer_seconds        = 0.0

        self.projectile_active             = False
        self.projectile_start              = QPointF()
        self.projectile_end                = QPointF()
        self.projectile_progress           = 0.0
        self.projectile_hits_glass         = False

        self.muzzle_flash_alpha            = 0.0
        self.bulb_glow_pulse               = 1.0

        self.gun_mesh_vertex_array_object  = None
        self.gun_mesh_vertex_buffer_object = None
        self.gun_vertex_count              = 0

        self.quad_vertex_array_object      = None
        self.quad_vertex_buffer_object     = None

        self.beam_vertex_array_object      = None
        self.beam_vertex_buffer_object     = None

        self.portal_shader                 = None
        self.damage_shader                 = None
        self.gun_shader                    = None
        self.beam_shader                   = None

        self.scene_texture_id              = None
        self.damage_texture_id             = None

        self.setup_surface_format()
        self.setup_simulation_handles()
        self.setup_widget_properties()

        self.destroyed.connect(self.clear_all_portals)

    # Setup Methods

    def setup_surface_format(self) -> None:
        surface_format = QSurfaceFormat()
        surface_format.setVersion(4, 1)
        surface_format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        surface_format.setDepthBufferSize(24)
        surface_format.setAlphaBufferSize(8)
        surface_format.setSwapBehavior(QSurfaceFormat.SwapBehavior.DoubleBuffer)

        self.setFormat(surface_format)

    def setup_widget_properties(self) -> None:
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        self.setMouseTracking(True)

        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        parent_rectangle = self.parentWidget().rect() if self.parentWidget() else QRect(
            0,
            0,
            1000,
            640
        )
        
        self.setGeometry(parent_rectangle)
        self.show()
        self.raise_()

    def setup_simulation_handles(self) -> None:
        self.simulation_connected = False
        self.simulation_stopwatch = QElapsedTimer()
        self.simulation_stopwatch.start()

        self.projectile_progress_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "portal_projectile_progress",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_projectile_progress_changed
        )

        self.muzzle_flash_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "portal_muzzle_flash",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_muzzle_flash_changed
        )

        self.merger_progress_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "portal_merger_progress",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_merger_progress_changed
        )

    # Animation Callbacks

    def on_projectile_progress_changed(self, value: float) -> None:
        self.projectile_progress = float(value)

    def on_muzzle_flash_changed(self, value: float) -> None:
        self.muzzle_flash_alpha = float(value)

    def on_merger_progress_changed(self, value: float) -> None:
        self.merger_progress = float(value)

    def clear_all_portals(self) -> None:
        for portal in self.portals:
            portal.cleanup()

        self.portals.clear()

        if self.closing_portal is not None:
            self.closing_portal.cleanup()
            self.closing_portal = None

    def finish_closing_portal(self) -> None:
        if self.closing_portal is None:
            return

        self.closing_portal.cleanup()
        self.closing_portal = None

    def finish_projectile_flight(self) -> None:
        self.projectile_active = False
        self.on_projectile_impact()

    # Lifecycle Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)

        self.simulation_stopwatch.restart()

        if not self.simulation_connected:
            LoomEngine.ui_engine.updated.connect(self.advance_simulation_step)
            self.simulation_connected = True

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)

        if self.simulation_connected:
            LoomEngine.ui_engine.updated.disconnect(self.advance_simulation_step)
            self.simulation_connected = False

    # OpenGL Initialization

    def initializeGL(self) -> None:
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFuncSeparate(
            GL.GL_SRC_ALPHA,
            GL.GL_ONE_MINUS_SRC_ALPHA,
            GL.GL_ONE,
            GL.GL_ONE_MINUS_SRC_ALPHA
        )
        GL.glClearColor(
            0.0,
            0.0,
            0.0,
            0.0
        )

        portal_vertex_shader   = shaders.compileShader(Constants.PORTAL_VERTEX_SHADER, GL.GL_VERTEX_SHADER)
        portal_fragment_shader = shaders.compileShader(Constants.PORTAL_FRAGMENT_SHADER, GL.GL_FRAGMENT_SHADER)
        self.portal_shader     = shaders.compileProgram(portal_vertex_shader, portal_fragment_shader)

        damage_vertex_shader   = shaders.compileShader(Constants.DAMAGE_VERTEX_SHADER, GL.GL_VERTEX_SHADER)
        damage_fragment_shader = shaders.compileShader(Constants.DAMAGE_FRAGMENT_SHADER, GL.GL_FRAGMENT_SHADER)
        self.damage_shader     = shaders.compileProgram(damage_vertex_shader, damage_fragment_shader)

        gun_vertex_shader      = shaders.compileShader(Constants.GUN_VERTEX_SHADER, GL.GL_VERTEX_SHADER)
        gun_fragment_shader    = shaders.compileShader(Constants.GUN_FRAGMENT_SHADER, GL.GL_FRAGMENT_SHADER)
        self.gun_shader        = shaders.compileProgram(gun_vertex_shader, gun_fragment_shader)

        beam_vertex_shader     = shaders.compileShader(Constants.BEAM_VERTEX_SHADER, GL.GL_VERTEX_SHADER)
        beam_fragment_shader   = shaders.compileShader(Constants.BEAM_FRAGMENT_SHADER, GL.GL_FRAGMENT_SHADER)
        self.beam_shader       = shaders.compileProgram(beam_vertex_shader, beam_fragment_shader)

        self.scene_texture_id = GL.glGenTextures(1)
        
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.scene_texture_id)
        
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
        
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

        self.damage_texture_id = GL.glGenTextures(1)
        
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.damage_texture_id)
        
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
        
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

        self.build_portal_quad()
        self.build_beam_buffers()
        self.load_gun_geometry()

    # Geometry Buffers

    def build_portal_quad(self) -> None:
        vertices = numpy.array([
            -1.0, -1.0, 0.0,  0.0, 0.0,
             1.0, -1.0, 0.0,  1.0, 0.0,
             1.0,  1.0, 0.0,  1.0, 1.0,
            -1.0, -1.0, 0.0,  0.0, 0.0,
             1.0,  1.0, 0.0,  1.0, 1.0,
            -1.0,  1.0, 0.0,  0.0, 1.0
        ], dtype = numpy.float32)

        self.quad_vertex_array_object  = GL.glGenVertexArrays(1)
        self.quad_vertex_buffer_object = GL.glGenBuffers(1)

        GL.glBindVertexArray(self.quad_vertex_array_object)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.quad_vertex_buffer_object)
        GL.glBufferData(
            GL.GL_ARRAY_BUFFER,
            vertices.nbytes,
            vertices,
            GL.GL_STATIC_DRAW
        )

        stride = 5 * 4

        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(
            0,
            3,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            stride,
            GL.ctypes.c_void_p(0)
        )

        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(
            1,
            2,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            stride,
            GL.ctypes.c_void_p(12)
        )

        GL.glBindVertexArray(0)

    def build_beam_buffers(self) -> None:
        self.beam_vertex_array_object  = GL.glGenVertexArrays(1)
        self.beam_vertex_buffer_object = GL.glGenBuffers(1)

        GL.glBindVertexArray(self.beam_vertex_array_object)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.beam_vertex_buffer_object)
        GL.glBufferData(
            GL.GL_ARRAY_BUFFER,
            6 * 3 * 4,
            None,
            GL.GL_DYNAMIC_DRAW
        )

        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(
            0,
            3,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            3 * 4,
            GL.ctypes.c_void_p(0)
        )

        GL.glBindVertexArray(0)

    def setup_gun_mesh_buffers(self, vertex_data: numpy.ndarray) -> None:
        flat_data             = vertex_data.flatten()
        self.gun_vertex_count = len(vertex_data)

        self.gun_mesh_vertex_array_object  = GL.glGenVertexArrays(1)
        self.gun_mesh_vertex_buffer_object = GL.glGenBuffers(1)

        GL.glBindVertexArray(self.gun_mesh_vertex_array_object)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.gun_mesh_vertex_buffer_object)
        GL.glBufferData(
            GL.GL_ARRAY_BUFFER,
            flat_data.nbytes,
            flat_data,
            GL.GL_STATIC_DRAW
        )

        stride = 10 * 4

        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(
            0,
            3,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            stride,
            GL.ctypes.c_void_p(0)
        )

        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(
            1,
            3,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            stride,
            GL.ctypes.c_void_p(12)
        )

        GL.glEnableVertexAttribArray(2)
        GL.glVertexAttribPointer(
            2,
            3,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            stride,
            GL.ctypes.c_void_p(24)
        )

        GL.glEnableVertexAttribArray(3)
        GL.glVertexAttribPointer(
            3,
            1,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            stride,
            GL.ctypes.c_void_p(36)
        )

        GL.glBindVertexArray(0)

    # Model Loader

    def load_gun_geometry(self) -> None:
        model_path = Utils.get_resource_path("System/Assets/3D/PortalGun.glb")

        with open(model_path, "rb") as file_handle:
            file_bytes = file_handle.read()

        json_length   = struct.unpack("<I", file_bytes[12:16])[0]
        parsed_json   = json.loads(file_bytes[20 : 20 + json_length].decode("utf-8"))

        binary_offset = 20 + json_length + 8
        binary_data   = file_bytes[binary_offset:]

        component_types = {
            5120: numpy.int8,
            5121: numpy.uint8,
            5122: numpy.int16,
            5123: numpy.uint16,
            5125: numpy.uint32,
            5126: numpy.float32
        }

        type_dimensions = {
            "SCALAR": 1,
            "VEC2":   2,
            "VEC3":   3,
            "VEC4":   4
        }

        def read_accessor(accessor_index: int) -> numpy.ndarray:
            accessor_dictionary    = parsed_json["accessors"][accessor_index]
            buffer_view_dictionary = parsed_json["bufferViews"][accessor_dictionary["bufferView"]]
            offset                 = buffer_view_dictionary.get("byteOffset", 0) + accessor_dictionary.get("byteOffset", 0)
            component_type         = component_types[accessor_dictionary["componentType"]]
            dimensions             = type_dimensions[accessor_dictionary["type"]]
            count                  = accessor_dictionary["count"]
            stride                 = buffer_view_dictionary.get("byteStride", 0)
            element_size           = dimensions * numpy.dtype(component_type).itemsize

            if stride == 0 or stride == element_size:
                data_slice = numpy.frombuffer(
                    binary_data,
                    dtype  = component_type,
                    count  = count * dimensions,
                    offset = offset
                )

                if dimensions > 1:
                    data_slice = data_slice.reshape((count, dimensions))

                return data_slice

            result = numpy.empty((count, dimensions), dtype = component_type)

            for step_index in range(count):
                start_byte         = offset + step_index * stride
                result[step_index] = numpy.frombuffer(binary_data[start_byte : start_byte + element_size], dtype = component_type)

            return result

        combined_vertices = []

        for mesh in parsed_json.get("meshes", []):
            for primitive in mesh.get("primitives", []):
                attributes = primitive.get("attributes", {})

                if "POSITION" not in attributes:
                    continue

                positions = read_accessor(attributes["POSITION"]).astype(numpy.float32)
                normals   = None

                if "NORMAL" in attributes:
                    normals = read_accessor(attributes["NORMAL"]).astype(numpy.float32)

                if "indices" in primitive:
                    indices   = read_accessor(primitive["indices"]).astype(numpy.int64).flatten()
                    positions = positions[indices]

                    if normals is not None:
                        normals = normals[indices]

                if normals is None:
                    triangle_count        = len(positions) // 3
                    triangles             = positions[: triangle_count * 3].reshape(-1, 3, 3)
                    edge_one              = triangles[:, 1] - triangles[:, 0]
                    edge_two              = triangles[:, 2] - triangles[:, 0]
                    face_normals          = numpy.cross(edge_one, edge_two)
                    lengths               = numpy.linalg.norm(face_normals, axis = 1, keepdims = True)
                    lengths[lengths == 0] = 1.0
                    face_normals          = face_normals / lengths
                    normals               = numpy.repeat(face_normals, 3, axis = 0)

                material_index = primitive.get("material", 0)
                materials_list = parsed_json.get("materials", [])
                material_dict  = materials_list[material_index] if material_index < len(materials_list) else {}
                material_name  = str(material_dict.get("name", "")).lower()

                physically_based_rendering_information = material_dict.get("pbrMetallicRoughness", {})
                base_color                             = physically_based_rendering_information.get("baseColorFactor", [0.86, 0.86, 0.88, 1.0])[:3]

                is_glow = (
                    "fluid"  in material_name or
                    "liquid" in material_name or
                    "green"  in material_name or
                    "bulb"   in material_name or
                    "glass"  in material_name
                )

                if is_glow or (base_color[1] > 0.65 and base_color[0] < 0.4):
                    color_rgb     = [0.25, 0.98, 0.18]
                    emissive_flag = 1.0

                else:
                    color_rgb     = [base_color[0], base_color[1], base_color[2]]
                    emissive_flag = 0.0

                vertex_count = len(positions)
                interleaved  = numpy.empty((vertex_count, 10), dtype = numpy.float32)

                interleaved[:, 0:3] = positions
                interleaved[:, 3:6] = normals
                interleaved[:, 6:9] = color_rgb
                interleaved[:, 9]   = emissive_flag

                combined_vertices.append(interleaved)

        all_data = numpy.concatenate(combined_vertices, axis = 0)

        positions_only = all_data[:, 0:3]
        min_bounds     = numpy.min(positions_only, axis = 0)
        max_bounds     = numpy.max(positions_only, axis = 0)
        center         = (min_bounds + max_bounds) / 2.0
        span_size      = float(numpy.max(max_bounds - min_bounds))

        if span_size <= 0.0:
            span_size = 1.0

        all_data[:, 0:3] = (all_data[:, 0:3] - center) / span_size

        extents = max_bounds - min_bounds

        if extents[2] > extents[0] and extents[2] > extents[1]:
            temporary_position_x = numpy.copy(all_data[:, 0])
            all_data[:, 0]       = all_data[:, 2]
            all_data[:, 2]       = -temporary_position_x

            temporary_normal_x   = numpy.copy(all_data[:, 3])
            all_data[:, 3]       = all_data[:, 5]
            all_data[:, 5]       = -temporary_normal_x

        all_data[:, 0] = -all_data[:, 0]
        all_data[:, 2] = -all_data[:, 2]
        all_data[:, 3] = -all_data[:, 3]
        all_data[:, 5] = -all_data[:, 5]

        self.setup_gun_mesh_buffers(all_data)

    # Scene Capture

    def capture_underlying_scene(self) -> None:
        if self.is_capturing_scene:
            return

        parent = self.parentWidget()

        if parent is None:
            return

        width_px  = self.width()
        height_px = self.height()

        if width_px <= 0 or height_px <= 0:
            return

        self.is_capturing_scene = True

        try:
            was_visible = self.isVisible()

            if was_visible:
                self.setVisible(False)

            pixmap = parent.grab()

            if was_visible:
                self.setVisible(True)

            image     = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            pointer   = image.bits()

            pointer.setsize(image.sizeInBytes())
            raw_bytes = bytes(pointer)

            self.clean_scene_array = numpy.frombuffer(raw_bytes, dtype = numpy.uint8).reshape((height_px, width_px, 4)).copy()

            if self.damage_array is None or self.damage_array.shape != (height_px, width_px, 4):
                self.damage_array = numpy.zeros((height_px, width_px, 4), dtype = numpy.uint8)

            GL.glBindTexture(GL.GL_TEXTURE_2D, self.scene_texture_id)
            
            GL.glTexImage2D(
                GL.GL_TEXTURE_2D, 0, GL.GL_RGBA,
                width_px, height_px, 0,
                GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, raw_bytes
            )
            
            GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.damage_texture_id)
            
            GL.glTexImage2D(
                GL.GL_TEXTURE_2D, 0, GL.GL_RGBA,
                width_px, height_px, 0,
                GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, self.damage_array.tobytes()
            )
            
            GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

        finally:
            self.is_capturing_scene = False

    def update_damage_texture_region(
            self,
            minimum_x: int,
            minimum_y: int,
            maximum_x: int,
            maximum_y: int
        ) -> None:

        if self.damage_array is None:
            return

        sub_array = self.damage_array[minimum_y : maximum_y, minimum_x : maximum_x].copy()
        sub_bytes = sub_array.tobytes()

        GL.glBindTexture(GL.GL_TEXTURE_2D, self.damage_texture_id)
        
        GL.glTexSubImage2D(
            GL.GL_TEXTURE_2D, 0,
            minimum_x, minimum_y,
            maximum_x - minimum_x, maximum_y - minimum_y,
            GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, sub_bytes
        )
        
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

    # Matter Transfer Engine

    def process_matter_transfer(self) -> None:
        if self.damage_array is None or self.clean_scene_array is None or len(self.portals) < 2:
            return

        portal_source = self.portals[0]
        portal_target = self.portals[1]

        if portal_source.suction_power < 0.15 or portal_source.scale < 0.20:
            return

        height_px, width_px, _ = self.damage_array.shape

        source_center_x = int(portal_source.position.x())
        source_center_y = int(portal_source.position.y())

        target_center_x = int(portal_target.position.x())
        target_center_y = int(portal_target.position.y())

        carve_radius_px = int(95.0 * portal_source.scale * portal_source.suction_power)

        if carve_radius_px < 6:
            return

        source_minimum_x = max(0, source_center_x - carve_radius_px)
        source_maximum_x = min(width_px, source_center_x + carve_radius_px)
        source_minimum_y = max(0, source_center_y - carve_radius_px)
        source_maximum_y = min(height_px, source_center_y + carve_radius_px)

        if source_maximum_x <= source_minimum_x or source_maximum_y <= source_minimum_y:
            return

        grid_y, grid_x = numpy.ogrid[
            source_minimum_y - source_center_y : source_maximum_y - source_center_y,
            source_minimum_x - source_center_x : source_maximum_x - source_center_x
        ]

        distance_squared = grid_x * grid_x + grid_y * grid_y
        radius_squared   = float(carve_radius_px * carve_radius_px)
        inside_mask      = distance_squared <= radius_squared

        if not numpy.any(inside_mask):
            return

        source_damage_slice  = self.damage_array[source_minimum_y : source_maximum_y, source_minimum_x : source_maximum_x]
        source_clean_slice   = self.clean_scene_array[source_minimum_y : source_maximum_y, source_minimum_x : source_maximum_x]

        stolen_matter_sample = source_clean_slice[inside_mask].copy()

        normalized_distance = numpy.sqrt(distance_squared[inside_mask]) / float(carve_radius_px)
        void_alpha          = numpy.clip((1.0 - normalized_distance * 0.95) * 255.0, 0, 255).astype(numpy.uint8)

        source_damage_slice[inside_mask, 0] = numpy.clip(source_damage_slice[inside_mask, 0] * 0.92 + 2, 0, 255).astype(numpy.uint8)
        source_damage_slice[inside_mask, 1] = numpy.clip(source_damage_slice[inside_mask, 1] * 0.92 + 8, 0, 255).astype(numpy.uint8)
        source_damage_slice[inside_mask, 2] = numpy.clip(source_damage_slice[inside_mask, 2] * 0.92 + 3, 0, 255).astype(numpy.uint8)
        source_damage_slice[inside_mask, 3] = numpy.maximum(source_damage_slice[inside_mask, 3], void_alpha)

        event_horizon_core                           = distance_squared <= (radius_squared * 0.22)
        source_damage_slice[event_horizon_core, 0:3] = 0
        source_damage_slice[event_horizon_core, 3]   = 255

        self.update_damage_texture_region(
            source_minimum_x,
            source_minimum_y,
            source_maximum_x,
            source_maximum_y
        )

        target_minimum_x = max(0, target_center_x - carve_radius_px)
        target_maximum_x = min(width_px, target_center_x + carve_radius_px)
        target_minimum_y = max(0, target_center_y - carve_radius_px)
        target_maximum_y = min(height_px, target_center_y + carve_radius_px)

        if target_maximum_x <= target_minimum_x or target_maximum_y <= target_minimum_y:
            self.has_damage = True
            return

        target_damage_slice = self.damage_array[target_minimum_y : target_maximum_y, target_minimum_x : target_maximum_x]

        target_grid_y, target_grid_x = numpy.ogrid[
            target_minimum_y - target_center_y : target_maximum_y - target_center_y,
            target_minimum_x - target_center_x : target_maximum_x - target_center_x
        ]

        target_distance_squared = target_grid_x * target_grid_x + target_grid_y * target_grid_y
        target_mask             = target_distance_squared <= radius_squared

        matching_elements = min(len(stolen_matter_sample), numpy.count_nonzero(target_mask))

        if matching_elements > 0:
            target_indices = numpy.where(target_mask)
            sub_target_y   = target_indices[0][:matching_elements]
            sub_target_x   = target_indices[1][:matching_elements]

            eject_portion  = stolen_matter_sample[:matching_elements]
            deposit_rate   = 0.08

            for channel in range(3):
                target_damage_slice[sub_target_y, sub_target_x, channel] = numpy.clip(
                    target_damage_slice[sub_target_y, sub_target_x, channel] * (1.0 - deposit_rate) +
                    eject_portion[:, channel] * deposit_rate,
                    0, 255
                ).astype(numpy.uint8)

            target_damage_slice[sub_target_y, sub_target_x, 1] = numpy.clip(
                target_damage_slice[sub_target_y, sub_target_x, 1] + 3, 0, 255
            ).astype(numpy.uint8)

            target_damage_slice[sub_target_y, sub_target_x, 3] = numpy.maximum(
                target_damage_slice[sub_target_y, sub_target_x, 3],
                220
            )

            self.update_damage_texture_region(
                target_minimum_x,
                target_minimum_y,
                target_maximum_x,
                target_maximum_y
            )

        self.has_damage = True

    # Physics Simulation

    def spawn_falling_gun(self) -> None:
        window_width            = float(self.width())
        target_x                = window_width - 150.0

        self.gun_position_x     = target_x
        self.gun_position_y     = -120.0
        self.gun_velocity_x     = float(random.uniform(-2.2, -1.2))
        self.gun_velocity_y     = float(random.uniform(2.5, 4.5))

        self.gun_rotation_x     = float(random.uniform(0.0, 360.0))
        self.gun_rotation_y     = float(random.uniform(0.0, 360.0))
        self.gun_rotation_z     = float(random.uniform(0.0, 360.0))

        self.angular_velocity_x = float(random.uniform(-12.0, 12.0))
        self.angular_velocity_y = float(random.uniform(-12.0, 12.0))
        self.angular_velocity_z = float(random.uniform(-14.0, 14.0))

        self.gun_is_falling     = True
        self.gun_is_resting     = False
        self.gun_is_equipped    = False

    def advance_simulation_step(self) -> None:
        delta_seconds        = min(0.05, max(0.001, float(self.simulation_stopwatch.restart()) / 1000.0))
        frame_ratio          = min(2.5, delta_seconds * 60.0)
        self.delta_seconds   = delta_seconds

        self.portal_time    += delta_seconds
        self.bulb_glow_pulse = 0.85 + 0.35 * math.sin(self.portal_time * 6.0)

        if self.gun_is_falling:
            self.process_gun_fall_physics(frame_ratio)

        elif self.gun_is_equipped:
            self.process_equipped_physics(frame_ratio)

        if self.merger_in_progress:
            self.advance_merger_simulation_step(delta_seconds)

        else:
            target_suction = 1.0 if len(self.portals) >= 2 else 0.20

            for portal in self.portals:
                portal.set_target_suction(target_suction)
                portal.spin_phase += delta_seconds * portal.spin_speed

            self.transfer_timer_seconds += delta_seconds

            if self.transfer_timer_seconds >= 0.048:
                self.transfer_timer_seconds = 0.0
                self.process_matter_transfer()

        if self.closing_portal is not None:
            closing_speed_multiplier        = 1.0 + self.closing_portal.closing_progress * 2.0
            self.closing_portal.spin_phase += delta_seconds * (self.closing_portal.spin_speed * closing_speed_multiplier)

        if len(self.portals) == 2:
            self.portals[0].mode = 1
            self.portals[1].mode = 2

        elif len(self.portals) == 1:
            self.portals[0].mode = 0

        self.update()

    def advance_merger_simulation_step(self, delta_seconds: float) -> None:
        if self.merger_primary_portal is None:
            self.merger_in_progress = False
            return

        convergence_factor = 1.0 - math.pow(self.merger_progress, 1.6)
        spiral_angle       = self.merger_progress * 22.0

        offset_x = (self.merger_impact_position.x() - self.merger_center_x) * convergence_factor
        offset_y = (self.merger_impact_position.y() - self.merger_center_y) * convergence_factor

        rotated_x = offset_x * math.cos(spiral_angle) - offset_y * math.sin(spiral_angle)
        rotated_y = offset_x * math.sin(spiral_angle) + offset_y * math.cos(spiral_angle)

        self.merger_primary_portal.position = QVector3D(
            self.merger_center_x + rotated_x,
            self.merger_center_y + rotated_y,
            0.0
        )

        self.merger_primary_portal.scale         = min(1.85, 1.0 + self.merger_progress * 0.9)
        self.merger_primary_portal.suction_power = min(1.9, 1.0 + self.merger_progress * 1.2)
        self.merger_primary_portal.spin_speed    = 0.65 + self.merger_progress * 2.8
        self.merger_primary_portal.spin_phase   += delta_seconds * self.merger_primary_portal.spin_speed
        self.merger_primary_portal.instability   = self.merger_progress

        shake_amplitude      = self.merger_progress * 14.0
        self.recoil_offset_x = float(random.uniform(-shake_amplitude, shake_amplitude))
        self.recoil_offset_y = float(random.uniform(-shake_amplitude, shake_amplitude))

        animator = WindowAnimator.animator

        if animator is not None and self.merger_progress > 0.25:
            animator.offset_x_handle.set_target(
                float(random.uniform(-shake_amplitude * 0.4, shake_amplitude * 0.4)),
                20,
                LoomEngine.Easing.ease_out_cubic
            )

            animator.offset_y_handle.set_target(
                float(random.uniform(-shake_amplitude * 0.4, shake_amplitude * 0.4)),
                20,
                LoomEngine.Easing.ease_out_cubic
            )

    def detonate_portal_collision(self) -> None:
        self.merger_in_progress    = False
        self.merger_primary_portal = None

        detonation_x = self.merger_center_x
        detonation_y = self.merger_center_y

        self.clear_all_portals()

        if self.damage_array is not None:
            height_px, width_px, _ = self.damage_array.shape
            crater_radius_px       = 240

            minimum_x = max(0, int(detonation_x) - crater_radius_px)
            maximum_x = min(width_px, int(detonation_x) + crater_radius_px)
            minimum_y = max(0, int(detonation_y) - crater_radius_px)
            maximum_y = min(height_px, int(detonation_y) + crater_radius_px)

            if maximum_x > minimum_x and maximum_y > minimum_y:
                grid_y, grid_x = numpy.ogrid[
                    minimum_y - int(detonation_y) : maximum_y - int(detonation_y),
                    minimum_x - int(detonation_x) : maximum_x - int(detonation_x)
                ]

                distance_squared = grid_x * grid_x + grid_y * grid_y
                radius_squared   = float(crater_radius_px * crater_radius_px)
                inside_blast     = distance_squared <= radius_squared

                damage_slice        = self.damage_array[minimum_y : maximum_y, minimum_x : maximum_x]
                normalized_distance = numpy.sqrt(distance_squared[inside_blast]) / float(crater_radius_px)

                burn_alpha = numpy.clip((1.0 - normalized_distance * 0.85) * 255.0, 0, 255).astype(numpy.uint8)

                damage_slice[inside_blast, 0] = numpy.clip(damage_slice[inside_blast, 0] * 0.5 + 2, 0, 255).astype(numpy.uint8)
                damage_slice[inside_blast, 1] = numpy.clip(damage_slice[inside_blast, 1] * 0.5 + 8, 0, 255).astype(numpy.uint8)
                damage_slice[inside_blast, 2] = numpy.clip(damage_slice[inside_blast, 2] * 0.5 + 3, 0, 255).astype(numpy.uint8)
                damage_slice[inside_blast, 3] = numpy.maximum(damage_slice[inside_blast, 3], burn_alpha)

                singularity_void                    = distance_squared <= (radius_squared * 0.28)
                damage_slice[singularity_void, 0:3] = 0
                damage_slice[singularity_void, 3]   = 255

                self.update_damage_texture_region(
                    minimum_x,
                    minimum_y,
                    maximum_x,
                    maximum_y
                )
                self.has_damage = True

        animator = WindowAnimator.animator

        if animator is not None:
            animator.trigger_glass_shatter(detonation_x, detonation_y)

        Player.ui_player.play_sound(".vault/NOK/Glass1")
        Player.ui_player.play_sound("Alerts/Errors/MegaCritical", volume = 1.0)
        Haptics.ui_haptics.shatter()

        self.recoil_offset_x = float(random.choice([-100.0, 100.0]))
        self.recoil_offset_y = 75.0
        self.gun_velocity_y += 18.0

    def process_gun_fall_physics(self, frame_ratio: float) -> None:
        gravity              = 1.03
        self.gun_velocity_y += gravity * frame_ratio

        self.gun_position_x += self.gun_velocity_x * frame_ratio
        self.gun_position_y += self.gun_velocity_y * frame_ratio

        self.gun_rotation_x += self.angular_velocity_x * frame_ratio
        self.gun_rotation_y += self.angular_velocity_y * frame_ratio
        self.gun_rotation_z += self.angular_velocity_z * frame_ratio

        floor_level_px = float(self.height()) - 85.0

        if self.gun_position_y >= floor_level_px:
            self.gun_position_y = floor_level_px

            if abs(self.gun_velocity_y) > 2.0:
                self.gun_velocity_y  = -self.gun_velocity_y * 0.40
                self.gun_velocity_x *= 0.60

                self.angular_velocity_x = -self.angular_velocity_x * float(random.uniform(0.3, 0.6))
                self.angular_velocity_y = -self.angular_velocity_y * float(random.uniform(0.3, 0.6))
                self.angular_velocity_z = -self.angular_velocity_z * float(random.uniform(0.3, 0.6))

                if not self.drop_played:
                    Player.ui_player.play_sound(".vault/NOK/GunDrop")
                    self.drop_played = True

                bounce_strength = max(0.2, min(0.85, abs(self.gun_velocity_y) / 18.0))
                Haptics.ui_haptics.thump(
                    frequency_hz = 95.0,
                    duration_ms  = 18.0,
                    strength     = bounce_strength
                )

            else:
                self.gun_velocity_y     = 0.0
                self.gun_velocity_x     = 0.0
                self.angular_velocity_x = 0.0
                self.angular_velocity_y = 0.0
                self.angular_velocity_z = 0.0
                self.gun_is_falling     = False
                self.gun_is_resting     = True

    def process_equipped_physics(self, frame_ratio: float) -> None:
        cursor_position  = self.mapFromGlobal(QCursor.pos())
        current_cursor_x = float(cursor_position.x())
        current_cursor_y = float(cursor_position.y())

        target_position_x = current_cursor_x + self.recoil_offset_x
        target_position_y = current_cursor_y + self.recoil_offset_y

        cursor_distance_x = target_position_x - self.gun_position_x
        cursor_distance_y = target_position_y - self.gun_position_y

        spring_linear_stiffness = 0.28 * frame_ratio
        linear_damping          = 0.76 ** frame_ratio

        self.gun_velocity_x = (self.gun_velocity_x + cursor_distance_x * spring_linear_stiffness) * linear_damping
        self.gun_velocity_y = (self.gun_velocity_y + cursor_distance_y * spring_linear_stiffness) * linear_damping

        self.gun_position_x += self.gun_velocity_x * frame_ratio
        self.gun_position_y += self.gun_velocity_y * frame_ratio

        recoil_damping_factor = 0.82 ** frame_ratio
        self.recoil_offset_x *= recoil_damping_factor
        self.recoil_offset_y *= recoil_damping_factor

        angular_damping          = 0.86 ** frame_ratio
        self.angular_velocity_x *= angular_damping
        self.angular_velocity_y *= angular_damping
        self.angular_velocity_z *= angular_damping

        self.gun_rotation_x += self.angular_velocity_x * frame_ratio
        self.gun_rotation_y += self.angular_velocity_y * frame_ratio
        self.gun_rotation_z += self.angular_velocity_z * frame_ratio

    # Weapon Actions

    def fire_portal_gun(self) -> None:
        self.muzzle_flash_handle.play_curve(
            keyframes                  = [(0.0, 1.0), (1.0, 0.0)],
            duration_ms                = 115,
            easing_function            = LoomEngine.Easing.ease_out_quad,
            multiply_duration_by_speed = False,
            snap_to_start              = True
        )

        Haptics.ui_haptics.portal_fire()

        rotation_matrix = QMatrix4x4()

        rotation_matrix.rotate(
            self.gun_rotation_z,
            0.0,
            0.0,
            1.0
        )
        rotation_matrix.rotate(
            self.gun_rotation_x,
            1.0,
            0.0,
            0.0
        )
        rotation_matrix.rotate(
            self.gun_rotation_y,
            0.0,
            1.0,
            0.0
        )

        forward_direction_3d = rotation_matrix.map(QVector3D(1.0, 0.0, 0.0))
        forward_direction_3d.normalize()

        barrel_offset_px = 65.0
        muzzle_offset    = rotation_matrix.map(QVector3D(barrel_offset_px, 0.0, 0.0))
        muzzle_x         = self.gun_position_x + muzzle_offset.x()
        muzzle_y         = self.gun_position_y + muzzle_offset.y()

        forward_direction_2d_x = forward_direction_3d.x()
        forward_direction_2d_y = forward_direction_3d.y()
        forward_length_2d      = math.hypot(forward_direction_2d_x, forward_direction_2d_y)

        if forward_length_2d > 0.001:
            normalized_recoil_direction_x = forward_direction_2d_x / forward_length_2d
            normalized_recoil_direction_y = forward_direction_2d_y / forward_length_2d

        else:
            normalized_recoil_direction_x = 1.0
            normalized_recoil_direction_y = 0.0

        recoil_kick_distance  = 45.0
        self.recoil_offset_x -= normalized_recoil_direction_x * recoil_kick_distance
        self.recoil_offset_y -= normalized_recoil_direction_y * recoil_kick_distance

        self.gun_position_x  -= normalized_recoil_direction_x * 20.0
        self.gun_position_y  -= normalized_recoil_direction_y * 20.0

        if forward_direction_3d.z() > 0.28:
            self.projectile_hits_glass = True
            impact_x                   = muzzle_x + forward_direction_3d.x() * 100.0
            impact_y                   = muzzle_y + forward_direction_3d.y() * 100.0

        elif forward_direction_3d.z() < -0.22:
            self.projectile_hits_glass = False
            depth_distance             = 240.0
            impact_x                   = muzzle_x + forward_direction_3d.x() * depth_distance
            impact_y                   = muzzle_y + forward_direction_3d.y() * depth_distance
            impact_x                   = max(70.0, min(float(self.width()) - 70.0, impact_x))
            impact_y                   = max(70.0, min(float(self.height()) - 70.0, impact_y))

        else:
            self.projectile_hits_glass = False
            impact_x, impact_y         = self.raycast_window_bounds(
                muzzle_x,
                muzzle_y,
                forward_direction_3d.x(),
                forward_direction_3d.y()
            )

        self.projectile_active   = True
        self.projectile_start    = QPointF(muzzle_x, muzzle_y)
        self.projectile_end      = QPointF(impact_x, impact_y)
        self.projectile_progress = 0.0

        self.projectile_progress_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 75,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            finished                   = self.finish_projectile_flight
        )

    def find_colliding_portal(
            self,
            target_x: float,
            target_y: float
        ) -> PortalInstance | None:

        for portal in self.portals:
            distance         = math.hypot(target_x - portal.position.x(), target_y - portal.position.y())
            threshold_radius = 210.0 * max(0.2, portal.scale)

            if distance <= threshold_radius:
                return portal

        return None

    def trigger_portal_merger(
            self,
            primary_portal: PortalInstance,
            impact_point_x: float,
            impact_point_y: float
        ) -> None:

        self.merger_in_progress     = True
        self.merger_progress        = 0.0
        self.merger_primary_portal  = primary_portal
        self.merger_start_position  = QVector3D(primary_portal.position)
        self.merger_impact_position = QVector3D(impact_point_x, impact_point_y, 0.0)

        self.merger_center_x        = (primary_portal.position.x() + impact_point_x) * 0.5
        self.merger_center_y        = (primary_portal.position.y() + impact_point_y) * 0.5

        primary_portal.scale_handle.stop()
        primary_portal.suction_handle.stop()
        primary_portal.spin_speed_handle.stop()

        primary_portal.mode          = 1
        primary_portal.suction_power = 1.4

        self.merger_progress_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 600,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            finished                   = self.detonate_portal_collision
        )

        Player.ui_player.play_sound("Alerts/Errors/MegaCritical", volume = 0.7)
        Haptics.ui_haptics.portal(
            duration_ms = 600.0,
            strength    = 0.95
        )

    def on_projectile_impact(self) -> None:
        impact_x = self.projectile_end.x()
        impact_y = self.projectile_end.y()

        if self.projectile_hits_glass:
            animator = WindowAnimator.animator

            if animator is not None:
                animator.trigger_glass_shatter(impact_x, impact_y)

            return

        colliding_portal = self.find_colliding_portal(impact_x, impact_y)

        if colliding_portal is not None:
            self.trigger_portal_merger(colliding_portal, impact_x, impact_y)
            return

        self.open_portal_at(impact_x, impact_y)

    def open_portal_at(
            self,
            position_x: float,
            position_y: float
        ) -> None:

        width_px  = float(self.width())
        height_px = float(self.height())

        distance_left   = position_x
        distance_right  = width_px - position_x
        distance_top    = position_y
        distance_bottom = height_px - position_y

        minimum_distance = min(
            distance_left,
            distance_right,
            distance_top,
            distance_bottom
        )

        normal = QVector3D(0.0, 0.0, 1.0)

        if minimum_distance < 180.0:
            if minimum_distance == distance_left:
                normal = QVector3D(0.85, 0.0, 0.45)

            elif minimum_distance == distance_right:
                normal = QVector3D(-0.85, 0.0, 0.45)

            elif minimum_distance == distance_top:
                normal = QVector3D(0.0, 0.85, 0.45)

            else:
                normal = QVector3D(0.0, -0.85, 0.45)

        normal.normalize()

        if len(self.portals) >= 2:
            displaced_portal = self.portals.pop(0)

            if self.closing_portal is not None:
                self.closing_portal.cleanup()

            self.closing_portal = displaced_portal
            displaced_portal.start_close(self.finish_closing_portal)

        new_portal = PortalInstance(
            position    = QVector3D(position_x, position_y, 0.0),
            normal      = normal,
            time_offset = float(random.uniform(0.0, 50.0))
        )

        new_portal.start_open()

        self.portals.append(new_portal)

        if self.clean_scene_array is None:
            self.capture_underlying_scene()

        Player.ui_player.play_sound(".vault/NOK/Portal", tone_spread = 0.2)

    # Collision Raycasting

    def raycast_window_bounds(
            self,
            origin_x:    float,
            origin_y:    float,
            direction_x: float,
            direction_y: float
        ) -> tuple[float, float]:

        width_px  = float(self.width())
        height_px = float(self.height())

        length = math.hypot(direction_x, direction_y)

        if length <= 0.001:
            return origin_x + 100.0, origin_y

        normalized_direction_x = direction_x / length
        normalized_direction_y = direction_y / length

        intersections = []

        if normalized_direction_x > 0.001:
            intersections.append((width_px - origin_x) / normalized_direction_x)

        elif normalized_direction_x < -0.001:
            intersections.append(-origin_x / normalized_direction_x)

        if normalized_direction_y > 0.001:
            intersections.append((height_px - origin_y) / normalized_direction_y)

        elif normalized_direction_y < -0.001:
            intersections.append(-origin_y / normalized_direction_y)

        positive_intersections = [intersection for intersection in intersections if intersection > 0.0]

        if not positive_intersections:
            return origin_x + normalized_direction_x * 200.0, origin_y + normalized_direction_y * 200.0

        minimum_intersection_distance = min(positive_intersections)

        return origin_x + normalized_direction_x * minimum_intersection_distance, origin_y + normalized_direction_y * minimum_intersection_distance

    # OpenGL Painting

    def paintGL(self) -> None:
        pixel_ratio = self.devicePixelRatio()
        viewport_w  = max(1, int(self.width() * pixel_ratio))
        viewport_h  = max(1, int(self.height() * pixel_ratio))

        GL.glViewport(
            0,
            0,
            viewport_w,
            viewport_h
        )
        GL.glClearColor(
            0.0,
            0.0,
            0.0,
            0.0
        )
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)

        width_px  = float(self.width())
        height_px = float(self.height())

        if width_px <= 0.0 or height_px <= 0.0:
            return

        projection = QMatrix4x4()
        projection.ortho(
            0.0,
            width_px,
            height_px,
            0.0,
            -1000.0,
            1000.0
        )

        if self.has_damage and self.damage_texture_id is not None:
            GL.glDisable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFuncSeparate(
                GL.GL_SRC_ALPHA,
                GL.GL_ONE_MINUS_SRC_ALPHA,
                GL.GL_ONE,
                GL.GL_ONE_MINUS_SRC_ALPHA
            )
            
            self.render_damage_layer(projection)

        if self.portals or self.closing_portal is not None:
            GL.glDisable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFuncSeparate(
                GL.GL_SRC_ALPHA,
                GL.GL_ONE_MINUS_SRC_ALPHA,
                GL.GL_ONE,
                GL.GL_ONE_MINUS_SRC_ALPHA
            )

            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.scene_texture_id)

            if self.closing_portal is not None and self.closing_portal.scale > 0.0001:
                self.render_portal(projection, self.closing_portal, self.closing_portal)

            for index, portal in enumerate(self.portals):
                if portal.scale > 0.0001:
                    target_portal = self.portals[1 - index] if len(self.portals) > 1 else portal
                    self.render_portal(projection, portal, target_portal)

        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthFunc(GL.GL_LEQUAL)
        self.render_portal_gun(projection)

        if self.projectile_active or self.muzzle_flash_alpha > 0.0:
            GL.glDisable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE)
            
            self.render_projectile_beam(projection)

    def render_damage_layer(self, projection_matrix: QMatrix4x4) -> None:
        if self.damage_shader is None or self.quad_vertex_array_object is None:
            return

        GL.glUseProgram(self.damage_shader)

        width_px  = float(self.width())
        height_px = float(self.height())

        model_matrix = QMatrix4x4()
        model_matrix.translate(width_px * 0.5, height_px * 0.5, 0.0)
        model_matrix.scale(width_px * 0.5, height_px * 0.5, 1.0)

        model_view_projection_matrix = projection_matrix * model_matrix

        GL.glUniformMatrix4fv(
            GL.glGetUniformLocation(self.damage_shader, "u_mvp"),
            1,
            GL.GL_FALSE,
            model_view_projection_matrix.data()
        )

        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.damage_texture_id)
        GL.glUniform1i(GL.glGetUniformLocation(self.damage_shader, "u_damage_tex"), 0)

        GL.glBindVertexArray(self.quad_vertex_array_object)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 6)
        GL.glBindVertexArray(0)

    def render_portal(
            self,
            projection_matrix: QMatrix4x4,
            portal:            PortalInstance,
            target_portal:     PortalInstance
        ) -> None:

        GL.glUseProgram(self.portal_shader)

        model_matrix = QMatrix4x4()
        model_matrix.translate(portal.position)

        base_normal   = QVector3D(0.0, 0.0, 1.0)
        rotation_axis = QVector3D.crossProduct(base_normal, portal.normal)
        dot_product   = QVector3D.dotProduct(base_normal, portal.normal)

        if rotation_axis.length() > 0.001:
            angle_degrees = math.degrees(math.acos(max(-1.0, min(1.0, dot_product))))
            model_matrix.rotate(angle_degrees, rotation_axis)

        portal_radius_px = 250.0 * portal.scale
        model_matrix.scale(portal_radius_px, portal_radius_px, 1.0)

        model_view_projection_matrix = projection_matrix * model_matrix

        width_px  = float(self.width())
        height_px = float(self.height())

        portal_norm_x = portal.position.x() / max(1.0, width_px)
        portal_norm_y = portal.position.y() / max(1.0, height_px)

        target_norm_x = target_portal.position.x() / max(1.0, width_px)
        target_norm_y = target_portal.position.y() / max(1.0, height_px)

        GL.glUniformMatrix4fv(
            GL.glGetUniformLocation(self.portal_shader, "u_mvp"),
            1,
            GL.GL_FALSE,
            model_view_projection_matrix.data()
        )
        
        GL.glUniform1f(GL.glGetUniformLocation(self.portal_shader, "u_portal_phase"), portal.spin_phase)
        GL.glUniform1f(GL.glGetUniformLocation(self.portal_shader, "u_alpha"), portal.alpha * portal.scale)
        GL.glUniform1i(GL.glGetUniformLocation(self.portal_shader, "u_portal_mode"), portal.mode)

        GL.glUniform2f(GL.glGetUniformLocation(self.portal_shader, "u_screen_size"), width_px, height_px)
        GL.glUniform2f(GL.glGetUniformLocation(self.portal_shader, "u_portal_screen_pos"), portal_norm_x, portal_norm_y)
        GL.glUniform2f(GL.glGetUniformLocation(self.portal_shader, "u_target_screen_pos"), target_norm_x, target_norm_y)
        GL.glUniform1f(GL.glGetUniformLocation(self.portal_shader, "u_portal_radius_px"), portal_radius_px)

        GL.glUniform1f(GL.glGetUniformLocation(self.portal_shader, "u_suction_power"), portal.suction_power)
        GL.glUniform1f(GL.glGetUniformLocation(self.portal_shader, "u_spin_speed"), portal.spin_speed)
        GL.glUniform1f(GL.glGetUniformLocation(self.portal_shader, "u_close_progress"), portal.closing_progress)
        GL.glUniform1f(GL.glGetUniformLocation(self.portal_shader, "u_instability"), portal.instability)

        GL.glUniform1i(GL.glGetUniformLocation(self.portal_shader, "u_scene_tex"), 0)

        GL.glBindVertexArray(self.quad_vertex_array_object)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 6)
        GL.glBindVertexArray(0)

    def render_portal_gun(self, projection_matrix: QMatrix4x4) -> None:
        if self.gun_mesh_vertex_array_object is None or self.gun_vertex_count == 0:
            return

        GL.glUseProgram(self.gun_shader)

        model_matrix = QMatrix4x4()
        model_matrix.translate(self.gun_position_x, self.gun_position_y, 0.0)

        model_matrix.rotate(
            self.gun_rotation_z,
            0.0,
            0.0,
            1.0
        )
        model_matrix.rotate(
            self.gun_rotation_x,
            1.0,
            0.0,
            0.0
        )
        model_matrix.rotate(
            self.gun_rotation_y,
            0.0,
            1.0,
            0.0
        )

        gun_scale = 130.0
        model_matrix.scale(gun_scale, gun_scale, gun_scale)

        model_view_projection_matrix = projection_matrix * model_matrix

        GL.glUniformMatrix4fv(
            GL.glGetUniformLocation(self.gun_shader, "u_mvp"),
            1,
            GL.GL_FALSE,
            model_view_projection_matrix.data()
        )
        GL.glUniformMatrix4fv(
            GL.glGetUniformLocation(self.gun_shader, "u_model"),
            1,
            GL.GL_FALSE,
            model_matrix.data()
        )

        GL.glUniform3f(
            GL.glGetUniformLocation(self.gun_shader, "u_light_pos"),
            self.gun_position_x - 60.0,
            self.gun_position_y - 200.0,
            300.0
        )
        GL.glUniform3f(
            GL.glGetUniformLocation(self.gun_shader, "u_view_pos"),
            self.gun_position_x,
            self.gun_position_y,
            500.0
        )
        GL.glUniform1f(GL.glGetUniformLocation(self.gun_shader, "u_bulb_glow"), self.bulb_glow_pulse)
        GL.glUniform1f(GL.glGetUniformLocation(self.gun_shader, "u_alpha"), 1.0)

        GL.glBindVertexArray(self.gun_mesh_vertex_array_object)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, self.gun_vertex_count)
        GL.glBindVertexArray(0)

    def render_projectile_beam(self, projection_matrix: QMatrix4x4) -> None:
        if not self.projectile_active:
            return

        GL.glUseProgram(self.beam_shader)

        start_x = self.projectile_start.x()
        start_y = self.projectile_start.y()
        end_x   = self.projectile_end.x()
        end_y   = self.projectile_end.y()

        current_head_x = start_x + (end_x - start_x) * min(1.0, self.projectile_progress * 1.5)
        current_head_y = start_y + (end_y - start_y) * min(1.0, self.projectile_progress * 1.5)

        current_tail_x = start_x + (end_x - start_x) * max(0.0, self.projectile_progress * 1.5 - 0.45)
        current_tail_y = start_y + (end_y - start_y) * max(0.0, self.projectile_progress * 1.5 - 0.45)

        delta_x = current_head_x - current_tail_x
        delta_y = current_head_y - current_tail_y
        length  = math.hypot(delta_x, delta_y)

        if length <= 0.001:
            return

        beam_thickness = 4.0

        normal_x = (-delta_y / length) * beam_thickness
        normal_y =  (delta_x / length) * beam_thickness

        beam_vertices = numpy.array([
            current_tail_x + normal_x, current_tail_y + normal_y, 0.0,
            current_head_x + normal_x, current_head_y + normal_y, 0.0,
            current_head_x - normal_x, current_head_y - normal_y, 0.0,

            current_tail_x + normal_x, current_tail_y + normal_y, 0.0,
            current_head_x - normal_x, current_head_y - normal_y, 0.0,
            current_tail_x - normal_x, current_tail_y - normal_y, 0.0
        ], dtype = numpy.float32)

        GL.glBindVertexArray(self.beam_vertex_array_object)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.beam_vertex_buffer_object)
        GL.glBufferSubData(
            GL.GL_ARRAY_BUFFER,
            0,
            beam_vertices.nbytes,
            beam_vertices
        )

        model_view_projection_uniform_location = GL.glGetUniformLocation(self.beam_shader, "u_mvp")
        color_uniform_location                 = GL.glGetUniformLocation(self.beam_shader, "u_beam_color")

        GL.glUniformMatrix4fv(
            model_view_projection_uniform_location,
            1,
            GL.GL_FALSE,
            projection_matrix.data()
        )
        GL.glUniform4f(
            color_uniform_location,
            0.35,
            1.0,
            0.22,
            0.95
        )

        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 6)
        GL.glBindVertexArray(0)

    # Input Handling

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.gun_is_equipped:
            super().wheelEvent(event)
            return

        delta = event.angleDelta().y()

        if delta == 0:
            delta = event.angleDelta().x()

        if delta == 0:
            return

        steps     = delta / 120.0
        modifiers = event.modifiers()

        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            self.angular_velocity_x += steps * 6.5

        elif modifiers & Qt.KeyboardModifier.ControlModifier:
            self.angular_velocity_y += steps * 7.0

        else:
            self.angular_velocity_z += steps * 9.0

        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            click_point     = event.position()
            distance_to_gun = math.hypot(click_point.x() - self.gun_position_x, click_point.y() - self.gun_position_y)

            if distance_to_gun < 180.0 or self.gun_is_resting:
                self.gun_is_equipped = True
                self.setProperty("disable_custom_cursor", True)
                self.gun_is_resting  = False
                self.gun_is_falling  = False

                Player.ui_player.play_sound("Alerts/Clicks/Toggle1", speed = 1.3)
                Haptics.ui_haptics.heavy_click(strength = 0.72)
                
                event.accept()
                
                return

        if event.button() == Qt.MouseButton.LeftButton and self.gun_is_equipped:
            self.fire_portal_gun()
            event.accept()
            
            return

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton and self.gun_is_equipped:
            self.gun_is_equipped    = False
            self.setProperty("disable_custom_cursor", False)
            self.gun_is_falling     = True
            self.gun_velocity_x     = 0.0
            self.gun_velocity_y     = 1.0
            self.angular_velocity_z = self.angular_velocity_z * 0.5
            event.accept()
            
            return

        super().mouseReleaseEvent(event)

    # Window Events

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        if self.is_capturing_scene:
            return

        pixel_ratio = self.devicePixelRatio()
        GL.glViewport(
            0,
            0,
            int(self.width() * pixel_ratio),
            int(self.height() * pixel_ratio)
        )
        self.capture_underlying_scene()