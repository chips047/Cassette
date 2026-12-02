from __future__ import annotations

import os
import math
import numpy
import mimetypes

from loguru import logger

from PyQt6.QtGui import (
    QIcon,
    QImage,
    QDropEvent,
    QShowEvent,
    QGuiApplication
)

from PyQt6.QtCore import (
    Qt,
    QSize,
    QEvent,
    QTimer,
    QObject
)

from PyQt6.QtWidgets import (
    QWidget,
    QLayout,
    QFileDialog,
    QHBoxLayout,
    QApplication
)

from System.Services import (
    Player,
    MediaConverter
)

from System.Interface import Widgets

from System.Interface.Windows import FloatingWindowGPU

from System.Interface.Windows.Helpers import (
    make_time_textbox,
    FloatingWindowDropMixin
)

# Segment Editor Keybind Mixin

class SegmentEditorKeybindMixin:
    def init_keybind_system(self) -> None:
        self.keybind_handlers         = {}
        self.keybind_filter_installed = False

    def register_button_keybind(
            self,
            button:       Widgets.BaseButton,
            keybind_text: str,
            key_codes:    tuple[int, ...] = (),
            callback:     object | None   = None
        ) -> None:

        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.set_keybind(keybind_text)

        button.hovered.connect(
            lambda: Widgets.KeybindPopup.instance().handle_hover(target_widget=button)
        )
        button.hovered_long.connect(
            lambda: Widgets.KeybindPopup.instance().handle_long_hover(target_widget=button)
        )

        if callback is None:
            return

        for key_code in key_codes:
            self.keybind_handlers[key_code] = callback

    def install_keybind_filters(self) -> None:
        if self.keybind_filter_installed:
            return

        self.keybind_filter_installed = True
        self.installEventFilter(self)

        for child_widget in self.findChildren(QWidget):
            child_widget.installEventFilter(self)

    def is_text_input_focused(self) -> bool:
        return isinstance(QApplication.focusWidget(), Widgets.Textbox)

    def handle_editor_key_event(self, event: QEvent) -> bool:
        if event.type() != QEvent.Type.KeyPress or event.isAutoRepeat():
            return False

        key_code = event.key()

        if key_code in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.on_ok()
            return True

        if key_code == Qt.Key.Key_Escape:
            self.on_cancel()
            return True

        if self.is_text_input_focused():
            return False

        handler = self.keybind_handlers.get(key_code)

        if handler is None:
            return False

        handler()

        return True

    def register_common_segment_keybinds(
            self,
            segment_bar:   object,
            upper_buttons: Widgets.ButtonRow,
            lower_buttons: Widgets.ButtonRow
        ) -> None:

        bindings = [
            (upper_buttons.get_button("Enable all"),  "E",     (Qt.Key.Key_E,), segment_bar.enable_all),
            (upper_buttons.get_button("Disable all"), "D",     (Qt.Key.Key_D,), segment_bar.disable_all),
            (upper_buttons.get_button("Zebra"),       "Z",     (Qt.Key.Key_Z,), segment_bar.zebra),
            (upper_buttons.get_button("Invert"),      "I",     (Qt.Key.Key_I,), segment_bar.invert),
            (lower_buttons.get_button("Nah"),         "Esc",   (),              None),
            (lower_buttons.get_button("Apply"),       "Enter", (),              None)
        ]

        for button, key_label, key_codes, callback in bindings:
            if button is not None:
                self.register_button_keybind(button, key_label, key_codes, callback)

    def hide_keybind_popup(self) -> None:
        popup = Widgets.KeybindPopup.instance()
    
        if popup.parent() is self:
            popup.release_from_host()

# Segment Editor

