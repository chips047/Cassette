from __future__ import annotations

import math
import time

from PyQt6.QtGui import (
    QPen,
    QColor,
    QImage,
    QPixmap,
    QPainter,
    QHideEvent,
    QMouseEvent,
    QPaintEvent,
    QResizeEvent,
    QPainterPath
)

from PyQt6.QtCore import (
    Qt,
    QRectF,
    QObject,
    QPointF,
    pyqtSignal
)

from PyQt6.QtWidgets import (
    QWidget,
    QApplication
)

from System.Services import (
    Player,
    Haptics
)

from System.Common    import (
    Styles,
    Constants
)

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Area Tick Controller

class AreaTickController(QObject):
    def __init__(
            self,
            is_active_callback: object,
            parent:             QObject | None = None
        ) -> None:

        super().__init__(parent)

        self.is_active_callback = is_active_callback
        self.last_move_sec      = 0.0
        self.last_play_sec      = 0.0
        self.speed_px_sec       = 0.0

        self.timer = Timing.Timer(
            interval    = 120,
            callback    = self.on_timeout,
            single_shot = True,
            parent      = self
        )

    def start(self) -> None:
        self.last_move_sec = time.perf_counter()
        self.speed_px_sec  = 0.0

    def compute_parameters(self) -> tuple[int, float]:
        speed_ratio = max(0.0, min(1.0, self.speed_px_sec / 1100.0))
        curved      = speed_ratio ** 0.65
        interval_ms = max(28, int(round(145.0 - 117.0 * curved)))
        tone_speed  = 0.82 + curved * 0.63

        return interval_ms, tone_speed

    def play_sound(self, tone_speed: float) -> None:
        self.last_play_sec = time.perf_counter()

        Player.ui_player.play_sound(
            name                   = "Controls/Crop/AreaTick",
            speed                  = tone_speed,
            volume                 = 0.65,
            enable_tone_randomizer = False
        )

        speed_ratio = max(0.0, min(1.0, self.speed_px_sec / 1100.0))

        Haptics.ui_haptics.crop_drag_tick(
            speed_ratio = speed_ratio,
            setting_key = "cropper_haptics"
        )

    def process_drag(self, delta_px: float) -> None:
        if delta_px < 0.35:
            return

        current_time_sec   = time.perf_counter()
        delta_sec          = max(0.004, current_time_sec - self.last_move_sec)
        self.last_move_sec = current_time_sec

        instant_speed_px_sec = delta_px / delta_sec
        self.speed_px_sec    = self.speed_px_sec * 0.55 + instant_speed_px_sec * 0.45

        interval_ms, tone_speed   = self.compute_parameters()
        elapsed_since_play_ms     = (current_time_sec - self.last_play_sec) * 1000.0
        should_play_initial_sound = not self.timer.isActive() and elapsed_since_play_ms >= interval_ms * 0.7
        should_play_repeat_sound  = self.timer.isActive() and elapsed_since_play_ms >= interval_ms

        if should_play_initial_sound or should_play_repeat_sound:
            self.play_sound(tone_speed)

        self.timer.start(interval_ms)

    def on_timeout(self) -> None:
        if not self.is_active_callback():
            self.speed_px_sec = 0.0
            return

        current_time_sec = time.perf_counter()

        if (current_time_sec - self.last_move_sec) > 0.085:
            self.speed_px_sec = 0.0
            return

        self.speed_px_sec       *= 0.85
        interval_ms, tone_speed  = self.compute_parameters()

        self.play_sound(tone_speed)
        self.timer.start(interval_ms)

    def stop(self) -> None:
        if self.timer.isActive():
            self.timer.stop()

        self.speed_px_sec = 0.0

# Image Crop Widget

