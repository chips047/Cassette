from __future__ import annotations

from PyQt6.QtGui import (
    QColor,
    QImage,
    QPixmap,
    QPainter,
    QPaintEvent
)

from PyQt6.QtWidgets import QWidget
from PyQt6.QtCore    import pyqtSignal

from System.Common   import Constants
from System.Services import Haptics

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Project Deletion Transition

class ProjectDeletionGlitchOverlay(Lifecycle.LoomAnimationMixin, QWidget):
    finished         = pyqtSignal()
    fade_out_started = pyqtSignal()

    def __init__(
            self,
            snapshot: QPixmap,
            parent:   QWidget
        ) -> None:

        super().__init__(parent)

        inverted_image = snapshot.toImage()
        inverted_image.invertPixels(QImage.InvertMode.InvertRgb)

        self.snapshot       = QPixmap.fromImage(inverted_image)
        self.deletion_error = None

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "deletion_overlay_opacity",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_opacity_changed
        )

    # Animation Callbacks

    def on_opacity_changed(self, value: float) -> None:
        self.update()

    def on_fade_in_finished(self) -> None:
        if Constants.DELETION_HOLD_DURATION_MS <= 0:
            self.on_hold_finished()
            return

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, 1.0), (1.0, 1.0)],
            duration_ms                = Constants.DELETION_HOLD_DURATION_MS,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            finished                   = self.on_hold_finished
        )

    def on_hold_finished(self) -> None:
        self.fade_out_started.emit()

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, 1.0), (1.0, 0.0)],
            duration_ms                = Constants.DELETION_FADE_OUT_DURATION_MS,
            easing_function            = LoomEngine.Easing.ease_in_out_cubic,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            finished                   = self.on_fade_out_finished
        )

    def on_fade_out_finished(self) -> None:
        self.finished.emit()

    # Control and Painting

    def start(self) -> None:
        parent_widget = self.parentWidget()

        if parent_widget is None:
            raise RuntimeError("Project deletion overlay requires a parent widget")

        self.setGeometry(parent_widget.rect())
        self.show()
        self.raise_()

        Haptics.ui_haptics.deletion_snap_echo(setting_key = "deletion_haptics")

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = Constants.DELETION_FADE_IN_DURATION_MS,
            easing_function            = LoomEngine.Easing.ease_in_out_cubic,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            finished                   = self.on_fade_in_finished
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.snapshot.isNull():
            return

        opacity = max(0.0, min(1.0, float(self.opacity_handle.value)))

        if opacity <= 0.001:
            return

        painter = QPainter(self)
        painter.setOpacity(opacity)
        painter.drawPixmap(0, 0, self.snapshot)
        painter.fillRect(self.rect(), QColor(
            0,
            0,
            0,
            115
        ))