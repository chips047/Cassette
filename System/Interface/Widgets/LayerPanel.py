from __future__ import annotations

import random

from functools import partial

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QRectF,
    QTimer,
    QObject,
    pyqtSignal
)

from PyQt6.QtGui import (
    QPen,
    QBrush,
    QColor,
    QPainter,
    QShowEvent,
    QMouseEvent,
    QPaintEvent,
    QPainterPath,
    QResizeEvent
)

from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout
)

from System.Common import (
    Utils,
    Styles
)

from System.Services import (
    Player,
    Haptics
)

from System.Interface import Widgets

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

BLEND_MODE_LABELS = {
    "Normal":   "normal",
    "Max":      "max",
    "Add":      "add",
    "Subtract": "subtract",
    "Mask":     "multiply"
}

# Styling Helpers

def apply_layer_button_style(
        button:      Widgets.BaseButton,
        is_selected: bool,
        radius_px:   float
    ) -> None:

    radius_int = int(round(radius_px))
    style_key  = (is_selected, radius_int)

    if button.property("last_layer_style_key") == style_key:
        return

    button.setProperty("last_layer_style_key", style_key)

    if is_selected:
        style_sheet = f"""
            QPushButton {{
              background-color: rgba(0, 0, 0, 75);
              color: #FFFFFF;
              border: none;
              border-radius: {radius_int}px;
            }}
            
            QPushButton:hover {{
              background-color: #8A0A10;
            }}
            
            QPushButton:pressed {{
              background-color: #6E050B;
            }}
            
            QPushButton:disabled {{
              background-color: rgba(0, 0, 0, 35);
              color: rgba(255, 255, 255, 110);
            }}
        """

    else:
        style_sheet = f"""
            QPushButton {{
              background-color: rgba(255, 255, 255, 14);
              color: #FFFFFF;
              border: none;
              border-radius: {radius_int}px;
            }}

            QPushButton:hover {{
              background-color: rgba(255, 255, 255, 30);
            }}
            
            QPushButton:pressed {{
              background-color: rgba(255, 255, 255, 45);
            }}
            
            QPushButton:disabled {{
              background-color: rgba(255, 255, 255, 6);
              color: #555555;
            }}
        """

    button.setStyleSheet(style_sheet)
    button.setProperty("cursor_border_radius", radius_int)

# Layer Row Title Label

class LayerRowTitleLabel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.label_text    = ""
        self.text_color    = QColor(255, 255, 255)
        self.paint_opacity = 1.0

        self.setFont(Utils.NType(9))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(28)

    # Properties

    def set_text(self, text: str) -> None:
        if self.label_text == text:
            return

        self.label_text = text
        self.update()

    def set_color(self, color: QColor) -> None:
        if self.text_color == color:
            return

        self.text_color = color
        self.update()

    def set_paint_opacity(self, opacity: float) -> None:
        clamped = max(0.0, min(1.0, float(opacity)))

        if abs(self.paint_opacity - clamped) < 0.001:
            return

        self.paint_opacity = clamped
        self.update()

    # Events

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.paint_opacity <= 0.001 or not self.label_text:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self.font())

        color = QColor(self.text_color)
        color.setAlpha(int(round(color.alpha() * self.paint_opacity)))

        elided_text = painter.fontMetrics().elidedText(
            self.label_text,
            Qt.TextElideMode.ElideRight,
            max(1, self.width())
        )

        painter.setPen(color)
        painter.drawText(
            self.rect(),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            elided_text
        )

        painter.end()

# Layer Row Widget

