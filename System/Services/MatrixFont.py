from __future__ import annotations

from PyQt6.QtGui import (
    QColor,
    QImage,
    QPainter
)

from PyQt6.QtCore import Qt

from System.Common import Constants

GLYPH_HEIGHT = 8

FALLBACK_GLYPH = [
    [0,0,0],
    [0,0,0],
    [1,1,1],
    [1,0,1],
    [1,0,1],
    [1,0,1],
    [1,1,1],
    [0,0,0]
]

# Bitmap Resolution

def resolve_glyph_bitmap(character: str) -> list[list[int]]:
    if character in Constants.MATRIX_FONT:
        return Constants.MATRIX_FONT[character]

    upper_character = character.upper()

    if upper_character in Constants.MATRIX_FONT:
        return Constants.MATRIX_FONT[upper_character]

    return FALLBACK_GLYPH

def measure_text_width_px(text: str, horizontal_scale: int) -> int:
    if not text:
        return 0

    total_columns = 0

    for index, character in enumerate(text):
        if index > 0:
            total_columns += 1

        bitmap         = resolve_glyph_bitmap(character)
        total_columns += len(bitmap[0])

    return total_columns * horizontal_scale

def wrap_single_word_by_characters(
        word:             str,
        horizontal_scale: int,
        maximum_width_px: int
    ) -> list[str]:

    chunks       = []
    current_word = ""

    for character in word:
        candidate = current_word + character

        if current_word and measure_text_width_px(candidate, horizontal_scale) > maximum_width_px:
            chunks.append(current_word)
            current_word = character

        else:
            current_word = candidate

    if current_word:
        chunks.append(current_word)

    return chunks

def wrap_text_lines(
        text:             str,
        horizontal_scale: int,
        maximum_width_px: int
    ) -> list[str]:

    if maximum_width_px <= 0:
        return text.splitlines()

    wrapped_lines = []

    for paragraph in text.splitlines():
        if not paragraph:
            wrapped_lines.append("")
            continue

        words        = paragraph.split(" ")
        current_line = ""

        for word in words:
            if not word:
                continue

            if not current_line:
                if measure_text_width_px(word, horizontal_scale) <= maximum_width_px:
                    current_line = word

                else:
                    parts         = wrap_single_word_by_characters(word, horizontal_scale, maximum_width_px)
                    wrapped_lines.extend(parts[:-1])
                    current_line  = parts[-1]

                continue

            candidate = f"{current_line} {word}"

            if measure_text_width_px(candidate, horizontal_scale) <= maximum_width_px:
                current_line = candidate

            else:
                wrapped_lines.append(current_line)

                if measure_text_width_px(word, horizontal_scale) <= maximum_width_px:
                    current_line = word

                else:
                    parts         = wrap_single_word_by_characters(word, horizontal_scale, maximum_width_px)
                    wrapped_lines.extend(parts[:-1])
                    current_line  = parts[-1]

        if current_line:
            wrapped_lines.append(current_line)

    return wrapped_lines

def render_text_line_base(text: str) -> list[list[int]]:
    rows = [[] for _ in range(GLYPH_HEIGHT)]

    for index, character in enumerate(text):
        if index > 0:
            for row_index in range(GLYPH_HEIGHT):
                rows[row_index].append(0)

        bitmap = resolve_glyph_bitmap(character)

        for row_index in range(GLYPH_HEIGHT):
            rows[row_index].extend(bitmap[row_index])

    active_rows = [row_index for row_index, row in enumerate(rows) if any(row)]

    if not active_rows:
        return [[0] * len(rows[0])] if rows and rows[0] else []

    return rows[active_rows[0] : active_rows[-1] + 1]

