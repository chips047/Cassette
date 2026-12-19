from __future__ import annotations

from PyQt6.QtCore import (
    Qt,
    QRectF
)

from PyQt6.QtGui import (
    QPen,
    QColor,
    QPainter,
    QPaintEvent
)

from PyQt6.QtWidgets import (
    QWidget,
    QSizePolicy,
    QGraphicsItem
)

from System.Common import (
    Utils,
    Styles
)

from System.Interface import (
    Timing,
    Widgets
)

from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

# List Canvas

class GlyphCacheListCanvas(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.rows           = []
        self.row_height_px  = 24
        self.row_font       = Utils.NType(9)

        self.cached_color   = QColor(85, 255, 85)
        self.uncached_color = QColor(255, 170, 0)
        self.mismatch_color = QColor(255, 68, 68)
        self.occluded_color = QColor(120, 200, 255)
        self.text_color     = QColor(220, 220, 220)
        self.divider_color  = QColor(
            255,
            255,
            255,
            20
        )

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.row_height_px)

    def set_rows(self, rows: list[dict[str, object]]) -> None:
        self.rows     = rows
        target_height = max(self.row_height_px, len(rows) * self.row_height_px)

        if self.height() != target_height:
            self.setFixedHeight(target_height)
            self.updateGeometry()

        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setFont(self.row_font)

        if not self.rows:
            painter.setPen(self.text_color)
            painter.drawText(
                QRectF(
                    4.0,
                    0.0,
                    float(self.width() - 8),
                    float(self.row_height_px)
                ),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                "No glyphs match current filter."
            )

            painter.end()

            return

        first_row = max(0, event.rect().top() // self.row_height_px)
        last_row  = min(len(self.rows) - 1, event.rect().bottom() // self.row_height_px)

        for row_index in range(first_row, last_row + 1):
            row_data   = self.rows[row_index]
            top_px     = float(row_index * self.row_height_px)
            row_width  = float(self.width())
            row_height = float(self.row_height_px)

            status_text = str(row_data["status"])

            if status_text == "MISMATCH":
                status_color = self.mismatch_color

            elif status_text == "CACHED":
                status_color = self.cached_color

            else:
                status_color = self.uncached_color

            painter.setPen(status_color)
            painter.drawText(
                QRectF(
                    4.0,
                    top_px,
                    82.0,
                    row_height
                ),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                status_text
            )

            glyph_header = f"#{row_data['glyph_id']}  T{row_data['track']}  {row_data['start']}ms ({row_data['duration']}ms)"
            
            painter.setPen(self.text_color)
            painter.drawText(
                QRectF(
                    90.0,
                    top_px,
                    220.0,
                    row_height
                ),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                glyph_header
            )

            reason_text = str(row_data["reason"])
            reason_pen  = self.occluded_color if row_data["is_occluded"] and status_text == "CACHED" else status_color

            painter.setPen(reason_pen)
            painter.drawText(
                QRectF(
                    314.0,
                    top_px,
                    max(40.0, row_width - 318.0),
                    row_height
                ),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                reason_text
            )

            painter.setPen(QPen(self.divider_color, 1.0))
            painter.drawLine(
                0,
                int(top_px + row_height - 1),
                int(row_width),
                int(top_px + row_height - 1)
            )

        painter.end()

# Glyph Cache Debug Window

class GlyphCacheDebugWindow(FloatingWindowGPU):
    def __init__(
            self,
            conductor: object,
            parent:    QWidget | None = None
        ) -> None:

        super().__init__(
            title                      = "Glyph Cache",
            parent                     = parent or conductor,
            margin                     = 40,
            dialog                     = False,
            stays_on_top               = True,
            max_tilt_angle             = 6,
            enable_audioplayer_effects = False
        )

        self.conductor      = conductor
        self.current_filter = "All"

        self.setup_ui()
        self.setup_refresh_timer()
        self.refresh_state()

    # Setup

    def setup_ui(self) -> None:
        self.summary_label = Widgets.DescriptionLabel("Waiting for glyphs...", 580)
        self.summary_label.setMinimumWidth(580)

        self.filter_selector = Widgets.Selector(
            items         = ["All", "Uncached", "Cached", "Mismatch"],
            default_index = 0
        )
        
        self.filter_selector.selectionChanged.connect(self.on_filter_changed)

        self.scroll_area = Widgets.ElasticScrollArea(self, Styles.Colors.Floating.Background)
        self.scroll_area.setFixedWidth(580)
        self.scroll_area.setFixedHeight(320)

        self.list_canvas = GlyphCacheListCanvas(self)
        self.scroll_area.add_widget(self.list_canvas)

        self.close_button = Widgets.ButtonWithOutlineSlim("Close")
        self.close_button.clicked.connect(self.on_cancel)

        self.content_layout.addWidget(self.summary_label)
        self.content_layout.addWidget(self.filter_selector)
        self.content_layout.addWidget(self.scroll_area)
        self.content_layout.addWidget(self.close_button)

    def setup_refresh_timer(self) -> None:
        self.refresh_timer = Timing.Timer(
            interval   = 100,
            callback   = self.refresh_state,
            auto_start = True,
            parent     = self
        )

    # Filter Handlers

    def on_filter_changed(
            self,
            index: int,
            title: str
        ) -> None:

        self.current_filter = title
        self.refresh_state()

    # State Collection

    def refresh_state(self) -> None:
        if self.conductor is None or self.conductor.glyph_controller is None:
            self.summary_label.setText("No active composition.")
            self.list_canvas.set_rows([])

            return

        glyph_controller = self.conductor.glyph_controller
        scale_controller = self.conductor.scale_controller

        total_count    = 0
        cached_count   = 0
        uncached_count = 0
        selected_count = 0
        occluded_count = 0
        mismatch_count = 0
        reason_counts  = {}
        filtered_rows  = []

        for glyph_id, item in sorted(glyph_controller.glyph_items.items()):
            total_count += 1

            actual_cached   = item.cacheMode() == QGraphicsItem.CacheMode.DeviceCoordinateCache
            expected_cached = item.should_use_cache()
            reasons         = item.get_cache_block_reasons()
            is_mismatch     = actual_cached != expected_cached
            is_selected     = item.isSelected()
            is_occluded     = item.is_occluded

            if actual_cached:
                cached_count += 1

            else:
                uncached_count += 1

            if is_selected:
                selected_count += 1

            if is_occluded:
                occluded_count += 1

            if is_mismatch:
                mismatch_count += 1

            for reason in reasons:
                reason_counts[reason] = reason_counts.get(reason, 0) + 1

            if is_mismatch:
                status_text = "MISMATCH"
                reason_text = f"actual={actual_cached} expected={expected_cached} ({', '.join(reasons) or 'ok'})"

            elif actual_cached:
                status_text = "CACHED"
                reason_text = "DeviceCoordinateCache"

            else:
                status_text = "NOCACHE"
                reason_text = ", ".join(reasons)

            if is_occluded:
                reason_text = f"{reason_text} [occluded]"

            if not self.matches_filter(actual_cached, is_mismatch):
                continue

            filtered_rows.append(
                {
                    "glyph_id":    glyph_id,
                    "track":       item.track,
                    "start":       item.start_ms,
                    "duration":    item.duration_ms,
                    "status":      status_text,
                    "reason":      reason_text,
                    "is_occluded": is_occluded
                }
            )

        self.update_summary_text(
            total_count      = total_count,
            cached_count     = cached_count,
            uncached_count   = uncached_count,
            selected_count   = selected_count,
            occluded_count   = occluded_count,
            mismatch_count   = mismatch_count,
            reason_counts    = reason_counts,
            glyph_controller = glyph_controller,
            scale_controller = scale_controller
        )

        self.list_canvas.set_rows(filtered_rows)
        self.scroll_area.update_canvas_geometry()

        limit_px = self.scroll_area.calculate_maximum_scroll()

        if self.scroll_area.raw_scroll_position > limit_px:
            self.scroll_area.raw_scroll_position = limit_px
            self.scroll_area.apply_content_position()

    def matches_filter(
            self,
            actual_cached: bool,
            is_mismatch:   bool
        ) -> bool:

        if self.current_filter == "Uncached":
            return not actual_cached

        if self.current_filter == "Cached":
            return actual_cached

        if self.current_filter == "Mismatch":
            return is_mismatch

        return True

    def update_summary_text(
            self,
            total_count:      int,
            cached_count:     int,
            uncached_count:   int,
            selected_count:   int,
            occluded_count:   int,
            mismatch_count:   int,
            reason_counts:    dict[str, int],
            glyph_controller: object,
            scale_controller: object
        ) -> None:

        cached_percent = (cached_count / total_count) * 100.0 if total_count > 0 else 0.0
        controller_tag = "ON" if glyph_controller.caching_active else "OFF"
        zoom_h_tag     = "H" if scale_controller.scale_anim_active else "-"
        zoom_v_tag     = "V" if scale_controller.vertical_anim_active else "-"
        mismatch_color = "#FF4444" if mismatch_count > 0 else "#55FF55"

        if reason_counts:
            reasons_line = " | ".join(f"{name}: {count}" for name, count in sorted(reason_counts.items()))

        else:
            reasons_line = "none"

        summary_text = (
            f"Total: `{total_count}`  |  "
            f'Cached: <span style="color: #55FF55; font-weight: bold;">{cached_count}</span> ({cached_percent:.0f}%)  |  '
            f'NoCache: <span style="color: #FFAA00; font-weight: bold;">{uncached_count}</span>\n'
            f"Selected: `{selected_count}`  |  Occluded: `{occluded_count}`  |  "
            f'Mismatch: <span style="color: {mismatch_color}; font-weight: bold;">{mismatch_count}</span>\n'
            f"Controller cache: `{controller_tag}`  |  Zoom active: `{zoom_h_tag}/{zoom_v_tag}`\n"
            f"Reasons: `{reasons_line}`"
        )

        self.summary_label.setText(summary_text)

    # Lifecycle

    def exit(self) -> None:
        self.on_cancel()

    def really_close(self) -> None:
        if self.refresh_timer.isActive():
            self.refresh_timer.stop()

        self.conductor = None
        super().really_close()