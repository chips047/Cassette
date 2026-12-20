import os
import math
import time
import shutil

from loguru import logger

from PyQt6.QtGui import (
    QIcon,
    QColor,
    QImage,
    QPainter,
    QHideEvent,
    QTransform,
    QEnterEvent,
    QMouseEvent,
    QPaintEvent,
    QResizeEvent,
    QLinearGradient
)

from PyQt6.QtCore import (
    Qt,
    QSize,
    QEvent,
    QTimer,
    QObject,
    QPointF,
    pyqtSignal
)

from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QWidget,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QApplication
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Interface import (
    Widgets,
    Windows
)

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from System.Services import (
    Player,
    Haptics,
    ProjectSaver
)

# Fading Label Widget

class FadingLabel(QLabel):
    def __init__(
            self,
            text:   str = "",
            parent: QWidget | None = None
        ) -> None:

        super().__init__(text, parent)

        self.fade_width = 40

        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.fontMetrics().height())

    def paintEvent(self, event: QPaintEvent) -> None:
        label_text = self.text()

        if not label_text:
            return

        font_metrics = self.fontMetrics()
        text_width   = font_metrics.horizontalAdvance(label_text)
        total_width  = self.width()
        total_height = self.height()

        if total_width <= 0 or total_height <= 0:
            return

        if text_width <= total_width:
            super().paintEvent(event)
            return

        fade_length = min(self.fade_width, total_width)

        if fade_length <= 0:
            return

        pixel_ratio = self.devicePixelRatioF()
        image_size  = QSize(
            max(1, int(round(total_width * pixel_ratio))),
            max(1, int(round(total_height * pixel_ratio)))
        )

        buffer_image = QImage(
            image_size,
            QImage.Format.Format_ARGB32_Premultiplied
        )
        buffer_image.setDevicePixelRatio(pixel_ratio)
        buffer_image.fill(Qt.GlobalColor.transparent)

        image_painter = QPainter(buffer_image)
        image_painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.SmoothPixmapTransform |
            QPainter.RenderHint.TextAntialiasing
        )
        image_painter.setFont(self.font())

        client_rectangle  = self.rect()
        drawing_rectangle = self.rect()
        drawing_rectangle.setWidth(max(total_width, text_width + 10))

        self.style().drawItemText(
            image_painter,
            drawing_rectangle,
            int(self.alignment() | Qt.TextFlag.TextSingleLine),
            self.palette(),
            self.isEnabled(),
            label_text,
            self.foregroundRole()
        )

        fade_gradient = QLinearGradient(
            float(total_width - fade_length),
            0.0,
            float(total_width),
            0.0
        )
        fade_gradient.setColorAt(0.0, QColor(0, 0, 0, 255))
        fade_gradient.setColorAt(1.0, QColor(0, 0, 0, 0))

        image_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        image_painter.fillRect(client_rectangle, fade_gradient)
        image_painter.end()

        label_painter = QPainter(self)
        label_painter.drawImage(client_rectangle, buffer_image)
        label_painter.end()

# Track Item Widget