class SegmentEditor(SegmentEditorKeybindMixin, FloatingWindowGPU):
    def __init__(
            self,
            title:          str,
            segment_number: int         | None = None,
            defaults:       list[int]   | None = None,
            default_levels: list[float] | None = None,
            parent:         QWidget     | None = None
        ) -> None:

        super().__init__(title, parent = parent)

        self.init_keybind_system()

        self.segmented_bar = Widgets.SegmentedBar(segment_number, defaults, default_levels)
        self.segmented_bar.setMinimumWidth(420)

        self.brush_slider = Widgets.SliderWithLabel("Segment brightness (%)", 5, 100, 100)
        self.brush_slider.valueChanged.connect(self.on_brush_brightness_changed)

        upper_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Enable all",  self.segmented_bar.enable_all),
                (Widgets.ButtonWithOutline, "Disable all", self.segmented_bar.disable_all),
                (Widgets.ButtonWithOutline, "Zebra",       self.segmented_bar.zebra),
                (Widgets.ButtonWithOutline, "Invert",      self.segmented_bar.invert)
            ],
            button_width = 96
        )

        lower_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Nah",   self.on_cancel),
                (Widgets.NothingButton,     "Apply", self.on_ok, False)
            ]
        )
        self.apply_button = lower_button_row.get_button("Apply")

        if self.apply_button is None:
            raise RuntimeError("Segment editor Apply button was not created")

        self.content_layout.addWidget(self.segmented_bar)
        self.content_layout.addWidget(self.brush_slider)
        self.content_layout.addLayout(upper_button_row)
        self.content_layout.addLayout(lower_button_row)

        self.register_common_segment_keybinds(self.segmented_bar, upper_button_row, lower_button_row)

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.install_keybind_filters()

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if self.handle_editor_key_event(event):
            return True

        return super().eventFilter(watched, event)

    # Actions

    def on_brush_brightness_changed(self, value: int) -> None:
        self.segmented_bar.set_brush_level(value / 100.0)

    def on_ok(self) -> None:
        if not any(self.segmented_bar.active):
            self.apply_button.start_glitch()
            self.play_disturb_animation()
            return

        self.hide_keybind_popup()
        super().on_ok()

    def on_cancel(self) -> None:
        self.hide_keybind_popup()
        super().on_cancel()

    def segments(self) -> list[float]:
        return self.segmented_bar.levels

# Matrix Segment Editor

