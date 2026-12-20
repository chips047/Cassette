from __future__ import annotations

import sys
import time
import math
import numpy
import random

from OpenGL    import GL
from OpenGL.GL import shaders

from loguru import logger

from PyQt6 import sip

from PyQt6.QtCore import (
    Qt,
    QRect,
    QPoint,
    QTimer,
    QEventLoop
)

from PyQt6.QtGui import (
    QPen,
    QColor,
    QCursor,
    QPainter,
    QMatrix4x4,
    QShowEvent,
    QCloseEvent,
    QMouseEvent,
    QPaintEvent,
    QQuaternion,
    QResizeEvent,
    QOpenGLContext,
    QSurfaceFormat
)

from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QSizePolicy,
    QApplication,
    QGraphicsOpacityEffect
)

from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from System.Services import (
    Player,
    Haptics
)

from System.Interface import Widgets
from System.Common    import Constants

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from .WindowAnimationStyles import (
    play_sound_choice,
    WindowAnimationStyle
)

# Floating Window GPU

class FloatingWindowGPU(Lifecycle.LoomAnimationMixin, QOpenGLWidget):
    shared_shader_program = None

    def __init__(
            self,
            title:                           str     | None,
            parent:                          QWidget | None = None,
            margin:                          int     | None = None,
            dialog:                          bool           = True,
            stays_on_top:                    bool           = True,
            max_tilt_angle:                  int            = 20,
            animation_style:                 str     | None = None,
            enable_audioplayer_effects:      bool           = True,
            enable_advanced_beat_animations: bool           = False,
            enable_tilt:                     bool           = True,
            enable_open_animation:           bool           = True,
            enable_close_animation:          bool           = True,
            start_position:                  QPoint  | None = None
        ) -> None:

        super().__init__(None)

        self.logical_parent                  = parent
        self.player                          = Player.player
        self.bpm_peak_scale                  = 1.0
        self.enable_tilt                     = enable_tilt
        self.max_tilt_angle                  = max_tilt_angle

        self.result                          = None
        self.event_loop                      = None
        self.allow_exit                      = False
        self.drag_position                   = None
        self.is_ready                        = False
        self.gl_initialized                  = False
        self.is_closing                      = False
        self.was_cancelled                   = False
        self.start_position                  = start_position

        self.shake_frequency_ms              = 80
        self.shake_deviation                 = 2.0

        self.animation_style                 = animation_style or Constants.current_settings["animation_style"]

        self.enable_open_animation           = enable_open_animation
        self.enable_close_animation          = enable_close_animation
        self.enable_advanced_beat_animations = enable_advanced_beat_animations
        self.enable_transition_audio_effects = enable_audioplayer_effects

        self.enable_debug_mode               = Constants.current_settings.get("floating_window_debugging")
        self.debug_frame_times               = []
        self.debug_last_time                 = time.perf_counter()
        self.debug_gl_viewport               = None
        self.debug_last_geometry_signature   = None

        self.target_margin                   = margin or 300
        self.margin_x                        = self.target_margin
        self.margin_y                        = self.target_margin

        self.vao                             = None
        self.vbo                             = None
        self.ebo                             = None

        self.rect_color                      = [0.17, 0.17, 0.17, 1.0]
        self.border_color                    = [0.25, 0.25, 0.25, 1.0]

        self.prepare_format()
        self.apply_attributes(dialog, stays_on_top)
        self.setup_layout(title)
        self.setup_animation_properties()
        self.setup_timers()

        self.cursor_overlay = Widgets.AnimatedCursorOverlay(self)

    # Color Setup

    def set_rect_color(
            self,
            red:         float,
            green:       float,
            blue:        float,
            alpha:       float = 1.0,
            duration_ms: int   = 0
        ) -> None:

        target_color = [red, green, blue, alpha]

        if duration_ms > 0 and self.animations_active:
            self.rect_color_handle.set_target(
                value                      = target_color,
                duration_ms                = duration_ms,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

            return

        if self.animations_active:
            self.rect_color_handle.stop_targeting()
            self.rect_color_handle.set_base(target_color)

        self.rect_color = target_color
        self.request_gl_update()

    def set_border_color(
            self,
            red:         float,
            green:       float,
            blue:        float,
            alpha:       float = 1.0,
            duration_ms: int   = 0
        ) -> None:

        target_color = [red, green, blue, alpha]

        if duration_ms > 0 and self.animations_active:
            self.border_color_handle.set_target(
                value                      = target_color,
                duration_ms                = duration_ms,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

            return

        if self.animations_active:
            self.border_color_handle.stop_targeting()
            self.border_color_handle.set_base(target_color)

        self.border_color = target_color
        self.request_gl_update()

    # Setup

    def prepare_format(self) -> None:
        self.setFormat(QSurfaceFormat(QSurfaceFormat.defaultFormat()))

    def apply_attributes(
            self,
            dialog:       bool,
            stays_on_top: bool
        ) -> None:

        flags = self.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint

        if dialog:
            flags |= Qt.WindowType.Dialog

        else:
            flags |= Qt.WindowType.Tool

        if stays_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint

        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen, False)

    def setup_layout(self, title: str | None) -> None:
        main_layout = QVBoxLayout(self)
        
        main_layout.setContentsMargins(
            self.margin_x,
            self.margin_y,
            self.margin_x,
            self.margin_y
        )

        main_layout.setSpacing(0)

        self.content_widget = QWidget(self)
        self.content_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.content_widget.setMinimumWidth(320)
        
        self.content_widget.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum
        )

        self.content_layout = QVBoxLayout(self.content_widget)
        
        self.content_layout.setContentsMargins(
            16,
            16,
            16,
            16
        )
        
        self.content_layout.setSpacing(12)
        self.content_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        main_layout.addWidget(self.content_widget, 0, Qt.AlignmentFlag.AlignCenter)

        if title:
            self.title_label = Widgets.TitleLabel(title)
            self.content_layout.addWidget(self.title_label)
        
        else:
            self.title_label = None

    def setup_animation_properties(self) -> None:
        self.content_opacity_effect = None
        self.animations_active      = False
        self.gl_dirty               = True
        self.tilt_permitted_cached  = False

        self.current_tilt_x         = 0.0
        self.current_tilt_y         = 0.0

        self.target_tilt_x          = 0.0
        self.target_tilt_y          = 0.0

        self.tilt_smoothing_value   = 0.07 * (Constants.current_settings["window_hover_tilt_percent"] / 100.0)
        self.last_pushed_tilt_x     = 0.0
        self.last_pushed_tilt_y     = 0.0
        self.shake_active           = False
        self.shake_last_step_sec    = 0.0

        if not self.animations_enabled:
            logger.debug("Not creating animated properties: animations are disabled.")
            return

        self.content_opacity_effect = QGraphicsOpacityEffect(self.content_widget)
        self.content_opacity_effect.setOpacity(0.0)
        self.content_widget.setGraphicsEffect(self.content_opacity_effect)

        self.x_offset_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "x_offset",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.mark_gl_dirty
        )

        self.y_offset_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "y_offset",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.mark_gl_dirty
        )

        self.z_offset_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "z_offset",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.mark_gl_dirty
        )

        self.rotation_x_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "rotation_x",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.mark_gl_dirty
        )

        self.rotation_y_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "rotation_y",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.mark_gl_dirty
        )

        self.rotation_z_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "rotation_z",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.mark_gl_dirty
        )

        self.scale_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.MULTIPLY,
            max_value  = self.maximum_scale(),
            on_change  = self.mark_gl_dirty
        )

        self.opacity_background_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "opacity_background",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.MULTIPLY,
            on_change  = self.mark_gl_dirty
        )

        self.opacity_content_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "opacity_content",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.MULTIPLY,
            on_change  = self.on_opacity_content_changed
        )

        self.window_geometry_property = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "geometry",
            base_value = QRect(),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.setGeometry
        )

        self.tilt_x_property = LoomEngine.ui_engine.bind(
            owner             = self,
            name              = "tilt_x",
            base_value        = 0.0,
            mix_mode          = LoomEngine.MixMode.REPLACE,
            on_change         = self.on_tilt_x_changed,
            smoothing_enabled = True,
            smoothing_factor  = self.tilt_smoothing_value
        )

        self.tilt_y_property = LoomEngine.ui_engine.bind(
            owner             = self,
            name              = "tilt_y",
            base_value        = 0.0,
            mix_mode          = LoomEngine.MixMode.REPLACE,
            on_change         = self.on_tilt_y_changed,
            smoothing_enabled = True,
            smoothing_factor  = self.tilt_smoothing_value
        )

        self.rect_color_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "rect_color",
            base_value = list(self.rect_color),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_rect_color_changed
        )

        self.border_color_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "border_color",
            base_value = list(self.border_color),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_border_color_changed
        )

        self.shake_timer_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "shake_timer",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE
        )

        self.haptic_steps_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "haptic_steps",
            base_value = 0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_haptic_step_changed
        )

        LoomEngine.ui_engine.updated.connect(self.on_engine_updated)

        self.animations_active = True

    def is_tilt_permitted(self) -> bool:
        if not self.enable_tilt:
            return False

        screen = self.screen() or QApplication.primaryScreen()

        if screen is None:
            return True

        screen_geometry = screen.availableGeometry()
        screen_width    = screen_geometry.width()
        screen_height   = screen_geometry.height()

        if screen_width <= 0 or screen_height <= 0:
            return True

        background_width  = float(self.content_widget.width() or self.content_widget.sizeHint().width())
        background_height = float(self.content_widget.height() or self.content_widget.sizeHint().height())

        if background_width > screen_width * 0.70:
            return False

        if background_height > screen_height * 0.80:
            return False

        return True

    def update_tilt_smoothing(self) -> None:
        if not self.animations_active or not self.isVisible():
            return

        if self.max_tilt_angle <= 0 or self.tilt_smoothing_value <= 0:
            return

        self.target_tilt_x = 0.0
        self.target_tilt_y = 0.0

        if not self.underMouse():
            if abs(self.last_pushed_tilt_x) > 0.001:
                self.last_pushed_tilt_x = 0.0
                self.tilt_x_property.set_target(0.0, duration_ms = 0, multiply_duration_by_speed = False)

            if abs(self.last_pushed_tilt_y) > 0.001:
                self.last_pushed_tilt_y = 0.0
                self.tilt_y_property.set_target(0.0, duration_ms = 0, multiply_duration_by_speed = False)

            return

        if self.tilt_permitted_cached:
            local_position = self.mapFromGlobal(QCursor.pos())

            if self.content_widget.geometry().contains(local_position):
                center_x = self.width() * 0.5
                center_y = self.height() * 0.5

                if center_x > 0.0 and center_y > 0.0:
                    x_normalized = -(local_position.x() - center_x) / center_x
                    y_normalized = (local_position.y() - center_y) / center_y

                    self.target_tilt_x = y_normalized * self.max_tilt_angle
                    self.target_tilt_y = -x_normalized * self.max_tilt_angle

        if abs(self.target_tilt_x - self.last_pushed_tilt_x) > 0.001:
            self.last_pushed_tilt_x = self.target_tilt_x
            self.tilt_x_property.set_target(
                self.target_tilt_x,
                duration_ms                = 0,
                multiply_duration_by_speed = False
            )

        if abs(self.target_tilt_y - self.last_pushed_tilt_y) > 0.001:
            self.last_pushed_tilt_y = self.target_tilt_y
            self.tilt_y_property.set_target(
                self.target_tilt_y,
                duration_ms                = 0,
                multiply_duration_by_speed = False
            )

    def update_shake_step(self) -> None:
        if not self.shake_active or not self.animations_active:
            return

        now_sec = time.perf_counter()

        if (now_sec - self.shake_last_step_sec) * 1000.0 < self.shake_frequency_ms:
            return

        self.shake_last_step_sec = now_sec
        self.apply_shake_step()

    def setup_timers(self) -> None:
        if not self.bpm_animations_enabled:
            return

        if self.enable_advanced_beat_animations:
            self.player.beat_heavy.connect(self.beat_heavy_animation)
            self.player.beat_normal.connect(self.beat_normal_animation)

        else:
            Player.bpm_informer.beat_4.connect(self.bpm_tick_animation)

    # Properties

    @property
    def tilt_smoothing(self) -> float:
        return self.tilt_smoothing_value

    @tilt_smoothing.setter
    def tilt_smoothing(self, value: float) -> None:
        self.tilt_smoothing_value = value

        if self.animations_active:
            self.tilt_x_property.set_smoothing_factor(value)
            self.tilt_y_property.set_smoothing_factor(value)

    def mark_gl_dirty(self, value: object = None) -> None:
        self.gl_dirty = True

    def on_tilt_x_changed(self, value: float) -> None:
        new_value = float(value)

        if new_value == self.current_tilt_x:
            return

        self.current_tilt_x = new_value
        self.gl_dirty       = True

    def on_tilt_y_changed(self, value: float) -> None:
        new_value = float(value)

        if new_value == self.current_tilt_y:
            return

        self.current_tilt_y = new_value
        self.gl_dirty       = True

    def request_gl_update(self) -> None:
        if self.allow_exit or not self.isVisible():
            return

        self.update()

    def on_engine_updated(self) -> None:
        self.update_tilt_smoothing()
        self.update_shake_step()

        if self.gl_dirty or self.enable_debug_mode:
            self.gl_dirty = False
            self.request_gl_update()

    def on_rect_color_changed(self, color: list[float]) -> None:
        self.rect_color = list(color)
        self.request_gl_update()

    def on_border_color_changed(self, color: list[float]) -> None:
        self.border_color = list(color)
        self.request_gl_update()

    def on_haptic_step_changed(self, step_index: int) -> None:
        if step_index > 0:
            Haptics.ui_haptics.rubber_step(step_index = step_index - 1)

    def on_opacity_content_changed(self, value: float) -> None:
        self.content_opacity_effect.setOpacity(value)
        self.request_gl_update()

    @property
    def is_style_disabled(self) -> bool:
        return self.animation_style == "disabled"

    @property
    def animations_enabled(self) -> bool:
        return (
            Constants.current_settings.get("floating_window_animations", True)
            and not self.is_style_disabled
        )

    @property
    def bpm_animations_enabled(self) -> bool:
        bpm_style = Constants.current_settings.get("window_bpm_animation_style", "pulse")
        return (
            self.animations_enabled
            and bpm_style != "disabled"
            and self.player is not None
        )

    # Animations

    # Haptic Feedback

    def play_rubber_haptics(
            self,
            steps_count: int = 5,
            interval_ms: int = 30
        ) -> None:

        if not self.animations_active:
            return

        steps = [(interval_ms, step_index + 1) for step_index in range(steps_count)]
        self.haptic_steps_handle.play_steps(steps = steps)

    def pulse_title(
            self,
            peak_scale:     float = 1.2,
            duration_ms:    int   = 100,
            enable_haptics: bool  = True
        ) -> None:

        if not self.animations_enabled or not self.title_label:
            return

        self.title_label.pulse_scale(peak_scale, duration_ms)

        if enable_haptics:
            self.play_rubber_haptics(steps_count = 5, interval_ms = 35)

    def animate_resize(
            self,
            target_width:  int,
            target_height: int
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
            duration_ms     = 500,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.scale_property.set_max_value(self.maximum_scale())

    def bpm_tick_animation(self) -> None:
        if not self.player.is_playing or self.player.is_scrubbing:
            return

        bpm_style = Constants.current_settings.get("window_bpm_animation_style", "pulse")
        
        if bpm_style == "disabled":
            return

        audio_level = self.player.get_current_audio_level()

        if audio_level < 0.08:
            return

        interval_ms = Player.bpm_informer.get_interval(4)

        QApplication.setCursorFlashTime(interval_ms)

        if bpm_style == "pulse":
            keyframes = [
                (0.0, 1.0),
                (0.5, self.bpm_peak_scale + self.squish(audio_level)),
                (1.0, 1.0)
            ]
        
        else:
            keyframes = [
                (0.0, self.bpm_peak_scale + self.squish(audio_level)),
                (1.0, 1.0)
            ]

        self.scale_property.play_curve(
            keyframes                  = keyframes,
            duration_ms                = interval_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def beat_normal_animation(self, strength: float) -> None:
        if not self.animations_active:
            return

        self.rotation_z_property.play_curve(
            keyframes       = [
                (0.0, 0.0),
                (0.5, strength * (5 if random.random() > 0.5 else -5)),
                (1.0, 0.0)
            ],
            duration_ms     = 1500,
            easing_function = LoomEngine.Easing.bouncy
        )

    def beat_heavy_animation(self, strength: float) -> None:
        if not self.animations_active:
            return

        self.y_offset_property.play_curve(
            keyframes                  = [
                (0.0, 0.0),
                (0.5, strength * random.choice([0.1, -0.1])),
                (1.0, 0.0)
            ],
            duration_ms                = 400,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def move_start_animation(self) -> None:
        if not self.animations_active or not self.animations_enabled:
            return

        self.scale_property.play_curve(
            keyframes       = [(0.0, 1.0), (1.0, 1.03)],
            duration_ms     = 250,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.pulse_title(1.15, 500)

    def move_end_animation(self) -> None:
        if not self.animations_active or not self.animations_enabled:
            return

        self.scale_property.play_curve(
            keyframes       = [(0.0, 1.0), (1.0, 0.97)],
            duration_ms     = 400,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def start_shake(self) -> None:
        if not self.animations_active:
            return

        self.shake_active        = True
        self.shake_last_step_sec = time.perf_counter()
        self.apply_shake_step()

    def set_shake_frequency(self, frequency_ms: int) -> None:
        self.shake_frequency_ms = frequency_ms

    def is_shaking(self) -> bool:
        return self.shake_active

    def stop_shake(self) -> None:
        if not self.animations_active:
            return

        self.shake_active = False

        self.rotation_x_property.set_target(0.0, duration_ms = 400, easing_function = LoomEngine.Easing.ease_out_cubic)
        self.rotation_y_property.set_target(0.0, duration_ms = 400, easing_function = LoomEngine.Easing.ease_out_cubic)

    def set_shake_deviation(self, deviation: float) -> None:
        self.shake_deviation = deviation

    def configure_shake(
            self,
            frequency_ms: int,
            deviation:    float
        ) -> None:

        self.set_shake_frequency(frequency_ms)
        self.set_shake_deviation(deviation)

    def shake_for(self, duration_ms: int) -> None:
        if not self.animations_active:
            return

        self.start_shake()
        
        self.shake_timer_handle.play_steps(
            steps    = [(duration_ms, 1.0)],
            finished = self.stop_shake
        )

    def reset_shake_parameters(self) -> None:
        self.set_shake_frequency(80)
        self.set_shake_deviation(2.0)

    def apply_shake_step(self) -> None:
        deviation = self.shake_deviation
        target_x  = random.uniform(-deviation, deviation)
        target_y  = random.uniform(-deviation, deviation)

        self.rotation_x_property.set_target(target_x, duration_ms = self.shake_frequency_ms, easing_function = LoomEngine.Easing.ease_out_cubic)
        self.rotation_y_property.set_target(target_y, duration_ms = self.shake_frequency_ms, easing_function = LoomEngine.Easing.ease_out_cubic)

    def wobble(self) -> None:
        if not self.animations_active or not self.animations_enabled:
            return

        self.scale_property.play_curve(
            keyframes       = [(0.0, 1.0), (0.5, 1.05), (1.0, 1.0)],
            duration_ms     = 500,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def animation_random_rotate(self) -> None:
        if not self.animations_active or not self.animations_enabled:
            return

        self.rotation_z_property.play_curve(
            keyframes       = [
                (0.0, 0),
                (0.5, self.period_randomizer((-6, -3), (3, 6))),
                (1.0, 0)
            ],
            duration_ms     = 350,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    # Style Playback

    def current_style(self) -> WindowAnimationStyle:
        return WindowAnimationStyle(self.animation_style)

    def open_window(self) -> None:
        self.play_stage_sound("open")

        if not self.animations_active or not self.animations_enabled:
            if self.content_opacity_effect is not None:
                self.content_opacity_effect.setOpacity(1.0)

            self.update()

            return

        self.current_style().play(
            stage = "open",
            owner = self,
            size  = self.get_window_size()
        )

    def get_window_size(self) -> tuple[int, int]:
        hint = self.content_widget.sizeHint()

        if hint.isValid() and not self.is_ready:
            return hint.width(), hint.height()

        geometry = self.content_widget.geometry()

        return geometry.width(), geometry.height()

    def request_close(self) -> None:
        self.cursor_overlay.shrink_for_window_close()

        if not self.enable_close_animation:
            self.really_close()
            return

        self.play_stage_sound("close")

        if not self.animations_active or not self.animations_enabled:
            self.really_close()
            return

        self.current_style().play(
            stage = "close",
            owner = self,
            size  = self.get_window_size()
        )

    def play_disturb_animation(self) -> None:
        self.play_stage_sound("disturb")

        if not self.animations_active or not self.animations_enabled:
            return

        self.current_style().play(
            stage = "disturb",
            owner = self,
            size  = self.get_window_size()
        )

    # Render

    def initializeGL(self) -> None:
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glClearColor(0, 0, 0, 0)

        if not self.shared_shader_program:
            vertex_shader   = shaders.compileShader(Constants.FLOATING_WINDOW_VERTEX_SHADER,   GL.GL_VERTEX_SHADER)
            fragment_shader = shaders.compileShader(Constants.FLOATING_WINDOW_FRAGMENT_SHADER, GL.GL_FRAGMENT_SHADER)

            self.__class__.shared_shader_program = shaders.compileProgram(
                vertex_shader,
                fragment_shader,
                validate = False
            )

        vertices = numpy.array(
            [
                 1.0,  1.0, 0.0, 1.0, 1.0,
                 1.0, -1.0, 0.0, 1.0, 0.0,
                -1.0, -1.0, 0.0, 0.0, 0.0,
                -1.0,  1.0, 0.0, 0.0, 1.0
            ],
            dtype = numpy.float32
        )

        indices = numpy.array([0, 1, 3, 1, 2, 3], dtype = numpy.uint32)

        self.vao = GL.glGenVertexArrays(1)
        self.vbo = GL.glGenBuffers(1)
        self.ebo = GL.glGenBuffers(1)

        GL.glBindVertexArray(self.vao)

        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        
        GL.glBufferData(
            GL.GL_ARRAY_BUFFER,
            vertices.nbytes,
            vertices,
            GL.GL_STATIC_DRAW
        )

        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self.ebo)
        
        GL.glBufferData(
            GL.GL_ELEMENT_ARRAY_BUFFER,
            indices.nbytes,
            indices,
            GL.GL_STATIC_DRAW
        )

        GL.glVertexAttribPointer(
            0,
            3,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            20,
            GL.ctypes.c_void_p(0)
        )
        
        GL.glEnableVertexAttribArray(0)
        
        GL.glVertexAttribPointer(
            1,
            2,
            GL.GL_FLOAT,
            GL.GL_FALSE,
            20,
            GL.ctypes.c_void_p(12)
        )
        
        GL.glEnableVertexAttribArray(1)

        GL.glBindVertexArray(0)

        self.location_size         = GL.glGetUniformLocation(self.shared_shader_program, "u_size")
        self.location_radius       = GL.glGetUniformLocation(self.shared_shader_program, "u_radius")
        self.location_border_px    = GL.glGetUniformLocation(self.shared_shader_program, "u_borderThicknessPixels")
        self.location_rect_color   = GL.glGetUniformLocation(self.shared_shader_program, "u_rectColor")
        self.location_border_color = GL.glGetUniformLocation(self.shared_shader_program, "u_borderColor")
        self.location_rect_alpha   = GL.glGetUniformLocation(self.shared_shader_program, "u_rectAlpha")
        self.location_border_alpha = GL.glGetUniformLocation(self.shared_shader_program, "u_borderAlpha")
        self.location_global_alpha = GL.glGetUniformLocation(self.shared_shader_program, "u_globalAlpha")
        self.location_mvp          = GL.glGetUniformLocation(self.shared_shader_program, "u_curr_mvp")
        self.gl_initialized        = True

    def can_use_gl_context(self) -> bool:
        context = self.context()

        if not self.isValid() or context is None or not context.isValid():
            return False

        self.makeCurrent()

        return QOpenGLContext.currentContext() is context and context.isValid()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.allow_exit or not self.isVisible():
            return

        if self.width() <= 0 or self.height() <= 0:
            return

        window_handle = self.windowHandle()

        if window_handle is None or not window_handle.isExposed():
            return

        context = self.context()

        if not self.isValid() or context is None or not context.isValid():
            if self.gl_initialized:
                logger.warning(f"Skipping paintEvent for {self.__class__.__name__}: OpenGL context is invalid")

            return

        if not self.gl_initialized:
            logger.debug(
                f"Pre-init paintEvent for {self.__class__.__name__}: "
                f"isValid={self.isValid()} context={context is not None} "
                f"context_valid={context.isValid()} exposed={window_handle.isExposed()}"
            )

        elif not self.can_use_gl_context():
            # i hope i wont get that log im scared
            logger.warning(f"Skipping paintEvent for {self.__class__.__name__}: makeCurrent failed")
            return

        super().paintEvent(event)

    def paintGL(self) -> None:
        if self.allow_exit or not self.isValid() or self.shared_shader_program is None:
            return

        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glUseProgram(self.shared_shader_program)
        GL.glEnable(GL.GL_BLEND)
        
        GL.glBlendFuncSeparate(
            GL.GL_SRC_ALPHA,
            GL.GL_ONE_MINUS_SRC_ALPHA,
            GL.GL_ONE,
            GL.GL_ONE_MINUS_SRC_ALPHA
        )

        if self.enable_debug_mode:
            self.debug_gl_viewport = tuple(
                int(value)
                for value in GL.glGetIntegerv(GL.GL_VIEWPORT)
            )

        content_rectangle = self.content_widget.geometry()
        content_width     = float(content_rectangle.width())
        content_height    = float(content_rectangle.height())

        if content_width < 1 or content_height < 1:
            return

        if self.enable_debug_mode:
            self.log_debug_geometry(content_rectangle)

        mvp_final        = self.calculate_matrix()
        background_alpha = self.opacity_background_property.value if self.animations_active else 1.0

        GL.glUniform2f(self.location_size, content_width, content_height)
        GL.glUniform1f(self.location_radius, 16.0)
        GL.glUniform1f(self.location_border_px, 2.0)
        GL.glUniform4f(self.location_rect_color, *self.rect_color)
        GL.glUniform4f(self.location_border_color, *self.border_color)
        GL.glUniform1f(self.location_rect_alpha, background_alpha)
        GL.glUniform1f(self.location_border_alpha, background_alpha)
        GL.glUniform1f(self.location_global_alpha, 1.0)

        GL.glUniformMatrix4fv(
            self.location_mvp,
            1,
            GL.GL_FALSE,
            mvp_final.data()
        )

        GL.glBindVertexArray(self.vao)
        
        GL.glDrawElements(
            GL.GL_TRIANGLES,
            6,
            GL.GL_UNSIGNED_INT,
            None
        )
        
        GL.glBindVertexArray(0)

        if self.enable_debug_mode:
            self.draw_debug_overlay()

    def draw_debug_overlay(self) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        window_width  = self.width()
        window_height = self.height()

        painter.setPen(
            QPen(
                QColor(
                    255,
                    50,
                    50,
                    200
                ),
                2,
                Qt.PenStyle.DashLine
            )
        )
        
        painter.setBrush(Qt.BrushStyle.NoBrush)
        
        painter.drawRect(
            0,
            0,
            window_width,
            window_height
        )

        painter.setPen(
            QColor(
                255,
                50,
                50,
                255
            )
        )

        font = painter.font()
        font.setPointSize(10)

        painter.setFont(font)
        painter.drawText(5, 15, f"Window (Total): {window_width}x{window_height} px")

        content_rectangle = self.content_widget.geometry()
        
        painter.setPen(
            QPen(
                QColor(
                    50,
                    255,
                    50,
                    200
                ),
                2,
                Qt.PenStyle.DashLine
            )
        )
        
        painter.drawRect(content_rectangle)

        painter.setPen(
            QColor(
                50,
                255,
                50,
                255
            )
        )
        
        painter.drawText(content_rectangle.x() + 5, content_rectangle.y() + 15, f"Content: {content_rectangle.width()}x{content_rectangle.height()} px")

        current_time         = time.perf_counter()
        delta_time           = current_time - self.debug_last_time
        self.debug_last_time = current_time

        if delta_time > 1.0:
            delta_time = 0.016

        if delta_time > 0:
            self.debug_frame_times.append(delta_time)

        if len(self.debug_frame_times) > 60:
            self.debug_frame_times.pop(0)

        if self.debug_frame_times:
            average_delta_time = sum(self.debug_frame_times) / len(self.debug_frame_times)
            frames_per_second  = 1.0 / average_delta_time if average_delta_time > 0 else 0.0

            stable_count = sum(1 for single_time in self.debug_frame_times if abs(single_time - average_delta_time) <= (average_delta_time * 0.15))
            stability    = (stable_count / len(self.debug_frame_times)) * 100.0

        else:
            frames_per_second = 0.0
            stability         = 100.0

        widgets_count = len(self.findChildren(QWidget))

        debug_info = [
            "--- DEBUG MODE ---",
            f"FPS: {frames_per_second:.1f}",
            f"Stability: {stability:.1f}%",
            f"Total Widgets: {widgets_count}",
            f"DPR: {self.devicePixelRatioF():.2f}; GL viewport: {self.debug_gl_viewport}",
            f"BG quad: {content_rectangle.width()}x{content_rectangle.height()} at ({content_rectangle.x()}, {content_rectangle.y()})",
            ""
        ]

        if self.animations_active:
            debug_info.extend(
                [
                    "--- PROPERTIES ---",
                    f"X Offset: {self.x_offset_property.value:.3f}",
                    f"Y Offset: {self.y_offset_property.value:.3f}",
                    f"Z Offset: {self.z_offset_property.value:.3f}",
                    f"Rotation X: {self.rotation_x_property.value:.3f}",
                    f"Rotation Y: {self.rotation_y_property.value:.3f}",
                    f"Rotation Z: {self.rotation_z_property.value:.3f}",
                    f"Current Tilt X, Y: {self.current_tilt_x:.2f}, {self.current_tilt_y:.2f}",
                    f"Scale: {self.scale_property.value:.3f}",
                    f"Target Tilt X, Y: {self.target_tilt_x:.2f}, {self.target_tilt_y:.2f}",
                    f"Bg Opacity: {self.opacity_background_property.value:.3f}",
                    f"Content Opacity: {self.opacity_content_property.value:.3f}",
                    "Disable Debug in Settings > Dev to hide this text."
                ]
            )
        
        else:
            debug_info.append("Animations: Inactive")

        text_position_x = 10
        text_position_y = 40

        for line_index, line in enumerate(debug_info):
            painter.setPen(
                QColor(
                    0,
                    0,
                    0,
                    180
                )
            )
            
            painter.drawText(text_position_x + 1, text_position_y + (line_index * 15) + 1, line)

            painter.setPen(
                QColor(
                    255,
                    255,
                    50,
                    255
                )
            )
            
            painter.drawText(text_position_x, text_position_y + (line_index * 15), line)

        painter.end()

    def log_debug_geometry(
            self,
            content_rectangle: QRect,
            force:              bool = False
        ) -> None:

        content_hint    = self.content_widget.sizeHint()
        content_minimum = self.content_widget.minimumSize()
        layout_margins  = self.layout().contentsMargins()
        animation_scale = self.scale_property.value if self.animations_active else 1.0
        
        rotation = (
            (
                round(self.rotation_x_property.value + self.current_tilt_x, 3),
                round(self.rotation_y_property.value + self.current_tilt_y, 3),
                round(self.rotation_z_property.value, 3)
            )
            if self.animations_active
            else (0.0, 0.0, 0.0)
        )
        
        signature       = (
            self.geometry().getRect(),
            content_rectangle.getRect(),
            content_hint.width(),
            content_hint.height(),
            content_minimum.width(),
            content_minimum.height(),
            self.debug_gl_viewport,
            round(self.devicePixelRatioF(), 3),
            round(animation_scale, 3),
            rotation
        )

        if not force and signature == self.debug_last_geometry_signature:
            return

        self.debug_last_geometry_signature = signature

        logger.debug(
            "FloatingWindow geometry: class={} window={} content={} hint={} minimum={} margins=({}, {}, {}, {}) "
            "DPR={} GL_viewport={} background_scale={} rotation={} scaled_bg={}x{}",
            self.__class__.__name__,
            self.geometry().getRect(),
            content_rectangle.getRect(),
            (content_hint.width(), content_hint.height()),
            (content_minimum.width(), content_minimum.height()),
            layout_margins.left(),
            layout_margins.top(),
            layout_margins.right(),
            layout_margins.bottom(),
            round(self.devicePixelRatioF(), 3),
            self.debug_gl_viewport,
            round(animation_scale, 4),
            rotation,
            round(content_rectangle.width() * animation_scale),
            round(content_rectangle.height() * animation_scale)
        )

    def calculate_matrix(
            self,
            content_width:  float | None = None,
            content_height: float | None = None
        ) -> QMatrix4x4:

        content_width  = content_width or self.content_widget.width()
        content_height = content_height or self.content_widget.height()

        mvp           = QMatrix4x4()
        field_of_view = 45.0
        z_distance    = 3.0
        aspect_ratio  = self.width() / self.height()

        mvp.perspective(
            field_of_view,
            aspect_ratio,
            0.1,
            100.0
        )
        mvp.translate(0.0, 0.0, -z_distance)

        visible_height_at_z = 2.0 * math.tan(math.radians(field_of_view / 2.0)) * z_distance
        pixel_unit          = visible_height_at_z / self.height()

        if self.animations_active:
            rotation = QQuaternion.fromEulerAngles(
                self.rotation_x_property.value + self.current_tilt_x,
                self.rotation_y_property.value + self.current_tilt_y,
                self.rotation_z_property.value
            )

            mvp.rotate(rotation)
            mvp.translate(self.x_offset_property.value, self.y_offset_property.value, self.z_offset_property.value)
            mvp.scale(self.scale_property.value)

        mvp.scale((content_width * pixel_unit) / 2.0, (content_height * pixel_unit) / 2.0)

        return mvp

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        if not self.is_ready:
            self.adjustSize()
            self.tilt_permitted_cached = self.is_tilt_permitted()

            if self.animations_active:
                scale_restriction = self.maximum_scale()
                self.scale_property.set_max_value(scale_restriction)

        if self.isModal() or self.windowModality() != Qt.WindowModality.NonModal:
            for host_widget, overlay in list(Widgets.AnimatedCursorOverlay.instances_by_host.items()):
                if host_widget is self or sip.isdeleted(host_widget) or sip.isdeleted(overlay) or not overlay.is_alive():
                    continue

                overlay.set_cursor_visible(False)
                overlay.opacity_property.stop_targeting()
                overlay.opacity_property.set_base(0.0)
                overlay.reset_rubber_tail()
                overlay.request_cursor_update()

        super().showEvent(event)

        if not self.is_ready:
            if self.enable_open_animation:
                self.open_window()

            self.is_ready = True

            if self.enable_debug_mode:
                QTimer.singleShot(1000, self.log_settled_debug_geometry)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.tilt_permitted_cached = self.is_tilt_permitted()

        if self.animations_active:
            self.scale_property.set_max_value(self.maximum_scale())

    def log_settled_debug_geometry(self) -> None:
        if not self.isVisible():
            return

        self.log_debug_geometry(self.content_widget.geometry(), force = True)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.allow_exit:
            super().closeEvent(event)
            return

        if self.is_closing:
            event.ignore()
            return

        self.is_closing    = True
        self.was_cancelled = True

        event.ignore()
        self.request_close()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self.title_label:
            local_position = self.content_widget.mapFrom(self, event.pos())

            if not self.title_label.geometry().contains(local_position):
                return
        
        elif sys.platform != "linux" and not self.content_widget.geometry().contains(event.pos()):
            return

        self.drag_position = event.globalPosition().toPoint() - self.pos()

        if sys.platform == "linux":
            handle = self.windowHandle()

            if handle is not None:
                handle.startSystemMove()

        self.move_start_animation()
        
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            event.buttons() == Qt.MouseButton.LeftButton and
            self.drag_position is not None               and
            sys.platform != "linux"
        ):
            
            self.move(event.globalPosition().toPoint() - self.drag_position)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.drag_position:
            self.move_end_animation()

        self.drag_position = None

        if self.logical_parent is not None:
            self.logical_parent.update()

    # Utilities

    def get_optimal_offset(
            self,
            width:  int,
            height: int,
            limit:  int = 500
        ) -> tuple[float, float]:

        scale_x = limit / max(width, limit)
        scale_y = limit / max(height, limit)

        start_offset_x = self.period_randomizer(
            (-0.35 * scale_x, -0.2 * scale_x),
            (0.2   * scale_x, 0.35 * scale_x)
        )

        start_offset_y = self.period_randomizer(
            (-0.5 * scale_y, -0.2 * scale_y),
            (0.2  * scale_y, 0.5  * scale_y)
        )

        return start_offset_x, start_offset_y

    def chaos_mode(self) -> None:
        for widget in self.content_widget.findChildren(QWidget):
            delta_x    = random.randint(-12, 12)
            delta_y    = random.randint(-12, 12)
            delta_size = random.randint(-8, 8)

            widget.move(widget.x() + delta_x, widget.y() + delta_y)
            widget.resize(widget.width() + delta_size, widget.height() + delta_size)

    def on_ok(self) -> None:
        if self.is_closing:
            return

        self.is_closing    = True
        self.was_cancelled = False

        self.request_close()

    def on_cancel(self) -> None:
        if self.is_closing:
            return

        self.is_closing    = True
        self.was_cancelled = True

        self.request_close()

    def adjustSize(self) -> None:
        self.ensurePolished()
        self.content_widget.ensurePolished()

        if self.content_layout:
            self.content_layout.activate()

        if self.layout():
            self.layout().activate()

        self.content_widget.adjustSize()

        content_size   = self.content_widget.sizeHint()
        content_width  = max(float(content_size.width()), float(self.content_widget.minimumWidth()))
        content_height = max(float(content_size.height()), float(self.content_widget.minimumHeight()))

        if self.is_ready:
            self.animate_resize(int(content_width), int(content_height))
            return

        screen = self.screen() or QApplication.primaryScreen()
        screen_geometry = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

        available_width  = float(screen_geometry.width())
        available_height = float(screen_geometry.height())

        screen_padding = 40.0
        max_margin_x = max(20.0, (available_width - screen_padding * 2.0 - content_width) * 0.5)
        max_margin_y = max(20.0, (available_height - screen_padding * 2.0 - content_height) * 0.5)

        estimated_window_h = content_height + (self.target_margin * 2.0)
        factor_x, factor_y = self.get_projection_expansion_factors(
            content_width, 
            content_height, 
            estimated_window_h
        )

        desired_scale = 1.25
        safety_px     = 16.0

        needed_margin_x = (content_width * 0.5) * (factor_x * desired_scale - 1.0) + safety_px
        needed_margin_y = (content_height * 0.5) * (factor_y * desired_scale - 1.0) + safety_px

        chosen_margin_x = max(float(self.target_margin), needed_margin_x)
        chosen_margin_y = max(float(self.target_margin), needed_margin_y)

        self.margin_x = int(min(max_margin_x, chosen_margin_x))
        self.margin_y = int(min(max_margin_y, chosen_margin_y))

        self.layout().setContentsMargins(
            self.margin_x,
            self.margin_y,
            self.margin_x,
            self.margin_y
        )

        final_width  = int(content_width + (self.margin_x * 2))
        final_height = int(content_height + (self.margin_y * 2))

        self.center_window(final_width, final_height)

        self.tilt_permitted_cached = self.is_tilt_permitted()
        if self.animations_active:
            self.scale_property.set_max_value(self.maximum_scale())

    def set_bpm_peak_size(self, coefficient: float) -> None:
        self.bpm_peak_scale = coefficient

    def period_randomizer(self, *periods: tuple) -> int | float:
        function = random.uniform if isinstance(periods[0][0], float) else random.randint

        return function(*random.choice(periods))

    def center_window(self, width: int | None = None, height: int | None = None) -> QRect:
        w = width if width is not None else self.width()
        h = height if height is not None else self.height()

        if self.start_position:
            final_rectangle = QRect(
                self.start_position.x() - self.margin_x,
                self.start_position.y() - self.margin_y,
                w,
                h
            )
            self.setGeometry(final_rectangle)

            if self.animations_active:
                self.window_geometry_property.set_base(final_rectangle)

            return final_rectangle

        window        = self.logical_parent.window() if self.logical_parent else QApplication.activeWindow()
        window_center = window.geometry().center() if window else QApplication.primaryScreen().geometry().center()

        final_rectangle = QRect(
            window_center.x() - w // 2,
            window_center.y() - h // 2,
            w,
            h
        )

        self.setGeometry(final_rectangle)

        if self.animations_active:
            self.window_geometry_property.set_base(final_rectangle)

        return final_rectangle

    def player_pulse(
            self,
            duration:         int   = 300,
            pulse_peak_speed: float = 1.2
        ) -> None:

        if not self.player or not self.player.is_actively_playing:
            return

        self.player.pulse_speed(
            pulse_peak_speed = pulse_peak_speed,
            duration_ms      = duration
        )

    def play_stage_sound(self, stage: str) -> None:
        pulse_speed_by_stage = {
            "open":    1.2,
            "close":   0.5,
            "disturb": 2.0
        }

        pulse_speed = pulse_speed_by_stage.get(stage, 1.2)

        if self.enable_transition_audio_effects and self.player and self.player.is_actively_playing:
            duration = 400 if stage in ("close", "disturb") else 300
            self.player_pulse(duration, pulse_speed)
            return

        play_sound_choice(
            source      = self.current_style().sound_for(stage),
            setting_key = "floating_window_sounds"
        )

    def squish(
            self,
            value: float,
            power: float = 1.2
        ) -> float:
        
        return 0.075 * (value ** power)

    def get_projection_expansion_factors(
            self,
            content_width: float,
            content_height: float,
            viewport_height: float
        ) -> tuple[float, float]:

        if content_width <= 0 or content_height <= 0 or viewport_height <= 0:
            return 1.0, 1.0

        field_of_view       = 45.0
        z_distance          = 3.0
        visible_height_at_z = 2.0 * math.tan(math.radians(field_of_view / 2.0)) * z_distance
        pixel_unit          = visible_height_at_z / viewport_height

        tilt_rad            = math.radians(self.max_tilt_angle) if self.enable_tilt else 0.0
        rot_z_rad           = math.radians(10.0)

        cos_z               = math.cos(rot_z_rad)
        sin_z               = math.sin(rot_z_rad)

        half_w              = (content_width * 0.5) * cos_z + (content_height * 0.5) * sin_z
        half_h              = (content_width * 0.5) * sin_z + (content_height * 0.5) * cos_z

        corner_radius_3d    = math.hypot(half_w, half_h) * pixel_unit
        delta_z             = corner_radius_3d * math.sin(tilt_rad)

        clamped_delta_z     = min(delta_z, z_distance * 0.55)
        perspective_factor  = z_distance / (z_distance - clamped_delta_z)

        factor_x            = (half_w * perspective_factor) / (content_width * 0.5)
        factor_y            = (half_h * perspective_factor) / (content_height * 0.5)

        return factor_x, factor_y

    def maximum_scale(self) -> float:
        content_width  = float(self.content_widget.width() or self.content_widget.sizeHint().width())
        content_height = float(self.content_widget.height() or self.content_widget.sizeHint().height())

        if content_width <= 0 or content_height <= 0:
            return 1.25

        real_width  = float(self.width())
        real_height = float(self.height())

        if real_width <= 0 or real_height <= 0:
            return 1.25

        factor_x, factor_y = self.get_projection_expansion_factors(
            content_width,
            content_height,
            real_height
        )

        projected_half_w = (content_width * 0.5) * factor_x
        projected_half_h = (content_height * 0.5) * factor_y

        allowed_half_w = max(1.0, (real_width * 0.5))
        allowed_half_h = max(1.0, (real_height * 0.5))

        max_scale_x = allowed_half_w / projected_half_w
        max_scale_y = allowed_half_h / projected_half_h

        final_scale = min(max_scale_x, max_scale_y)

        logger.debug(f"Scale property restricted to {final_scale:.3f}")
        return max(1.05, final_scale)

    def really_close(self) -> None:
        self.allow_exit     = True
        self.gl_initialized = False

        if self.can_use_gl_context():
            try:
                if self.vao:
                    GL.glDeleteVertexArrays(1, [self.vao])
                    self.vao = None

                if self.vbo:
                    GL.glDeleteBuffers(1, [self.vbo])
                    self.vbo = None

                if self.ebo:
                    GL.glDeleteBuffers(1, [self.ebo])
                    self.ebo = None

            except Exception:
                pass

            finally:
                self.doneCurrent()

        if self.animations_active:
            LoomEngine.ui_engine.updated.disconnect(self.on_engine_updated)

            self.shake_active      = False
            self.animations_active = False

            if self.bpm_animations_enabled and not self.enable_advanced_beat_animations:
                Player.bpm_informer.beat_4.disconnect(self.bpm_tick_animation)

            Player.bpm_informer.sync_cursor_flash_time()

        if self.cursor_overlay is not None:
            self.cursor_overlay.shutdown()

        self.close()
        self.cleanup_child_widgets()
        
        Lifecycle.LoomAnimationMixin.cleanup_object(self)

        if self.event_loop:
            self.event_loop.quit()

    def cleanup_child_widgets(self) -> None:
        for child in self.findChildren(QWidget):
            if sip.isdeleted(child):
                continue

            if isinstance(child, Widgets.Textbox):
                child.cleanup_bpm_connection()

            if isinstance(child, Lifecycle.LoomAnimationMixin):
                Lifecycle.LoomAnimationMixin.cleanup_object(child)

            else:
                LoomEngine.ui_engine.unbind_owner(child)

    def exec(self) -> bool:
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.show()

        self.event_loop = QEventLoop()
        self.event_loop.exec()

        self.deleteLater()

        return not self.was_cancelled

    def accept(self) -> None:
        self.result = True
        self.on_ok()

    def reject(self) -> None:
        self.result = False
        self.on_cancel()