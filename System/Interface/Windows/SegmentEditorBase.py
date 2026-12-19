from __future__ import annotations

import copy
import uuid

from functools import partial

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QObject
)

from PyQt6.QtWidgets import (
    QWidget,
    QApplication
)

from System.Services import (
    Player,
    SegmentLayers
)

from System.Interface import Widgets

# Editor Helpers

def set_slider_value_silently(
        slider:   Widgets.SliderWithLabel,
        value:    int,
        animated: bool = True
    ) -> None:

    signals_were_blocked = slider.blockSignals(True)

    try:
        slider.setValue(value, animated = animated)

    finally:
        slider.blockSignals(signals_were_blocked)

def register_button_row_keybinds(
        keybind_host: SegmentEditorKeybindMixin,
        bindings:     list[tuple]
    ) -> None:

    for button, key_label, key_codes, callback in bindings:
        if button is None:
            continue

        keybind_host.register_button_keybind(
            button,
            key_label,
            key_codes,
            callback
        )

# Segment Editor Keybind Mixin

class SegmentEditorKeybindMixin:
    def initialize_keybind_system(self) -> None:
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
            partial(Widgets.Popups.keybind_popup.handle_hover, target_widget = button)
        )
        button.hovered_long.connect(
            partial(Widgets.Popups.keybind_popup.handle_long_hover, target_widget = button)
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

        if self.reject_hidden_layer_edit():
            return True

        handler()

        return True

    def handle_segment_bar_event_filter(
            self,
            segment_bar: object,
            watched:     QObject,
            event:       QEvent
        ) -> bool | None:

        if self.handle_editor_key_event(event):
            return True

        if (
            watched is segment_bar
            and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.Wheel)
            and self.reject_hidden_layer_edit()
        ):
            return True

        return None

    def reject_hidden_layer_edit(self, layer_id: str | None = None) -> bool:
        _, layer = self.find_layer_by_id(layer_id or self.active_layer_id)

        if layer is None or bool(layer.get("visible", True)):
            return False

        self.layer_panel.shake_visibility_button(str(layer["id"]))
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

        register_button_row_keybinds(self, bindings)

    def hide_keybind_popup(self) -> None:
        popup = Widgets.Popups.keybind_popup

        if popup.parent() is self:
            popup.release_from_host()

# Shared Layer Host Mixin

