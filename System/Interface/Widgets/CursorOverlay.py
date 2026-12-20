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

from PyQt6 import sip

from PyQt6.QtCore import (
    Qt,
    QSize,
    QRect,
    QEvent,
    QPoint,
    QSizeF,
    QRectF,
    QObject,
    QPointF,
    QChildEvent
)

from PyQt6.QtGui import (
    QPen,
    QColor,
    QCursor,
    QPainter,
    QKeyEvent,
    QDropEvent,
    QHideEvent,
    QMouseEvent,
    QPaintEvent,
    QWheelEvent,
    QPainterPath,
    QDragMoveEvent,
    QDragEnterEvent,
    QGuiApplication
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

from System.Services import Player
from System.Common   import Constants

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from System.Interface import Timing

from . import Controls

# Surface Sizing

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
    instances_by_host         = weakref.WeakKeyDictionary()
    system_cursor_hide_owners = weakref.WeakSet()

    def __init__(self, host_window: QWidget) -> None:
        super().__init__(host_window)

        self.host_window                 = host_window

        self.enabled                     = bool(Constants.current_settings.get("custom_cursor", False))
        self.magnetic_buttons            = bool(Constants.current_settings.get("cursor_magnetic_buttons", True))
        self.rubber_tail_enabled         = bool(Constants.current_settings.get("cursor_rubber_tail", True))
        self.scroll_orbit_enabled        = bool(Constants.current_settings.get("cursor_scroll_orbit", True))
        self.bpm_animations_enabled      = bool(Constants.current_settings.get("bpm_animations", True))

        self.mode                        = CursorMode.NORMAL
        self.pressed                     = False
        self.cursor_hidden               = False
        self.cursor_visible              = False
        self.locked_slider_drag          = False
        self.locked_edge_drag            = False
        self.locked_value_drag           = False
        self.external_drag_active        = False
        self.pending_slider_press        = False
        self.transition_token            = 0
        self.pulse_scale_in_next         = True
        self.is_cleaned_up               = False
        self.signals_connected           = False
        self.engine_update_callback      = None
        self.host_destroyed_connection   = None
        self.self_destroyed_connection   = None

        self.is_update_scheduled         = False
        self.last_dirty_rectangle        = QRect()
        self.accumulated_dirty_rectangle = QRect()

        self.use_native_surface          = QGuiApplication.platformName().lower() != "wayland"
        self.surface_rect                = QRect(
            0,
            0,
            SURFACE_MIN_PX,
            SURFACE_MIN_PX
        )
        self.frame_center                = None

        self.tail_position               = None
        self.last_tail_timestamp         = 0.0
        self.tail_engine_held            = False

        self.mouse_position              = QPointF(-200.0, -200.0)
        self.previous_mouse_x            = -200.0
        self.drag_origin_position        = QPointF(0.0, 0.0)
        self.last_target_anchor          = QPointF(0.0, 0.0)
        self.last_target_size            = QSizeF(0.0, 0.0)
        self.scroll_orbit_target_angle   = 0.0
        self.edge_widgets                = []
        self.external_glyph_target       = None
        self.active_hover_widget_ref     = None

        self.setup_timers()
        self.setup_surface_attributes()
        self.bind_animation_properties()
        self.connect_signals()

        if self.enabled:
            self.enable_mouse_tracking_recursive(host_window)
            self.sync_surface_visibility()

        else:
            self.hide()

    # Setup

    def setup_timers(self) -> None:
        self.magnet_release_timer = Timing.Timer(
            interval    = Constants.CURSOR_MAGNET_GAP_GRACE_MS,
            callback    = self.on_magnet_release_timeout,
            single_shot = True,
            parent      = self
        )

        self.island_idle_timer = Timing.Timer(
            interval    = Constants.CURSOR_ISLAND_IDLE_MS,
            callback    = self.on_island_idle_timeout,
            single_shot = True,
            parent      = self
        )

        self.scroll_idle_timer = Timing.Timer(
            interval    = 100,
            callback    = self.hide_scroll_orbit,
            single_shot = True,
            parent      = self
        )

        self.drag_leave_timer = Timing.Timer(
            interval    = Constants.CURSOR_DRAG_LEAVE_GRACE_MS,
            callback    = self.on_drag_leave_timeout,
            single_shot = True,
            parent      = self
        )

    def setup_surface_attributes(self) -> None:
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
            self.setGeometry(QRect(self.host_window.mapToGlobal(QPoint(0, 0)), self.surface_rect.size()))

        else:
            self.surface_rect = QRect(self.host_window.rect())
            self.setGeometry(self.surface_rect)

    def bind_property(
            self,
            name:       str,
            base_value: object
        ) -> LoomEngine.PropertyHandle:

        return LoomEngine.ui_engine.bind(
            owner      = self,
            name       = name,
            base_value = base_value,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animation_tick
        )

    def bind_animation_properties(self) -> None:
        self.size_property                  = self.bind_property("cursor_size",           QSizeF(*Constants.CURSOR_NORMAL_SIZE))
        self.corner_radius_property         = self.bind_property("corner_radius",         Constants.CURSOR_NORMAL_RADIUS)
        self.fill_color_property            = self.bind_property("fill_color",            QColor(*Constants.CURSOR_NORMAL_FILL))
        self.stroke_color_property          = self.bind_property("stroke_color",          QColor(*Constants.CURSOR_NORMAL_STROKE))
        self.stroke_width_property          = self.bind_property("stroke_width",          Constants.CURSOR_NORMAL_STROKE_WIDTH)
        self.rotation_property              = self.bind_property("rotation",              0.0)
        self.press_scale_property           = self.bind_property("press_scale",           1.0)
        self.close_scale_property           = self.bind_property("close_scale",           1.0)
        self.pulse_scale_property           = self.bind_property("pulse_scale",           1.0)
        self.snap_property                  = self.bind_property("snap_blend",            0.0)
        self.anchor_position_property       = self.bind_property("anchor_position",       QPointF(0.0, 0.0))
        self.vibration_property             = self.bind_property("vibration_offset",      QPointF(0.0, 0.0))
        self.opacity_property               = self.bind_property("opacity",               0.0)
        self.glyph_grab_property            = self.bind_property("glyph_grab",            0.0)
        self.aim_dots_property              = self.bind_property("aim_dots",              0.0)
        self.island_dot_offset_property     = self.bind_property("island_dot_offset",     0.0)
        self.drag_lines_property            = self.bind_property("drag_lines",            0.0)
        self.scroll_orbit_progress_property = self.bind_property("scroll_orbit_progress", 0.0)
        self.scroll_orbit_angle_property    = self.bind_property("scroll_orbit_angle",    0.0)

    def connect_signals(self) -> None:
        AnimatedCursorOverlay.instances_by_host[self.host_window] = self
        self.host_window.installEventFilter(self)

        weak_self = weakref.ref(self)
        host_ref  = weakref.ref(self.host_window)

        def on_engine_updated() -> None:
            instance = weak_self()

            if instance is not None and instance.is_alive():
                instance.on_animation_engine_updated()

        def on_host_destroyed() -> None:
            instance = weak_self()

            if instance is not None:
                instance.shutdown()

        def on_destroyed() -> None:
            host = host_ref()

            if host is not None:
                AnimatedCursorOverlay.instances_by_host.pop(host, None)

            try:
                LoomEngine.ui_engine.updated.disconnect(on_engine_updated)

            except (TypeError, RuntimeError):
                pass

            AnimatedCursorOverlay.cleanup_cursor_hide_on_destroy(weak_self)

        self.engine_update_callback = on_engine_updated

        LoomEngine.ui_engine.updated.connect(on_engine_updated)
        self.host_destroyed_connection = self.host_window.destroyed.connect(on_host_destroyed)
        self.self_destroyed_connection = self.destroyed.connect(on_destroyed)

        Constants.current_settings.setting_changed.connect(self.on_setting_changed)
        Constants.current_settings.settings_reloaded.connect(self.apply_settings)
        Player.bpm_informer.beat_4.connect(self.on_bpm_beat)
        Player.player.playback_state_changed.connect(self.on_playback_state_changed)
        self.signals_connected = True

        application = QApplication.instance()

        if application is not None:
            application.installEventFilter(self)

    # Properties

    @property
    def current_mode(self) -> CursorMode:
        return self.mode

    @property
    def is_pressed(self) -> bool:
        return self.pressed

    # API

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

        origin_global          = QPointF(overlay.host_window.mapToGlobal(QPoint(0, 0)))
        local_position         = QPointF(QCursor.pos()) - origin_global
        overlay.mouse_position = local_position

        overlay.update_mode_at(local_position, QCursor.pos(), allow_magnet_grace = False)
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

        global_position        = QCursor.pos()
        origin_global          = QPointF(overlay.host_window.mapToGlobal(QPoint(0, 0)))
        local_position         = QPointF(global_position) - origin_global
        overlay.mouse_position = local_position

        overlay.update_mode_at(local_position, global_position, allow_magnet_grace = False)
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
            "cursor_rubber_tail",
            "cursor_scroll_orbit",
            "bpm_animations"
        ):
            self.apply_settings()

    def apply_settings(self) -> None:
        should_enable = bool(Constants.current_settings.get("custom_cursor", False))
        should_magnet = bool(Constants.current_settings.get("cursor_magnetic_buttons", True))
        should_tail   = bool(Constants.current_settings.get("cursor_rubber_tail", True))
        should_orbit  = bool(Constants.current_settings.get("cursor_scroll_orbit", True))
        should_bpm    = bool(Constants.current_settings.get("bpm_animations", True))

        self.bpm_animations_enabled = should_bpm
        self.set_magnetic_buttons(should_magnet)

        if should_tail != self.rubber_tail_enabled:
            self.rubber_tail_enabled = should_tail

            if not should_tail:
                self.reset_rubber_tail()
                self.request_cursor_update()

        if should_orbit != self.scroll_orbit_enabled:
            self.scroll_orbit_enabled = should_orbit

            if not should_orbit:
                self.scroll_idle_timer.stop()
                self.scroll_orbit_progress_property.stop_targeting()
                self.scroll_orbit_progress_property.set_base(0.0)

                self.request_cursor_update()

        if not self.bpm_animations_enabled:
            self.reset_beat_pulse()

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

        global_position = QCursor.pos()
        inside_window   = self.host_window.rect().contains(self.host_window.mapFromGlobal(global_position))

        if not self.host_window.isActiveWindow() or not inside_window:
            return

        origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        local_position      = QPointF(global_position) - origin_global
        self.mouse_position = local_position

        self.hide_system_cursor()
        self.set_cursor_visible(True)
        self.update_mode_at(local_position, global_position, allow_magnet_grace = False)

    def disable_overlay(self) -> None:
        self.cancel_scheduled_update()
        self.last_dirty_rectangle        = QRect()
        self.accumulated_dirty_rectangle = QRect()

        self.stop_all_timers()
        self.reset_interaction_state()
        self.reset_rubber_tail()
        self.restore_system_cursor()

        self.opacity_property.stop_targeting()
        self.opacity_property.set_base(0.0)
        self.cursor_visible = False

        self.hide()

    # System Cursor Control

    def is_alive(self) -> bool:
        if self.is_cleaned_up or self.host_window is None:
            return False

        return not sip.isdeleted(self) and not sip.isdeleted(self.host_window)

    def shutdown(self) -> None:
        if self.is_cleaned_up:
            return

        self.is_cleaned_up = True

        if self.host_window is not None:
            AnimatedCursorOverlay.instances_by_host.pop(self.host_window, None)

            if not sip.isdeleted(self.host_window) and not sip.isdeleted(self):
                self.host_window.removeEventFilter(self)

        application = QApplication.instance()

        if application is not None and not sip.isdeleted(self):
            application.removeEventFilter(self)

        self.stop_all_timers()
        self.cancel_scheduled_update()
        self.reset_rubber_tail()
        self.restore_system_cursor()
        self.disconnect_signals()

        LoomEngine.ui_engine.unbind_owner(self)

        self.active_hover_widget_ref = None
        self.external_glyph_target   = None
        self.host_window             = None

    @classmethod
    def cleanup_cursor_hide_on_destroy(cls, weak_self: weakref.ref[AnimatedCursorOverlay]) -> None:
        instance = weak_self()

        if instance is not None:
            instance.shutdown()
            return

        if not cls.system_cursor_hide_owners and QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()

    def disconnect_signals(self) -> None:
        if not self.signals_connected:
            return

        self.signals_connected = False

        signals_to_disconnect = []

        if not (isinstance(Constants.current_settings, QObject) and sip.isdeleted(Constants.current_settings)):
            signals_to_disconnect.append((Constants.current_settings.setting_changed,   self.on_setting_changed))
            signals_to_disconnect.append((Constants.current_settings.settings_reloaded, self.apply_settings))

        if not (isinstance(Player.bpm_informer, QObject) and sip.isdeleted(Player.bpm_informer)):
            signals_to_disconnect.append((Player.bpm_informer.beat_4, self.on_bpm_beat))

        if not (isinstance(Player.player, QObject) and sip.isdeleted(Player.player)):
            signals_to_disconnect.append((Player.player.playback_state_changed, self.on_playback_state_changed))

        if self.engine_update_callback is not None:
            signals_to_disconnect.append((LoomEngine.ui_engine.updated, self.engine_update_callback))
            self.engine_update_callback = None

        if self.host_destroyed_connection is not None:
            QObject.disconnect(self.host_destroyed_connection)
            self.host_destroyed_connection = None

        if self.self_destroyed_connection is not None:
            QObject.disconnect(self.self_destroyed_connection)
            self.self_destroyed_connection = None

        for signal, slot in signals_to_disconnect:
            try:
                signal.disconnect(slot)

            except (TypeError, RuntimeError):
                pass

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
        if not self.is_alive():
            return

        self.cursor_visible = visible
        target              = 1.0 if visible else 0.0
        current_opacity     = self.read_float_property(self.opacity_property, target)

        if abs(current_opacity - target) <= 0.01:
            return

        if self.opacity_property is not None:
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

    def stop_all_timers(self) -> None:
        self.magnet_release_timer.stop()
        self.island_idle_timer.stop()
        self.scroll_idle_timer.stop()
        self.drag_leave_timer.stop()

    def reset_interaction_state(self) -> None:
        self.external_glyph_target   = None
        self.active_hover_widget_ref = None
        self.locked_slider_drag      = False
        self.locked_edge_drag        = False
        self.locked_value_drag       = False
        self.external_drag_active    = False
        self.pressed                 = False
        self.pending_slider_press    = False

    @staticmethod
    def is_widget_visible(widget: QWidget | None) -> bool:
        if widget is None:
            return False

        return widget.isVisible()

    @staticmethod
    def is_cursor_suppressed(widget: QWidget) -> bool:
        current = widget

        while current is not None:
            if current.property("disable_custom_cursor"):
                return True

            current = current.parentWidget()

        return False

    @staticmethod
    def extract_border_radius(widget: QWidget) -> float:
        custom_radius = widget.property("cursor_border_radius")

        if custom_radius is not None:
            return float(custom_radius)

        current = widget
        depth   = 0

        while current is not None and depth < 2:
            stylesheet = current.styleSheet()

            if stylesheet:
                match = re.search(r"border-radius\s*:\s*(\d+(?:\.\d+)?)px", stylesheet)

                if match:
                    return float(match.group(1))

            current = current.parentWidget()
            depth  += 1

        return min(12.0, float(widget.height()) * 0.28)

    def read_property(
            self,
            property_handle: LoomEngine.PropertyHandle | None,
            default:         object
        ) -> object:

        if property_handle is None:
            return default

        value = property_handle.value

        return default if value is None else value

    def read_float_property(
            self,
            property_handle: LoomEngine.PropertyHandle | None,
            default:         float
        ) -> float:

        return float(self.read_property(property_handle, default))

    def enable_mouse_tracking_recursive(self, root: QWidget) -> None:
        root.setMouseTracking(True)

        for child in root.findChildren(QWidget):
            child.setMouseTracking(True)

    def compute_cursor_center(self, include_vibration: bool = True) -> QPointF:
        snap      = self.read_float_property(self.snap_property, 0.0)
        anchor    = self.read_property(self.anchor_position_property, QPointF(0.0, 0.0))
        vibration = self.read_property(self.vibration_property, QPointF(0.0, 0.0))

        center = QPointF(
            self.mouse_position.x() * (1.0 - snap) + anchor.x() * snap,
            self.mouse_position.y() * (1.0 - snap) + anchor.y() * snap
        )

        if snap > 0.05:
            center += (self.mouse_position - anchor) * (Constants.CURSOR_SNAP_PULL_FACTOR * snap)

        if include_vibration:
            center += vibration

        return center

    def compute_cursor_extent(self) -> tuple[QPointF, float, float] | None:
        opacity = self.read_float_property(self.opacity_property, 1.0)

        if not self.enabled or opacity <= 0.005:
            return None

        size          = self.read_property(self.size_property, QSizeF(*Constants.CURSOR_NORMAL_SIZE))
        stroke_width  = self.read_float_property(self.stroke_width_property, Constants.CURSOR_NORMAL_STROKE_WIDTH)
        angle         = self.read_float_property(self.rotation_property, 0.0)
        press_scale   = self.read_float_property(self.press_scale_property, 1.0)
        pulse_scale   = self.read_float_property(self.pulse_scale_property, 1.0)
        close_scale   = self.read_float_property(self.close_scale_property, 1.0)

        center        = self.compute_cursor_center()
        total_scale   = abs(press_scale * pulse_scale * close_scale)
        width         = max(1.0, float(size.width()))
        height        = max(1.0, float(size.height()))
        half_width    = width * 0.5
        half_height   = height * 0.5

        island_offset = self.read_float_property(self.island_dot_offset_property, 0.0)

        if self.mode == CursorMode.DRAGGABLE_VALUE or abs(island_offset) > 0.5:
            dot_radius  = Constants.CURSOR_ISLAND_DOT_DIAMETER * 0.5
            half_width  = max(half_width, abs(island_offset) + dot_radius)
            half_height = max(half_height, dot_radius)

        grab = self.read_float_property(self.glyph_grab_property, 0.0)

        if self.mode == CursorMode.GLYPH_HOVER or grab > 0.01:
            half_width  = max(half_width, width * 0.5 + 4.5 + 2.2)
            half_height = max(half_height, 4.0 * max(0.0, grab))

        dots = self.read_float_property(self.aim_dots_property, 0.0)

        if self.mode == CursorMode.KEYFRAME_AIM or dots > 0.01:
            dot_extent  = (width * 0.5) + (
                Constants.CURSOR_KEYFRAME_AIM_DOT_ORBIT_PX +
                Constants.CURSOR_KEYFRAME_AIM_DOT_RADIUS
            ) * max(0.0, dots)

            half_width  = max(half_width, dot_extent)
            half_height = max(half_height, dot_extent)

        scroll_progress = max(0.0, self.read_float_property(self.scroll_orbit_progress_property, 0.0))

        if self.is_orbit_eligible_mode(self.mode) and scroll_progress > 0.005:
            orbit_extent = width * 0.5 + 21.0 * scroll_progress
            half_width   = max(half_width, orbit_extent)
            half_height  = max(half_height, orbit_extent)

        extent_x          = (half_width + stroke_width * 0.5) * total_scale
        extent_y          = (half_height + stroke_width * 0.5) * total_scale
        radians           = math.radians(angle)
        cosine_angle      = abs(math.cos(radians))
        sine_angle        = abs(math.sin(radians))
        bound_half_width  = extent_x * cosine_angle + extent_y * sine_angle + 4.0
        bound_half_height = extent_x * sine_angle + extent_y * cosine_angle + 4.0

        if self.mode == CursorMode.NORMAL and self.tail_position is not None:
            bound_half_width  = max(bound_half_width,  abs(self.tail_position.x() - center.x()) + extent_x + 4.0)
            bound_half_height = max(bound_half_height, abs(self.tail_position.y() - center.y()) + extent_y + 4.0)

        return center, bound_half_width, bound_half_height

    def compute_cursor_paint_rect(self) -> QRect:
        if not self.is_alive():
            return QRect()

        extent = self.compute_cursor_extent()

        if extent is None:
            return QRect()

        center, bound_half_width, bound_half_height = extent

        rectangle = QRectF(
            center.x() - bound_half_width,
            center.y() - bound_half_height,
            bound_half_width  * 2.0,
            bound_half_height * 2.0
        ).toAlignedRect()

        return rectangle.intersected(self.host_window.rect())

    # Cursor Surface

    def sync_surface_visibility(self) -> None:
        if not self.enabled or not self.is_alive():
            return

        if not self.use_native_surface:
            self.show()
            self.raise_()
            return

        should_show = self.host_window.isVisible() and not self.host_window.window().isMinimized()

        if should_show and not self.isVisible():
            self.sync_surface_geometry()
            self.show()

        elif not should_show and self.isVisible():
            self.hide()

    def sync_surface_geometry(self) -> None:
        if not self.use_native_surface or not self.is_alive():
            return

        extent = self.compute_cursor_extent()

        if extent is None:
            return

        center, half_width, half_height = extent
        bucket                          = SURFACE_BUCKET_PX
        current_size                    = self.surface_rect.size()

        needed_width  = max(SURFACE_MIN_PX, int(math.ceil((half_width * 2.0 + SURFACE_MARGIN_PX) / bucket)) * bucket)
        needed_height = max(SURFACE_MIN_PX, int(math.ceil((half_height * 2.0 + SURFACE_MARGIN_PX) / bucket)) * bucket)

        width  = needed_width  if (needed_width  > current_size.width()  or needed_width  <= current_size.width()  - 2 * bucket) else current_size.width()
        height = needed_height if (needed_height > current_size.height() or needed_height <= current_size.height() - 2 * bucket) else current_size.height()

        top_left_local    = QPoint(round(center.x() - width * 0.5), round(center.y() - height * 0.5))
        self.surface_rect = QRect(top_left_local, QSize(width, height))
        self.frame_center = center

        target_geometry = QRect(self.host_window.mapToGlobal(top_left_local), QSize(width, height))

        if self.geometry() != target_geometry:
            self.setGeometry(target_geometry)

    def sync_overlay_geometry(self) -> None:
        if not self.is_alive():
            return

        if self.use_native_surface:
            self.sync_surface_geometry()
            return

        target_rectangle = self.host_window.rect()

        if self.geometry() != target_rectangle:
            self.last_dirty_rectangle = QRect(self.rect())
            self.setGeometry(target_rectangle)
            self.raise_()

        self.surface_rect = QRect(target_rectangle)

    def clear_surface(self) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.end()

    def cancel_scheduled_update(self) -> None:
        if not self.is_update_scheduled:
            return

        self.is_update_scheduled = False
        LoomEngine.ui_engine.release()

    def request_cursor_update(self) -> None:
        if not self.is_alive():
            return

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

        if self.is_update_scheduled:
            return

        self.is_update_scheduled = True
        LoomEngine.ui_engine.acquire()

    def on_animation_engine_updated(self) -> None:
        if self.tail_engine_held:
            self.update_rubber_tail()

        if not self.is_update_scheduled:
            return

        self.flush_cursor_update()

    def flush_cursor_update(self) -> None:
        self.cancel_scheduled_update()

        if self.accumulated_dirty_rectangle.isEmpty():
            return

        dirty_rectangle                  = self.accumulated_dirty_rectangle
        self.accumulated_dirty_rectangle = QRect()

        if self.use_native_surface:
            self.sync_surface_geometry()
            self.update()
            return

        self.update(dirty_rectangle)

    # Beat Pulsing

    @staticmethod
    def is_pulsing_mode(mode: CursorMode) -> bool:
        return mode in (
            CursorMode.SLIDER,
            CursorMode.CHECKBOX_MAGNET,
            CursorMode.GLYPH_HOVER
        )

    @staticmethod
    def is_orbit_eligible_mode(mode: CursorMode) -> bool:
        return mode == CursorMode.NORMAL or AnimatedCursorOverlay.is_pulsing_mode(mode)

    @staticmethod
    def pulse_peak_for(mode: CursorMode) -> float:
        peaks = {
            CursorMode.SLIDER:          Constants.CURSOR_SLIDER_PULSE_PEAK,
            CursorMode.CHECKBOX_MAGNET: Constants.CURSOR_CHECKBOX_PULSE_PEAK,
            CursorMode.GLYPH_HOVER:     Constants.CURSOR_GLYPH_PULSE_PEAK
        }

        return peaks.get(mode, 1.18)

    def reset_beat_pulse(self) -> None:
        self.pulse_scale_property.stop(tag = "beat_pulse")
        self.pulse_scale_in_next  = True
        self.pending_slider_press = False

        if abs(self.read_float_property(self.pulse_scale_property, 1.0) - 1.0) <= 0.005:
            self.pulse_scale_property.set_base(1.0)
            return

        self.pulse_scale_property.set_target(
            value           = 1.0,
            duration_ms     = Constants.CURSOR_SLIDER_PULSE_EXIT_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def trigger_single_beat_pulse(self) -> None:
        target_scale             = self.pulse_peak_for(self.mode) if self.pulse_scale_in_next else 1.0
        self.pulse_scale_in_next = not self.pulse_scale_in_next
        interval_ms              = Player.bpm_informer.get_interval(4)
        pulse_duration_ms        = max(1, int(interval_ms * Constants.CURSOR_BEAT_PULSE_DURATION_RATIO))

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

    def on_playback_state_changed(self, is_playing: bool) -> None:
        if not is_playing:
            self.reset_beat_pulse()

    def on_bpm_beat(self) -> None:
        if not self.enabled or not self.cursor_visible:
            return

        if not self.bpm_animations_enabled or not Player.player.is_playing:
            return

        if not self.is_pulsing_mode(self.mode):
            return

        self.trigger_single_beat_pulse()

    # Target Detection

    def resolve_external_glyph_target(self) -> tuple[str, QPointF | None, QSizeF | None] | None:
        if self.external_glyph_target is None:
            return None

        source_reference, kind, _, global_anchor, target_height, target_width = self.external_glyph_target
        source                                                                = source_reference()

        if source is None:
            self.external_glyph_target = None
            return None

        if global_anchor is None:
            return kind, None, None

        origin_global = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        local_anchor  = global_anchor - origin_global

        if kind == "edge":
            target_size = QSizeF(target_width, max(4.0, target_height))
            return "edge", local_anchor, target_size

        if kind == "body":
            square_side = max(1.0, target_height + Constants.CURSOR_GLYPH_VERTICAL_PADDING_PX)
            return "body", local_anchor, QSizeF(square_side, square_side)

        return kind, None, None

    def detect_edge_target(self, local_position: QPointF) -> tuple[QPointF, QSizeF] | None:
        best_match    = None
        origin_global = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))

        for widget, margin in self.edge_widgets:
            if not self.is_widget_visible(widget):
                continue

            top_left      = QPointF(widget.mapToGlobal(QPoint(0, 0))) - origin_global
            widget_width  = float(widget.width())
            widget_height = float(widget.height())

            if not (top_left.y() - 6.0 <= local_position.y() <= top_left.y() + widget_height + 6.0):
                continue

            left_x   = top_left.x()
            right_x  = top_left.x() + widget_width
            center_y = top_left.y() + widget_height * 0.5

            distance_left  = abs(local_position.x() - left_x)
            distance_right = abs(local_position.x() - right_x)

            if distance_left <= margin and (best_match is None or distance_left < best_match[0]):
                best_match = (distance_left, QPointF(left_x, center_y), widget_height)

            if distance_right <= margin and (best_match is None or distance_right < best_match[0]):
                best_match = (distance_right, QPointF(right_x, center_y), widget_height)

        if best_match is None:
            return None

        _, anchor, height = best_match

        return anchor, QSizeF(Constants.CURSOR_EDGE_BAR_WIDTH, height)

    def button_hover_mode(self) -> CursorMode:
        return CursorMode.BUTTON_MAGNET if self.magnetic_buttons else CursorMode.POINTING_HAND

    def resolve_widget_mode(self, widget: QWidget) -> CursorMode | None:
        if not widget.isEnabled() or widget.cursor().shape() == Qt.CursorShape.ForbiddenCursor:
            return CursorMode.FORBIDDEN

        if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return CursorMode.TEXT_MAGNET if widget.hasFocus() else CursorMode.TEXT

        if isinstance(widget, QCheckBox):
            return CursorMode.CHECKBOX_MAGNET

        if isinstance(widget, (QPushButton, QAbstractButton, Controls.CycleButton)):
            return self.button_hover_mode()

        if isinstance(widget, QAbstractSlider):
            return CursorMode.SLIDER

        if isinstance(widget, Controls.DraggableValueControl):
            return CursorMode.DRAGGABLE_VALUE

        if widget.property("cursor_magnet_button"):
            return self.button_hover_mode()

        cursor_shape = widget.cursor().shape()

        if cursor_shape == Qt.CursorShape.IBeamCursor:
            return CursorMode.TEXT

        if not widget.property("suppress_size_cursor"):
            if cursor_shape in (Qt.CursorShape.SizeHorCursor, Qt.CursorShape.SplitHCursor):
                return CursorMode.RESIZE_H

            if cursor_shape in (Qt.CursorShape.SizeVerCursor, Qt.CursorShape.SplitVCursor):
                return CursorMode.RESIZE_V

        if cursor_shape == Qt.CursorShape.PointingHandCursor and widget.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
            return CursorMode.POINTING_HAND

        return None

    def find_semantic_target(
            self,
            global_position: QPoint,
            event_widget:    QWidget | None = None
        ) -> tuple[CursorMode, QWidget | None]:

        widget_at = QApplication.widgetAt(global_position) if self.use_native_surface else None

        if widget_at is self:
            widget_at = None

        if not self.pressed and event_widget is not None and event_widget is not self:
            widget = event_widget

        elif widget_at is not None and (widget_at is self.host_window or self.host_window.isAncestorOf(widget_at)):
            widget = widget_at

        else:
            host_local_pos = self.host_window.mapFromGlobal(global_position)
            child_widget   = self.host_window.childAt(host_local_pos)
            widget         = child_widget if child_widget is not None else event_widget

        if widget is None or (not self.host_window.isAncestorOf(widget) and widget is not self.host_window):
            if self.active_hover_widget_ref is not None:
                hover_widget = self.active_hover_widget_ref()

                if self.is_widget_visible(hover_widget):
                    local_in_hover = hover_widget.mapFromGlobal(global_position)

                    if hover_widget.rect().contains(local_in_hover):
                        mode = self.resolve_widget_mode(hover_widget)

                        if mode is not None:
                            return mode, hover_widget

            return CursorMode.NORMAL, None

        current = widget

        while current is not None and current is not self.host_window:
            resolved_mode = self.resolve_widget_mode(current)

            if resolved_mode is not None:
                return resolved_mode, current

            current = current.parentWidget()

        return CursorMode.NORMAL, widget

    def resolve_slider_geometry(
            self,
            widget:         QWidget,
            local_position: QPointF
        ) -> tuple[QPointF, QSizeF, float]:

        origin_global = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        slider_origin = QPointF(widget.mapToGlobal(QPoint(0, 0))) - origin_global
        slider_width  = float(widget.width())
        slider_height = float(widget.height())

        if isinstance(widget, QAbstractSlider) and widget.orientation() == Qt.Orientation.Vertical:
            center_x  = slider_origin.x() + slider_width * 0.5
            clamped_y = max(slider_origin.y(), min(slider_origin.y() + slider_height, local_position.y()))
            anchor    = QPointF(center_x, clamped_y)

        else:
            center_y  = slider_origin.y() + slider_height * 0.5
            clamped_x = max(slider_origin.x(), min(slider_origin.x() + slider_width, local_position.x()))
            anchor    = QPointF(clamped_x, center_y)

        return anchor, QSizeF(*Constants.CURSOR_SLIDER_SIZE), Constants.CURSOR_SLIDER_RADIUS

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

    # Mode Updates

    def on_magnet_release_timeout(self) -> None:
        if not self.enabled or self.pressed:
            return

        if self.mode not in (CursorMode.BUTTON_MAGNET, CursorMode.TEXT_MAGNET, CursorMode.CHECKBOX_MAGNET):
            return

        global_position     = QCursor.pos()
        origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        local_position      = QPointF(global_position) - origin_global
        self.mouse_position = local_position

        self.update_mode_at(local_position, global_position, allow_magnet_grace = False)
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

    def update_island_offset_on_move(self, local_position: QPointF) -> None:
        if self.mode != CursorMode.DRAGGABLE_VALUE:
            return

        if self.pressed and self.locked_value_drag:
            self.island_idle_timer.stop()
            delta_x       = local_position.x() - self.drag_origin_position.x()
            target_offset = Constants.CURSOR_ISLAND_MAX_OFFSET_PX * math.tanh(delta_x / 24.0)

            self.island_dot_offset_property.set_target(
                value           = target_offset,
                duration_ms     = Constants.CURSOR_ISLAND_TRACK_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

            return

        velocity_x = local_position.x() - self.previous_mouse_x

        if abs(velocity_x) <= 0.6:
            return

        limit        = Constants.CURSOR_ISLAND_HOVER_OFFSET_PX
        hover_offset = max(-limit, min(limit, velocity_x * 1.45))

        self.island_dot_offset_property.set_target(
            value           = hover_offset,
            duration_ms     = Constants.CURSOR_ISLAND_HOVER_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        self.island_idle_timer.start()

    def update_snap_target(
            self,
            local_position: QPointF,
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
            snap_active  = self.read_float_property(self.snap_property, 0.0) > 0.01
            start_anchor = self.compute_cursor_center(include_vibration = False) if snap_active else local_position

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
            abs(target_size.width()  - self.last_target_size.width())  > 0.5 or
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

    def update_locked_slider_drag(self, local_position: QPointF) -> None:
        slider_widget = self.active_hover_widget_ref() if self.active_hover_widget_ref is not None else None

        if not self.is_widget_visible(slider_widget):
            self.locked_slider_drag      = False
            self.active_hover_widget_ref = None
            return

        target_anchor, target_size, target_radius = self.resolve_slider_geometry(slider_widget, local_position)

        self.update_snap_target(
            local_position = local_position,
            target_mode    = CursorMode.SLIDER,
            target_anchor  = target_anchor,
            target_size    = target_size,
            target_radius  = target_radius,
            snap_duration  = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS,
            glide_duration = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS,
            immediate      = True
        )

    def update_external_glyph_mode(
            self,
            local_position: QPointF,
            glyph_target:   tuple[str, QPointF | None, QSizeF | None]
        ) -> None:

        kind, target_anchor, target_size = glyph_target
        self.active_hover_widget_ref     = None

        if kind == "edge" and target_anchor is not None and target_size is not None:
            self.update_snap_target(
                local_position = local_position,
                target_mode    = CursorMode.EDGE_BAR,
                target_anchor  = target_anchor,
                target_size    = target_size,
                snap_duration  = Constants.CURSOR_EDGE_SNAP_DURATION_MS,
                glide_duration = Constants.CURSOR_EDGE_GLIDE_DURATION_MS,
                immediate      = self.locked_edge_drag
            )

            return

        if kind == "body" and target_anchor is not None and target_size is not None:
            self.update_snap_target(
                local_position = local_position,
                target_mode    = CursorMode.GLYPH_HOVER,
                target_anchor  = QPointF(local_position.x(), target_anchor.y()),
                target_size    = target_size,
                target_radius  = Constants.CURSOR_SLIDER_RADIUS,
                snap_duration  = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS,
                glide_duration = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS
            )

            return

        desired_mode = CursorMode.KEYFRAME_AIM if kind == "aim" else CursorMode.GLYPH_HOVER

        if self.mode != desired_mode:
            self.transition_to(desired_mode)

    def apply_magnetic_widget_target(
            self,
            local_position: QPointF,
            target_mode:    CursorMode,
            target_widget:  QWidget
        ) -> None:

        self.active_hover_widget_ref = weakref.ref(target_widget)

        if target_mode == CursorMode.CHECKBOX_MAGNET:
            target_anchor, target_size, target_radius = self.resolve_checkbox_geometry(target_widget)

            self.update_snap_target(
                local_position = local_position,
                target_mode    = CursorMode.CHECKBOX_MAGNET,
                target_anchor  = target_anchor,
                target_size    = target_size,
                target_radius  = target_radius,
                snap_duration  = Constants.CURSOR_MAGNET_SNAP_DURATION_MS,
                glide_duration = Constants.CURSOR_MAGNET_GLIDE_DURATION_MS
            )

            return

        if target_mode == CursorMode.SLIDER:
            target_anchor, target_size, target_radius = self.resolve_slider_geometry(target_widget, local_position)

            self.update_snap_target(
                local_position = local_position,
                target_mode    = CursorMode.SLIDER,
                target_anchor  = target_anchor,
                target_size    = target_size,
                target_radius  = target_radius,
                snap_duration  = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS,
                glide_duration = Constants.CURSOR_GLYPH_GLIDE_DURATION_MS
            )

            return

        origin_global  = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        element_origin = QPointF(target_widget.mapToGlobal(QPoint(0, 0))) - origin_global
        element_width  = float(target_widget.width())
        element_height = float(target_widget.height())
        target_anchor  = QPointF(
            element_origin.x() + element_width  * 0.5,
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
            local_position = local_position,
            target_mode    = target_mode,
            target_anchor  = target_anchor,
            target_size    = target_size,
            target_radius  = target_radius,
            snap_duration  = Constants.CURSOR_MAGNET_SNAP_DURATION_MS,
            glide_duration = Constants.CURSOR_MAGNET_GLIDE_DURATION_MS
        )

    def update_mode_at(
            self,
            local_position:     QPointF,
            global_position:    QPoint,
            event_widget:       QWidget | None = None,
            allow_magnet_grace: bool           = True
        ) -> None:

        if self.external_drag_active:
            if self.mode != CursorMode.DRAG_DROP:
                self.transition_to(CursorMode.DRAG_DROP)

            return

        if self.locked_slider_drag:
            self.update_locked_slider_drag(local_position)
            return

        if self.locked_value_drag:
            return

        glyph_target = self.resolve_external_glyph_target()

        if glyph_target is not None:
            self.update_external_glyph_mode(local_position, glyph_target)
            return

        edge_hit = self.detect_edge_target(local_position)

        if edge_hit is not None:
            target_anchor, target_size   = edge_hit
            self.active_hover_widget_ref = None

            self.update_snap_target(
                local_position = local_position,
                target_mode    = CursorMode.EDGE_BAR,
                target_anchor  = target_anchor,
                target_size    = target_size,
                snap_duration  = Constants.CURSOR_EDGE_SNAP_DURATION_MS,
                glide_duration = Constants.CURSOR_EDGE_GLIDE_DURATION_MS
            )

            return

        target_mode, target_widget = self.find_semantic_target(global_position, event_widget)
        magnetic_modes             = (
            CursorMode.CHECKBOX_MAGNET,
            CursorMode.BUTTON_MAGNET,
            CursorMode.TEXT_MAGNET,
            CursorMode.SLIDER
        )

        if target_mode in magnetic_modes and target_widget is not None:
            self.apply_magnetic_widget_target(local_position, target_mode, target_widget)
            return

        grace_modes = (
            CursorMode.BUTTON_MAGNET,
            CursorMode.TEXT_MAGNET,
            CursorMode.CHECKBOX_MAGNET
        )

        if allow_magnet_grace and not self.pressed and self.mode in grace_modes and target_mode == CursorMode.NORMAL:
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

    def cleanup_previous_mode(
            self,
            old_mode: CursorMode,
            new_mode: CursorMode
        ) -> None:

        easing = LoomEngine.Easing.ease_out_cubic

        if old_mode == new_mode:
            return

        if self.is_orbit_eligible_mode(old_mode) and not self.is_orbit_eligible_mode(new_mode):
            self.scroll_idle_timer.stop()
            self.scroll_orbit_progress_property.stop_targeting()
            self.scroll_orbit_progress_property.set_base(0.0)

        if old_mode == CursorMode.POINTING_HAND:
            self.rotation_property.stop(tag = "diamond_spin")
            self.rotation_property.stop(tag = "diamond_morph")

        elif old_mode == CursorMode.FORBIDDEN:
            self.rotation_property.stop(tag = "forbidden_spin")

        elif old_mode == CursorMode.KEYFRAME_AIM:
            self.rotation_property.stop(tag = "aim_spin")
            self.aim_dots_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_KEYFRAME_AIM_DOTS_IN_MS,
                easing_function = easing
            )

        elif old_mode == CursorMode.GLYPH_HOVER:
            self.glyph_grab_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_GLYPH_GRAB_OUT_MS,
                easing_function = easing
            )

        elif old_mode == CursorMode.DRAGGABLE_VALUE:
            self.island_idle_timer.stop()
            self.island_dot_offset_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_ISLAND_RETURN_MS,
                easing_function = easing
            )

        elif old_mode == CursorMode.NORMAL:
            self.reset_rubber_tail()

        elif old_mode == CursorMode.DRAG_DROP:
            self.drag_lines_property.stop(tag = "drag_lines")
            self.drag_lines_property.set_base(0.0)

        if self.is_pulsing_mode(old_mode) and not self.is_pulsing_mode(new_mode):
            self.reset_beat_pulse()

    def start_looping_spin(
            self,
            duration_ms: int,
            tag:         str
        ) -> None:

        current_angle = float(self.rotation_property.value) % 360.0

        self.rotation_property.set_base(current_angle)
        self.rotation_property.play_curve(
            keyframes       = [(0.0, current_angle), (1.0, current_angle + 360.0)],
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.linear,
            snap_to_start   = False,
            loop            = True,
            tag             = tag
        )

    def transition_pointing_hand(
            self,
            duration: int,
            token:    int
        ) -> None:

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
            easing_function = LoomEngine.Easing.ease_out_cubic,
            finished        = lambda angle = target_diamond_angle, active_token = token: self.start_diamond_spin(angle, active_token),
            snap_to_start   = False,
            loop            = False,
            tag             = "diamond_morph"
        )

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
        duration               = Constants.CURSOR_MORPH_DURATION_MS

        self.cleanup_previous_mode(old_mode, new_mode)

        if self.pressed and new_mode != CursorMode.SLIDER:
            self.press_scale_property.set_target(
                value           = self.pressed_scale_for(new_mode),
                duration_ms     = Constants.CURSOR_MODE_SWITCH_PRESS_DURATION_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

        if new_mode == CursorMode.POINTING_HAND:
            self.transition_pointing_hand(duration, token)
            return

        if new_mode == CursorMode.KEYFRAME_AIM:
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
            
            self.start_looping_spin(Constants.CURSOR_KEYFRAME_AIM_SPIN_MS, "aim_spin")

            return

        if new_mode == CursorMode.FORBIDDEN:
            self.apply_shape_targets(
                snap         = 0.0,
                size         = QSizeF(*Constants.CURSOR_FORBIDDEN_SIZE),
                radius       = Constants.CURSOR_FORBIDDEN_RADIUS,
                fill_color   = QColor(*Constants.CURSOR_FORBIDDEN_COLOR),
                stroke_color = QColor(
                    0,
                    0,
                    0,
                    0
                ),
                stroke_width = 0.0,
                duration     = duration
            )

            self.start_looping_spin(Constants.CURSOR_FORBIDDEN_SPIN_MS, "forbidden_spin")

            return

        resolved_size   = target_size   if target_size   is not None else self.size_property.value
        resolved_radius = target_radius if target_radius is not None else float(self.corner_radius_property.value)

        mode_specs = {
            CursorMode.NORMAL: (
                0.0,
                QSizeF(*Constants.CURSOR_NORMAL_SIZE),
                Constants.CURSOR_NORMAL_RADIUS,
                Constants.CURSOR_NORMAL_FILL,
                Constants.CURSOR_NORMAL_STROKE,
                Constants.CURSOR_NORMAL_STROKE_WIDTH
            ),

            CursorMode.BUTTON_MAGNET: (
                1.0,
                resolved_size,
                resolved_radius,
                Constants.CURSOR_BUTTON_AURA_FILL,
                Constants.CURSOR_BUTTON_AURA_STROKE,
                Constants.CURSOR_BUTTON_AURA_STROKE_WIDTH
            ),
            
            CursorMode.CHECKBOX_MAGNET: (
                1.0,
                resolved_size,
                target_radius if target_radius is not None else Constants.CURSOR_CHECKBOX_RADIUS,
                Constants.CURSOR_CHECKBOX_FILL,
                Constants.CURSOR_CHECKBOX_STROKE,
                Constants.CURSOR_CHECKBOX_STROKE_WIDTH
            ),
            
            CursorMode.TEXT_MAGNET: (
                1.0,
                resolved_size,
                resolved_radius,
                Constants.CURSOR_TEXT_MAGNET_FILL,
                Constants.CURSOR_TEXT_MAGNET_STROKE,
                Constants.CURSOR_TEXT_MAGNET_STROKE_WIDTH
            ),
            
            CursorMode.EDGE_BAR: (
                1.0,
                resolved_size,
                Constants.CURSOR_EDGE_BAR_RADIUS,
                Constants.CURSOR_EDGE_BAR_FILL,
                Constants.CURSOR_EDGE_BAR_STROKE,
                Constants.CURSOR_EDGE_BAR_STROKE_WIDTH
            ),
            
            CursorMode.SLIDER: (
                1.0,
                target_size   if target_size   is not None else QSizeF(*Constants.CURSOR_SLIDER_SIZE),
                target_radius if target_radius is not None else Constants.CURSOR_SLIDER_RADIUS,
                Constants.CURSOR_SLIDER_FILL,
                Constants.CURSOR_SLIDER_STROKE,
                Constants.CURSOR_SLIDER_STROKE_WIDTH
            ),
            
            CursorMode.TEXT: (
                0.0,
                QSizeF(*Constants.CURSOR_TEXT_SIZE),
                Constants.CURSOR_TEXT_RADIUS,
                Constants.CURSOR_TEXT_FILL,
                Constants.CURSOR_TEXT_STROKE,
                Constants.CURSOR_TEXT_STROKE_WIDTH
            ),
            
            CursorMode.RESIZE_H: (
                0.0,
                QSizeF(*Constants.CURSOR_RESIZE_H_SIZE),
                Constants.CURSOR_RESIZE_RADIUS,
                Constants.CURSOR_RESIZE_FILL,
                Constants.CURSOR_RESIZE_STROKE,
                Constants.CURSOR_RESIZE_STROKE_WIDTH
            ),
            
            CursorMode.RESIZE_V: (
                0.0,
                QSizeF(*Constants.CURSOR_RESIZE_V_SIZE),
                Constants.CURSOR_RESIZE_RADIUS,
                Constants.CURSOR_RESIZE_FILL,
                Constants.CURSOR_RESIZE_STROKE,
                Constants.CURSOR_RESIZE_STROKE_WIDTH
            ),
            
            CursorMode.DRAGGABLE_VALUE: (
                0.0,
                QSizeF(*Constants.CURSOR_RESIZE_H_SIZE),
                Constants.CURSOR_RESIZE_RADIUS,
                Constants.CURSOR_RESIZE_FILL,
                Constants.CURSOR_RESIZE_STROKE,
                Constants.CURSOR_RESIZE_STROKE_WIDTH
            ),
            
            CursorMode.GLYPH_HOVER: (
                1.0,
                target_size   if target_size   is not None else QSizeF(*Constants.CURSOR_SLIDER_SIZE),
                target_radius if target_radius is not None else Constants.CURSOR_SLIDER_RADIUS,
                Constants.CURSOR_GLYPH_HOVER_FILL,
                Constants.CURSOR_GLYPH_HOVER_STROKE,
                Constants.CURSOR_GLYPH_HOVER_STROKE_WIDTH
            ),
            
            CursorMode.DRAG_DROP: (
                0.0,
                QSizeF(*Constants.CURSOR_DRAG_DROP_SIZE),
                Constants.CURSOR_DRAG_DROP_RADIUS,
                Constants.CURSOR_DRAG_DROP_FILL,
                Constants.CURSOR_DRAG_DROP_STROKE,
                Constants.CURSOR_DRAG_DROP_STROKE_WIDTH
            )
        }

        snap, shape_size, shape_radius, fill_tuple, stroke_tuple, stroke_width = mode_specs[new_mode]

        self.apply_shape_targets(
            snap         = snap,
            size         = shape_size,
            radius       = shape_radius,
            fill_color   = QColor(*fill_tuple),
            stroke_color = QColor(*stroke_tuple),
            stroke_width = stroke_width,
            duration     = duration
        )

        self.settle_rotation_for_mode(new_mode, old_mode, token)

        if new_mode == CursorMode.DRAG_DROP:
            self.drag_lines_property.set_base(0.0)
            self.drag_lines_property.play_curve(
                keyframes       = [(0.0, 0.0), (1.0, 1.0)],
                duration_ms     = Constants.CURSOR_DRAG_DROP_LINES_MS,
                easing_function = LoomEngine.Easing.linear,
                loop            = True,
                tag             = "drag_lines"
            )

    # Animation Callbacks and Effects

    def check_hover_widget_visibility(self) -> None:
        if self.active_hover_widget_ref is None:
            return

        hover_widget = self.active_hover_widget_ref()

        if self.is_widget_visible(hover_widget):
            return

        self.active_hover_widget_ref = None
        self.magnet_release_timer.stop()

        if self.cursor_visible:
            self.update_mode_at(self.mouse_position, QCursor.pos(), allow_magnet_grace = False)

    def process_pending_slider_press(self) -> None:
        if not self.pending_slider_press or self.mode != CursorMode.SLIDER:
            return

        track = LoomEngine.ui_engine.tracks.get(self.pulse_scale_property.key)
        clip  = next((item for item in track.clips if item.tag == "beat_pulse"), None) if track else None

        if clip and clip.duration_ms > 0:
            progress = (clip.elapsed_ms % clip.duration_ms) / clip.duration_ms

            if progress < 0.25:
                return

        self.pending_slider_press = False
        self.press_scale_property.set_target(
            value           = Constants.CURSOR_SLIDER_PRESS_SCALE,
            duration_ms     = Constants.CURSOR_SLIDER_PRESS_DELAY_MS,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def on_animation_tick(self, value: object) -> None:
        self.check_hover_widget_visibility()
        self.process_pending_slider_press()
        self.request_cursor_update()

    def show_scroll_orbit(self, scroll_delta: float) -> None:
        if not self.is_orbit_eligible_mode(self.mode):
            return

        self.scroll_idle_timer.start()
        self.scroll_orbit_target_angle += scroll_delta * 0.25

        self.scroll_orbit_angle_property.set_target(
            value           = self.scroll_orbit_target_angle,
            duration_ms     = 110,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.scroll_orbit_progress_property.set_target(
            value           = 1.0,
            duration_ms     = 180,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def hide_scroll_orbit(self) -> None:
        self.scroll_orbit_progress_property.set_target(
            value           = 0.0,
            duration_ms     = 140,
            easing_function = LoomEngine.Easing.ease_in_out_sine
        )

    def handle_scroll_event(
            self,
            watched: QWidget,
            event:   QWheelEvent
        ) -> None:

        if not self.scroll_orbit_enabled or not self.cursor_visible:
            return

        is_inside_host = watched is self.host_window or self.host_window.isAncestorOf(watched)

        if not is_inside_host:
            return

        if event.phase() == Qt.ScrollPhase.ScrollEnd:
            self.scroll_idle_timer.stop()
            self.hide_scroll_orbit()
            return

        pixel_delta  = event.pixelDelta()
        angle_delta  = event.angleDelta()
        scroll_delta = float(pixel_delta.y() or pixel_delta.x())

        if scroll_delta == 0.0:
            scroll_delta = float(angle_delta.y() or angle_delta.x())

        if scroll_delta == 0.0:
            return

        global_position     = event.globalPosition()
        origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        self.mouse_position = global_position - origin_global

        self.update_mode_at(self.mouse_position, global_position.toPoint(), event_widget = watched)
        self.show_scroll_orbit(scroll_delta)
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
        impulse = QPointF(math.cos(angle) * distance, math.sin(angle) * distance)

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

                if progress < 0.25:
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

        if self.read_float_property(self.glyph_grab_property, 0.0) > 0.001:
            self.glyph_grab_property.set_target(
                value           = 0.0,
                duration_ms     = Constants.CURSOR_GLYPH_GRAB_OUT_MS,
                easing_function = LoomEngine.Easing.ease_out_cubic
            )

        if abs(self.read_float_property(self.island_dot_offset_property, 0.0)) > 0.01:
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
            global_position     = QPointF(watched.mapToGlobal(local_in_widget))
            self.mouse_position = global_position - origin_global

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

        if event_type != QEvent.Type.Drop:
            return False

        self.drag_leave_timer.stop()
        self.external_drag_active = False

        if isinstance(event, QDropEvent):
            origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
            global_position     = QPointF(watched.mapToGlobal(event.position().toPoint()))
            local_position      = global_position - origin_global
            self.mouse_position = local_position

            self.update_mode_at(
                local_position,
                global_position.toPoint(),
                event_widget       = watched,
                allow_magnet_grace = False
            )

        self.request_cursor_update()

        return False

    def handle_host_window_event(self, event_type: QEvent.Type) -> None:
        if event_type == QEvent.Type.Hide:
            self.sync_surface_visibility()
            self.stop_all_timers()
            self.cancel_scheduled_update()
            self.reset_rubber_tail()
            self.restore_system_cursor()
            self.set_cursor_visible(False)

            return

        if event_type in (QEvent.Type.Show, QEvent.Type.WindowStateChange):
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

            return

        if event_type not in (QEvent.Type.Leave, QEvent.Type.WindowDeactivate, QEvent.Type.WindowBlocked):
            return

        if event_type == QEvent.Type.WindowDeactivate and self.use_native_surface and QApplication.activeWindow() is self:
            return

        self.stop_all_timers()
        self.cancel_scheduled_update()
        
        self.external_drag_active    = False
        self.external_glyph_target   = None
        self.active_hover_widget_ref = None

        self.restore_system_cursor()
        self.set_cursor_visible(False)
        
        self.opacity_property.stop_targeting()
        self.opacity_property.set_base(0.0)

        if self.pressed:
            self.locked_slider_drag = False
            self.locked_edge_drag   = False
            self.locked_value_drag  = False
            self.on_mouse_release()

    def handle_key_event(
            self,
            event:      QKeyEvent,
            event_type: QEvent.Type
        ) -> None:

        if event.key() not in (Qt.Key.Key_Alt, Qt.Key.Key_AltGr) or event.isAutoRepeat():
            return

        if self.external_glyph_target is None or self.pressed:
            return

        source = self.external_glyph_target[0]()

        if source is not None:
            source.refresh_hover_cursor(alt_override = (event_type == QEvent.Type.KeyPress))

    def handle_focus_event(self, watched: QWidget) -> None:
        if not isinstance(watched, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return

        if watched is not self.host_window and not self.host_window.isAncestorOf(watched):
            return

        self.sync_overlay_geometry()

        global_position     = QCursor.pos()
        origin_global       = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        local_position      = QPointF(global_position) - origin_global
        self.mouse_position = local_position

        self.update_mode_at(
            local_position,
            global_position,
            event_widget       = watched,
            allow_magnet_grace = False
        )

        self.request_cursor_update()

    def handle_mouse_event(
            self,
            watched:    QWidget,
            event:      QMouseEvent,
            event_type: QEvent.Type
        ) -> None:

        is_inside_host   = watched is self.host_window or self.host_window.isAncestorOf(watched)
        widget_at_cursor = QApplication.widgetAt(event.globalPosition().toPoint()) if self.use_native_surface else None

        if widget_at_cursor is self:
            widget_at_cursor = None

        cursor_in_host   = is_inside_host if not self.use_native_surface else (widget_at_cursor is self.host_window or (widget_at_cursor is not None and self.host_window.isAncestorOf(widget_at_cursor)))

        if not is_inside_host:
            if event_type == QEvent.Type.MouseMove and not cursor_in_host and (self.cursor_visible or self.cursor_hidden):
                self.magnet_release_timer.stop()
                self.restore_system_cursor()
                self.set_cursor_visible(False)

            return

        if not self.pressed and widget_at_cursor is not None and not cursor_in_host:
            if self.cursor_visible or self.cursor_hidden:
                self.magnet_release_timer.stop()
                self.restore_system_cursor()
                self.set_cursor_visible(False)

            return

        active_modal = QApplication.activeModalWidget()

        if active_modal is not None and watched is not active_modal and not active_modal.isAncestorOf(watched):
            if self.cursor_visible:
                self.set_cursor_visible(False)
                self.opacity_property.stop_targeting()
                self.opacity_property.set_base(0.0)

            return

        if self.is_cursor_suppressed(watched):
            self.magnet_release_timer.stop()
            self.restore_system_cursor()
            self.set_cursor_visible(False)
            
            return

        self.sync_overlay_geometry()

        global_position       = event.globalPosition()
        origin_global         = QPointF(self.host_window.mapToGlobal(QPoint(0, 0)))
        local_position        = global_position - origin_global
        self.previous_mouse_x = self.mouse_position.x()
        self.mouse_position   = local_position

        self.hide_system_cursor()
        self.set_cursor_visible(True)

        if event_type == QEvent.Type.MouseButtonPress:
            self.update_mode_at(
                local_position,
                global_position.toPoint(),
                event_widget       = watched,
                allow_magnet_grace = False
            )

            self.locked_slider_drag = self.mode == CursorMode.SLIDER
            self.locked_edge_drag   = self.mode == CursorMode.EDGE_BAR and self.external_glyph_target is not None
            self.locked_value_drag  = self.mode == CursorMode.DRAGGABLE_VALUE
            
            self.on_mouse_press()

        elif event_type == QEvent.Type.MouseButtonRelease:
            self.locked_slider_drag = False
            self.locked_edge_drag   = False
            self.locked_value_drag  = False
            
            self.on_mouse_release()
            
            self.update_mode_at(local_position, global_position.toPoint(), allow_magnet_grace = False)

        else:
            self.update_mode_at(local_position, global_position.toPoint(), event_widget = watched)
            self.update_island_offset_on_move(local_position)
            self.activate_rubber_tail()

        self.request_cursor_update()

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if not self.enabled or not self.is_alive():
            return False

        event_type = event.type()

        if watched is self.host_window:
            self.handle_host_window_event(event_type)
            return False

        if event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and isinstance(event, QKeyEvent):
            self.handle_key_event(event, event_type)
            return False

        if not isinstance(watched, QWidget):
            return False

        if event_type in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.DragLeave, QEvent.Type.Drop):
            return self.handle_external_drag_event(watched, event, event_type)

        if event_type == QEvent.Type.Show:
            if bool(watched.windowFlags() & Qt.WindowType.Popup) and (self.cursor_visible or self.cursor_hidden):
                self.magnet_release_timer.stop()
                self.restore_system_cursor()
                self.set_cursor_visible(False)

            return False

        if event_type in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.handle_focus_event(watched)
            return False

        if event_type == QEvent.Type.Wheel and isinstance(event, QWheelEvent):
            self.handle_scroll_event(watched, event)
            return False

        if event_type == QEvent.Type.ChildAdded and isinstance(event, QChildEvent):
            if watched is self.host_window or self.host_window.isAncestorOf(watched):
                child = event.child()

                if isinstance(child, QWidget) and child is not self:
                    self.enable_mouse_tracking_recursive(child)

                    if watched is self.host_window and not self.use_native_surface:
                        self.raise_()

            return False

        mouse_events = (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)

        if event_type in mouse_events and isinstance(event, QMouseEvent):
            self.handle_mouse_event(watched, event, event_type)

        return False

    def hideEvent(self, event: QHideEvent) -> None:
        self.cancel_scheduled_update()
        self.last_dirty_rectangle        = QRect()
        self.accumulated_dirty_rectangle = QRect()

        self.stop_all_timers()
        self.reset_interaction_state()
        self.reset_rubber_tail()
        self.restore_system_cursor()
        
        super().hideEvent(event)

    # Painting

    def draw_dynamic_island(
            self,
            painter: QPainter,
            width:   float,
            height:  float,
            radius:  float
        ) -> None:

        offset        = self.read_float_property(self.island_dot_offset_property, 0.0)
        distance      = abs(offset)
        pill_shift_x  = -offset * 0.14
        pill_width    = max(10.0, width - min(4.0, distance * 0.16))
        pill_rect     = QRectF(
            -pill_width * 0.5 + pill_shift_x,
            -height * 0.5,
            pill_width,
            height
        )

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

        if distance >= Constants.CURSOR_ISLAND_BRIDGE_END_PX:
            painter.drawPath(pill_path)
            painter.drawPath(dot_path)

            return

        sign         = 1.0 if offset > 0.0 else -1.0
        pill_edge_x  = pill_shift_x + sign * (pill_width * 0.5 - radius)
        bridge_ratio = max(0.0, 1.0 - max(0.0, distance - 3.5) / (Constants.CURSOR_ISLAND_BRIDGE_END_PX - 3.5))
        mid_x        = (pill_edge_x + dot_center_x) * 0.5
        end_half_y   = max(dot_radius, height * 0.5) * 0.92
        waist_y      = max(0.4, end_half_y * bridge_ratio * 0.85)

        bridge_path = QPainterPath()
        bridge_path.moveTo(pill_edge_x, -end_half_y)
        bridge_path.quadTo(
            mid_x,
            -waist_y,
            dot_center_x,
            -dot_radius * 0.92
        )

        bridge_path.lineTo(dot_center_x, dot_radius * 0.92)
        bridge_path.quadTo(
            mid_x,
            waist_y,
            pill_edge_x,
            end_half_y
        )
        bridge_path.closeSubpath()

        merged_path = pill_path.united(bridge_path).united(dot_path)
        
        painter.drawPath(merged_path)

    def draw_glyph_grab_details(
            self,
            painter: QPainter,
            width:   float
        ) -> None:

        grab = self.read_float_property(self.glyph_grab_property, 0.0)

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
            QRectF(
                -wing_offset - wing_width,
                -wing_height * 0.5,
                wing_width,
                wing_height
            ),
            1.1,
            1.1
        )
        
        painter.drawRoundedRect(
            QRectF(
                wing_offset,
                -wing_height * 0.5,
                wing_width,
                wing_height
            ),
            1.1,
            1.1
        )

    def draw_keyframe_aim_dots(
            self,
            painter: QPainter,
            width:   float
        ) -> None:

        dots_progress = self.read_float_property(self.aim_dots_property, 0.0)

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
            width:   float
        ) -> None:

        progress = self.read_float_property(self.drag_lines_property, 0.0)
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

        line_color = QColor(
            255,
            255,
            255,
            int(235 * fade_out)
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line_color)

        for index, ratio in enumerate(line_ratios):
            begin_t    = 0.06 + index * 0.13
            raw_fill   = max(0.0, min(1.0, (progress - begin_t) / 0.16))
            eased_fill = LoomEngine.Easing.ease_out_cubic(raw_fill)

            if eased_fill <= 0.01:
                continue

            line_width = inner_width * ratio * eased_fill
            line_y     = start_y + index * line_spacing

            painter.drawRoundedRect(
                QRectF(
                    start_x,
                    line_y,
                    line_width,
                    line_height
                ),
                line_height * 0.5,
                line_height * 0.5
            )

    def draw_forbidden_cutout(
            self,
            painter: QPainter,
            width:   float,
            height:  float
        ) -> None:

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(
            QColor(
                0,
                0,
                0,
                255
            )
        )

        bar_width     = width * Constants.CURSOR_FORBIDDEN_BAR_WIDTH_RATIO
        bar_height    = height * Constants.CURSOR_FORBIDDEN_BAR_HEIGHT_RATIO
        bar_rectangle = QRectF(
            -bar_width  * 0.5,
            -bar_height * 0.5,
            bar_width,
            bar_height
        )

        painter.drawRoundedRect(bar_rectangle, bar_height * 0.5, bar_height * 0.5)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def draw_scroll_orbit(
            self,
            painter:      QPainter,
            center:       QPointF,
            fill_color:   QColor,
            stroke_color: QColor
        ) -> None:

        if not self.is_orbit_eligible_mode(self.mode):
            return

        progress = max(0.0, min(1.0, self.read_float_property(self.scroll_orbit_progress_property, 0.0)))

        if progress <= 0.005:
            return

        angle_radians = math.radians(self.read_float_property(self.scroll_orbit_angle_property, 0.0))
        orbit_radius  = 21.0 * progress
        dot_radius    = 3.2 * progress
        orbit_center  = QPointF(
            center.x() + math.cos(angle_radians) * orbit_radius,
            center.y() + math.sin(angle_radians) * orbit_radius
        )

        dot_color = QColor(fill_color if fill_color.alpha() > 2 else stroke_color)

        if dot_color.alpha() <= 2:
            dot_color = QColor(255, 255, 255)

        dot_color.setAlpha(int(dot_color.alpha() * progress))
        
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_color)
        painter.drawEllipse(orbit_center, dot_radius, dot_radius)

    def paintEvent(self, event: QPaintEvent) -> None:
        opacity = self.read_float_property(self.opacity_property, 1.0)

        if not self.enabled or opacity <= 0.005:
            self.last_dirty_rectangle = QRect()

            if self.use_native_surface:
                self.clear_surface()

            return

        self.last_dirty_rectangle = self.compute_cursor_paint_rect()

        size           = self.read_property(self.size_property, QSizeF(*Constants.CURSOR_NORMAL_SIZE))
        radius         = self.read_float_property(self.corner_radius_property, Constants.CURSOR_NORMAL_RADIUS)
        fill_color     = self.read_property(self.fill_color_property, QColor(*Constants.CURSOR_NORMAL_FILL))
        stroke_color   = self.read_property(self.stroke_color_property, QColor(*Constants.CURSOR_NORMAL_STROKE))
        stroke_width   = self.read_float_property(self.stroke_width_property, Constants.CURSOR_NORMAL_STROKE_WIDTH)
        angle          = self.read_float_property(self.rotation_property, 0.0)
        press_scale    = self.read_float_property(self.press_scale_property, 1.0)
        pulse_scale    = self.read_float_property(self.pulse_scale_property, 1.0)
        close_scale    = self.read_float_property(self.close_scale_property, 1.0)

        center         = QPointF(self.frame_center) if (self.use_native_surface and self.frame_center is not None) else self.compute_cursor_center()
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

        painter.save()
        painter.translate(center)
        painter.rotate(angle)
        painter.scale(total_scale, total_scale)

        if stroke_width > 0.1 and stroke_color.alpha() > 2:
            pen = QPen(
                stroke_color,
                stroke_width,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin
            )

        else:
            pen = QPen(Qt.GlobalColor.transparent, 0.0)

        painter.setPen(pen)
        painter.setBrush(fill_color if fill_color.alpha() > 2 else Qt.BrushStyle.NoBrush)

        use_island = self.mode == CursorMode.DRAGGABLE_VALUE or abs(self.read_float_property(self.island_dot_offset_property, 0.0)) > 0.5
        use_rubber = (
            self.mode == CursorMode.NORMAL
            and self.tail_position is not None
            and self.read_float_property(self.snap_property, 0.0) <= 0.05
            and abs(width - height) <= 1.5
        )

        if use_island:
            self.draw_dynamic_island(
                painter,
                width,
                height,
                clamped_radius
            )

        elif use_rubber:
            painter.restore()
            painter.save()
            painter.setPen(pen)
            painter.setBrush(fill_color if fill_color.alpha() > 2 else Qt.BrushStyle.NoBrush)
            self.draw_rubber_cursor(
                painter,
                center,
                self.tail_position,
                width * 0.5 * total_scale
            )

        else:
            painter.drawRoundedRect(QRectF(
                -width * 0.5,
                -height * 0.5,
                width,
                height
            ), clamped_radius, clamped_radius)

        if self.mode == CursorMode.GLYPH_HOVER or self.read_float_property(self.glyph_grab_property, 0.0) > 0.01:
            self.draw_glyph_grab_details(painter, width)

        if self.mode == CursorMode.KEYFRAME_AIM or self.read_float_property(self.aim_dots_property, 0.0) > 0.01:
            self.draw_keyframe_aim_dots(painter, width)

        if self.mode == CursorMode.DRAG_DROP:
            self.draw_drag_drop_lines(painter, width)

        if self.mode == CursorMode.FORBIDDEN:
            self.draw_forbidden_cutout(painter, width, height)

        painter.restore()
        self.draw_scroll_orbit(
            painter,
            center,
            fill_color,
            stroke_color
        )

        painter.end()

    # Rubber Cursor

    def is_rubber_tail_eligible(self) -> bool:
        size = self.read_property(self.size_property, QSizeF(*Constants.CURSOR_NORMAL_SIZE))

        return (
            self.rubber_tail_enabled                                  and
            self.mode == CursorMode.NORMAL                            and
            self.cursor_visible                                       and
            self.read_float_property(self.snap_property, 0.0) <= 0.05 and
            abs(float(size.width()) - float(size.height())) <= 1.5
        )

    def clamp_tail_distance(self, center: QPointF) -> float:
        delta_x  = center.x() - self.tail_position.x()
        delta_y  = center.y() - self.tail_position.y()
        distance = math.hypot(delta_x, delta_y)

        if distance > 28.0:
            ratio              = 28.0 / distance
            self.tail_position = QPointF(center.x() - delta_x * ratio, center.y() - delta_y * ratio)
            return 28.0

        return distance

    def activate_rubber_tail(self) -> None:
        if not self.is_rubber_tail_eligible():
            self.reset_rubber_tail()
            return

        center = self.compute_cursor_center()

        if self.tail_position is None:
            self.tail_position = QPointF(center)
            return

        distance = self.clamp_tail_distance(center)

        if distance <= 0.4:
            return

        if not self.tail_engine_held:
            self.tail_engine_held    = True
            self.last_tail_timestamp = time.perf_counter()
            LoomEngine.ui_engine.acquire()

    def reset_rubber_tail(self) -> None:
        self.tail_position       = None
        self.last_tail_timestamp = 0.0

        if self.tail_engine_held:
            self.tail_engine_held = False
            LoomEngine.ui_engine.release()

    def update_rubber_tail(self) -> None:
        if not self.is_rubber_tail_eligible() or self.tail_position is None:
            self.reset_rubber_tail()
            self.request_cursor_update()

            return

        now                      = time.perf_counter()
        delta_sec                = min(0.05, now - self.last_tail_timestamp) if self.last_tail_timestamp > 0.0 else 0.016
        self.last_tail_timestamp = now
        center                   = self.compute_cursor_center()
        blend                    = 1.0 - math.exp(-delta_sec / 0.045)

        self.tail_position = QPointF(
            self.tail_position.x() + (center.x() - self.tail_position.x()) * blend,
            self.tail_position.y() + (center.y() - self.tail_position.y()) * blend
        )

        distance = self.clamp_tail_distance(center)

        if distance <= 0.35:
            self.tail_position = QPointF(center)

            if self.tail_engine_held:
                self.tail_engine_held = False
                LoomEngine.ui_engine.release()

        self.request_cursor_update()

    def draw_rubber_cursor(
            self,
            painter:     QPainter,
            center:      QPointF,
            tail:        QPointF,
            head_radius: float
        ) -> None:

        delta_x  = center.x() - tail.x()
        delta_y  = center.y() - tail.y()
        distance = math.hypot(delta_x, delta_y)

        if distance <= 0.4:
            painter.drawEllipse(center, head_radius, head_radius)
            return

        tail_radius   = head_radius * max(0.70, 1.0 - distance * 0.012)
        waist_radius  = head_radius * max(0.55, 1.0 - distance * 0.018)
        angle_degrees = math.degrees(math.atan2(delta_y, delta_x))

        path = QPainterPath()
        path.moveTo(0.0, -head_radius)

        path.arcTo(QRectF(
            -head_radius,
            -head_radius,
            head_radius * 2.0,
            head_radius * 2.0
        ), 90.0, -180.0)
        
        path.quadTo(
            -distance * 0.5,
            waist_radius,
            -distance,
            tail_radius
        )
        
        path.arcTo(QRectF(
            -distance - tail_radius,
            -tail_radius,
            tail_radius * 2.0,
            tail_radius * 2.0
        ), 270.0, -180.0)
        
        path.quadTo(
            -distance * 0.5,
            -waist_radius,
            0.0,
            -head_radius
        )
        
        path.closeSubpath()

        painter.save()
        painter.translate(center)
        painter.rotate(angle_degrees)
        painter.drawPath(path)
        painter.restore()