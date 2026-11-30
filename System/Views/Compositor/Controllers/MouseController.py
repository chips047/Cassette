from __future__ import annotations

from PyQt6.QtGui import QMouseEvent

from PyQt6.QtCore import (
    Qt,
    QPoint,
    QPointF,
    QObject,
    pyqtSignal
)

from System.Common import Styles

# Mouse Controller

class MouseController(QObject):
    marquee_ended              = pyqtSignal()
    ruler_hovered              = pyqtSignal(float)
    ruler_pressed              = pyqtSignal(float)
    ruler_dragged              = pyqtSignal(float, QPoint)
    ruler_released             = pyqtSignal()
    marquee_started            = pyqtSignal(QPointF)
    marquee_updated            = pyqtSignal(QPointF)
    ruler_unhovered            = pyqtSignal()
    selection_cleared          = pyqtSignal()
    track_label_clicked        = pyqtSignal(str)
    drag_scroll_stopped        = pyqtSignal()
    scrub_scroll_stopped       = pyqtSignal()
    drag_scroll_requested      = pyqtSignal(QPoint)
    scrub_scroll_requested     = pyqtSignal(QPoint)
    empty_area_double_clicked  = pyqtSignal(str, int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.is_marquee_selecting = False
        self.is_dragging_glyphs   = False
        self.is_scrubbing_ruler   = False
        self.is_hovering_ruler    = False

        self.px_per_sec          = 300.0
        self.total_content_width = 0.0
        self.row_height          = 40.0
        self.box_spacing         = 3.0
        self.track_names         = []
        self.is_playback_active  = False
        self.is_scrubbing        = False

    # Synchronized Properties

    def set_environment(
            self,
            px_per_sec:          float,
            total_content_width: float,
            row_height:          float,
            box_spacing:         float,
            track_names:         list[str],
            is_playback_active:  bool,
            is_scrubbing:        bool
        ) -> None:

        self.px_per_sec          = max(0.001, float(px_per_sec))
        self.total_content_width = max(0.0, float(total_content_width))
        self.row_height          = float(row_height)
        self.box_spacing         = float(box_spacing)
        self.track_names         = track_names
        self.is_playback_active  = is_playback_active
        self.is_scrubbing        = is_scrubbing

    def set_glyphs_dragging(self, is_dragging: bool) -> None:
        self.is_dragging_glyphs = is_dragging

        if not is_dragging:
            self.drag_scroll_stopped.emit()

    # Geometry Clamping

    def clamp_marquee_point(self, scene_point: QPointF) -> QPointF:
        top_header_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        row_stride        = self.row_height + self.box_spacing
        track_count       = len(self.track_names)

        if track_count > 0:
            bottom_boundary = top_header_height + float(track_count) * row_stride

        else:
            bottom_boundary = 1000.0

        right_boundary = max(0.0, float(self.total_content_width))
        clamped_x      = max(0.0, min(right_boundary, scene_point.x()))
        clamped_y      = max(top_header_height, min(bottom_boundary, scene_point.y()))

        return QPointF(clamped_x, clamped_y)

    # Event Processing

    def process_mouse_press(
            self,
            event:                 QMouseEvent,
            scene_pos:             QPointF,
            has_glyph_under_mouse: bool,
            has_item_under_mouse:  bool
        ) -> bool:

        if event.button() == Qt.MouseButton.RightButton:
            return False

        if event.button() != Qt.MouseButton.LeftButton:
            return False

        top_header_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)

        if event.position().y() < top_header_height:
            if self.is_playback_active and not self.is_scrubbing:
                return True

            self.is_scrubbing_ruler = True
            self.ruler_unhovered.emit()

            clamped_x = max(0.0, min(float(scene_pos.x()), self.total_content_width))
            self.ruler_pressed.emit(clamped_x)

            return True

        if has_glyph_under_mouse:
            return False

        label_column_width = float(Styles.Metrics.Tracks.LabelWidth + Styles.Metrics.Tracks.BoxSpacing)

        if event.position().x() <= label_column_width and event.position().y() >= top_header_height:
            start_y    = top_header_height + self.box_spacing
            row_stride = self.row_height + self.box_spacing

            if scene_pos.y() >= start_y:
                row_index = int((scene_pos.y() - start_y) // row_stride)

                if 0 <= row_index < len(self.track_names):
                    self.track_label_clicked.emit(self.track_names[row_index])
                    return True

        if has_item_under_mouse:
            return False

        if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.selection_cleared.emit()

        clamped_point             = self.clamp_marquee_point(scene_pos)
        self.is_marquee_selecting = True
        self.marquee_started.emit(clamped_point)

        return True

    def process_mouse_move(
            self,
            event:          QMouseEvent,
            scene_pos:      QPointF,
            viewport_point: QPoint
        ) -> None:

        if self.is_scrubbing_ruler:
            clamped_x = max(0.0, min(float(scene_pos.x()), self.total_content_width))
            self.ruler_dragged.emit(clamped_x, viewport_point)
            return

        if self.is_marquee_selecting:
            clamped_point = self.clamp_marquee_point(scene_pos)
            self.marquee_updated.emit(clamped_point)
            self.drag_scroll_requested.emit(viewport_point)
            return

        self.handle_ruler_hover(event, scene_pos)

    def process_mouse_release(
            self,
            event: QMouseEvent
        ) -> None:

        if self.is_scrubbing_ruler and event.button() == Qt.MouseButton.LeftButton:
            self.is_scrubbing_ruler = False
            self.ruler_released.emit()
            self.scrub_scroll_stopped.emit()
            return

        if self.is_marquee_selecting:
            self.is_marquee_selecting = False
            self.marquee_ended.emit()
            self.drag_scroll_stopped.emit()

    def process_double_click(
            self,
            event:                 QMouseEvent,
            scene_pos:             QPointF,
            has_glyph_under_mouse: bool
        ) -> bool:

        if event.button() != Qt.MouseButton.LeftButton or has_glyph_under_mouse:
            return False

        top_header_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)

        if event.position().y() < top_header_height:
            return False

        start_y    = top_header_height + self.box_spacing
        row_stride = self.row_height + self.box_spacing

        if scene_pos.y() >= start_y and scene_pos.x() >= 0.0:
            row_index = int((scene_pos.y() - start_y) // row_stride)

            if 0 <= row_index < len(self.track_names):
                track_name = self.track_names[row_index]
                time_ms    = int(max(0.0, (scene_pos.x() / self.px_per_sec) * 1000.0))
                self.empty_area_double_clicked.emit(track_name, time_ms)

                return True

        return False

    def should_sync_mouse_on_scroll(self) -> bool:
        return (
            self.is_marquee_selecting or
            self.is_dragging_glyphs   or
            self.is_scrubbing_ruler   or
            self.is_hovering_ruler
        )

    def handle_ruler_hover(
            self,
            event:     QMouseEvent,
            scene_pos: QPointF
        ) -> None:

        if self.is_scrubbing_ruler:
            if self.is_hovering_ruler:
                self.is_hovering_ruler = False
                self.ruler_unhovered.emit()

            return

        top_header_height = Styles.Metrics.Waveform.Height + Styles.Metrics.Tracks.RulerHeight

        if 0 < event.position().y() < top_header_height:
            self.is_hovering_ruler = True
            self.ruler_hovered.emit(float(scene_pos.x()))

        elif self.is_hovering_ruler:
            self.is_hovering_ruler = False
            self.ruler_unhovered.emit()

    def handle_leave(self) -> None:
        if self.is_hovering_ruler:
            self.is_hovering_ruler = False
            self.ruler_unhovered.emit()