from __future__ import annotations

import re
import math
import time
import random
import weakref

from enum import (
    Enum,
    auto
)

from PyQt6.QtCore import (
    Qt,
    QRect,
    QEvent,
    QPoint,
    QSizeF,
    QRectF,
    QSize,
    QTimer,
    QObject,
    QPointF
)

from PyQt6.QtGui import (
    QPen,
    QColor,
    QBrush,
    QCursor,
    QPainter,
    QGuiApplication,
    QKeyEvent,
    QDropEvent,
    QHideEvent,
    QMouseEvent,
    QPaintEvent,
    QPainterPath,
    QDragMoveEvent,
    QDragEnterEvent
)

from PyQt6.QtWidgets import (
    QWidget,
    QCheckBox,
    QLineEdit,
    QTextEdit,
    QPushButton,
    QApplication,
    QPlainTextEdit,
    QAbstractButton,
    QAbstractSlider
)

from System.Common import Constants
from System.Services import Player

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from . import Controls

# Surface sizing

SURFACE_BUCKET_PX = 32
SURFACE_MIN_PX    = 64
SURFACE_MARGIN_PX = 8

# Cursor Modes

class CursorMode(Enum):
    NORMAL          = auto()
    POINTING_HAND   = auto()
    BUTTON_MAGNET   = auto()
    CHECKBOX_MAGNET = auto()
    TEXT_MAGNET     = auto()
    EDGE_BAR        = auto()
    SLIDER          = auto()
    TEXT            = auto()
    RESIZE_H        = auto()
    RESIZE_V        = auto()
    DRAGGABLE_VALUE = auto()
    GLYPH_HOVER     = auto()
    KEYFRAME_AIM    = auto()
    DRAG_DROP       = auto()
    FORBIDDEN       = auto()

# Animated Cursor Overlay

