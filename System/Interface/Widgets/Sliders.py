from __future__ import annotations

from time import monotonic

from PyQt6.QtGui import (
    QColor,
    QPainter,
    QHideEvent,
    QShowEvent,
    QMouseEvent,
    QPaintEvent,
    QWheelEvent
)

from PyQt6.QtCore import (
    Qt,
    QRectF,
    QPointF,
    pyqtSignal
)

from PyQt6.QtWidgets import (
    QLabel,
    QSlider,
    QHBoxLayout
)

from System.Common import (
    Utils,
    Styles,
    Constants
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

# Animated Value Label

class AnimatedValueLabel(Lifecycle.LoomAnimationMixin, QLabel):
    def __init__(self, text: str) -> None:
        super().__init__(text)

        self.scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "value_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

        self.rotation_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "value_rotation",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

        self.opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "value_opacity",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

        self.offset_y_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "value_offset_y",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

    def on_visual_updated(self, value: float) -> None:
        self.update()

    def reset_visuals(self) -> None:
        self.scale_handle.stop()
        self.scale_handle.set_base(1.0)
        self.rotation_handle.stop()
        self.rotation_handle.set_base(0.0)
        self.opacity_handle.stop()
        self.opacity_handle.set_base(1.0)
        self.offset_y_handle.stop()
        self.offset_y_handle.set_base(0.0)

    def fade_in(
            self,
            start_opacity: float = 0.0,
            duration_ms:   int   = 200
        ) -> None:
        
        self.scale_handle.set_base(1.0)
        self.rotation_handle.set_base(0.0)
        self.offset_y_handle.set_base(0.0)

        self.opacity_handle.play_curve(
            keyframes                  = [(0.0, start_opacity), (1.0, 1.0)],
            duration_ms                = duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def animate_show_bounce(self) -> None:
        self.opacity_handle.set_base(1.0)
        self.scale_handle.play_curve(
            keyframes                  = [(0.0, 0.55), (0.45, 1.26), (1.0, 1.0)],
            duration_ms                = 480,
            easing_function            = LoomEngine.Easing.ease_out_elastic,
            multiply_duration_by_speed = False
        )

        self.rotation_handle.play_curve(
            keyframes                  = [(0.0, -10.0), (1.0, 0.0)],
            duration_ms                = 480,
            easing_function            = LoomEngine.Easing.ease_out_elastic,
            multiply_duration_by_speed = False
        )

    def animate_value_pop(self, direction: int) -> None:
        self.opacity_handle.set_base(1.0)
        self.scale_handle.play_curve(
            keyframes                  = [(0.0, 1.0), (0.3, 1.30), (1.0, 1.0)],
            duration_ms                = 280,
            easing_function            = LoomEngine.Easing.ease_out_elastic,
            multiply_duration_by_speed = False
        )
        
        self.rotation_handle.play_curve(
            keyframes                  = [(0.0, float(self.rotation_handle.value)), (0.3, 7.5 * float(direction)), (1.0, 0.0)],
            duration_ms                = 300,
            easing_function            = LoomEngine.Easing.ease_out_elastic,
            multiply_duration_by_speed = False
        )
        
        self.offset_y_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (0.3, -3.5), (1.0, 0.0)],
            duration_ms                = 260,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        opacity  = max(0.0, min(1.0, float(self.opacity_handle.value)))
        scale    = float(self.scale_handle.value)
        rotation = float(self.rotation_handle.value)
        offset_y = float(self.offset_y_handle.value)

        if opacity <= 0.001:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setOpacity(opacity)

        center = QPointF(float(self.width()) * 0.5, float(self.height()) * 0.5)

        if scale != 1.0 or abs(rotation) > 0.01 or abs(offset_y) > 0.01:
            painter.translate(center.x(), center.y() + offset_y)
            painter.rotate(rotation)
            painter.scale(scale, scale)
            painter.translate(-center.x(), -center.y())

        painter.setFont(self.font())
        painter.setPen(QColor("#dddddd"))
        painter.drawText(QRectF(self.contentsRect()), int(self.alignment()), self.text())
        painter.end()

# Direct Jump Slider

class DirectJumpSlider(QSlider):
    def __init__(
            self,
            orientation: Qt.Orientation,
            parent:      Widgets.BaseControlContainer | None = None,
            step:        int                                 = 1
        ) -> None:

        super().__init__(orientation, parent)

        self.step_size = max(1, int(step))

        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def snap_value_to_step(self, value: float) -> int:
        if self.step_size <= 1:
            return int(round(value))

        offset        = value - self.minimum()
        snapped_steps = round(offset / self.step_size)
        snapped_value = self.minimum() + snapped_steps * self.step_size

        return max(self.minimum(), min(self.maximum(), int(snapped_value)))

    def update_position_from_mouse(self, mouse_horizontal_position: float) -> None:
        if self.maximum() <= self.minimum():
            return

        total_width = self.width()

        if total_width <= 0:
            return

        clamped_position = max(0.0, min(float(total_width), mouse_horizontal_position))
        progress_ratio   = clamped_position / total_width

        if self.invertedAppearance():
            progress_ratio = 1.0 - progress_ratio

        calculated_value = self.minimum() + progress_ratio * (self.maximum() - self.minimum())
        snapped_value    = self.snap_value_to_step(calculated_value)

        self.setValue(snapped_value)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        self.setFocus()
        self.setSliderDown(True)
        self.sliderPressed.emit()

        self.update_position_from_mouse(event.position().x())

        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self.isSliderDown():
            super().mouseMoveEvent(event)
            return

        self.update_position_from_mouse(event.position().x())

        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return

        self.setSliderDown(False)
        self.sliderReleased.emit()

        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()

# Slider With Label

class SliderWithLabel(Lifecycle.LoomAnimationMixin, Widgets.BaseControlContainer):
    valueChanged = pyqtSignal(int)

    def __init__(
            self,
            description:   str,
            minimum_value: int,
            maximum_value: int,
            default_value: int,
            step:          int = 1,
            unit:          str = ""
        ) -> None:

        super().__init__()

        self.minimum_value                  = minimum_value
        self.maximum_value                  = maximum_value
        self.step_size                      = max(1, int(step))
        self.unit_suffix                    = unit
        self.target_value                   = self.clamp_value(default_value)
        self.show_animation_pending         = True
        self.slider_is_dragging             = False
        self.wheel_accumulator              = 0.0
        self.last_sound_timestamp_seconds   = 0.0
        self.minimum_sound_interval_seconds = 1.0 / 15.0

        self.setMaximumHeight(68)
        self.inner_layout.setContentsMargins(
            12,
            8,
            12,
            8
        )
        self.inner_layout.setSpacing(6)

        self.setup_label(description)
        self.setup_slider(self.target_value)
        self.setup_animation_handle()

        self.slider.sliderPressed.connect(self.handle_slider_pressed)
        self.slider.sliderReleased.connect(self.handle_slider_released)
        self.slider.valueChanged.connect(self.handle_slider_value_changed)

    # Setup Methods

    def create_label(
            self,
            text:           str,
            font_size:      int,
            alignment_flag: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft
        ) -> QLabel:

        label = QLabel(text)

        label.setFont(Utils.NType(font_size))
        label.setStyleSheet("color: #dddddd; padding: 0px; border: none;")
        label.setAlignment(alignment_flag)

        return label

    def setup_label(self, description: str) -> None:
        self.description_label = self.create_label(description, 11)

        self.inner_layout.addWidget(self.description_label)

    def setup_slider(self, default_value: int) -> None:
        slider_value_layout = QHBoxLayout()

        slider_value_layout.setContentsMargins(
            0,
            0,
            0,
            0
        )
        slider_value_layout.setSpacing(12)

        self.slider = DirectJumpSlider(Qt.Orientation.Horizontal, self.container_background, step = self.step_size)

        self.slider.setRange(self.minimum_value, self.maximum_value)
        self.slider.setSingleStep(self.step_size)
        self.slider.setPageStep(self.step_size)
        self.slider.setValue(default_value)
        self.slider.setStyleSheet(Styles.Controls.Slider)

        slider_value_layout.addWidget(self.slider, 1)

        self.last_displayed_value = default_value

        self.value_label = AnimatedValueLabel(self.format_value_text(default_value))
        self.value_label.setFont(Utils.NType(12))
        self.value_label.setStyleSheet("color: #dddddd; padding: 0px; border: none;")
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value_label.setContentsMargins(
            6,
            4,
            6,
            4
        )
        self.value_label.setMinimumHeight(30)

        slider_value_layout.addWidget(self.value_label, 0)

        self.inner_layout.addLayout(slider_value_layout)

    def setup_animation_handle(self) -> None:
        self.value_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "slider_value",
            base_value = self.slider.value(),
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_animated_value_changed
        )

    # Audio Feedback

    def play_slider_tick_sound(self, current_value: int) -> None:
        if self.maximum_value <= self.minimum_value:
            return

        current_timestamp_seconds = monotonic()
        time_difference_seconds   = current_timestamp_seconds - self.last_sound_timestamp_seconds

        if time_difference_seconds < self.minimum_sound_interval_seconds:
            return

        self.last_sound_timestamp_seconds = current_timestamp_seconds

        progress_ratio = (current_value - self.minimum_value) / (self.maximum_value - self.minimum_value)
        playback_speed = progress_ratio + 0.7
        stereo_pan     = progress_ratio * 2.0 - 1.0

        if self.slider.invertedAppearance():
            stereo_pan = -stereo_pan

        Player.ui_player.play_sound(
            name   = f"Controls/Slider/Tick",
            speed  = playback_speed,
            volume = 0.8,
            pan    = stereo_pan
        )

        Haptics.ui_haptics.slider_tick(progress_ratio = progress_ratio)

    # Event Handlers

    def handle_slider_pressed(self) -> None:
        self.slider_is_dragging           = True
        self.last_sound_timestamp_seconds = 0.0

        Haptics.ui_haptics.soft_click(strength = 0.5)
        self.value_handle.stop_targeting()

    def handle_slider_released(self) -> None:
        if self.slider_is_dragging:
            Haptics.ui_haptics.button_release(strength = 0.6)

        self.slider_is_dragging = False

    @staticmethod
    def slider_animation_dosage() -> int:
        return Constants.current_settings.get("slider_animation", 10)

    def trigger_value_text_animation(self, new_value: int) -> None:
        previous_value = self.last_displayed_value

        if new_value == previous_value:
            return

        self.last_displayed_value = new_value
        dosage                    = self.slider_animation_dosage()

        if dosage <= 0:
            return

        if dosage <= 5:
            self.value_label.fade_in(start_opacity = 0.5, duration_ms = 140)
            return

        if dosage >= 15:
            direction = 1 if new_value > previous_value else -1
            self.value_label.animate_value_pop(direction)

    def handle_slider_value_changed(self, value: int) -> None:
        snapped_value     = self.clamp_value(value)
        self.target_value = snapped_value

        self.value_label.setText(self.format_value_text(snapped_value))
        self.trigger_value_text_animation(snapped_value)
        self.valueChanged.emit(snapped_value)

        if not self.slider_is_dragging:
            return

        self.play_slider_tick_sound(snapped_value)

    # Animation Logic

    def on_animated_value_changed(self, value: float) -> None:
        rounded_value   = int(round(value))
        displayed_value = self.clamp_value(rounded_value)

        self.slider.blockSignals(True)
        self.slider.setValue(rounded_value)
        self.slider.blockSignals(False)

        self.value_label.setText(self.format_value_text(displayed_value))
        self.trigger_value_text_animation(displayed_value)

    def start_value_animation(self, target_value: int) -> None:
        dosage = self.slider_animation_dosage()
        easing = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_quint

        self.value_handle.set_target(
            value           = target_value,
            duration_ms     = 520 if dosage >= 15 else 450,
            easing_function = easing
        )

    def play_show_animation(self) -> None:
        if self.slider_is_dragging:
            return

        dosage = self.slider_animation_dosage()

        if dosage <= 0:
            self.value_handle.stop()
            self.value_handle.set_base(self.target_value)
            self.slider.blockSignals(True)
            self.slider.setValue(self.target_value)
            self.slider.blockSignals(False)
            self.last_displayed_value = self.target_value
            self.value_label.setText(self.format_value_text(self.target_value))
            self.value_label.reset_visuals()
            return

        if dosage <= 5:
            self.value_handle.stop()
            self.value_handle.set_base(self.target_value)
            self.slider.blockSignals(True)
            self.slider.setValue(self.target_value)
            self.slider.blockSignals(False)
            self.last_displayed_value = self.target_value
            self.value_label.setText(self.format_value_text(self.target_value))
            self.value_label.fade_in(start_opacity = 0.0, duration_ms = 220)
            return

        self.value_handle.stop()
        self.value_handle.set_base(self.minimum_value)
        self.last_displayed_value = self.minimum_value
        self.start_value_animation(self.target_value)

        if dosage >= 15:
            self.value_label.animate_show_bounce()

        else:
            self.value_label.reset_visuals()

    def animate_to_value(self, value: int) -> None:
        self.target_value = self.clamp_value(value)

        if self.slider_is_dragging:
            return

        dosage = self.slider_animation_dosage()

        if dosage <= 0:
            self.value_handle.stop_targeting()
            self.value_handle.set_base(self.target_value)
            self.slider.blockSignals(True)
            self.slider.setValue(self.target_value)
            self.slider.blockSignals(False)
            self.last_displayed_value = self.target_value
            self.value_label.setText(self.format_value_text(self.target_value))
            self.value_label.reset_visuals()
            return

        if dosage <= 5:
            self.value_handle.stop_targeting()
            self.value_handle.set_base(self.target_value)
            self.slider.blockSignals(True)
            self.slider.setValue(self.target_value)
            self.slider.blockSignals(False)
            self.last_displayed_value = self.target_value
            self.value_label.setText(self.format_value_text(self.target_value))
            self.value_label.fade_in(start_opacity = 0.35, duration_ms = 180)
            return

        self.start_value_animation(self.target_value)

    def skip_show_animation(self) -> None:
        self.show_animation_pending = False

        self.value_handle.stop()
        self.value_handle.set_base(self.target_value)

        self.slider.blockSignals(True)
        self.slider.setValue(self.target_value)
        self.slider.blockSignals(False)

        self.value_label.setText(self.format_value_text(self.target_value))

    # Lifecycle Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)

        if not self.show_animation_pending:
            return

        self.show_animation_pending = False

        self.play_show_animation()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)

        self.show_animation_pending = True
        self.slider_is_dragging     = False

        self.value_handle.stop()

    def wheelEvent(self, event: QWheelEvent) -> None:
        is_horizontal = event.angleDelta().x() != 0 or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)

        if not is_horizontal:
            event.ignore()
            return

        delta = event.angleDelta().x() if event.angleDelta().x() != 0 else event.angleDelta().y()

        if delta == 0:
            event.ignore()
            return

        self.wheel_accumulator += delta
        threshold               = 120.0

        if abs(self.wheel_accumulator) < threshold:
            event.accept()
            return

        steps                  = int(self.wheel_accumulator / threshold)
        self.wheel_accumulator = 0.0

        direction = 1 if steps > 0 else -1
        new_value = self.clamp_value(self.value() + direction * self.step_size)

        if new_value == self.value():
            event.accept()
            return

        self.setValue(new_value, animated = False)
        self.play_slider_tick_sound(new_value)

        event.accept()

    # Getters and Setters

    def value(self) -> int:
        if self.slider_is_dragging:
            return self.clamp_value(self.slider.value())

        return self.target_value

    def setValue(
            self,
            value:    int | float | str,
            animated: bool = True
        ) -> None:

        target_value = self.parse_value(value)
        target_value = self.clamp_value(target_value)

        self.target_value = target_value
        self.value_label.setText(self.format_value_text(target_value))

        if animated and self.isVisible():
            self.animate_to_value(target_value)
            return

        self.value_handle.stop_targeting()
        self.value_handle.set_base(target_value)

        self.slider.blockSignals(True)
        self.slider.setValue(self.minimum_value if self.show_animation_pending else target_value)
        self.slider.blockSignals(False)

        self.valueChanged.emit(target_value)

    def getValueAsText(self) -> str:
        return self.format_value_text(self.value())

    # Helpers

    def format_value_text(self, value: int) -> str:
        return f"{value}{self.unit_suffix}"

    def clamp_value(self, value: int) -> int:
        clamped = max(self.minimum_value, min(self.maximum_value, value))

        if self.step_size <= 1:
            return clamped

        offset        = clamped - self.minimum_value
        snapped_steps = round(offset / self.step_size)
        snapped_value = self.minimum_value + snapped_steps * self.step_size

        return max(self.minimum_value, min(self.maximum_value, int(snapped_value)))

    def parse_value(self, value: int | float | str) -> int:
        if isinstance(value, (int, float)):
            return int(value)

        if isinstance(value, str):
            text     = value.strip()
            unsigned = text[1:] if text.startswith("-") else text

            if unsigned.isdigit():
                return int(text)

        return self.target_value