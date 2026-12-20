from __future__ import annotations

import time
import numpy
import random

from OpenGL    import GL
from OpenGL.GL import shaders

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QObject,
    pyqtSignal
)

from PyQt6.QtGui import (
    QColor,
    QImage,
    QPixmap,
    QPainter,
    QVector4D,
    QMatrix4x4,
    QFontMetrics,
    QSurfaceFormat
)

from PyQt6.QtWidgets import (
    QWidget,
    QMainWindow
)

from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from System.Common import (
    Utils,
    Constants
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface           import Timing
from System.Interface.Animation import LoomEngine

# Visual Presentation Layer

class WindowAnimationOverlay(QOpenGLWidget):
    def __init__(
            self,
            animator: WindowAnimator,
            parent:   QWidget
        ) -> None:

        super().__init__(parent)

        self.animator       = animator
        self.shader_program = None
        self.quad_vao       = None
        self.quad_vbo       = None
        self.scene_texture  = None

        self.setup_surface_format()
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop,          True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground,        True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.hide()

    def setup_surface_format(self) -> None:
        surface_format = QSurfaceFormat()
        surface_format.setVersion(4, 1)
        surface_format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        surface_format.setDepthBufferSize(24)
        surface_format.setAlphaBufferSize(8)
        surface_format.setSwapBehavior(QSurfaceFormat.SwapBehavior.DoubleBuffer)
        self.setFormat(surface_format)

    def initializeGL(self) -> None:
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glClearColor(
            0.0,
            0.0,
            0.0,
            0.0
        )

        vertex_shader       = shaders.compileShader(Constants.SHATTER_VERTEX_SHADER, GL.GL_VERTEX_SHADER)
        fragment_shader     = shaders.compileShader(Constants.SHATTER_FRAGMENT_SHADER, GL.GL_FRAGMENT_SHADER)
        self.shader_program = shaders.compileProgram(vertex_shader, fragment_shader)

        quad_vertices = numpy.array([
            0.0, 0.0, 0.0, 0.0, 0.0,
            1.0, 0.0, 0.0, 1.0, 0.0,
            1.0, 1.0, 0.0, 1.0, 1.0,
            0.0, 0.0, 0.0, 0.0, 0.0,
            1.0, 1.0, 0.0, 1.0, 1.0,
            0.0, 1.0, 0.0, 0.0, 1.0
        ], dtype = numpy.float32)

        self.quad_vao = GL.glGenVertexArrays(1)
        self.quad_vbo = GL.glGenBuffers(1)

        GL.glBindVertexArray(self.quad_vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.quad_vbo)
        GL.glBufferData(
            GL.GL_ARRAY_BUFFER,
            quad_vertices.nbytes,
            quad_vertices,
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

        self.scene_texture = GL.glGenTextures(1)

        GL.glBindTexture(GL.GL_TEXTURE_2D, self.scene_texture)

        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

    def upload_scene_texture(self, pixmap: QPixmap) -> None:
        if pixmap is None or pixmap.isNull():
            return
    
        self.makeCurrent()
    
        if not self.scene_texture:
            self.scene_texture = GL.glGenTextures(1)
    
        GL.glBindTexture(GL.GL_TEXTURE_2D, self.scene_texture)

        image  = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        width  = image.width()
        height = image.height()

        pointer = image.bits()
        pointer.setsize(image.sizeInBytes())
        image_bytes = bytes(pointer)

        GL.glBindTexture(GL.GL_TEXTURE_2D, self.scene_texture)

        GL.glTexImage2D(
            GL.GL_TEXTURE_2D, 0, GL.GL_RGBA,
            width, height, 0,
            GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, image_bytes
        )

        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

        self.doneCurrent()

    def paintGL(self) -> None:
        pixel_ratio     = self.devicePixelRatio()
        viewport_width  = max(1, int(self.width() * pixel_ratio))
        viewport_height = max(1, int(self.height() * pixel_ratio))

        GL.glViewport(
            0,
            0,
            viewport_width,
            viewport_height
        )
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glClearColor(
            0.0,
            0.0,
            0.0,
            0.0
        )
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)

        if self.shader_program is not None:
            GL.glUseProgram(self.shader_program)

            width_pixels  = float(self.width())
            height_pixels = float(self.height())

            orthographic_matrix = QMatrix4x4()
            orthographic_matrix.ortho(
                0.0,
                1.0,
                1.0,
                0.0,
                -1000.0,
                1000.0
            )

            projection_matrix     = self.animator.calculate_projection_transform_matrix()
            model_view_projection = orthographic_matrix * projection_matrix

            GL.glUniformMatrix4fv(
                GL.glGetUniformLocation(self.shader_program, "u_mvp"),
                1,
                GL.GL_FALSE,
                model_view_projection.data()
            )
            GL.glUniform2f(GL.glGetUniformLocation(self.shader_program, "u_resolution"), width_pixels, height_pixels)
            GL.glUniform1f(GL.glGetUniformLocation(self.shader_program, "u_time"), float(time.time() % 1000.0))
            GL.glUniform1i(GL.glGetUniformLocation(self.shader_program, "u_shatter_active"), 1 if self.animator.glass_shatter_active else 0)

            GL.glUniform2f(GL.glGetUniformLocation(self.shader_program, "u_impact_pos"), self.animator.impact_point_x, self.animator.impact_point_y)
            GL.glUniform1f(GL.glGetUniformLocation(self.shader_program, "u_impact_count"), float(self.animator.impact_count))
            GL.glUniform1f(GL.glGetUniformLocation(self.shader_program, "u_concussion_flash"), self.animator.concussion_flash)
            GL.glUniform1f(GL.glGetUniformLocation(self.shader_program, "u_impact_seed"), self.animator.impact_seed)

            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.scene_texture)
            GL.glUniform1i(GL.glGetUniformLocation(self.shader_program, "u_scene_tex"), 0)

            GL.glBindVertexArray(self.quad_vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, 6)
            GL.glBindVertexArray(0)

        if self.animator.current_text:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

            painter.save()
            painter.translate(self.width() / 2.0, self.height() / 2.0)
            painter.rotate(self.animator.current_text_rotation)

            font = Utils.NType(int(self.animator.current_text_size))
            painter.setFont(font)
            painter.setPen(QColor(255, 255, 255))

            font_metrics = QFontMetrics(font)
            text_width   = font_metrics.horizontalAdvance(self.animator.current_text)
            text_height  = font_metrics.height()

            painter.drawText(int(-text_width / 2.0), int(text_height / 4.0), self.animator.current_text)
            painter.restore()
            painter.end()

