from __future__ import annotations

from functools import partial

from PyQt6.QtGui import (
    QShowEvent,
    QGuiApplication
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QObject
)

from PyQt6.QtWidgets import QWidget

from System.Services  import SegmentLayers
from System.Interface import Widgets

from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

from System.Interface.Windows.SegmentEditorBase import (
    LayerEditorHostMixin,
    SegmentEditorKeybindMixin,
    register_button_row_keybinds
)

# Segment Editor

class SegmentEditor(LayerEditorHostMixin, SegmentEditorKeybindMixin, FloatingWindowGPU):
    def __init__(
            self,
            title:          str,
            segment_number: int         | None = None,
            defaults:       list[int]   | None = None,
            default_levels: list[float] | None = None,
            parent:         QWidget     | None = None,
            default_layers: list[dict]  | None = None
        ) -> None:

        super().__init__(
            title,
            parent      = parent,
            margin      = 100,
            enable_tilt = False
        )

        self.is_updating_state = False

        self.initialize_keybind_system()

        total_count = max(1, int(segment_number or 1))
        self.initialize_layer_host(
            total_count,
            defaults,
            default_levels,
            default_layers
        )

        self.setup_user_interface(
            total_count,
            defaults,
            default_levels
        )
        self.fit_layer_list_height()
        self.recomposite_and_refresh()
        self.update_action_buttons_state()
        self.adjustSize()

    # Setup

    def setup_user_interface(
            self,
            total_count:    int,
            defaults:       list[int]   | None,
            default_levels: list[float] | None
        ) -> None:

        panel_width_px = 620

        self.segmented_bar = Widgets.SegmentedBar(
            total_count,
            defaults,
            default_levels
        )

        self.segmented_bar.setMinimumWidth(panel_width_px)
        self.segmented_bar.segment_changed.connect(self.on_draw_bar_changed)

        self.setup_layer_panel(panel_width_px)

        self.brush_slider = Widgets.SliderWithLabel(
            "Segment brightness (%)",
            5,
            100,
            100
        )

        self.brush_slider.valueChanged.connect(self.on_brush_brightness_changed)

        lower_button_row = self.setup_action_buttons()

        self.content_layout.addWidget(self.segmented_bar)
        self.content_layout.addWidget(self.brush_slider)
        self.content_layout.addLayout(self.upper_button_row)
        self.content_layout.addLayout(self.transform_button_row)
        self.content_layout.addWidget(self.layer_panel)
        self.content_layout.addLayout(lower_button_row)

        self.setup_keybind_shortcuts(lower_button_row)

    def setup_layer_panel(self, panel_width_px: int) -> None:
        self.layer_panel = Widgets.LayerPanelWidget(
            allow_text      = False,
            allow_image     = False,
            allow_crop      = False,
            scrollable_list = True,
            panel_width     = panel_width_px,
            parent          = self
        )

        self.layer_panel.setFixedWidth(panel_width_px)

        self.layer_panel.layer_selected.connect(self.select_layer)
        self.layer_panel.add_draw_clicked.connect(self.add_draw_layer)
        self.layer_panel.duplicate_clicked.connect(self.duplicate_active_layer)
        self.layer_panel.move_up_clicked.connect(partial(self.move_active_layer, -1))
        self.layer_panel.move_down_clicked.connect(partial(self.move_active_layer, 1))
        self.layer_panel.visibility_toggled.connect(self.toggle_layer_visibility)
        self.layer_panel.delete_requested.connect(self.delete_layer)
        self.layer_panel.opacity_changed.connect(self.on_layer_opacity_changed)
        self.layer_panel.blend_changed.connect(self.on_layer_blend_changed)

    def setup_action_buttons(self) -> Widgets.ButtonRow:
        self.upper_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Enable all",  self.segmented_bar.enable_all),
                (Widgets.ButtonWithOutline, "Disable all", self.segmented_bar.disable_all),
                (Widgets.ButtonWithOutline, "Zebra",       self.segmented_bar.zebra),
                (Widgets.ButtonWithOutline, "Invert",      self.segmented_bar.invert)
            ],
            button_width = 140
        )

        self.transform_button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Shift -", partial(self.segmented_bar.shift_segments, -1)),
                (Widgets.ButtonWithOutline, "Shift +", partial(self.segmented_bar.shift_segments, 1)),
                (Widgets.ButtonWithOutline, "Scale -", partial(self.segmented_bar.scale_segments, -1)),
                (Widgets.ButtonWithOutline, "Scale +", partial(self.segmented_bar.scale_segments, 1))
            ],
            button_width = 140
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

        return lower_button_row

    def setup_keybind_shortcuts(self, lower_button_row: Widgets.ButtonRow) -> None:
        self.register_common_segment_keybinds(
            self.segmented_bar,
            self.upper_button_row,
            lower_button_row
        )

        extra_bindings = [
            (self.transform_button_row.get_button("Shift -"), "Left",  (Qt.Key.Key_Left,),                   partial(self.segmented_bar.shift_segments, -1)),
            (self.transform_button_row.get_button("Shift +"), "Right", (Qt.Key.Key_Right,),                  partial(self.segmented_bar.shift_segments, 1)),
            (self.transform_button_row.get_button("Scale -"), "-",     (Qt.Key.Key_Minus,),                  partial(self.segmented_bar.scale_segments, -1)),
            (self.transform_button_row.get_button("Scale +"), "+",     (Qt.Key.Key_Equal, Qt.Key.Key_Plus), partial(self.segmented_bar.scale_segments, 1))
        ]

        register_button_row_keybinds(self, extra_bindings)

    def fit_layer_list_height(self) -> None:
        screen           = self.screen() or QGuiApplication.primaryScreen()
        available_height = screen.availableGeometry().height() if screen else 900
        target_height    = max(96, min(170, available_height - 620))

        self.layer_panel.set_list_height(target_height)

    # Action Buttons State

    def update_action_buttons_state(self) -> None:
        active_layer = self.get_active_layer()
        levels       = active_layer["levels"] if active_layer is not None else self.segmented_bar.levels

        self.update_common_action_buttons_state(
            levels,
            [(self.transform_button_row, ("Shift -", "Shift +", "Scale -", "Scale +"))]
        )

    # Layer Compositing

    def recomposite_layers(self) -> None:
        composited = [0.0] * self.total_segment_count

        for layer in reversed(self.layers_data):
            if not layer.get("visible", True):
                continue

            composited = SegmentLayers.blend_layer_levels(
                composited,
                layer["levels"],
                int(layer.get("opacity", 100)),
                str(layer.get("blend_mode", "normal"))
            )

        self.composited_levels = composited
        self.segmented_bar.set_display_levels(composited)
        self.update_action_buttons_state()

    def sync_editor_to_active_layer(self) -> None:
        if self.is_updating_state:
            return

        self.is_updating_state = True

        try:
            active_layer = self.get_active_layer()

            if active_layer is not None:
                self.segmented_bar.set_interactive(bool(active_layer.get("visible", True)))
                self.segmented_bar.set_editable_levels(active_layer["levels"], emit = False)

            else:
                self.segmented_bar.set_interactive(False)

            self.layer_panel.refresh(self.layers_data, self.active_layer_id)
            self.update_action_buttons_state()

        finally:
            self.is_updating_state = False

    def on_draw_bar_changed(self) -> None:
        active_layer = self.get_active_layer()

        if active_layer is None:
            return

        if self.reject_hidden_layer_edit():
            self.segmented_bar.set_editable_levels(active_layer["levels"], emit = False)
            return

        active_layer["levels"] = list(self.segmented_bar.levels)
        self.recomposite_layers()

    # Events

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.install_keybind_filters()

    def eventFilter(
            self,
            watched: QObject,
            event:   QEvent
        ) -> bool:

        handled = self.handle_segment_bar_event_filter(
            self.segmented_bar,
            watched,
            event
        )

        if handled is not None:
            return handled

        return super().eventFilter(watched, event)

    # Actions

    def on_brush_brightness_changed(self, value: int) -> None:
        self.apply_brush_brightness_to_bar(self.segmented_bar, value)

    def on_ok(self) -> None:
        if not any(level > 0.0 for level in self.composited_levels):
            self.apply_button.start_glitch()
            self.play_disturb_animation()
            return

        self.hide_keybind_popup()
        super().on_ok()

    def on_cancel(self) -> None:
        self.hide_keybind_popup()
        super().on_cancel()

    def segments(self) -> list[float]:
        return list(self.composited_levels)

    def layers(self) -> list[dict]:
        return SegmentLayers.serialize_layers_for_save(self.layers_data)