class LayerEditorHostMixin:
    def initialize_layer_host(
            self,
            total_count:    int,
            defaults:       list[int]   | None,
            default_levels: list[float] | None,
            default_layers: list[dict]  | None
        ) -> None:

        self.total_segment_count = max(1, total_count)
        self.layers_data         = SegmentLayers.deserialize_layers_from_save(
            default_layers,
            defaults,
            default_levels,
            self.total_segment_count
        )

        self.active_layer_id     = self.layers_data[0]["id"]
        self.composited_levels   = [0.0] * self.total_segment_count

    def get_active_layer(self) -> dict | None:
        for layer in self.layers_data:
            if layer["id"] == self.active_layer_id:
                return layer

        return self.layers_data[0] if self.layers_data else None

    def find_layer_by_id(self, layer_id: str) -> tuple[int, dict | None]:
        for index, layer in enumerate(self.layers_data):
            if layer["id"] == layer_id:
                return index, layer

        return -1, None

    def next_layer_name(self, prefix: str) -> str:
        index          = 1
        existing_names = {str(layer.get("name", "")) for layer in self.layers_data}

        while f"{prefix} {index}" in existing_names:
            index += 1

        return f"{prefix} {index}"

    def select_layer(self, layer_id: str) -> None:
        _, layer = self.find_layer_by_id(layer_id)

        if layer is None:
            return

        self.active_layer_id = layer_id
        self.sync_editor_to_active_layer()

    def add_draw_layer(self) -> None:
        new_layer = SegmentLayers.create_draw_layer(
            self.next_layer_name("Layer"),
            [0.0] * self.total_segment_count
        )

        self.layers_data.insert(0, new_layer)
        self.active_layer_id = new_layer["id"]
        self.recomposite_and_refresh()

        Player.ui_player.play_sound("Alerts/Clicks/Toggle1", speed = 1.1)

    def on_layer_duplicated(
            self,
            source_layer: dict,
            cloned_layer: dict
        ) -> None:

        pass

    def on_layer_deleted(self, layer_id: str) -> None:
        pass

    def duplicate_active_layer(self) -> None:
        index, active_layer = self.find_layer_by_id(self.active_layer_id)

        if active_layer is None or self.reject_hidden_layer_edit():
            return

        cloned         = copy.deepcopy(active_layer)
        cloned["id"]   = uuid.uuid4().hex[:8]
        cloned["name"] = f"{active_layer['name']} copy"

        self.layers_data.insert(index, cloned)
        self.on_layer_duplicated(active_layer, cloned)

        self.active_layer_id = cloned["id"]
        self.recomposite_and_refresh()

        Player.ui_player.play_sound("Alerts/Clicks/Toggle1", speed = 1.15)

    def move_active_layer(self, direction: int) -> None:
        if self.reject_hidden_layer_edit():
            return

        index, _ = self.find_layer_by_id(self.active_layer_id)

        if index < 0:
            return

        target_index = index + direction

        if not (0 <= target_index < len(self.layers_data)):
            Player.ui_player.play_sound("Alerts/Deny")
            return

        self.layers_data[index], self.layers_data[target_index] = (
            self.layers_data[target_index],
            self.layers_data[index]
        )

        self.recomposite_and_refresh()

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = 1.1 if direction < 0 else 0.9
        )

    def toggle_layer_visibility(self, layer_id: str) -> None:
        _, layer = self.find_layer_by_id(layer_id)

        if layer is None:
            return

        layer["visible"] = not bool(layer.get("visible", True))
        self.recomposite_and_refresh()

        Player.ui_player.play_sound(
            name  = "Alerts/Clicks/Toggle3",
            speed = 1.1 if layer["visible"] else 0.85
        )
    
    def delete_layer(self, layer_id: str) -> None:
        if self.reject_hidden_layer_edit(layer_id):
            return

        if len(self.layers_data) <= 1:
            Player.ui_player.play_sound("Alerts/Deny")
            return

        index, _ = self.find_layer_by_id(layer_id)

        if index < 0:
            return

        self.layers_data.pop(index)
        self.on_layer_deleted(layer_id)

        if self.active_layer_id == layer_id:
            next_index           = min(index, len(self.layers_data) - 1)
            self.active_layer_id = self.layers_data[next_index]["id"]

        self.recomposite_and_refresh()

        Player.ui_player.play_sound("Alerts/Clicks/Toggle3", speed = 0.8)
    
    def on_layer_opacity_changed(self, opacity: int) -> None:
        layer = self.get_active_layer()

        if layer is None:
            return

        if self.reject_hidden_layer_edit():
            self.layer_panel.sync_active_controls(layer)
            return

        layer["opacity"] = int(opacity)
        self.recomposite_layers()
        self.layer_panel.refresh(self.layers_data, self.active_layer_id)

    def on_layer_blend_changed(self, blend_mode: str) -> None:
        layer = self.get_active_layer()

        if layer is None:
            return

        if self.reject_hidden_layer_edit():
            self.layer_panel.sync_active_controls(layer)
            return

        layer["blend_mode"] = str(blend_mode)
        self.recomposite_layers()

    def recomposite_and_refresh(self) -> None:
        self.recomposite_layers()
        self.sync_editor_to_active_layer()

    def apply_brush_brightness_to_bar(
            self,
            segment_bar: object,
            value:       int
        ) -> None:

        if self.reject_hidden_layer_edit():
            set_slider_value_silently(
                self.brush_slider,
                int(round(segment_bar.brush_level * 100)),
                animated = False
            )

            return

        segment_bar.set_brush_level(value / 100.0)

    def update_common_action_buttons_state(
            self,
            levels:          list[float],
            transform_rows:  list[tuple[Widgets.ButtonRow, tuple[str, ...]]]
        ) -> None:

        all_enabled  = all(level >= 0.999 for level in levels)
        all_disabled = all(level <= 0.001 for level in levels)
        has_active   = not all_disabled

        enable_all_button  = self.upper_button_row.get_button("Enable all")
        disable_all_button = self.upper_button_row.get_button("Disable all")
        invert_button      = self.upper_button_row.get_button("Invert")

        if enable_all_button is not None:
            enable_all_button.setEnabled(not all_enabled)

        if disable_all_button is not None:
            disable_all_button.setEnabled(not all_disabled)

        if invert_button is not None:
            invert_button.setEnabled(True)

        for button_row, labels in transform_rows:
            for label in labels:
                button = button_row.get_button(label)

                if button is not None:
                    button.setEnabled(has_active)