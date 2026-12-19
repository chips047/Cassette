from __future__ import annotations

import uuid

# Level Conversion

def levels_to_sparse(levels: list[float]) -> tuple[list[int], list[float] | None]:
    rounded       = [round(max(0.0, min(1.0, float(value))), 3) for value in levels]
    turned_on     = [index for index, level in enumerate(rounded) if level > 0.0]
    turned_levels = [rounded[index] for index in turned_on]

    if not turned_on:
        return [], None

    if all(level >= 0.999 for level in turned_levels):
        return turned_on, None

    return turned_on, turned_levels

def sparse_to_levels(
        total_count:    int,
        segments:       list[int]   | None,
        segment_levels: list[float] | None
    ) -> list[float]:

    if segments is None:
        return [1.0] * total_count

    levels = [0.0] * total_count

    if segment_levels is not None and len(segment_levels) == len(segments):
        for segment_index, level_value in zip(segments, segment_levels):
            if 0 <= segment_index < total_count:
                levels[segment_index] = max(0.0, min(1.0, float(level_value)))

        return levels

    for segment_index in segments:
        if 0 <= segment_index < total_count:
            levels[segment_index] = 1.0

    return levels

# Clipping And Blending

def default_clip_rectangle() -> list[float]:
    return [0.0, 0.0, 1.0, 1.0]

def is_full_clip_rectangle(clip_rectangle: list[float] | None) -> bool:
    if not clip_rectangle or len(clip_rectangle) != 4:
        return True

    return (
        abs(float(clip_rectangle[0]))       < 0.002 and
        abs(float(clip_rectangle[1]))       < 0.002 and
        abs(float(clip_rectangle[2]) - 1.0) < 0.002 and
        abs(float(clip_rectangle[3]) - 1.0) < 0.002
    )

def apply_clip_rectangle_to_matrix_levels(
        levels:         list[float],
        device:         object,
        clip_rectangle: list[float] | None
    ) -> list[float]:

    if is_full_clip_rectangle(clip_rectangle):
        return levels

    left    = float(clip_rectangle[0])
    top     = float(clip_rectangle[1])
    right   = left + float(clip_rectangle[2])
    bottom  = top  + float(clip_rectangle[3])
    clipped = [0.0] * len(levels)

    for led_index, (track, segment) in enumerate(device.matrix_led_to_row_segment):
        if led_index >= len(levels):
            break

        level = levels[led_index]

        if level <= 0.0:
            continue

        row_index    = device.matrix_track_to_row[track]
        column_index = (device.matrix_width - device.matrix_rows[row_index]) // 2 + segment
        normalized_x = (column_index + 0.5) / float(max(1, device.matrix_width))
        normalized_y = (row_index    + 0.5) / float(max(1, device.matrix_height))

        if left <= normalized_x <= right and top <= normalized_y <= bottom:
            clipped[led_index] = level

    return clipped

def blend_layer_levels(
        base_levels:     list[float],
        layer_levels:    list[float],
        opacity_percent: int,
        blend_mode:      str
    ) -> list[float]:

    alpha  = max(0.0, min(1.0, float(opacity_percent) / 100.0))
    output = list(base_levels)

    if alpha <= 0.0:
        return output

    for index, (base_value, layer_value) in enumerate(zip(base_levels, layer_levels)):
        level = max(0.0, min(1.0, float(layer_value)))

        if blend_mode == "max":
            resolved = max(base_value, level * alpha)

        elif blend_mode == "add":
            resolved = min(1.0, base_value + level * alpha)

        elif blend_mode == "subtract":
            resolved = max(0.0, base_value - level * alpha)

        elif blend_mode == "multiply":
            resolved = base_value * ((1.0 - alpha) + level * alpha)

        else:
            resolved = (base_value * (1.0 - alpha) + level * alpha) if level > 0.0 else base_value

        output[index] = round(max(0.0, min(1.0, resolved)), 3)

    return output

# Layer Factories

def create_draw_layer(
        name:           str,
        levels:         list[float],
        visible:        bool               = True,
        opacity:        int                = 100,
        blend_mode:     str                = "normal",
        clip_rectangle: list[float] | None = None
    ) -> dict:

    return {
        "id":         uuid.uuid4().hex[:8],
        "name":       name,
        "type":       "draw",
        "visible":    visible,
        "opacity":    opacity,
        "blend_mode": blend_mode,
        "levels":     [max(0.0, min(1.0, float(value))) for value in levels],
        "clip_rect":  list(clip_rectangle) if clip_rectangle else default_clip_rectangle()
    }

def create_text_layer(
        name:           str                = "Text 1",
        text:           str                = "TEXT",
        size:           int                = 1,
        stretch_x:      int                = 1,
        stretch_y:      int                = 1,
        offset_x:       int                = 0,
        offset_y:       int                = 0,
        wrap:           bool               = False,
        clip_rectangle: list[float] | None = None
    ) -> dict:

    return {
        "id":         uuid.uuid4().hex[:8],
        "name":       name,
        "type":       "text",
        "visible":    True,
        "opacity":    100,
        "blend_mode": "normal",
        "text":       text,
        "size":       size,
        "stretch_x":  stretch_x,
        "stretch_y":  stretch_y,
        "offset_x":   offset_x,
        "offset_y":   offset_y,
        "wrap":       wrap,
        "clip_rect":  list(clip_rectangle) if clip_rectangle else default_clip_rectangle()
    }

