from __future__ import annotations

import copy

from System.Common   import Constants
from System.Services import GlyphEffects

# Base Action

class BaseAction:
    def is_noop(self) -> bool:
        return False

# Modifications

class ActionModify(BaseAction):
    FIELDS = [
        {
            "key":      "video",
            "label":    lambda glyph: "video",
            "template": "updating video"
        },
        {
            "key":      "track",
            "label":    lambda glyph: f"track {glyph['track']}",
            "template": "moving from {before} to {after}"
        },
        {
            "key":      "segments",
            "label":    lambda glyph: "segments",
            "template": "setting segments from {before} to {after}"
        },
        {
            "key":      "segment_levels",
            "label":    lambda glyph: "custom levels" if glyph.get("segment_levels") else "full brightness",
            "template": "setting segment brightness from {before} to {after}"
        },
        {
            "key":      "effect",
            "label":    lambda glyph: f"{glyph['effect']['name']} effect" if glyph.get("effect") else "no effect",
            "template": "setting effect from {before} to {after}"
        },
        {
            "key":      "duration",
            "label":    lambda glyph: f"{glyph['duration']}ms",
            "template": "setting duration from {before} to {after}"
        },
        {
            "key":      "brightness",
            "label":    lambda glyph: f"{glyph.get('brightness', 0)}%",
            "template": "setting brightness from {before} to {after}"
        },
        {
            "key":      "start",
            "label":    lambda glyph: f"{glyph['start']}ms",
            "template": "move from {before} to {after}"
        }
    ]

    def __init__(
            self,
            controller:   object,
            before_state: dict[int, dict],
            after_state:  dict[int, dict]
        ) -> None:

        self.controller           = controller
        self.composition          = controller.composition
        self.glyphs_before_modify = copy.deepcopy(before_state)
        self.glyphs_after_modify  = copy.deepcopy(after_state)

    # Description

    def is_matrix_image_glyph(self, glyph: dict) -> bool:
        if not glyph:
            return False

        device = Constants.DEVICES.get(self.composition.model)

        if not device or not device.is_matrix:
            return False

        return device.is_master_track(glyph["track"])

    def describe_video_change(
            self,
            glyph_before: dict,
            glyph_after:  dict
        ) -> str:

        video_before = glyph_before.get("video")
        video_after  = glyph_after.get("video")

        if not video_before and video_after:
            return "adding video"

        if video_before and not video_after:
            if "segments" in glyph_after:
                return "replacing video with image"

            return "removing video"

        if video_before.get("frames_file") != video_after.get("frames_file"):
            return "replacing video"

        return "updating video"

    def format_segments_label(self, glyph: dict) -> str:
        segments = glyph.get("segments")

        if segments is None:
            return "all"

        if not segments:
            return "none"

        if len(segments) > 12:
            return f"{len(segments)} segments"

        return ", ".join(str(segment_index + 1) for segment_index in segments)

    def describe_segments_change(
            self,
            glyph_before: dict,
            glyph_after:  dict
        ) -> str:

        if self.is_matrix_image_glyph(glyph_before) or self.is_matrix_image_glyph(glyph_after):
            has_before = "segments" in glyph_before
            has_after  = "segments" in glyph_after

            if not has_before and has_after:
                return "adding image"

            if has_before and not has_after:
                return "removing image"

            return "replacing image"

        label_before = self.format_segments_label(glyph_before)
        label_after  = self.format_segments_label(glyph_after)

        return f"setting segments from {label_before} to {label_after}"

    def get_description(self) -> str:
        before_glyphs = self.glyphs_before_modify
        after_glyphs  = self.glyphs_after_modify
        all_glyph_ids = set(before_glyphs) | set(after_glyphs)

        if not all_glyph_ids:
            return "nothing"

        target_glyph_id = next(
            (glyph_id for glyph_id in all_glyph_ids if before_glyphs.get(glyph_id) != after_glyphs.get(glyph_id)),
            next(iter(all_glyph_ids))
        )

        glyph_before = before_glyphs.get(target_glyph_id) or {}
        glyph_after  = after_glyphs.get(target_glyph_id) or {}

        for field in self.FIELDS:
            key          = field["key"]
            value_before = glyph_before.get(key)
            value_after  = glyph_after.get(key)

            if value_before == value_after:
                continue

            if key == "video":
                return self.describe_video_change(glyph_before, glyph_after)

            if key == "segments":
                return self.describe_segments_change(glyph_before, glyph_after)

            if key == "segment_levels" and (self.is_matrix_image_glyph(glyph_before) or self.is_matrix_image_glyph(glyph_after)):
                return "updating image"

            label_before = field["label"](glyph_before)
            label_after  = field["label"](glyph_after)

            if key == "effect" and label_before == label_after:
                return "effect modify"

            return field["template"].format(before = label_before, after = label_after)

        return "nothing"

    def is_noop(self) -> bool:
        return self.glyphs_before_modify == self.glyphs_after_modify

    # Execution

    def refresh_video_caches(self, target_state: dict[int, dict]) -> bool:
        has_video_changes = False

        for glyph_id, glyph_data in target_state.items():
            before_data = self.glyphs_before_modify.get(glyph_id) or {}
            after_data  = self.glyphs_after_modify.get(glyph_id) or {}

            video_changed    = before_data.get("video") != after_data.get("video")
            duration_changed = before_data.get("duration") != after_data.get("duration")

            if video_changed or (duration_changed and ("video" in glyph_data or "video" in before_data)):
                self.composition.cached_video_effects.pop(glyph_id, None)
                self.composition.video_event_starts.pop(glyph_id, None)
                has_video_changes = True

        return has_video_changes

    def undo(self) -> None:
        self.composition.start_batching()
        has_video_changes = self.refresh_video_caches(self.glyphs_before_modify)

        try:
            self.composition.update_bunch_of_glyphs(copy.deepcopy(self.glyphs_before_modify))
            self.controller.scene_rect_requested.emit()
            self.controller.update_glyphs(self.glyphs_before_modify, animate_movement = True)
            self.controller.elements_changed.emit()
            self.controller.refresh_all_occlusion()

        finally:
            self.composition.stop_batching()

        if has_video_changes:
            self.composition.syncer.full_load(self.composition.glyphs)

    def redo(self) -> None:
        self.composition.start_batching()
        has_video_changes = self.refresh_video_caches(self.glyphs_after_modify)

        try:
            self.composition.update_bunch_of_glyphs(copy.deepcopy(self.glyphs_after_modify))
            self.controller.scene_rect_requested.emit()
            self.controller.update_glyphs(self.glyphs_after_modify, animate_movement = True)
            self.controller.elements_changed.emit()
            self.controller.refresh_all_occlusion()

        finally:
            self.composition.stop_batching()

        if has_video_changes:
            self.composition.syncer.full_load(self.composition.glyphs)

    def get_affected_glyphs(self, is_undo: bool) -> list[dict]:
        changed = [
            (self.glyphs_before_modify[glyph_id] if is_undo else self.glyphs_after_modify[glyph_id])
            for glyph_id in (set(self.glyphs_before_modify) & set(self.glyphs_after_modify))
            if self.glyphs_before_modify[glyph_id] != self.glyphs_after_modify[glyph_id]
        ]

        if changed:
            return changed

        source = self.glyphs_before_modify if is_undo else self.glyphs_after_modify

        return list(source.values())

