from __future__ import annotations

import time

from weakref import WeakKeyDictionary

from PyQt6 import sip

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QPoint,
    QObject
)

from PyQt6.QtGui import (
    QPen,
    QColor
)

from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from PyQt6.QtWidgets import (
    QMenu,
    QFrame,
    QLabel,
    QWidget,
    QMainWindow,
    QApplication,
    QGraphicsView,
    QStackedWidget,
    QAbstractScrollArea,
    QGraphicsColorizeEffect
)

from System.Common                              import Constants
from System.Interface                           import Widgets
from System.Interface.Animation                 import LoomEngine
from System.Views.Compositor.Timeline           import ScrollableContent
from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

# ADHD Mode Manager

class ADHDModeManager(QObject):
    FRAME_INTERVAL_SEC = 1.0 / 60.0
    HUE_SPEED_CPS      = 0.28

    SKIP_CLASS_NAMES = frozenset(
        {
            "AnimatedCursorOverlay",
            "WindowAnimationOverlay",
            "StartupFadeOverlay",
            "FadeOverlay",
            "ProjectDeletionGlitchOverlay",
            "PortalGunOverlay",
            "AuditSimulationWidget",
            "CassetteCanvasWidget"
        }
    )

    ATOMIC_CONTAINER_CLASS_NAMES = frozenset(
        {
            "SliderWithLabel",
            "CheckboxWithLabel",
            "SelectorWithLabel",
            "DelaySetupper",
            "TutorialResetter",
            "DraggableValueControl",
            "CycleButton",
            "SegmentedStrip",
            "Selector",
            "TrimmingWaveformWidget",
            "TrackItemWidget",
            "LayerRowWidget"
        }
    )

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.enabled                 = False
        self.engine_acquired         = False
        self.tick_connected          = False
        self.event_filter_installed  = False
        self.last_tick_sec           = 0.0

        self.widget_effects          = WeakKeyDictionary()
        self.item_effects            = WeakKeyDictionary()
        self.saved_window_colors     = WeakKeyDictionary()
        self.saved_renderer_colors   = WeakKeyDictionary()
        self.saved_scene_item_colors = WeakKeyDictionary()

        Constants.current_settings.setting_changed.connect(self.on_setting_changed)
        Constants.current_settings.settings_reloaded.connect(self.sync_from_settings)

        self.sync_from_settings()

    # Settings and Lifecycle

    def on_setting_changed(
            self,
            key:   str,
            value: object
        ) -> None:

        if key == "adhd_mode":
            self.sync_from_settings()

    def sync_from_settings(self) -> None:
        should_enable = bool(Constants.current_settings.get("adhd_mode", False))

        if should_enable == self.enabled:
            return

        if should_enable:
            self.enable()
            return

        self.disable()

    def enable(self) -> None:
        if self.enabled:
            return

        self.enabled       = True
        self.last_tick_sec = 0.0

        application = QApplication.instance()

        if application is not None and not self.event_filter_installed:
            application.installEventFilter(self)
            self.event_filter_installed = True

        if not self.engine_acquired:
            LoomEngine.ui_engine.acquire()
            self.engine_acquired = True

        if not self.tick_connected:
            LoomEngine.ui_engine.updated.connect(self.on_engine_updated)
            self.tick_connected = True

        self.apply_frame(force = True)

    def disable(self) -> None:
        if not self.enabled:
            return

        self.enabled = False

        application = QApplication.instance()

        if application is not None and self.event_filter_installed:
            application.removeEventFilter(self)
            self.event_filter_installed = False

        if self.tick_connected:
            try:
                LoomEngine.ui_engine.updated.disconnect(self.on_engine_updated)

            except (TypeError, RuntimeError):
                pass

            self.tick_connected = False

        if self.engine_acquired:
            LoomEngine.ui_engine.release()
            self.engine_acquired = False

        self.restore_all()

    def cleanup(self) -> None:
        try:
            Constants.current_settings.setting_changed.disconnect(self.on_setting_changed)

        except (TypeError, RuntimeError):
            pass

        try:
            Constants.current_settings.settings_reloaded.disconnect(self.sync_from_settings)

        except (TypeError, RuntimeError):
            pass

        self.disable()

    # Event Filtering

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if not self.enabled:
            return False

        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget):
            if not sip.isdeleted(watched) and watched.isVisible():
                self.apply_widget_recursive(
                    watched,
                    self.current_base_hue(),
                    depth         = 0,
                    sibling_index = 0
                )

        return False

    # Tick Processing

    def current_base_hue(self) -> float:
        return (time.perf_counter() * self.HUE_SPEED_CPS) % 1.0

    def on_engine_updated(self) -> None:
        if not self.enabled:
            return

        self.apply_frame(force = False)

    def apply_frame(self, force: bool = False) -> None:
        now_sec = time.perf_counter()

        if not force and (now_sec - self.last_tick_sec) < self.FRAME_INTERVAL_SEC:
            return

        self.last_tick_sec = now_sec
        base_hue           = (now_sec * self.HUE_SPEED_CPS) % 1.0

        for window_index, top_window in enumerate(QApplication.topLevelWidgets()):
            if sip.isdeleted(top_window) or not top_window.isVisible():
                continue

            self.apply_widget_recursive(
                top_window,
                base_hue,
                depth         = 0,
                sibling_index = window_index
            )

    # Color Calculation

    def resolve_hue(
            self,
            widget:        QWidget,
            base_hue:      float,
            depth:         int,
            sibling_index: int
        ) -> float:

        window = widget.window()

        if window is not None and window is not widget and not sip.isdeleted(window) and window.isAncestorOf(widget):
            position = widget.mapTo(window, QPoint(0, 0))
            offset   = position.x() * 0.00045 + position.y() * 0.00065

        else:
            offset = depth * 0.06 + sibling_index * 0.04

        return (base_hue + offset) % 1.0

    # Recursive Widget Targeting

    def should_apply_colorize_to_widget(self, widget: QWidget) -> bool:
        if isinstance(widget, (QMainWindow, QStackedWidget, QAbstractScrollArea, QMenu)):
            return False

        if widget.__class__.__name__ in self.ATOMIC_CONTAINER_CLASS_NAMES:
            return True

        visible_child_widgets = [
            child
            for child in widget.children()
            if isinstance(child, QWidget) and not sip.isdeleted(child) and child.isVisible()
        ]

        if not visible_child_widgets:
            return True

        if isinstance(widget, QFrame) and all(isinstance(child, QLabel) for child in visible_child_widgets):
            return True

        return False

    def remove_managed_widget_effect(self, widget: QWidget) -> None:
        managed_effect = self.widget_effects.pop(widget, None)

        if managed_effect is None or sip.isdeleted(widget):
            return

        if not sip.isdeleted(managed_effect) and widget.graphicsEffect() is managed_effect:
            widget.setGraphicsEffect(None)

    def apply_widget_effect(
            self,
            widget: QWidget,
            hue:    float
        ) -> None:

        effect = self.widget_effects.get(widget)

        if effect is None or sip.isdeleted(effect) or widget.graphicsEffect() is not effect:
            effect = QGraphicsColorizeEffect(widget)
            effect.setStrength(0.82)
            widget.setGraphicsEffect(effect)
            self.widget_effects[widget] = effect

        effect.setColor(QColor.fromHsvF(hue, 0.90, 1.0))

    def recurse_children(
            self,
            widget:      QWidget,
            base_hue:    float,
            depth:       int,
            skip_widget: QWidget | None = None
        ) -> None:

        sibling_index = 0

        for child in widget.children():
            if not isinstance(child, QWidget):
                continue

            if child is skip_widget or sip.isdeleted(child) or not child.isVisible():
                continue

            self.apply_widget_recursive(
                child,
                base_hue,
                depth,
                sibling_index
            )
            sibling_index += 1

    def apply_widget_recursive(
            self,
            widget:        QWidget,
            base_hue:      float,
            depth:         int,
            sibling_index: int
        ) -> None:

        if widget is None or sip.isdeleted(widget) or not widget.isVisible():
            return

        if widget.__class__.__name__ in self.SKIP_CLASS_NAMES:
            return

        if isinstance(widget, FloatingWindowGPU):
            self.update_floating_window_gl(
                widget,
                base_hue,
                depth,
                sibling_index
            )
            self.recurse_children(widget, base_hue, depth + 1)
            return

        if isinstance(widget, QOpenGLWidget):
            self.recurse_children(widget, base_hue, depth + 1)
            return

        if isinstance(widget, QGraphicsView):
            if isinstance(widget, ScrollableContent):
                self.update_timeline_view(widget, base_hue)

            viewport      = widget.viewport()
            skip_viewport = viewport if isinstance(viewport, QOpenGLWidget) else None
            self.recurse_children(
                widget,
                base_hue,
                depth + 1,
                skip_widget = skip_viewport
            )
            return

        existing_effect = widget.graphicsEffect()
        managed_effect  = self.widget_effects.get(widget)

        if existing_effect is not None and existing_effect is not managed_effect:
            self.widget_effects.pop(widget, None)
            self.recurse_children(widget, base_hue, depth + 1)
            return

        if widget.isWindow() and widget.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            self.remove_managed_widget_effect(widget)
            self.recurse_children(widget, base_hue, depth + 1)
            return

        if self.should_apply_colorize_to_widget(widget):
            hue = self.resolve_hue(
                widget,
                base_hue,
                depth,
                sibling_index
            )
            self.apply_widget_effect(widget, hue)
            return

        self.remove_managed_widget_effect(widget)
        self.recurse_children(widget, base_hue, depth + 1)

    # OpenGL Floating Windows

    def update_floating_window_gl(
            self,
            window:        QWidget,
            base_hue:      float,
            depth:         int,
            sibling_index: int
        ) -> None:

        if window not in self.saved_window_colors:
            self.saved_window_colors[window] = (
                list(window.rect_color),
                list(window.border_color)
            )

        hue          = self.resolve_hue(
            window,
            base_hue,
            depth,
            sibling_index
        )
        rect_alpha   = float(window.rect_color[3])   if len(window.rect_color)   >= 4 else 1.0
        border_alpha = float(window.border_color[3]) if len(window.border_color) >= 4 else 1.0

        rect_color   = QColor.fromHsvF(hue, 0.62, 0.22)
        border_color = QColor.fromHsvF((hue + 0.08) % 1.0, 0.85, 0.90)

        window.rect_color   = [rect_color.redF(),   rect_color.greenF(),   rect_color.blueF(),   rect_alpha]
        window.border_color = [border_color.redF(), border_color.greenF(), border_color.blueF(), border_alpha]
        window.update()

    # Compositor Timeline and Scene Items

    def update_timeline_view(
            self,
            view:     ScrollableContent,
            base_hue: float
        ) -> None:

        renderer = view.renderer

        if renderer is not None and not sip.isdeleted(renderer):
            if renderer not in self.saved_renderer_colors:
                self.saved_renderer_colors[renderer] = {
                    "bg":          QColor(renderer.cached_background_color),
                    "ruler":       QPen(renderer.cached_ruler_pen),
                    "beat":        QPen(renderer.cached_beat_pen),
                    "track_white": QPen(renderer.cached_track_white_pen),
                    "track_dim":   QPen(renderer.cached_track_dimmed_pen)
                }

            renderer.cached_background_color = QColor.fromHsvF(base_hue, 0.55, 0.12)
            renderer.cached_ruler_pen        = QPen(QColor.fromHsvF((base_hue + 0.18) % 1.0, 0.85, 1.0), 0.5)
            renderer.cached_beat_pen         = QPen(QColor.fromHsvF((base_hue + 0.36) % 1.0, 0.85, 0.85), 1, Qt.PenStyle.DotLine)
            renderer.cached_track_white_pen  = QPen(QColor.fromHsvF((base_hue + 0.54) % 1.0, 0.80, 1.0))
            renderer.cached_track_dimmed_pen = QPen(QColor.fromHsvF((base_hue + 0.54) % 1.0, 0.65, 0.55))

        playhead = getattr(view, "playhead", None)

        if playhead is not None and not sip.isdeleted(playhead):
            if playhead not in self.saved_scene_item_colors:
                self.saved_scene_item_colors[playhead] = {
                    "pen_color": QColor(playhead.cached_pen.color())
                }

            playhead.cached_pen.setColor(QColor.fromHsvF((base_hue + 0.72) % 1.0, 0.95, 1.0))

        marquee = getattr(view, "marquee_item", None)

        if marquee is not None and not sip.isdeleted(marquee):
            if marquee not in self.saved_scene_item_colors:
                self.saved_scene_item_colors[marquee] = {
                    "brush_color": QColor(marquee.cached_brush_color),
                    "pen_color":   QColor(marquee.cached_pen_color)
                }

            marquee_color = QColor.fromHsvF((base_hue + 0.82) % 1.0, 0.90, 1.0)
            marquee.cached_brush_color.setRgb(marquee_color.red(), marquee_color.green(), marquee_color.blue())
            marquee.cached_pen_color.setRgb(marquee_color.red(), marquee_color.green(), marquee_color.blue())

        viewport = view.viewport()

        if viewport is None or sip.isdeleted(viewport):
            return

        scene = view.scene

        if scene is not None and not sip.isdeleted(scene):
            visible_rect          = view.mapToScene(viewport.rect()).boundingRect()
            visible_items         = scene.items(visible_rect)
            active_visible_glyphs = set()

            for item in visible_items:
                if sip.isdeleted(item):
                    continue

                if not isinstance(item, Widgets.GlyphItem):
                    continue

                if not item.isVisible() or item.is_occluded:
                    continue

                active_visible_glyphs.add(item)

                existing_item_effect = item.graphicsEffect()
                managed_effect       = self.item_effects.get(item)

                if existing_item_effect is not None and existing_item_effect is not managed_effect:
                    continue

                if managed_effect is None or sip.isdeleted(managed_effect):
                    managed_effect = QGraphicsColorizeEffect(item)
                    managed_effect.setStrength(0.85)
                    item.setGraphicsEffect(managed_effect)
                    self.item_effects[item] = managed_effect

                item_hue = (base_hue + item.glyph_id * 0.07 + item.pos().y() * 0.001) % 1.0
                managed_effect.setColor(QColor.fromHsvF(item_hue, 0.90, 1.0))

            for item, effect in list(self.item_effects.items()):
                if item in active_visible_glyphs:
                    continue

                self.item_effects.pop(item, None)

                if not sip.isdeleted(item) and not sip.isdeleted(effect) and item.graphicsEffect() is effect:
                    item.setGraphicsEffect(None)

        viewport.update()

    # Restoration

    def restore_all(self) -> None:
        for widget, effect in list(self.widget_effects.items()):
            if sip.isdeleted(widget):
                continue

            if not sip.isdeleted(effect) and widget.graphicsEffect() is effect:
                widget.setGraphicsEffect(None)

            widget.update()

        self.widget_effects.clear()

        for item, effect in list(self.item_effects.items()):
            if sip.isdeleted(item):
                continue

            if not sip.isdeleted(effect) and item.graphicsEffect() is effect:
                item.setGraphicsEffect(None)

            item.update()

        self.item_effects.clear()

        for window, (original_rect_color, original_border_color) in list(self.saved_window_colors.items()):
            if sip.isdeleted(window):
                continue

            if isinstance(window, FloatingWindowGPU):
                window.set_rect_color(*original_rect_color)
                window.set_border_color(*original_border_color)

            else:
                window.rect_color   = list(original_rect_color)
                window.border_color = list(original_border_color)

            window.update()

        self.saved_window_colors.clear()

        for renderer, original_colors in list(self.saved_renderer_colors.items()):
            if sip.isdeleted(renderer):
                continue

            renderer.cached_background_color = original_colors["bg"]
            renderer.cached_ruler_pen        = original_colors["ruler"]
            renderer.cached_beat_pen         = original_colors["beat"]
            renderer.cached_track_white_pen  = original_colors["track_white"]
            renderer.cached_track_dimmed_pen = original_colors["track_dim"]

        self.saved_renderer_colors.clear()

        for item, original_colors in list(self.saved_scene_item_colors.items()):
            if sip.isdeleted(item):
                continue

            if isinstance(item, Widgets.PlayheadItem) and "pen_color" in original_colors:
                item.cached_pen.setColor(original_colors["pen_color"])

            elif isinstance(item, Widgets.MarqueeItem):
                if "brush_color" in original_colors:
                    brush_color = original_colors["brush_color"]
                    item.cached_brush_color.setRgb(brush_color.red(), brush_color.green(), brush_color.blue())

                if "pen_color" in original_colors:
                    pen_color = original_colors["pen_color"]
                    item.cached_pen_color.setRgb(pen_color.red(), pen_color.green(), pen_color.blue())

            item.update()

        self.saved_scene_item_colors.clear()

        for top_window in QApplication.topLevelWidgets():
            if sip.isdeleted(top_window) or not top_window.isVisible():
                continue

            for view in top_window.findChildren(QGraphicsView):
                if not sip.isdeleted(view) and view.viewport() is not None:
                    view.viewport().update()

            top_window.update()