def create_image_layer(
        name:           str,
        image_file:     str,
        crop_rectangle: list[float],
        balance:        int
    ) -> dict:

    return {
        "id":         uuid.uuid4().hex[:8],
        "name":       name,
        "type":       "image",
        "visible":    True,
        "opacity":    100,
        "blend_mode": "normal",
        "image_file": image_file,
        "crop_rect":  [float(value) for value in crop_rectangle],
        "balance":    int(balance)
    }

# Layer Serialization

def serialize_single_layer(layer: dict) -> dict:
    layer_type = layer["type"]
    entry      = {
        "id":         str(layer["id"]),
        "name":       str(layer["name"]),
        "type":       layer_type,
        "visible":    bool(layer.get("visible", True)),
        "opacity":    int(layer.get("opacity", 100)),
        "blend_mode": str(layer.get("blend_mode", "normal"))
    }

    if layer_type == "draw":
        segments, segment_levels = levels_to_sparse(layer["levels"])
        entry["segments"]        = segments

        if segment_levels is not None:
            entry["segment_levels"] = segment_levels

        clip_rectangle = layer.get("clip_rect")

        if not is_full_clip_rectangle(clip_rectangle):
            entry["clip_rect"] = [round(float(value), 4) for value in clip_rectangle]

    elif layer_type == "text":
        entry["text"]      = str(layer.get("text", ""))
        entry["size"]      = int(layer.get("size", 1))
        entry["stretch_x"] = int(layer.get("stretch_x", 1))
        entry["stretch_y"] = int(layer.get("stretch_y", 1))
        entry["offset_x"]  = int(layer.get("offset_x", 0))
        entry["offset_y"]  = int(layer.get("offset_y", 0))
        entry["wrap"]      = bool(layer.get("wrap", False))
        clip_rectangle     = layer.get("clip_rect")

        if not is_full_clip_rectangle(clip_rectangle):
            entry["clip_rect"] = [round(float(value), 4) for value in clip_rectangle]

    elif layer_type == "image":
        entry["image_file"] = str(layer.get("image_file", ""))
        entry["crop_rect"]  = [round(float(value), 2) for value in layer.get("crop_rect", [0.0, 0.0, 1.0, 1.0])]
        entry["balance"]    = int(layer.get("balance", 50))

    return entry

def serialize_layers_for_save(layers: list[dict]) -> list[dict]:
    return [serialize_single_layer(layer) for layer in layers]

def deserialize_single_layer(
        raw_layer:   dict,
        index:       int,
        total_count: int
    ) -> dict:

    layer_type = str(raw_layer.get("type", "draw"))
    layer_id   = str(raw_layer.get("id", uuid.uuid4().hex[:8]))
    name       = str(raw_layer.get("name", f"Layer {index + 1}"))
    visible    = bool(raw_layer.get("visible", True))
    opacity    = max(0, min(100, int(raw_layer.get("opacity", 100))))
    blend_mode = str(raw_layer.get("blend_mode", "normal"))

    if layer_type == "text":
        return {
            "id":         layer_id,
            "name":       name,
            "type":       "text",
            "visible":    visible,
            "opacity":    opacity,
            "blend_mode": blend_mode,
            "text":       str(raw_layer.get("text", "")),
            "size":       max(1, min(4, int(raw_layer.get("size", 1)))),
            "stretch_x":  max(1, min(4, int(raw_layer.get("stretch_x", 1)))),
            "stretch_y":  max(1, min(4, int(raw_layer.get("stretch_y", 1)))),
            "offset_x":   int(raw_layer.get("offset_x", 0)),
            "offset_y":   int(raw_layer.get("offset_y", 0)),
            "wrap":       bool(raw_layer.get("wrap", False)),
            "clip_rect":  list(raw_layer.get("clip_rect", default_clip_rectangle()))
        }

    if layer_type == "image":
        return {
            "id":         layer_id,
            "name":       name,
            "type":       "image",
            "visible":    visible,
            "opacity":    opacity,
            "blend_mode": blend_mode,
            "image_file": str(raw_layer.get("image_file", "")),
            "crop_rect":  list(raw_layer.get("crop_rect", [0.0, 0.0, 1.0, 1.0])),
            "balance":    max(0, min(100, int(raw_layer.get("balance", 50))))
        }

    levels = sparse_to_levels(
        total_count,
        raw_layer.get("segments"),
        raw_layer.get("segment_levels")
    )

    return {
        "id":         layer_id,
        "name":       name,
        "type":       "draw",
        "visible":    visible,
        "opacity":    opacity,
        "blend_mode": blend_mode,
        "levels":     levels,
        "clip_rect":  list(raw_layer.get("clip_rect", default_clip_rectangle()))
    }

def deserialize_layers_from_save(
        raw_layers:     list[dict]  | None,
        defaults:       list[int]   | None,
        default_levels: list[float] | None,
        total_count:    int
    ) -> list[dict]:

    if not raw_layers:
        initial_levels = sparse_to_levels(total_count, defaults, default_levels)
        return [create_draw_layer("Layer 1", initial_levels)]

    loaded = [
        deserialize_single_layer(raw_layer, index, total_count)
        for index, raw_layer in enumerate(raw_layers)
    ]

    return loaded or [create_draw_layer("Layer 1", [1.0] * total_count)]