class TrackItemWidget(Lifecycle.LoomAnimationMixin, QWidget):
    edit_clicked               = pyqtSignal(str)
    audio_clicked              = pyqtSignal(str)
    project_deleted            = pyqtSignal()
    project_deletion_requested = pyqtSignal(object)

    def __init__(
            self,
            project_identifier: str,
            title:              str,
            artist:             str,
            subtitle:           str,
            main_menu:          QWidget | None = None
        ) -> None:

        super().__init__(main_menu)

        self.project_identifier     = project_identifier
        self.main_menu              = main_menu
        self.action_buttons         = []
        self.is_deleting            = False
        self.original_title         = title
        self.original_subtitle      = f"{artist}  {subtitle}"

        self.flip_angle             = 0.0
        self.is_flipped             = False
        self.is_flipping            = False
        self.flip_target_back       = False
        self.front_snapshot         = None
        self.back_snapshot          = None
        self.flip_buffer_image      = None

        self.press_tilt_x           = 0.0
        self.press_tilt_y           = 0.0
        self.press_scale            = 1.0
        self.is_mouse_held          = False
        self.release_filter_active  = False
        self.press_tilt_active      = False
        self.tilt_snapshot          = None
        self.tilt_buffer_image      = None
        self.last_tilt_haptic_sec   = 0.0
        self.last_tilt_haptic_pos   = QPointF()

        self.tilt_settle_timer = QTimer(self)
        self.tilt_settle_timer.setSingleShot(True)
        self.tilt_settle_timer.timeout.connect(self.check_press_tilt_settled)

        self.setFixedHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.background_frame = QFrame(self)
        self.background_frame.setStyleSheet(Styles.Controls.TrackCard)
        self.background_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(0)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self.background_frame)

        content_layout = QVBoxLayout(self.background_frame)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(4)

        top_layout  = QHBoxLayout()
        info_layout = QVBoxLayout()
        info_layout.setSpacing(4)

        self.title_label = FadingLabel(title)
        self.title_label.setFont(Utils.NType(11.5))
        self.title_label.setStyleSheet(Styles.Other.Font)
        self.title_label.setMinimumWidth(0)

        self.artist_label = FadingLabel(self.original_subtitle)
        self.artist_label.setFont(Utils.NType(9))
        self.artist_label.setStyleSheet(Styles.Other.SecondFont)
        self.artist_label.setMinimumWidth(0)

        info_layout.addWidget(self.title_label)
        info_layout.addWidget(self.artist_label)
        info_layout.addStretch()

        top_layout.addLayout(info_layout)
        top_layout.addStretch()

        bottom_layout = QHBoxLayout()
        bottom_layout.setContentsMargins(
            0,
            16,
            0,
            0
        )

        icons_layout = QHBoxLayout()
        icons_layout.setSpacing(4)

        icons_data = [
            ("Save.png",     self.on_export_clicked),
            ("Edit.png",     self.on_edit_clicked),
            ("Settings.png", self.on_audio_clicked),
            ("Delete.png",   self.on_delete_clicked)
        ]

        for icon_name, slot_handler in icons_data:
            button = Widgets.IconButtonSmall(QIcon(f"System/Assets/Icons/ProjectMenu/{icon_name}"))
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(slot_handler)
            icons_layout.addWidget(button)
            self.action_buttons.append(button)

        bottom_layout.addLayout(icons_layout)
        bottom_layout.addStretch()

        content_layout.addLayout(top_layout)
        content_layout.addLayout(bottom_layout)

        self.build_delete_side()
        self.setup_card_animations()

    # Setup

    def build_delete_side(self) -> None:
        self.delete_frame = QFrame(self)
        self.delete_frame.setStyleSheet(Styles.Controls.TrackCard)
        self.delete_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.delete_frame.hide()

        delete_content_layout = QVBoxLayout(self.delete_frame)
        delete_content_layout.setContentsMargins(
            16,
            16,
            16,
            16
        )
        delete_content_layout.setSpacing(4)

        delete_info_layout = QVBoxLayout()
        delete_info_layout.setContentsMargins(
            0,
            0,
            0,
            0
        )
        delete_info_layout.setSpacing(2)

        self.delete_title_label = QLabel("Remove?")
        self.delete_title_label.setFont(Utils.NType(11.5))
        self.delete_title_label.setStyleSheet(Styles.Other.Font)
        self.delete_title_label.setMinimumWidth(0)

        delete_info_layout.addWidget(self.delete_title_label)

        delete_buttons_layout = QHBoxLayout()
        delete_buttons_layout.setContentsMargins(
            0,
            0,
            0,
            0
        )
        delete_buttons_layout.setSpacing(8)

        self.cancel_delete_button  = Widgets.ButtonWithOutline("Cancel")
        self.confirm_delete_button = Widgets.NothingButton("Remove")

        for button in (self.cancel_delete_button, self.confirm_delete_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.cancel_delete_button.clicked.connect(self.on_cancel_delete_clicked)
        self.confirm_delete_button.clicked.connect(self.on_confirm_delete_clicked)

        delete_buttons_layout.addWidget(self.cancel_delete_button, 1)
        delete_buttons_layout.addWidget(self.confirm_delete_button, 1)

        delete_content_layout.addLayout(delete_info_layout)
        delete_content_layout.addStretch()
        delete_content_layout.addLayout(delete_buttons_layout)

    def setup_card_animations(self) -> None:
        self.button_hover_scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "card_button_hover_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_button_hover_scale_changed
        )

        self.flip_angle_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "card_flip_angle",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_flip_angle_changed
        )

        self.tilt_x_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "card_tilt_x",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.on_press_tilt_x_changed
        )

        self.tilt_y_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "card_tilt_y",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.on_press_tilt_y_changed
        )

        self.press_scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "card_press_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.ADD,
            on_change  = self.on_press_scale_changed
        )

    # Size Hints

    def sizeHint(self) -> QSize:
        return QSize(0, 120)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 120)

    # Events

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)

        if self.is_deleting or self.is_flipped or self.is_flipping:
            return

        self.button_hover_scale_handle.set_target(
            value           = 0.965,
            duration_ms     = 140,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)

        if self.is_deleting or self.is_flipped or self.is_flipping:
            return

        self.button_hover_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 160,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def hideEvent(self, event: QHideEvent) -> None:
        self.reset_press_tilt()
        self.button_hover_scale_handle.stop_targeting()
        self.button_hover_scale_handle.set_base(1.0)
        self.on_button_hover_scale_changed(1.0)

        super().hideEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.delete_frame.setGeometry(self.rect())

        if self.is_flipping:
            self.capture_flip_snapshots()
            return

        if self.press_tilt_active:
            self.capture_tilt_snapshot()

    def paint_tilted_snapshot(
            self,
            snapshot:     QImage,
            buffer_image: QImage | None,
            tilt_x:       float,
            tilt_y:       float,
            scale_factor: float,
            shade_alpha:  int
        ) -> None:

        drawable_image = snapshot

        if shade_alpha > 0 and buffer_image is not None:
            buffer_image.fill(Qt.GlobalColor.transparent)

            buffer_painter = QPainter(buffer_image)
            buffer_painter.drawImage(0, 0, snapshot)
            buffer_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
            buffer_painter.fillRect(self.rect(), QColor(
                0,
                0,
                0,
                shade_alpha
            ))
            buffer_painter.end()

            drawable_image = buffer_image

        center_x  = float(self.width()) * 0.5
        center_y  = float(self.height()) * 0.5
        transform = QTransform()

        transform.translate(center_x, center_y)
        transform.scale(scale_factor, scale_factor)

        if abs(tilt_x) > 0.001:
            transform.rotate(tilt_x, Qt.Axis.XAxis)

        if abs(tilt_y) > 0.001:
            transform.rotate(tilt_y, Qt.Axis.YAxis)

        transform.translate(-center_x, -center_y)

        painter = QPainter(self)

        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.SmoothPixmapTransform
        )

        painter.setTransform(transform)
        painter.drawImage(self.rect(), drawable_image)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.is_flipping:
            angle_degrees = self.flip_angle
            is_back_face  = angle_degrees >= 90.0
            snapshot      = self.back_snapshot if is_back_face else self.front_snapshot

            if snapshot is None or snapshot.isNull():
                return

            local_angle     = (angle_degrees - 180.0) if is_back_face else angle_degrees
            angle_radians   = math.radians(abs(local_angle))
            sine_angle      = math.sin(angle_radians)
            cosine_angle    = math.cos(angle_radians)
            center_x        = float(self.width()) * 0.5
            perspective_max = 1024.0 / max(200.0, 1024.0 - center_x * sine_angle)
            depth_scale     = (1.0 - 0.08 * sine_angle) / perspective_max
            shade_alpha     = int(round((1.0 - cosine_angle) * 145.0))

            self.paint_tilted_snapshot(
                snapshot,
                self.flip_buffer_image,
                0.0,
                local_angle,
                depth_scale,
                shade_alpha
            )

            return

        if self.press_tilt_active and self.tilt_snapshot is not None and not self.tilt_snapshot.isNull():
            tilt_magnitude = max(abs(self.press_tilt_x), abs(self.press_tilt_y))
            shade_alpha    = int(round(min(1.0, tilt_magnitude / 18.0) * 38.0))

            self.paint_tilted_snapshot(
                self.tilt_snapshot,
                self.tilt_buffer_image,
                self.press_tilt_x,
                self.press_tilt_y,
                self.press_scale,
                shade_alpha
            )

            return

        super().paintEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.is_deleting and not self.is_flipping:
            self.start_press_tilt(event.position())
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.is_mouse_held and not self.is_deleting and not self.is_flipping:
            self.update_press_tilt(event.position())
            event.accept()

            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.is_mouse_held:
            self.release_press_tilt()
            event.accept()

            return

        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.is_deleting and not self.is_flipped and not self.is_flipping:
            self.play_confirm_open_animation()
            event.accept()
            
            return

        super().mouseDoubleClickEvent(event)

    def play_confirm_open_animation(self) -> None:
        self.tilt_settle_timer.stop()
        self.tilt_x_handle.stop()
        self.tilt_y_handle.stop()
        self.press_scale_handle.stop()

        if self.mouseGrabber() is self:
            self.releaseMouse()

        Haptics.ui_haptics.card_open(setting_key = "track_card_haptics")
        Player.ui_player.play_sound("Controls/Buttons/Press", speed = 1.15)

        self.press_scale_handle.play_curve(
            keyframes       = [
                (0.0, float(self.press_scale)),
                (0.22, 0.88),
                (0.55, 1.03),
                (1.0, 1.00)
            ],
            duration_ms     = 280,
            easing_function = LoomEngine.Easing.ease_out_back
        )
        
        self.tilt_x_handle.play_curve(
            keyframes       = [
                (0.0, float(self.press_tilt_x)),
                (0.3, -12.0),
                (1.0, 0.0)
            ],
            duration_ms     = 280,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.tilt_y_handle.set_target(
            value           = 0.0,
            duration_ms     = 180,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.edit_clicked.emit(self.project_identifier)

    # Animation Callbacks

    def on_button_hover_scale_changed(self, value: float) -> None:
        scale_value = float(value)

        for button in self.action_buttons:
            button.set_external_scale(scale_value)

    def on_press_tilt_x_changed(self, value: float) -> None:
        self.press_tilt_x = max(-38.0, min(38.0, float(value)))
        self.update()

    def on_press_tilt_y_changed(self, value: float) -> None:
        self.press_tilt_y = max(-32.0, min(32.0, float(value)))
        self.update()

    def on_press_scale_changed(self, value: float) -> None:
        self.press_scale = max(0.84, min(1.0, float(value)))
        self.update()

    def on_flip_angle_changed(self, value: float) -> None:
        self.flip_angle = float(value)
        self.update()

    # Press Tilt Animation

    def active_card_frame(self) -> QFrame:
        return self.delete_frame if self.is_flipped else self.background_frame

    def calculate_target_tilt(self, position: QPointF) -> tuple[float, float]:
        center_x_px = float(self.width()) * 0.5
        center_y_px = float(self.height()) * 0.5

        if center_x_px <= 0.0 or center_y_px <= 0.0:
            return 0.0, 0.0

        normalized_x = max(-1.0, min(1.0, (position.x() - center_x_px) / center_x_px))
        normalized_y = max(-1.0, min(1.0, (position.y() - center_y_px) / center_y_px))
        max_tilt_x   = min(math.degrees(math.atan2(18.0, center_y_px)), 16.0)
        max_tilt_y   = min(math.degrees(math.atan2(28.0, center_x_px)), 14.0)

        return -normalized_y * max_tilt_x, -normalized_x * max_tilt_y

    def capture_tilt_snapshot(self) -> None:
        frame = self.active_card_frame()
        frame.setGeometry(self.rect())
        frame.ensurePolished()

        if frame.layout() is not None:
            frame.layout().activate()

        self.tilt_snapshot     = self.render_frame_snapshot(frame)
        self.tilt_buffer_image = QImage(
            self.tilt_snapshot.size(),
            QImage.Format.Format_ARGB32_Premultiplied
        )
        self.tilt_buffer_image.setDevicePixelRatio(self.tilt_snapshot.devicePixelRatio())

    def install_release_filter(self) -> None:
        if self.release_filter_active:
            return

        application = QApplication.instance()

        if application is not None:
            application.installEventFilter(self)
            self.release_filter_active = True

    def remove_release_filter(self) -> None:
        if not self.release_filter_active:
            return

        application = QApplication.instance()

        if application is not None:
            application.removeEventFilter(self)

        self.release_filter_active = False

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if self.is_mouse_held:
            event_type = event.type()

            if event_type == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
                local_position = self.mapFromGlobal(event.globalPosition().toPoint())
                self.update_press_tilt(QPointF(local_position))

            elif event_type == QEvent.Type.MouseButtonRelease and isinstance(event, QMouseEvent) and event.button() == Qt.MouseButton.LeftButton:
                self.release_press_tilt()

            elif event_type in (QEvent.Type.WindowDeactivate, QEvent.Type.ApplicationDeactivate):
                self.release_press_tilt()

        return super().eventFilter(watched, event)

    def trigger_tilt_haptic_tick(
            self,
            position:      QPointF,
            target_tilt_x: float,
            target_tilt_y: float
        ) -> None:

        delta_px = math.hypot(
            position.x() - self.last_tilt_haptic_pos.x(),
            position.y() - self.last_tilt_haptic_pos.y()
        )

        if delta_px < 3.0:
            return

        current_time_sec = time.perf_counter()
        elapsed_ms       = (current_time_sec - self.last_tilt_haptic_sec) * 1000.0

        if elapsed_ms < 28.0:
            return

        self.last_tilt_haptic_pos = QPointF(position)
        self.last_tilt_haptic_sec = current_time_sec
        tilt_magnitude            = max(abs(target_tilt_x), abs(target_tilt_y))
        tilt_ratio                = max(0.0, min(1.0, tilt_magnitude / 16.0))

        Haptics.ui_haptics.card_tilt_tick(
            tilt_ratio  = tilt_ratio,
            setting_key = "track_card_haptics"
        )

    def update_press_tilt(self, position: QPointF) -> None:
        target_tilt_x, target_tilt_y = self.calculate_target_tilt(position)

        self.tilt_x_handle.set_target(
            value           = target_tilt_x,
            duration_ms     = 70,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.tilt_y_handle.set_target(
            value           = target_tilt_y,
            duration_ms     = 70,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

        self.trigger_tilt_haptic_tick(position, target_tilt_x, target_tilt_y)
        self.update()

    def start_press_tilt(self, position: QPointF) -> None:
        if self.is_deleting or self.is_flipping:
            return

        target_tilt_x, target_tilt_y = self.calculate_target_tilt(position)

        self.grabMouse()

        if not self.press_tilt_active:
            self.press_tilt_active = True
            self.capture_tilt_snapshot()
            self.active_card_frame().hide()

        self.tilt_settle_timer.stop()
        
        self.is_mouse_held        = True
        self.last_tilt_haptic_pos = QPointF(position)
        self.last_tilt_haptic_sec = time.perf_counter()

        self.install_release_filter()

        self.tilt_x_handle.set_target(
            value           = target_tilt_x,
            duration_ms     = 110,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.tilt_y_handle.set_target(
            value           = target_tilt_y,
            duration_ms     = 110,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.press_scale_handle.set_target(
            value           = 0.965,
            duration_ms     = 110,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.update()

    def release_press_tilt(self) -> None:
        if not self.is_mouse_held:
            return

        self.is_mouse_held = False
        self.remove_release_filter()

        if self.mouseGrabber() is self:
            self.releaseMouse()

        self.tilt_x_handle.set_target(
            value           = 0.0,
            duration_ms     = 220,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.tilt_y_handle.set_target(
            value           = 0.0,
            duration_ms     = 220,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.press_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 220,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )
        
        self.tilt_settle_timer.start(240)

    def check_press_tilt_settled(self) -> None:
        if self.is_mouse_held or self.tilt_settle_timer.isActive():
            return

        self.reset_press_tilt()

    def reset_press_tilt(self) -> None:
        self.tilt_settle_timer.stop()
        self.remove_release_filter()

        if self.mouseGrabber() is self:
            self.releaseMouse()

        self.tilt_x_handle.stop()
        self.tilt_y_handle.stop()
        self.press_scale_handle.stop()

        self.tilt_x_handle.set_base(0.0)
        self.tilt_y_handle.set_base(0.0)
        self.press_scale_handle.set_base(1.0)

        self.press_tilt_x      = 0.0
        self.press_tilt_y      = 0.0
        self.press_scale       = 1.0
        self.is_mouse_held     = False
        self.press_tilt_active = False
        self.tilt_snapshot     = None
        self.tilt_buffer_image = None

        if not self.is_flipping:
            self.active_card_frame().show()

        self.update()

    def on_flip_finished(self) -> None:
        if not self.is_flipping:
            return

        self.is_flipping = False
        self.is_flipped  = self.flip_target_back
        self.flip_angle  = 180.0 if self.is_flipped else 0.0

        if self.is_flipped:
            self.background_frame.hide()
            self.delete_frame.setGeometry(self.rect())
            self.delete_frame.show()
            self.delete_frame.raise_()

        else:
            self.delete_frame.hide()
            self.background_frame.setGeometry(self.rect())
            self.background_frame.show()
            self.background_frame.raise_()

        self.front_snapshot    = None
        self.back_snapshot     = None
        self.flip_buffer_image = None
        
        self.update()

    # Flip Animation

    def render_frame_snapshot(self, frame: QFrame) -> QImage:
        pixel_ratio = self.devicePixelRatioF()
        
        image_size  = QSize(
            max(1, int(round(frame.width()  * pixel_ratio))),
            max(1, int(round(frame.height() * pixel_ratio)))
        )

        snapshot = QImage(image_size, QImage.Format.Format_ARGB32_Premultiplied)
        snapshot.setDevicePixelRatio(pixel_ratio)
        snapshot.fill(Qt.GlobalColor.transparent)

        painter = QPainter(snapshot)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.SmoothPixmapTransform
        )

        
        frame.render(painter)
        
        painter.end()

        corner_mask = QImage(image_size, QImage.Format.Format_ARGB32_Premultiplied)
        corner_mask.setDevicePixelRatio(pixel_ratio)
        corner_mask.fill(Qt.GlobalColor.transparent)

        mask_painter = QPainter(corner_mask)
        mask_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        mask_painter.setPen(Qt.PenStyle.NoPen)
        mask_painter.setBrush(Qt.GlobalColor.white)
        mask_painter.drawRoundedRect(frame.rect(), 24.0, 24.0)
        mask_painter.end()

        painter = QPainter(snapshot)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.drawImage(frame.rect(), corner_mask)
        painter.end()

        return snapshot

    def capture_flip_snapshots(self) -> None:
        target_rectangle = self.rect()

        for frame in (self.background_frame, self.delete_frame):
            frame.setGeometry(target_rectangle)
            frame.ensurePolished()

            if frame.layout() is not None:
                frame.layout().activate()

            for child_widget in frame.findChildren(QWidget):
                child_widget.ensurePolished()

                if child_widget.layout() is not None:
                    child_widget.layout().activate()

        self.front_snapshot    = self.render_frame_snapshot(self.background_frame)
        self.back_snapshot     = self.render_frame_snapshot(self.delete_frame)
        
        self.flip_buffer_image = QImage(
            self.front_snapshot.size(),
            QImage.Format.Format_ARGB32_Premultiplied
        )
        
        self.flip_buffer_image.setDevicePixelRatio(self.front_snapshot.devicePixelRatio())

    def start_flip(self, to_back: bool) -> None:
        if self.is_deleting:
            return

        if self.is_flipping and self.flip_target_back == to_back:
            return

        if not self.is_flipping and self.is_flipped == to_back:
            return

        self.reset_press_tilt()
        self.flip_target_back = to_back

        if not self.is_flipping:
            self.capture_flip_snapshots()

        self.is_flipping = True
        self.background_frame.hide()
        self.delete_frame.hide()

        target_angle       = 180.0 if to_back else 0.0
        remaining_fraction = max(0.25, abs(target_angle - self.flip_angle) / 180.0)
        duration_ms        = max(90, int(round(Constants.FLIP_DURATION_MS * remaining_fraction)))

        self.flip_angle_handle.stop()
        
        self.flip_angle_handle.play_curve(
            keyframes                  = [(0.0, float(self.flip_angle)), (1.0, target_angle)],
            duration_ms                = duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            finished                   = self.on_flip_finished
        )

        sound_speed = 0.99 if to_back else 0.9
        Player.ui_player.play_sound("Controls/MainMenu/DeletionDialog", speed = sound_speed)
        
        Haptics.ui_haptics.card_flip(
            to_back     = to_back,
            duration_ms = float(duration_ms),
            setting_key = "track_card_haptics"
        )

    def reset_flip_state(self) -> None:
        if self.is_deleting:
            return

        self.reset_press_tilt()
        self.flip_angle_handle.stop()

        self.is_flipping       = False
        self.is_flipped        = False
        self.flip_target_back  = False
        self.flip_angle        = 0.0
        self.front_snapshot    = None
        self.back_snapshot     = None
        self.flip_buffer_image = None

        self.flip_angle_handle.set_base(0.0)
        self.delete_frame.hide()
        self.background_frame.show()
        
        self.update()

    # Information Update

    def update_information(
            self,
            title:    str,
            artist:   str,
            subtitle: str
        ) -> None:

        self.original_title    = title
        self.original_subtitle = f"{artist}  {subtitle}"

        self.title_label.setText(self.original_title)
        self.artist_label.setText(self.original_subtitle)

    # Action Handlers

    def on_edit_clicked(self) -> None:
        self.edit_clicked.emit(self.project_identifier)

    def on_audio_clicked(self) -> None:
        self.audio_clicked.emit(self.project_identifier)

    def on_delete_clicked(self) -> None:
        if self.is_deleting or self.is_flipped or self.is_flipping:
            return

        self.start_flip(True)

    def on_cancel_delete_clicked(self) -> None:
        if self.is_deleting or not self.flip_target_back:
            return

        self.start_flip(False)

    def on_confirm_delete_clicked(self) -> None:
        if self.is_deleting or self.is_flipping or not self.is_flipped:
            return

        self.is_deleting = True
        self.setEnabled(False)

        self.project_deletion_requested.emit(self)

    def finalize_deletion(self) -> str | None:
        project_path = Utils.get_user_path(
            str(self.project_identifier),
            "Cassette/Songs"
        )

        try:
            if os.path.exists(project_path):
                shutil.rmtree(project_path)

        except OSError as exception:
            logger.exception(f"Failed to remove project {self.project_identifier}")
            return str(exception)

        self.project_deleted.emit()

        return None

    def on_export_clicked(self) -> None:
        composition = ProjectSaver.MinimalComposition(self.project_identifier)
        Windows.ExportDialogWindow(composition).exec()