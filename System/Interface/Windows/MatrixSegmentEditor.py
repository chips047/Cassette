from __future__ import annotations

import os
import math
import mimetypes

from pathlib   import Path
from functools import partial
from loguru    import logger

from PyQt6.QtGui import (
    QIcon,
    QImage,
    QPixmap,
    QDropEvent,
    QShowEvent,
    QTransform,
    QResizeEvent,
    QGuiApplication
)

from PyQt6.QtCore import (
    Qt,
    QSize,
    QEvent,
    QRectF,
    QTimer,
    QObject
)

from PyQt6.QtWidgets import (
    QWidget,
    QFileDialog,
    QHBoxLayout,
    QVBoxLayout
)

from System.Common import Styles

from System.Services import (
    Player,
    MatrixFont,
    SegmentLayers,
    MediaConverter
)

from System.Interface import Widgets

from System.Interface.Windows.LayerCropDialog   import LayerCropDialog
from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

from System.Interface.Windows.Helpers import (
    make_time_textbox,
    FloatingWindowDropMixin
)

from System.Interface.Windows.SegmentEditorBase import (
    LayerEditorHostMixin,
    set_slider_value_silently,
    SegmentEditorKeybindMixin,
    register_button_row_keybinds
)

# Helpers

def make_directional_icon(
        base_pixmap:   QPixmap,
        angle_degrees: float
    ) -> QIcon:

    if base_pixmap.isNull():
        return QIcon()

    if abs(angle_degrees) < 0.001:
        return QIcon(base_pixmap)

    transform = QTransform()
    transform.rotate(angle_degrees)

    rotated_pixmap = base_pixmap.transformed(
        transform,
        Qt.TransformationMode.SmoothTransformation
    )

    return QIcon(rotated_pixmap)

# Matrix Segment Editor

