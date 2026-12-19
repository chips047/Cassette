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
    marquee_ended             = pyqtSignal()
    ruler_hovered             = pyqtSignal(float)
    ruler_pressed             = pyqtSignal(float)
    ruler_dragged             = pyqtSignal(float, QPoint)
    ruler_released            = pyqtSignal()
    marquee_started           = pyqtSignal(QPointF)
    marquee_updated           = pyqtSignal(QPointF)
    ruler_unhovered           = pyqtSignal()
    selection_cleared         = pyqtSignal()
    track_label_hovered       = pyqtSignal(object)
    track_label_clicked       = pyqtSignal(str)
    drag_scroll_stopped       = pyqtSignal()
    scrub_scroll_stopped      = pyqtSignal()
    drag_scroll_requested     = pyqtSignal(QPoint)
    scrub_scroll_requested    = pyqtSignal(QPoint)
    empty_area_double_clicked = pyqtSignal(str, int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self.is_marquee_selecting = False
        self.is_dragging_glyphs   = False
        self.is_scrubbing_ruler   = False
        self.ruler_drag_started   = False
        self.ruler_press_x        = 0.0
        self.is_hovering_ruler    = False
        self.hovered_track_label  = None

        self.px_per_sec           = 300.0
        self.total_content_width  = 0.0
        self.row_height           = 40.0
        self.box_spacing          = 3.0
        self.visible_bottom       = 0.0
        self.track_names          = []
        self.is_playback_active   = False
        self.is_scrubbing         = False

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

    def set_visible_bottom(self, visible_bottom: float) -> None:
        self.visible_bottom = float(visible_bottom)

    def set_glyphs_dragging(self, is_dragging: bool) -> None:
        self.is_dragging_glyphs = is_dragging

        if not is_dragging:
            self.drag_scroll_stopped.emit()

    # Geometry Clamping

    def clamp_marquee_point(self, scene_point: QPointF) -> QPointF:
        top_header_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)

        if self.visible_bottom > 0.0:
            bottom_boundary = max(top_header_height, self.visible_bottom - 1.0)

        else:
            row_stride      = self.row_height + self.box_spacing
            track_count     = len(self.track_names)
            bottom_boundary = top_header_height + float(track_count) * row_stride if track_count > 0 else 1000.0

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
            self.ruler_drag_started = False
            self.ruler_press_x      = float(event.position().x())
            self.ruler_unhovered.emit()

            clamped_x = max(0.0, min(float(scene_pos.x()), self.total_content_width))
            self.ruler_pressed.emit(clamped_x)

            return True

        if has_glyph_under_mouse:
            return False

        clicked_track = self.resolve_track_label_at(
            event.position().x(),
            event.position().y(),
            scene_pos.y()
        )

        if clicked_track is not None:
            self.track_label_clicked.emit(clicked_track)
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
            if not self.ruler_drag_started:
                if abs(float(event.position().x()) - self.ruler_press_x) < 3.0:
                    return

                self.ruler_drag_started = True

            clamped_x = max(0.0, min(float(scene_pos.x()), self.total_content_width))
            self.ruler_dragged.emit(clamped_x, viewport_point)
            
            return

        if self.is_marquee_selecting:
            clamped_point = self.clamp_marquee_point(scene_pos)
            self.marquee_updated.emit(clamped_point)
            self.drag_scroll_requested.emit(viewport_point)
            
            return

        self.handle_ruler_hover(event, scene_pos)

        hovered_track = self.resolve_track_label_at(
            event.position().x(),
            event.position().y(),
            scene_pos.y()
        )
        self.update_hovered_track_label(hovered_track)

    def process_mouse_release(self, event: QMouseEvent) -> None:
        if self.is_scrubbing_ruler and event.button() == Qt.MouseButton.LeftButton:
            self.is_scrubbing_ruler = False
            self.ruler_drag_started = False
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

    def resolve_track_label_at(
            self,
            viewport_x: float,
            viewport_y: float,
            scene_y:    float
        ) -> str | None:

        top_header_height  = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        label_column_width = float(Styles.Metrics.Tracks.LabelWidth + Styles.Metrics.Tracks.BoxSpacing)

        if viewport_x > label_column_width or viewport_y < top_header_height:
            return None

        start_y    = top_header_height + self.box_spacing
        row_stride = self.row_height + self.box_spacing

        if scene_y < start_y:
            return None

        row_index = int((scene_y - start_y) // row_stride)

        if 0 <= row_index < len(self.track_names):
            return self.track_names[row_index]

        return None

    def update_hovered_track_label(self, track_name: str | None) -> None:
        if track_name == self.hovered_track_label:
            return

        self.hovered_track_label = track_name
        self.track_label_hovered.emit(track_name)

    def handle_leave(self) -> None:
        if self.is_hovering_ruler:
            self.is_hovering_ruler = False
            self.ruler_unhovered.emit()

        self.update_hovered_track_label(None)