from __future__ import annotations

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
from System.Interface import Menu

# Context Menu Controller

class ContextMenuController(QObject):
    cut_requested              = pyqtSignal()
    copy_requested             = pyqtSignal()
    paste_requested            = pyqtSignal()
    dialog_cancelled           = pyqtSignal(str)
    delete_requested           = pyqtSignal()
    paste_at_requested         = pyqtSignal(int)
    context_menu_opened        = pyqtSignal()
    select_all_requested       = pyqtSignal()
    video_popup_requested      = pyqtSignal(int)
    apply_effect_requested     = pyqtSignal(str, dict, list)
    duration_popup_requested   = pyqtSignal()
    segments_popup_requested   = pyqtSignal()
    reset_segments_requested   = pyqtSignal()
    spawn_glyph_at_requested   = pyqtSignal(str, int)
    apply_segments_requested   = pyqtSignal(list, list) 
    brightness_popup_requested = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

    # Context Menu Dispatch

    def open_for_glyphs(
            self,
            global_pos:     QPoint,
            selected_ids:   list[int],
            selected_items: list[object],
            clicked_glyph:  dict,
            composition:    object,
            pan:            float
        ) -> None:

        Player.ui_player.play_sound("Controls/ContextMenu/Open", pan = pan, setting_key = "context_menu_sounds")
        self.context_menu_opened.emit()

        device = Constants.DEVICES[composition.model]

        preview_glyph, segment_count, bpm, model = self.resolve_preview_parameters(
            selected_ids,
            clicked_glyph,
            composition,
            device
        )

        effects, can_show_segments = self.resolve_effect_options(
            selected_ids,
            selected_items,
            composition,
            device
        )

        effect_entries = [
            (
                effect_name,
                [
                    (
                        "Preview",
                        Menu.EffectPreviewWidget(
                            effect_name   = effect_name,
                            config        = config,
                            glyph         = preview_glyph,
                            bpm           = bpm,
                            model         = model,
                            segment_count = segment_count
                        )
                    )
                ]
            )
            for effect_name, config in effects.items()
        ]

        for _, sub_entries in effect_entries:
            preview_widget = sub_entries[0][1]
            preview_widget.apply_requested.connect(
                lambda name, settings: self.apply_effect_requested.emit(name, settings, selected_ids)
            )

        entries = [
            ("Delete",               self.delete_requested.emit),
            ("Copy",                 self.copy_requested.emit),
            ("Paste",                self.paste_requested.emit),
            ("Cut",                  self.cut_requested.emit),
            ("-",                    None),
            ("Change Brightness...", self.brightness_popup_requested.emit),
            ("Change Duration...",   self.duration_popup_requested.emit)
        ]

        if clicked_glyph.get("video"):
            entries.append(("Edit Video...", lambda: self.video_popup_requested.emit(selected_ids[0])))

        if effect_entries:
            entries.append(("-", None))
            entries.append(("Effect", effect_entries))

        if can_show_segments:
            entries.append(("Segments...", self.segments_popup_requested.emit))

        all_tracks_support_segments = all(
            device.can_edit_track_segments(item.track)
            for item in selected_items
        )
        has_custom_segments = any(
            GlyphEffects.is_segment_edited(glyph)
            for glyph_id in selected_ids
            if (glyph := composition.get_glyph(glyph_id)) is not None
        )

        if all_tracks_support_segments and has_custom_segments:
            entries.append(("Reset segments", self.reset_segments_requested.emit))

        menu = Menu.ContextMenu(entries, pan = pan)
        menu.exec(global_pos)
        menu.deleteLater()

    def open_for_empty_area(
            self,
            global_pos:   QPoint,
            track_name:   str | None,
            click_ms:     int,
            has_copied:   bool,
            has_glyphs:   bool,
            pan:          float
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

        Player.ui_player.play_sound("Controls/ContextMenu/Open", pan = pan, setting_key = "context_menu_sounds")
        self.context_menu_opened.emit()

        menu = Menu.ContextMenu(entries, pan = pan)
        menu.exec(global_pos)
        menu.deleteLater()

    # Resolution Helpers

    def resolve_preview_parameters(
            self,
            selected_ids:  list[int],
            clicked_glyph: dict,
            composition:   object,
            device:        object
        ) -> tuple[dict, int, float | int, str]:

        selected_glyphs = [
            glyph
            for glyph_id in selected_ids
            if (glyph := composition.get_glyph(glyph_id)) is not None
        ]

        if not selected_glyphs:
            selected_glyphs = [clicked_glyph]

        def get_glyph_track_segment_count(glyph_dict: dict) -> int:
            count = device.get_track_segment_count(glyph_dict["track"])
            return count if count else 0

        has_unsegmented_glyph = any(
            get_glyph_track_segment_count(glyph_dict) == 0
            for glyph_dict in selected_glyphs
        )

        bpm   = composition.bpm if composition.bpm else 120
        model = composition.model

        if has_unsegmented_glyph:
            unsegmented_glyph = next(
                (
                    glyph_dict
                    for glyph_dict in selected_glyphs
                    if get_glyph_track_segment_count(glyph_dict) == 0
                ),
                clicked_glyph
            )
            return unsegmented_glyph, 1, bpm, model

        segment_counts = [get_glyph_track_segment_count(glyph_dict) for glyph_dict in selected_glyphs]

        if len(set(segment_counts)) == 1:
            return clicked_glyph, segment_counts[0], bpm, model

        clicked_count = get_glyph_track_segment_count(clicked_glyph)

        if clicked_count > 0:
            return clicked_glyph, clicked_count, bpm, model

        return selected_glyphs[0], segment_counts[0], bpm, model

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
            for glyph_id in selected_ids
            if (glyph := composition.get_glyph(glyph_id)) is not None
        ]

        if not glyphs:
            return {}, False

        if any(glyph.get("video") for glyph in glyphs):
            can_show_segments = (
                len(selected_items) == 1 and
                device.is_matrix and
                device.is_master_track(selected_items[0].track)
            )
            return {}, can_show_segments

        has_custom_segments = any(GlyphEffects.is_segment_edited(glyph) for glyph in glyphs)
        first_track         = selected_items[0].track
        same_track          = all(item.track == first_track for item in selected_items)

        if not same_track:
            return GlyphEffects.get_non_segmented_effects(), False

        return GlyphEffects.get_effects_for_track(device, first_track, has_custom_segments)