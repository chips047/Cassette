from __future__ import annotations

from PyQt6.QtCore import (
    Qt,
    QSize,
    QRectF,
    QEvent,
    QTimer,
    pyqtSignal
)

from PyQt6.QtGui import (
    QPen,
    QColor,
    QPainter,
    QEnterEvent,
    QPaintEvent,
    QPainterPath
)

from PyQt6.QtWidgets import (
    QLabel,
    QWidget,
    QCheckBox,
    QHBoxLayout
)

from System.Common import (
    Utils,
    Styles
)

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface import Widgets

# Checkbox

class Checkbox(Lifecycle.LoomAnimationMixin, QCheckBox):
    LABEL_SPACING    = 6
    RESTING_RADIUS   = 4.0
    DEFAULT_BORDER   = "#555555"
    OVERFLOW_PADDING = 4

    def __init__(
            self,
            name:    str,
            default: bool           = False,
            parent:  QWidget | None = None
        ) -> None:

        super().__init__(name, parent)

        self.setFont(Utils.NType(10))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setChecked(default)
        self.setMouseTracking(True)

        self.hovered = False

        self.indicator_scale = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "indicator_scale",
            base_value = 1.0,
            on_change  = self.on_indicator_property_changed
        )

        self.indicator_radius = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "indicator_radius",
            base_value = self.RESTING_RADIUS,
            on_change  = self.on_indicator_property_changed
        )

        self.destroyed.connect(lambda: LoomEngine.ui_engine.unbind_owner(self))

    def on_indicator_property_changed(self, value: float) -> None:
        self.update()

    def content_rect(self) -> QRectF:
        padding = self.OVERFLOW_PADDING
        return QRectF(self.rect().adjusted(
            padding,
            padding,
            -padding,
            -padding
        ))

    def indicator_size(self) -> float:
        return Styles.Metrics.CheckboxSize

    def border_width(self) -> float:
        return Styles.Metrics.GlassBorderThick

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def indicator_colors(self) -> tuple[QColor, QColor]:
        if self.isChecked():
            return QColor(Styles.Colors.NothingAccent), QColor(Styles.Colors.NothingAccent)

        if self.hovered:
            return QColor(Styles.Colors.EffectMenu.Hover), QColor(Styles.Colors.NothingAccentPressed)

        return QColor(Styles.Colors.EffectMenu.Hover), QColor(self.DEFAULT_BORDER)

    def layout_rects(self) -> tuple[QRectF, QRectF]:
        content_rect = self.content_rect()
        size         = self.indicator_size()

        indicator_rect = QRectF(
            content_rect.left(),
            content_rect.top() + (content_rect.height() - size) / 2,
            size,
            size
        )

        label_rect = QRectF(
            indicator_rect.right() + self.LABEL_SPACING,
            content_rect.top() - 1,
            content_rect.right() - indicator_rect.right() - self.LABEL_SPACING,
            content_rect.height()
        )

        return indicator_rect, label_rect

    def sizeHint(self) -> QSize:
        metrics    = self.fontMetrics()
        text_width = metrics.horizontalAdvance(self.text())
        size       = int(self.indicator_size())
        spacing = self.LABEL_SPACING if self.text() else 0
        width   = size + spacing + text_width
        height     = max(size, metrics.height())

        return QSize(width + self.OVERFLOW_PADDING * 2, height + self.OVERFLOW_PADDING * 2)

    def nextCheckState(self) -> None:
        super().nextCheckState()

        tone = 1.1 if self.isChecked() else 0.82

        Player.ui_player.play_sound(
            name        = "Controls/Checkbox/Toggle",
            setting_key = "checkbox_sounds",
            speed       = tone
        )

        Haptics.ui_haptics.snap()

        self.indicator_scale.set_base(1.5)
        self.indicator_radius.set_base(0.0)

        animation_duration_ms = 180

        self.indicator_scale.set_target(
            value           = 1.0,
            duration_ms     = animation_duration_ms,
            easing_function = LoomEngine.Easing.ease_out_quad
        )

        self.indicator_radius.set_target(
            value           = self.RESTING_RADIUS,
            duration_ms     = animation_duration_ms,
            easing_function = LoomEngine.Easing.ease_out_quad
        )

        QTimer.singleShot(animation_duration_ms, Haptics.ui_haptics.step)

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)

        if not self.isEnabled():
            return

        self.hovered = True
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)

        self.hovered = False
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        indicator_rect, label_rect = self.layout_rects()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if not self.isEnabled():
            painter.setOpacity(0.4)

        painter.setPen(QColor(Styles.Colors.FontColor))
        painter.setFont(self.font())
        painter.drawText(label_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.text())

        background_color, border_color = self.indicator_colors()
        border_width                   = self.border_width()

        scale  = self.indicator_scale.value
        radius = self.indicator_radius.value
        center = indicator_rect.center()

        painter.save()
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center)

        stroked_rect = indicator_rect.adjusted(
            border_width / 2,
            border_width / 2,
            -border_width / 2,
            -border_width / 2
        )

        path = QPainterPath()
        path.addRoundedRect(stroked_rect, radius, radius)

        painter.setBrush(background_color)
        painter.setPen(QPen(border_color, border_width))
        painter.drawPath(path)

        painter.restore()

class CheckboxWithLabel(Widgets.BaseControlContainer):
    stateChanged = pyqtSignal(bool)

    def __init__(
            self,
            title:       str,
            description: str,
            default:     bool = False
        ) -> None:

        super().__init__(inner_layout_type = QHBoxLayout)
 
        self.setMaximumHeight(60)
        self.setup_checkbox(title, default)
        self.setup_description(description)

    def setup_checkbox(
            self,
            title:   str,
            default: bool
        ) -> None:

        self.checkbox = Checkbox(title)
        self.checkbox.setChecked(default)
        self.checkbox.toggled.connect(self.stateChanged)
        self.inner_layout.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignVCenter)

    def setup_description(self, description: str) -> None:
        self.description_label = QLabel(description, self.container_background)
        self.description_label.setFont(Utils.NType(10))
        self.description_label.setStyleSheet(Styles.Other.DescriptionLabel)
        self.inner_layout.addWidget(self.description_label, 1, Qt.AlignmentFlag.AlignVCenter)

    def isChecked(self) -> bool:
        return self.checkbox.isChecked()

    def setChecked(self, checked: bool) -> None:
        self.checkbox.setChecked(checked)

    def setValue(self, value: bool) -> None:
        self.setChecked(value)