from __future__ import annotations

import time
import numpy

from PyQt6.QtCore import (
    Qt,
    QLineF,
    QRectF,
    QPointF,
    pyqtSignal
)

from PyQt6.QtGui import (
    QPen,
    QBrush,
    QColor,
    QPixmap,
    QPainter,
    QPolygonF,
    QShowEvent,
    QPaintEvent,
    QMouseEvent,
    QResizeEvent,
    QPainterPath,
    QLinearGradient,
    QGuiApplication
)

from PyQt6.QtWidgets import (
    QWidget,
    QSizePolicy
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Services import Haptics

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from System.Interface.Widgets import (
    WaveMode,
    PulseStatusWidget
)

# Waveform Geometry Helpers

def create_waveform_polygon_path(
        top_coordinates:    numpy.ndarray,
        bottom_coordinates: numpy.ndarray,
        width_px:           float,
        height_px:          float
    ) -> QPainterPath:

    sample_count = len(top_coordinates)

    if sample_count == 0:
        return QPainterPath()

    x_step_px         = float(width_px) / float(sample_count)
    x_positions       = (numpy.arange(sample_count, dtype = numpy.float32) * x_step_px)
    top_clamped       = numpy.clip(top_coordinates.astype(numpy.float32),    0.0, float(height_px))
    bottom_clamped    = numpy.clip(bottom_coordinates.astype(numpy.float32), 0.0, float(height_px))
    all_x_coordinates = numpy.concatenate([x_positions, x_positions[::-1]])
    all_y_coordinates = numpy.concatenate([top_clamped, bottom_clamped[::-1]])

    polygon_points    = [QPointF(float(x), float(y)) for x, y in zip(all_x_coordinates, all_y_coordinates)]
    painter_path      = QPainterPath()

    painter_path.addPolygon(QPolygonF(polygon_points))
    painter_path.closeSubpath()

    return painter_path

# Mini Waveform Preview

class MiniWaveformPreview(QWidget):
    preview_clicked = pyqtSignal(float)

    PLAYHEAD_UPDATE_INTERVAL_MS = 33

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.audio                     = None
        self.min_samples               = numpy.array([])
        self.max_samples               = numpy.array([])
        self.waveform_max              = 1.0
        self.pixmap                    = None
        self.mouse_pressed             = False
        self.playhead_position         = 0.0
        self.painted_playhead_position = 0.0
        self.pending_playhead_position = None

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(Styles.Controls.MiniWaveformPreview)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        self.cached_wave_pen = QPen(
            QColor(
                170,
                170,
                170,
                255
            ), 2.0
        )

        self.cached_wave_brush = QBrush(
            QColor(
                255,
                255,
                255,
                100
            )
        )

        self.cached_playhead_pen              = QPen(QColor(255, 0, 0), 2.0)
        self.cached_gradient_fade_opaque      = QColor(0, 0, 0, 255)
        self.cached_gradient_fade_transparent = QColor(0, 0, 0, 0)

        self.playhead_update_timer = Timing.Timer(
            interval = self.PLAYHEAD_UPDATE_INTERVAL_MS,
            callback = self.apply_pending_playhead_position,
            parent   = self
        )

    # Data

    def set_audio_data(self, audio_data: numpy.ndarray) -> None:
        self.audio = audio_data

        self.prepare_audio_data()
        self.regenerate_pixmap()

        self.update()

    def set_playhead_position(self, value: float) -> None:
        if self.mouse_pressed:
            return

        normalized_value = float(numpy.clip(value, 0.0, 1.0))
        width_px         = max(1, self.width())
        threshold        = 1.0 / float(width_px)

        if abs(normalized_value - self.playhead_position) < threshold:
            return

        self.playhead_position = normalized_value

        if not self.playhead_update_timer.isActive():
            self.apply_pending_playhead_position()
            self.playhead_update_timer.start()

            return

        self.pending_playhead_position = self.playhead_position

    def apply_pending_playhead_position(self) -> None:
        if self.pending_playhead_position is None and self.playhead_update_timer.isActive() and self.painted_playhead_position == self.playhead_position:
            self.playhead_update_timer.stop()
            return

        target_position                = self.pending_playhead_position if self.pending_playhead_position is not None else self.playhead_position
        self.pending_playhead_position = None

        self.repaint_playhead_region(target_position)

    def repaint_playhead_region(self, new_position: float) -> None:
        old_x_px = float(self.width()) * self.painted_playhead_position
        new_x_px = float(self.width()) * new_position

        self.painted_playhead_position = new_position

        half_pen_width_px   = self.cached_playhead_pen.widthF() / 2.0 + 1.0
        left_coordinate_px  = min(old_x_px, new_x_px) - half_pen_width_px
        right_coordinate_px = max(old_x_px, new_x_px) + half_pen_width_px

        dirty_rectangle = QRectF(
            left_coordinate_px,
            0.0,
            right_coordinate_px - left_coordinate_px,
            float(self.height())
        ).toAlignedRect()

        self.update(dirty_rectangle)

    def prepare_audio_data(self) -> None:
        audio = self.audio

        if audio is None or audio.size == 0:
            self.min_samples  = numpy.array([])
            self.max_samples  = numpy.array([])
            self.waveform_max = 1.0

            return

        if audio.ndim == 2:
            self.min_samples = numpy.min(audio, axis = 1).astype(numpy.float32)
            self.max_samples = numpy.max(audio, axis = 1).astype(numpy.float32)

        else:
            self.min_samples = audio.astype(numpy.float32)
            self.max_samples = audio.astype(numpy.float32)

        max_absolute      = max(numpy.max(numpy.abs(self.min_samples)), numpy.max(numpy.abs(self.max_samples)))
        self.waveform_max = max(max_absolute, 1e-6)

    # Rendering

    def calculate_envelope_coordinates(
            self,
            width_px:  float,
            height_px: float
        ) -> tuple[numpy.ndarray, numpy.ndarray] | None:

        if self.min_samples.size == 0:
            return None

        sample_count      = len(self.min_samples)
        samples_per_pixel = max(1, int(numpy.ceil(sample_count / float(width_px))))
        padding_needed    = (-sample_count) % samples_per_pixel

        if padding_needed:
            padded_min = numpy.pad(self.min_samples, (0, padding_needed), mode = "constant")
            padded_max = numpy.pad(self.max_samples, (0, padding_needed), mode = "constant")

        else:
            padded_min = self.min_samples
            padded_max = self.max_samples

        tile_min    = numpy.min(padded_min.reshape(-1, samples_per_pixel), axis = 1).astype(numpy.float32)
        tile_max    = numpy.max(padded_max.reshape(-1, samples_per_pixel), axis = 1).astype(numpy.float32)

        center_y_px = height_px / 2.0
        top         = center_y_px - (tile_max / self.waveform_max * center_y_px)
        bottom      = center_y_px - (tile_min / self.waveform_max * center_y_px)

        smoothing_sigma = 1.7 * (Constants.current_settings["waveform_smoothing_percent"] / 100.0)

        if smoothing_sigma > 0.0 and top.size > 1:
            padding_amount = min(int(numpy.ceil(smoothing_sigma * 3.0)), top.size - 1)
            top            = Utils.gaussian_filter1d_np(numpy.pad(top,    (padding_amount, padding_amount), "reflect"), smoothing_sigma)[padding_amount:padding_amount + top.size]
            bottom         = Utils.gaussian_filter1d_np(numpy.pad(bottom, (padding_amount, padding_amount), "reflect"), smoothing_sigma)[padding_amount:padding_amount + bottom.size]

        if top.size == bottom.size:
            inverted_mask = top > bottom

            if numpy.any(inverted_mask):
                average_values        = (top[inverted_mask] + bottom[inverted_mask]) * 0.5
                top[inverted_mask]    = average_values
                bottom[inverted_mask] = average_values

        if top.size == 0:
            return None

        return top, bottom

    def apply_gradient_fade(
            self,
            painter:   QPainter,
            width_px:  float,
            height_px: float
        ) -> None:

        fade_width_px = width_px * 0.05
        gradient      = QLinearGradient(
            0.0,
            0.0,
            float(width_px),
            0.0
        )

        gradient.setColorAt(0.0,                            self.cached_gradient_fade_transparent)
        gradient.setColorAt(fade_width_px / width_px,       self.cached_gradient_fade_opaque)
        gradient.setColorAt(1.0 - fade_width_px / width_px, self.cached_gradient_fade_opaque)
        gradient.setColorAt(1.0,                            self.cached_gradient_fade_transparent)

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.fillRect(
            0,
            0,
            int(width_px),
            int(height_px),
            QBrush(gradient)
        )
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def generate_pixmap(self) -> QPixmap | None:
        width_px  = max(1, self.width() - 4)
        height_px = max(1, self.height() - 10)

        coordinates = self.calculate_envelope_coordinates(width_px, height_px)

        if coordinates is None:
            return None

        top, bottom        = coordinates
        device_pixel_ratio = QGuiApplication.primaryScreen().devicePixelRatio()

        pixmap = QPixmap(int(width_px * device_pixel_ratio), int(height_px * device_pixel_ratio))
        pixmap.setDevicePixelRatio(device_pixel_ratio)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)

        if Constants.current_settings.get("antialiasing"):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        path = create_waveform_polygon_path(
            top,
            bottom,
            width_px,
            height_px
        )

        painter.setPen(self.cached_wave_pen)
        painter.setBrush(self.cached_wave_brush)
        painter.drawPath(path)

        self.apply_gradient_fade(painter, width_px, height_px)
        painter.end()

        return pixmap

    def regenerate_pixmap(self) -> None:
        self.pixmap = self.generate_pixmap()

    # Events

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.pixmap:
            return

        painter = QPainter(self)
        painter.setClipRect(event.rect())
        painter.drawPixmap(2, 5, self.pixmap)

        x_coordinate_px = float(self.width()) * self.painted_playhead_position

        painter.setPen(self.cached_playhead_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        
        painter.drawLine(
            QLineF(
                x_coordinate_px,
                0.0,
                x_coordinate_px,
                float(self.height())
            )
        )
        
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self.pixmap or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        self.mouse_pressed = True
        normalized_x       = float(numpy.clip(event.position().x() / float(max(1, self.width())), 0.0, 1.0))

        self.repaint_playhead_region(normalized_x)
        self.preview_clicked.emit(normalized_x)

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self.mouse_pressed:
            super().mouseMoveEvent(event)

            return

        normalized_x = float(numpy.clip(event.position().x() / float(max(1, self.width())), 0.0, 1.0))

        self.repaint_playhead_region(normalized_x)
        self.preview_clicked.emit(normalized_x)

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.mouse_pressed = False
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        if self.isVisible():
            self.regenerate_pixmap()
            self.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.regenerate_pixmap()

# Trimming Waveform Widget

class TrimmingWaveformWidget(Lifecycle.LoomAnimationMixin, QWidget):
    region_changed = pyqtSignal(float, float)
    regionChanged  = region_changed

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.duration_sec        = 0.0
        self.is_loading          = True
        self.is_transitioning    = False
        self.waveform_pixmap     = None
        self.is_playing          = False
        self.playback_position   = 0.0
        self.start_time_sec      = 0.0
        self.end_time_sec        = 0.0
        self.waveform_amplitudes   = []
        self.dragging_handle       = None
        self.last_trim_haptic_sec  = 0.0
        self.last_trim_haptic_x_px = 0.0
        self.trim_limit_hit        = False
        self.playhead_jump_token   = 0

        self.setMinimumHeight(80)

        wave_color = QColor(Styles.Colors.Waveform.MainColor)

        self.cached_wave_pen   = QPen(wave_color, 2.5)
        self.cached_accent_pen = QPen(QColor(Styles.Colors.NothingAccent), 2)
        self.cached_wave_brush = QBrush(wave_color)
        self.cached_trim_brush = QBrush(
            QColor(
                255,
                255,
                255,
                30
            )
        )

        self.cached_accent_brush = QBrush(QColor(Styles.Colors.NothingAccent))

        self.pulse_status_widget = PulseStatusWidget(self)
        self.pulse_status_widget.set_amplitude(12, 0)
        self.pulse_status_widget.set_loading_speed_ratio(0.8)
        self.pulse_status_widget.set_mode(WaveMode.SINE)
        self.pulse_status_widget.setGeometry(0, 0, 690, 80)
        self.pulse_status_widget.show()

        self.waveform_opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "waveform_opacity",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_property_update
        )

        self.playback_position_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "playback_position",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_property_update
        )

        self.fade_sequence_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "fade_sequence",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE
        )

    # Geometry And Metrics

    def time_to_pixel(self, time_sec: float) -> float:
        if self.duration_sec <= 0.0:
            return 0.0

        return (time_sec / self.duration_sec) * float(self.width())

    def pixel_to_time(self, pixel_x: float) -> float:
        if self.width() <= 0:
            return 0.0

        clamped_x = max(0.0, min(float(self.width()), pixel_x))

        return (clamped_x / float(self.width())) * self.duration_sec

    # State Management

    def on_property_update(self, value: object) -> None:
        self.update()

    def start_loading(self) -> None:
        self.is_loading          = True
        self.is_transitioning    = False
        self.waveform_pixmap     = None
        self.waveform_amplitudes = []
        self.playback_position   = 0.0

        self.waveform_opacity_handle.set_base(0.0)
        self.playback_position_handle.stop_targeting()
        self.playback_position_handle.set_base(0.0)
        self.fade_sequence_handle.stop()

        self.pulse_status_widget.reset_contour()
        self.pulse_status_widget.transition_to_white(0)
        self.pulse_status_widget.unflatten(0)
        self.pulse_status_widget.fade_in(0)
        self.pulse_status_widget.setGeometry(self.rect())
        self.pulse_status_widget.show()

        self.update()

    def start_reencoding(self) -> None:
        self.is_loading       = True
        self.is_transitioning = True

        self.waveform_opacity_handle.set_target(
            value                      = 0.0,
            duration_ms                = 200,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        self.fade_sequence_handle.stop()
        self.pulse_status_widget.reset_contour()
        self.pulse_status_widget.setGeometry(self.rect())
        self.pulse_status_widget.show()
        self.pulse_status_widget.unflatten(duration_ms = 250)
        self.pulse_status_widget.transition_to_white(duration_ms = 200)
        self.pulse_status_widget.fade_in(duration_ms = 200)
        self.pulse_status_widget.transition_to_sine(1000, LoomEngine.Easing.ease_out_cubic)

        self.update()

    def show_error(self) -> None:
        self.is_loading       = True
        self.is_transitioning = False

        self.waveform_opacity_handle.set_target(
            value                      = 0.0,
            duration_ms                = 200,
            easing_function            = LoomEngine.Easing.smooth,
            multiply_duration_by_speed = False
        )

        self.fade_sequence_handle.stop()
        self.pulse_status_widget.setGeometry(self.rect())
        self.pulse_status_widget.show()
        self.pulse_status_widget.fade_in(100)
        self.pulse_status_widget.flatten(duration_ms = 400)
        self.pulse_status_widget.transition_to_red(duration_ms = 400)

        Haptics.ui_haptics.error(setting_key = "trimming_haptics")

        self.update()

    def set_data(
            self,
            audio_data:          numpy.ndarray,
            sampling_rate:       int,
            waveform_amplitudes: list[float]
        ) -> None:

        self.waveform_amplitudes = waveform_amplitudes
        self.duration_sec        = len(audio_data) / sampling_rate if sampling_rate > 0 else 0.0
        self.end_time_sec        = self.duration_sec
        self.is_transitioning    = True

        self.generate_pixmap()

        self.pulse_status_widget.transition_to_contour(
            amplitudes  = waveform_amplitudes,
            duration_ms = 750
        )

        self.fade_sequence_handle.play_steps(
            steps    = [(500, 1.0)],
            finished = self.begin_waveform_fade
        )

    def begin_waveform_fade(self) -> None:
        if not self.is_transitioning:
            return

        self.pulse_status_widget.fade_out(duration_ms = 350)

        self.waveform_opacity_handle.play_curve(
            keyframes                  = [(0.0, float(self.waveform_opacity_handle.value)), (1.0, 1.0)],
            duration_ms                = 350,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.complete_waveform_fade
        )

    def complete_waveform_fade(self) -> None:
        self.is_loading       = False
        self.is_transitioning = False

        self.pulse_status_widget.reset_contour()
        self.pulse_status_widget.hide()

        Haptics.ui_haptics.trimming_ready(setting_key = "trimming_haptics")

        self.update()

    def set_times(
            self,
            start_sec: float,
            end_sec:   float
        ) -> None:

        start_sec = max(0.0, start_sec)
        end_sec   = min(self.duration_sec if self.duration_sec > 0 else end_sec, end_sec)

        if end_sec <= start_sec + 0.01:
            end_sec = start_sec + 0.01

            if self.duration_sec > 0 and end_sec > self.duration_sec:
                start_sec = max(0.0, self.duration_sec - 0.01)
                end_sec   = self.duration_sec

        self.start_time_sec = start_sec
        self.end_time_sec   = end_sec

        if self.playback_position < start_sec or self.playback_position > end_sec:
            self.set_playback_position(start_sec, animate = False)

        self.update()

    def set_start_time(self, start_sec: float) -> None:
        self.set_times(start_sec, self.end_time_sec)

    def set_end_time(self, end_sec: float) -> None:
        self.set_times(self.start_time_sec, end_sec)

    def set_playback_position(
            self,
            position_sec: float,
            animate:      bool = False
        ) -> None:

        clamped_position_sec   = max(0.0, min(self.duration_sec, float(position_sec)))
        self.playback_position = clamped_position_sec

        raw_dosage = Constants.current_settings.get("playhead_animations", 10)
        dosage     = (10 if raw_dosage else 0) if isinstance(raw_dosage, bool) else int(raw_dosage)

        self.playhead_jump_token += 1
        token                     = self.playhead_jump_token

        if animate and dosage >= 10:
            current_visual_sec = float(self.playback_position_handle.value)
            distance_sec       = abs(clamped_position_sec - current_visual_sec)
            distance_ratio     = (distance_sec / self.duration_sec) if self.duration_sec > 0 else 0.5
            duration_ms        = int(min(500, max(100, 100 + distance_ratio * 180)))
            easing             = LoomEngine.Easing.ease_out_back if dosage >= 15 else LoomEngine.Easing.ease_out_cubic

            self.playback_position_handle.play_curve(
                keyframes       = [(0.0, current_visual_sec), (1.0, clamped_position_sec)],
                duration_ms     = duration_ms,
                easing_function = easing,
                finished        = lambda: self.on_playhead_arrived(token)
            )

            return

        self.playback_position_handle.stop_targeting()
        self.playback_position_handle.set_base(clamped_position_sec)
        self.update()

    def on_playhead_arrived(self, token: int) -> None:
        if token != self.playhead_jump_token:
            return

        Haptics.ui_haptics.playhead_arrive(setting_key = "trimming_haptics")

    def set_is_playing(self, is_playing: bool) -> None:
        self.is_playing = is_playing

    # Rendering

    def generate_pixmap(self) -> None:
        width_px        = max(1, self.width())
        height_px       = max(1, self.height())
        center_y_px     = height_px * 0.5
        amplitude_array = numpy.array(self.waveform_amplitudes, dtype = numpy.float32)

        if amplitude_array.size == 0:
            return

        device_pixel_ratio = QGuiApplication.primaryScreen().devicePixelRatio()

        pixmap = QPixmap(int(width_px * device_pixel_ratio), int(height_px * device_pixel_ratio))
        pixmap.setDevicePixelRatio(device_pixel_ratio)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        top_coordinates    = center_y_px - amplitude_array * center_y_px
        bottom_coordinates = center_y_px + amplitude_array * center_y_px

        path = create_waveform_polygon_path(
            top_coordinates,
            bottom_coordinates,
            width_px,
            height_px
        )

        painter.setPen(self.cached_wave_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        painter.setBrush(self.cached_wave_brush)
        painter.setPen(
            QPen(
                QColor(
                    255,
                    255,
                    255,
                    160
                ), 0.7
            )
        )
        
        painter.drawPath(path)
        painter.end()

        self.waveform_pixmap = pixmap

    def draw_trim_overlay(
            self,
            painter:  QPainter,
            start_px: float,
            end_px:   float
        ) -> None:

        painter.setBrush(self.cached_trim_brush)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(
            QRectF(QPointF(start_px, 0.0), QPointF(end_px, float(self.height()))),
            10.0,
            10.0
        )

        painter.setPen(self.cached_accent_pen)
        
        painter.drawLine(
            int(start_px),
            10,
            int(start_px),
            self.height() - 10
        )
        
        painter.drawLine(
            int(end_px),
            10,
            int(end_px),
            self.height() - 10
        )

    def draw_playhead(
            self,
            painter:     QPainter,
            playhead_px: float
        ) -> None:

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.cached_accent_brush)
        painter.drawRect(
            QRectF(
                playhead_px - 1.0,
                0.0,
                2.0,
                float(self.height())
            )
        )

    # Events

    def paintEvent(self, event: QPaintEvent) -> None:
        opacity = float(self.waveform_opacity_handle.value)

        if opacity <= 0.0:
            return

        super().paintEvent(event)

        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.setOpacity(opacity)

        if self.waveform_pixmap:
            painter.drawPixmap(0, 0, self.waveform_pixmap)

        start_x_px = self.time_to_pixel(self.start_time_sec)
        end_x_px   = self.time_to_pixel(self.end_time_sec)

        self.draw_trim_overlay(painter, start_x_px, end_x_px)

        visual_position_sec = float(self.playback_position_handle.value)
        playhead_x_px       = self.time_to_pixel(visual_position_sec)

        self.draw_playhead(painter, playhead_x_px)
        painter.end()

    def sample_amplitude_at_pixel(self, pixel_x: float) -> float:
        sample_count = len(self.waveform_amplitudes)

        if sample_count == 0 or self.width() <= 0:
            return 0.5

        normalized_x = max(0.0, min(1.0, pixel_x / float(self.width())))
        sample_index = min(sample_count - 1, int(normalized_x * sample_count))

        return max(0.0, min(1.0, float(self.waveform_amplitudes[sample_index])))

    def trigger_trim_haptic(
            self,
            pixel_x:   float,
            hit_limit: bool
        ) -> None:

        if hit_limit:
            if not self.trim_limit_hit:
                self.trim_limit_hit = True
                Haptics.ui_haptics.trim_limit_bump(setting_key = "trimming_haptics")
            return

        self.trim_limit_hit = False
        delta_px            = abs(pixel_x - self.last_trim_haptic_x_px)

        if delta_px < 3.5:
            return

        current_time_sec = time.perf_counter()
        elapsed_ms       = (current_time_sec - self.last_trim_haptic_sec) * 1000.0

        if elapsed_ms < 35.0:
            return

        self.last_trim_haptic_x_px = pixel_x
        self.last_trim_haptic_sec  = current_time_sec
        amplitude_ratio            = self.sample_amplitude_at_pixel(pixel_x)

        Haptics.ui_haptics.trim_handle_tick(
            amplitude_ratio = amplitude_ratio,
            setting_key     = "trimming_haptics"
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.is_loading or self.is_transitioning:
            return

        click_x_px = event.position().x()
        start_x_px = self.time_to_pixel(self.start_time_sec)
        end_x_px   = self.time_to_pixel(self.end_time_sec)

        if abs(click_x_px - start_x_px) < 10.0:
            self.dragging_handle       = "start"
            self.last_trim_haptic_x_px = click_x_px
            self.last_trim_haptic_sec  = time.perf_counter()
            self.trim_limit_hit        = False
            Haptics.ui_haptics.trim_handle_grab(
                is_start    = True,
                setting_key = "trimming_haptics"
            )

        elif abs(click_x_px - end_x_px) < 10.0:
            self.dragging_handle       = "end"
            self.last_trim_haptic_x_px = click_x_px
            self.last_trim_haptic_sec  = time.perf_counter()
            self.trim_limit_hit        = False
            Haptics.ui_haptics.trim_handle_grab(
                is_start    = False,
                setting_key = "trimming_haptics"
            )

        else:
            self.dragging_handle = None

            if not self.is_playing:
                time_position_sec = self.pixel_to_time(click_x_px)
                self.set_playback_position(time_position_sec, animate = True)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.is_loading or self.is_transitioning or not self.dragging_handle:
            return

        pixel_x           = event.position().x()
        time_position_sec = self.pixel_to_time(pixel_x)
        hit_limit         = False

        if self.dragging_handle == "start":
            clamped_start       = min(time_position_sec, self.end_time_sec - 0.1)
            hit_limit           = clamped_start <= 0.0 or time_position_sec > self.end_time_sec - 0.1
            self.start_time_sec = clamped_start

            if not self.is_playing:
                self.set_playback_position(self.start_time_sec)

        elif self.dragging_handle == "end":
            upper_bound       = self.duration_sec or time_position_sec
            clamped_end       = min(max(time_position_sec, self.start_time_sec + 0.1), upper_bound)
            hit_limit         = time_position_sec < self.start_time_sec + 0.1 or (self.duration_sec > 0.0 and time_position_sec >= self.duration_sec)
            self.end_time_sec = clamped_end

            if self.playback_position > self.end_time_sec:
                self.set_playback_position(self.end_time_sec)

        self.trigger_trim_haptic(pixel_x, hit_limit)
        self.region_changed.emit(self.start_time_sec, self.end_time_sec)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.dragging_handle is not None:
            Haptics.ui_haptics.button_release(
                strength    = 0.78,
                setting_key = "trimming_haptics"
            )

        self.dragging_handle = None
        self.trim_limit_hit  = False

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.pulse_status_widget.setGeometry(self.rect())