class AnimatedCursorOverlay(Lifecycle.LoomAnimationMixin, QWidget):
    instances_by_host:         weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
    system_cursor_hide_owners: weakref.WeakSet           = weakref.WeakSet()

    def __init__(
            self,
            host_window:      QWidget,
            magnetic_buttons: bool | None = None
        ) -> None:

        super().__init__(host_window)

        self.host_window              = host_window
        self.enabled                  = bool(Constants.current_settings.get("custom_cursor", False))
        self.magnetic_buttons         = (
            bool(magnetic_buttons)
            if magnetic_buttons is not None
            else bool(Constants.current_settings.get("cursor_magnetic_buttons", True))
        )
        self.mode                     = CursorMode.NORMAL
        self.pressed                  = False
        self.cursor_hidden            = False
        self.cursor_visible           = False
        self.locked_slider_drag       = False
        self.locked_edge_drag         = False
        self.locked_value_drag        = False
        self.external_drag_active     = False
        self.pending_slider_press     = False
        self.transition_token         = 0
        self.pulse_scale_in_next      = True
        self.pulse_mode: CursorMode | None = None
        self.fallback_pulse_active    = False

        self.cursor_update_throttled     = bool(Constants.current_settings.get("cursor_throttle_60fps", True))
        self.target_frame_interval_sec   = 1.0 / 60.0
        self.last_update_timestamp_sec   = 0.0
        self.is_update_scheduled         = False
        self.last_dirty_rectangle        = QRect()
        self.accumulated_dirty_rectangle = QRect()

        self.use_native_surface = QGuiApplication.platformName().lower() != "wayland"
        self.surface_rect       = QRect(0, 0, SURFACE_MIN_PX, SURFACE_MIN_PX)
        self.frame_center: QPointF | None = None

        self.mouse_position           = QPointF(-200.0, -200.0)
        self.previous_mouse_x         = -200.0
        self.drag_origin_position     = QPointF(0.0, 0.0)
        self.last_target_anchor       = QPointF(0.0, 0.0)
        self.last_target_size         = QSizeF(0.0, 0.0)
        self.edge_widgets: list[tuple[QWidget, int]] = []
        self.external_glyph_target    = None
        self.active_hover_widget_ref  = None

        self.throttle_timer = QTimer(self)
        self.throttle_timer.setSingleShot(True)
        self.throttle_timer.timeout.connect(self.flush_cursor_update)

        self.magnet_release_timer = QTimer(self)
        self.magnet_release_timer.setSingleShot(True)
        self.magnet_release_timer.setInterval(Constants.CURSOR_MAGNET_GAP_GRACE_MS)
        self.magnet_release_timer.timeout.connect(self.on_magnet_release_timeout)

        self.island_idle_timer = QTimer(self)
        self.island_idle_timer.setSingleShot(True)
        self.island_idle_timer.setInterval(Constants.CURSOR_ISLAND_IDLE_MS)
        self.island_idle_timer.timeout.connect(self.on_island_idle_timeout)

        self.drag_leave_timer = QTimer(self)
        self.drag_leave_timer.setSingleShot(True)
        self.drag_leave_timer.setInterval(Constants.CURSOR_DRAG_LEAVE_GRACE_MS)
        self.drag_leave_timer.timeout.connect(self.on_drag_leave_timeout)

        if self.use_native_surface:
            self.setWindowFlags(
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.NoDropShadowWindowHint
            )
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        if self.use_native_surface:
            self.setGeometry(QRect(host_window.mapToGlobal(QPoint(0, 0)), self.surface_rect.size()))

        else:
            self.surface_rect = QRect(host_window.rect())
            self.setGeometry(self.surface_rect)

        if LoomEngine.ui_engine.frames_per_second <= 0:
            LoomEngine.ui_engine.set_frames_per_second(120)

        self.bind_animation_properties()

        AnimatedCursorOverlay.instances_by_host[host_window] = self

        weak_self = weakref.ref(self)
        engine_update_callback = lambda: (
            instance.on_animation_engine_updated()
            if (instance := weak_self()) is not None
            else None
        )
        LoomEngine.ui_engine.updated.connect(engine_update_callback)
        self.destroyed.connect(
            lambda: (
                LoomEngine.ui_engine.updated.disconnect(engine_update_callback),
                AnimatedCursorOverlay.cleanup_cursor_hide_on_destroy(weak_self)
            )
        )

        Constants.current_settings.setting_changed.connect(self.on_setting_changed)
        Constants.current_settings.settings_reloaded.connect(self.apply_settings)
        Player.bpm_informer.beat_4.connect(self.on_bpm_beat)

        application = QApplication.instance()

        if application is not None:
            application.installEventFilter(self)

        if self.enabled:
            self.enable_mouse_tracking_recursive(host_window)
            self.sync_surface_visibility()

        else:
            self.hide()

    # Setup

    def bind_animation_properties(self) -> None:
        engine = LoomEngine.ui_engine
        mix    = LoomEngine.MixMode.REPLACE

        self.size_property = engine.bind(
            owner      = self,
            name       = "cursor_size",
            base_value = QSizeF(*Constants.CURSOR_NORMAL_SIZE),
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.corner_radius_property = engine.bind(
            owner      = self,
            name       = "corner_radius",
            base_value = Constants.CURSOR_NORMAL_RADIUS,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.fill_color_property = engine.bind(
            owner      = self,
            name       = "fill_color",
            base_value = QColor(*Constants.CURSOR_NORMAL_FILL),
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.stroke_color_property = engine.bind(
            owner      = self,
            name       = "stroke_color",
            base_value = QColor(*Constants.CURSOR_NORMAL_STROKE),
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.stroke_width_property = engine.bind(
            owner      = self,
            name       = "stroke_width",
            base_value = Constants.CURSOR_NORMAL_STROKE_WIDTH,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.rotation_property = engine.bind(
            owner      = self,
            name       = "rotation",
            base_value = 0.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.press_scale_property = engine.bind(
            owner      = self,
            name       = "press_scale",
            base_value = 1.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.close_scale_property = engine.bind(
            owner      = self,
            name       = "close_scale",
            base_value = 1.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.pulse_scale_property = engine.bind(
            owner      = self,
            name       = "pulse_scale",
            base_value = 1.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.snap_property = engine.bind(
            owner      = self,
            name       = "snap_blend",
            base_value = 0.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.anchor_position_property = engine.bind(
            owner      = self,
            name       = "anchor_pos",
            base_value = QPointF(0.0, 0.0),
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.vibration_property = engine.bind(
            owner      = self,
            name       = "vibration_offset",
            base_value = QPointF(0.0, 0.0),
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.opacity_property = engine.bind(
            owner      = self,
            name       = "opacity",
            base_value = 0.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.glyph_grab_property = engine.bind(
            owner      = self,
            name       = "glyph_grab",
            base_value = 0.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.aim_dots_property = engine.bind(
            owner      = self,
            name       = "aim_dots",
            base_value = 0.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.island_dot_offset_property = engine.bind(
            owner      = self,
            name       = "island_dot_offset",
            base_value = 0.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

        self.drag_lines_property = engine.bind(
            owner      = self,
            name       = "drag_lines",
            base_value = 0.0,
            mix_mode   = mix,
            on_change  = self.on_animation_tick
        )

    # Properties

    @property
    def current_mode(self) -> CursorMode:
        return self.mode

    @property
    def is_pressed(self) -> bool:
        return self.pressed

    # Public API

    def register_edge_widget(
            self,
            widget:      QWidget,
            edge_margin: int = 18
        ) -> None:

        self.edge_widgets.append((widget, edge_margin))

        if self.enabled:
            self.enable_mouse_tracking_recursive(widget)

    def set_magnetic_buttons(self, enabled: bool) -> None:
        self.magnetic_buttons = enabled

        if not self.enabled:
            return

        self.update_mode_at(
            self.mouse_position,
            self.host_window.mapToGlobal(self.mouse_position.toPoint()),
            allow_magnet_grace = False
        )

    @classmethod
    def set_external_glyph_target(
            cls,
            host_window:   QWidget,
            source:        object,
            kind:          str,
            side:          str     | None = None,
            global_anchor: QPointF | None = None,
            target_height: float          = 0.0,
            target_width:  float          = 0.0
        ) -> None:

        overlay = cls.instances_by_host.get(host_window)

        if overlay is None or not overlay.enabled:
            return

        overlay.external_glyph_target = (
            weakref.ref(source),
            kind,
            side,
            global_anchor,
            target_height,
            target_width
        )

        origin_global = QPointF(overlay.host_window.mapToGlobal(QPoint(0, 0)))
        local_pos     = QPointF(QCursor.pos()) - origin_global

        overlay.mouse_position = local_pos
        overlay.update_mode_at(local_pos, QCursor.pos(), allow_magnet_grace = False)
        overlay.request_cursor_update()

    @classmethod
    def clear_external_glyph_target(
            cls,
            host_window: QWidget,
            source:      object
        ) -> None:

        overlay = cls.instances_by_host.get(host_window)

        if overlay is None or overlay.external_glyph_target is None:
            return

        current_source = overlay.external_glyph_target[0]()

        if current_source is not source and current_source is not None:
            return

        overlay.external_glyph_target = None

        if not overlay.enabled or not overlay.cursor_visible:
            return

        global_pos    = QCursor.pos()
        origin_global = QPointF(overlay.host_window.mapToGlobal(QPoint(0, 0)))
        local_pos     = QPointF(global_pos) - origin_global

        overlay.mouse_position = local_pos
        overlay.update_mode_at(local_pos, global_pos, allow_magnet_grace = False)
        overlay.request_cursor_update()

    @classmethod
    def has_external_glyph_target(cls, host_window: QWidget | None) -> bool:
        if host_window is None:
            return False

        overlay = cls.instances_by_host.get(host_window)

        if overlay is None or not overlay.enabled:
            return False

        return overlay.external_glyph_target is not None

    # Settings Management

    def on_setting_changed(
            self,
            key:   str,
            value: object
        ) -> None:

        if key in (
            "custom_cursor",
            "cursor_magnetic_buttons",
            "cursor_throttle_60fps",
            "bpm_animations"
        ):
            self.apply_settings()

    def apply_settings(self) -> None:
        should_enable   = bool(Constants.current_settings.get("custom_cursor", False))
        should_magnet   = bool(Constants.current_settings.get("cursor_magnetic_buttons", True))
        should_throttle = bool(Constants.current_settings.get("cursor_throttle_60fps", True))

        self.set_magnetic_buttons(should_magnet)
        if should_throttle != self.cursor_update_throttled:
            self.cursor_update_throttled = should_throttle

            if should_throttle:
                self.throttle_timer.stop()
                self.is_update_scheduled = False

                if not self.accumulated_dirty_rectangle.isEmpty():
                    self.request_cursor_update()

            else:
                self.throttle_timer.stop()
                self.is_update_scheduled = not self.accumulated_dirty_rectangle.isEmpty()

        if self.enabled and self.is_pulsing_mode(self.mode):
            self.sync_pulse_animation()

        if should_enable == self.enabled:
            return

        self.enabled = should_enable

        if self.enabled:
            self.enable_overlay()
            return

        self.disable_overlay()

    def enable_overlay(self) -> None:
        self.enable_mouse_tracking_recursive(self.host_window)
        self.sync_overlay_geometry()
        self.sync_surface_visibility()

        global_pos = QCursor.pos()

        if self.host_window.isActiveWindow() and self.host_window.rect().contains(self.host_window.mapFromGlobal(global_pos)):
            origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
            local_pos           = QPointF(global_pos) - origin_global
            self.mouse_position = local_pos

            self.hide_system_cursor()
            self.set_cursor_visible(True)
            self.update_mode_at(local_pos, global_pos, allow_magnet_grace = False)

    def disable_overlay(self) -> None:
        self.throttle_timer.stop()
        self.is_update_scheduled         = False
        self.last_dirty_rectangle        = QRect()
        self.accumulated_dirty_rectangle = QRect()

        self.magnet_release_timer.stop()
        self.island_idle_timer.stop()
        self.drag_leave_timer.stop()

        self.external_glyph_target   = None
        self.active_hover_widget_ref = None
        self.locked_slider_drag      = False
        self.locked_edge_drag        = False
        self.locked_value_drag       = False
        self.external_drag_active    = False
        self.pressed                 = False
        self.pending_slider_press    = False

        self.restore_system_cursor()
        self.opacity_property.stop_targeting()
        self.opacity_property.set_base(0.0)
        self.cursor_visible = False
        self.hide()

    # System Cursor Control

    @classmethod
    def cleanup_cursor_hide_on_destroy(cls, weak_self: weakref.ref[AnimatedCursorOverlay]) -> None:
        instance = weak_self()

        if instance is not None:
            instance.restore_system_cursor()
            return

        if not cls.system_cursor_hide_owners and QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()

    def hide_system_cursor(self) -> None:
        if self.cursor_hidden:
            return

        self.cursor_hidden = True
        AnimatedCursorOverlay.system_cursor_hide_owners.add(self)

        if len(AnimatedCursorOverlay.system_cursor_hide_owners) == 1:
            QApplication.setOverrideCursor(Qt.CursorShape.BlankCursor)

    def restore_system_cursor(self) -> None:
        if not self.cursor_hidden:
            return

        self.cursor_hidden = False
        AnimatedCursorOverlay.system_cursor_hide_owners.discard(self)

        if not AnimatedCursorOverlay.system_cursor_hide_owners:
            QApplication.restoreOverrideCursor()

    def set_cursor_visible(self, visible: bool) -> None:
        self.cursor_visible = visible
        target              = 1.0 if visible else 0.0

        if abs(float(self.opacity_property.value) - target) <= 0.01:
            return

        self.opacity_property.set_target(
            value           = target,
            duration_ms     = Constants.CURSOR_VISIBILITY_FADE_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def shrink_for_window_close(self) -> None:
        self.close_scale_property.set_target(
            value           = 0.0,
            duration_ms     = Constants.CURSOR_CLOSE_SCALE_MS,
            easing_function = LoomEngine.Easing.ease_in_out_cubic
        )

    # Helpers

    def enable_mouse_tracking_recursive(self, root: QWidget) -> None:
        root.setMouseTracking(True)

        for child in root.findChildren(QWidget):
            child.setMouseTracking(True)

    def compute_cursor_center(self) -> QPointF:
        snap      = float(self.snap_property.value)
        anchor    = self.anchor_position_property.value
        vibration = self.vibration_property.value

        center = QPointF(
            self.mouse_position.x() * (1.0 - snap) + anchor.x() * snap,
            self.mouse_position.y() * (1.0 - snap) + anchor.y() * snap
        )

        if snap > 0.05:
            center += (self.mouse_position - anchor) * (Constants.CURSOR_SNAP_PULL_FACTOR * snap)

        center += vibration

        return center

    def compute_cursor_extent(self) -> tuple[QPointF, float, float] | None:
        if not self.enabled or float(self.opacity_property.value) <= 0.005:
            return None

        size         = self.size_property.value
        stroke_width = float(self.stroke_width_property.value)
        angle        = float(self.rotation_property.value)
        press_scale  = float(self.press_scale_property.value)
        pulse_scale  = float(self.pulse_scale_property.value)
        close_scale  = float(self.close_scale_property.value)

        center = self.compute_cursor_center()

        total_scale = abs(press_scale * pulse_scale * close_scale)
        width       = max(1.0, float(size.width()))
        height      = max(1.0, float(size.height()))
        half_w      = width * 0.5
        half_h      = height * 0.5

        island_offset = float(self.island_dot_offset_property.value)

        if self.mode == CursorMode.DRAGGABLE_VALUE or abs(island_offset) > 0.5:
            dot_radius = Constants.CURSOR_ISLAND_DOT_DIAMETER * 0.5
            half_w     = max(half_w, abs(island_offset) + dot_radius)
            half_h     = max(half_h, dot_radius)

        grab = float(self.glyph_grab_property.value)

        if self.mode == CursorMode.GLYPH_HOVER or grab > 0.01:
            half_w = max(half_w, width * 0.5 + 4.5 + 2.2)
            half_h = max(half_h, 4.0 * max(0.0, grab))

        dots = float(self.aim_dots_property.value)

        if self.mode == CursorMode.KEYFRAME_AIM or dots > 0.01:
            dot_extent = (width * 0.5) + (
                Constants.CURSOR_KEYFRAME_AIM_DOT_ORBIT_PX + Constants.CURSOR_KEYFRAME_AIM_DOT_RADIUS
            ) * max(0.0, dots)
            half_w     = max(half_w, dot_extent)
            half_h     = max(half_h, dot_extent)

        extent_x = (half_w + stroke_width * 0.5) * total_scale
        extent_y = (half_h + stroke_width * 0.5) * total_scale

        radians      = math.radians(angle)
        cos_angle    = abs(math.cos(radians))
        sin_angle    = abs(math.sin(radians))
        bound_half_w = extent_x * cos_angle + extent_y * sin_angle + 4.0
        bound_half_h = extent_x * sin_angle + extent_y * cos_angle + 4.0

        return center, bound_half_w, bound_half_h

    def compute_cursor_paint_rect(self) -> QRect:
        extent = self.compute_cursor_extent()

        if extent is None:
            return QRect()

        center, bound_half_w, bound_half_h = extent

        rectangle = QRectF(
            center.x() - bound_half_w,
            center.y() - bound_half_h,
            bound_half_w * 2.0,
            bound_half_h * 2.0
        ).toAlignedRect()

        return rectangle.intersected(self.host_window.rect())

    # Cursor Surface

    def sync_surface_visibility(self) -> None:
        if not self.enabled:
            return

        if not self.use_native_surface:
            self.show()
            self.raise_()
            return

        host_window = self.host_window
        should_show = host_window.isVisible() and not host_window.window().isMinimized()

        if should_show and not self.isVisible():
            self.sync_surface_geometry()
            self.show()

        elif not should_show and self.isVisible():
            self.hide()

    def sync_surface_geometry(self) -> None:
        if not self.use_native_surface:
            return

        extent = self.compute_cursor_extent()

        if extent is None:
            return

        center, half_w, half_h = extent
        bucket                 = SURFACE_BUCKET_PX
        current_size           = self.surface_rect.size()

        need_w = max(SURFACE_MIN_PX, int(math.ceil((half_w * 2.0 + SURFACE_MARGIN_PX) / bucket)) * bucket)
        need_h = max(SURFACE_MIN_PX, int(math.ceil((half_h * 2.0 + SURFACE_MARGIN_PX) / bucket)) * bucket)

        width  = need_w if (need_w > current_size.width()  or need_w <= current_size.width()  - 2 * bucket) else current_size.width()
        height = need_h if (need_h > current_size.height() or need_h <= current_size.height() - 2 * bucket) else current_size.height()

        top_left_local    = QPoint(round(center.x() - width * 0.5), round(center.y() - height * 0.5))
        self.surface_rect = QRect(top_left_local, QSize(width, height))
        self.frame_center = center

        target_geometry = QRect(self.host_window.mapToGlobal(top_left_local), QSize(width, height))

        if self.geometry() != target_geometry:
            self.setGeometry(target_geometry)

    def clear_surface(self) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.end()

    def request_cursor_update(self) -> None:
        current_rectangle = self.compute_cursor_paint_rect()
        dirty_rectangle   = (
            self.last_dirty_rectangle.united(current_rectangle)
            if not self.last_dirty_rectangle.isEmpty()
            else current_rectangle
        )

        if dirty_rectangle.isEmpty():
            return

        self.accumulated_dirty_rectangle = (
            self.accumulated_dirty_rectangle.united(dirty_rectangle)
            if not self.accumulated_dirty_rectangle.isEmpty()
            else dirty_rectangle
        )

        if not self.cursor_update_throttled:
            self.is_update_scheduled = True
            return

        if self.is_update_scheduled:
            return

        current_timestamp_sec = time.perf_counter()
        elapsed_sec           = current_timestamp_sec - self.last_update_timestamp_sec

        if elapsed_sec >= self.target_frame_interval_sec:
            self.flush_cursor_update()
            return

        delay_ms = max(1, int((self.target_frame_interval_sec - elapsed_sec) * 1000.0))

        self.is_update_scheduled = True
        self.throttle_timer.start(delay_ms)

    def on_animation_engine_updated(self) -> None:
        if self.cursor_update_throttled or not self.is_update_scheduled:
            return

        self.flush_cursor_update()

    def flush_cursor_update(self) -> None:
        self.is_update_scheduled       = False
        self.last_update_timestamp_sec = time.perf_counter()

        if self.accumulated_dirty_rectangle.isEmpty():
            return

        dirty_rectangle                  = self.accumulated_dirty_rectangle
        self.accumulated_dirty_rectangle = QRect()

        if self.use_native_surface:
            self.sync_surface_geometry()
            self.update()
            return

        self.update(dirty_rectangle)

    @staticmethod
    def is_cursor_suppressed(widget: QWidget) -> bool:
        current: QWidget | None = widget

        while current is not None:
            if current.property("disable_custom_cursor"):
                return True

            current = current.parentWidget()

        return False

    @staticmethod
    def extract_border_radius(widget: QWidget) -> float:
        custom_radius = widget.property("cursor_border_radius")

        if custom_radius is not None:
            try:
                return float(custom_radius)

            except (ValueError, TypeError):
                pass

        current: QWidget | None = widget
        depth                   = 0

        while current is not None and depth < 2:
            stylesheet = current.styleSheet()

            if stylesheet:
                match = re.search(r"border-radius\s*:\s*(\d+(?:\.\d+)?)px", stylesheet)

                if match:
                    return float(match.group(1))

            current = current.parentWidget()
            depth  += 1

        return min(12.0, float(widget.height()) * 0.28)

    def current_visual_center(self) -> QPointF:
        snap   = float(self.snap_property.value)
        anchor = self.anchor_position_property.value
        center = QPointF(
            self.mouse_position.x() * (1.0 - snap) + anchor.x() * snap,
            self.mouse_position.y() * (1.0 - snap) + anchor.y() * snap
        )

        if snap > 0.05:
            center += (self.mouse_position - anchor) * (Constants.CURSOR_SNAP_PULL_FACTOR * snap)

        return center

    def sync_overlay_geometry(self) -> None:
        if self.use_native_surface:
            self.sync_surface_geometry()
            return

        target_rect = self.host_window.rect()

        if self.geometry() != target_rect:
            self.last_dirty_rectangle = QRect(self.rect())
            self.setGeometry(target_rect)
            self.raise_()

        self.surface_rect = QRect(target_rect)

    # Beat Pulsing

    @staticmethod
    def is_pulsing_mode(mode: CursorMode) -> bool:
        return mode in (
            CursorMode.SLIDER,
            CursorMode.CHECKBOX_MAGNET,
            CursorMode.GLYPH_HOVER
        )

    @staticmethod
    def pulse_peak_for(mode: CursorMode) -> float:
        peaks = {
            CursorMode.SLIDER:          Constants.CURSOR_SLIDER_PULSE_PEAK,
            CursorMode.CHECKBOX_MAGNET: Constants.CURSOR_CHECKBOX_PULSE_PEAK,
            CursorMode.GLYPH_HOVER:     Constants.CURSOR_GLYPH_PULSE_PEAK
        }

        return peaks.get(mode, 1.18)

    def trigger_single_beat_pulse(self) -> None:
        if not Constants.current_settings.get("bpm_animations", True):
            return

        target_scale = (
            self.pulse_peak_for(self.mode)
            if self.pulse_scale_in_next
            else 1.0
        )
        self.pulse_scale_in_next = not self.pulse_scale_in_next
        interval_ms              = Player.bpm_informer.get_interval(4)
        pulse_duration_ms        = max(
            1,
            int(interval_ms * Constants.CURSOR_BEAT_PULSE_DURATION_RATIO)
        )
        self.fallback_pulse_active = False

        self.pulse_scale_property.play_curve(
            keyframes                  = [
                (0.0, float(self.pulse_scale_property.value)),
                (1.0, target_scale)
            ],
            duration_ms                = pulse_duration_ms,
            easing_function            = LoomEngine.Easing.ease_in_out_sine,
            multiply_duration_by_speed = False,
            tag                        = "beat_pulse"
        )

    def sync_pulse_animation(self) -> None:
        mode_changed = self.pulse_mode != self.mode

        if mode_changed:
            self.pulse_scale_property.stop(tag = "beat_pulse")
            self.pulse_mode = self.mode
            self.pulse_scale_in_next = True
            self.fallback_pulse_active = False
            self.pulse_scale_property.set_base(1.0)

        if not Constants.current_settings.get("bpm_animations", True):
            self.pulse_scale_property.stop(tag = "beat_pulse")
            self.pulse_scale_in_next = True
            self.fallback_pulse_active = False
            self.pulse_scale_property.set_target(
                value           = 1.0,
                duration_ms     = Constants.CURSOR_SLIDER_PULSE_EXIT_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            return

        if Player.bpm_informer.timer.isActive():
            if self.fallback_pulse_active:
                self.pulse_scale_property.stop(tag = "beat_pulse")
                self.pulse_scale_property.set_base(1.0)
                self.fallback_pulse_active = False

            return

        self.pulse_scale_property.stop(tag = "beat_pulse")
        peak = self.pulse_peak_for(self.mode)
        interval_ms       = Player.bpm_informer.get_interval(4)
        pulse_duration_ms = max(
            1,
            int(interval_ms * Constants.CURSOR_BEAT_PULSE_DURATION_RATIO)
        )

        self.pulse_scale_property.set_base(1.0)
        self.pulse_scale_property.play_timeline(
            moments                    = [
                (0, 1.0),
                (pulse_duration_ms, peak),
                (interval_ms, peak),
                (interval_ms + pulse_duration_ms, 1.0),
                (interval_ms * 2, 1.0)
            ],
            easing_function            = LoomEngine.Easing.ease_in_out_sine,
            multiply_duration_by_speed = False,
            loop                       = True,
            tag                        = "beat_pulse"
        )
        self.fallback_pulse_active = True

    def on_bpm_beat(self) -> None:
        if not self.enabled or not self.cursor_visible:
            return

        if not Constants.current_settings.get("bpm_animations", True):
            return

        if not self.is_pulsing_mode(self.mode):
            return

        self.trigger_single_beat_pulse()

    # Target Detection

    def resolve_external_glyph_target(self) -> tuple[str, QPointF | None, QSizeF | None] | None:
        if self.external_glyph_target is None:
            return None

        source_ref, kind, _, global_anchor, target_height, target_width = self.external_glyph_target
        source                                                          = source_ref()

        if source is None:
            self.external_glyph_target = None
            return None

        if kind == "edge" and global_anchor is not None:
            origin_global = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
            local_anchor  = global_anchor - origin_global
            target_size   = QSizeF(target_width, max(4.0, target_height))

            return "edge", local_anchor, target_size

        if kind == "body" and global_anchor is not None:
            origin_global = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
            local_anchor  = global_anchor - origin_global
            square_side = max(1.0, target_height + Constants.CURSOR_GLYPH_VERTICAL_PADDING_PX)

            return "body", local_anchor, QSizeF(square_side, square_side)

        return kind, None, None

    def detect_edge_target(self, local_pos: QPointF) -> tuple[QPointF, QSizeF] | None:
        best_match: tuple[float, QPointF, float] | None = None
        origin_global                                   = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))

        for widget, margin in self.edge_widgets:
            if not widget.isVisible():
                continue

            top_left      = QPointF(widget.mapToGlobal(QPoint(0, 0))) - origin_global
            widget_width  = float(widget.width())
            widget_height = float(widget.height())

            if not (top_left.y() - 6.0 <= local_pos.y() <= top_left.y() + widget_height + 6.0):
                continue

            left_x   = top_left.x()
            right_x  = top_left.x() + widget_width
            center_y = top_left.y() + widget_height * 0.5

            distance_left  = abs(local_pos.x() - left_x)
            distance_right = abs(local_pos.x() - right_x)

            if distance_left <= margin and (best_match is None or distance_left < best_match[0]):
                best_match = (distance_left, QPointF(left_x, center_y), widget_height)

            if distance_right <= margin and (best_match is None or distance_right < best_match[0]):
                best_match = (distance_right, QPointF(right_x, center_y), widget_height)

        if best_match is None:
            return None

        _, anchor, height = best_match

        return anchor, QSizeF(Constants.CURSOR_EDGE_BAR_WIDTH, height)

    def find_semantic_target(
            self,
            global_pos:   QPoint,
            event_widget: QWidget | None = None
        ) -> tuple[CursorMode, QWidget | None]:

        if event_widget is not None and event_widget is not self and not self.pressed:
            widget = event_widget

        else:
            widget = QApplication.widgetAt(global_pos)

        if widget is None or (not self.host_window.isAncestorOf(widget) and widget is not self.host_window):
            return CursorMode.NORMAL, None

        current: QWidget | None = widget

        while current is not None and current is not self.host_window:
            if not current.isEnabled() or current.cursor().shape() == Qt.CursorShape.ForbiddenCursor:
                return CursorMode.FORBIDDEN, current

            if isinstance(current, (QLineEdit, QTextEdit, QPlainTextEdit)):
                if current.hasFocus():
                    return CursorMode.TEXT_MAGNET, current

                return CursorMode.TEXT, current

            if isinstance(current, QCheckBox):
                return CursorMode.CHECKBOX_MAGNET, current

            if isinstance(current, QPushButton):
                if self.magnetic_buttons:
                    return CursorMode.BUTTON_MAGNET, current

                return CursorMode.POINTING_HAND, current

            if isinstance(current, QAbstractButton):
                if self.magnetic_buttons:
                    return CursorMode.BUTTON_MAGNET, current

                return CursorMode.POINTING_HAND, current

            if isinstance(current, QAbstractSlider):
                return CursorMode.SLIDER, current

            if isinstance(current, Controls.CycleButton):
                if self.magnetic_buttons:
                    return CursorMode.BUTTON_MAGNET, current

                return CursorMode.POINTING_HAND, current

            if isinstance(current, Controls.DraggableValueControl):
                return CursorMode.DRAGGABLE_VALUE, current

            cursor_shape = current.cursor().shape()

            if cursor_shape == Qt.CursorShape.IBeamCursor:
                return CursorMode.TEXT, current

            if not current.property("suppress_size_cursor"):
                if cursor_shape in (Qt.CursorShape.SizeHorCursor, Qt.CursorShape.SplitHCursor):
                    return CursorMode.RESIZE_H, current

                if cursor_shape in (Qt.CursorShape.SizeVerCursor, Qt.CursorShape.SplitVCursor):
                    return CursorMode.RESIZE_V, current

            if cursor_shape == Qt.CursorShape.PointingHandCursor:
                return CursorMode.POINTING_HAND, current

            current = current.parentWidget()

        return CursorMode.NORMAL, widget

    # Mode Updates

    def on_magnet_release_timeout(self) -> None:
        if not self.enabled or self.pressed:
            return

        if self.mode not in (CursorMode.BUTTON_MAGNET, CursorMode.TEXT_MAGNET, CursorMode.CHECKBOX_MAGNET):
            return

        global_pos    = QCursor.pos()
        origin_global = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        local_pos     = QPointF(global_pos) - origin_global

        self.mouse_position = local_pos
        self.update_mode_at(local_pos, global_pos, allow_magnet_grace = False)
        self.request_cursor_update()

    def on_island_idle_timeout(self) -> None:
        if self.pressed or self.mode != CursorMode.DRAGGABLE_VALUE:
            return

        self.island_dot_offset_property.set_target(
            value           = 0.0,
            duration_ms     = Constants.CURSOR_ISLAND_RETURN_MS,
            easing_function = LoomEngine.Easing.ease_out_back
        )

    def on_drag_leave_timeout(self) -> None:
        if not self.external_drag_active:
            return

        self.external_drag_active = False

        if not self.enabled:
            return

        self.restore_system_cursor()
        self.set_cursor_visible(False)
        self.transition_to(CursorMode.NORMAL)

    def update_island_offset_on_move(self, local_pos: QPointF) -> None:
        if self.mode != CursorMode.DRAGGABLE_VALUE:
            return

        if self.pressed and self.locked_value_drag:
            self.island_idle_timer.stop()
            delta_x       = local_pos.x() - self.drag_origin_position.x()
            target_offset = Constants.CURSOR_ISLAND_MAX_OFFSET_PX * math.tanh(delta_x / 24.0)

            self.island_dot_offset_property.set_target(
                value           = target_offset,
                duration_ms     = Constants.CURSOR_ISLAND_TRACK_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            return

        velocity_x = local_pos.x() - self.previous_mouse_x

        if abs(velocity_x) <= 0.6:
            return

        limit         = Constants.CURSOR_ISLAND_HOVER_OFFSET_PX
        hover_offset  = max(-limit, min(limit, velocity_x * 1.45))

        self.island_dot_offset_property.set_target(
            value           = hover_offset,
            duration_ms     = Constants.CURSOR_ISLAND_HOVER_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        self.island_idle_timer.start()

    def update_snap_target(
            self,
            local_pos:      QPointF,
            target_mode:    CursorMode,
            target_anchor:  QPointF,
            target_size:    QSizeF,
            target_radius:  float | None = None,
            snap_duration:  int          = Constants.CURSOR_MAGNET_SNAP_DURATION_MS,
            glide_duration: int          = Constants.CURSOR_MAGNET_GLIDE_DURATION_MS,
            immediate:      bool         = False
        ) -> None:

        self.magnet_release_timer.stop()

        if self.mode != target_mode:
            start_anchor = self.current_visual_center() if float(self.snap_property.value) > 0.01 else local_pos
            self.anchor_position_property.set_base(start_anchor)
            self.anchor_position_property.set_target(
                value           = target_anchor,
                duration_ms     = snap_duration,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            self.last_target_anchor = target_anchor
            self.last_target_size   = QSizeF(target_size)
            self.transition_to(target_mode, target_size = target_size, target_radius = target_radius)
            return

        if immediate:
            self.last_target_anchor = target_anchor
            self.last_target_size   = QSizeF(target_size)
            self.anchor_position_property.stop_targeting()
            self.anchor_position_property.set_base(target_anchor)
            self.size_property.stop_targeting()
            self.size_property.set_base(target_size)
            return

        distance = math.hypot(
            target_anchor.x() - self.last_target_anchor.x(),
            target_anchor.y() - self.last_target_anchor.y()
        )
        size_changed = (
            abs(target_size.width() - self.last_target_size.width()) > 0.5 or
            abs(target_size.height() - self.last_target_size.height()) > 0.5
        )

        if distance <= 1.0 and not size_changed:
            return

        self.last_target_anchor = target_anchor
        self.last_target_size   = QSizeF(target_size)

        self.anchor_position_property.set_target(
            value           = target_anchor,
            duration_ms     = glide_duration,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        self.size_property.set_target(
            value           = target_size,
            duration_ms     = glide_duration,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        if target_radius is not None:
            self.corner_radius_property.set_target(
                value           = target_radius,
                duration_ms     = glide_duration,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

    def resolve_checkbox_geometry(self, widget: QWidget) -> tuple[QPointF, QSizeF, float]:
        origin_global = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        widget_origin = QPointF(widget.mapToGlobal(QPoint(0, 0))) - origin_global
        padding       = Constants.CURSOR_CHECKBOX_PADDING

        if callable(getattr(widget, "layout_rects", None)):
            indicator_rect, _ = widget.layout_rects()
            target_anchor     = widget_origin + indicator_rect.center()
            target_size       = QSizeF(indicator_rect.width() + padding, indicator_rect.height() + padding)

            return target_anchor, target_size, Constants.CURSOR_CHECKBOX_RADIUS

        indicator_side = 17.0
        target_anchor  = QPointF(widget_origin.x() + indicator_side * 0.5, widget_origin.y() + widget.height() * 0.5)
        target_size    = QSizeF(indicator_side + padding, indicator_side + padding)

        return target_anchor, target_size, Constants.CURSOR_CHECKBOX_RADIUS

    def update_mode_at(
            self,
            local_pos:          QPointF,
            global_pos:         QPoint,
            event_widget:       QWidget | None = None,
            allow_magnet_grace: bool           = True
        ) -> None:

        if self.external_drag_active:
            if self.mode != CursorMode.DRAG_DROP:
                self.transition_to(CursorMode.DRAG_DROP)

            return

        if self.locked_slider_drag or self.locked_value_drag:
            return

        glyph_target = self.resolve_external_glyph_target()

        if glyph_target is not None:
            kind, target_anchor, target_size = glyph_target
            self.active_hover_widget_ref     = None

            if kind == "edge" and target_anchor is not None and target_size is not None:
                self.update_snap_target(
                    local_pos      = local_pos,
                    target_mode    = CursorMode.EDGE_BAR,
                    target_anchor  = target_anchor,
                    target_size    = target_size,
                    snap_duration  = Constants.CURSOR_EDGE_SNAP_DURATION_MS,
                    glide_duration = Constants.CURSOR_EDGE_GLIDE_DURATION_MS,
                    immediate      = self.locked_edge_drag
                )
                return

            desired_mode = CursorMode.KEYFRAME_AIM if kind == "aim" else CursorMode.GLYPH_HOVER

            if kind == "body" and target_anchor is not None and target_size is not None:
                self.update_snap_target(
                    local_pos      = local_pos,
                    target_mode    = CursorMode.GLYPH_HOVER,
                    target_anchor  = QPointF(local_pos.x(), target_anchor.y()),
                    target_size    = target_size,
                    target_radius  = Constants.CURSOR_SLIDER_RADIUS,
                    snap_duration  = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS,
                    glide_duration = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS
                )

            elif desired_mode == CursorMode.GLYPH_HOVER:
                self.transition_to(desired_mode)

            elif self.mode != desired_mode:
                self.transition_to(desired_mode)

            return

        edge_hit = self.detect_edge_target(local_pos)

        if edge_hit is not None:
            target_anchor, target_size   = edge_hit
            self.active_hover_widget_ref = None

            self.update_snap_target(
                local_pos      = local_pos,
                target_mode    = CursorMode.EDGE_BAR,
                target_anchor  = target_anchor,
                target_size    = target_size,
                snap_duration  = Constants.CURSOR_EDGE_SNAP_DURATION_MS,
                glide_duration = Constants.CURSOR_EDGE_GLIDE_DURATION_MS
            )
            return

        target_mode, target_widget = self.find_semantic_target(global_pos, event_widget)

        if target_mode == CursorMode.CHECKBOX_MAGNET and target_widget is not None:
            self.active_hover_widget_ref               = weakref.ref(target_widget)
            target_anchor, target_size, target_radius  = self.resolve_checkbox_geometry(target_widget)

            self.update_snap_target(
                local_pos      = local_pos,
                target_mode    = CursorMode.CHECKBOX_MAGNET,
                target_anchor  = target_anchor,
                target_size    = target_size,
                target_radius  = target_radius,
                snap_duration  = Constants.CURSOR_MAGNET_SNAP_DURATION_MS,
                glide_duration = Constants.CURSOR_MAGNET_GLIDE_DURATION_MS
            )
            return

        if target_mode in (CursorMode.BUTTON_MAGNET, CursorMode.TEXT_MAGNET) and target_widget is not None:
            self.active_hover_widget_ref = weakref.ref(target_widget)
            origin_global                = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
            element_origin               = QPointF(target_widget.mapToGlobal(QPoint(0, 0))) - origin_global
            element_width                = float(target_widget.width())
            element_height               = float(target_widget.height())
            target_anchor                = QPointF(
                element_origin.x() + element_width * 0.5,
                element_origin.y() + element_height * 0.5
            )

            if target_mode == CursorMode.BUTTON_MAGNET:
                padding       = Constants.CURSOR_BUTTON_PADDING
                target_size   = QSizeF(element_width + padding, element_height + padding)
                target_radius = self.extract_border_radius(target_widget) + padding * 0.5

            else:
                target_size   = QSizeF(element_width, element_height)
                target_radius = self.extract_border_radius(target_widget)

            self.update_snap_target(
                local_pos      = local_pos,
                target_mode    = target_mode,
                target_anchor  = target_anchor,
                target_size    = target_size,
                target_radius  = target_radius,
                snap_duration  = Constants.CURSOR_MAGNET_SNAP_DURATION_MS,
                glide_duration = Constants.CURSOR_MAGNET_GLIDE_DURATION_MS
            )
            return

        if (
            allow_magnet_grace and
            not self.pressed and
            self.mode in (CursorMode.BUTTON_MAGNET, CursorMode.TEXT_MAGNET, CursorMode.CHECKBOX_MAGNET) and
            target_mode == CursorMode.NORMAL
        ):
            if not self.magnet_release_timer.isActive():
                self.magnet_release_timer.start()

            return

        self.magnet_release_timer.stop()
        self.active_hover_widget_ref = weakref.ref(target_widget) if target_widget is not None and target_mode != CursorMode.NORMAL else None

        if self.mode != target_mode:
            self.transition_to(target_mode)

    # Mode Transitions

    def pressed_scale_for(self, mode: CursorMode) -> float:
        scales = {
            CursorMode.NORMAL:          Constants.CURSOR_NORMAL_PRESS_SCALE,
            CursorMode.POINTING_HAND:   Constants.CURSOR_DIAMOND_PRESS_SCALE,
            CursorMode.EDGE_BAR:        Constants.CURSOR_EDGE_BAR_PRESS_SCALE,
            CursorMode.SLIDER:          Constants.CURSOR_SLIDER_PRESS_SCALE,
            CursorMode.TEXT:            Constants.CURSOR_TEXT_PRESS_SCALE,
            CursorMode.BUTTON_MAGNET:   Constants.CURSOR_BUTTON_AURA_PRESS_SCALE,
            CursorMode.CHECKBOX_MAGNET: Constants.CURSOR_CHECKBOX_PRESS_SCALE,
            CursorMode.TEXT_MAGNET:     Constants.CURSOR_TEXT_MAGNET_PRESS_SCALE,
            CursorMode.RESIZE_H:        Constants.CURSOR_RESIZE_PRESS_SCALE,
            CursorMode.RESIZE_V:        Constants.CURSOR_RESIZE_PRESS_SCALE,
            CursorMode.DRAGGABLE_VALUE: Constants.CURSOR_RESIZE_PRESS_SCALE,
            CursorMode.GLYPH_HOVER:     Constants.CURSOR_GLYPH_HOVER_PRESS_SCALE,
            CursorMode.KEYFRAME_AIM:    Constants.CURSOR_KEYFRAME_AIM_PRESS_SCALE,
            CursorMode.DRAG_DROP:       Constants.CURSOR_DRAG_DROP_PRESS_SCALE,
            CursorMode.FORBIDDEN:       Constants.CURSOR_FORBIDDEN_PRESS_SCALE
        }

        return scales.get(mode, 0.8)

    def resolve_settled_rotation(
            self,
            current_angle: float,
            new_mode:      CursorMode,
            old_mode:      CursorMode
        ) -> float:

        if new_mode in (CursorMode.NORMAL, CursorMode.GLYPH_HOVER) and old_mode in (CursorMode.FORBIDDEN, CursorMode.KEYFRAME_AIM):
            return current_angle

        if new_mode in (CursorMode.NORMAL, CursorMode.SLIDER, CursorMode.CHECKBOX_MAGNET, CursorMode.GLYPH_HOVER):
            return round(current_angle / 90.0) * 90.0

        return round(current_angle / 180.0) * 180.0

    def settle_rotation_for_mode(
            self,
            new_mode: CursorMode,
            old_mode: CursorMode,
            token:    int
        ) -> None:

        current_angle = float(self.rotation_property.value) % 360.0
        target_angle  = self.resolve_settled_rotation(current_angle, new_mode, old_mode)

        if abs(target_angle - current_angle) < 0.01:
            self.rotation_property.set_base(0.0)
            return

        self.rotation_property.set_base(current_angle)
        self.rotation_property.play_curve(
            keyframes                  = [(0.0, current_angle), (1.0, target_angle)],
            duration_ms                = Constants.CURSOR_ROTATION_SETTLE_MS,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = lambda: self.on_rotation_settled(token),
            tag                        = "rotation_settle"
        )

    def on_rotation_settled(self, token: int) -> None:
        if token != self.transition_token:
            return

        if self.mode in (CursorMode.POINTING_HAND, CursorMode.FORBIDDEN, CursorMode.KEYFRAME_AIM):
            return

        self.rotation_property.set_base(0.0)

    def apply_shape_targets(
            self,
            snap:         float,
            size:         QSizeF,
            radius:       float,
            fill_color:   QColor,
            stroke_color: QColor,
            stroke_width: float,
            duration:     int
        ) -> None:

        easing = LoomEngine.Easing.ease_out_cubic

        self.snap_property.set_target(snap, duration_ms = duration, easing_function = easing)
        self.size_property.set_target(size, duration_ms = duration, easing_function = easing)
        self.corner_radius_property.set_target(radius, duration_ms = duration, easing_function = easing)
        self.fill_color_property.set_target(fill_color, duration_ms = duration, easing_function = easing)
        self.stroke_color_property.set_target(stroke_color, duration_ms = duration, easing_function = easing)
        self.stroke_width_property.set_target(stroke_width, duration_ms = duration, easing_function = easing)

    def transition_to(
            self,
            new_mode:      CursorMode,
            target_size:   QSizeF | None = None,
            target_radius: float  | None = None
        ) -> None:

        old_mode               = self.mode
        self.mode              = new_mode
        self.transition_token += 1
        token                  = self.transition_token
        easing                 = LoomEngine.Easing.ease_out_cubic
        duration               = Constants.CURSOR_MORPH_DURATION_MS

        if old_mode == CursorMode.POINTING_HAND and new_mode != CursorMode.POINTING_HAND:
            self.rotation_property.stop(tag = "diamond_spin")
            self.rotation_property.stop(tag = "diamond_morph")

        if old_mode == CursorMode.FORBIDDEN and new_mode != CursorMode.FORBIDDEN:
            self.rotation_property.stop(tag = "forbidden_spin")

        if old_mode == CursorMode.KEYFRAME_AIM and new_mode != CursorMode.KEYFRAME_AIM:
            self.rotation_property.stop(tag = "aim_spin")
            self.aim_dots_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_KEYFRAME_AIM_DOTS_IN_MS,
                easing_function = easing
            )

        if old_mode == CursorMode.GLYPH_HOVER and new_mode != CursorMode.GLYPH_HOVER:
            self.glyph_grab_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_GLYPH_GRAB_OUT_MS,
                easing_function = easing
            )

        if old_mode == CursorMode.DRAGGABLE_VALUE and new_mode != CursorMode.DRAGGABLE_VALUE:
            self.island_idle_timer.stop()
            self.island_dot_offset_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_ISLAND_RETURN_MS,
                easing_function = easing
            )

        if old_mode == CursorMode.DRAG_DROP and new_mode != CursorMode.DRAG_DROP:
            self.drag_lines_property.stop(tag = "drag_lines")
            self.drag_lines_property.set_base(0.0)

        if self.is_pulsing_mode(old_mode) and not self.is_pulsing_mode(new_mode):
            self.pulse_scale_property.stop(tag = "beat_pulse")
            self.pulse_mode = None
            self.pulse_scale_in_next = True
            self.fallback_pulse_active = False
            self.pulse_scale_property.set_target(
                value           = 1.0,
                duration_ms     = Constants.CURSOR_SLIDER_PULSE_EXIT_MS,
                easing_function = easing
            )
            self.pending_slider_press = False

        if self.pressed and new_mode != CursorMode.SLIDER:
            self.press_scale_property.set_target(
                value           = self.pressed_scale_for(new_mode),
                duration_ms     = Constants.CURSOR_MODE_SWITCH_PRESS_DURATION_MS,
                easing_function = easing
            )

        if new_mode == CursorMode.NORMAL:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_NORMAL_SIZE),
                radius       = Constants.CURSOR_NORMAL_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_NORMAL_FILL),
                stroke_color = QColor(*Constants.CURSOR_NORMAL_STROKE),
                stroke_width = Constants.CURSOR_NORMAL_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)

        elif new_mode == CursorMode.POINTING_HAND:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_DIAMOND_SIZE),
                radius       = Constants.CURSOR_DIAMOND_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_DIAMOND_FILL),
                stroke_color = QColor(*Constants.CURSOR_DIAMOND_STROKE),
                stroke_width = Constants.CURSOR_DIAMOND_STROKE_WIDTH,
                duration     = duration
            )

            current_angle        = float(self.rotation_property.value) % 360.0
            target_diamond_angle = round((current_angle - 45.0) / 90.0) * 90.0 + 45.0

            self.rotation_property.set_base(current_angle)
            self.rotation_property.play_curve(
                keyframes       = [(0.0, current_angle), (1.0, target_diamond_angle)],
                duration_ms     = duration,
                easing_function = easing,
                finished        = lambda angle = target_diamond_angle, active_token = token: self.start_diamond_spin(angle, active_token),
                snap_to_start   = False,
                loop            = False,
                tag             = "diamond_morph"
            )

        elif new_mode == CursorMode.BUTTON_MAGNET:
            self.apply_shape_targets(
                snap         = 1.0,
                size         = target_size if target_size is not None else self.size_property.value,
                radius       = target_radius if target_radius is not None else float(self.corner_radius_property.value),
                fill_color   = QColor(*Constants.CURSOR_BUTTON_AURA_FILL),
                stroke_color = QColor(*Constants.CURSOR_BUTTON_AURA_STROKE),
                stroke_width = Constants.CURSOR_BUTTON_AURA_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)

        elif new_mode == CursorMode.CHECKBOX_MAGNET:
            self.apply_shape_targets(
                snap         = 1.0,
                size         = target_size if target_size is not None else self.size_property.value,
                radius       = target_radius if target_radius is not None else Constants.CURSOR_CHECKBOX_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_CHECKBOX_FILL),
                stroke_color = QColor(*Constants.CURSOR_CHECKBOX_STROKE),
                stroke_width = Constants.CURSOR_CHECKBOX_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)
            self.sync_pulse_animation()

        elif new_mode == CursorMode.TEXT_MAGNET:
            self.apply_shape_targets(
                snap         = 1.0,
                size         = target_size if target_size is not None else self.size_property.value,
                radius       = target_radius if target_radius is not None else float(self.corner_radius_property.value),
                fill_color   = QColor(*Constants.CURSOR_TEXT_MAGNET_FILL),
                stroke_color = QColor(*Constants.CURSOR_TEXT_MAGNET_STROKE),
                stroke_width = Constants.CURSOR_TEXT_MAGNET_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)

        elif new_mode == CursorMode.EDGE_BAR:
            self.apply_shape_targets(
                snap         = 1.0,
                size         = target_size if target_size is not None else self.size_property.value,
                radius       = Constants.CURSOR_EDGE_BAR_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_EDGE_BAR_FILL),
                stroke_color = QColor(*Constants.CURSOR_EDGE_BAR_STROKE),
                stroke_width = Constants.CURSOR_EDGE_BAR_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)

        elif new_mode == CursorMode.SLIDER:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_SLIDER_SIZE),
                radius       = Constants.CURSOR_SLIDER_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_SLIDER_FILL),
                stroke_color = QColor(*Constants.CURSOR_SLIDER_STROKE),
                stroke_width = Constants.CURSOR_SLIDER_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)
            self.sync_pulse_animation()

        elif new_mode == CursorMode.TEXT:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_TEXT_SIZE),
                radius       = Constants.CURSOR_TEXT_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_TEXT_FILL),
                stroke_color = QColor(*Constants.CURSOR_TEXT_STROKE),
                stroke_width = Constants.CURSOR_TEXT_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)

        elif new_mode in (CursorMode.RESIZE_H, CursorMode.RESIZE_V, CursorMode.DRAGGABLE_VALUE):
            resolved_size = (
                QSizeF(*Constants.CURSOR_RESIZE_V_SIZE)
                if new_mode == CursorMode.RESIZE_V
                else QSizeF(*Constants.CURSOR_RESIZE_H_SIZE)
            )
            self.apply_shape_targets(
                snap         = 0.0,
                size         = resolved_size,
                radius       = Constants.CURSOR_RESIZE_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_RESIZE_FILL),
                stroke_color = QColor(*Constants.CURSOR_RESIZE_STROKE),
                stroke_width = Constants.CURSOR_RESIZE_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)

        elif new_mode == CursorMode.GLYPH_HOVER:
            self.apply_shape_targets(
                snap         = 1.0,
                size         = target_size if target_size is not None else QSizeF(*Constants.CURSOR_SLIDER_SIZE),
                radius       = target_radius if target_radius is not None else Constants.CURSOR_SLIDER_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_GLYPH_HOVER_FILL),
                stroke_color = QColor(*Constants.CURSOR_GLYPH_HOVER_STROKE),
                stroke_width = Constants.CURSOR_GLYPH_HOVER_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)
            self.sync_pulse_animation()

        elif new_mode == CursorMode.KEYFRAME_AIM:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_KEYFRAME_AIM_SIZE),
                radius       = Constants.CURSOR_KEYFRAME_AIM_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_KEYFRAME_AIM_FILL),
                stroke_color = QColor(*Constants.CURSOR_KEYFRAME_AIM_STROKE),
                stroke_width = Constants.CURSOR_KEYFRAME_AIM_STROKE_WIDTH,
                duration     = duration
            )

            self.aim_dots_property.set_target(
                value           = 1.0,
                duration_ms     = Constants.CURSOR_KEYFRAME_AIM_DOTS_IN_MS,
                easing_function = LoomEngine.Easing.ease_out_back
            )

            current_angle = float(self.rotation_property.value) % 360.0
            self.rotation_property.set_base(current_angle)
            self.rotation_property.play_curve(
                keyframes       = [(0.0, current_angle), (1.0, current_angle + 360.0)],
                duration_ms     = Constants.CURSOR_KEYFRAME_AIM_SPIN_MS,
                easing_function = LoomEngine.Easing.linear,
                snap_to_start   = False,
                loop            = True,
                tag             = "aim_spin"
            )

        elif new_mode == CursorMode.DRAG_DROP:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_DRAG_DROP_SIZE),
                radius       = Constants.CURSOR_DRAG_DROP_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_DRAG_DROP_FILL),
                stroke_color = QColor(*Constants.CURSOR_DRAG_DROP_STROKE),
                stroke_width = Constants.CURSOR_DRAG_DROP_STROKE_WIDTH,
                duration     = duration
            )
            self.settle_rotation_for_mode(new_mode, old_mode, token)

            self.drag_lines_property.set_base(0.0)
            self.drag_lines_property.play_curve(
                keyframes       = [(0.0, 0.0), (1.0, 1.0)],
                duration_ms     = Constants.CURSOR_DRAG_DROP_LINES_MS,
                easing_function = LoomEngine.Easing.linear,
                loop            = True,
                tag             = "drag_lines"
            )

        elif new_mode == CursorMode.FORBIDDEN:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_FORBIDDEN_SIZE),
                radius       = Constants.CURSOR_FORBIDDEN_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_FORBIDDEN_COLOR),
                stroke_color = QColor(0, 0, 0, 0),
                stroke_width = 0.0,
                duration     = duration
            )

            current_angle = float(self.rotation_property.value) % 360.0
            self.rotation_property.set_base(current_angle)
            self.rotation_property.play_curve(
                keyframes       = [(0.0, current_angle), (1.0, current_angle + 360.0)],
                duration_ms     = Constants.CURSOR_FORBIDDEN_SPIN_MS,
                easing_function = LoomEngine.Easing.linear,
                snap_to_start   = False,
                loop            = True,
                tag             = "forbidden_spin"
            )

    # Animation Callbacks & Effects

    def on_animation_tick(self, value: object) -> None:
        if self.active_hover_widget_ref is not None:
            hover_widget = self.active_hover_widget_ref()

            if hover_widget is None or not hover_widget.isVisible():
                self.active_hover_widget_ref = None
                self.magnet_release_timer.stop()
                self.update_mode_at(self.mouse_position, QCursor.pos(), allow_magnet_grace = False)

        if self.pending_slider_press and self.mode == CursorMode.SLIDER:
            track = LoomEngine.ui_engine.tracks.get(self.pulse_scale_property.key)

            if track:
                clip = next((item for item in track.clips if item.tag == "beat_pulse"), None)

                if clip and clip.duration_ms > 0:
                    progress = (clip.elapsed_ms % clip.duration_ms) / clip.duration_ms

                    if progress >= 0.25:
                        self.pending_slider_press = False
                        self.press_scale_property.set_target(
                            value           = Constants.CURSOR_SLIDER_PRESS_SCALE,
                            duration_ms     = Constants.CURSOR_SLIDER_PRESS_DELAY_MS,
                            easing_function = LoomEngine.Easing.ease_out_cubic
                        )

                else:
                    self.pending_slider_press = False
                    self.press_scale_property.set_target(
                        value           = Constants.CURSOR_SLIDER_PRESS_SCALE,
                        duration_ms     = Constants.CURSOR_SLIDER_PRESS_DELAY_MS,
                        easing_function = LoomEngine.Easing.ease_out_cubic
                    )

        self.request_cursor_update()

    def start_diamond_spin(
            self,
            start_angle: float,
            token:       int
        ) -> None:

        if token != self.transition_token or self.mode != CursorMode.POINTING_HAND:
            return

        self.rotation_property.play_curve(
            keyframes       = [(0.0, start_angle), (1.0, start_angle + 360.0)],
            duration_ms     = Constants.CURSOR_DIAMOND_SPIN_MS,
            easing_function = LoomEngine.Easing.linear,
            snap_to_start   = False,
            loop            = True,
            tag             = "diamond_spin"
        )

    def trigger_forbidden_shake(self) -> None:
        angle    = random.uniform(0.0, 2.0 * math.pi)
        distance = random.uniform(
            Constants.CURSOR_FORBIDDEN_SHAKE_MIN_PX,
            Constants.CURSOR_FORBIDDEN_SHAKE_MAX_PX
        )
        impulse  = QPointF(math.cos(angle) * distance, math.sin(angle) * distance)

        self.vibration_property.set_base(impulse)
        self.vibration_property.set_target(
            value           = QPointF(0.0, 0.0),
            duration_ms     = Constants.CURSOR_FORBIDDEN_SHAKE_MS,
            easing_function = LoomEngine.Easing.very_bouncy
        )

    def on_mouse_press(self) -> None:
        if self.pressed:
            return

        self.pressed              = True
        self.drag_origin_position = QPointF(self.mouse_position)

        if self.mode == CursorMode.FORBIDDEN:
            self.trigger_forbidden_shake()
            self.press_scale_property.set_target(
                value           = self.pressed_scale_for(self.mode),
                duration_ms     = Constants.CURSOR_FORBIDDEN_PRESS_DURATION_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            return

        if self.mode == CursorMode.GLYPH_HOVER:
            self.glyph_grab_property.set_target(
                value           = 1.0,
                duration_ms     = Constants.CURSOR_GLYPH_GRAB_IN_MS,
                easing_function = LoomEngine.Easing.ease_out_back
            )
            self.press_scale_property.set_target(
                value           = self.pressed_scale_for(self.mode),
                duration_ms     = Constants.CURSOR_PRESS_DURATION_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            return

        if self.mode == CursorMode.SLIDER:
            track = LoomEngine.ui_engine.tracks.get(self.pulse_scale_property.key)
            clip  = next((item for item in track.clips if item.tag == "beat_pulse"), None) if track else None

            if clip and clip.duration_ms > 0:
                progress = (clip.elapsed_ms % clip.duration_ms) / clip.duration_ms

                if progress >= 0.25:
                    self.press_scale_property.set_target(
                        value           = Constants.CURSOR_SLIDER_PRESS_SCALE,
                        duration_ms     = Constants.CURSOR_SLIDER_PRESS_DURATION_MS,
                        easing_function = LoomEngine.Easing.ease_out_cubic
                    )

                else:
                    self.pending_slider_press = True

                return

            self.press_scale_property.set_target(
                value           = Constants.CURSOR_SLIDER_PRESS_SCALE,
                duration_ms     = Constants.CURSOR_SLIDER_PRESS_DURATION_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )
            return

        self.press_scale_property.set_target(
            value           = self.pressed_scale_for(self.mode),
            duration_ms     = Constants.CURSOR_PRESS_DURATION_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def on_mouse_release(self) -> None:
        if not self.pressed:
            return

        self.pressed              = False
        self.pending_slider_press = False

        if float(self.glyph_grab_property.value) > 0.001:
            self.glyph_grab_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_GLYPH_GRAB_OUT_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

        if abs(float(self.island_dot_offset_property.value)) > 0.01:
            self.island_dot_offset_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_ISLAND_RETURN_MS,
                easing_function = LoomEngine.Easing.ease_out_back
            )

        self.press_scale_property.set_target(
            value           = 1.0,
            duration_ms     = Constants.CURSOR_RELEASE_DURATION_MS,
            easing_function = LoomEngine.Easing.ease_out_back
        )

    # Events

    def handle_external_drag_event(
            self,
            watched:    QWidget,
            event:      QEvent,
            event_type: QEvent.Type
        ) -> bool:

        is_inside_host = watched is self.host_window or self.host_window.isAncestorOf(watched)

        if not is_inside_host:
            return False

        if event_type in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if self.is_cursor_suppressed(watched):
                return False

            self.drag_leave_timer.stop()
            self.sync_overlay_geometry()

            local_in_widget     = event.position().toPoint() if isinstance(event, (QDragEnterEvent, QDragMoveEvent)) else QPoint(0, 0)
            origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
            global_pos_f        = QPointF(watched.mapToGlobal(local_in_widget))
            local_pos           = global_pos_f - origin_global
            self.mouse_position = local_pos

            self.external_drag_active = True
            self.hide_system_cursor()
            self.set_cursor_visible(True)

            if self.mode != CursorMode.DRAG_DROP:
                self.transition_to(CursorMode.DRAG_DROP)

            self.request_cursor_update()
            return False

        if event_type == QEvent.Type.DragLeave:
            self.drag_leave_timer.start()
            return False

        if event_type == QEvent.Type.Drop:
            self.drag_leave_timer.stop()
            self.external_drag_active = False

            if isinstance(event, QDropEvent):
                origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
                global_pos_f        = QPointF(watched.mapToGlobal(event.position().toPoint()))
                local_pos           = global_pos_f - origin_global
                self.mouse_position = local_pos

                self.update_mode_at(local_pos, global_pos_f.toPoint(), event_widget = watched, allow_magnet_grace = False)

            self.request_cursor_update()
            return False

        return False

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if not self.enabled:
            return False

        event_type = event.type()

        if watched is self.host_window:
            if event_type in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowStateChange):
                self.sync_surface_visibility()

            if event_type in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Move):
                if self.use_native_surface:
                    self.sync_surface_geometry()
                    self.update()

                elif event_type != QEvent.Type.Move:
                    self.setGeometry(self.host_window.rect())
                    self.surface_rect         = QRect(self.host_window.rect())
                    self.last_dirty_rectangle = QRect(self.rect())
                    self.raise_()

                return False

            if event_type in (QEvent.Type.Leave, QEvent.Type.WindowDeactivate):
                if (
                    event_type == QEvent.Type.WindowDeactivate
                    and self.use_native_surface
                    and QApplication.activeWindow() is self
                ):
                    return False

                self.throttle_timer.stop()
                self.is_update_scheduled     = False
                self.magnet_release_timer.stop()
                self.island_idle_timer.stop()
                self.drag_leave_timer.stop()
                self.external_drag_active    = False
                self.external_glyph_target   = None
                self.active_hover_widget_ref = None
                self.restore_system_cursor()
                self.set_cursor_visible(False)

                if self.pressed:
                    self.locked_slider_drag = False
                    self.locked_edge_drag   = False
                    self.locked_value_drag  = False
                    self.on_mouse_release()

                return False

        if event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if isinstance(event, QKeyEvent) and event.key() in (Qt.Key.Key_Alt, Qt.Key.Key_AltGr) and not event.isAutoRepeat():
                if self.external_glyph_target is not None and not self.pressed:
                    source = self.external_glyph_target[0]()

                    if source is not None:
                        source.refresh_hover_cursor(alt_override = (event_type == QEvent.Type.KeyPress))

            return False

        if event_type in (
            QEvent.Type.DragEnter,
            QEvent.Type.DragMove,
            QEvent.Type.DragLeave,
            QEvent.Type.Drop
        ) and isinstance(watched, QWidget):
            return self.handle_external_drag_event(watched, event, event_type)

        if event_type == QEvent.Type.Show and isinstance(watched, QWidget):
            if bool(watched.windowFlags() & Qt.WindowType.Popup) and (self.cursor_visible or self.cursor_hidden):
                self.magnet_release_timer.stop()
                self.restore_system_cursor()
                self.set_cursor_visible(False)
                return False

        if event_type in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            if isinstance(watched, (QLineEdit, QTextEdit, QPlainTextEdit)):
                if watched is self.host_window or self.host_window.isAncestorOf(watched):
                    self.sync_overlay_geometry()
                    global_pos          = QCursor.pos()
                    origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
                    local_pos           = QPointF(global_pos) - origin_global
                    self.mouse_position = local_pos

                    self.update_mode_at(local_pos, global_pos, event_widget = watched, allow_magnet_grace = False)
                    self.request_cursor_update()

            return False

        if event_type == QEvent.Type.ChildAdded and isinstance(watched, QWidget):
            if watched is self.host_window or self.host_window.isAncestorOf(watched):
                child = event.child()

                if isinstance(child, QWidget) and child is not self:
                    self.enable_mouse_tracking_recursive(child)

                    if watched is self.host_window and not self.use_native_surface:
                        self.raise_()

            return False

        if not (isinstance(event, QMouseEvent) and isinstance(watched, QWidget)):
            return False

        if event_type not in (
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease
        ):
            return False

        is_inside_host = watched is self.host_window or self.host_window.isAncestorOf(watched)

        if not is_inside_host:
            if event_type == QEvent.Type.MouseMove and (self.cursor_visible or self.cursor_hidden):
                self.magnet_release_timer.stop()
                self.restore_system_cursor()
                self.set_cursor_visible(False)

            return False

        if self.is_cursor_suppressed(watched):
            self.magnet_release_timer.stop()
            self.restore_system_cursor()
            self.set_cursor_visible(False)
            return False

        self.sync_overlay_geometry()

        global_pos_f          = event.globalPosition()
        origin_global         = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        local_pos             = global_pos_f - origin_global
        self.previous_mouse_x = self.mouse_position.x()
        self.mouse_position   = local_pos

        self.hide_system_cursor()
        self.set_cursor_visible(True)

        if event_type == QEvent.Type.MouseButtonPress:
            self.update_mode_at(local_pos, global_pos_f.toPoint(), event_widget = watched, allow_magnet_grace = False)

            if self.mode == CursorMode.SLIDER:
                self.locked_slider_drag = True

            if self.mode == CursorMode.EDGE_BAR and self.external_glyph_target is not None:
                self.locked_edge_drag = True

            if self.mode == CursorMode.DRAGGABLE_VALUE:
                self.locked_value_drag = True

            self.on_mouse_press()

        elif event_type == QEvent.Type.MouseButtonRelease:
            self.locked_slider_drag = False
            self.locked_edge_drag   = False
            self.locked_value_drag  = False

            self.on_mouse_release()
            self.update_mode_at(local_pos, global_pos_f.toPoint(), allow_magnet_grace = False)

        else:
            self.update_mode_at(local_pos, global_pos_f.toPoint(), event_widget = watched)
            self.update_island_offset_on_move(local_pos)

        self.request_cursor_update()

        return False

    def hideEvent(self, event: QHideEvent) -> None:
        self.throttle_timer.stop()
        self.is_update_scheduled         = False
        self.last_dirty_rectangle        = QRect()
        self.accumulated_dirty_rectangle = QRect()

        self.magnet_release_timer.stop()
        self.island_idle_timer.stop()
        self.drag_leave_timer.stop()
        self.external_drag_active    = False
        self.external_glyph_target   = None
        self.active_hover_widget_ref = None
        self.locked_slider_drag      = False
        self.locked_edge_drag        = False
        self.locked_value_drag       = False
        self.pressed                 = False

        self.restore_system_cursor()
        super().hideEvent(event)

    # Painting Helpers

    def draw_dynamic_island(
            self,
            painter:      QPainter,
            width:        float,
            height:       float,
            radius:       float,
            fill_color:   QColor,
            stroke_color: QColor,
            stroke_width: float
        ) -> None:

        offset        = float(self.island_dot_offset_property.value)
        distance      = abs(offset)
        pill_shift_x  = -offset * 0.14
        pill_width    = max(10.0, width - min(4.0, distance * 0.16))
        pill_rect     = QRectF(-pill_width * 0.5 + pill_shift_x, -height * 0.5, pill_width, height)

        pill_path = QPainterPath()
        pill_path.addRoundedRect(pill_rect, radius, radius)

        if distance <= 1.2:
            painter.drawPath(pill_path)
            return

        dot_growth   = min(1.0, distance / 5.5)
        dot_radius   = (Constants.CURSOR_ISLAND_DOT_DIAMETER * 0.5) * dot_growth
        dot_center_x = offset
        dot_path     = QPainterPath()
        dot_path.addEllipse(QPointF(dot_center_x, 0.0), dot_radius, dot_radius)

        if distance < Constants.CURSOR_ISLAND_BRIDGE_END_PX:
            sign         = 1.0 if offset > 0.0 else -1.0
            pill_edge_x  = pill_shift_x + sign * (pill_width * 0.5 - radius)
            bridge_ratio = max(0.0, 1.0 - max(0.0, distance - 3.5) / (Constants.CURSOR_ISLAND_BRIDGE_END_PX - 3.5))
            mid_x        = (pill_edge_x + dot_center_x) * 0.5
            end_half_y   = max(dot_radius, height * 0.5) * 0.92
            waist_y      = max(0.4, end_half_y * bridge_ratio * 0.85)

            bridge_path = QPainterPath()
            bridge_path.moveTo(pill_edge_x, -end_half_y)
            bridge_path.quadTo(mid_x, -waist_y, dot_center_x, -dot_radius * 0.92)
            bridge_path.lineTo(dot_center_x, dot_radius * 0.92)
            bridge_path.quadTo(mid_x, waist_y, pill_edge_x, end_half_y)
            bridge_path.closeSubpath()

            merged_path = pill_path.united(bridge_path).united(dot_path)
            painter.drawPath(merged_path)
            return

        painter.drawPath(pill_path)
        painter.drawPath(dot_path)

    def draw_glyph_grab_details(
            self,
            painter: QPainter,
            width:   float
        ) -> None:

        grab = float(self.glyph_grab_property.value)

        if grab <= 0.01:
            return

        color = QColor(*Constants.CURSOR_GLYPH_HOVER_STROKE)
        color.setAlpha(int(240.0 * min(1.0, grab)))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)

        core_radius = 3.8 * grab
        painter.drawEllipse(QPointF(0.0, 0.0), core_radius, core_radius)

        wing_width  = 2.2
        wing_height = 8.0 * grab
        wing_offset = width * 0.5 + 4.5 - (2.0 * grab)

        painter.drawRoundedRect(
            QRectF(-wing_offset - wing_width, -wing_height * 0.5, wing_width, wing_height),
            1.1,
            1.1
        )
        painter.drawRoundedRect(
            QRectF(wing_offset, -wing_height * 0.5, wing_width, wing_height),
            1.1,
            1.1
        )

    def draw_keyframe_aim_dots(
            self,
            painter: QPainter,
            width:   float
        ) -> None:

        dots_progress = float(self.aim_dots_property.value)

        if dots_progress <= 0.01:
            return

        dot_color = QColor(*Constants.CURSOR_KEYFRAME_AIM_STROKE)
        dot_color.setAlpha(int(240.0 * max(0.0, min(1.0, dots_progress))))

        dot_radius = Constants.CURSOR_KEYFRAME_AIM_DOT_RADIUS * max(0.0, dots_progress)
        orbit      = (width * 0.5) + (Constants.CURSOR_KEYFRAME_AIM_DOT_ORBIT_PX * dots_progress)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_color)

        for point_x, point_y in (
            (orbit,  0.0),
            (-orbit, 0.0),
            (0.0,    orbit),
            (0.0,    -orbit)
        ):
            painter.drawEllipse(QPointF(point_x, point_y), dot_radius, dot_radius)

    def draw_drag_drop_lines(
            self,
            painter: QPainter,
            width:   float,
            height:  float
        ) -> None:

        progress = float(self.drag_lines_property.value)
        fade_out = 1.0 - max(0.0, min(1.0, (progress - 0.84) / 0.16))

        if fade_out <= 0.01:
            return

        line_ratios  = (1.0, 0.68, 0.88, 0.52)
        padding_x    = 4.8
        inner_width  = max(2.0, width - padding_x * 2.0)
        line_height  = 1.8
        line_spacing = 4.4
        total_span   = (len(line_ratios) - 1) * line_spacing + line_height
        start_y      = -total_span * 0.5
        start_x      = -inner_width * 0.5

        line_color = QColor(255, 255, 255, int(235 * fade_out))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line_color)

        for index, ratio in enumerate(line_ratios):
            begin_t     = 0.06 + index * 0.13
            raw_fill    = max(0.0, min(1.0, (progress - begin_t) / 0.16))
            eased_fill  = LoomEngine.Easing.ease_out_cubic(raw_fill)

            if eased_fill <= 0.01:
                continue

            line_width = inner_width * ratio * eased_fill
            line_y     = start_y + index * line_spacing

            painter.drawRoundedRect(
                QRectF(start_x, line_y, line_width, line_height),
                line_height * 0.5,
                line_height * 0.5
            )

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.enabled:
            self.last_dirty_rectangle = QRect()

            if self.use_native_surface:
                self.clear_surface()

            return

        opacity = float(self.opacity_property.value)

        if opacity <= 0.005:
            self.last_dirty_rectangle = QRect()

            if self.use_native_surface:
                self.clear_surface()

            return

        self.last_dirty_rectangle = self.compute_cursor_paint_rect()

        size         = self.size_property.value
        radius       = float(self.corner_radius_property.value)
        fill_color   = self.fill_color_property.value
        stroke_color = self.stroke_color_property.value
        stroke_width = float(self.stroke_width_property.value)
        angle        = float(self.rotation_property.value)
        press_scale  = float(self.press_scale_property.value)
        pulse_scale  = float(self.pulse_scale_property.value)
        close_scale  = float(self.close_scale_property.value)

        if self.use_native_surface and self.frame_center is not None:
            center = QPointF(self.frame_center)

        else:
            center = self.compute_cursor_center()

        total_scale    = press_scale * pulse_scale * close_scale
        width          = max(1.0, size.width())
        height         = max(1.0, size.height())
        clamped_radius = max(0.0, min(radius, width * 0.5, height * 0.5))

        painter = QPainter(self)

        if self.use_native_surface:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        painter.translate(-self.surface_rect.topLeft().x(), -self.surface_rect.topLeft().y())
        painter.setClipRect(self.host_window.rect())

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(max(0.0, min(1.0, opacity)))

        painter.translate(center)
        painter.rotate(angle)
        painter.scale(total_scale, total_scale)

        rectangle = QRectF(-width * 0.5, -height * 0.5, width, height)

        if stroke_width > 0.1 and stroke_color.alpha() > 2:
            pen = QPen(
                stroke_color,
                stroke_width,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin
            )
            painter.setPen(pen)

        else:
            painter.setPen(Qt.PenStyle.NoPen)

        if fill_color.alpha() > 2:
            painter.setBrush(fill_color)

        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)

        if self.mode == CursorMode.DRAGGABLE_VALUE or abs(float(self.island_dot_offset_property.value)) > 0.5:
            self.draw_dynamic_island(painter, width, height, clamped_radius, fill_color, stroke_color, stroke_width)

        else:
            painter.drawRoundedRect(rectangle, clamped_radius, clamped_radius)

        if self.mode == CursorMode.GLYPH_HOVER or float(self.glyph_grab_property.value) > 0.01:
            self.draw_glyph_grab_details(painter, width)

        if self.mode == CursorMode.KEYFRAME_AIM or float(self.aim_dots_property.value) > 0.01:
            self.draw_keyframe_aim_dots(painter, width)

        if self.mode == CursorMode.DRAG_DROP:
            self.draw_drag_drop_lines(painter, width, height)

        if self.mode == CursorMode.FORBIDDEN:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 255))

            bar_width     = width * Constants.CURSOR_FORBIDDEN_BAR_WIDTH_RATIO
            bar_height    = height * Constants.CURSOR_FORBIDDEN_BAR_HEIGHT_RATIO
            bar_rectangle = QRectF(-bar_width * 0.5, -bar_height * 0.5, bar_width, bar_height)

            painter.drawRoundedRect(bar_rectangle, bar_height * 0.5, bar_height * 0.5)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        painter.end()