class ImageCropWidget(Lifecycle.LoomAnimationMixin, QWidget):
    crop_changed = pyqtSignal(QRectF)

    HANDLE_NAMES = (
        "top_left",
        "top",
        "top_right",
        "left",
        "center",
        "right",
        "bottom_left",
        "bottom",
        "bottom_right"
    )

    def __init__(
            self,
            preview_size_px: int            = 320,
            parent:          QWidget | None = None
        ) -> None:

        super().__init__(parent)

        self.preview_size_px       = preview_size_px
        self.source_image          = None
        self.source_pixmap         = None
        self.target_crop_rect      = QRectF()
        self.last_drag_mouse       = QPointF()
        self.active_handle         = None
        self.hovered_handle        = None
        self.last_emitted_rect     = QRectF()
        self.cached_canvas_rect    = QRectF()
        self.cached_container_path = QPainterPath()

        self.ambient_pixmap    = None
        self.ambient_mask      = None
        self.ambient_buffer    = None
        self.ambient_mask_size = (0, 0)
        self.ambient_mask_cell = 0
        self.ambient_mask_span = 0

        self.cached_background_color = QColor(Styles.Colors.SecondaryBackground)
        self.cached_mask_color       = QColor(
            0,
            0,
            0,
            155
        )
        self.cached_border_color     = QColor(
            255,
            255,
            255,
            235
        )
        self.cached_grid_color       = QColor(255, 255, 255)
        self.cached_accent_color     = QColor(Styles.Colors.NothingAccent)

        self.area_tick = AreaTickController(
            lambda: self.active_handle is not None,
            self
        )

        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(Styles.Other.Transparent)
        self.setFixedSize(self.preview_size_px, self.preview_size_px)

        self.setup_animations()

    # Setup

    def setup_animations(self) -> None:
        self.crop_rect_handle = LoomEngine.ui_engine.bind(
            owner             = self,
            name              = "crop_rect",
            base_value        = QRectF(
                0.0,
                0.0,
                1.0,
                1.0
            ),
            mix_mode          = LoomEngine.MixMode.REPLACE,
            on_change         = self.on_crop_rect_animated,
            smoothing_enabled = True,
            smoothing_factor  = 0.22
        )

        self.camera_rect_handle = LoomEngine.ui_engine.bind(
            owner             = self,
            name              = "camera_rect",
            base_value        = QRectF(
                0.0,
                0.0,
                1.0,
                1.0
            ),
            mix_mode          = LoomEngine.MixMode.REPLACE,
            on_change         = self.on_visual_updated,
            smoothing_enabled = True,
            smoothing_factor  = 0.20
        )

        self.appear_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "crop_appear",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

        self.grid_opacity_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "crop_grid_opacity",
            base_value = 0.28,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_visual_updated
        )

        self.handle_scale_handles = {
            name: LoomEngine.ui_engine.bind(
                owner      = self,
                name       = f"handle_scale_{name}",
                base_value = 1.0,
                mix_mode   = LoomEngine.MixMode.REPLACE,
                on_change  = self.on_visual_updated
            )
            for name in self.HANDLE_NAMES
        }

    # Image And Size Management

    def build_ambient_pixmap(self, image: QImage) -> None:
        image_width  = max(1, image.width())
        image_height = max(1, image.height())

        scale_step_one = 72.0 / float(max(image_width, image_height))
        step_one_w     = max(4, int(round(image_width  * scale_step_one)))
        step_one_h     = max(4, int(round(image_height * scale_step_one)))

        scale_step_two = 24.0 / float(max(step_one_w, step_one_h))
        step_two_w     = max(3, int(round(step_one_w * scale_step_two)))
        step_two_h     = max(3, int(round(step_one_h * scale_step_two)))

        blurred_image = (
            image.scaled(
                step_one_w,
                step_one_h,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            .scaled(
                step_two_w,
                step_two_h,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        )

        self.ambient_pixmap = QPixmap.fromImage(blurred_image)

    def ensure_ambient_resources(self) -> None:
        widget_width  = self.width()
        widget_height = self.height()

        if widget_width <= 0 or widget_height <= 0:
            return

        if self.ambient_mask is None:
            padding_mask = 10
            radius_mask  = 7
            cell_size    = padding_mask + radius_mask
            center_span  = 4
            atlas_size   = cell_size * 2 + center_span
            center_min   = float(cell_size)
            center_max   = float(cell_size + center_span)
            glow_spread  = float(padding_mask) - 0.5
            alpha_bytes  = bytearray(atlas_size * atlas_size)

            for row_index in range(atlas_size):
                point_y = float(row_index) + 0.5

                if point_y < center_min:
                    delta_y = center_min - point_y

                elif point_y > center_max:
                    delta_y = point_y - center_max

                else:
                    delta_y = 0.0

                row_offset = row_index * atlas_size

                for column_index in range(atlas_size):
                    point_x = float(column_index) + 0.5

                    if point_x < center_min:
                        delta_x = center_min - point_x

                    elif point_x > center_max:
                        delta_x = point_x - center_max

                    else:
                        delta_x = 0.0

                    outside_distance = math.hypot(delta_x, delta_y) - float(radius_mask)

                    if outside_distance <= 0.0:
                        alpha = 255

                    elif outside_distance >= glow_spread:
                        alpha = 0

                    else:
                        falloff = 1.0 - (outside_distance / glow_spread)
                        alpha   = int(round(255.0 * (falloff * falloff * (3.0 - 2.0 * falloff))))

                    alpha_bytes[row_offset + column_index] = alpha

            self.ambient_mask      = QImage(
                bytes(alpha_bytes),
                atlas_size,
                atlas_size,
                atlas_size,
                QImage.Format.Format_Alpha8
            ).copy()
            self.ambient_mask_cell = cell_size
            self.ambient_mask_span = center_span

        buffer_scale  = min(0.5, 160.0 / float(max(widget_width, widget_height)))
        buffer_width  = max(16, int(round(widget_width  * buffer_scale)))
        buffer_height = max(16, int(round(widget_height * buffer_scale)))

        if self.ambient_buffer is None or self.ambient_mask_size != (buffer_width, buffer_height):
            self.ambient_buffer    = QImage(buffer_width, buffer_height, QImage.Format.Format_ARGB32_Premultiplied)
            self.ambient_mask_size = (buffer_width, buffer_height)

    def resolve_image_widget_size(self, image: QImage) -> tuple[int, int]:
        image_width  = max(1, image.width())
        image_height = max(1, image.height())
        aspect_ratio = float(image_width) / float(image_height)

        screen         = self.screen() or QApplication.primaryScreen()
        available_rect = screen.availableGeometry() if screen else None
        max_screen_w   = int(available_rect.width() * 0.65)  if available_rect else 800
        max_screen_h   = int(available_rect.height() * 0.62) if available_rect else 600

        base_size             = float(self.preview_size_px)
        maximum_canvas_width  = min(max_screen_w, int(round(base_size * 1.65)))
        maximum_canvas_height = min(max_screen_h, int(round(base_size * 1.15)))

        if (float(maximum_canvas_width) / float(max(1, maximum_canvas_height))) >= aspect_ratio:
            canvas_height = maximum_canvas_height
            canvas_width  = max(120, int(round(canvas_height * aspect_ratio)))

        else:
            canvas_width  = maximum_canvas_width
            canvas_height = max(120, int(round(canvas_width / aspect_ratio)))

        padding_px = int(round(Constants.HANDLE_PADDING_PX * 2.0))

        return canvas_width + padding_px, canvas_height + padding_px

    def set_image(self, image: QImage | None) -> None:
        self.active_handle     = None
        self.hovered_handle    = None
        self.last_emitted_rect = QRectF()

        if image is None or image.isNull():
            self.source_image   = None
            self.source_pixmap  = None
            self.ambient_pixmap = None
            self.update()

            return

        self.source_image  = image
        self.source_pixmap = QPixmap.fromImage(image)

        widget_width, widget_height = self.resolve_image_widget_size(image)
        self.setFixedSize(widget_width, widget_height)
        self.build_ambient_pixmap(image)
        self.ensure_ambient_resources()

        full_rect             = QRectF(
            0.0,
            0.0,
            float(image.width()),
            float(image.height())
        )
        self.target_crop_rect = QRectF(full_rect)

        self.crop_rect_handle.stop_targeting()
        self.crop_rect_handle.set_base(QRectF(full_rect))

        self.camera_rect_handle.stop_targeting()
        self.camera_rect_handle.set_base(QRectF(full_rect))

        self.appear_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 360,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            snap_to_start              = True
        )

        self.update()

    def set_crop_rect(
            self,
            crop_rect: QRectF,
            animated:  bool = False
        ) -> None:

        if self.source_image is None or not crop_rect.isValid():
            return

        clamped_rect          = self.clamped_image_rect(crop_rect)
        self.target_crop_rect = QRectF(clamped_rect)

        if animated:
            self.crop_rect_handle.set_target(
                value                      = clamped_rect,
                duration_ms                = 0,
                multiply_duration_by_speed = False
            )
        
            self.camera_rect_handle.set_target(
                value                      = clamped_rect,
                duration_ms                = 0,
                multiply_duration_by_speed = False
            )

            return

        self.crop_rect_handle.stop_targeting()
        self.crop_rect_handle.set_base(QRectF(clamped_rect))
        self.camera_rect_handle.stop_targeting()
        self.camera_rect_handle.set_base(QRectF(clamped_rect))
        self.last_emitted_rect = QRectF(clamped_rect)
        
        self.update()

    def set_preview_size(self, preview_size_px: int) -> None:
        resolved_size = max(120, int(preview_size_px))

        if resolved_size == self.preview_size_px:
            return

        self.preview_size_px = resolved_size

        if self.source_image is not None:
            widget_width, widget_height = self.resolve_image_widget_size(self.source_image)
            self.setFixedSize(widget_width, widget_height)

        else:
            self.setFixedSize(resolved_size, resolved_size)

        self.ensure_ambient_resources()

        self.update()

    def is_full_crop(self) -> bool:
        if self.source_image is None:
            return True

        full_rect = QRectF(
            0.0, 0.0,
            float(self.source_image.width()),
            float(self.source_image.height())
        )

        return not self.rect_significantly_changed(self.target_crop_rect, full_rect, 0.5)

    def reset_crop(self, animated: bool = True) -> None:
        if self.source_image is None or self.is_full_crop():
            return

        full_rect = QRectF(
            0.0, 0.0,
            float(self.source_image.width()),
            float(self.source_image.height())
        )

        self.target_crop_rect = QRectF(full_rect)
        self.active_handle    = None

        if animated:
            self.crop_rect_handle.set_target(
                value                      = full_rect,
                duration_ms                = 0,
                multiply_duration_by_speed = False
            )
        
            self.camera_rect_handle.set_target(
                value                      = full_rect,
                duration_ms                = 0,
                multiply_duration_by_speed = False
            )

        else:
            self.crop_rect_handle.stop_targeting()
            self.crop_rect_handle.set_base(full_rect)
            self.camera_rect_handle.stop_targeting()
            self.camera_rect_handle.set_base(full_rect)

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.9)
        Haptics.ui_haptics.crop_reset(setting_key = "cropper_haptics")

    def current_crop_rect(self) -> QRectF:
        if self.source_image is None:
            return QRectF()

        return self.clamped_image_rect(self.crop_rect_handle.value)

    # Coordinate Geometry

    def canvas_rect(self) -> QRectF:
        padding = Constants.HANDLE_PADDING_PX

        return QRectF(
            padding,
            padding,
            max(10.0, float(self.width()) - padding * 2.0),
            max(10.0, float(self.height()) - padding * 2.0)
        )

    def clamped_image_rect(self, rectangle: QRectF) -> QRectF:
        if self.source_image is None:
            return QRectF()

        image_width  = float(self.source_image.width())
        image_height = float(self.source_image.height())

        left   = max(0.0, min(image_width - 1.0, rectangle.left()))
        top    = max(0.0, min(image_height - 1.0, rectangle.top()))
        right  = max(left + 1.0, min(image_width, rectangle.right()))
        bottom = max(top + 1.0, min(image_height, rectangle.bottom()))

        return QRectF(
            left,
            top,
            right - left,
            bottom - top
        )

    def view_transform_metrics(self, camera_rect: QRectF) -> tuple[float, QPointF, QPointF]:
        canvas     = self.canvas_rect()
        scale_x    = canvas.width() / max(1e-4, camera_rect.width())
        scale_y    = canvas.height() / max(1e-4, camera_rect.height())
        view_scale = min(scale_x, scale_y)

        return view_scale, canvas.center(), camera_rect.center()

    def image_to_widget_point(
            self,
            image_point: QPointF,
            camera_rect: QRectF
        ) -> QPointF:

        view_scale, screen_center, camera_center = self.view_transform_metrics(camera_rect)

        return QPointF(
            screen_center.x() + (image_point.x() - camera_center.x()) * view_scale,
            screen_center.y() + (image_point.y() - camera_center.y()) * view_scale
        )

    def image_to_widget_rect(
            self,
            image_rect:  QRectF,
            camera_rect: QRectF
        ) -> QRectF:

        top_left     = self.image_to_widget_point(image_rect.topLeft(), camera_rect)
        bottom_right = self.image_to_widget_point(image_rect.bottomRight(), camera_rect)

        return QRectF(top_left, bottom_right)

    def handle_positions(self, crop_screen: QRectF) -> dict[str, QPointF]:
        center = crop_screen.center()

        return {
            "top_left":     QPointF(crop_screen.left(),  crop_screen.top()),
            "top":          QPointF(center.x(),          crop_screen.top()),
            "top_right":    QPointF(crop_screen.right(), crop_screen.top()),
            "left":         QPointF(crop_screen.left(),  center.y()),
            "center":       center,
            "right":        QPointF(crop_screen.right(), center.y()),
            "bottom_left":  QPointF(crop_screen.left(),  crop_screen.bottom()),
            "bottom":       QPointF(center.x(),          crop_screen.bottom()),
            "bottom_right": QPointF(crop_screen.right(), crop_screen.bottom())
        }

    def hit_test_handle(self, position: QPointF) -> str | None:
        if self.source_image is None:
            return None

        camera_rect   = self.camera_rect_handle.value
        crop_screen   = self.image_to_widget_rect(self.crop_rect_handle.value, camera_rect)
        positions     = self.handle_positions(crop_screen)
        best_handle   = None
        best_distance = Constants.HANDLE_HIT_RADIUS_PX

        for handle_name in (
            "top_left",
            "top_right",
            "bottom_left",
            "bottom_right",
            "top",
            "bottom",
            "left",
            "right",
            "center"
        ):
            point    = positions[handle_name]
            distance = math.hypot(position.x() - point.x(), position.y() - point.y())

            if distance <= best_distance:
                best_distance = distance
                best_handle   = handle_name

        if best_handle is not None:
            return best_handle

        if crop_screen.contains(position):
            return "center"

        return None

    # Animation Callbacks

    def on_visual_updated(self, value: object) -> None:
        self.update()

    @staticmethod
    def rect_significantly_changed(
            rectangle_a: QRectF,
            rectangle_b: QRectF,
            threshold:   float = 0.4
        ) -> bool:

        return (
            abs(rectangle_a.x() - rectangle_b.x()) > threshold           or
            abs(rectangle_a.y() - rectangle_b.y()) > threshold           or
            abs(rectangle_a.width() - rectangle_b.width()) > threshold   or
            abs(rectangle_a.height() - rectangle_b.height()) > threshold
        )

    def on_crop_rect_animated(self, value: QRectF) -> None:
        if self.source_image is None:
            return

        clamped_rect = self.clamped_image_rect(value)
        full_rect    = QRectF(
            0.0,
            0.0,
            float(self.source_image.width()),
            float(self.source_image.height())
        )

        if self.is_full_crop() and not self.rect_significantly_changed(clamped_rect, full_rect, 0.4):
            clamped_rect = full_rect

        if (
            not self.rect_significantly_changed(clamped_rect, self.last_emitted_rect) and
            not (clamped_rect == full_rect and self.last_emitted_rect != full_rect)
        ):
            self.update()
            return

        self.last_emitted_rect = clamped_rect
        self.crop_changed.emit(clamped_rect)
        self.update()

    def animate_handle_scale(
            self,
            handle_name:  str | None,
            target_scale: float,
            duration_ms:  int
        ) -> None:

        if handle_name is None or handle_name not in self.handle_scale_handles:
            return

        self.handle_scale_handles[handle_name].set_target(
            value                      = target_scale,
            duration_ms                = duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def update_handle_hover(self, handle_name: str | None) -> None:
        if handle_name == self.hovered_handle:
            return

        previous            = self.hovered_handle
        self.hovered_handle = handle_name

        self.animate_handle_scale(previous, 1.0, 160)
        self.animate_handle_scale(handle_name, 1.35, 140)
        self.update_cursor_for_handle(handle_name)

    def update_cursor_for_handle(self, handle_name: str | None) -> None:
        cursor_map = {
            "top_left":     Qt.CursorShape.SizeFDiagCursor,
            "bottom_right": Qt.CursorShape.SizeFDiagCursor,
            "top_right":    Qt.CursorShape.SizeBDiagCursor,
            "bottom_left":  Qt.CursorShape.SizeBDiagCursor,
            "left":         Qt.CursorShape.SizeHorCursor,
            "right":        Qt.CursorShape.SizeHorCursor,
            "top":          Qt.CursorShape.SizeVerCursor,
            "bottom":       Qt.CursorShape.SizeVerCursor,
            "center":       Qt.CursorShape.OpenHandCursor
        }

        if self.active_handle == "center":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        self.setCursor(cursor_map.get(handle_name, Qt.CursorShape.ArrowCursor))

    # Drag Calculation Helpers

    @staticmethod
    def resolve_edge_delta(
            position_coord: float,
            delta_coord:    float,
            edge_coord:     float,
            is_min_edge:    bool
        ) -> float:

        if is_min_edge:
            if delta_coord < 0.0 and position_coord < edge_coord:
                return max(delta_coord, position_coord - edge_coord)

            if delta_coord > 0.0 and position_coord > edge_coord:
                return min(delta_coord, position_coord - edge_coord)

            return 0.0

        if delta_coord > 0.0 and position_coord > edge_coord:
            return min(delta_coord, position_coord - edge_coord)

        if delta_coord < 0.0 and position_coord < edge_coord:
            return max(delta_coord, position_coord - edge_coord)

        return 0.0

    @staticmethod
    def crop_visual_delta_px(
            previous_crop: QRectF,
            current_crop:  QRectF,
            view_scale:    float
        ) -> float:

        delta_left   = abs(current_crop.left()   - previous_crop.left())
        delta_top    = abs(current_crop.top()    - previous_crop.top())
        delta_right  = abs(current_crop.right()  - previous_crop.right())
        delta_bottom = abs(current_crop.bottom() - previous_crop.bottom())

        return max(
            delta_left,
            delta_top,
            delta_right,
            delta_bottom
        ) * view_scale

    def calculate_moved_crop_rect(
            self,
            delta_x_image: float,
            delta_y_image: float,
            image_width:   float,
            image_height:  float
        ) -> QRectF:

        crop_width  = self.target_crop_rect.width()
        crop_height = self.target_crop_rect.height()
        new_left    = max(0.0, min(image_width - crop_width, self.target_crop_rect.left() + delta_x_image))
        new_top     = max(0.0, min(image_height - crop_height, self.target_crop_rect.top() + delta_y_image))

        return QRectF(
            new_left,
            new_top,
            crop_width,
            crop_height
        )

    def calculate_resized_crop_rect(
            self,
            position:       QPointF,
            delta_screen_x: float,
            delta_screen_y: float,
            crop_screen:    QRectF,
            view_scale:     float,
            image_width:    float,
            image_height:   float,
            minimum_width:  float,
            minimum_height: float
        ) -> QRectF:

        safe_scale = max(1e-4, view_scale)
        left       = self.target_crop_rect.left()
        top        = self.target_crop_rect.top()
        right      = self.target_crop_rect.right()
        bottom     = self.target_crop_rect.bottom()

        if "left" in self.active_handle:
            delta_left = self.resolve_edge_delta(
                position.x(),
                delta_screen_x,
                crop_screen.left(),
                True
            ) / safe_scale
            left       = max(0.0, min(right - minimum_width, left + delta_left))

        if "right" in self.active_handle:
            delta_right = self.resolve_edge_delta(
                position.x(),
                delta_screen_x,
                crop_screen.right(),
                False
            ) / safe_scale
            right       = min(image_width, max(left + minimum_width, right + delta_right))

        if "top" in self.active_handle:
            delta_top = self.resolve_edge_delta(
                position.y(),
                delta_screen_y,
                crop_screen.top(),
                True
            ) / safe_scale
            top       = max(0.0, min(bottom - minimum_height, top + delta_top))

        if "bottom" in self.active_handle:
            delta_bottom = self.resolve_edge_delta(
                position.y(),
                delta_screen_y,
                crop_screen.bottom(),
                False
            ) / safe_scale
            bottom       = min(image_height, max(top + minimum_height, bottom + delta_bottom))

        return QRectF(
            left,
            top,
            right - left,
            bottom - top
        )

    # Event Handling

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.source_image is None or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        position   = event.position()
        hit_handle = self.hit_test_handle(position)

        if hit_handle is None:
            return

        self.active_handle   = hit_handle
        self.last_drag_mouse = QPointF(position)

        self.area_tick.start()

        self.grid_opacity_handle.set_target(
            value                      = 0.85,
            duration_ms                = 160,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        self.animate_handle_scale(hit_handle, 1.5, 120)
        self.update_cursor_for_handle(hit_handle)

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 1.1)
        Haptics.ui_haptics.crop_handle_grab(
            is_center   = hit_handle == "center",
            setting_key = "cropper_haptics"
        )
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.source_image is None:
            return

        position = event.position()

        if self.active_handle is None:
            self.update_handle_hover(self.hit_test_handle(position))
            return

        delta_screen_x       = position.x() - self.last_drag_mouse.x()
        delta_screen_y       = position.y() - self.last_drag_mouse.y()
        self.last_drag_mouse = QPointF(position)

        camera_rect      = self.camera_rect_handle.value
        view_scale, _, _ = self.view_transform_metrics(camera_rect)
        safe_scale       = max(1e-4, view_scale)
        image_width      = float(self.source_image.width())
        image_height     = float(self.source_image.height())
        previous_crop    = QRectF(self.target_crop_rect)

        if self.active_handle == "center":
            delta_x_image         = delta_screen_x / safe_scale
            delta_y_image         = delta_screen_y / safe_scale

            self.target_crop_rect = self.calculate_moved_crop_rect(
                delta_x_image,
                delta_y_image,
                image_width,
                image_height
            )

        else:
            crop_screen           = self.image_to_widget_rect(self.crop_rect_handle.value, camera_rect).intersected(self.canvas_rect())
            minimum_width         = max(8.0, image_width * 0.08)
            minimum_height        = max(8.0, image_height * 0.08)

            self.target_crop_rect = self.calculate_resized_crop_rect(
                position,
                delta_screen_x,
                delta_screen_y,
                crop_screen,
                view_scale,
                image_width,
                image_height,
                minimum_width,
                minimum_height
            )

        self.crop_rect_handle.set_target(
            value                      = self.target_crop_rect,
            duration_ms                = 0,
            multiply_duration_by_speed = False
        )

        self.camera_rect_handle.set_target(
            value                      = self.target_crop_rect,
            duration_ms                = 0,
            multiply_duration_by_speed = False
        )

        actual_delta_px = self.crop_visual_delta_px(previous_crop, self.target_crop_rect, view_scale)
        self.area_tick.process_drag(actual_delta_px)
        
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.active_handle is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return

        released_handle    = self.active_handle
        self.active_handle = None

        self.grid_opacity_handle.set_target(
            value                      = 0.28,
            duration_ms                = 240,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

        target_scale = 1.35 if self.hovered_handle == released_handle else 1.0
        self.animate_handle_scale(released_handle, target_scale, 180)

        self.camera_rect_handle.set_target(
            value                      = self.target_crop_rect,
            duration_ms                = 0,
            multiply_duration_by_speed = False
        )

        self.area_tick.stop()
        self.update_handle_hover(self.hit_test_handle(event.position()))

        Player.ui_player.play_sound("Alerts/Clicks/Toggle1", speed = 1.0)
        Haptics.ui_haptics.button_release(
            strength    = 0.72,
            setting_key = "cropper_haptics"
        )

        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self.source_image is not None and event.button() == Qt.MouseButton.LeftButton:
            self.reset_crop(animated = True)
            event.accept()
            return

        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event: object) -> None:
        super().leaveEvent(event)

        if self.active_handle is None:
            self.update_handle_hover(None)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.ensure_ambient_resources()
        self.update()

    def hideEvent(self, event: QHideEvent) -> None:
        self.active_handle = None
        self.area_tick.stop()
        super().hideEvent(event)

    # Painting

    def ensure_container_path(self, canvas: QRectF) -> QPainterPath:
        if canvas != self.cached_canvas_rect:
            self.cached_canvas_rect    = QRectF(canvas)
            self.cached_container_path = QPainterPath()
            self.cached_container_path.addRoundedRect(canvas, Constants.CORNER_RADIUS_PX, Constants.CORNER_RADIUS_PX)

        return self.cached_container_path

    def draw_background(
            self,
            painter: QPainter,
            canvas:  QRectF
        ) -> None:

        painter.setClipPath(self.ensure_container_path(canvas))
        painter.fillRect(canvas, self.cached_background_color)

    def draw_image(
            self,
            painter:           QPainter,
            canvas:            QRectF,
            image_screen_rect: QRectF,
            image_full_rect:   QRectF
        ) -> None:

        painter.setClipPath(self.ensure_container_path(canvas))
        painter.drawPixmap(image_screen_rect, self.source_pixmap, image_full_rect)

    def draw_dark_overlay(
            self,
            painter:           QPainter,
            canvas:            QRectF,
            image_screen_rect: QRectF,
            crop_screen_rect:  QRectF,
            appear_progress:   float
        ) -> None:

        visible_image = image_screen_rect.intersected(canvas)

        if visible_image.isEmpty():
            return

        mask_color = QColor(self.cached_mask_color)
        mask_color.setAlpha(int(mask_color.alpha() * appear_progress))

        if mask_color.alpha() <= 0:
            return

        hole_rect = crop_screen_rect.intersected(visible_image)

        if hole_rect.isEmpty():
            painter.fillRect(visible_image, mask_color)
            return

        bands = (
            QRectF(
                visible_image.left(),
                visible_image.top(),
                visible_image.width(),
                hole_rect.top()        - visible_image.top()
            ),
            QRectF(
                visible_image.left(),
                hole_rect.bottom(),
                visible_image.width(),
                visible_image.bottom() - hole_rect.bottom()
            ),
            QRectF(
                visible_image.left(),
                hole_rect.top(),
                hole_rect.left()      - visible_image.left(),
                hole_rect.height()
            ),
            QRectF(
                hole_rect.right(),
                hole_rect.top(),
                visible_image.right() - hole_rect.right(),
                hole_rect.height()
            )
        )

        for band_rect in bands:
            if band_rect.width() > 0.0 and band_rect.height() > 0.0:
                painter.fillRect(band_rect, mask_color)

    def draw_ambient_light(
            self,
            painter:           QPainter,
            canvas:            QRectF,
            image_screen_rect: QRectF,
            appear_progress:   float
        ) -> None:

        if appear_progress <= 0.01 or self.ambient_pixmap is None:
            return

        visible_image_rect = image_screen_rect.intersected(canvas)

        if visible_image_rect.isEmpty():
            return

        self.ensure_ambient_resources()

        if self.ambient_buffer is None or self.ambient_mask is None:
            return

        buffer_width  = self.ambient_buffer.width()
        buffer_height = self.ambient_buffer.height()
        scale_x       = float(buffer_width)  / float(max(1, self.width()))
        scale_y       = float(buffer_height) / float(max(1, self.height()))
        padding_px    = Constants.HANDLE_PADDING_PX

        target_glow_rect = QRectF(
            (image_screen_rect.left()   - padding_px) * scale_x,
            (image_screen_rect.top()    - padding_px) * scale_y,
            (image_screen_rect.width()  + padding_px * 2.0) * scale_x,
            (image_screen_rect.height() + padding_px * 2.0) * scale_y
        )

        ambient_source_rect = QRectF(
            0.0,
            0.0,
            float(self.ambient_pixmap.width()),
            float(self.ambient_pixmap.height())
        )

        visible_left   = visible_image_rect.left()   * scale_x
        visible_top    = visible_image_rect.top()    * scale_y
        visible_right  = visible_image_rect.right()  * scale_x
        visible_bottom = visible_image_rect.bottom() * scale_y
        padding_x      = padding_px * scale_x
        padding_y      = padding_px * scale_y
        radius_x       = min(Constants.CORNER_RADIUS_PX * scale_x, (visible_right  - visible_left) * 0.5)
        radius_y       = min(Constants.CORNER_RADIUS_PX * scale_y, (visible_bottom - visible_top)  * 0.5)

        outer_left   = visible_left   - padding_x
        outer_top    = visible_top    - padding_y
        outer_right  = visible_right  + padding_x
        outer_bottom = visible_bottom + padding_y
        inner_left   = visible_left   + radius_x
        inner_top    = visible_top    + radius_y
        inner_right  = visible_right  - radius_x
        inner_bottom = visible_bottom - radius_y

        cell        = float(self.ambient_mask_cell)
        span        = float(self.ambient_mask_span)
        far_offset  = cell + span
        mid_offset  = cell + 1.0
        mid_span    = max(1.0, span - 2.0)

        destination_x = (
            (outer_left,  inner_left  - outer_left,  0.0,        cell),
            (inner_left,  inner_right - inner_left,  mid_offset, mid_span),
            (inner_right, outer_right - inner_right, far_offset, cell)
        )

        destination_y = (
            (outer_top,    inner_top    - outer_top,    0.0,        cell),
            (inner_top,    inner_bottom - inner_top,    mid_offset, mid_span),
            (inner_bottom, outer_bottom - inner_bottom, far_offset, cell)
        )

        self.ambient_buffer.fill(Qt.GlobalColor.transparent)

        buffer_painter = QPainter(self.ambient_buffer)
        buffer_painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        buffer_painter.drawPixmap(target_glow_rect, self.ambient_pixmap, ambient_source_rect)
        buffer_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)

        for destination_y_coord, destination_height, source_y_coord, source_height in destination_y:
            if destination_height <= 0.0:
                continue

            for destination_x_coord, destination_width, source_x_coord, source_width in destination_x:
                if destination_width <= 0.0:
                    continue

                buffer_painter.drawImage(
                    QRectF(
                        destination_x_coord,
                        destination_y_coord,
                        destination_width,
                        destination_height
                    ),
                    self.ambient_mask,
                    QRectF(
                        source_x_coord,
                        source_y_coord,
                        source_width,
                        source_height
                    )
                )

        buffer_painter.end()

        painter.save()
        painter.setOpacity(0.72 * appear_progress)
        painter.drawImage(QRectF(self.rect()), self.ambient_buffer)
        painter.restore()

    def draw_grid_lines(
            self,
            painter:          QPainter,
            crop_screen_rect: QRectF,
            appear_progress:  float
        ) -> None:

        grid_alpha = int(255.0 * float(self.grid_opacity_handle.value) * appear_progress)

        if grid_alpha <= 2:
            return

        grid_color = QColor(self.cached_grid_color)
        grid_color.setAlpha(grid_alpha)

        painter.setPen(QPen(grid_color, 1.0))

        for fraction in (1.0 / 3.0, 2.0 / 3.0):
            line_x = crop_screen_rect.left() + crop_screen_rect.width() * fraction
            line_y = crop_screen_rect.top()  + crop_screen_rect.height() * fraction

            painter.drawLine(QPointF(line_x, crop_screen_rect.top()), QPointF(line_x, crop_screen_rect.bottom()))
            painter.drawLine(QPointF(crop_screen_rect.left(), line_y), QPointF(crop_screen_rect.right(), line_y))

    def draw_crop_border(
            self,
            painter:          QPainter,
            crop_screen_rect: QRectF,
            appear_progress:  float
        ) -> None:

        border_color = QColor(self.cached_border_color)
        border_color.setAlpha(int(border_color.alpha() * appear_progress))

        painter.setPen(QPen(border_color, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(crop_screen_rect)

    @staticmethod
    def draw_center_handle(
            painter:         QPainter,
            point:           QPointF,
            scale:           float,
            appear_progress: float,
            base_color:      QColor
        ) -> None:

        ring_radius = 6.0 * scale

        painter.setPen(QPen(base_color, 1.8))
        painter.setBrush(QColor(
            0,
            0,
            0,
            int(110.0 * appear_progress)
        ))
        painter.drawEllipse(point, ring_radius, ring_radius)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(base_color)
        painter.drawEllipse(point, 2.2 * scale, 2.2 * scale)

    @staticmethod
    def draw_pill_handle(
            painter:     QPainter,
            point:       QPointF,
            scale:       float,
            base_color:  QColor,
            is_vertical: bool
        ) -> None:

        pill_width  = (4.2 if is_vertical else 16.0) * scale
        pill_height = (16.0 if is_vertical else 4.2) * scale
        radius      = (pill_width if is_vertical else pill_height) * 0.5
        
        pill_rect   = QRectF(
            point.x() - pill_width * 0.5,
            point.y() - pill_height * 0.5,
            pill_width,
            pill_height
        )

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(base_color)
        painter.drawRoundedRect(pill_rect, radius, radius)

    @staticmethod
    def draw_corner_handle(
            painter:         QPainter,
            point:           QPointF,
            scale:           float,
            appear_progress: float,
            base_color:      QColor
        ) -> None:

        dot_radius = 4.8 * scale

        painter.setPen(QPen(QColor(
            0,
            0,
            0,
            int(160.0 * appear_progress)
        ), 1.5))
        painter.setBrush(base_color)
        painter.drawEllipse(point, dot_radius, dot_radius)

    def draw_handles(
            self,
            painter:          QPainter,
            crop_screen_rect: QRectF,
            appear_progress:  float
        ) -> None:

        positions = self.handle_positions(crop_screen_rect)

        for handle_name, point in positions.items():
            scale      = float(self.handle_scale_handles[handle_name].value) * appear_progress
            is_active  = self.active_handle == handle_name or self.hovered_handle == handle_name
            base_color = QColor(self.cached_accent_color if is_active else self.cached_border_color)
            base_color.setAlpha(int(255.0 * appear_progress))

            if handle_name == "center":
                self.draw_center_handle(
                    painter,
                    point,
                    scale,
                    appear_progress,
                    base_color
                )
                continue

            if handle_name in ("top", "bottom"):
                self.draw_pill_handle(
                    painter,
                    point,
                    scale,
                    base_color,
                    is_vertical = False
                )
                continue

            if handle_name in ("left", "right"):
                self.draw_pill_handle(
                    painter,
                    point,
                    scale,
                    base_color,
                    is_vertical = True
                )
                continue

            self.draw_corner_handle(
                painter,
                point,
                scale,
                appear_progress,
                base_color
            )

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.source_image is None or self.source_pixmap is None:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        canvas          = self.canvas_rect()
        appear_progress = max(0.0, min(1.0, float(self.appear_handle.value)))
        camera_rect     = self.camera_rect_handle.value
        crop_rect       = self.crop_rect_handle.value

        image_full_rect   = QRectF(
            0.0,
            0.0,
            float(self.source_image.width()),
            float(self.source_image.height())
        )
        image_screen_rect = self.image_to_widget_rect(image_full_rect, camera_rect)
        crop_screen_rect  = self.image_to_widget_rect(crop_rect, camera_rect)
        visible_crop_rect = crop_screen_rect.intersected(canvas)

        painter.save()
        self.draw_background(painter, canvas)
        painter.restore()

        self.draw_ambient_light(
            painter,
            canvas,
            image_screen_rect,
            appear_progress
        )

        painter.save()
        self.draw_image(
            painter,
            canvas,
            image_screen_rect,
            image_full_rect
        )
        self.draw_dark_overlay(
            painter,
            canvas,
            image_screen_rect,
            crop_screen_rect,
            appear_progress
        )
        self.draw_grid_lines(painter, visible_crop_rect, appear_progress)
        painter.restore()

        if appear_progress <= 0.01:
            painter.end()
            return

        self.draw_crop_border(painter, visible_crop_rect, appear_progress)
        self.draw_handles(painter, visible_crop_rect, appear_progress)
        painter.end()