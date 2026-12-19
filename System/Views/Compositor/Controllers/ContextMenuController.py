from __future__ import annotations

import random

from PyQt6.QtCore import (
    QPoint,
    QObject,
    pyqtSignal
)

from System.Services import (
    Player,
    GlyphEffects
)

from System.Common import Constants

from System.Interface import (
    Menu,
    Windows
)

class ContextMenuController(QObject):
    cut_requested              = pyqtSignal()
    copy_requested             = pyqtSignal()
    paste_requested            = pyqtSignal()
    dialog_cancelled           = pyqtSignal(str)
    delete_requested           = pyqtSignal()
    paste_at_requested         = pyqtSignal(int)
    context_menu_opened        = pyqtSignal()
    select_all_requested       = pyqtSignal()
    apply_effect_requested     = pyqtSignal(str, dict, list)
    duration_popup_requested   = pyqtSignal()
    segments_popup_requested   = pyqtSignal()
    reset_segments_requested   = pyqtSignal()
    spawn_glyph_at_requested   = pyqtSignal(str, int)
    apply_segments_requested   = pyqtSignal(list, list, object)
    brightness_popup_requested = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.view_reference = None

    def set_view(self, view_widget: object) -> None:
        self.view_reference = view_widget

        self.brightness_popup_requested.connect(self.request_brightness_popup)
        self.duration_popup_requested.connect(self.request_duration_popup)
        self.segments_popup_requested.connect(self.request_segments_popup)

    # Popups Handling

    def selection_has_keyframes(self) -> bool:
        if self.view_reference is None:
            return False

        return any(
            item.keyframes
            for item in self.view_reference.glyph_controller.get_selected_glyph_items()
        )

    def request_brightness_popup(self) -> None:
        if self.view_reference is None or self.selection_has_keyframes():
            return

        dialog = Windows.DialogInputWindow(
            "Brightness",
            "Percent",
            1,
            100
        )

        if not dialog.exec():
            self.dialog_cancelled.emit("brightness")
            return

        self.view_reference.glyph_edit_controller.modify_selected_glyphs(
            "brightness",
            dialog.get_text(),
            self.view_reference.playback_manager.duration_ms
        )

    def request_duration_popup(self) -> None:
        if self.view_reference is None:
            return

        dialog = Windows.DialogInputWindow(
            "Duration",
            "Duration (ms)",
            1,
            10000
        )

        if not dialog.exec():
            self.dialog_cancelled.emit("duration")
            return

        self.view_reference.glyph_edit_controller.modify_selected_glyphs(
            "duration",
            dialog.get_text(),
            self.view_reference.playback_manager.duration_ms
        )

    def play_segments_warning(
            self,
            message:            str,
            attach_to_selected: bool = False
        ) -> None:

        Player.ui_player.play_sound(
            name     = f"Alerts/Warnings/Warning{random.randint(1, 4)}",
            lock_tag = "warning_segments"
        )

        self.view_reference.display_tooltip(message, attach_to_selected = attach_to_selected)

    def validate_segments_selection(
            self,
            selected_identifiers: list[int],
            composition:          object,
            device:               object
        ) -> list[dict] | None:

        if not selected_identifiers:
            self.play_segments_warning("No glyphs selected.")
            return None

        glyphs = [
            glyph
            for glyph_identifier in selected_identifiers
            if (glyph := composition.get_glyph(glyph_identifier)) is not None
        ]

        if not glyphs:
            return None

        if any(not device.can_edit_track_segments(glyph["track"]) for glyph in glyphs):
            message = (
                "Selected glyph does not support segments."
                if len(glyphs) == 1
                else "Selection contains non-segmented glyphs."
            )

            self.play_segments_warning(message, attach_to_selected = True)
            
            return None

        first_track = glyphs[0]["track"]

        if any(glyph["track"] != first_track for glyph in glyphs):
            self.play_segments_warning("Selected glyphs must be on the same track.", attach_to_selected = True)
            return None

        return glyphs

    @staticmethod
    def create_segments_popup(
            device:      object,
            first_glyph: dict,
            track_count: int,
            composition: object
        ) -> Windows.MatrixSegmentEditor | Windows.SegmentEditor:

        if device.is_matrix_master_track(first_glyph["track"]):
            return Windows.MatrixSegmentEditor(
                "Segments",
                device,
                first_glyph.get("segments"),
                first_glyph.get("segment_levels"),
                composition    = composition,
                video_data     = first_glyph.get("video"),
                default_layers = first_glyph.get("segment_layers")
            )

        return Windows.SegmentEditor(
            "Segments",
            track_count,
            first_glyph.get("segments"),
            first_glyph.get("segment_levels"),
            default_layers = first_glyph.get("segment_layers")
        )

    def handle_segments_popup_result(
            self,
            popup:                Windows.MatrixSegmentEditor | Windows.SegmentEditor,
            selected_identifiers: list[int]
        ) -> None:

        if not popup.exec():
            if isinstance(popup, Windows.MatrixSegmentEditor):
                popup.discard_video_asset()

            self.dialog_cancelled.emit("segments")
            return

        if isinstance(popup, Windows.MatrixSegmentEditor):
            selected_video = popup.selected_video_data()

            if selected_video:
                video_data, settings = selected_video

                self.view_reference.glyph_edit_controller.update_video_glyph(
                    selected_identifiers[0],
                    settings,
                    self.view_reference.playback_manager.duration_ms,
                    video_data = video_data
                )

                return

        segment_layers = (
            popup.layers()
            if isinstance(popup, (Windows.SegmentEditor, Windows.MatrixSegmentEditor))
            else None
        )

        self.apply_segments_requested.emit(
            selected_identifiers,
            popup.segments(),
            segment_layers
        )

    def request_segments_popup(self) -> None:
        if self.view_reference is None or not self.view_reference.composition:
            return

        composition          = self.view_reference.composition
        device               = Constants.DEVICES[composition.model]
        selected_items       = self.view_reference.glyph_controller.get_selected_glyph_items()
        selected_identifiers = [item.glyph_id for item in selected_items]
        glyphs               = self.validate_segments_selection(selected_identifiers, composition, device)

        if not glyphs:
            return

        first_glyph = glyphs[0]
        track_count = device.get_track_segment_count(first_glyph["track"])

        if not track_count:
            return

        popup = self.create_segments_popup(
            device,
            first_glyph,
            track_count,
            composition
        )
        self.handle_segments_popup_result(popup, selected_identifiers)

    # Context Menu Dispatch

    def play_open_menu_feedback(self, pan: float) -> None:
        Player.ui_player.play_sound(
            name        = "Controls/ContextMenu/Open",
            pan         = pan,
            setting_key = "context_menu_sounds"
        )
        
        self.context_menu_opened.emit()

    @staticmethod
    def show_context_menu(
            entries:         list,
            global_position: QPoint,
            pan:             float
        ) -> None:

        menu = Menu.ContextMenu(entries, pan = pan)
        menu.exec(global_position)
        menu.deleteLater()

    def create_effect_preview_entries(
            self,
            effect_name:          str,
            configuration:        dict,
            selected_identifiers: list[int],
            clicked_glyph:        dict,
            composition:          object,
            device:               object
        ) -> list[tuple[str, Menu.EffectPreviewWidget]]:

        preview_glyph, segment_count, bpm, model = self.resolve_preview_parameters(
            selected_identifiers,
            clicked_glyph,
            composition,
            device
        )

        preview_widget = Menu.EffectPreviewWidget(
            effect_name   = effect_name,
            config        = configuration,
            glyph         = preview_glyph,
            bpm           = bpm,
            model         = model,
            segment_count = segment_count
        )

        preview_widget.apply_requested.connect(lambda name, settings: self.apply_effect_requested.emit(name, settings, selected_identifiers))

        return [("Preview", preview_widget)]

    def build_effect_entries(
            self,
            effects:              dict,
            selected_identifiers: list[int],
            clicked_glyph:        dict,
            composition:          object,
            device:               object
        ) -> list:

        return [
            (
                effect_name,
                Menu.LazySubmenu(
                    lambda effect_name = effect_name, configuration = configuration: self.create_effect_preview_entries(
                        effect_name,
                        configuration,
                        selected_identifiers,
                        clicked_glyph,
                        composition,
                        device
                    )
                )
            )
            for effect_name, configuration in effects.items()
        ]

    @staticmethod
    def can_reset_selected_segments(
            selected_identifiers: list[int],
            selected_items:       list[object],
            composition:          object,
            device:               object
        ) -> bool:

        if not selected_items:
            return False

        same_track = all(item.track == selected_items[0].track for item in selected_items)

        if not same_track:
            return False

        if not all(device.can_edit_track_segments(item.track) for item in selected_items):
            return False

        return any(
            GlyphEffects.is_segment_edited(glyph)
            for glyph_identifier in selected_identifiers
            if (glyph := composition.get_glyph(glyph_identifier)) is not None
        )

    def open_for_glyphs(
            self,
            global_pos:     QPoint,
            selected_ids:   list[int],
            selected_items: list[object],
            clicked_glyph:  dict,
            composition:    object,
            pan:            float
        ) -> None:

        self.play_open_menu_feedback(pan)

        device                     = Constants.DEVICES[composition.model]
        effects, can_show_segments = self.resolve_effect_options(
            selected_ids,
            selected_items,
            composition,
            device
        )

        effect_entries = self.build_effect_entries(
            effects,
            selected_ids,
            clicked_glyph,
            composition,
            device
        )

        entries = [
            ("Delete", self.delete_requested.emit),
            ("Copy",   self.copy_requested.emit),
            ("Paste",  self.paste_requested.emit),
            ("Cut",    self.cut_requested.emit),
            ("-",      None)
        ]

        if not any(item.keyframes for item in selected_items):
            entries.append(("Change Brightness...", self.brightness_popup_requested.emit))

        entries.append(("Change Duration...", self.duration_popup_requested.emit))

        if effect_entries:
            entries.append(("-", None))
            entries.append(("Effect", effect_entries))

        if can_show_segments:
            entries.append(("Segments...", self.segments_popup_requested.emit))

        if self.can_reset_selected_segments(
            selected_ids,
            selected_items,
            composition,
            device
        ):
            entries.append(("Reset segments", self.reset_segments_requested.emit))

        self.show_context_menu(entries, global_pos, pan)

    def open_for_empty_area(
            self,
            global_pos: QPoint,
            track_name: str | None,
            click_ms:   int,
            has_copied: bool,
            has_glyphs: bool,
            pan:        float
        ) -> None:

        entries = []

        if has_copied:
            entries.append(("Paste here", lambda: self.paste_at_requested.emit(click_ms)))

        if track_name is not None:
            entries.append(("Add glyph here", lambda: self.spawn_glyph_at_requested.emit(track_name, click_ms)))

        if has_glyphs:
            if entries:
                entries.append(("-", None))

            entries.append(("Select all", self.select_all_requested.emit))

        if not entries:
            return

        self.play_open_menu_feedback(pan)
        self.show_context_menu(entries, global_pos, pan)

    # Resolution Helpers

    @staticmethod
    def get_glyph_track_segment_count(device: object, glyph_data: dict) -> int:
        count = device.get_track_segment_count(glyph_data["track"])
        return count if count else 0

    def resolve_preview_parameters(
            self,
            selected_ids:  list[int],
            clicked_glyph: dict,
            composition:   object,
            device:        object
        ) -> tuple[dict, int, float | int, str]:

        selected_glyphs = [
            glyph
            for glyph_identifier in selected_ids
            if (glyph := composition.get_glyph(glyph_identifier)) is not None
        ]

        if not selected_glyphs:
            selected_glyphs = [clicked_glyph]

        bpm   = composition.bpm if composition.bpm else 120
        model = composition.model

        unsegmented_glyph = next(
            (
                glyph_data
                for glyph_data in selected_glyphs
                if self.get_glyph_track_segment_count(device, glyph_data) == 0
            ),
            None
        )

        if unsegmented_glyph is not None:
            return unsegmented_glyph, 1, bpm, model

        segment_counts = [
            self.get_glyph_track_segment_count(device, glyph_data)
            for glyph_data in selected_glyphs
        ]

        if len(set(segment_counts)) == 1:
            return clicked_glyph, segment_counts[0], bpm, model

        clicked_count = self.get_glyph_track_segment_count(device, clicked_glyph)

        if clicked_count > 0:
            return clicked_glyph, clicked_count, bpm, model

        return selected_glyphs[0], segment_counts[0], bpm, model

    @staticmethod
    def intersect_track_effects(device: object, track_segments: dict[str, bool]) -> dict:
        track_effects = [
            GlyphEffects.get_effects_for_track(
                device,
                track,
                has_custom_segments = track_segments[track]
            )[0]
            for track in track_segments
        ]

        if not track_effects:
            return {}

        common_effects = dict(track_effects[0])

        for available_effects in track_effects[1:]:
            common_effects = {
                name: configuration
                for name, configuration in common_effects.items()
                if name in available_effects
            }

        return common_effects

    def resolve_effect_options(
            self,
            selected_ids:   list[int],
            selected_items: list[object],
            composition:    object,
            device:         object
        ) -> tuple[dict, bool]:

        if not selected_ids or not selected_items:
            return {}, False

        glyphs = [
            glyph
            for glyph_identifier in selected_ids
            if (glyph := composition.get_glyph(glyph_identifier)) is not None
        ]

        if not glyphs:
            return {}, False

        if any(glyph.get("video") for glyph in glyphs):
            can_show_segments = (
                len(selected_items) == 1 and
                device.is_matrix_master_track(selected_items[0].track)
            )
            
            return {}, can_show_segments

        track_segments = {}

        for glyph in glyphs:
            track                 = glyph["track"]
            track_segments[track] = (
                track_segments.get(track, False) or
                GlyphEffects.is_segment_edited(glyph)
            )

        first_track = selected_items[0].track
        same_track  = all(item.track == first_track for item in selected_items)

        if not same_track:
            return self.intersect_track_effects(device, track_segments), False

        has_custom_segments = any(track_segments.values())

        return GlyphEffects.get_effects_for_track(device, first_track, has_custom_segments)