class LayerRowWidget(Lifecycle.LoomAnimationMixin, QWidget):
    selected         = pyqtSignal(str)
    toggle_visible   = pyqtSignal(str)
    crop_clicked     = pyqtSignal(str)
    delete_clicked   = pyqtSignal(str)
    geometry_changed = pyqtSignal()
    enter_expanded   = pyqtSignal(str)
    exit_finished    = pyqtSignal(object)

    ROW_HEIGHT_PX          = 40
    ROW_PADDING_PX         = 6
    BUTTON_CORNER_SELECTED = 8.0
    BUTTON_CORNER_IDLE     = 14.0

    def __init__(
            self,
            layer_data: dict,
            is_active:  bool,
            allow_crop: bool,
            can_delete: bool,
            parent:     QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.layer_id        = str(layer_data["id"])
        self.allow_crop      = allow_crop
        self.is_active_row   = is_active
        self.is_entering     = False
        self.is_exiting      = False
        self.current_height  = float(self.ROW_HEIGHT_PX)
        self.content_opacity = 1.0
        self.action_buttons  = []
        self.crop_button     = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(Styles.Other.Transparent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("cursor_magnet_button", True)
        self.setProperty("cursor_border_radius", 12.0)

        self.setup_content_holder()
        self.setup_animations(is_active)
        self.update_content(layer_data, is_active, can_delete)

    # Setup

    def setup_content_holder(self) -> None:
        self.content_holder = QWidget(self)
        self.content_holder.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.content_holder.setStyleSheet(Styles.Other.Transparent)

        row_layout = QHBoxLayout(self.content_holder)
        
        row_layout.setContentsMargins(
            self.ROW_PADDING_PX,
            self.ROW_PADDING_PX,
            self.ROW_PADDING_PX,
            self.ROW_PADDING_PX
        )
        
        row_layout.setSpacing(6)

        self.visibility_button = self.create_action_button(
            "On",
            56,
            partial(self.toggle_visible.emit, self.layer_id)
        )
        
        self.title_label = LayerRowTitleLabel(self.content_holder)

        row_layout.addWidget(self.visibility_button)
        row_layout.addWidget(self.title_label, 1)

        if self.allow_crop:
            self.crop_button = self.create_action_button(
                "Crop",
                72,
                partial(self.crop_clicked.emit, self.layer_id)
            )
            
            row_layout.addWidget(self.crop_button)

        self.delete_button = self.create_action_button(
            "Del",
            56,
            partial(self.delete_clicked.emit, self.layer_id)
        )
        
        row_layout.addWidget(self.delete_button)

    def create_action_button(
            self,
            label:    str,
            width_px: int,
            callback: object
        ) -> Widgets.Button:

        button = Widgets.Button(label, height = 28)
        button.setFixedWidth(width_px)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(callback)

        self.action_buttons.append(button)

        return button

    def setup_animations(self, is_active: bool) -> None:
        initial_radius = self.BUTTON_CORNER_SELECTED if is_active else self.BUTTON_CORNER_IDLE

        self.height_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "row_height",
            base_value = float(self.ROW_HEIGHT_PX),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_height_animated
        )

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "row_opacity",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_opacity_animated
        )

        self.corner_radius_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "button_corner_radius",
            base_value = initial_radius,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_corner_radius_animated
        )

    # Formatting And Content

    @staticmethod
    def format_layer_title(layer_data: dict) -> str:
        layer_type = layer_data["type"]
        opacity    = int(layer_data.get("opacity", 100))
        name       = str(layer_data.get("name", "Layer"))

        if layer_type == "text":
            preview_text = str(layer_data.get("text", "")).strip() or "Empty"

            if len(preview_text) > 16:
                preview_text = preview_text[:16] + "..."

            return f"T: {preview_text} ({opacity}%)"

        if layer_type == "image":
            return f"Img: {name} ({opacity}%)"

        return f"{name} ({opacity}%)"

    def update_content(
            self,
            layer_data: dict,
            is_active:  bool,
            can_delete: bool
        ) -> None:

        previous_active    = self.is_active_row
        self.is_active_row = is_active
        is_visible         = bool(layer_data.get("visible", True))

        if is_active:
            text_color = QColor(255, 255, 255) if is_visible else QColor(255, 255, 255, 170)

        else:
            text_color = QColor(235, 235, 235) if is_visible else QColor(135, 135, 135)

        self.visibility_button.setText("On" if is_visible else "Off")
        self.title_label.set_text(self.format_layer_title(layer_data))
        self.title_label.set_color(text_color)
        self.delete_button.setEnabled(can_delete)

        target_radius = self.BUTTON_CORNER_SELECTED if is_active else self.BUTTON_CORNER_IDLE

        if previous_active != is_active and self.isVisible():
            self.corner_radius_handle.set_target(
                value                      = target_radius,
                duration_ms                = 220,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

        else:
            self.corner_radius_handle.set_base(target_radius)
            self.apply_button_styles(target_radius)

    def apply_button_styles(self, radius_px: float) -> None:
        for button in self.action_buttons:
            apply_layer_button_style(button, self.is_active_row, radius_px)

    # Animations

    def set_content_opacity(self, opacity: float) -> None:
        self.content_opacity = max(0.0, min(1.0, float(opacity)))
        self.title_label.set_paint_opacity(self.content_opacity)

        for button in self.action_buttons:
            button.set_paint_opacity(self.content_opacity)

    def set_immediate_state(self) -> None:
        self.is_entering    = False
        self.is_exiting     = False
        self.current_height = float(self.ROW_HEIGHT_PX)

        self.height_handle.stop()
        self.height_handle.set_base(self.current_height)
        self.opacity_handle.stop()
        self.opacity_handle.set_base(1.0)
        self.set_content_opacity(1.0)
        self.setFixedHeight(self.ROW_HEIGHT_PX)

    def start_enter_animation(self) -> None:
        self.is_entering    = True
        self.is_exiting     = False
        self.current_height = 0.0

        self.height_handle.stop()
        self.opacity_handle.stop()
        self.height_handle.set_base(0.0)
        self.opacity_handle.set_base(0.0)
        self.set_content_opacity(0.0)
        self.setFixedHeight(0)

        self.height_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, float(self.ROW_HEIGHT_PX))],
            duration_ms                = 210,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_enter_expanded
        )

    def on_enter_expanded(self) -> None:
        if self.is_exiting or not self.is_entering:
            return

        self.is_entering = False
        self.enter_expanded.emit(self.layer_id)

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 180,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def start_exit_animation(self) -> None:
        if self.is_exiting:
            return

        self.is_entering = False
        self.is_exiting  = True

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.height_handle.stop()
        self.opacity_handle.stop()

        start_opacity = float(self.content_opacity)

        if start_opacity <= 0.01:
            self.on_exit_faded()
            return

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, start_opacity), (1.0, 0.0)],
            duration_ms                = 160,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_exit_faded
        )

    def on_exit_faded(self) -> None:
        if not self.is_exiting:
            return

        start_height = float(self.current_height)

        if start_height <= 0.5:
            self.on_exit_collapsed()
            return

        self.height_handle.play_curve(
            keyframes                  = [(0.0, start_height), (1.0, 0.0)],
            duration_ms                = 200,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_exit_collapsed
        )

    def on_exit_collapsed(self) -> None:
        self.exit_finished.emit(self)

    def on_height_animated(self, value: float) -> None:
        self.current_height = max(0.0, float(value))
        self.setFixedHeight(max(0, int(round(self.current_height))))
        self.geometry_changed.emit()

    def on_opacity_animated(self, value: float) -> None:
        self.set_content_opacity(float(value))

    def on_corner_radius_animated(self, value: float) -> None:
        self.apply_button_styles(float(value))

    # Events

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.content_holder.setGeometry(
            0,
            0,
            self.width(),
            self.ROW_HEIGHT_PX
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.is_exiting:
            return

        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.layer_id)
            event.accept()

            return

        super().mousePressEvent(event)