# Window Animator

class WindowAnimator(QObject):
    transformed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()

        self.target_window              = None
        self.target_content_widget      = None
        self.overlay                    = None
        self.captured_pixmap            = None
        self.static_frame_pixmap        = None
        self.is_visual_animating        = False
        self.focal_length               = 1100.0

        self.glass_shatter_active       = False
        self.concussion_flash           = 0.0
        self.impact_count               = 0
        self.impact_point_x             = 0.0
        self.impact_point_y             = 0.0
        self.impact_seed                = 42.0

        self.current_text               = ""
        self.current_text_rotation      = 0.0
        self.current_text_size          = 14.0

        self.collapse_duration_ms       = 5000.0
        self.collapse_start_time_sec    = 0.0
        self.collapse_finished_callback = None
        self.collapse_timer             = None

    def attach(self, window: QMainWindow) -> None:
        self.target_window         = window
        self.target_content_widget = window.centralWidget()
        self.setParent(window)

        self.overlay = WindowAnimationOverlay(self, self.target_window)

        self.setup_animation_handles()
        self.setup_idle_watchdog()

        self.target_window.installEventFilter(self)

    # Setup

    def setup_animation_handles(self) -> None:
        self.concussion_flash_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "concussion_flash",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_concussion_flash_changed
        )

        self.rotation_x_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "window_rotation_x",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.handle_visual_property_changed
        )

        self.rotation_y_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "window_rotation_y",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.handle_visual_property_changed
        )

        self.rotation_z_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "window_rotation_z",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.handle_visual_property_changed
        )

        self.scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "window_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.MULTIPLY,
            on_change  = self.handle_visual_property_changed
        )

        self.offset_x_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "window_offset_x",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.handle_visual_property_changed
        )

        self.offset_y_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "window_offset_y",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.handle_visual_property_changed
        )

        self.collapse_timer = Timing.Timer(
            interval    = 45,
            callback    = self.process_corrupt_collapse_step,
            single_shot = False,
            parent      = self
        )

    def setup_idle_watchdog(self) -> None:
        self.idle_watchdog_timer = Timing.Timer(
            interval    = 80,
            callback    = self.evaluate_animation_idle_state,
            single_shot = True,
            parent      = self
        )

    # Event Filtering

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if event.type() == QEvent.Type.Resize:
            self.overlay.setGeometry(self.target_window.rect())

        return super().eventFilter(watched, event)

    # Matrix Projection

    def calculate_projection_transform_matrix(self) -> QMatrix4x4:
        scale_ratio = max(0.60, min(1.35, float(self.scale_handle.value)))

        rotation_x  = max(-35.0, min(35.0, float(self.rotation_x_handle.value)))
        rotation_y  = max(-35.0, min(35.0, float(self.rotation_y_handle.value)))
        rotation_z  = max(-30.0, min(30.0, float(self.rotation_z_handle.value)))

        matrix = QMatrix4x4()

        matrix.translate(0.5, 0.5, 0.0)
        matrix.setRow(3, QVector4D(
            0.0,
            0.0,
            -1.0 / self.focal_length,
            1.0
        ))

        matrix.rotate(
            rotation_x,
            1.0,
            0.0,
            0.0
        )
        matrix.rotate(
            rotation_y,
            0.0,
            1.0,
            0.0
        )
        matrix.rotate(
            rotation_z,
            0.0,
            0.0,
            1.0
        )

        matrix.scale(scale_ratio, scale_ratio, 1.0)
        matrix.translate(-0.5, -0.5, 0.0)

        return matrix

    # Presentation Management

    def capture_content_buffer(self) -> None:
        if self.target_content_widget is None:
            self.target_content_widget = self.target_window.centralWidget()

        if self.target_content_widget is None:
            return

        self.static_frame_pixmap = self.target_content_widget.grab()
        self.captured_pixmap     = QPixmap(self.static_frame_pixmap)

        self.overlay.upload_scene_texture(self.captured_pixmap)

    def activate_visual_transformation(self) -> None:
        if self.is_visual_animating:
            return

        self.capture_content_buffer()

        if self.target_content_widget is not None:
            self.target_content_widget.setVisible(False)

        self.overlay.setGeometry(self.target_window.rect())
        self.overlay.show()
        self.overlay.raise_()

        LoomEngine.ui_engine.acquire()

        self.is_visual_animating = True

    def finish_visual_transformation(self) -> None:
        if not self.is_visual_animating:
            return

        if self.glass_shatter_active:
            return

        if self.collapse_timer is not None and self.collapse_timer.isActive():
            return

        self.is_visual_animating = False

        self.overlay.hide()

        if self.target_content_widget is not None:
            self.target_content_widget.setVisible(True)

        self.captured_pixmap       = None
        self.static_frame_pixmap   = None
        self.current_text          = ""
        self.current_text_rotation = 0.0
        self.current_text_size     = 14.0

        LoomEngine.ui_engine.release()

    def is_transform_busy(self) -> bool:
        return (
            abs(self.rotation_x_handle.value) > 0.05       or
            abs(self.rotation_y_handle.value) > 0.05       or
            abs(self.rotation_z_handle.value) > 0.05       or
            abs(self.scale_handle.value - 1.0) > 0.005     or
            abs(self.offset_x_handle.value) > 0.5          or
            abs(self.offset_y_handle.value) > 0.5          or
            self.glass_shatter_active                      or
            (self.collapse_timer is not None and self.collapse_timer.isActive())
        )

    def evaluate_animation_idle_state(self) -> None:
        if not self.is_visual_animating:
            return

        if self.is_transform_busy():
            self.idle_watchdog_timer.start(80)

            return

        self.finish_visual_transformation()

    # Callbacks

    def handle_visual_property_changed(self, value: float) -> None:
        if self.is_transform_busy():
            if not self.is_visual_animating:
                self.activate_visual_transformation()

            self.overlay.update()
            self.idle_watchdog_timer.start(80)

        elif self.is_visual_animating:
            if not self.idle_watchdog_timer.isActive():
                self.idle_watchdog_timer.start(80)

        self.transformed.emit()

    def on_concussion_flash_changed(self, value: float) -> None:
        self.concussion_flash = float(value)
        self.overlay.update()

    def reset(self, duration_ms: int = 250) -> None:
        self.rotation_x_handle.set_target(0.0, duration_ms, LoomEngine.Easing.ease_out_cubic)
        self.rotation_y_handle.set_target(0.0, duration_ms, LoomEngine.Easing.ease_out_cubic)
        self.rotation_z_handle.set_target(0.0, duration_ms, LoomEngine.Easing.ease_out_cubic)

        self.scale_handle.set_target(1.0, duration_ms, LoomEngine.Easing.ease_out_cubic)

        self.offset_x_handle.set_target(0.0, duration_ms, LoomEngine.Easing.ease_out_cubic)
        self.offset_y_handle.set_target(0.0, duration_ms, LoomEngine.Easing.ease_out_cubic)

        self.idle_watchdog_timer.start(duration_ms + 40)

    # Glass Shatter

    def trigger_glass_shatter(
            self,
            impact_point_x: float,
            impact_point_y: float
        ) -> None:

        if not self.is_visual_animating:
            self.activate_visual_transformation()

        self.glass_shatter_active = True
        self.impact_count        += 1
        self.concussion_flash     = 1.0
        self.impact_point_x       = impact_point_x
        self.impact_point_y       = impact_point_y
        self.impact_seed          = float(random.uniform(1.0, 999.0))

        Player.ui_player.play_sound(f".vault/NOK/Glass{random.randint(1, 3)}")
        Player.ui_player.play_sound("Alerts/Errors/MegaCritical", volume = 0.4)

        Haptics.ui_haptics.shatter()

        self.scale_handle.play_curve(
            keyframes       = [(0.0, 1.0), (0.07, 1.12), (1.0, 1.0)],
            duration_ms     = 380,
            easing_function = LoomEngine.Easing.bouncy
        )

        jitter_angle = float(random.choice([-14.0, 14.0]))
        
        self.rotation_z_handle.play_curve(
            keyframes       = [(0.0, jitter_angle), (1.0, 0.0)],
            duration_ms     = 600,
            easing_function = LoomEngine.Easing.very_bouncy
        )

        self.offset_y_handle.play_curve(
            keyframes       = [(0.0, 22.0), (1.0, 0.0)],
            duration_ms     = 360,
            easing_function = LoomEngine.Easing.bouncy
        )

        self.concussion_flash_handle.play_curve(
            keyframes                  = [(0.0, 1.0), (1.0, 0.0)],
            duration_ms                = 240,
            easing_function            = LoomEngine.Easing.ease_out_quad,
            multiply_duration_by_speed = False,
            snap_to_start              = True
        )

        self.overlay.update()

    # Text Presentation

    def display_text(
            self,
            text:            str,
            text_rotation:   float,
            text_size:       float,
            trigger_shatter: bool = False
        ) -> None:

        if not self.is_visual_animating:
            self.activate_visual_transformation()

        self.current_text          = text
        self.current_text_rotation = text_rotation
        self.current_text_size     = text_size

        self.overlay.update()

        if trigger_shatter:
            self.trigger_glass_shatter(
                impact_point_x = float(self.overlay.width() / 2.0),
                impact_point_y = float(self.overlay.height() / 2.0)
            )

    # Corrupt Glitch Collapse

    def start_corrupt_collapse(
            self,
            duration_ms: int    = 5000,
            on_finished: object = None
        ) -> None:

        if self.captured_pixmap is None:
            self.activate_visual_transformation()

        self.collapse_duration_ms       = float(duration_ms)
        self.collapse_start_time_sec    = time.perf_counter()
        self.collapse_finished_callback = on_finished

        if self.collapse_timer is None:
            self.collapse_timer = Timing.Timer(
                interval    = 45,
                callback    = self.process_corrupt_collapse_step,
                single_shot = False,
                parent      = self
            )

        self.collapse_timer.start()

    def process_corrupt_collapse_step(self) -> None:
        if self.captured_pixmap is None or self.captured_pixmap.isNull():
            self.stop_corrupt_collapse()
            return

        elapsed_time_ms = (time.perf_counter() - self.collapse_start_time_sec) * 1000.0
        progress_ratio  = max(0.0, min(1.0, elapsed_time_ms / self.collapse_duration_ms))
        eased_progress  = progress_ratio ** 1.7

        current_chunk_size = max(2, int(round(20.0 - (18.0 * eased_progress))))
        next_interval_ms   = max(12, int(round(45.0 - (33.0 * eased_progress))))

        if self.collapse_timer is not None:
            self.collapse_timer.setInterval(next_interval_ms)

        pixmap_width   = self.captured_pixmap.width()
        pixmap_height  = self.captured_pixmap.height()
        max_bound_x    = max(0, pixmap_width - current_chunk_size)
        max_bound_y    = max(0, pixmap_height - current_chunk_size)

        slices_per_tick = int(25 + (650 * eased_progress))
        darkness_alpha  = int(round(255.0 * eased_progress))
        darkness_ratio  = darkness_alpha / 255.0

        painter = QPainter(self.captured_pixmap)

        for _ in range(slices_per_tick):
            source_x = random.randint(0, max_bound_x)
            source_y = random.randint(0, max_bound_y)

            target_x = random.randint(0, max_bound_x)
            target_y = random.randint(0, max_bound_y)

            painter.drawPixmap(
                target_x,
                target_y,
                self.captured_pixmap,
                source_x,
                source_y,
                current_chunk_size,
                current_chunk_size
            )

            if darkness_alpha > 0:
                painter.fillRect(
                    target_x,
                    target_y,
                    current_chunk_size,
                    current_chunk_size,
                    QColor(
                        0,
                        0,
                        0,
                        darkness_alpha
                    )
                )

                if random.random() < darkness_ratio:
                    painter.fillRect(
                        target_x,
                        target_y,
                        current_chunk_size,
                        current_chunk_size,
                        QColor(
                            0,
                            0,
                            0,
                            255
                        )
                    )

        if darkness_alpha > 0:
            dot_spacing = 18
            dot_radius  = max(1, int(round((dot_spacing * 0.85) * eased_progress)))

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(
                0,
                0,
                0,
                darkness_alpha
            ))

            for dot_y in range(-dot_spacing // 2, pixmap_height + dot_spacing // 2, dot_spacing):
                for dot_x in range(-dot_spacing // 2, pixmap_width + dot_spacing // 2, dot_spacing):
                    painter.drawEllipse(
                        dot_x - dot_radius,
                        dot_y - dot_radius,
                        dot_radius * 2,
                        dot_radius * 2
                    )

        if progress_ratio >= 1.0:
            painter.fillRect(self.captured_pixmap.rect(), QColor(
                0,
                0,
                0,
                255
            ))

        painter.end()

        self.overlay.upload_scene_texture(self.captured_pixmap)
        self.overlay.update()

        if progress_ratio >= 1.0:
            self.stop_corrupt_collapse()

    def stop_corrupt_collapse(self) -> None:
        if self.collapse_timer is not None:
            self.collapse_timer.stop()
            self.collapse_timer.deleteLater()
            self.collapse_timer = None

        if self.collapse_finished_callback is not None:
            callback = self.collapse_finished_callback
            self.collapse_finished_callback = None
            callback()

    # Static Registry

    @classmethod
    def get(cls, window: QWidget | None = None) -> WindowAnimator | None:
        if window is not None and window in cls.active_animators:
            return cls.active_animators[window]

        if not cls.active_animators:
            return None

        return next(iter(cls.active_animators.values()))

animator = WindowAnimator()