# Additions

class ActionAdd(BaseAction):
    def __init__(
            self,
            controller:   object,
            added_glyphs: dict[int, dict]
        ) -> None:

        self.controller   = controller
        self.composition  = controller.composition
        self.added_glyphs = copy.deepcopy(added_glyphs)

    def get_description(self) -> str:
        count = len(self.added_glyphs)

        return f"addition of {count} glyph{'s' if count != 1 else ''}"

    def undo(self) -> None:
        for glyph_id in self.added_glyphs:
            item = self.controller.glyph_items.get(glyph_id)

            if item:
                item.prepare_for_despawn()

        self.controller.delete_glyphs(list(self.added_glyphs.keys()), push_undo = False)

    def redo(self) -> None:
        self.composition.start_batching()

        try:
            self.composition.update_bunch_of_glyphs(copy.deepcopy(self.added_glyphs))
            self.controller.create_glyph_items(list(self.added_glyphs.keys()), reset_selection = True)
            self.controller.elements_changed.emit()

        finally:
            self.composition.stop_batching()

    def get_affected_glyphs(self, is_undo: bool) -> list[dict]:
        return list(self.added_glyphs.values())

# Deletions

class ActionDelete(BaseAction):
    def __init__(
            self,
            controller:     object,
            deleted_glyphs: dict[int, dict]
        ) -> None:

        self.controller     = controller
        self.composition    = controller.composition
        self.deleted_glyphs = copy.deepcopy(deleted_glyphs)

    def get_description(self) -> str:
        count = len(self.deleted_glyphs)

        return f"deletion of {count} glyph{'s' if count != 1 else ''}"

    def undo(self) -> None:
        self.composition.start_batching()

        try:
            self.composition.update_bunch_of_glyphs(copy.deepcopy(self.deleted_glyphs))
            self.controller.create_glyph_items(list(self.deleted_glyphs.keys()), reset_selection = True)
            self.controller.elements_changed.emit()

        finally:
            self.composition.stop_batching()

    def redo(self) -> None:
        self.controller.delete_glyphs(list(self.deleted_glyphs.keys()), push_undo = False)

    def get_affected_glyphs(self, is_undo: bool) -> list[dict]:
        return list(self.deleted_glyphs.values())

