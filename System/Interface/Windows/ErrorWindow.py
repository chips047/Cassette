from __future__ import annotations

import json
import math
import random
import platform

from PyQt6.QtCore import Qt

from PyQt6.QtGui import (
    QColor,
    QPixmap,
    QPainter,
    QMatrix4x4,
    QPaintEvent,
    QQuaternion
)

from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QApplication
)

from System.Common    import Utils
from System.Services  import Player
from System.Interface import Widgets

from System.Interface.Widgets   import ScrollArea
from System.Interface.Animation import LoomEngine

from System.Interface.Windows.Helpers import (
    sanitize_report_text,
    ReportTransmissionMixin
)

from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

# Crossfade Overlay

class CrossfadeOverlay(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.outgoing_buffer = None
        self.incoming_buffer = None
        self.incoming_widget = None
        self.progress        = 0.0

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.hide()

    def render_widget_to_buffer(
            self,
            widget: QWidget,
            buffer: QPixmap | None
        ) -> QPixmap:

        pixel_ratio      = self.devicePixelRatioF()
        width_px         = max(1, widget.width())
        height_px        = max(1, widget.height())
        target_width_px  = max(1, int(round(width_px  * pixel_ratio)))
        target_height_px = max(1, int(round(height_px * pixel_ratio)))

        if (
            buffer is None
            or buffer.width() != target_width_px
            or buffer.height() != target_height_px
            or abs(buffer.devicePixelRatio() - pixel_ratio) >= 0.001
        ):
            buffer = QPixmap(target_width_px, target_height_px)
            buffer.setDevicePixelRatio(pixel_ratio)

        buffer.fill(Qt.GlobalColor.transparent)

        painter = QPainter(buffer)
        widget.render(painter)
        painter.end()

        return buffer

    def start_transition(
            self,
            outgoing_widget: QWidget,
            incoming_widget: QWidget
        ) -> None:

        self.outgoing_buffer = self.render_widget_to_buffer(outgoing_widget, self.outgoing_buffer)
        self.incoming_widget = incoming_widget
        self.progress        = 0.0

        self.show()
        self.raise_()
        self.update()

    def set_progress(self, progress: float) -> None:
        self.progress = max(0.0, min(1.0, float(progress)))
        self.update()

    def clear_transition(self) -> None:
        self.hide()

        self.incoming_widget = None
        self.progress        = 0.0

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)

        if self.progress < 1.0:
            painter.setOpacity(1.0 - self.progress)
            painter.drawPixmap(0, 0, self.outgoing_buffer)

        if self.progress > 0.0:
            self.incoming_buffer = self.render_widget_to_buffer(self.incoming_widget, self.incoming_buffer)
            painter.setOpacity(self.progress)
            painter.drawPixmap(0, 0, self.incoming_buffer)

        painter.end()

# Error Window