class MatrixSegmentEditor(SegmentEditorKeybindMixin, FloatingWindowDropMixin, FloatingWindowGPU):
    image_extensions: tuple[str, ...] = (
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".bmp",
        ".gif"
    )

    def __init__(
            self,
            title:          str,
            device:         object,
            defaults:       list[int]   | None = None,
            default_levels: list[float] | None = None,
            parent:         QWidget     | None = None,
            composition:    object      | None = None,
            video_data:     dict        | None = None
        ) -> None:

        self.init_drop_feedback()

        super().__init__(
            title,
            parent                     = parent,
            max_tilt_angle             = 12,
            enable_audioplayer_effects = False
        )

        self.init_keybind_system()

        self.device                         = device
        self.composition                    = composition
        self.image_luminances               = None
        self.video_data                     = video_data
        self.video_worker                   = None
        self.video_asset_path               = None
        self.newly_created_video_asset_path = None
        self.video_output_transferred       = False

        self.preview_is_playing             = False
        self.preview_frame_index            = 0
        self.decoded_video_frames           = None
        self.preview_timer                  = QTimer(self)
        self.preview_timer.timeout.connect(self.advance_preview_frame)

        self.setAcceptDrops(True)
        self.setup_ui(defaults, default_levels)

        if video_data:
            self.configure_video_data(video_data)

        self.update_matrix_size()
        self.adjustSize()

    # Sizing

    def layout_item_height(self, item_layout: QLayout) -> int:
        max_height = 0

        for index in range(item_layout.count()):
            child = item_layout.itemAt(index)

            if child is None:
                continue

            if child.widget() is not None and not child.widget().isHidden():
                max_height = max(max_height, child.widget().sizeHint().height())

            elif child.layout() is not None:
                max_height = max(max_height, self.layout_item_height(child.layout()))

        return max_height

    def calculate_controls_height(self) -> int:
        margins       = self.content_layout.contentsMargins()
        spacing       = self.content_layout.spacing()
        total_height  = margins.top() + margins.bottom()
        visible_items = 0

        for index in range(self.content_layout.count()):
            item = self.content_layout.itemAt(index)

            if item is None or item.layout() is self.matrix_wrapper:
                continue

            widget = item.widget()

            if widget is not None:
                if widget.isHidden():
                    continue

                total_height  += widget.sizeHint().height()
                visible_items += 1
                continue

            child_layout = item.layout()

            if child_layout is not None:
                row_height = self.layout_item_height(child_layout)

                if row_height > 0:
                    total_height  += row_height
                    visible_items += 1

        total_height += spacing * visible_items

        return total_height

    def calculate_optimal_matrix_size(self) -> int:
        screen           = self.screen() or QGuiApplication.primaryScreen()
        available_rect   = screen.availableGeometry() if screen else None
        screen_height_px = available_rect.height() if available_rect else 900
        screen_width_px  = available_rect.width()  if available_rect else 1440

        controls_height_px = self.calculate_controls_height()
        margins            = self.content_layout.contentsMargins()

        available_height = screen_height_px - controls_height_px - 92
        available_width  = screen_width_px - margins.left() - margins.right() - 120

        return max(200, min(available_height, available_width))

    def update_matrix_size(self) -> None:
        self.matrix_bar.set_preview_size(self.calculate_optimal_matrix_size())

    # Setup

    def setup_ui(
            self,
            defaults:       list[int]   | None,
            default_levels: list[float] | None
        ) -> None:

        self.matrix_bar = Widgets.MatrixSegmentBar(
            device          = self.device,
            defaults        = defaults,
            default_levels  = default_levels,
            preview_size_px = 320
        )

        self.matrix_wrapper = QHBoxLayout()
        self.matrix_wrapper.setContentsMargins(0, 0, 0, 0)
        self.matrix_wrapper.addStretch()
        self.matrix_wrapper.addWidget(self.matrix_bar)
        self.matrix_wrapper.addStretch()

        self.brush_slider = Widgets.SliderWithLabel("Pixel brightness (%)", 5, 100, 100)
        self.brush_slider.valueChanged.connect(self.on_brush_brightness_changed)

        self.bw_balance_slider = Widgets.SliderWithLabel(
            "B/W Balance",
            0,
            100,
            50
        )
        self.bw_balance_slider.setVisible(False)
        self.bw_balance_slider.valueChanged.connect(self.on_bw_balance_changed)

        self.media_button = Widgets.ButtonWithOutline("Add Media")
        self.media_button.clicked.connect(self.ask_for_media)
        self.media_button.setEnabled(self.composition is not None)

        self.remove_video_button = Widgets.ButtonWithOutline("Remove Video")
        self.remove_video_button.clicked.connect(self.remove_video)
        self.remove_video_button.setVisible(False)

        media_buttons_layout = QHBoxLayout()
        media_buttons_layout.setContentsMargins(0, 0, 0, 0)
        media_buttons_layout.setSpacing(10)
        media_buttons_layout.addWidget(self.media_button)
        media_buttons_layout.addWidget(self.remove_video_button)

        self.video_info_label = Widgets.DescriptionLabel(
            "`Video Subclip:` Defines which portion to use. Loops on timeline if glyph is stretched.",
            460
        )
        self.video_info_label.setVisible(False)

        self.video_contrast_slider = Widgets.SliderWithLabel("Video contrast (%)", 0, 100, 50)
        self.video_contrast_slider.setVisible(False)
        self.video_contrast_slider.valueChanged.connect(self.on_contrast_changed)

        self.start_time_textbox = make_time_textbox()
        self.end_time_textbox   = make_time_textbox()
        self.start_time_textbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.end_time_textbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.start_time_textbox.safeTextChanged.connect(self.on_video_trim_changed)
        self.end_time_textbox.safeTextChanged.connect(self.on_video_trim_changed)

        self.play_icon  = QIcon("System/Assets/Icons/Audio/Play.png")
        self.pause_icon = QIcon("System/Assets/Icons/Audio/Pause.png")

        self.play_button = Widgets.BaseButton(icon = self.play_icon, enable_glitch_effect = False)
        self.play_button.setStyleSheet("background-color: transparent; border: none;")
        self.play_button.setIconSize(QSize(36, 36))
        self.play_button.setFixedSize(36, 36)
        self.play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_button.clicked.connect(self.toggle_video_preview)

        self.playback_row_widget = QWidget()
        playback_row_layout      = QHBoxLayout(self.playback_row_widget)
        playback_row_layout.setContentsMargins(0, 0, 0, 0)
        playback_row_layout.setSpacing(12)
        playback_row_layout.addWidget(self.start_time_textbox, 0, Qt.AlignmentFlag.AlignVCenter)
        playback_row_layout.addStretch()
        playback_row_layout.addWidget(self.play_button,        0, Qt.AlignmentFlag.AlignVCenter)
        playback_row_layout.addStretch()
        playback_row_layout.addWidget(self.end_time_textbox,   0, Qt.AlignmentFlag.AlignVCenter)
        self.playback_row_widget.setVisible(False)

        upper_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Enable all",  self.matrix_bar.enable_all),
                (Widgets.ButtonWithOutline, "Disable all", self.matrix_bar.disable_all),
                (Widgets.ButtonWithOutline, "Zebra",       self.matrix_bar.zebra),
                (Widgets.ButtonWithOutline, "Invert",      self.matrix_bar.invert)
            ],
            button_width = 110
        )

        self.segment_buttons_widget = QWidget()
        segment_buttons_layout      = QHBoxLayout(self.segment_buttons_widget)
        segment_buttons_layout.setContentsMargins(0, 0, 0, 0)
        segment_buttons_layout.addLayout(upper_button_row)

        lower_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Nah",   self.on_cancel),
                (Widgets.NothingButton,     "Apply", self.on_ok, False)
            ]
        )
        self.apply_button = lower_button_row.get_button("Apply")

        if self.apply_button is None:
            raise RuntimeError("Matrix segment editor Apply button was not created")

        self.content_layout.addLayout(self.matrix_wrapper)
        self.content_layout.addWidget(self.brush_slider)
        self.content_layout.addWidget(self.bw_balance_slider)
        self.content_layout.addWidget(self.segment_buttons_widget)
        self.content_layout.addLayout(media_buttons_layout)
        self.content_layout.addWidget(self.video_info_label)
        self.content_layout.addWidget(self.video_contrast_slider)
        self.content_layout.addWidget(self.playback_row_widget)
        self.content_layout.addLayout(lower_button_row)

        self.register_common_segment_keybinds(self.matrix_bar, upper_button_row, lower_button_row)
        self.register_button_keybind(self.media_button,        "M",     (Qt.Key.Key_M,),     self.trigger_media_shortcut)
        self.register_button_keybind(self.remove_video_button, "R",     (Qt.Key.Key_R,),     self.trigger_remove_video_shortcut)
        self.register_button_keybind(self.play_button,         "Space", (Qt.Key.Key_Space,), self.trigger_play_shortcut)

    # Shortcut Helpers

    def trigger_media_shortcut(self) -> None:
        if self.media_button.isEnabled():
            self.ask_for_media()

    def trigger_remove_video_shortcut(self) -> None:
        if self.video_data:
            self.remove_video()

    def trigger_play_shortcut(self) -> None:
        if self.video_data:
            self.toggle_video_preview()

    def handle_editor_key_event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
            key_code = event.key()

            if not self.is_text_input_focused() and self.video_data and key_code in (
                Qt.Key.Key_E,
                Qt.Key.Key_D,
                Qt.Key.Key_Z,
                Qt.Key.Key_I
            ):
                return False

        return super().handle_editor_key_event(event)

    # Media Actions

    def set_video_mode_ui(self, has_video: bool) -> None:
        self.matrix_bar.setEnabled(not has_video)
        self.brush_slider.setVisible(not has_video)
        self.segment_buttons_widget.setVisible(not has_video)

        self.remove_video_button.setVisible(has_video)
        self.video_info_label.setVisible(has_video)
        self.video_contrast_slider.setVisible(has_video)
        self.playback_row_widget.setVisible(has_video)
        self.media_button.setText("Change Media" if has_video else "Add Media")

        if has_video:
            self.bw_balance_slider.setVisible(False)

        self.update_matrix_size()

    def on_brush_brightness_changed(self, value: int) -> None:
        self.matrix_bar.set_brush_level(value / 100.0)

    def on_contrast_changed(self, value: int) -> None:
        if self.video_data:
            self.video_data["contrast"] = value

        if not self.preview_is_playing:
            start_sec = self.start_time_textbox.text()
            start_ms  = int(start_sec * 1000.0) if start_sec is not None else 0
            self.display_video_frame_at_ms(start_ms)

    def on_video_trim_changed(self, *arguments: object) -> None:
        if not self.video_data:
            return

        start_raw = self.start_time_textbox.raw_text().strip()
        end_raw   = self.end_time_textbox.raw_text().strip()

        if not start_raw or not end_raw:
            return

        start_sec = self.start_time_textbox.text()
        end_sec   = self.end_time_textbox.text()

        if start_sec is None or end_sec is None:
            return

        start_ms = int(round(start_sec * 1000.0))
        end_ms   = int(round(end_sec * 1000.0))

        if end_ms <= start_ms:
            return

        self.video_data["start_ms"] = start_ms
        self.video_data["end_ms"]   = end_ms

        if not self.preview_is_playing:
            self.display_video_frame_at_ms(start_ms)

    def ask_for_media(self) -> None:
        dialog = QFileDialog(
            self,
            "Open Media",
            "",
            "Media Files (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.mp4 *.mkv *.mov *.avi *.webm *.m4v);;All Files (*)"
        )
        dialog.setOptions(QFileDialog.Option.ReadOnly)

        if dialog.exec() != QFileDialog.DialogCode.Accepted:
            return

        selected_files = dialog.selectedFiles()

        if not selected_files:
            return

        file_path = selected_files[0]

        if MediaConverter.is_video_file(file_path):
            self.start_video_conversion(file_path)

        else:
            image = QImage(file_path)

            if image.isNull():
                Player.ui_player.play_sound("Alerts/Errors/MegaCritical")
                self.play_disturb_animation()
                return

            self.apply_image(image)

    def start_video_conversion(self, video_path: str) -> None:
        if not self.composition or not MediaConverter.is_video_file(video_path):
            return

        if self.video_worker:
            if self.video_worker.isRunning():
                return

            self.video_worker.deleteLater()
            self.video_worker = None

        if self.newly_created_video_asset_path and os.path.exists(self.newly_created_video_asset_path):
            os.remove(self.newly_created_video_asset_path)

        self.stop_video_preview()

        new_asset_path                      = self.composition.new_video_asset_path()
        self.newly_created_video_asset_path = new_asset_path
        self.video_asset_path               = new_asset_path
        self.video_output_transferred       = False

        self.video_worker = MediaConverter.VideoAssetConversionWorker(
            video_path,
            self.device,
            new_asset_path
        )

        self.video_worker.setParent(self)
        self.video_worker.asset_ready.connect(self.on_video_conversion_ready)
        self.video_worker.failed.connect(self.on_video_conversion_failed)
        self.media_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.media_button.setText("Converting...")
        self.video_worker.start()

    def on_video_conversion_ready(self, video_data: dict) -> None:
        self.configure_video_data(video_data)
        self.media_button.setEnabled(True)
        self.apply_button.setEnabled(True)
        self.media_button.setText("Change Media")

    def on_video_conversion_failed(self, error_message: str) -> None:
        self.media_button.setEnabled(True)
        self.apply_button.setEnabled(True)
        self.media_button.setText("Add Media")
        Player.ui_player.play_sound("Alerts/Errors/MegaCritical")

    def configure_video_data(self, video_data: dict) -> None:
        self.video_data = video_data

        if self.video_asset_path is None and self.composition is not None:
            self.video_asset_path = self.composition.resolve_video_asset_path({"video": video_data})

        if self.video_asset_path and not os.path.isfile(self.video_asset_path):
            logger.warning(f"Video frames asset file does not exist on disk: {self.video_asset_path}")

        self.decoded_video_frames = MediaConverter.decode_video_frames(
            frames_blob = str(video_data.get("frames_blob", "")),
            frame_count = int(video_data.get("frame_count", 0)),
            led_count   = int(video_data.get("led_count", 0)),
            frames_path = self.video_asset_path
        )

        if self.decoded_video_frames is None or self.decoded_video_frames.size == 0:
            logger.error("Failed to decode video frames; asset is empty or missing.")
            self.video_data = None
            self.media_button.setText("Add Media")
            return

        duration_ms  = max(1, int(video_data.get("duration_ms", video_data.get("end_ms", 1000))))
        start_ms     = max(0, min(duration_ms - 1, int(video_data.get("start_ms", 0))))
        end_ms       = max(start_ms + 1, min(duration_ms, int(video_data.get("end_ms", duration_ms))))
        duration_sec = max(1, int(math.ceil(duration_ms / 1000.0)))
        start_sec    = int(round(start_ms / 1000.0))
        end_sec      = int(round(end_ms / 1000.0))

        self.start_time_textbox.min_number = 0
        self.start_time_textbox.max_number = duration_sec

        self.end_time_textbox.min_number   = 0
        self.end_time_textbox.max_number   = duration_sec

        self.video_contrast_slider.setValue(int(video_data.get("contrast", 50)), animated = False)

        self.start_time_textbox.blockSignals(True)
        self.end_time_textbox.blockSignals(True)
        self.start_time_textbox.setText(start_sec)
        self.end_time_textbox.setText(end_sec)
        self.start_time_textbox.blockSignals(False)
        self.end_time_textbox.blockSignals(False)

        self.set_video_mode_ui(True)
        self.display_video_frame_at_ms(start_ms)

        QTimer.singleShot(0, self.adjustSize)

    def display_video_frame_at_ms(self, time_ms: int) -> None:
        if self.decoded_video_frames is None or self.decoded_video_frames.size == 0:
            return

        fps               = max(0.1, float(self.video_data.get("fps", MediaConverter.DEFAULT_VIDEO_FPS)))
        frame_duration_ms = 1000.0 / fps
        total_frames      = self.decoded_video_frames.shape[0]
        frame_index       = max(0, min(total_frames - 1, int(time_ms / frame_duration_ms)))

        frame_uint8 = self.decoded_video_frames[frame_index]
        levels      = MediaConverter.evaluate_video_frame_levels(frame_uint8, self.video_contrast_slider.value())

        self.matrix_bar.set_active_mask(levels)

    def selected_video_data(self) -> tuple[dict, dict] | None:
        if not self.video_data:
            return None

        start_sec = self.start_time_textbox.text()
        end_sec   = self.end_time_textbox.text()

        if start_sec is None or end_sec is None or end_sec <= start_sec:
            return None

        start_ms = int(round(start_sec * 1000.0))
        end_ms   = int(round(end_sec * 1000.0))

        video_data = {
            **self.video_data,
            "contrast": self.video_contrast_slider.value(),
            "start_ms": start_ms,
            "end_ms":   end_ms
        }
        self.video_output_transferred = True

        return video_data, {
            "contrast": self.video_contrast_slider.value(),
            "start_ms": start_ms,
            "end_ms":   end_ms
        }

    def discard_video_asset(self) -> None:
        if self.newly_created_video_asset_path and not self.video_output_transferred and os.path.exists(self.newly_created_video_asset_path):
            os.remove(self.newly_created_video_asset_path)
            self.newly_created_video_asset_path = None

    # Video Preview

    def toggle_video_preview(self) -> None:
        if self.preview_is_playing:
            self.stop_video_preview()
            return

        self.start_video_preview()

    def start_video_preview(self) -> None:
        if self.decoded_video_frames is None or self.decoded_video_frames.size == 0:
            return

        self.preview_is_playing = True
        self.play_button.setIcon(self.pause_icon)

        fps               = max(0.1, float(self.video_data.get("fps", MediaConverter.DEFAULT_VIDEO_FPS)))
        interval_ms       = int(round(1000.0 / fps))
        start_sec         = self.start_time_textbox.text() or 0
        start_ms          = int(start_sec * 1000.0)
        frame_duration_ms = 1000.0 / fps
        total_frames      = self.decoded_video_frames.shape[0]

        self.preview_frame_index = max(0, min(total_frames - 1, int(start_ms / frame_duration_ms)))
        self.preview_timer.start(interval_ms)

    def stop_video_preview(self) -> None:
        if not self.preview_is_playing:
            return

        self.preview_is_playing = False
        self.preview_timer.stop()
        self.play_button.setIcon(self.play_icon)

    def advance_preview_frame(self) -> None:
        if self.decoded_video_frames is None or self.decoded_video_frames.size == 0:
            self.stop_video_preview()
            return

        fps               = max(0.1, float(self.video_data.get("fps", MediaConverter.DEFAULT_VIDEO_FPS)))
        end_sec           = self.end_time_textbox.text() or 1
        end_ms            = int(end_sec * 1000.0)
        frame_duration_ms = 1000.0 / fps
        max_frame_index   = min(self.decoded_video_frames.shape[0] - 1, int(math.ceil(end_ms / frame_duration_ms)))

        if self.preview_frame_index > max_frame_index:
            start_sec                = self.start_time_textbox.text() or 0
            self.preview_frame_index = max(0, int((start_sec * 1000.0) / frame_duration_ms))

        frame_uint8 = self.decoded_video_frames[self.preview_frame_index]
        levels      = MediaConverter.evaluate_video_frame_levels(frame_uint8, self.video_contrast_slider.value())

        self.matrix_bar.set_active_mask(levels)

        self.preview_frame_index += 1

        if self.preview_frame_index > max_frame_index:
            start_sec                = self.start_time_textbox.text() or 0
            self.preview_frame_index = max(0, int((start_sec * 1000.0) / frame_duration_ms))

    # Image Apply

    def apply_image(self, image: QImage) -> None:
        self.stop_video_preview()
        self.discard_video_asset()

        self.video_asset_path               = None
        self.newly_created_video_asset_path = None
        self.video_output_transferred       = False
        self.video_data                     = None
        self.decoded_video_frames           = None

        self.set_video_mode_ui(False)

        square_side = min(image.width(), image.height())

        if square_side <= 0:
            return

        crop_x       = (image.width() - square_side) // 2
        crop_y       = (image.height() - square_side) // 2
        square_image = image.copy(crop_x, crop_y, square_side, square_side)

        matrix_side  = len(self.device.matrix_rows) if self.device.matrix_rows else 25
        sample_side  = matrix_side * 4
        scaled_image = square_image.scaled(
            sample_side,
            sample_side,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        ).convertToFormat(QImage.Format.Format_RGBA8888)

        pointer = scaled_image.constBits()
        pointer.setsize(scaled_image.sizeInBytes())
        raw_array = numpy.frombuffer(bytes(pointer), dtype = numpy.uint8).reshape((sample_side, sample_side, 4)).astype(numpy.float32)

        alpha_channel  = raw_array[:, :, 3] / 255.0
        luminance_grid = (
            0.299 * raw_array[:, :, 0] +
            0.587 * raw_array[:, :, 1] +
            0.114 * raw_array[:, :, 2]
        ) * alpha_channel

        sampled_values = []
        radius_px      = max(1, sample_side // (matrix_side * 2))

        for normalized_x, normalized_y in self.device.matrix_led_coordinates:
            center_x = int(round(((normalized_x + 1.0) * 0.5) * (sample_side - 1)))
            center_y = int(round(((normalized_y + 1.0) * 0.5) * (sample_side - 1)))

            min_x = max(0, center_x - radius_px)
            max_x = min(sample_side, center_x + radius_px + 1)
            min_y = max(0, center_y - radius_px)
            max_y = min(sample_side, center_y + radius_px + 1)

            patch_mean = float(numpy.mean(luminance_grid[min_y:max_y, min_x:max_x]))
            sampled_values.append(patch_mean)

        sampled_array = numpy.array(sampled_values, dtype = numpy.float32)
        min_luminance = float(numpy.min(sampled_array))
        max_luminance = float(numpy.max(sampled_array))

        if (max_luminance - min_luminance) > 1e-3:
            normalized_array = (sampled_array - min_luminance) / (max_luminance - min_luminance)

        else:
            normalized_array = sampled_array / 255.0

        self.image_luminances = normalized_array
        auto_balance_percent  = self.compute_otsu_balance_percent(normalized_array)

        if not self.bw_balance_slider.isVisible():
            self.bw_balance_slider.setVisible(True)
            self.update_matrix_size()
            QTimer.singleShot(0, self.adjustSize)

        self.bw_balance_slider.setValue(auto_balance_percent, animated = False)

    @staticmethod
    def compute_otsu_balance_percent(normalized_values: numpy.ndarray) -> int:
        if normalized_values.size == 0:
            return 50

        histogram, _ = numpy.histogram(normalized_values, bins = 100, range = (0.0, 1.0))
        total_pixels = float(normalized_values.size)
        bin_centers  = numpy.arange(100, dtype = numpy.float32)
        total_sum    = float(numpy.sum(bin_centers * histogram))

        background_weight = 0.0
        background_sum    = 0.0
        best_variance     = -1.0
        best_threshold    = 50

        for bin_index in range(100):
            background_weight += float(histogram[bin_index])

            if background_weight <= 0.0:
                continue

            foreground_weight = total_pixels - background_weight

            if foreground_weight <= 0.0:
                break

            background_sum += float(bin_index * histogram[bin_index])

            background_mean = background_sum / background_weight
            foreground_mean = (total_sum - background_sum) / foreground_weight

            variance = background_weight * foreground_weight * ((background_mean - foreground_mean) ** 2)

            if variance > best_variance:
                best_variance  = variance
                best_threshold = bin_index

        return max(10, min(90, best_threshold))

    def on_bw_balance_changed(self, balance_percent: int) -> None:
        if self.image_luminances is None:
            return

        if balance_percent <= 0:
            levels = [1.0] * len(self.image_luminances)

        elif balance_percent >= 100:
            levels = [0.0] * len(self.image_luminances)

        else:
            balance_ratio = balance_percent / 100.0
            cutoff        = max(0.0, (balance_ratio - 0.35) * 1.15)
            gamma         = 2.0 ** ((balance_ratio - 0.5) * 2.4)
            levels        = []

            for raw_value in self.image_luminances:
                value = float(raw_value)

                if value <= cutoff or cutoff >= 0.999:
                    levels.append(0.0)
                    continue

                adjusted  = ((value - cutoff) / (1.0 - cutoff)) ** gamma
                quantized = round(adjusted, 2)

                levels.append(quantized if quantized >= 0.04 else 0.0)

        self.matrix_bar.set_active_mask(levels)

    # Drag And Drop Events

    def is_image_file(self, file_path: str) -> bool:
        mime_type = mimetypes.guess_type(file_path)[0]

        if mime_type and mime_type.startswith("image/"):
            return True

        return file_path.lower().endswith(self.image_extensions)

    def dropEvent(self, event: QDropEvent) -> None:
        self.finish_drop_feedback()

        loaded_image = None

        for url in event.mimeData().urls():
            file_path = url.toLocalFile()

            if file_path and MediaConverter.is_video_file(file_path):
                self.start_video_conversion(file_path)
                event.acceptProposedAction()
                return

            if not file_path or not self.is_image_file(file_path):
                continue

            candidate = QImage(file_path)

            if not candidate.isNull():
                loaded_image = candidate
                break

        if loaded_image is None and event.mimeData().hasImage():
            candidate = QImage(event.mimeData().imageData())

            if not candidate.isNull():
                loaded_image = candidate

        if loaded_image is None:
            Player.ui_player.play_sound("Alerts/Errors/MegaCritical")
            self.play_disturb_animation()
            return

        self.apply_image(loaded_image)
        event.acceptProposedAction()

    def remove_video(self) -> None:
        self.stop_video_preview()
        self.discard_video_asset()

        self.video_asset_path               = None
        self.newly_created_video_asset_path = None
        self.video_output_transferred       = False
        self.video_data                     = None
        self.decoded_video_frames           = None

        self.set_video_mode_ui(False)
        self.matrix_bar.enable_all()

        QTimer.singleShot(0, self.adjustSize)

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.install_keybind_filters()

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        if self.handle_editor_key_event(event):
            return True

        return super().eventFilter(watched, event)

    # Lifecycle

    def really_close(self) -> None:
        self.hide_keybind_popup()
        self.stop_video_preview()

        worker            = self.video_worker
        self.video_worker = None

        if worker:
            if worker.isRunning():
                worker.requestInterruption()
                worker.wait()

            worker.deleteLater()

        self.stop_drag_loop_sound()
        super().really_close()

    def on_ok(self) -> None:
        if self.video_data:
            start_raw = self.start_time_textbox.raw_text().strip()
            end_raw   = self.end_time_textbox.raw_text().strip()

            if not start_raw or not end_raw:
                self.apply_button.start_glitch()

                if not start_raw:
                    self.start_time_textbox.start_glitch(sound = False)

                if not end_raw:
                    self.end_time_textbox.start_glitch(sound = False)

                self.play_disturb_animation()
                return

            start_sec = self.start_time_textbox.text()
            end_sec   = self.end_time_textbox.text()

            if start_sec is None or end_sec is None or end_sec <= start_sec:
                self.apply_button.start_glitch()
                self.start_time_textbox.start_glitch(sound = False)
                self.end_time_textbox.start_glitch(sound = False)
                self.play_disturb_animation()
                return

        elif not any(self.matrix_bar.active):
            self.apply_button.start_glitch()
            self.play_disturb_animation()
            return

        self.hide_keybind_popup()
        super().on_ok()

    def on_cancel(self) -> None:
        self.hide_keybind_popup()
        super().on_cancel()

    def segments(self) -> list[float]:
        return self.matrix_bar.levels

    def dragEnterEvent(self, event: QDropEvent) -> None:
        if self.composition and any(
            MediaConverter.is_video_file(url.toLocalFile())
            or self.is_image_file(url.toLocalFile())
            for url in event.mimeData().urls()
        ):
            super().dragEnterEvent(event)
            return

        event.ignore()

    def dragMoveEvent(self, event: QDropEvent) -> None:
        if self.composition and any(
            MediaConverter.is_video_file(url.toLocalFile())
            or self.is_image_file(url.toLocalFile())
            for url in event.mimeData().urls()
        ):
            event.acceptProposedAction()
            return

        event.ignore()

class VideoGlyphEditor(FloatingWindowGPU):
    def __init__(
            self,
            video_data: dict,
            parent:     QWidget | None = None
        ) -> None:

        super().__init__("Video Glyph", parent = parent)

        self.video_duration_ms = max(1, int(video_data.get("duration_ms", video_data.get("end_ms", 1000))))
        maximum_seconds        = max(1, int(numpy.ceil(self.video_duration_ms / 1000.0)))
        start_seconds          = max(0, int(video_data.get("start_ms", 0) / 1000))
        end_seconds            = max(1, int(numpy.ceil(video_data.get("end_ms", self.video_duration_ms) / 1000.0)))

        self.info_label = Widgets.DescriptionLabel(
            "Video Subclip settings. Stretched timeline glyphs will loop this clip.",
            380
        )

        self.contrast_slider = Widgets.SliderWithLabel(
            "Contrast",
            0,
            100,
            int(video_data.get("contrast", 50))
        )
        self.start_slider = Widgets.SliderWithLabel(
            "Video start (seconds)",
            0,
            maximum_seconds,
            min(start_seconds, maximum_seconds)
        )
        self.end_slider = Widgets.SliderWithLabel(
            "Video end (seconds)",
            1,
            maximum_seconds,
            min(max(start_seconds + 1, end_seconds), maximum_seconds)
        )

        button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Cancel", self.on_cancel),
                (Widgets.NothingButton, "Apply", self.on_ok, False)
            ]
        )
        self.apply_button = button_row.get_button("Apply")

        self.content_layout.addWidget(self.info_label)
        self.content_layout.addWidget(self.contrast_slider)
        self.content_layout.addWidget(self.start_slider)
        self.content_layout.addWidget(self.end_slider)
        self.content_layout.addLayout(button_row)
        self.adjustSize()

    def on_ok(self) -> None:
        start_seconds = self.start_slider.value()
        end_seconds   = self.end_slider.value()

        if end_seconds <= start_seconds:
            if self.apply_button:
                self.apply_button.start_glitch()

            self.play_disturb_animation()

            return

        super().on_ok()

    def video_settings(self) -> dict:
        return {
            "contrast": self.contrast_slider.value(),
            "start_ms": int(self.start_slider.value()) * 1000,
            "end_ms":   int(self.end_slider.value()) * 1000
        }