def render_text_grid(
        text:             str,
        size:             int  = 1,
        stretch_x:        int  = 1,
        stretch_y:        int  = 1,
        wrap:             bool = False,
        maximum_width_px: int  = 0
    ) -> list[list[int]]:

    if not text:
        return []

    horizontal_scale = max(1, int(size)) * max(1, int(stretch_x))
    vertical_scale   = max(1, int(size)) * max(1, int(stretch_y))

    lines = (
        wrap_text_lines(text, horizontal_scale, maximum_width_px)
        if wrap and maximum_width_px > 0
        else text.splitlines()
    )

    if not lines:
        return []

    line_grids    = []
    maximum_width = 0

    for line in lines:
        base_rows     = render_text_line_base(line)
        stretched_row = []

        for row in base_rows:
            expanded_row = []

            for cell in row:
                expanded_row.extend([cell] * horizontal_scale)

            for _ in range(vertical_scale):
                stretched_row.append(list(expanded_row))

        line_width    = len(stretched_row[0]) if stretched_row else 0
        maximum_width = max(maximum_width, line_width)
        line_grids.append(stretched_row)

    output_grid = []

    for line_index, line_grid in enumerate(line_grids):
        if line_index > 0:
            for _ in range(vertical_scale):
                output_grid.append([0] * maximum_width)

        current_width = len(line_grid[0]) if line_grid else 0
        pad_left      = max(0, (maximum_width - current_width) // 2)
        pad_right     = max(0, maximum_width - current_width - pad_left)

        for row in line_grid:
            output_grid.append(([0] * pad_left) + row + ([0] * pad_right))

    return output_grid

# Matrix Projection

def render_text_to_matrix_levels(
        text:      str,
        device:    object,
        size:      int  = 1,
        stretch_x: int  = 1,
        stretch_y: int  = 1,
        offset_x:  int  = 0,
        offset_y:  int  = 0,
        wrap:      bool = False
    ) -> list[float]:

    total_leds = device.total_matrix_leds
    levels     = [0.0] * total_leds

    if not text or total_leds <= 0:
        return levels

    bitmap_grid = render_text_grid(
        text             = text,
        size             = size,
        stretch_x        = stretch_x,
        stretch_y        = stretch_y,
        wrap             = wrap,
        maximum_width_px = device.matrix_width
    )

    if not bitmap_grid or not bitmap_grid[0]:
        return levels

    grid_height = len(bitmap_grid)
    grid_width  = len(bitmap_grid[0])
    start_row   = (device.matrix_height - grid_height) // 2 + int(offset_y)
    start_col   = (device.matrix_width  - grid_width)  // 2 + int(offset_x)

    for led_index, (track, segment) in enumerate(device.matrix_led_to_row_segment):
        if led_index >= total_leds:
            break

        row_index    = device.matrix_track_to_row[track]
        column_index = (device.matrix_width - device.matrix_rows[row_index]) // 2 + segment
        local_row    = row_index - start_row
        local_column = column_index - start_col

        if 0 <= local_row < grid_height and 0 <= local_column < grid_width:
            if bitmap_grid[local_row][local_column]:
                levels[led_index] = 1.0

    return levels

def render_matrix_levels_to_image(
        levels:       list[float],
        device:       object,
        cell_size_px: int = 16
    ) -> QImage:

    image_width  = max(1, device.matrix_width  * cell_size_px)
    image_height = max(1, device.matrix_height * cell_size_px)
    image        = QImage(image_width, image_height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(
        20,
        20,
        20,
        255
    ))

    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)

    inset_px = max(1, cell_size_px // 8)
    dot_size = max(2, cell_size_px - inset_px * 2)

    for led_index, (track, segment) in enumerate(device.matrix_led_to_row_segment):
        if led_index >= len(levels):
            break

        row_index    = device.matrix_track_to_row[track]
        column_index = (device.matrix_width - device.matrix_rows[row_index]) // 2 + segment
        level        = max(0.0, min(1.0, float(levels[led_index])))

        if level > 0.0:
            channel = max(35, min(255, int(round(level * 255.0))))
            painter.setBrush(QColor(
                channel,
                channel,
                channel,
                255
            ))

        else:
            painter.setBrush(QColor(
                45,
                45,
                45,
                255
            ))

        painter.drawRect(
            column_index * cell_size_px + inset_px,
            row_index    * cell_size_px + inset_px,
            dot_size,
            dot_size
        )

    painter.end()

    return image