# Keyframe Edits

class EditFadeKeyframesCommand(BaseAction):
    def __init__(
            self,
            controller:     object,
            mutations_data: dict[int, tuple[list[tuple[float, int]], list[tuple[float, int]]]] | int,
            old_keyframes:  list[tuple[float, int]] | None = None,
            new_keyframes:  list[tuple[float, int]] | None = None
        ) -> None:

        self.controller  = controller
        self.composition = controller.composition

        if isinstance(mutations_data, int):
            self.mutations = {
                mutations_data: (
                    copy.deepcopy(old_keyframes),
                    copy.deepcopy(new_keyframes)
                )
            }

        else:
            self.mutations = copy.deepcopy(mutations_data)

    def undo(self) -> None:
        self.composition.start_batching()

        try:
            for glyph_identifier, (old_keyframes, _) in self.mutations.items():
                self.apply_glyph_keyframes(glyph_identifier, old_keyframes)

            self.controller.update_glyphs(list(self.mutations.keys()), animate_movement = True)

        finally:
            self.composition.stop_batching()

    def redo(self) -> None:
        self.composition.start_batching()

        try:
            for glyph_identifier, (_, new_keyframes) in self.mutations.items():
                self.apply_glyph_keyframes(glyph_identifier, new_keyframes)

            self.controller.update_glyphs(list(self.mutations.keys()), animate_movement = True)

        finally:
            self.composition.stop_batching()

    def get_description(self) -> str:
        count = len(self.mutations)

        if count <= 1:
            return "editing fade keyframes"

        return f"editing fade keyframes on {count} glyphs"

    def apply_glyph_keyframes(
            self,
            glyph_identifier: int,
            keyframes:        list[tuple[float, int]]
        ) -> None:

        glyph = self.composition.get_glyph(glyph_identifier)

        if glyph is None:
            return

        clean_keyframes = [
            (round(float(time_fraction), 2), int(round(float(brightness_value))))
            for time_fraction, brightness_value in keyframes
        ]

        if "effect" in glyph and glyph["effect"]["name"] == "Fade":
            new_settings  = {**glyph["effect"]["settings"], "keyframes": clean_keyframes}
            updated_glyph = GlyphEffects.apply_visual_effect(glyph, "Fade", new_settings)
            self.composition.replace_glyph(glyph_identifier, updated_glyph)
            
            return

        updated_glyph = copy.deepcopy(glyph)
        updated_glyph.pop("brightness", None)
        updated_glyph["keyframes"] = clean_keyframes
        updated_glyph["easing"]    = glyph.get("easing", "linear")

        self.composition.replace_glyph(glyph_identifier, updated_glyph)

    def get_affected_glyphs(self, is_undo: bool) -> list[dict]:
        return [
            glyph
            for glyph_id in self.mutations
            if (glyph := self.composition.get_glyph(glyph_id)) is not None
        ]

# Segment Shifts

class ActionSegmentShift(BaseAction):
    def __init__(
            self,
            controller:     object,
            before_state:   dict[int, dict],
            after_state:    dict[int, dict],
            deleted_glyphs: dict[int, dict]
        ) -> None:

        self.controller     = controller
        self.composition    = controller.composition
        self.before_state   = copy.deepcopy(before_state)
        self.after_state    = copy.deepcopy(after_state)
        self.deleted_glyphs = copy.deepcopy(deleted_glyphs)

    def get_description(self) -> str:
        glyph_count = len(self.before_state)

        return f"segment shift for {glyph_count} glyph{'s' if glyph_count != 1 else ''}"

    def undo(self) -> None:
        self.composition.start_batching()

        try:
            self.composition.update_bunch_of_glyphs(copy.deepcopy(self.before_state))

            if self.deleted_glyphs:
                self.controller.create_glyph_items(list(self.deleted_glyphs), reset_selection = True)

            self.controller.update_glyphs(self.after_state, animate_movement = True)
            self.controller.elements_changed.emit()
            self.controller.refresh_all_occlusion()

        finally:
            self.composition.stop_batching()

    def redo(self) -> None:
        self.composition.start_batching()

        try:
            if self.after_state:
                self.composition.update_bunch_of_glyphs(copy.deepcopy(self.after_state))
                self.controller.update_glyphs(self.after_state, animate_movement = True)

            if self.deleted_glyphs:
                self.controller.delete_glyphs(
                    list(self.deleted_glyphs),
                    push_undo = False
                )

            self.controller.elements_changed.emit()
            self.controller.refresh_all_occlusion()

        finally:
            self.composition.stop_batching()

    def get_affected_glyphs(self, is_undo: bool) -> list[dict]:
        if is_undo:
            return list(self.before_state.values())

        if self.after_state:
            return list(self.after_state.values())

        return list(self.deleted_glyphs.values())