from __future__ import annotations

import math
import bisect

from PyQt6.QtCore import (
    Qt,
    QLine,
    QRectF,
    QObject,
    pyqtSignal
)

from PyQt6.QtGui import (
    QPen,
    QBrush,
    QColor,
    QImage,
    QPixmap,
    QPainter,
    QTransform,
    QPainterPath,
    QLinearGradient
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Interface.Animation import LoomEngine

# Integer Seconds Cache

PRECALCULATED_SECOND_STRINGS = tuple(str(second_index) for second_index in range(7200))

# Timeline Renderer

class TimelineRenderer(QObject):
    viewport_update_requested = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.ruler_font                = Utils.NType(10)
        self.cached_background_color   = QColor(0, 0, 0)
        self.cached_foreground_color   = QColor(31, 31, 31)
        self.cached_ruler_pen          = QPen(QColor(255, 255, 255), 0.5)
        self.cached_beat_pen           = QPen(QColor(Styles.Colors.Waveline.BeatColor), 1, Qt.PenStyle.DotLine)
        self.cached_track_white_pen    = QPen(QColor(255, 255, 255))
        self.cached_track_black_pen    = QPen(QColor(0, 0, 0))
        self.cached_track_dimmed_pen   = QPen(QColor(105, 105, 105))

        self.corner_mask_size          = 16
        self.corner_mask_top_left      = None
        self.corner_mask_top_right     = None
        self.corner_mask_bottom_left   = None
        self.corner_mask_bottom_right  = None

        self.track_label_black_ratios  = {}
        self.track_label_targets       = {}
        self.track_label_color_handles = {}

        self.cached_font_size          = -1
        self.cached_name_font          = None
        self.cached_hint_font          = None
        self.cached_text_metrics       = {}
        self.cached_hint_metrics       = {}

        self.cached_track_over_glyph   = {}
        self.cached_over_scene_x       = None
        self.cached_over_px_per_sec    = None
        self.cached_over_row_height    = None
        self.cached_over_box_spacing   = None
        self.track_grid_dirty          = True

        self.pen_lookup_table = tuple(
            QPen(QColor(channel_value, channel_value, channel_value))
            for channel_value in range(256)
        )

        self.dimmed_pen_lookup_table = tuple(
            QPen(QColor(channel_value, channel_value, channel_value))
            for channel_value in range(106)
        )

        self.cached_accent_color         = QColor(Styles.Colors.NothingAccent)
        self.offscreen_indicator_handles = {}
        self.offscreen_indicator_values  = {}
        self.offscreen_indicator_active  = set()
        self.offscreen_last_targets      = {}
        self.updating_offscreen_targets  = False

        for edge in ("left", "right", "top", "bottom"):
            pos_handle = LoomEngine.ui_engine.bind(
                owner             = self,
                name              = f"offscreen_{edge}_pos",
                base_value        = 0.0,
                mix_mode          = LoomEngine.MixMode.REPLACE,
                on_change         = lambda value, edge_name = edge: self.on_offscreen_indicator_changed(edge_name, "pos", value),
                smoothing_enabled = True,
                smoothing_factor  = 0.14
            )

            len_handle = LoomEngine.ui_engine.bind(
                owner             = self,
                name              = f"offscreen_{edge}_len",
                base_value        = 4.0,
                mix_mode          = LoomEngine.MixMode.REPLACE,
                on_change         = lambda value, edge_name = edge: self.on_offscreen_indicator_changed(edge_name, "len", value),
                smoothing_enabled = True,
                smoothing_factor  = 0.085
            )

            alpha_handle = LoomEngine.ui_engine.bind(
                owner             = self,
                name              = f"offscreen_{edge}_alpha",
                base_value        = 0.0,
                mix_mode          = LoomEngine.MixMode.REPLACE,
                on_change         = lambda value, edge_name = edge: self.on_offscreen_indicator_changed(edge_name, "alpha", value),
                smoothing_enabled = True,
                smoothing_factor  = 0.18
            )

            self.offscreen_indicator_handles[edge] = (pos_handle, len_handle, alpha_handle)
            self.offscreen_indicator_values[edge]  = {"pos": 0.0, "len": 4.0, "alpha": 0.0}

    # Cache Management

    def invalidate_track_grid_cache(self, *arguments: object) -> None:
        self.track_grid_dirty = True

    def ensure_corner_masks(self) -> None:
        if self.corner_mask_top_left is not None:
            return

        radius = self.corner_mask_size
        image  = QImage(radius, radius, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)

        mask_painter = QPainter(image)

        if Constants.current_settings["antialiasing"]:
            mask_painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        full_square = QPainterPath()
        full_square.addRect(
            QRectF(
                0.0,
                0.0,
                float(radius),
                float(radius)
            )
        )

        rounded_corner = QPainterPath()
        rounded_corner.addRoundedRect(
            QRectF(
                0.0,
                0.0,
                float(radius * 2),
                float(radius * 2)
            ),
            radius,
            radius
        )

        corner_mask = full_square.subtracted(rounded_corner)
        mask_painter.setPen(Qt.PenStyle.NoPen)
        mask_painter.setBrush(self.cached_foreground_color)
        mask_painter.drawPath(corner_mask)
        mask_painter.end()

        top_left_pixmap               = QPixmap.fromImage(image)
        self.corner_mask_top_left     = top_left_pixmap
        self.corner_mask_top_right    = top_left_pixmap.transformed(QTransform().scale(-1.0, 1.0))
        self.corner_mask_bottom_left  = top_left_pixmap.transformed(QTransform().scale(1.0, -1.0))
        self.corner_mask_bottom_right = top_left_pixmap.transformed(QTransform().scale(-1.0, -1.0))

    # Background Drawing

    def draw_background(
            self,
            painter:             QPainter,
            rectangle:           QRectF,
            playback_data:       object,
            tile_width:          int,
            waveform_tiles:      dict[int, QPixmap],
            waveform_fade_tiles: dict[int, QPixmap],
            tile_fade_alphas:    dict[int, float],
            scale_anim_active:   bool,
            fade_opacity:        float,
            px_per_sec:          float,
            beats:               list[float],
            tile_request_fn:     object
        ) -> None:

        painter.fillRect(rectangle, self.cached_background_color)

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        self.draw_waveform(
            painter,
            rectangle,
            playback_data,
            tile_width,
            waveform_tiles,
            waveform_fade_tiles,
            tile_fade_alphas,
            scale_anim_active,
            fade_opacity,
            tile_request_fn
        )
        
        self.draw_beat_lines(
            painter,
            rectangle,
            beats,
            px_per_sec
        )

        self.draw_ruler(painter, rectangle, px_per_sec)

    def draw_waveform(
            self,
            painter:             QPainter,
            rectangle:           QRectF,
            playback_data:       object,
            tile_width:          int,
            waveform_tiles:      dict[int, QPixmap],
            waveform_fade_tiles: dict[int, QPixmap],
            tile_fade_alphas:    dict[int, float],
            scale_anim_active:   bool,
            fade_opacity:        float,
            tile_request_fn:     object
        ) -> None:

        if scale_anim_active:
            if fade_opacity <= 0.0 or not waveform_fade_tiles:
                return

        if playback_data is None or len(playback_data) == 0:
            return

        waveform_y_coordinate = Styles.Metrics.Tracks.RulerHeight

        if scale_anim_active:
            if fade_opacity <= 0.0:
                return

            painter.setOpacity(fade_opacity)

            left_bound  = rectangle.left()
            right_bound = rectangle.right()

            for tile_index, tile_pixmap in waveform_fade_tiles.items():
                draw_horizontal_px = tile_index * tile_width

                if draw_horizontal_px + tile_width < left_bound or draw_horizontal_px > right_bound:
                    continue

                painter.drawPixmap(draw_horizontal_px, waveform_y_coordinate, tile_pixmap)

            painter.setOpacity(1.0)

            return

        start_tile_index     = int(rectangle.left() // tile_width)
        end_tile_index       = int(rectangle.right() // tile_width)
        left_bound           = rectangle.left()
        right_bound          = rectangle.right()
        has_modified_opacity = False

        for tile_index in range(start_tile_index, end_tile_index + 1):
            tile_pixmap = waveform_tiles.get(tile_index)

            if tile_pixmap is None:
                if callable(tile_request_fn):
                    tile_request_fn(tile_index)

                continue

            draw_horizontal_px = tile_index * tile_width

            if draw_horizontal_px > right_bound or draw_horizontal_px + tile_width < left_bound:
                continue

            alpha_opacity = tile_fade_alphas.get(tile_index, 1.0)

            if alpha_opacity <= 0.0:
                continue

            if alpha_opacity >= 1.0:
                if has_modified_opacity:
                    painter.setOpacity(1.0)
                    has_modified_opacity = False

                painter.drawPixmap(draw_horizontal_px, waveform_y_coordinate, tile_pixmap)
                
                continue

            painter.setOpacity(alpha_opacity)
            has_modified_opacity = True
            painter.drawPixmap(draw_horizontal_px, waveform_y_coordinate, tile_pixmap)

        if has_modified_opacity:
            painter.setOpacity(1.0)

    def draw_ruler(
            self,
            painter:    QPainter,
            rectangle:  QRectF,
            px_per_sec: float
        ) -> None:

        if px_per_sec <= 0.0:
            return

        painter.setFont(self.ruler_font)
        painter.setPen(self.cached_ruler_pen)

        start_second              = max(0, int(rectangle.left() / px_per_sec))
        end_second                = max(start_second, int(rectangle.right() / px_per_sec))
        text_vertical_position_px = Styles.Metrics.Tracks.RulerHeight - 10
        total_cached_seconds      = len(PRECALCULATED_SECOND_STRINGS)
        ruler_lines               = []

        max_label_text = (
            PRECALCULATED_SECOND_STRINGS[end_second]
            if end_second < total_cached_seconds
            else str(end_second)
        )

        min_label_spacing_px = float(painter.fontMetrics().horizontalAdvance(max_label_text)) + 16.0
        label_step           = max(1, math.ceil(min_label_spacing_px / px_per_sec))
        draw_minor_ticks     = px_per_sec >= 8.0

        for second in range(start_second, end_second + 1):
            is_major_tick   = (second % label_step) == 0
            horizontal_x_px = int(round(second * px_per_sec))

            if is_major_tick:
                ruler_lines.append(
                    QLine(
                        horizontal_x_px,
                        0,
                        horizontal_x_px,
                        8
                    )
                )

                second_text = (
                    PRECALCULATED_SECOND_STRINGS[second]
                    if second < total_cached_seconds
                    else str(second)
                )

                painter.drawText(horizontal_x_px + 5, text_vertical_position_px, second_text)

            elif draw_minor_ticks:
                ruler_lines.append(
                    QLine(
                        horizontal_x_px,
                        0,
                        horizontal_x_px,
                        4
                    )
                )

        if ruler_lines:
            painter.drawLines(ruler_lines)

    def draw_beat_lines(
            self,
            painter:    QPainter,
            rectangle:  QRectF,
            beats:      list[float],
            px_per_sec: float
        ) -> None:

        if not beats:
            return

        visible_start_second = rectangle.left() / px_per_sec
        visible_end_second   = rectangle.right() / px_per_sec

        start_index = bisect.bisect_left(beats, visible_start_second)
        end_index   = bisect.bisect_right(beats, visible_end_second)

        if start_index >= end_index:
            return

        painter.setPen(self.cached_beat_pen)

        total_line_height = Styles.Metrics.Waveform.Height + Styles.Metrics.Tracks.RulerHeight
        beat_lines        = [
            QLine(
                int(round(beats[beat_index] * px_per_sec)),
                0,
                int(round(beats[beat_index] * px_per_sec)),
                total_line_height
            )
            for beat_index in range(start_index, end_index)
        ]

        if beat_lines:
            painter.drawLines(beat_lines)

    # Foreground Drawing

    def draw_foreground(
            self,
            painter:              QPainter,
            viewport_rect:        QRectF,
            track_names:          list[str],
            row_height:           float,
            box_height:           float,
            box_spacing:          float,
            px_per_sec:           float,
            viewport_transform:   QTransform,
            visible_scene_top:    float,
            visible_scene_bottom: float,
            scene_x:              float,
            edge_bump_offset:     float,
            edge_bump_side:       int,
            edge_bump_alpha:      float,
            is_over_glyph_fn:     object,
            is_dimmed_fn:         object,
            key_hint_fn:          object,
            on_ratio_changed_fn:  object,
            offscreen_targets:    dict[str, tuple[bool, float, float]] | None = None
        ) -> None:

        painter.resetTransform()

        self.draw_track_grid(
            painter,
            viewport_rect,
            track_names,
            row_height,
            box_height,
            box_spacing,
            px_per_sec,
            viewport_transform,
            visible_scene_top,
            visible_scene_bottom,
            scene_x,
            is_over_glyph_fn,
            is_dimmed_fn,
            key_hint_fn,
            on_ratio_changed_fn
        )

        self.draw_edge_bump_indicator(
            painter,
            viewport_rect,
            edge_bump_offset,
            edge_bump_side,
            edge_bump_alpha
        )

        if offscreen_targets is not None:
            self.draw_offscreen_indicators(painter, viewport_rect, offscreen_targets)

        self.draw_foreground_mask(painter, viewport_rect)

    def synchronize_fonts_cache(self, dynamic_font_size: int) -> None:
        if self.cached_font_size == dynamic_font_size and self.cached_name_font is not None:
            return

        self.cached_font_size = dynamic_font_size
        self.cached_name_font = Utils.NType(dynamic_font_size)
        self.cached_hint_font = Utils.NType(max(6, min(9, int(round(dynamic_font_size * 0.75)))))

        self.cached_text_metrics.clear()
        self.cached_hint_metrics.clear()

    def get_track_text_width(
            self,
            text:    str,
            painter: QPainter
        ) -> float:

        cached_width = self.cached_text_metrics.get(text)

        if cached_width is not None:
            return cached_width

        measured_width                 = float(painter.fontMetrics().horizontalAdvance(text))
        self.cached_text_metrics[text] = measured_width

        return measured_width

    def get_hint_text_width(
            self,
            hint:    str,
            painter: QPainter
        ) -> float:

        cached_width = self.cached_hint_metrics.get(hint)

        if cached_width is not None:
            return cached_width

        measured_width                 = float(painter.fontMetrics().horizontalAdvance(hint))
        self.cached_hint_metrics[hint] = measured_width

        return measured_width

    def draw_track_grid(
            self,
            painter:              QPainter,
            viewport_rect:        QRectF,
            track_names:          list[str],
            row_height:           float,
            box_height:           float,
            box_spacing:          float,
            px_per_sec:           float,
            viewport_transform:   QTransform,
            visible_scene_top:    float,
            visible_scene_bottom: float,
            scene_x:              float,
            is_over_glyph_fn:     object,
            is_dimmed_fn:         object,
            key_hint_fn:          object,
            on_ratio_changed_fn:  object
        ) -> None:

        if not track_names:
            return

        label_width           = Styles.Metrics.Tracks.LabelWidth
        start_y               = Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height + box_spacing
        row_stride            = row_height + box_spacing
        offset_y              = (row_height - box_height) / 2.0
        label_available_width = label_width - 2.0 * box_spacing
        viewport_height       = viewport_rect.height()

        start_index = max(0, int((visible_scene_top - start_y - offset_y - box_height) // row_stride))
        end_index   = min(len(track_names), int((visible_scene_bottom - start_y - offset_y) // row_stride) + 2)

        if start_index >= end_index:
            return

        cache_invalid = (
            self.track_grid_dirty                          or
            self.cached_over_scene_x     != scene_x        or
            self.cached_over_px_per_sec  != px_per_sec     or
            self.cached_over_row_height  != row_height     or
            self.cached_over_box_spacing != box_spacing
        )

        if cache_invalid:
            self.cached_over_scene_x     = scene_x
            self.cached_over_px_per_sec  = px_per_sec
            self.cached_over_row_height  = row_height
            self.cached_over_box_spacing = box_spacing
            self.cached_track_over_glyph.clear()
            self.track_grid_dirty        = False

        painter.save()
        painter.resetTransform()

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        dynamic_font_size = max(7, min(12, int(round(box_height * 0.38))))
        self.synchronize_fonts_cache(dynamic_font_size)

        name_font                     = self.cached_name_font
        hint_font                     = self.cached_hint_font
        viewport_vertical_translation = viewport_transform.dy()

        for index in range(start_index, end_index):
            track_name     = track_names[index]
            top_y          = start_y + index * row_stride + offset_y
            viewport_top_y = top_y + viewport_vertical_translation

            if viewport_top_y + box_height < 0.0 or viewport_top_y > float(viewport_height):
                continue

            label_viewport_rectangle = QRectF(
                box_spacing,
                viewport_top_y,
                label_available_width,
                box_height
            )

            is_dimmed = is_dimmed_fn(track_name) if callable(is_dimmed_fn) else False
            key_hint  = key_hint_fn(track_name)  if callable(key_hint_fn)  else None

            painter.setFont(name_font)

            name_width = self.get_track_text_width(track_name, painter)
            text_span  = name_width
            hint_width = 0.0

            if key_hint is not None:
                painter.setFont(hint_font)
                hint_width = self.get_hint_text_width(key_hint, painter)
                text_span += 3.0 + hint_width

            hitbox_width   = min(label_available_width, text_span + 2.0)
            hitbox_scene_x = scene_x + (label_available_width - hitbox_width) / 2.0

            if track_name in self.cached_track_over_glyph:
                is_over = self.cached_track_over_glyph[track_name]

            else:
                is_over = is_over_glyph_fn(
                    track_name,
                    hitbox_scene_x,
                    hitbox_width,
                    top_y,
                    box_height
                ) if callable(is_over_glyph_fn) else False

                self.cached_track_over_glyph[track_name] = is_over

            text_pen = self.resolve_track_label_pen(
                index,
                is_over,
                is_dimmed,
                on_ratio_changed_fn
            )

            if key_hint is not None:
                painter.setFont(name_font)

                spacing          = 3.0
                total_text_span  = name_width + spacing + hint_width
                start_x          = label_viewport_rectangle.left() + (label_viewport_rectangle.width() - total_text_span) / 2.0
                rectangle_top    = label_viewport_rectangle.top()
                rectangle_height = label_viewport_rectangle.height()

                name_rectangle = QRectF(
                    start_x,
                    rectangle_top,
                    name_width,
                    rectangle_height
                )

                hint_rectangle = QRectF(
                    start_x + name_width + spacing,
                    rectangle_top + 1.0,
                    hint_width,
                    rectangle_height
                )

                painter.setPen(text_pen)
                painter.drawText(name_rectangle, Qt.AlignmentFlag.AlignCenter, track_name)

                painter.setFont(hint_font)
                painter.setPen(QColor(Styles.Colors.NothingAccent))
                painter.drawText(hint_rectangle, Qt.AlignmentFlag.AlignCenter, key_hint)

            else:
                painter.setFont(name_font)
                painter.setPen(text_pen)
                painter.drawText(label_viewport_rectangle, Qt.AlignmentFlag.AlignCenter, track_name)

        painter.restore()

    def resolve_track_label_pen(
            self,
            track_index:         int,
            is_over_glyph:       bool,
            is_dimmed:           bool,
            on_ratio_changed_fn: object
        ) -> QPen:

        target_ratio = 1.0 if is_over_glyph else 0.0

        if track_index not in self.track_label_targets:
            handle = LoomEngine.ui_engine.bind(
                owner      = self,
                name       = f"track_label_black_{track_index}",
                base_value = target_ratio,
                mix_mode   = LoomEngine.MixMode.REPLACE,
                on_change  = lambda value, index = track_index: self.on_track_label_color_changed(index, value, on_ratio_changed_fn)
            )

            self.track_label_color_handles[track_index] = handle
            self.track_label_targets[track_index]       = target_ratio
            self.track_label_black_ratios[track_index]  = target_ratio

        elif self.track_label_targets[track_index] != target_ratio:
            self.track_label_targets[track_index] = target_ratio
            self.track_label_color_handles[track_index].set_target(
                value                      = target_ratio,
                duration_ms                = 160,
                easing_function            = LoomEngine.Easing.ease_out_cubic,
                multiply_duration_by_speed = False
            )

        black_ratio = max(0.0, min(1.0, self.track_label_black_ratios.get(track_index, target_ratio)))

        if black_ratio <= 0.001:
            return self.cached_track_dimmed_pen if is_dimmed else self.cached_track_white_pen

        if black_ratio >= 0.999:
            return self.cached_track_black_pen

        if is_dimmed:
            channel_index = max(0, min(105, int(round(105.0 * (1.0 - black_ratio)))))
            return self.dimmed_pen_lookup_table[channel_index]

        channel_index = max(0, min(255, int(round(255.0 * (1.0 - black_ratio)))))
        
        return self.pen_lookup_table[channel_index]

    def on_track_label_color_changed(
            self,
            track_index:         int,
            value:               float,
            on_ratio_changed_fn: object
        ) -> None:

        self.track_label_black_ratios[track_index] = float(value)

        if callable(on_ratio_changed_fn):
            on_ratio_changed_fn(track_index, float(value))

    def draw_edge_bump_indicator(
            self,
            painter:          QPainter,
            viewport_rect:    QRectF,
            edge_bump_offset: float,
            edge_bump_side:   int,
            edge_bump_alpha:  float
        ) -> None:

        if edge_bump_alpha <= 0.001 or edge_bump_side == 0:
            return

        view_width  = float(viewport_rect.width())
        view_height = float(viewport_rect.height())
        glow_width  = 36.0
        alpha_byte  = int(max(0, min(255, round(edge_bump_alpha * 180.0))))

        painter.save()

        if edge_bump_side == -1:
            gradient = QLinearGradient(
                0.0,
                0.0,
                glow_width,
                0.0
            )

            gradient.setColorAt(
                0.0,
                QColor(
                    215,
                    25,
                    33,
                    alpha_byte
                )
            )
            
            gradient.setColorAt(
                1.0,
                QColor(
                    215,
                    25,
                    33,
                    0
                )
            )

            glow_rectangle = QRectF(
                0.0,
                0.0,
                glow_width,
                view_height
            )

            line_rectangle = QRectF(
                0.0,
                0.0,
                3.0,
                view_height
            )

        else:
            gradient = QLinearGradient(
                view_width,
                0.0,
                view_width - glow_width,
                0.0
            )

            gradient.setColorAt(
                0.0,
                QColor(
                    215,
                    25,
                    33,
                    alpha_byte
                )
            )

            gradient.setColorAt(
                1.0,
                QColor(
                    215,
                    25,
                    33,
                    0
                )
            )

            glow_rectangle = QRectF(
                view_width - glow_width,
                0.0,
                glow_width,
                view_height
            )

            line_rectangle = QRectF(
                view_width - 3.0,
                0.0,
                3.0,
                view_height
            )

        painter.fillRect(glow_rectangle, QBrush(gradient))

        line_alpha = int(max(0, min(255, round(edge_bump_alpha * 240.0))))
        
        painter.fillRect(
            line_rectangle,
            QColor(
                215,
                25,
                33,
                line_alpha
            )
        )

        painter.restore()

    def on_offscreen_indicator_changed(
            self,
            edge_name:  str,
            field_name: str,
            value:      float
        ) -> None:

        self.offscreen_indicator_values[edge_name][field_name] = float(value)

        if not self.updating_offscreen_targets:
            self.viewport_update_requested.emit()

    def update_offscreen_targets(self, offscreen_targets: dict[str, tuple[bool, float, float]]) -> None:
        self.updating_offscreen_targets = True

        try:
            self.apply_offscreen_target_updates(offscreen_targets)

        finally:
            self.updating_offscreen_targets = False

    def apply_offscreen_target_updates(self, offscreen_targets: dict[str, tuple[bool, float, float]]) -> None:
        for edge, (is_active, target_pos, target_len) in offscreen_targets.items():
            pos_handle, len_handle, alpha_handle = self.offscreen_indicator_handles[edge]
            signature                            = (is_active, round(target_pos, 1), round(target_len, 1))

            if self.offscreen_last_targets.get(edge) == signature:
                continue

            self.offscreen_last_targets[edge] = signature

            if is_active:
                if edge not in self.offscreen_indicator_active:
                    self.offscreen_indicator_active.add(edge)
                    pos_handle.set_base(target_pos)
                    len_handle.set_base(target_len)
                    self.offscreen_indicator_values[edge]["pos"] = target_pos
                    self.offscreen_indicator_values[edge]["len"] = target_len

                else:
                    pos_handle.set_target(target_pos, duration_ms = 0, multiply_duration_by_speed = False)
                    len_handle.set_target(target_len, duration_ms = 0, multiply_duration_by_speed = False)

                alpha_handle.set_target(1.0, duration_ms = 0, multiply_duration_by_speed = False)
                continue

            self.offscreen_indicator_active.discard(edge)
            alpha_handle.set_target(0.0, duration_ms = 0, multiply_duration_by_speed = False)

    def draw_offscreen_indicators(
            self,
            painter:           QPainter,
            viewport_rect:     QRectF,
            offscreen_targets: dict[str, tuple[bool, float, float]]
        ) -> None:

        self.update_offscreen_targets(offscreen_targets)

        view_width   = float(viewport_rect.width())
        view_height  = float(viewport_rect.height())
        margin_px    = 6.0
        thickness_px = 4.0
        radius_px    = thickness_px * 0.5

        painter.save()

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        painter.setPen(Qt.PenStyle.NoPen)

        for edge in ("left", "right", "top", "bottom"):
            values = self.offscreen_indicator_values[edge]
            alpha  = max(0.0, min(1.0, float(values["alpha"])))

            if alpha <= 0.01:
                continue

            current_pos = float(values["pos"])
            current_len = max(thickness_px, float(values["len"]))
            color       = QColor(self.cached_accent_color)
            color.setAlpha(max(0, min(255, int(round(235.0 * alpha)))))
            
            painter.setBrush(color)

            if edge == "left":
                rectangle = QRectF(
                    margin_px,
                    current_pos - current_len * 0.5,
                    thickness_px,
                    current_len
                )

            elif edge == "right":
                rectangle = QRectF(
                    view_width - margin_px - thickness_px,
                    current_pos - current_len * 0.5,
                    thickness_px,
                    current_len
                )

            elif edge == "top":
                rectangle = QRectF(
                    current_pos - current_len * 0.5,
                    margin_px,
                    current_len,
                    thickness_px
                )

            else:
                rectangle = QRectF(
                    current_pos - current_len * 0.5,
                    view_height - margin_px - thickness_px,
                    current_len,
                    thickness_px
                )

            painter.drawRoundedRect(rectangle, radius_px, radius_px)

        painter.restore()

    def draw_foreground_mask(
            self,
            painter:       QPainter,
            viewport_rect: QRectF
        ) -> None:

        if viewport_rect.isEmpty():
            return

        self.ensure_corner_masks()

        view_width  = int(viewport_rect.width())
        view_height = int(viewport_rect.height())
        corner_size = self.corner_mask_size

        painter.drawPixmap(0, 0, self.corner_mask_top_left)
        painter.drawPixmap(view_width - corner_size, 0, self.corner_mask_top_right)
        painter.drawPixmap(0, view_height - corner_size, self.corner_mask_bottom_left)
        painter.drawPixmap(view_width - corner_size, view_height - corner_size, self.corner_mask_bottom_right)

    # Cleanup

    def cleanup(self) -> None:
        for handle in self.track_label_color_handles.values():
            handle.stop_targeting()
            handle.release()

        for pos_handle, len_handle, alpha_handle in self.offscreen_indicator_handles.values():
            for handle in (pos_handle, len_handle, alpha_handle):
                handle.stop_targeting()
                handle.set_base(0.0)

        self.offscreen_indicator_active.clear()
        self.offscreen_last_targets.clear()
        self.track_label_color_handles.clear()
        self.track_label_black_ratios.clear()
        self.track_label_targets.clear()
        self.cached_text_metrics.clear()
        self.cached_hint_metrics.clear()
        self.cached_track_over_glyph.clear()

        self.cached_over_scene_x     = None
        self.cached_over_px_per_sec  = None
        self.cached_over_row_height  = None
        self.cached_over_box_spacing = None
        self.track_grid_dirty        = True