class MatrixSegmentEditor(LayerEditorHostMixin, SegmentEditorKeybindMixin, FloatingWindowDropMixin, FloatingWindowGPU):
    image_extensions = (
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
            video_data:     dict        | None = None,
            default_layers: list[dict]  | None = None
        ) -> None:

        self.init_drop_feedback()

        super().__init__(
            title,
            parent                     = parent,
            margin                     = 300,
            enable_tilt                = False,
            enable_audioplayer_effects = False
        )

        self.is_updating_state = False

        self.initialize_keybind_system()

        self.device                         = device
        self.composition                    = composition
        self.right_panel_width_px           = 560
        self.layer_images                   = {}
        self.layer_level_cache              = {}
        self.image_luminance_cache          = {}
        self.pending_created_image_paths    = []
        self.image_output_transferred       = False
        self.video_data                     = video_data
        self.video_worker                   = None
        self.video_asset_path               = None
        self.newly_created_video_asset_path = None
        self.video_output_transferred       = False
        self.initial_video_start_ms         = 0
        self.initial_video_end_ms           = 0
        self.initial_start_sec              = 0
        self.initial_end_sec                = 0

        self.preview_is_playing             = False
        self.preview_frame_index            = 0
        self.decoded_video_frames           = None
        
        self.preview_timer = QTimer(self)
        self.preview_timer.timeout.connect(self.advance_preview_frame)

        self.initialize_layer_host(
            device.total_matrix_leds,
            defaults,
            default_levels,
            default_layers
        )

        self.setAcceptDrops(True)
        self.setup_user_interface(defaults, default_levels)
        self.apply_initial_fixed_layout()
        self.preload_layer_images()

        if video_data:
            self.configure_video_data(video_data)

        else:
            self.recomposite_and_refresh(animated = False)

        self.update_action_buttons_state()
        self.adjustSize()

    # Sizing

    def calculate_optimal_matrix_size(self) -> int:
        screen           = self.screen() or QGuiApplication.primaryScreen()
        available_rect   = screen.availableGeometry() if screen else None
        screen_height_px = available_rect.height() if available_rect else 900
        screen_width_px  = available_rect.width()  if available_rect else 1440

        margins          = self.content_layout.contentsMargins()
        spacing          = self.content_layout.spacing()
        title_height     = self.title_label.sizeHint().height() if self.title_label else 0
        reserved_height  = margins.top() + margins.bottom() + title_height + spacing * 2 + 120

        available_height = screen_height_px - reserved_height
        total_width      = screen_width_px - margins.left() - margins.right() - 120
        available_width  = total_width - self.right_panel_width_px - 16

        return max(340, min(available_height, available_width, 540))

    def apply_initial_fixed_layout(self) -> None:
        target_size = self.calculate_optimal_matrix_size()

        self.matrix_bar.set_preview_size(target_size)
        self.right_column_widget.setFixedSize(self.right_panel_width_px, target_size)

        scroll_viewport_width = self.right_panel_width_px - 4
        self.layer_panel.setMinimumWidth(scroll_viewport_width)
        self.controls_deck.setFixedWidth(scroll_viewport_width)

        for panel in self.controls_deck.panels:
            panel.setGeometry(self.controls_deck.rect())

        self.sync_content_dimensions(target_size)
        self.sync_right_scroll_area()

    def sync_content_dimensions(self, target_size_px: int) -> None:
        margins = self.content_layout.contentsMargins()

        horizontal_target_px = (
            target_size_px                +
            self.matrix_wrapper.spacing() +
            self.right_panel_width_px     +
            margins.left()                +
            margins.right()
        )

        vertical_target_px = (
            target_size_px +
            margins.top()  +
            margins.bottom()
        )

        if self.title_label is not None:
            vertical_target_px += self.content_layout.spacing() + self.title_label.sizeHint().height()

        self.content_widget.setMinimumSize(horizontal_target_px, vertical_target_px)
        self.content_widget.updateGeometry()

    def sync_right_scroll_area(self) -> None:
        self.right_scroll_area.update_canvas_geometry()
        limit_px = self.right_scroll_area.calculate_maximum_scroll()

        if self.right_scroll_area.raw_scroll_position > limit_px:
            self.right_scroll_area.raw_scroll_position = limit_px

        self.right_scroll_area.apply_content_position()

    # Setup

    def setup_user_interface(
            self,
            defaults:       list[int]   | None,
            default_levels: list[float] | None
        ) -> None:

        self.matrix_bar = Widgets.MatrixSegmentBar(
            device          = self.device,
            defaults        = defaults,
            default_levels  = default_levels,
            preview_size_px = 460
        )

        self.matrix_bar.segment_changed.connect(self.on_matrix_bar_changed)

        self.setup_draw_controls()
        self.setup_text_controls()
        self.setup_image_controls()
        self.setup_video_controls()

        self.controls_deck = Widgets.AnimatedControlsDeck(
            panels = [
                self.draw_controls_widget,
                self.text_controls_widget,
                self.image_controls_widget,
                self.video_controls_widget
            ],
            minimum_width = self.right_panel_width_px - 4,
            parent        = self
        )

        self.setup_layer_panel()
        lower_button_row = self.setup_right_column()

        self.matrix_wrapper = QHBoxLayout()
        self.matrix_wrapper.setContentsMargins(0, 0, 0, 0)
        self.matrix_wrapper.setSpacing(16)
        self.matrix_wrapper.addWidget(self.matrix_bar)
        self.matrix_wrapper.addWidget(self.right_column_widget)

        self.content_layout.addLayout(self.matrix_wrapper)
        self.setup_keybind_shortcuts(lower_button_row)

    def setup_layer_panel(self) -> None:
        self.layer_panel = Widgets.LayerPanelWidget(
            allow_text      = True,
            allow_image     = True,
            allow_crop      = True,
            scrollable_list = False,
            panel_width     = self.right_panel_width_px - 4,
            parent          = self
        )

        self.layer_panel.layer_selected.connect(self.select_layer)
        self.layer_panel.add_draw_clicked.connect(self.add_draw_layer)
        self.layer_panel.add_text_clicked.connect(self.add_text_layer)
        self.layer_panel.add_media_clicked.connect(self.ask_for_media)
        self.layer_panel.duplicate_clicked.connect(self.duplicate_active_layer)
        self.layer_panel.move_up_clicked.connect(partial(self.move_active_layer, -1))
        self.layer_panel.move_down_clicked.connect(partial(self.move_active_layer, 1))
        self.layer_panel.visibility_toggled.connect(self.toggle_layer_visibility)
        self.layer_panel.crop_requested.connect(self.open_layer_crop_dialog)
        self.layer_panel.delete_requested.connect(self.delete_layer)
        self.layer_panel.opacity_changed.connect(self.on_layer_opacity_changed)
        self.layer_panel.blend_changed.connect(self.on_layer_blend_changed)

    def setup_right_column(self) -> Widgets.ButtonRow:
        self.right_scroll_area = Widgets.ElasticScrollArea(self, Styles.Colors.Floating.Background)
        self.right_scroll_area.layout_manager.setSpacing(10)
        self.right_scroll_area.add_widget(self.layer_panel)
        self.right_scroll_area.add_widget(self.controls_deck)

        self.layer_panel.layout_changed.connect(self.sync_right_scroll_area)

        lower_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Nah",   self.on_cancel),
                (Widgets.NothingButton,     "Apply", self.on_ok, False)
            ],
            button_width = 160
        )

        self.apply_button = lower_button_row.get_button("Apply")

        if self.apply_button is None:
            raise RuntimeError("Matrix segment editor Apply button was not created")

        self.right_column_widget = QWidget(self)
        self.right_column_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.right_column_widget.setStyleSheet(Styles.Other.Transparent)

        right_column_layout = QVBoxLayout(self.right_column_widget)
        right_column_layout.setContentsMargins(0, 0, 0, 0)
        right_column_layout.setSpacing(10)
        right_column_layout.addWidget(self.right_scroll_area, 1)
        right_column_layout.addLayout(lower_button_row)

        return lower_button_row

    def setup_keybind_shortcuts(self, lower_button_row: Widgets.ButtonRow) -> None:
        self.register_common_segment_keybinds(
            self.matrix_bar,
            self.upper_button_row,
            lower_button_row
        )

        self.register_button_keybind(
            self.crop_active_button,
            "C",
            (Qt.Key.Key_C,),
            self.trigger_crop_shortcut
        )
        
        self.register_button_keybind(
            self.remove_video_button,
            "R",
            (Qt.Key.Key_R,),
            self.trigger_remove_video_shortcut
        )
        
        self.register_button_keybind(
            self.play_button,
            "Space",
            (Qt.Key.Key_Space,),
            self.trigger_play_shortcut
        )

        matrix_transform_bindings = [
            (self.move_button_row.get_button("<-"),       "Left",  (Qt.Key.Key_Left,),                   partial(self.matrix_bar.shift_segments, -1, 0)),
            (self.move_button_row.get_button("->"),       "Right", (Qt.Key.Key_Right,),                  partial(self.matrix_bar.shift_segments, 1, 0)),
            (self.move_button_row.get_button("Up"),       "Up",    (Qt.Key.Key_Up,),                     partial(self.matrix_bar.shift_segments, 0, -1)),
            (self.move_button_row.get_button("Down"),     "Down",  (Qt.Key.Key_Down,),                   partial(self.matrix_bar.shift_segments, 0, 1)),
            (self.scale_button_row.get_button("Scale -"), "-",     (Qt.Key.Key_Minus,),                  partial(self.matrix_bar.scale_segments, -1)),
            (self.scale_button_row.get_button("Scale +"), "+",     (Qt.Key.Key_Equal, Qt.Key.Key_Plus),  partial(self.matrix_bar.scale_segments, 1))
        ]

        register_button_row_keybinds(self, matrix_transform_bindings)

    def setup_draw_controls(self) -> None:
        self.brush_slider = Widgets.SliderWithLabel(
            "Pixel brightness (%)",
            5,
            100,
            100
        )

        self.brush_slider.valueChanged.connect(self.on_brush_brightness_changed)

        self.upper_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Enable all",  self.matrix_bar.enable_all),
                (Widgets.ButtonWithOutline, "Disable all", self.matrix_bar.disable_all),
                (Widgets.ButtonWithOutline, "Zebra",       self.matrix_bar.zebra),
                (Widgets.ButtonWithOutline, "Invert",      self.matrix_bar.invert)
            ],
            button_width = 115
        )

        self.move_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "<-",   partial(self.matrix_bar.shift_segments, -1, 0)),
                (Widgets.ButtonWithOutline, "->",   partial(self.matrix_bar.shift_segments, 1, 0)),
                (Widgets.ButtonWithOutline, "Up",   partial(self.matrix_bar.shift_segments, 0, -1)),
                (Widgets.ButtonWithOutline, "Down", partial(self.matrix_bar.shift_segments, 0, 1))
            ],
            button_width = 115
        )

        self.setup_move_button_icons()

        self.scale_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Scale -", partial(self.matrix_bar.scale_segments, -1)),
                (Widgets.ButtonWithOutline, "Scale +", partial(self.matrix_bar.scale_segments, 1))
            ],
            button_width = 180
        )

        self.draw_controls_widget = QWidget()
        draw_layout               = QVBoxLayout(self.draw_controls_widget)

        draw_layout.setContentsMargins(0, 0, 0, 0)
        draw_layout.setSpacing(8)
        draw_layout.addWidget(self.brush_slider)
        draw_layout.addLayout(self.upper_button_row)
        draw_layout.addLayout(self.move_button_row)
        draw_layout.addLayout(self.scale_button_row)
        draw_layout.addStretch()

    def setup_move_button_icons(self) -> None:
        arrow_icon_path       = Path(__file__).resolve().parents[2] / "Assets" / "Icons" / "Compositor" / "Arrow.png"
        base_pixmap           = QPixmap(str(arrow_icon_path))

        if base_pixmap.isNull():
            return

        button_configurations = (
            ("<-",   270.0),
            ("->",   90.0),
            ("Up",   0.0),
            ("Down", 180.0)
        )

        for button_label, angle_degrees in button_configurations:
            button = self.move_button_row.get_button(button_label)

            if button is None:
                continue

            button.setIcon(make_directional_icon(base_pixmap, angle_degrees))
            button.setIconSize(QSize(16, 16))
            button.setText("")

    def setup_text_controls(self) -> None:
        self.text_controls_widget = QWidget()
        
        text_layout = QVBoxLayout(self.text_controls_widget)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(8)

        self.text_input = Widgets.Textbox(
            "text",
            max_length  = 64,
            placeholder = "Enter text (Latin / Cyrillic)..."
        )
        
        self.text_input.safeTextChanged.connect(self.on_text_parameter_changed)

        self.text_wrap_checkbox = Widgets.Checkbox("Wrap text", default = False)
        self.text_wrap_checkbox.toggled.connect(self.on_text_parameter_changed)

        input_row = QHBoxLayout()
        input_row.setContentsMargins(0, 0, 0, 0)
        input_row.setSpacing(12)
        input_row.addWidget(self.text_input,         1)
        input_row.addWidget(self.text_wrap_checkbox, 0)

        self.text_size_slider       = Widgets.SliderWithLabel("Size",               1,  4,  1)
        self.text_stretch_x_slider  = Widgets.SliderWithLabel("Horizontal stretch", 1,  4,  1)
        self.text_stretch_y_slider  = Widgets.SliderWithLabel("Vertical stretch",   1,  4,  1)
        self.text_position_x_slider = Widgets.SliderWithLabel("Position X",        -30, 30, 0)
        self.text_position_y_slider = Widgets.SliderWithLabel("Position Y",        -30, 30, 0)

        for slider in (
            self.text_size_slider,
            self.text_stretch_x_slider,
            self.text_stretch_y_slider,
            self.text_position_x_slider,
            self.text_position_y_slider
        ):
            slider.valueChanged.connect(self.on_text_parameter_changed)

        stretch_row = QHBoxLayout()
        stretch_row.setContentsMargins(0, 0, 0, 0)
        stretch_row.setSpacing(8)
        stretch_row.addWidget(self.text_stretch_x_slider, 1)
        stretch_row.addWidget(self.text_stretch_y_slider, 1)

        position_row = QHBoxLayout()
        position_row.setContentsMargins(0, 0, 0, 0)
        position_row.setSpacing(8)
        position_row.addWidget(self.text_position_x_slider, 1)
        position_row.addWidget(self.text_position_y_slider, 1)

        text_layout.addLayout(input_row)
        text_layout.addWidget(self.text_size_slider)
        text_layout.addLayout(stretch_row)
        text_layout.addLayout(position_row)
        text_layout.addStretch()

    def setup_image_controls(self) -> None:
        self.image_controls_widget = QWidget()
        image_layout               = QVBoxLayout(self.image_controls_widget)
        image_layout.setContentsMargins(
            0,
            0,
            0,
            0
        )
        image_layout.setSpacing(8)

        self.black_white_balance_slider = Widgets.SliderWithLabel("B/W Balance", 0, 100, 50)
        self.black_white_balance_slider.valueChanged.connect(self.on_black_white_balance_changed)

        self.replace_image_button = Widgets.ButtonWithOutline("Replace Image")
        self.replace_image_button.clicked.connect(self.ask_for_replace_image)

        self.crop_active_button = Widgets.ButtonWithOutline("Crop Active Layer")
        self.crop_active_button.clicked.connect(self.open_active_layer_crop_dialog)

        buttons_row = QHBoxLayout()
        buttons_row.setContentsMargins(0, 0, 0, 0)
        buttons_row.setSpacing(8)
        buttons_row.addWidget(self.replace_image_button, 1)
        buttons_row.addWidget(self.crop_active_button,   1)

        image_layout.addWidget(self.black_white_balance_slider)
        image_layout.addLayout(buttons_row)
        image_layout.addStretch()

    def setup_video_controls(self) -> None:
        self.video_controls_widget = QWidget()

        video_layout = QVBoxLayout(self.video_controls_widget)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.setSpacing(8)

        self.video_information_label = Widgets.DescriptionLabel(
            "`Video Subclip:` Defines which portion to use. Loops on timeline if glyph is stretched.",
            self.right_panel_width_px - 16
        )

        self.video_contrast_slider = Widgets.SliderWithLabel("Video contrast (%)", 0, 100, 50)
        self.video_contrast_slider.valueChanged.connect(self.on_contrast_changed)

        self.start_time_textbox = make_time_textbox()
        self.end_time_textbox   = make_time_textbox()
        self.start_time_textbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.end_time_textbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.start_time_textbox.safeTextChanged.connect(self.on_video_trim_changed)
        self.end_time_textbox.safeTextChanged.connect(self.on_video_trim_changed)

        self.play_button = Widgets.PlayPauseButton(size_px = 36, playing = False)
        self.play_button.clicked.connect(self.toggle_video_preview)

        playback_row_layout = QHBoxLayout()
        playback_row_layout.setContentsMargins(0, 0, 0, 0)
        playback_row_layout.setSpacing(12)
        playback_row_layout.addWidget(self.start_time_textbox, 0, Qt.AlignmentFlag.AlignVCenter)
        playback_row_layout.addStretch()
        playback_row_layout.addWidget(self.play_button,        0, Qt.AlignmentFlag.AlignVCenter)
        playback_row_layout.addStretch()
        playback_row_layout.addWidget(self.end_time_textbox,   0, Qt.AlignmentFlag.AlignVCenter)

        self.remove_video_button = Widgets.ButtonWithOutline("Remove Video")
        self.remove_video_button.clicked.connect(self.remove_video)

        video_layout.addWidget(self.video_contrast_slider)
        video_layout.addLayout(playback_row_layout)
        video_layout.addWidget(self.video_information_label)
        video_layout.addWidget(self.remove_video_button)
        video_layout.addStretch()

    # Action Buttons State

    def update_action_buttons_state(self) -> None:
        active_layer = self.get_active_layer()
        levels       = active_layer["levels"] if active_layer is not None and active_layer["type"] == "draw" else self.matrix_bar.levels

        self.update_common_action_buttons_state(
            levels,
            [
                (self.move_button_row,  ("<-", "->", "Up", "Down")),
                (self.scale_button_row, ("Scale -", "Scale +"))
            ]
        )

    # Shortcut Helpers

    def open_active_layer_crop_dialog(self) -> None:
        if self.active_layer_id:
            self.open_layer_crop_dialog(self.active_layer_id)

    def trigger_crop_shortcut(self) -> None:
        if not self.video_data and self.active_layer_id:
            self.open_layer_crop_dialog(self.active_layer_id)

    def trigger_remove_video_shortcut(self) -> None:
        if self.video_data:
            self.remove_video()

    def trigger_play_shortcut(self) -> None:
        if self.video_data:
            self.toggle_video_preview()

    def handle_editor_key_event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
            key_code     = event.key()
            active_layer = self.get_active_layer()
            is_draw_mode = not self.video_data and active_layer is not None and active_layer["type"] == "draw"

            if not self.is_text_input_focused() and not is_draw_mode and key_code in (
                Qt.Key.Key_E,
                Qt.Key.Key_D,
                Qt.Key.Key_Z,
                Qt.Key.Key_I,
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
                Qt.Key.Key_Minus,
                Qt.Key.Key_Equal,
                Qt.Key.Key_Plus
            ):
                return False

        return super().handle_editor_key_event(event)

    # Layer Evaluation And Compositing

    def preload_layer_images(self) -> None:
        if not self.composition:
            return

        for layer in self.layers_data:
            if layer["type"] != "image":
                continue

            image_file = layer.get("image_file")
            image_path = self.composition.resolve_media_asset_path(image_file)

            if not image_path or not os.path.isfile(image_path):
                continue

            loaded = QImage(image_path)

            if not loaded.isNull():
                self.layer_images[layer["id"]] = loaded

    def evaluate_draw_layer(self, layer: dict) -> list[float]:
        return SegmentLayers.apply_clip_rectangle_to_matrix_levels(
            list(layer["levels"]),
            self.device,
            layer.get("clip_rect")
        )

    def evaluate_text_layer(self, layer: dict) -> list[float]:
        layer_id    = str(layer["id"])
        clip_values = tuple(float(value) for value in layer.get("clip_rect", SegmentLayers.default_clip_rectangle()))
        cache_key   = (
            "text",
            str(layer.get("text", "")),
            int(layer.get("size", 1)),
            int(layer.get("stretch_x", 1)),
            int(layer.get("stretch_y", 1)),
            int(layer.get("offset_x", 0)),
            int(layer.get("offset_y", 0)),
            bool(layer.get("wrap", False)),
            clip_values
        )

        cached = self.layer_level_cache.get(layer_id)

        if cached is not None and cached[0] == cache_key:
            return cached[1]

        rendered = MatrixFont.render_text_to_matrix_levels(
            text      = str(layer.get("text", "")),
            device    = self.device,
            size      = int(layer.get("size", 1)),
            stretch_x = int(layer.get("stretch_x", 1)),
            stretch_y = int(layer.get("stretch_y", 1)),
            offset_x  = int(layer.get("offset_x", 0)),
            offset_y  = int(layer.get("offset_y", 0)),
            wrap      = bool(layer.get("wrap", False))
        )

        result = SegmentLayers.apply_clip_rectangle_to_matrix_levels(
            rendered,
            self.device,
            layer.get("clip_rect")
        )

        self.layer_level_cache[layer_id] = (cache_key, result)

        return result

    def evaluate_image_layer(self, layer: dict) -> list[float]:
        layer_id = str(layer["id"])
        image    = self.layer_images.get(layer_id)

        if image is None or image.isNull():
            return [0.0] * self.total_segment_count

        crop_values    = layer.get("crop_rect", [0.0, 0.0, float(image.width()), float(image.height())])
        crop_key       = tuple(float(value) for value in crop_values)
        balance_value  = int(layer.get("balance", 50))
        image_key      = (int(image.cacheKey()), crop_key)
        full_cache_key = ("image", image_key, balance_value)
        cached_levels  = self.layer_level_cache.get(layer_id)

        if cached_levels is not None and cached_levels[0] == full_cache_key:
            return cached_levels[1]

        cached_luminances = self.image_luminance_cache.get(layer_id)

        if cached_luminances is not None and cached_luminances[0] == image_key:
            luminances = cached_luminances[1]

        else:
            crop_rectangle = QRectF(
                crop_key[0],
                crop_key[1],
                crop_key[2],
                crop_key[3]
            )
            
            luminances = MediaConverter.pixelate_image_to_luminances(
                image,
                self.device,
                crop_rectangle
            )
            
            self.image_luminance_cache[layer_id] = (image_key, luminances)

        if luminances.size == 0:
            return [0.0] * self.total_segment_count

        result                           = MediaConverter.apply_bw_balance(luminances, balance_value)
        self.layer_level_cache[layer_id] = (full_cache_key, result)

        return result

    def evaluate_layer_levels(self, layer: dict) -> list[float]:
        layer_type = layer["type"]

        if layer_type == "draw":
            return self.evaluate_draw_layer(layer)

        if layer_type == "text":
            return self.evaluate_text_layer(layer)

        if layer_type == "image":
            return self.evaluate_image_layer(layer)

        return [0.0] * self.total_segment_count

    def prune_layer_caches(self, active_ids: set[str]) -> None:
        if len(self.layer_level_cache) > len(active_ids):
            for cached_id in list(self.layer_level_cache.keys()):
                if cached_id not in active_ids:
                    self.layer_level_cache.pop(cached_id, None)

        if len(self.image_luminance_cache) > len(active_ids):
            for cached_id in list(self.image_luminance_cache.keys()):
                if cached_id not in active_ids:
                    self.image_luminance_cache.pop(cached_id, None)

    def recomposite_layers(self) -> None:
        active_ids = {str(layer["id"]) for layer in self.layers_data}
        self.prune_layer_caches(active_ids)

        composited = [0.0] * self.total_segment_count

        for layer in reversed(self.layers_data):
            if not layer.get("visible", True):
                continue

            layer_levels = self.evaluate_layer_levels(layer)

            composited = SegmentLayers.blend_layer_levels(
                composited,
                layer_levels,
                int(layer.get("opacity", 100)),
                str(layer.get("blend_mode", "normal"))
            )

        self.composited_levels = composited
        self.matrix_bar.set_display_levels(composited)
        self.update_action_buttons_state()

    def recomposite_and_refresh(self, animated: bool = True) -> None:
        self.recomposite_layers()
        self.sync_editor_to_active_layer(animated = animated)

    def sync_editor_to_active_layer(self, animated: bool = True) -> None:
        if self.is_updating_state:
            return

        self.is_updating_state = True

        try:
            if self.video_data:
                self.set_video_mode_interface(True, animated = animated)
                return

            active_layer = self.get_active_layer()

            self.layer_panel.refresh(self.layers_data, self.active_layer_id)

            if active_layer is None:
                return

            layer_type = active_layer["type"]

            self.matrix_bar.set_interactive(
                layer_type == "draw" and bool(active_layer.get("visible", True))
            )

            if layer_type == "draw":
                self.matrix_bar.set_editable_levels(active_layer["levels"], emit = False)
                self.controls_deck.set_current_panel(self.draw_controls_widget, animated = animated)

            elif layer_type == "text":
                self.sync_text_controls(active_layer)
                self.controls_deck.set_current_panel(self.text_controls_widget, animated = animated)

            elif layer_type == "image":
                self.sync_image_controls(active_layer)
                self.controls_deck.set_current_panel(self.image_controls_widget, animated = animated)

            self.update_action_buttons_state()

        finally:
            self.is_updating_state = False

    def sync_text_controls(self, layer: dict) -> None:
        self.text_input.blockSignals(True)
        self.text_input.setText(str(layer.get("text", "")))
        self.text_input.blockSignals(False)

        self.text_wrap_checkbox.blockSignals(True)
        self.text_wrap_checkbox.setChecked(bool(layer.get("wrap", False)))
        self.text_wrap_checkbox.blockSignals(False)

        slider_values = (
            (self.text_size_slider,       int(layer.get("size", 1))),
            (self.text_stretch_x_slider,  int(layer.get("stretch_x", 1))),
            (self.text_stretch_y_slider,  int(layer.get("stretch_y", 1))),
            (self.text_position_x_slider, int(layer.get("offset_x", 0))),
            (self.text_position_y_slider, int(layer.get("offset_y", 0)))
        )

        for slider, value in slider_values:
            set_slider_value_silently(slider, value, animated = True)

    def sync_image_controls(self, layer: dict) -> None:
        set_slider_value_silently(
            self.black_white_balance_slider,
            int(layer.get("balance", 50)),
            animated = True
        )

    def on_layer_duplicated(
            self,
            source_layer: dict,
            cloned_layer: dict
        ) -> None:

        if cloned_layer["type"] != "image":
            return

        source_image = self.layer_images.get(source_layer["id"])

        if source_image is not None:
            self.layer_images[cloned_layer["id"]] = source_image

    def on_layer_deleted(self, layer_id: str) -> None:
        self.layer_images.pop(layer_id, None)
        self.layer_level_cache.pop(layer_id, None)
        self.image_luminance_cache.pop(layer_id, None)

    def on_matrix_bar_changed(self) -> None:
        if self.video_data:
            return

        active_layer = self.get_active_layer()

        if active_layer is None or active_layer["type"] != "draw":
            return

        if self.reject_hidden_layer_edit():
            self.matrix_bar.set_editable_levels(active_layer["levels"], emit = False)
            return

        active_layer["levels"] = list(self.matrix_bar.levels)
        self.recomposite_layers()

    # Text Layer

    def add_text_layer(self) -> None:
        new_layer = SegmentLayers.create_text_layer(name = self.next_layer_name("Text"))
        self.layers_data.insert(0, new_layer)
        self.active_layer_id = new_layer["id"]
        self.recomposite_and_refresh()
        self.text_input.setFocus()

        Player.ui_player.play_sound("Alerts/Clicks/Toggle1", speed = 1.15)

    def on_text_parameter_changed(self, *arguments: object) -> None:
        active_layer = self.get_active_layer()

        if active_layer is None or active_layer["type"] != "text":
            return

        if self.reject_hidden_layer_edit():
            self.sync_text_controls(active_layer)
            return

        active_layer["text"]      = str(self.text_input.text() or "")
        active_layer["wrap"]      = bool(self.text_wrap_checkbox.isChecked())
        active_layer["size"]      = int(self.text_size_slider.value())
        active_layer["stretch_x"] = int(self.text_stretch_x_slider.value())
        active_layer["stretch_y"] = int(self.text_stretch_y_slider.value())
        active_layer["offset_x"]  = int(self.text_position_x_slider.value())
        active_layer["offset_y"]  = int(self.text_position_y_slider.value())

        self.recomposite_layers()
        self.layer_panel.refresh(self.layers_data, self.active_layer_id)

    # Per Layer Crop

    def apply_image_layer_crop(
            self,
            layer_id:       str,
            layer:          dict,
            crop_rectangle: QRectF
        ) -> None:

        if self.reject_hidden_layer_edit(layer_id):
            return

        layer["crop_rect"] = [
            float(crop_rectangle.x()),
            float(crop_rectangle.y()),
            float(crop_rectangle.width()),
            float(crop_rectangle.height())
        ]

        self.recomposite_layers()

    def apply_clip_layer_crop(
            self,
            layer_id:       str,
            layer:          dict,
            image_width:    float,
            image_height:   float,
            crop_rectangle: QRectF
        ) -> None:

        if self.reject_hidden_layer_edit(layer_id):
            return

        layer["clip_rect"] = [
            max(0.0, min(1.0, crop_rectangle.x()      / image_width)),
            max(0.0, min(1.0, crop_rectangle.y()      / image_height)),
            max(0.0, min(1.0, crop_rectangle.width()  / image_width)),
            max(0.0, min(1.0, crop_rectangle.height() / image_height))
        ]

        self.recomposite_layers()

    def open_image_crop_dialog(
            self,
            layer_id: str,
            layer:    dict
        ) -> None:

        image = self.layer_images.get(layer_id)

        if image is None or image.isNull():
            Player.ui_player.play_sound("Alerts/Errors/MegaCritical")
            self.play_disturb_animation()

            return

        crop_values  = layer.get("crop_rect", [0.0, 0.0, float(image.width()), float(image.height())])
        initial_crop = QRectF(
            float(crop_values[0]),
            float(crop_values[1]),
            float(crop_values[2]),
            float(crop_values[3])
        )

        LayerCropDialog(
            image           = image,
            initial_crop    = initial_crop,
            on_crop_changed = partial(
                self.apply_image_layer_crop,
                layer_id,
                layer
            ),
            parent          = self
        ).exec()

    def open_clip_crop_dialog(
            self,
            layer_id: str,
            layer:    dict
        ) -> None:

        if layer["type"] == "text":
            unclipped_levels = MatrixFont.render_text_to_matrix_levels(
                text      = str(layer.get("text", "")),
                device    = self.device,
                size      = int(layer.get("size", 1)),
                stretch_x = int(layer.get("stretch_x", 1)),
                stretch_y = int(layer.get("stretch_y", 1)),
                offset_x  = int(layer.get("offset_x", 0)),
                offset_y  = int(layer.get("offset_y", 0)),
                wrap      = bool(layer.get("wrap", False))
            )

        else:
            unclipped_levels = list(layer["levels"])

        preview_image = MatrixFont.render_matrix_levels_to_image(
            unclipped_levels,
            self.device,
            cell_size_px = 16
        )

        image_width  = float(max(1, preview_image.width()))
        image_height = float(max(1, preview_image.height()))
        
        clip_values  = layer.get("clip_rect", SegmentLayers.default_clip_rectangle())
        
        initial_crop = QRectF(
            float(clip_values[0]) * image_width,
            float(clip_values[1]) * image_height,
            float(clip_values[2]) * image_width,
            float(clip_values[3]) * image_height
        )

        LayerCropDialog(
            image           = preview_image,
            initial_crop    = initial_crop,
            on_crop_changed = partial(
                self.apply_clip_layer_crop,
                layer_id,
                layer,
                image_width,
                image_height
            ),
            parent          = self
        ).exec()

    def open_layer_crop_dialog(self, layer_id: str) -> None:
        if self.video_data:
            return

        if self.reject_hidden_layer_edit(layer_id):
            return

        _, layer = self.find_layer_by_id(layer_id)

        if layer is None:
            return

        self.active_layer_id = layer_id
        self.sync_editor_to_active_layer()

        if layer["type"] == "image":
            self.open_image_crop_dialog(layer_id, layer)
            return

        self.open_clip_crop_dialog(layer_id, layer)

    # Media Actions

    def set_video_mode_interface(
            self,
            has_video: bool,
            animated:  bool = True
        ) -> None:

        self.layer_panel.setVisible(not has_video)
        self.matrix_bar.setEnabled(not has_video)

        if has_video:
            self.matrix_bar.set_display_levels(None)
            self.controls_deck.set_current_panel(self.video_controls_widget, animated = animated)

        self.sync_right_scroll_area()

    def clear_video_state(self) -> None:
        self.stop_video_preview()
        self.discard_video_asset()

        self.video_asset_path               = None
        self.newly_created_video_asset_path = None
        self.video_output_transferred       = False
        self.video_data                     = None
        self.decoded_video_frames           = None
        self.initial_video_start_ms         = 0
        self.initial_video_end_ms           = 0
        self.initial_start_sec              = 0
        self.initial_end_sec                = 0

        self.set_video_mode_interface(False, animated = False)

    def on_brush_brightness_changed(self, value: int) -> None:
        self.apply_brush_brightness_to_bar(self.matrix_bar, value)

    def on_black_white_balance_changed(self, balance_percent: int) -> None:
        active_layer = self.get_active_layer()

        if active_layer is None or active_layer["type"] != "image":
            return

        if self.reject_hidden_layer_edit():
            self.sync_image_controls(active_layer)
            return

        active_layer["balance"] = int(balance_percent)
        self.recomposite_layers()

    def resolve_video_bounds_ms(self) -> tuple[int, int] | None:
        if not self.video_data:
            return None

        start_sec = self.start_time_textbox.text()
        end_sec   = self.end_time_textbox.text()

        if start_sec is None or end_sec is None or end_sec <= start_sec:
            return None

        duration_ms = max(1, int(self.video_data.get("duration_ms", self.video_data.get("end_ms", 1000))))

        if start_sec == self.initial_start_sec:
            start_ms = self.initial_video_start_ms

        else:
            start_ms = max(0, min(duration_ms - 1, int(round(start_sec * 1000.0))))

        if end_sec == self.initial_end_sec:
            end_ms = self.initial_video_end_ms

        else:
            end_ms = max(start_ms + 1, min(duration_ms, int(round(end_sec * 1000.0))))

        if end_ms <= start_ms:
            end_ms = min(duration_ms, start_ms + 1)

        if end_ms <= start_ms:
            return None

        return start_ms, end_ms

    def preview_video_bounds_ms(self) -> tuple[int, int]:
        bounds = self.resolve_video_bounds_ms()

        if bounds is not None:
            return bounds

        if not self.video_data:
            return 0, 1000

        duration_ms = max(1, int(self.video_data.get("duration_ms", self.video_data.get("end_ms", 1000))))
        start_ms    = max(0, min(duration_ms - 1, int(self.video_data.get("start_ms", 0))))
        end_ms      = max(start_ms + 1, min(duration_ms, int(self.video_data.get("end_ms", duration_ms))))

        return start_ms, end_ms

    def on_contrast_changed(self, value: int) -> None:
        if self.video_data:
            self.video_data["contrast"] = value

        if not self.preview_is_playing:
            start_ms, _ = self.preview_video_bounds_ms()
            self.display_video_frame_at_ms(start_ms)

    def on_video_trim_changed(self, *arguments: object) -> None:
        if not self.video_data:
            return

        start_raw = self.start_time_textbox.raw_text().strip()
        end_raw   = self.end_time_textbox.raw_text().strip()

        if not start_raw or not end_raw:
            return

        bounds = self.resolve_video_bounds_ms()

        if bounds is None:
            return

        start_ms, end_ms            = bounds
        self.video_data["start_ms"] = start_ms
        self.video_data["end_ms"]   = end_ms

        if not self.preview_is_playing:
            self.display_video_frame_at_ms(start_ms)

    def ask_for_media(self) -> None:
        self.open_media_dialog(replace_active = False)

    def ask_for_replace_image(self) -> None:
        self.open_media_dialog(replace_active = True)

    def open_media_dialog(self, replace_active: bool = False) -> None:
        if replace_active and self.reject_hidden_layer_edit():
            return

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
            return

        image = QImage(file_path)

        if image.isNull():
            Player.ui_player.play_sound("Alerts/Errors/MegaCritical")
            self.play_disturb_animation()
            return

        self.apply_image(image, replace_active = replace_active)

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
        self.layer_panel.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.video_worker.start()

    def on_video_conversion_ready(self, video_data: dict) -> None:
        self.layer_panel.setEnabled(True)
        self.apply_button.setEnabled(True)
        self.configure_video_data(video_data)

    def on_video_conversion_failed(self, error_message: str) -> None:
        self.layer_panel.setEnabled(True)
        self.apply_button.setEnabled(True)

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
            self.recomposite_and_refresh(animated = False)

            return

        duration_ms  = max(1, int(video_data.get("duration_ms", video_data.get("end_ms", 1000))))
        start_ms     = max(0, min(duration_ms - 1, int(video_data.get("start_ms", 0))))
        end_ms       = max(start_ms + 1, min(duration_ms, int(video_data.get("end_ms", duration_ms))))
        duration_sec = max(1, int(math.ceil(duration_ms / 1000.0)))
        start_sec    = min(duration_sec - 1, int(start_ms // 1000))
        end_sec      = min(duration_sec, max(start_sec + 1, int(math.ceil(end_ms / 1000.0))))

        self.initial_video_start_ms = start_ms
        self.initial_video_end_ms   = end_ms
        self.initial_start_sec      = start_sec
        self.initial_end_sec        = end_sec

        self.start_time_textbox.min_number = 0
        self.start_time_textbox.max_number = duration_sec

        self.end_time_textbox.min_number = 0
        self.end_time_textbox.max_number = duration_sec

        self.video_contrast_slider.setValue(int(video_data.get("contrast", 50)), animated = False)

        self.start_time_textbox.blockSignals(True)
        self.end_time_textbox.blockSignals(True)
        self.start_time_textbox.setText(start_sec)
        self.end_time_textbox.setText(end_sec)
        self.start_time_textbox.blockSignals(False)
        self.end_time_textbox.blockSignals(False)

        self.set_video_mode_interface(True, animated = False)
        self.display_video_frame_at_ms(start_ms)

    def display_video_frame_at_ms(self, time_ms: int) -> None:
        if self.decoded_video_frames is None or self.decoded_video_frames.size == 0:
            return

        fps               = max(0.1, float(self.video_data.get("fps", MediaConverter.DEFAULT_VIDEO_FPS)))
        frame_duration_ms = 1000.0 / fps
        total_frames      = self.decoded_video_frames.shape[0]
        frame_index       = max(0, min(total_frames - 1, int(time_ms / frame_duration_ms)))

        frame_uint8       = self.decoded_video_frames[frame_index]
        levels            = MediaConverter.evaluate_video_frame_levels(frame_uint8, self.video_contrast_slider.value())

        self.matrix_bar.set_active_mask(levels, emit = False)

    def selected_video_data(self) -> tuple[dict, dict] | None:
        bounds = self.resolve_video_bounds_ms()

        if bounds is None:
            return None

        start_ms, end_ms = bounds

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

    def discard_image_assets(self) -> None:
        if self.image_output_transferred:
            return

        for image_path in self.pending_created_image_paths:
            if os.path.exists(image_path):
                os.remove(image_path)

        self.pending_created_image_paths.clear()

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
        self.play_button.set_playing(True)

        start_ms, _       = self.preview_video_bounds_ms()
        fps               = max(0.1, float(self.video_data.get("fps", MediaConverter.DEFAULT_VIDEO_FPS)))
        interval_ms       = int(round(1000.0 / fps))
        frame_duration_ms = 1000.0 / fps
        total_frames      = self.decoded_video_frames.shape[0]

        self.preview_frame_index = max(0, min(total_frames - 1, int(start_ms / frame_duration_ms)))
        self.preview_timer.start(interval_ms)

    def stop_video_preview(self) -> None:
        if not self.preview_is_playing:
            return

        self.preview_is_playing = False
        self.preview_timer.stop()
        self.play_button.set_playing(False)

    def advance_preview_frame(self) -> None:
        if self.decoded_video_frames is None or self.decoded_video_frames.size == 0:
            self.stop_video_preview()
            return

        start_ms, end_ms  = self.preview_video_bounds_ms()
        fps               = max(0.1, float(self.video_data.get("fps", MediaConverter.DEFAULT_VIDEO_FPS)))
        frame_duration_ms = 1000.0 / fps
        max_frame_index   = min(self.decoded_video_frames.shape[0] - 1, int(math.ceil(end_ms / frame_duration_ms)))

        if self.preview_frame_index > max_frame_index:
            self.preview_frame_index = max(0, int(start_ms / frame_duration_ms))

        frame_uint8 = self.decoded_video_frames[self.preview_frame_index]
        levels      = MediaConverter.evaluate_video_frame_levels(frame_uint8, self.video_contrast_slider.value())

        self.matrix_bar.set_active_mask(levels, emit = False)

        self.preview_frame_index += 1

        if self.preview_frame_index > max_frame_index:
            self.preview_frame_index = max(0, int(start_ms / frame_duration_ms))

    # Image Apply

    def scale_working_image(self, image: QImage) -> QImage:
        if max(image.width(), image.height()) <= 768:
            return image

        return image.scaled(
            768,
            768,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )

    def save_image_asset(self, working_image: QImage) -> str:
        if self.composition is None:
            return ""

        saved_path = self.composition.new_image_asset_path()

        if not working_image.save(saved_path, "PNG"):
            return ""

        self.pending_created_image_paths.append(saved_path)

        return os.path.basename(saved_path)

    def upsert_image_layer(
            self,
            working_image:        QImage,
            image_file:           str,
            crop_list:            list[float],
            auto_balance_percent: int,
            replace_active:       bool
        ) -> None:

        active_layer = self.get_active_layer()

        if replace_active and active_layer is not None and active_layer["type"] == "image":
            active_layer["image_file"]            = image_file
            active_layer["crop_rect"]             = crop_list
            active_layer["balance"]               = auto_balance_percent
            self.layer_images[active_layer["id"]] = working_image

            return

        new_layer = SegmentLayers.create_image_layer(
            name           = self.next_layer_name("Image"),
            image_file     = image_file,
            crop_rectangle = crop_list,
            balance        = auto_balance_percent
        )

        self.layers_data.insert(0, new_layer)
        self.layer_images[new_layer["id"]] = working_image
        self.active_layer_id               = new_layer["id"]

    def apply_image(
            self,
            image:          QImage,
            replace_active: bool = False
        ) -> None:

        if replace_active and self.reject_hidden_layer_edit():
            return

        if image.width() <= 0 or image.height() <= 0:
            return

        self.clear_video_state()

        working_image        = self.scale_working_image(image)
        image_file           = self.save_image_asset(working_image)
        
        full_rectangle       = QRectF(
            0.0,
            0.0,
            float(working_image.width()),
            float(working_image.height())
        )

        luminances           = MediaConverter.pixelate_image_to_luminances(working_image, self.device, full_rectangle)
        auto_balance_percent = MediaConverter.compute_otsu_balance_percent(luminances)
        crop_list            = [0.0, 0.0, float(working_image.width()), float(working_image.height())]

        self.upsert_image_layer(
            working_image,
            image_file,
            crop_list,
            auto_balance_percent,
            replace_active
        )

        self.recomposite_and_refresh()
        Player.ui_player.play_sound("Alerts/Clicks/Toggle1", speed = 1.1)

    # Drag And Drop Events

    def is_image_file(self, file_path: str) -> bool:
        mime_type = mimetypes.guess_type(file_path)[0]

        if mime_type and mime_type.startswith("image/"):
            return True

        return file_path.lower().endswith(self.image_extensions)

    def has_supported_drop_media(self, event: QDropEvent) -> bool:
        if not self.composition:
            return False

        return any(
            MediaConverter.is_video_file(url.toLocalFile())
            or self.is_image_file(url.toLocalFile())
            for url in event.mimeData().urls()
        )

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

        self.apply_image(loaded_image, replace_active = False)
        event.acceptProposedAction()

    def remove_video(self) -> None:
        self.clear_video_state()
        self.recomposite_and_refresh()

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.install_keybind_filters()

        if self.enable_debug_mode:
            QTimer.singleShot(0, self.log_matrix_layout_debug)
            QTimer.singleShot(1000, self.log_matrix_layout_debug)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        if self.enable_debug_mode:
            QTimer.singleShot(0, self.log_matrix_layout_debug)

    def log_matrix_layout_debug(self) -> None:
        content_hint    = self.content_widget.sizeHint()
        content_minimum = self.content_widget.minimumSize()

        logger.debug(
            "MatrixSegmentEditor layout: window={} content={} hint={} minimum={} content_layout={} "
            "matrix_wrapper={} matrix_bar={} right_column={} margins=({}, {}, {}, {}) "
            "wrapper_spacing={} content_spacing={} DPR={}",
            self.geometry().getRect(),
            self.content_widget.geometry().getRect(),
            (content_hint.width(), content_hint.height()),
            (content_minimum.width(), content_minimum.height()),
            self.content_layout.geometry().getRect(),
            self.matrix_wrapper.geometry().getRect(),
            self.matrix_bar.geometry().getRect(),
            self.right_column_widget.geometry().getRect(),
            self.content_layout.contentsMargins().left(),
            self.content_layout.contentsMargins().top(),
            self.content_layout.contentsMargins().right(),
            self.content_layout.contentsMargins().bottom(),
            self.matrix_wrapper.spacing(),
            self.content_layout.spacing(),
            round(self.devicePixelRatioF(), 3)
        )

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        handled = self.handle_segment_bar_event_filter(
            self.matrix_bar,
            watched,
            event
        )

        if handled is not None:
            return handled

        return super().eventFilter(watched, event)

    # Lifecycle

    def really_close(self) -> None:
        self.hide_keybind_popup()
        self.stop_video_preview()
        self.discard_image_assets()
        self.discard_video_asset()

        worker            = self.video_worker
        self.video_worker = None

        if worker:
            if worker.isRunning():
                worker.requestInterruption()
                worker.wait()

            worker.deleteLater()

        self.stop_drag_loop_sound()
        super().really_close()

    def validate_video_selection(self) -> bool:
        start_raw = self.start_time_textbox.raw_text().strip()
        end_raw   = self.end_time_textbox.raw_text().strip()

        if not start_raw or not end_raw:
            self.apply_button.start_glitch()

            if not start_raw:
                self.start_time_textbox.start_glitch(sound = False)

            if not end_raw:
                self.end_time_textbox.start_glitch(sound = False)

            self.play_disturb_animation()
            return False

        if self.resolve_video_bounds_ms() is None:
            self.apply_button.start_glitch()
            self.start_time_textbox.start_glitch(sound = False)
            self.end_time_textbox.start_glitch(sound = False)
            self.play_disturb_animation()

            return False

        return True

    def on_ok(self) -> None:
        if self.video_data:
            if not self.validate_video_selection():
                return

            self.video_output_transferred = True

        elif not any(level > 0.0 for level in self.composited_levels):
            self.apply_button.start_glitch()
            self.play_disturb_animation()
            
            return

        else:
            self.image_output_transferred = True

        self.hide_keybind_popup()

        super().on_ok()

    def on_cancel(self) -> None:
        self.discard_image_assets()
        self.discard_video_asset()
        self.hide_keybind_popup()

        super().on_cancel()

    def segments(self) -> list[float]:
        return list(self.composited_levels)

    def layers(self) -> list[dict] | None:
        if self.video_data:
            return None

        return SegmentLayers.serialize_layers_for_save(self.layers_data)

    def dragEnterEvent(self, event: QDropEvent) -> None:
        if self.has_supported_drop_media(event):
            super().dragEnterEvent(event)
            return

        event.ignore()

    def dragMoveEvent(self, event: QDropEvent) -> None:
        if self.has_supported_drop_media(event):
            event.acceptProposedAction()
            return

        event.ignore()