class ErrorWindow(ReportTransmissionMixin, FloatingWindowGPU):
    def __init__(
            self,
            title:               str,
            description_text:    str,
            button_text:         str            = "Cool",
            allow_report:        bool           = False,
            parent:              QWidget | None = None,
            *arguments:          object,
            **keyword_arguments: object
        ) -> None:

        super().__init__(
            title,
            parent = parent,
            *arguments,
            **keyword_arguments
        )

        self.description_text      = description_text
        self.allow_report          = allow_report
        self.is_inspecting_payload = False
        self.is_flip_animating     = False
        self.page_sizes_locked     = False

        self.init_report_transmission()
        self.title_label.start_glitch()

        if not self.allow_report:
            self.setup_simple_mode(button_text)
            return

        self.setup_report_mode()
        self.setup_audio_animations()
        self.initialize_pulse_idle_state()

    # Setup

    def create_background_fade_color(self) -> QColor:
        return QColor.fromRgbF(
            self.rect_color[0],
            self.rect_color[1],
            self.rect_color[2]
        )

    def make_widget_transparent(self, widget: QWidget) -> None:
        widget.setAutoFillBackground(False)
        widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def make_scroll_area_transparent(self, scroll_area: ScrollArea.ElasticScrollArea) -> None:
        self.make_widget_transparent(scroll_area)
        self.make_widget_transparent(scroll_area.viewport())
        self.make_widget_transparent(scroll_area.canvas)

    def align_label_top(self, label: QWidget) -> None:
        horizontal_alignment = label.alignment() & Qt.AlignmentFlag.AlignHorizontal_Mask
        label.setAlignment(horizontal_alignment | Qt.AlignmentFlag.AlignTop)

    def create_container_widget(self, parent: QWidget) -> tuple[QWidget, QVBoxLayout]:
        container = QWidget(parent)
        self.make_widget_transparent(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(
            0,
            0,
            0,
            0
        )
        layout.setSpacing(12)

        return container, layout

    def create_description_scroll_area(
            self,
            parent:         QWidget,
            maximum_height: int
        ) -> ScrollArea.ElasticScrollArea:

        scroll_area = ScrollArea.ElasticScrollArea(
            parent,
            fade_color = self.create_background_fade_color()
        )
        self.make_scroll_area_transparent(scroll_area)

        clean_description      = self.description_text.strip("\r\n")
        self.description_label = Widgets.DescriptionLabel(clean_description, 600)

        self.align_label_top(self.description_label)
        self.description_label.ensurePolished()

        content_height = (
            self.description_label.heightForWidth(600)
            if self.description_label.hasHeightForWidth()
            else self.description_label.sizeHint().height()
        )

        if content_height <= 0:
            content_height = self.description_label.sizeHint().height()

        scroll_area.setMinimumWidth(620)
        scroll_area.setFixedHeight(min(maximum_height, max(28, content_height)))
        scroll_area.add_widget(self.description_label)

        return scroll_area

    def setup_simple_mode(self, button_text: str) -> None:
        self.description_scroll_area = self.create_description_scroll_area(self.content_widget, 420)

        copy_button = Widgets.ButtonWithOutline("Copy error details")
        ok_button   = Widgets.NothingButton(button_text)

        copy_button.clicked.connect(self.copy_error_details)
        ok_button.clicked.connect(self.on_ok)

        self.content_layout.addWidget(self.description_scroll_area)
        self.content_layout.addWidget(copy_button)
        self.content_layout.addWidget(ok_button)

    def setup_report_inputs(self, front_layout: QVBoxLayout) -> None:
        self.description_scroll_area = self.create_description_scroll_area(self.front_container, 220)

        self.contact_platform_selector = Widgets.SelectorWithLabel(
            "Contact platform",
            ["Telegram", "Discord"],
            default_text = "Telegram"
        )
        self.contact_platform_selector.selectionChanged.connect(self.handle_contact_platform_changed)

        self.contact_textbox = Widgets.Textbox(
            input_type  = "text",
            max_length  = 64,
            placeholder = "@username (Optional)"
        )
        self.contact_textbox.textChanged.connect(self.handle_user_action_changed)

        self.user_action_textbox = Widgets.Textbox(
            input_type  = "text",
            max_length  = 500,
            placeholder = "What were you doing when this happened?"
        )
        self.user_action_textbox.textChanged.connect(self.handle_user_action_changed)

        front_layout.addWidget(self.description_scroll_area)
        front_layout.addWidget(self.contact_platform_selector)
        front_layout.addWidget(self.contact_textbox)
        front_layout.addWidget(self.user_action_textbox)

    def setup_front_section(self) -> None:
        self.front_container, front_layout = self.create_container_widget(self.pages_host)

        self.setup_report_inputs(front_layout)

        self.inspect_data_button = Widgets.ButtonWithOutline("Inspect data to be sent")
        self.inspect_data_button.clicked.connect(self.toggle_payload_inspection)

        self.pulse_status_widget = Widgets.PulseStatusWidget(self)
        self.pulse_status_widget.setFixedHeight(40)

        self.button_row_layout = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Do not report", self.handle_cancel_clicked),
                (Widgets.ButtonWithOutline, "Copy details",  self.copy_error_details),
                (Widgets.NothingButton,     "Send report",   self.handle_send_clicked)
            ]
        )

        front_layout.addWidget(self.inspect_data_button)
        front_layout.addWidget(self.pulse_status_widget)
        front_layout.addLayout(self.button_row_layout)

        self.pages_layout.addWidget(self.front_container)

    def setup_back_section(self) -> None:
        self.back_container, back_layout = self.create_container_widget(self.pages_host)

        self.payload_scroll_area = ScrollArea.ElasticScrollArea(
            self.back_container,
            fade_color = self.create_background_fade_color()
        )
        self.make_scroll_area_transparent(self.payload_scroll_area)

        self.payload_preview_label = Widgets.DescriptionLabel("", 600)
        self.align_label_top(self.payload_preview_label)
        self.payload_scroll_area.add_widget(self.payload_preview_label)

        self.back_button_row_layout = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Copy details", self.copy_error_details),
                (Widgets.NothingButton,     "Back",         self.toggle_payload_inspection)
            ]
        )

        back_layout.addWidget(self.payload_scroll_area, 1)
        back_layout.addLayout(self.back_button_row_layout)

        self.back_container.setVisible(False)
        self.pages_layout.addWidget(self.back_container)

    def setup_report_mode(self) -> None:
        self.pages_host, self.pages_layout = self.create_container_widget(self.content_widget)
        self.pages_layout.setSpacing(0)

        self.setup_front_section()
        self.setup_back_section()

        self.crossfade_overlay = CrossfadeOverlay(self.pages_host)

        if self.animations_active:
            self.crossfade_progress_property = LoomEngine.ui_engine.bind(
                owner      = self,
                name       = "crossfade_progress",
                base_value = 0.0,
                mix_mode   = LoomEngine.MixMode.REPLACE,
                on_change  = self.on_crossfade_progress_changed
            )

        self.content_layout.addWidget(self.pages_host)
        self.refresh_payload_preview()

    # Payload Inspector

    def read_application_version(self) -> str:
        path = Utils.get_resource_path("version")

        with open(path, "r", encoding = "utf-8") as version_file:
            return version_file.read().strip()

    def read_textbox_text(self, textbox: Widgets.Textbox) -> str:
        raw_value = textbox.text()
        return str(raw_value).strip() if raw_value else ""

    def resolve_contact_text(self) -> str:
        contact_text = self.read_textbox_text(self.contact_textbox)

        if not contact_text:
            return "Anonymous"

        contact_platform = self.contact_platform_selector.current_text()

        return f"{contact_platform}: {contact_text}"

    def build_payload_dictionary(self) -> dict:
        user_text        = self.read_textbox_text(self.user_action_textbox)
        resolved_contact = self.resolve_contact_text()
        version_string   = self.read_application_version()
        system_platform  = f"{platform.system()} {platform.release()} ({platform.machine()}). Cassette Version: {version_string}"
        sanitized_error  = sanitize_report_text(self.description_text.strip("\r\n"))
        sanitized_action = sanitize_report_text(user_text)

        payload_text = (
            "An error encountered!\n\n"
            f"*System Info:* `{system_platform}`\n"
            f"*From:* {resolved_contact}\n\n"
            f"*Error:* ```\n{sanitized_error}```\n\n"
            f"*What user did before the problem:* ```\n{sanitized_action or 'No reproduction steps provided'}```"
        )

        return {
            "text": payload_text
        }

    def serialize_payload(self) -> str:
        return json.dumps(
            self.build_payload_dictionary(),
            indent       = 2,
            ensure_ascii = False
        )

    def refresh_payload_preview(self) -> None:
        self.payload_preview_label.setText(self.serialize_payload())

        if not self.payload_scroll_area.isVisible():
            return

        self.payload_scroll_area.update_canvas_geometry()
        self.payload_scroll_area.update_fade_visibility()

    def reset_payload_scroll_position(self) -> None:
        self.payload_scroll_area.stop_scroll_animation()
        self.payload_scroll_area.raw_scroll_position = 0.0
        self.payload_scroll_area.velocity_speed      = 0.0
        self.payload_scroll_area.apply_content_position()

    def handle_user_action_changed(self) -> None:
        if not self.is_inspecting_payload:
            return

        self.refresh_payload_preview()

    def handle_contact_platform_changed(
            self,
            index:         int,
            platform_name: str,
            data:          object
        ) -> None:

        self.handle_user_action_changed()

    def on_crossfade_progress_changed(self, value: float) -> None:
        self.crossfade_overlay.set_progress(value)

    def lock_page_sizes(self) -> None:
        if self.page_sizes_locked:
            return

        host_size = self.pages_host.size()

        if host_size.width() <= 0 or host_size.height() <= 0:
            return

        self.pages_host.setFixedSize(host_size)
        self.front_container.setFixedSize(host_size)
        self.back_container.setFixedSize(host_size)
        self.page_sizes_locked = True

    def prepare_scroll_area_for_capture(self) -> None:
        self.payload_scroll_area.update_canvas_geometry()
        self.payload_scroll_area.update_fade_geometry()
        self.payload_scroll_area.update_fade_visibility()
        self.reset_payload_scroll_position()

    def activate_page_widget(
            self,
            widget:       QWidget,
            show_payload: bool,
            offset_x:     int = 0
        ) -> None:

        widget.setGeometry(offset_x, 0, self.pages_host.width(), self.pages_host.height())
        widget.setVisible(True)
        widget.layout().activate()

        if show_payload:
            self.refresh_payload_preview()
            self.prepare_scroll_area_for_capture()

    def apply_inspection_page(self, show_payload: bool) -> None:
        self.lock_page_sizes()
        self.is_inspecting_payload = show_payload

        outgoing_widget = self.front_container if show_payload else self.back_container
        incoming_widget = self.back_container  if show_payload else self.front_container

        outgoing_widget.setVisible(False)
        self.activate_page_widget(incoming_widget, show_payload)

    def start_inspection_flip(self, show_payload: bool) -> None:
        self.lock_page_sizes()
        self.is_flip_animating     = True
        self.is_inspecting_payload = show_payload

        outgoing_widget = self.front_container if show_payload else self.back_container
        incoming_widget = self.back_container  if show_payload else self.front_container

        self.crossfade_overlay.setGeometry(0, 0, self.pages_host.width(), self.pages_host.height())
        self.crossfade_overlay.start_transition(outgoing_widget, incoming_widget)

        self.pages_layout.setEnabled(False)
        outgoing_widget.setVisible(False)

        self.activate_page_widget(
            incoming_widget,
            show_payload,
            offset_x = self.pages_host.width() + 100
        )

        flip_duration_ms = 600
        target_angle     = 180.0 if show_payload else -180.0

        self.rotation_y_property.set_base(0.0)
        self.rotation_y_property.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, target_angle)],
            duration_ms                = flip_duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            finished                   = self.complete_inspection_flip
        )

        self.crossfade_progress_property.set_base(0.0)
        self.crossfade_progress_property.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = flip_duration_ms,
            easing_function            = LoomEngine.Easing.ease_in_out_cubic,
            multiply_duration_by_speed = False,
            snap_to_start              = True
        )

    def complete_inspection_flip(self) -> None:
        self.is_flip_animating = False

        if self.is_closing or not self.animations_active:
            return

        self.rotation_y_property.set_base(0.0)
        self.crossfade_progress_property.set_base(0.0)

        self.crossfade_overlay.clear_transition()

        active_widget = self.back_container if self.is_inspecting_payload else self.front_container
        active_widget.move(0, 0)
        self.pages_layout.setEnabled(True)
        self.pages_layout.activate()

        if self.is_inspecting_payload:
            self.payload_scroll_area.update_canvas_geometry()
            self.payload_scroll_area.update_fade_visibility()

    def toggle_payload_inspection(self) -> None:
        if self.is_flip_animating:
            return

        will_show_payload = not self.is_inspecting_payload

        if not self.animations_active or not self.animations_enabled:
            self.apply_inspection_page(will_show_payload)
            return

        self.start_inspection_flip(will_show_payload)

    # Render

    # man i kuinda need to annihilate this function
    def calculate_matrix(
            self,
            content_width:  float | None = None,
            content_height: float | None = None
        ) -> QMatrix4x4:

        if not self.is_flip_animating or not self.animations_active:
            return super().calculate_matrix(content_width, content_height)

        content_width  = content_width  or self.content_widget.width()
        content_height = content_height or self.content_widget.height()

        mvp           = QMatrix4x4()
        field_of_view = 45.0
        z_distance    = 3.0
        aspect_ratio  = self.width() / self.height()

        mvp.perspective(
            field_of_view,
            aspect_ratio,
            0.1,
            100.0
        )

        mvp.translate(0.0, 0.0, -z_distance)

        visible_height_at_z = 2.0 * math.tan(math.radians(field_of_view / 2.0)) * z_distance
        pixel_unit          = visible_height_at_z / self.height()

        tilt_rotation = QQuaternion.fromEulerAngles(
            self.current_tilt_x,
            self.current_tilt_y,
            0.0
        )

        flip_rotation = QQuaternion.fromEulerAngles(
            self.rotation_x_property.value,
            self.rotation_y_property.value,
            self.rotation_z_property.value
        )

        mvp.rotate(tilt_rotation * flip_rotation)
        mvp.translate(self.x_offset_property.value, self.y_offset_property.value, self.z_offset_property.value)
        mvp.scale(self.scale_property.value)
        mvp.scale((content_width * pixel_unit) / 2.0, (content_height * pixel_unit) / 2.0)

        return mvp

    # User Actions

    def copy_error_details(self) -> None:
        clipboard = QApplication.clipboard()

        if not self.allow_report:
            clipboard.setText(self.description_label.text())
            return

        clipboard.setText(self.serialize_payload())

    def handle_send_clicked(self) -> None:
        if not self.user_action_textbox.text():
            self.user_action_textbox.start_glitch()
            return

        if self.request_in_progress:
            return

        self.begin_transmission_state()
        self.start_report_worker(self.build_payload_dictionary())

    # Window Lifecycle

    def open_window(self) -> None:
        if random.random() <= 0.995 or not self.animations_active:
            super().open_window()
            return

        self.adjustSize()
        self.center_window()

        self.is_ready = True

        Player.ui_player.play_sound(".vault/NOK/Death")

        self.title_label.start_glitch(4000)

        self.scale_property.play_curve(
            keyframes       = [(0.0, 1.5), (1.0, 1.0)],
            duration_ms     = 12000,
            easing_function = LoomEngine.Easing.ease_out_quart
        )

        self.opacity_content_property.set_base(1.0)

        self.opacity_background_property.play_curve(
            keyframes       = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms     = 3000,
            easing_function = LoomEngine.Easing.linear
        )