from __future__ import annotations

from PyQt6.QtGui import (
    QCursor,
    QMouseEvent
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QPoint,
    QRectF,
    QPointF,
    QObject,
    pyqtSignal
)

from PyQt6.QtWidgets import QApplication

from System.Common    import Styles
from System.Interface import Widgets

from .. import Timeline

# Mouse Controller Class

class MouseController(QObject):
    drag_scroll_requested = pyqtSignal(QPoint)
    drag_scroll_stopped   = pyqtSignal()
    scrub_scroll_requested = pyqtSignal(QPoint)
    scrub_scroll_stopped   = pyqtSignal()

    def __init__(self, conductor: Timeline.ScrollableContent) -> None:
        super().__init__(conductor)

        self.conductor            = conductor
        self.playback_manager     = conductor.playback_manager
        self.is_marquee_selecting = False
        self.is_dragging_glyphs   = False
        self.is_scrubbing_ruler   = False

    # State

    def set_glyphs_dragging(self, is_dragging: bool) -> None:
        self.is_dragging_glyphs = is_dragging

        if not is_dragging:
            self.conductor.scroll_controller.reset_edge_hit_state()

    # Boundary Clamping

    def clamp_marquee_point(
            self,
            scene_point: QPointF
        ) -> QPointF:

        top_header_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        row_stride        = self.conductor.row_height + self.conductor.box_spacing
        track_count       = len(self.conductor.track_names)

        if track_count > 0:
            bottom_boundary = top_header_height + float(track_count) * row_stride

        else:
            bottom_boundary = float(self.conductor.sceneRect().height())

        right_boundary = max(0.0, float(self.conductor.total_content_width))

        clamped_x = max(0.0, min(right_boundary, scene_point.x()))
        clamped_y = max(top_header_height, min(bottom_boundary, scene_point.y()))

        return QPointF(clamped_x, clamped_y)

    # Marquee Selection

    def start_marquee(self, event: QMouseEvent) -> None:
        clamped_point = self.clamp_marquee_point(self.conductor.mapToScene(event.pos()))

        self.conductor.glyph_controller.begin_bulk_selection()
        self.conductor.marquee_item.start_marquee(clamped_point)
        self.is_marquee_selecting = True

    def end_marquee(self) -> None:
        if not self.is_marquee_selecting:
            return

        self.conductor.marquee_item.end_marquee()
        self.is_marquee_selecting = False
        self.conductor.glyph_controller.end_bulk_selection()

        self.conductor.scroll_controller.reset_edge_hit_state()
        self.drag_scroll_stopped.emit()

    def marquee_tick(self, event: QMouseEvent) -> None:
        if not self.is_marquee_selecting:
            return

        clamped_point = self.clamp_marquee_point(self.conductor.mapToScene(event.pos()))

        self.conductor.marquee_item.update_end_point(
            clamped_point,
            animate = False
        )

        global_position = self.conductor.viewport().mapToGlobal(event.pos())
        self.drag_scroll_requested.emit(global_position)

    # Ruler Interactions

    def handle_ruler_press(self, event: QMouseEvent) -> None:
        scene_x   = float(self.conductor.mapToScene(event.pos()).x())
        clamped_x = max(0.0, min(scene_x, self.conductor.total_content_width))

        self.is_scrubbing_ruler = True

        if self.conductor.playhead_hover.isVisible():
            self.conductor.playhead_hover.hide_animated()

        if self.conductor.px_per_sec > 0.0:
            position_ms = (clamped_x / self.conductor.px_per_sec) * 1000.0
            self.conductor.playback_controller.begin_ruler_scrub(
                position_ms,
                animate_playhead = True
            )

        else:
            self.conductor.set_playhead_position_px(clamped_x, animate = True)

    def handle_ruler_scrub_move(self, event: QMouseEvent) -> None:
        scene_x   = float(self.conductor.mapToScene(event.pos()).x())
        clamped_x = max(0.0, min(scene_x, self.conductor.total_content_width))
        global_position = self.conductor.viewport().mapToGlobal(event.pos())

        if self.conductor.px_per_sec > 0.0:
            position_ms = (clamped_x / self.conductor.px_per_sec) * 1000.0
            self.conductor.playback_controller.update_ruler_scrub(position_ms)

        self.scrub_scroll_requested.emit(global_position)

    def end_ruler_scrub(self) -> None:
        if not self.is_scrubbing_ruler:
            return

        self.is_scrubbing_ruler = False
        self.conductor.playback_controller.end_ruler_scrub()
        self.conductor.scroll_controller.reset_edge_hit_state()
        self.scrub_scroll_stopped.emit()

    def handle_ruler_hover(self, event: QMouseEvent) -> None:
        playhead_hover = self.conductor.playhead_hover

        if self.is_scrubbing_ruler:
            if playhead_hover.isVisible():
                playhead_hover.hide_animated()
            return

        position_y   = event.position().y()
        waveform_end = Styles.Metrics.Waveform.Height + Styles.Metrics.Tracks.RulerHeight

        if waveform_end > position_y > 0:
            target_scene_x = float(self.conductor.mapToScene(event.pos()).x())
            is_playing     = self.playback_manager.is_playing

            playhead_hover.show_at(target_scene_x, immediate = is_playing)

        elif playhead_hover.isVisible():
            playhead_hover.hide_animated()

    # Synthetic Events

    def force_mouse_update(self) -> None:
        if (
            not self.is_marquee_selecting and
            not self.is_dragging_glyphs   and
            not self.is_scrubbing_ruler   and
            not self.conductor.playhead_hover.isVisible()
        ):
            return

        global_position = QCursor.pos()
        local_position  = self.conductor.viewport().mapFromGlobal(global_position)

        synthetic_event = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(local_position),
            QPointF(global_position),
            Qt.MouseButton.NoButton,
            QApplication.mouseButtons(),
            QApplication.keyboardModifiers()
        )

        self.process_mouse_move_event(synthetic_event)

    # Event Dispatching

    def process_mouse_press_event(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            scene_position = self.conductor.mapToScene(event.position().toPoint())
            has_glyph_under_mouse = any(
                isinstance(item, Widgets.GlyphItem) and not item.is_occluded
                for item in self.conductor.scene.items(scene_position)
            )

            if has_glyph_under_mouse:
                event.ignore()
            else:
                event.accept()

            return

        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return

        top_header_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        ruler_area        = QRectF(
            0.0,
            0.0,
            float(self.conductor.width()),
            top_header_height
        )

        if ruler_area.contains(event.position()):
            if self.playback_manager.is_playing and not self.playback_manager.is_scrubbing:
                event.accept()
                return

            self.handle_ruler_press(event)
            event.accept()

            return

        viewport_position = event.position().toPoint()
        scene_position    = self.conductor.mapToScene(viewport_position)

        has_glyph_under_mouse = any(
            isinstance(item, Widgets.GlyphItem)
            for item in self.conductor.scene.items(scene_position)
        )

        if has_glyph_under_mouse:
            event.ignore()

            return

        label_column_width = float(Styles.Metrics.Tracks.LabelWidth + Styles.Metrics.Tracks.BoxSpacing)
        click_x            = event.position().x()
        click_y            = event.position().y()

        if click_x <= label_column_width and click_y >= top_header_height:
            scene_y    = scene_position.y()
            start_y    = top_header_height + self.conductor.box_spacing
            row_stride = self.conductor.row_height + self.conductor.box_spacing

            if scene_y >= start_y:
                row_index = int((scene_y - start_y) // row_stride)

                if 0 <= row_index < len(self.conductor.track_names):
                    track_name = self.conductor.track_names[row_index]
                    self.conductor.glyph_controller.spawn_glyph_on_track(track_name)
                    event.accept()

                    return

        if self.conductor.itemAt(viewport_position):
            event.ignore()

            return

        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.start_marquee(event)

        else:
            self.conductor.glyph_controller.clear_selection()
            self.start_marquee(event)

        event.accept()

    def process_mouse_move_event(self, event: QMouseEvent) -> None:
        if self.is_scrubbing_ruler:
            self.handle_ruler_scrub_move(event)
            self.handle_ruler_hover(event)
            return

        self.marquee_tick(event)
        self.handle_ruler_hover(event)

    def process_mouse_release_event(self, event: QMouseEvent) -> None:
        if self.is_scrubbing_ruler and event.button() == Qt.MouseButton.LeftButton:
            self.end_ruler_scrub()
            return

        self.end_marquee()

    def process_mouse_leave_event(self, event: QEvent) -> None:
        self.conductor.playhead_hover.hide_animated()