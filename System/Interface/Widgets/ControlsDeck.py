from __future__ import annotations

import math

from PyQt6.QtCore import (
    Qt,
    QSize
)

from PyQt6.QtGui import (
    QImage,
    QPainter,
    QTransform,
    QPaintEvent,
    QResizeEvent
)

from PyQt6.QtWidgets import QWidget

from System.Common    import Styles
from System.Interface import Widgets

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Snapshot Helpers

def render_widget_snapshot(widget: QWidget) -> QImage:
    pixel_ratio = widget.devicePixelRatioF()
    image_size  = QSize(
        max(1, int(round(widget.width()  * pixel_ratio))),
        max(1, int(round(widget.height() * pixel_ratio)))
    )

    snapshot = QImage(image_size, QImage.Format.Format_ARGB32_Premultiplied)
    snapshot.setDevicePixelRatio(pixel_ratio)
    snapshot.fill(Qt.GlobalColor.transparent)

    painter = QPainter(snapshot)
    painter.setRenderHints(
        QPainter.RenderHint.Antialiasing          |
        QPainter.RenderHint.SmoothPixmapTransform
    )

    widget.render(painter)
    painter.end()

    return snapshot

def activate_widget_layout(
        widget:           QWidget,
        target_width_px:  int,
        target_height_px: int
    ) -> None:

    widget.setGeometry(
        0,
        0,
        target_width_px,
        target_height_px
    )

    widget.ensurePolished()

    if widget.layout() is not None:
        widget.layout().activate()

    for child_widget in widget.findChildren(QWidget):
        child_widget.ensurePolished()

        if child_widget.layout() is not None:
            child_widget.layout().activate()

# Animated Controls Deck

class AnimatedControlsDeck(Lifecycle.LoomAnimationMixin, QWidget):
    def __init__(
            self,
            panels:        list[QWidget],
            minimum_width: int            = 540,
            parent:        QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.panels        = list(panels)
        self.minimum_width = minimum_width
        self.current_panel = panels[0] if panels else None
        self.pending_panel = None
        self.is_flipping   = False
        self.flip_progress = 1.0
        self.old_snapshot  = None
        self.new_snapshot  = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(Styles.Other.Transparent)

        for panel in self.panels:
            panel.setParent(self)
            panel.setVisible(panel is self.current_panel)

        self.flip_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "controls_flip",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_flip_progress_changed
        )

        self.compute_fixed_dimensions()

    # Sizing

    def compute_fixed_dimensions(self) -> None:
        maximum_width  = self.minimum_width
        maximum_height = 100

        for panel in self.panels:
            panel.ensurePolished()

            if panel.layout() is not None:
                panel.layout().activate()

            hint           = panel.sizeHint()
            minimum_hint   = panel.minimumSizeHint()
            maximum_width  = max(maximum_width,  hint.width(),  minimum_hint.width())
            maximum_height = max(maximum_height, hint.height(), minimum_hint.height())

        self.setFixedSize(maximum_width, maximum_height)

        for panel in self.panels:
            panel.setGeometry(
                0,
                0,
                maximum_width,
                maximum_height
            )

    # Panel Transitions

    def set_current_panel(
            self,
            target_panel: QWidget,
            animated:     bool = True
        ) -> None:

        if target_panel not in self.panels:
            return

        if target_panel is self.current_panel and not self.is_flipping:
            return

        if target_panel is self.pending_panel and self.is_flipping:
            return

        if not animated or not self.isVisible() or self.current_panel is None:
            self.apply_immediate_panel(target_panel)
            return

        source_panel = self.pending_panel if self.is_flipping and self.pending_panel is not None else self.current_panel

        if source_panel is target_panel:
            return

        self.start_flip_transition(source_panel, target_panel)

    def apply_immediate_panel(self, target_panel: QWidget) -> None:
        self.flip_handle.stop()

        self.is_flipping   = False
        self.pending_panel = None
        self.old_snapshot  = None
        self.new_snapshot  = None
        self.current_panel = target_panel

        for panel in self.panels:
            panel.setGeometry(self.rect())
            panel.setVisible(panel is target_panel)

        self.update()

    def start_flip_transition(
            self,
            source_panel: QWidget,
            target_panel: QWidget
        ) -> None:

        activate_widget_layout(source_panel, self.width(), self.height())
        activate_widget_layout(target_panel, self.width(), self.height())

        for child_slider in target_panel.findChildren(Widgets.SliderWithLabel):
            child_slider.skip_show_animation()

        self.old_snapshot  = render_widget_snapshot(source_panel)
        self.new_snapshot  = render_widget_snapshot(target_panel)
        self.pending_panel = target_panel

        for panel in self.panels:
            panel.setVisible(False)

        self.is_flipping   = True
        self.flip_progress = 0.0

        self.flip_handle.stop()
        self.flip_handle.set_base(0.0)
        self.flip_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 260,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            finished                   = self.on_flip_finished
        )

    def on_flip_progress_changed(self, value: float) -> None:
        self.flip_progress = float(value)
        self.update()

    def on_flip_finished(self) -> None:
        if not self.is_flipping:
            return

        self.is_flipping   = False
        self.flip_progress = 1.0

        if self.pending_panel is not None:
            self.current_panel = self.pending_panel
            self.pending_panel = None

        for panel in self.panels:
            panel.setGeometry(self.rect())
            panel.setVisible(panel is self.current_panel)

        self.old_snapshot = None
        self.new_snapshot = None
        self.update()

    # Events

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        for panel in self.panels:
            panel.setGeometry(self.rect())

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.is_flipping:
            return

        progress  = max(0.0, min(1.0, self.flip_progress))
        is_second = progress >= 0.5
        snapshot  = self.new_snapshot if is_second else self.old_snapshot

        if snapshot is None or snapshot.isNull():
            return

        phase         = ((progress - 0.5) * 2.0) if is_second else (progress * 2.0)
        angle_degrees = (75.0 * (1.0 - phase))   if is_second else (-75.0 * phase)
        opacity       = phase                    if is_second else (1.0 - phase)
        depth_scale   = 1.0 - 0.08 * math.sin(math.radians(abs(angle_degrees)))

        center_x = float(self.width())  * 0.5
        center_y = float(self.height()) * 0.5

        transform = QTransform()
        transform.translate(center_x, center_y)
        transform.scale(depth_scale, depth_scale)
        transform.rotate(angle_degrees, Qt.Axis.XAxis)
        transform.translate(-center_x, -center_y)

        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.SmoothPixmapTransform
        )

        painter.setOpacity(max(0.0, min(1.0, opacity)))
        painter.setTransform(transform)
        painter.drawImage(self.rect(), snapshot)
        
        painter.end()