# Layer Selector Widget

class LayerSelectorWidget(Lifecycle.LoomAnimationMixin, QWidget):
    layer_selected     = pyqtSignal(str)
    visibility_toggled = pyqtSignal(str)
    crop_requested     = pyqtSignal(str)
    delete_requested   = pyqtSignal(str)
    layout_changed     = pyqtSignal()

    CONTAINER_PADDING_PX = 6
    ROW_SPACING_PX       = 4
    PILL_CORNER_RADIUS   = 12.0
    OUTER_CORNER_RADIUS  = PILL_CORNER_RADIUS + CONTAINER_PADDING_PX

    def __init__(
            self,
            allow_crop:  bool           = True,
            panel_width: int            = 540,
            parent:      QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.allow_crop             = allow_crop
        self.panel_width            = panel_width
        self.row_widgets            = {}
        self.visual_rows            = []
        self.active_layer_id        = None
        self.pill_target_layer_id   = None
        self.hovered_row_id         = None
        self.has_indicator          = False
        self.pill_animating         = False
        self.entrance_played        = False
        self.is_relayouting         = False
        self.pill_progress          = 1.0
        self.pill_start_rectangle   = QRectF()
        self.pill_current_rectangle = QRectF()

        self.background_color       = QColor(Styles.Colors.SecondaryBackground)
        self.border_color           = QColor(Styles.Colors.GlassBorder)
        self.pill_color             = QColor(Styles.Colors.NothingAccent)
        self.hover_color            = QColor(Styles.Colors.ThirdBackground)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(Styles.Other.Transparent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(panel_width)
        self.setFixedHeight(self.CONTAINER_PADDING_PX * 2 + LayerRowWidget.ROW_HEIGHT_PX)

        self.setup_animation_handles()

    # Setup

    def setup_animation_handles(self) -> None:
        self.indicator_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "indicator_progress",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_indicator_progress_changed
        )

        self.hover_rectangle_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "hover_rectangle",
            base_value = QRectF(),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

        self.hover_opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "hover_opacity",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

    # Geometry Helpers

    @staticmethod
    def interpolate_rectangle(
            first:    QRectF,
            second:   QRectF,
            progress: float
        ) -> QRectF:

        return QRectF(
            first.x()      + (second.x()      - first.x())      * progress,
            first.y()      + (second.y()      - first.y())      * progress,
            first.width()  + (second.width()  - first.width())  * progress,
            first.height() + (second.height() - first.height()) * progress
        )

    def resolve_pill_target_rectangle(self) -> QRectF:
        if not self.pill_target_layer_id:
            return QRectF()

        target_row = self.row_widgets.get(self.pill_target_layer_id)

        if target_row is None or target_row.is_entering:
            return QRectF()

        return QRectF(target_row.geometry())

    def update_pill_rectangle(self) -> None:
        if not self.has_indicator:
            self.pill_current_rectangle = QRectF()
            return

        target_rectangle = self.resolve_pill_target_rectangle()

        if target_rectangle.isNull() or target_rectangle.width() <= 0.0 or target_rectangle.height() <= 0.0:
            return

        if not self.pill_animating:
            self.pill_current_rectangle = target_rectangle
            return

        progress = max(0.0, min(1.0, float(self.pill_progress)))

        if self.pill_start_rectangle.isNull() or self.pill_start_rectangle.width() <= 0.0 or self.pill_start_rectangle.height() <= 0.0:
            self.pill_current_rectangle = target_rectangle
            return

        self.pill_current_rectangle = self.interpolate_rectangle(
            self.pill_start_rectangle,
            target_rectangle,
            progress
        )

    # Animation Callbacks

    def on_visual_updated(self, value: object) -> None:
        self.update()

    def on_indicator_progress_changed(self, value: float) -> None:
        self.pill_progress = float(value)
        self.update_pill_rectangle()
        self.update()

    def on_pill_arrived(self) -> None:
        self.pill_animating = False
        self.pill_progress  = 1.0
        self.update_pill_rectangle()
        self.update()

    def animate_entrance(self) -> None:
        self.relayout_rows(update_indicator = False)

        if not self.active_layer_id or self.active_layer_id not in self.row_widgets:
            return

        active_row = self.row_widgets[self.active_layer_id]

        if active_row.is_entering:
            return

        target_rectangle            = QRectF(active_row.geometry())
        start_rectangle             = QRectF(target_rectangle.translated(-float(self.width()), 0.0))
        self.has_indicator          = True
        self.pill_target_layer_id   = self.active_layer_id
        self.pill_start_rectangle   = start_rectangle
        self.pill_animating         = True
        self.pill_progress          = 0.0
        self.pill_current_rectangle = start_rectangle

        self.indicator_handle.stop()
        self.indicator_handle.set_base(0.0)
        self.indicator_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = random.randint(250, 500),
            easing_function            = LoomEngine.Easing.ease_out_quint,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            finished                   = self.on_pill_arrived
        )

    def move_indicator(
            self,
            layer_id: str,
            animated: bool = True
        ) -> None:

        row = self.row_widgets.get(layer_id)

        if row is None:
            return

        target_rectangle = QRectF(row.geometry())

        if target_rectangle.width() <= 0.0 or target_rectangle.height() <= 0.0:
            return

        self.pill_target_layer_id = layer_id
        self.has_indicator        = True

        if not animated:
            self.pill_animating         = False
            self.pill_progress          = 1.0
            self.pill_start_rectangle   = target_rectangle
            self.pill_current_rectangle = target_rectangle

            self.indicator_handle.stop()
            self.indicator_handle.set_base(1.0)
            self.update()

            return

        start_rectangle = self.pill_current_rectangle

        if start_rectangle.isNull() or start_rectangle.width() <= 0.0 or start_rectangle.height() <= 0.0:
            start_rectangle = target_rectangle

        self.pill_start_rectangle = start_rectangle
        self.pill_animating       = True
        self.pill_progress        = 0.0

        self.update_pill_rectangle()

        self.indicator_handle.stop()
        self.indicator_handle.set_base(0.0)
        self.indicator_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 300,
            easing_function            = LoomEngine.Easing.ease_out_quint,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            finished                   = self.on_pill_arrived
        )

    # Row Layout And Lifecycle

    def relayout_rows(self, update_indicator: bool = True) -> None:
        if self.is_relayouting:
            return

        self.is_relayouting = True

        try:
            padding_px      = self.CONTAINER_PADDING_PX
            spacing_px      = float(self.ROW_SPACING_PX)
            row_width_px    = max(1, self.width() - padding_px * 2)
            y_cursor_px     = float(padding_px)
            sum_heights_px  = 0.0
            sum_spacings_px = 0.0

            for row in self.visual_rows:
                height_px = max(0.0, row.current_height)
                
                row.setGeometry(
                    padding_px,
                    int(round(y_cursor_px)),
                    row_width_px,
                    int(round(height_px))
                )

                row_ratio        = min(1.0, height_px / float(LayerRowWidget.ROW_HEIGHT_PX))
                step_spacing_px  = spacing_px * row_ratio
                y_cursor_px     += height_px + step_spacing_px
                sum_heights_px  += height_px
                sum_spacings_px += step_spacing_px

            content_height_px = sum_heights_px + max(0.0, sum_spacings_px - spacing_px)
            total_height_px   = max(padding_px * 2, int(round(padding_px * 2 + content_height_px)))
            height_changed    = self.height() != total_height_px

            if height_changed:
                self.setFixedHeight(total_height_px)
                self.updateGeometry()

            if update_indicator:
                self.update_pill_rectangle()

            if self.hovered_row_id:
                hovered_row = self.row_widgets.get(self.hovered_row_id)

                if hovered_row is not None and not hovered_row.is_exiting and not hovered_row.is_entering:
                    self.hover_rectangle_handle.set_base(QRectF(hovered_row.geometry()))

            if height_changed:
                self.layout_changed.emit()

            self.update()

        finally:
            self.is_relayouting = False

    def on_row_geometry_changed(self) -> None:
        self.relayout_rows(update_indicator = True)

    def on_row_enter_expanded(self, layer_id: str) -> None:
        self.relayout_rows(update_indicator = False)

        if layer_id == self.active_layer_id:
            self.move_indicator(layer_id, animated = True)

    def finish_row_exit(self, row_widget: LayerRowWidget) -> None:
        if row_widget in self.visual_rows:
            self.visual_rows.remove(row_widget)

        row_widget.deleteLater()
        self.relayout_rows(update_indicator = True)

    def first_settled_row_id(self) -> str | None:
        for row in self.visual_rows:
            if not row.is_exiting and not row.is_entering:
                return row.layer_id

        return None

    def shake_visibility_button(self, layer_id: str) -> None:
        row_widget = self.row_widgets.get(layer_id)

        if row_widget is not None:
            row_widget.visibility_button.start_glitch()

    def has_animating_row_above(self, target_row: LayerRowWidget) -> bool:
        for row in self.visual_rows:
            if row is target_row:
                return False

            if row.is_entering or row.is_exiting:
                return True

        return False

    def remove_stale_rows(
            self,
            current_ids: set[str],
            can_animate: bool
        ) -> None:

        for existing_id in list(self.row_widgets.keys()):
            if existing_id in current_ids:
                continue

            removed_row = self.row_widgets.pop(existing_id)

            if self.hovered_row_id == existing_id:
                self.handle_hover_leave()

            if can_animate:
                removed_row.start_exit_animation()

            else:
                if removed_row in self.visual_rows:
                    self.visual_rows.remove(removed_row)

                removed_row.deleteLater()

    def create_row_widget(
            self,
            layer:       dict,
            is_active:   bool,
            can_delete:  bool,
            can_animate: bool
        ) -> LayerRowWidget:

        row_widget = LayerRowWidget(
            layer_data = layer,
            is_active  = is_active,
            allow_crop = self.allow_crop and layer.get("type") == "image",
            can_delete = can_delete,
            parent     = self
        )

        row_widget.selected.connect(self.on_row_clicked)
        row_widget.toggle_visible.connect(self.visibility_toggled.emit)
        row_widget.crop_clicked.connect(self.crop_requested.emit)
        row_widget.delete_clicked.connect(self.delete_requested.emit)
        row_widget.geometry_changed.connect(self.on_row_geometry_changed)
        row_widget.enter_expanded.connect(self.on_row_enter_expanded)
        row_widget.exit_finished.connect(self.finish_row_exit)
        row_widget.installEventFilter(self)

        self.row_widgets[layer["id"]] = row_widget
        row_widget.show()

        if can_animate:
            row_widget.start_enter_animation()

        else:
            row_widget.set_immediate_state()

        return row_widget

    def sync_active_rows(
            self,
            layers:          list[dict],
            active_layer_id: str | None,
            can_animate:     bool
        ) -> list[LayerRowWidget]:

        can_delete          = len(layers) > 1
        ordered_active_rows = []

        for layer in layers:
            layer_id  = layer["id"]
            is_active = layer_id == active_layer_id

            if layer_id in self.row_widgets:
                row_widget = self.row_widgets[layer_id]
                row_widget.update_content(layer, is_active, can_delete)

            else:
                row_widget = self.create_row_widget(
                    layer,
                    is_active,
                    can_delete,
                    can_animate
                )

            ordered_active_rows.append(row_widget)

        return ordered_active_rows

    def merge_visual_rows(self, ordered_active_rows: list[LayerRowWidget]) -> None:
        exiting_entries = [
            (index, row)
            for index, row in enumerate(self.visual_rows)
            if row.is_exiting
        ]

        merged_rows = list(ordered_active_rows)

        for old_index, exiting_row in exiting_entries:
            insert_at = min(old_index, len(merged_rows))
            merged_rows.insert(insert_at, exiting_row)

        self.visual_rows = merged_rows

    def sync_indicator_after_refresh(
            self,
            active_layer_id: str | None,
            can_animate:     bool
        ) -> None:

        active_row = self.row_widgets.get(active_layer_id) if active_layer_id else None

        if active_row is None:
            self.pill_target_layer_id   = None
            self.has_indicator          = False
            self.pill_animating         = False
            self.pill_current_rectangle = QRectF()
            self.update()
            
            return

        if not can_animate or not self.has_indicator:
            self.move_indicator(active_layer_id, animated = False)
            return

        if active_row.is_entering:
            if self.pill_target_layer_id not in self.row_widgets:
                fallback_id = self.first_settled_row_id()

                if fallback_id is not None:
                    self.pill_target_layer_id = fallback_id
                    self.move_indicator(fallback_id, animated = False)

            if not self.pill_animating:
                self.update_pill_rectangle()

            return

        if self.pill_target_layer_id != active_layer_id:
            self.move_indicator(active_layer_id, animated = True)
            return

        if (
            not self.pill_animating
            and not self.has_animating_row_above(active_row)
            and QRectF(active_row.geometry()) != self.pill_current_rectangle
        ):
            self.move_indicator(active_layer_id, animated = True)

    def refresh(
            self,
            layers:          list[dict],
            active_layer_id: str | None
        ) -> None:

        current_ids = {layer["id"] for layer in layers}
        can_animate = self.isVisible()

        self.remove_stale_rows(current_ids, can_animate)

        ordered_active_rows = self.sync_active_rows(layers, active_layer_id, can_animate)
        self.merge_visual_rows(ordered_active_rows)

        self.active_layer_id = active_layer_id

        self.relayout_rows(update_indicator = False)
        self.sync_indicator_after_refresh(active_layer_id, can_animate)

    # Hover And Selection Feedback

    def on_row_clicked(self, layer_id: str) -> None:
        active_rows = [row for row in self.visual_rows if not row.is_exiting]
        count       = len(active_rows)
        index       = next(
            (row_index for row_index, row in enumerate(active_rows) if row.layer_id == layer_id),
            0
        )

        multiplier = 1.75
        tone       = 1.0 + (index / (count - 1)) * (multiplier - 1.0) if count > 1 else 1.0

        Player.ui_player.play_sound(
            name        = "Controls/Selector/Select",
            speed       = tone,
            setting_key = "selector_sounds",
            volume      = 0.8
        )

        position_ratio = (index / (count - 1)) if count > 1 else 0.5
        Haptics.ui_haptics.selector_switch(position_ratio = position_ratio)

        self.layer_selected.emit(layer_id)

    def handle_hover_enter(self, row_widget: LayerRowWidget) -> None:
        if row_widget.is_exiting or row_widget.is_entering:
            return

        self.hovered_row_id = row_widget.layer_id
        target_rectangle    = QRectF(row_widget.geometry())

        if self.hover_opacity_handle.value == 0.0 or self.hover_rectangle_handle.value.isNull():
            self.hover_rectangle_handle.set_base(target_rectangle)

        self.hover_rectangle_handle.set_target(
            value           = target_rectangle,
            duration_ms     = 200,
            easing_function = LoomEngine.Easing.ease_out_quint
        )

        self.hover_opacity_handle.set_target(
            value           = 1.0,
            duration_ms     = 150,
            easing_function = LoomEngine.Easing.ease_in_out_sine
        )

        active_rows = [row for row in self.visual_rows if not row.is_exiting]
        row_count   = len(active_rows)
        row_index   = next(
            (index for index, row in enumerate(active_rows) if row is row_widget),
            0
        )
        tone        = 0.8 + (row_index / (row_count - 1)) * 0.4 if row_count > 1 else 1.0

        Player.ui_player.play_sound(
            name        = "Controls/Selector/Hover",
            speed       = tone,
            setting_key = "selector_sounds",
            volume      = 0.8
        )

    def handle_hover_leave(self) -> None:
        self.hovered_row_id = None

        self.hover_opacity_handle.set_target(
            value           = 0.0,
            duration_ms     = 150,
            easing_function = LoomEngine.Easing.ease_in_out_sine
        )

    # Drawing

    def draw_hover_pill(self, painter: QPainter) -> None:
        opacity   = float(self.hover_opacity_handle.value)
        rectangle = self.hover_rectangle_handle.value

        if opacity <= 0.001 or rectangle.isNull():
            return

        if rectangle.width() <= 0.0 or rectangle.height() <= 0.0:
            return

        painter.setOpacity(opacity)
        painter.setBrush(QBrush(self.hover_color))
        painter.drawRoundedRect(rectangle, self.PILL_CORNER_RADIUS, self.PILL_CORNER_RADIUS)

    def draw_main_pill(self, painter: QPainter) -> None:
        rectangle = self.pill_current_rectangle

        if not self.has_indicator or rectangle.isNull():
            return

        if rectangle.width() <= 0.0 or rectangle.height() <= 0.0:
            return

        painter.setOpacity(1.0)
        painter.setBrush(QBrush(self.pill_color))
        painter.drawRoundedRect(rectangle, self.PILL_CORNER_RADIUS, self.PILL_CORNER_RADIUS)

    # Events

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if not isinstance(watched, LayerRowWidget):
            return super().eventFilter(watched, event)

        if event.type() == QEvent.Type.Enter:
            self.handle_hover_enter(watched)

        elif event.type() == QEvent.Type.Leave:
            if self.hovered_row_id == watched.layer_id:
                self.handle_hover_leave()

        return super().eventFilter(watched, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        border_width_px     = 1.5
        half_stroke_px      = border_width_px * 0.5
        container_rectangle = QRectF(self.rect()).adjusted(
            half_stroke_px,
            half_stroke_px,
            -half_stroke_px,
            -half_stroke_px
        )

        painter.setBrush(QBrush(self.background_color))
        painter.setPen(QPen(self.border_color, border_width_px))
        painter.drawRoundedRect(container_rectangle, self.OUTER_CORNER_RADIUS, self.OUTER_CORNER_RADIUS)

        inner_clip_inset = float(self.CONTAINER_PADDING_PX) * 0.5
        inner_radius     = self.OUTER_CORNER_RADIUS - inner_clip_inset

        clip_path = QPainterPath()
        clip_path.addRoundedRect(
            QRectF(self.rect()).adjusted(
                inner_clip_inset,
                inner_clip_inset,
                -inner_clip_inset,
                -inner_clip_inset
            ),
            inner_radius,
            inner_radius
        )

        painter.setClipPath(clip_path)
        painter.setPen(Qt.PenStyle.NoPen)

        self.draw_hover_pill(painter)
        self.draw_main_pill(painter)

        painter.end()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.relayout_rows(update_indicator = False)

        if not self.entrance_played:
            self.entrance_played = True
            QTimer.singleShot(0, self.animate_entrance)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        if event.size().width() != event.oldSize().width():
            self.relayout_rows(update_indicator = True)

# Layer Panel Widget

class LayerPanelWidget(QWidget):
    layer_selected     = pyqtSignal(str)
    add_draw_clicked   = pyqtSignal()
    add_text_clicked   = pyqtSignal()
    add_media_clicked  = pyqtSignal()
    duplicate_clicked  = pyqtSignal()
    move_up_clicked    = pyqtSignal()
    move_down_clicked  = pyqtSignal()
    visibility_toggled = pyqtSignal(str)
    crop_requested     = pyqtSignal(str)
    delete_requested   = pyqtSignal(str)
    opacity_changed    = pyqtSignal(int)
    blend_changed      = pyqtSignal(str)
    layout_changed     = pyqtSignal()

    def __init__(
            self,
            allow_text:      bool           = True,
            allow_image:     bool           = True,
            allow_crop:      bool           = True,
            scrollable_list: bool           = False,
            panel_width:     int            = 540,
            parent:          QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.allow_crop      = allow_crop
        self.scrollable_list = scrollable_list
        self.panel_width     = panel_width

        self.setMinimumWidth(panel_width)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(Styles.Other.Transparent)

        add_row   = self.setup_add_buttons_row(allow_text, allow_image)
        order_row = self.setup_order_buttons_row()

        self.setup_layer_list(allow_crop, scrollable_list, panel_width)
        self.setup_adjustment_controls()
        self.assemble_panel_layout(add_row, order_row)

    # Setup

    def setup_add_buttons_row(
            self,
            allow_text:  bool,
            allow_image: bool
        ) -> QHBoxLayout:

        add_buttons_configuration = [(Widgets.ButtonWithOutlineSlim, "+ Draw", self.add_draw_clicked.emit)]

        if allow_text:
            add_buttons_configuration.append((Widgets.ButtonWithOutlineSlim, "+ Text", self.add_text_clicked.emit))

        if allow_image:
            add_buttons_configuration.append((Widgets.ButtonWithOutlineSlim, "+ Media", self.add_media_clicked.emit))

        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 0, 0, 0)
        add_row.setSpacing(8)

        for button_class, label, callback in add_buttons_configuration:
            button = button_class(label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(callback)
            add_row.addWidget(button, 1)

        return add_row

    def setup_layer_list(
            self,
            allow_crop:      bool,
            scrollable_list: bool,
            panel_width:     int
        ) -> None:

        self.layer_selector = LayerSelectorWidget(
            allow_crop  = allow_crop,
            panel_width = panel_width,
            parent      = self
        )
        self.layer_selector.layer_selected.connect(self.layer_selected.emit)
        self.layer_selector.visibility_toggled.connect(self.visibility_toggled.emit)
        self.layer_selector.crop_requested.connect(self.crop_requested.emit)
        self.layer_selector.delete_requested.connect(self.delete_requested.emit)
        self.layer_selector.layout_changed.connect(self.sync_scroll_container)

        if scrollable_list:
            self.scroll_area = Widgets.ElasticScrollArea(self, Styles.Colors.Floating.Background)
            self.scroll_area.layout_manager.setSpacing(0)
            self.scroll_area.setFixedHeight(140)
            self.layer_selector.setParent(self.scroll_area.canvas)
            self.scroll_area.add_widget(self.layer_selector)

        else:
            self.scroll_area = None

    def setup_order_buttons_row(self) -> QHBoxLayout:
        order_row = QHBoxLayout()
        order_row.setContentsMargins(0, 0, 0, 0)
        order_row.setSpacing(8)

        self.move_up_button   = Widgets.ButtonWithOutlineSlim("Move Up")
        self.move_down_button = Widgets.ButtonWithOutlineSlim("Move Down")
        self.duplicate_button = Widgets.ButtonWithOutlineSlim("Duplicate")

        self.move_up_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.move_down_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.duplicate_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.move_up_button.clicked.connect(self.move_up_clicked.emit)
        self.move_down_button.clicked.connect(self.move_down_clicked.emit)
        self.duplicate_button.clicked.connect(self.duplicate_clicked.emit)

        order_row.addWidget(self.move_up_button,   1)
        order_row.addWidget(self.move_down_button, 1)
        order_row.addWidget(self.duplicate_button, 1)

        return order_row

    def setup_adjustment_controls(self) -> None:
        self.opacity_slider = Widgets.SliderWithLabel("Layer opacity (%)", 0, 100, 100)
        self.opacity_slider.valueChanged.connect(self.opacity_changed.emit)

        self.blend_selector = Widgets.SelectorWithLabel(
            "Blend mode",
            BLEND_MODE_LABELS,
            default_text = "Normal"
        )

        self.blend_selector.selectionChanged.connect(self.on_blend_selected)

    def assemble_panel_layout(
            self,
            add_row:   QHBoxLayout,
            order_row: QHBoxLayout
        ) -> None:

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(8)
        main_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        main_layout.addLayout(add_row)
        main_layout.addWidget(self.scroll_area if self.scroll_area is not None else self.layer_selector)
        main_layout.addLayout(order_row)
        main_layout.addWidget(self.opacity_slider)
        main_layout.addWidget(self.blend_selector)

    # Actions And State

    def on_blend_selected(
            self,
            index: int,
            title: str,
            data:  object
        ) -> None:

        if data:
            self.blend_changed.emit(str(data))

    def set_list_height(self, height_px: int) -> None:
        if self.scroll_area is not None:
            self.scroll_area.setFixedHeight(max(84, int(height_px)))

    def sync_scroll_container(self) -> None:
        self.layer_selector.updateGeometry()

        if self.layout() is not None:
            self.layout().activate()

        if self.scroll_area is not None:
            self.scroll_area.update_canvas_geometry()
            limit_px = self.scroll_area.calculate_maximum_scroll()

            if self.scroll_area.raw_scroll_position > limit_px:
                self.scroll_area.raw_scroll_position = limit_px

            self.scroll_area.apply_content_position()

        self.layout_changed.emit()

    def update_order_buttons_state(
            self,
            layers:          list[dict],
            active_layer_id: str | None
        ) -> None:

        active_index = -1

        for index, layer in enumerate(layers):
            if layer["id"] == active_layer_id:
                active_index = index
                break

        has_layers = len(layers) > 1 and active_index >= 0
        self.move_up_button.setEnabled(has_layers and active_index > 0)
        self.move_down_button.setEnabled(has_layers and active_index < len(layers) - 1)
        self.duplicate_button.setEnabled(active_index >= 0)

    def refresh(
            self,
            layers:          list[dict],
            active_layer_id: str | None
        ) -> None:

        self.layer_selector.refresh(layers, active_layer_id)
        self.update_order_buttons_state(layers, active_layer_id)

        for layer in layers:
            if layer["id"] == active_layer_id:
                self.sync_active_controls(layer)
                break

    def sync_active_controls(self, layer: dict) -> None:
        signals_were_blocked = self.opacity_slider.blockSignals(True)

        try:
            self.opacity_slider.setValue(int(layer.get("opacity", 100)), animated = True)

        finally:
            self.opacity_slider.blockSignals(signals_were_blocked)

        self.blend_selector.set_current_data(str(layer.get("blend_mode", "normal")), animated = True)

    def shake_visibility_button(self, layer_id: str) -> None:
        self.layer_selector.shake_visibility_button(layer_id)