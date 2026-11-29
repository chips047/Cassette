from __future__ import annotations

import os

from loguru import logger

from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from PyQt6.QtGui import (
    QPen,
    QBrush,
    QColor,
    QImage,
    QPixmap,
    QPainter,
    QTransform,
    QMouseEvent,
    QWheelEvent,
    QPainterPath,
    QResizeEvent,
    QLinearGradient,
    QContextMenuEvent,
    QNativeGestureEvent,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QLineF,
    QRectF,
    QTimer,
    QPoint,
    QPointF,
    pyqtSignal,
    QElapsedTimer
)

from PyQt6.QtWidgets import (
    QWidget,
    QGestureEvent,
    QGraphicsView,
    QPinchGesture,
    QGraphicsScene,
    QMessageBox
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Services import MediaConverter, ProjectSaver

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

from System.Interface import (
    Timing,
    Widgets,
    Windows
)

from . import Controllers

# Scrollable Content Class

class ScrollableContent(Lifecycle.LoomAnimationMixin, QGraphicsView):
    playhead_moved_ms         = pyqtSignal(float)
    playhead_moved_normalized = pyqtSignal(float)
    zoom_changed              = pyqtSignal(float)
    content_scrolled          = pyqtSignal(float)
    context_menu_opened       = pyqtSignal()
    dialog_cancelled          = pyqtSignal(str)
    speed_control_used        = pyqtSignal()
    speed_cycle_requested     = pyqtSignal()
    effect_cycle_requested    = pyqtSignal()
    playground_requested      = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)

        self.configure_view()
        self.init_state(parent)
        self.setup_ui()
        self.init_controllers()

    # Setup

    def configure_view(self) -> None:
        if Constants.current_settings["gpu"]:
            self.gl_viewport = QOpenGLWidget()
            self.gl_viewport.frameSwapped.connect(self.on_frame_swapped)

            self.fps_timer   = QElapsedTimer()
            self.frame_count = 0

            self.fps_timer.start()

            self.setViewport(self.gl_viewport)

        self.setOptimizationFlags(
            QGraphicsView.OptimizationFlag.DontSavePainterState |
            QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing
        )

        if Constants.current_settings["antialiasing"]:
            self.setRenderHint(QPainter.RenderHint.Antialiasing)

        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)

        self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.BspTreeIndex)

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.viewport().grabGesture(Qt.GestureType.PinchGesture)

    def init_state(self, parent: QWidget) -> None:
        self.playback_manager        = parent.playback_manager
        self.composition             = None
        self.track_names             = []
        self.total_content_width     = 0.0

        self.edge_bump_offset        = 0.0
        self.edge_bump_side          = 0
        self.edge_bump_alpha         = 0.0

        self.tutorial_window         = None
        self.glyph_visualizer        = None
        self.cache_debug_window      = None

        self.cached_label_scene_x    = None
        self.cached_label_px_per_sec = None
        self.cached_track_over_glyph = {}
        self.track_grid_dirty        = True

        Constants.current_settings.setting_changed.connect(self.on_debug_setting_changed)
        Constants.current_settings.settings_reloaded.connect(self.sync_cache_debug_window)

        self.ruler_font                = Utils.NType(10)
        self.track_label_font          = Utils.NType(12)
        self.track_label_black_ratios  = {}
        self.track_label_targets       = {}
        self.track_label_color_handles = {}

        self.cached_background_color = QColor(0, 0, 0)
        self.cached_foreground_color = QColor(31, 31, 31)
        self.cached_ruler_pen        = QPen(QColor(255, 255, 255), 0.5)
        self.cached_beat_pen         = QPen(QColor(Styles.Colors.Waveline.BeatColor), 1, Qt.PenStyle.DotLine)

        self.cached_track_name_white_color = QColor(255, 255, 255)
        self.cached_track_name_black_color = QColor(0, 0, 0)
        self.cached_track_name_white_pen   = QPen(self.cached_track_name_white_color)
        self.cached_track_name_black_pen   = QPen(self.cached_track_name_black_color)

        self.cached_foreground_mask  = None
        self.cached_foreground_size  = None

        self.pending_stagger_spawn = False
        self.waveform_fade_tiles: dict[int, QPixmap] = {}
        self.scene_index_method_before_scaling = None
        self.media_import_workers: dict[int, MediaConverter.QThread] = {}

    def setup_ui(self) -> None:
        self.scroll_tick_connected = False

        self.tooltip        = Widgets.Tooltip(self)
        self.playhead       = Widgets.PlayheadItem(self)
        self.marquee_item   = Widgets.MarqueeItem(self.playback_manager)
        self.playhead_hover = Widgets.HoverPlayheadItem(self, Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)

        for item in (self.playhead, self.playhead_hover, self.marquee_item):
            self.scene.addItem(item)

        self.playhead_hover.hide()

        self.setStyleSheet("border: none;")

    def init_controllers(self) -> None:
        self.playback_controller     = Controllers.PlaybackController(self)
        self.scroll_controller       = Controllers.ScrollController(self)
        self.scale_controller        = Controllers.ScaleController(self)
        self.waveform_controller     = Controllers.WaveformController(self)
        self.context_menu_controller = Controllers.ContextMenuController(self)

        self.playback_controller.playhead_moved_ms.connect(self.playhead_moved_ms.emit)
        self.playback_controller.playhead_moved_normalized.connect(self.playhead_moved_normalized.emit)
        self.playback_controller.playhead_updated_px.connect(self.scroll_controller.on_playhead_moved)
        self.playback_controller.playback_started.connect(self.scroll_controller.on_playback_started)
        self.playback_controller.playback_stopped.connect(self.scroll_controller.on_playback_stopped)

        self.scale_controller.zoom_changed.connect(self.zoom_changed.emit)

        self.context_menu_controller.context_menu_opened.connect(self.context_menu_opened.emit)
        self.context_menu_controller.dialog_cancelled.connect(self.dialog_cancelled.emit)

        self.waveform_controller.tile_ready.connect(self.scale_controller.on_tile_ready)
        self.scale_controller.scale_started.connect(self.on_scale_started)
        self.scale_controller.scale_finished.connect(self.waveform_controller.advance_generation_and_clear)
        self.scale_controller.scale_finished.connect(self.clear_waveform_fade_tiles)
        self.scale_controller.view_synchronized.connect(self.playback_controller.handle_view_synchronized)

        self.glyph_controller    = None
        self.mouse_controller    = None
        self.keyboard_controller = None

    # Properties

    @property
    def row_height(self) -> float:
        return self.scale_controller.row_height

    @property
    def box_height(self) -> float:
        return self.scale_controller.box_height

    @property
    def box_spacing(self) -> float:
        return self.scale_controller.box_spacing

    @property
    def px_per_sec(self) -> float:
        return self.scale_controller.px_per_sec

    @px_per_sec.setter
    def px_per_sec(self, value: float) -> None:
        self.scale_controller.px_per_sec = value

    @property
    def target_px_per_sec(self) -> float:
        return self.scale_controller.target_px_per_sec

    @target_px_per_sec.setter
    def target_px_per_sec(self, value: float) -> None:
        self.scale_controller.target_px_per_sec = value

    @property
    def scale_anim_active(self) -> bool:
        return self.scale_controller.scale_anim_active

    @scale_anim_active.setter
    def scale_anim_active(self, value: bool) -> None:
        self.scale_controller.scale_anim_active = value

    @property
    def waveform_tiles(self) -> dict[int, QPixmap]:
        return self.waveform_controller.waveform_tiles

    @property
    def tile_width(self) -> int:
        return self.waveform_controller.tile_width

    # Lifecycle

    def load_composition(self, composition: ProjectSaver.Composition) -> None:
        self.waveform_controller.prepare_audio()
        self.playback_controller.attach_playback_signals()

        self.composition = composition
        self.playback_manager.speed_changed.connect(self.composition.syncer.set_speed)
        self.composition.syncer.error_occurred.connect(self.show_error_dialog)
        self.composition.syncer.high_ping_detected.connect(self.handle_high_ping_warning)

        self.track_names = composition.track_names

        self.glyph_controller    = Controllers.GlyphController(self)
        self.mouse_controller    = Controllers.MouseController(self)
        self.keyboard_controller = Controllers.KeyboardController(self)

        self.connect_composition_signals()

        self.scale_controller.setup_initial_vertical_scale()

        self.glyph_visualizer = Windows.GlyphVisualizer(self, self.composition.model)

        self.update_scene_rect()
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().minimum())
        self.playback_controller.set_playhead_position_ms(0.0, animate = False)
        self.playback_controller.initial_start_position_ms = 0.0
        self.pending_stagger_spawn = True
        self.glyph_controller.create_glyph_items(self.composition.glyphs.keys(), True, False, True, True)

        self.update()
        QTimer.singleShot(0, self.finalize_scene_layout)

        self.glyph_visualizer.show()

        self.playhead_moved_ms.connect(self.glyph_visualizer.on_playhead_scrubbed)
        self.composition.glyphs.visualizator_changed_callback = self.glyph_visualizer.on_visualizator_data_changed

        self.glyph_visualizer.set_schedule(self.composition.glyphs.visualizator_data)
        self.glyph_visualizer.update_levels_for_time(0.0)

        self.sync_cache_debug_window()

    def connect_composition_signals(self) -> None:
        self.horizontalScrollBar().valueChanged.connect(self.mouse_controller.force_mouse_update)
        self.horizontalScrollBar().sliderMoved.connect(lambda value: self.scroll_controller.notify_user_scroll())
        self.horizontalScrollBar().actionTriggered.connect(lambda action: self.scroll_controller.notify_user_scroll())

        self.mouse_controller.drag_scroll_requested.connect(self.scroll_controller.process_drag_position)
        self.mouse_controller.drag_scroll_stopped.connect(self.scroll_controller.stop_drag)
        self.mouse_controller.scrub_scroll_requested.connect(self.scroll_controller.process_scrub_drag_position)
        self.mouse_controller.scrub_scroll_stopped.connect(self.scroll_controller.stop_scrub_drag)

        self.scale_controller.scale_finished.connect(self.glyph_controller.update_all_glyphs)
        self.scale_controller.scale_updated.connect(self.glyph_controller.update_all_glyphs)
        self.scale_controller.animation_state_changed.connect(self.scroll_controller.set_scale_animation_active)
        self.scale_controller.animation_state_changed.connect(self.on_scale_animation_state_changed)

        self.glyph_controller.drag_state_changed.connect(self.mouse_controller.set_glyphs_dragging)
        self.glyph_controller.drag_state_changed.connect(self.invalidate_track_grid_cache)
        self.glyph_controller.elements_changed.connect(self.parent().on_elements_changed)
        self.glyph_controller.elements_changed.connect(self.invalidate_track_grid_cache)
        self.glyph_controller.glyph_moved_or_resized.connect(self.invalidate_track_grid_cache)

        self.context_menu_controller.delete_requested.connect(self.glyph_controller.delete_selected_glyphs)
        self.context_menu_controller.copy_requested.connect(self.glyph_controller.copy_glyphs)
        self.context_menu_controller.paste_requested.connect(self.glyph_controller.paste_glyphs)
        self.context_menu_controller.cut_requested.connect(self.glyph_controller.cut_glyphs)
        self.context_menu_controller.modify_property_requested.connect(self.glyph_controller.modify_selected_glyphs)
        self.context_menu_controller.apply_effect_requested.connect(self.glyph_controller.apply_effect_to_glyphs)
        self.context_menu_controller.apply_segments_requested.connect(self.glyph_controller.apply_segments_to_glyphs)
        self.context_menu_controller.reset_segments_requested.connect(self.glyph_controller.reset_selected_glyph_segments)

        self.keyboard_controller.undo_requested.connect(self.glyph_controller.undo)
        self.keyboard_controller.redo_requested.connect(self.glyph_controller.redo)
        self.keyboard_controller.copy_requested.connect(self.glyph_controller.copy_glyphs)
        self.keyboard_controller.paste_requested.connect(self.glyph_controller.paste_glyphs)
        self.keyboard_controller.cut_requested.connect(self.glyph_controller.cut_glyphs)
        self.keyboard_controller.duplicate_requested.connect(self.glyph_controller.duplicate_selected_glyphs)
        self.keyboard_controller.select_all_requested.connect(self.glyph_controller.select_all_glyphs)
        self.keyboard_controller.select_track_requested.connect(self.glyph_controller.select_all_on_same_track)
        self.keyboard_controller.delete_requested.connect(self.glyph_controller.delete_selected_glyphs)
        self.keyboard_controller.brightness_adjust_requested.connect(self.glyph_controller.adjust_selected_brightness)
        self.keyboard_controller.spawn_track_glyph_requested.connect(self.glyph_controller.spawn_glyph_on_track)
        self.keyboard_controller.escape_requested.connect(self.glyph_controller.handle_escape)
        self.keyboard_controller.scale_requested.connect(self.scale_view)
        self.keyboard_controller.brightness_dialog_requested.connect(self.brightness_control_popup)
        self.keyboard_controller.duration_dialog_requested.connect(self.duration_control_popup)
        self.keyboard_controller.speed_cycle_requested.connect(self.speed_cycle_requested.emit)
        self.keyboard_controller.effect_cycle_requested.connect(self.effect_cycle_requested.emit)
        self.keyboard_controller.segments_dialog_requested.connect(self.context_menu_controller.segment_control_popup)
        self.keyboard_controller.align_glyph_ends_requested.connect(self.glyph_controller.align_selected_glyph_ends_to_playhead)
        self.keyboard_controller.align_glyph_starts_requested.connect(self.glyph_controller.align_selected_glyph_starts_to_playhead)
        self.keyboard_controller.shift_segments_requested.connect(self.glyph_controller.shift_selected_glyph_segments)
        self.keyboard_controller.navigate_glyph_requested.connect(self.glyph_controller.navigate_glyph)
        self.keyboard_controller.playground_requested.connect(self.playground_requested.emit)
        self.keyboard_controller.move_track_up_requested.connect(lambda: self.glyph_controller.move_selected_glyphs_vertical(-1))
        self.keyboard_controller.move_track_down_requested.connect(lambda: self.glyph_controller.move_selected_glyphs_vertical(1))
        self.keyboard_controller.zoom_selection_requested.connect(self.scale_controller.zoom_to_selection)
        self.keyboard_controller.zoom_fit_requested.connect(self.scale_controller.zoom_to_fit)

    def on_scale_started(self) -> None:
        visible_range = self.mapToScene(self.viewport().rect()).boundingRect()
        first_tile = max(0, int(visible_range.left() // self.tile_width) - 1)
        last_tile = int(visible_range.right() // self.tile_width) + 1
        self.waveform_fade_tiles = {
            index: tile
            for index in range(first_tile, last_tile + 1)
            if (tile := self.waveform_tiles.get(index)) is not None
        }

    def clear_waveform_fade_tiles(self) -> None:
        self.waveform_fade_tiles.clear()

    def handle_high_ping_warning(self, latency_ms: float) -> None:
        self.tooltip.show_tooltip_at(
            f"High phone latency: {int(latency_ms)} ms",
            plan_hide          = True,
            attach_to_selected = False
        )

    def unload_composition(self) -> None:
        logger.warning("Unloading composition and clearing state")

        if self.composition:
            self.composition.cancel_video_expansions()

        if self.glyph_controller and self.media_import_workers:
            self.glyph_controller.delete_glyphs(
                list(self.media_import_workers),
                push_undo = False
            )

        for worker in self.media_import_workers.values():
            worker.requestInterruption()

            if isinstance(worker, MediaConverter.VideoConversionWorker):
                worker.video_ready.disconnect(self.handle_video_import_ready)

            else:
                worker.image_ready.disconnect(self.handle_image_import_ready)

            worker.failed.disconnect(self.handle_media_import_failed)

            if not worker.isRunning():
                worker.deleteLater()

            else:
                worker.finished.connect(worker.deleteLater)

        self.media_import_workers.clear()

        self.stop_scroll_tick()
        self.scroll_controller.cleanup()
        self.playback_controller.cleanup()
        self.scale_controller.cleanup()
        self.clear_waveform_fade_tiles()
        self.waveform_controller.advance_generation_and_clear()
        self.waveform_controller.thread_pool.waitForDone(300)

        for handle in self.track_label_color_handles.values():
            handle.stop_targeting()
            handle.release()

        self.track_label_color_handles.clear()
        self.track_label_black_ratios.clear()
        self.track_label_targets.clear()

        if self.scale_controller and self.glyph_controller:
            try:
                self.scale_controller.scale_finished.disconnect(self.glyph_controller.update_all_glyphs)

            except (TypeError, RuntimeError):
                pass

            try:
                self.scale_controller.scale_updated.disconnect(self.glyph_controller.update_all_glyphs)

            except (TypeError, RuntimeError):
                pass

        if self.mouse_controller:
            try:
                self.horizontalScrollBar().valueChanged.disconnect(self.mouse_controller.force_mouse_update)

            except (TypeError, RuntimeError):
                pass

            try:
                self.mouse_controller.drag_scroll_requested.disconnect(self.scroll_controller.process_drag_position)

            except (TypeError, RuntimeError):
                pass

            try:
                self.mouse_controller.drag_scroll_stopped.disconnect(self.scroll_controller.stop_drag)

            except (TypeError, RuntimeError):
                pass

            try:
                self.mouse_controller.scrub_scroll_requested.disconnect(self.scroll_controller.process_scrub_drag_position)

            except (TypeError, RuntimeError):
                pass

            try:
                self.mouse_controller.scrub_scroll_stopped.disconnect(self.scroll_controller.stop_scrub_drag)

            except (TypeError, RuntimeError):
                pass

        if self.glyph_controller:
            self.glyph_controller.clear_glyphs()

        syncer = self.composition.syncer if self.composition else None

        if self.composition:
            self.composition.update_progress()
            self.composition.cleanup()
            self.composition.syncer.stop()
            self.composition.syncer.set_speed(1.0)
            self.composition.syncer.full_load({})
            self.composition.syncer.set_composition(None)
            self.composition.syncer.error_occurred.disconnect(self.show_error_dialog)
            self.composition.syncer.high_ping_detected.disconnect(self.handle_high_ping_warning)

            self.composition = None

        if syncer is not None:
            try:
                self.playback_manager.speed_changed.disconnect(syncer.set_speed)

            except (TypeError, RuntimeError):
                pass

        logger.warning("Syncer stopped")

        if self.glyph_visualizer:
            self.glyph_visualizer.exit()
            self.glyph_visualizer = None

        if self.cache_debug_window:
            self.cache_debug_window.exit()
            self.cache_debug_window = None

        if self.glyph_controller:
            self.glyph_controller.elements_changed.disconnect()

        if self.keyboard_controller:
            self.keyboard_controller.cleanup_shortcuts()

        self.glyph_controller    = None
        self.mouse_controller    = None
        self.keyboard_controller = None
        self.track_names         = []

        self.cached_label_scene_x    = None
        self.cached_label_px_per_sec = None
        self.cached_track_over_glyph.clear()
        self.track_grid_dirty        = True

        logger.warning("Controllers and caches cleared")

    def check_tutorial(self) -> bool:
        if Constants.current_settings.get("_tutorial_shown"):
            return False

        self.tutorial_window = Windows.Tutorial(self.composition.get_playback_audio_path(), self)

        QTimer.singleShot(0, self.tutorial_window.show)

        return True

    def show_error_dialog(
            self,
            title:   str,
            message: str
        ) -> None:

        Windows.ErrorWindow(title, message, "Oh nah").exec()

    # Geometry

    def update_scene_rect(self) -> None:
        audio_duration_sec = self.playback_manager.duration_ms / 1000.0
        glyph_end_ms       = max(
            (
                glyph["start"] + glyph["duration"]
                for glyph in self.composition.glyphs.values()
            ),
            default = 0
        ) if self.composition else 0
        visible_duration_sec = audio_duration_sec if audio_duration_sec > 0 else glyph_end_ms / 1000.0
        viewport_width       = self.viewport().width()

        if audio_duration_sec > 0:
            min_px_per_sec = max(viewport_width / audio_duration_sec, 20.0)

            if self.px_per_sec < min_px_per_sec:
                self.px_per_sec        = min_px_per_sec
                self.target_px_per_sec = min_px_per_sec

        width      = visible_duration_sec * self.px_per_sec
        top_margin = Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height
        row_stride = self.row_height + self.box_spacing

        if self.track_names:
            self.playhead.set_height(float(top_margin + len(self.track_names) * row_stride))

        else:
            self.playhead.set_height(None)

        total_height = max(
            top_margin + len(self.track_names) * row_stride + 100,
            self.viewport().height()
        )

        self.setSceneRect(0, 0, width, total_height)
        self.total_content_width     = width

    def finalize_scene_layout(self) -> None:
        self.update_scene_rect()
        self.viewport().update()
        self.trigger_pending_spawns_if_visible()

    # Painting

    def on_frame_swapped(self) -> None:
        self.frame_count += 1
        elapsed_ms       = self.fps_timer.elapsed()

        if elapsed_ms < 1000:
            return

        real_fps = self.frame_count / (elapsed_ms / 1000.0)

        if self.window():
            self.window().setWindowTitle(f"Cassette | FPS: {real_fps:.2f}")

        self.frame_count = 0
        self.fps_timer.restart()

    def on_track_label_black_ratio_changed(
            self,
            track_index: int,
            ratio:       float
        ) -> None:

        self.track_label_black_ratios[track_index] = float(ratio)
        self.viewport().update()

    def trigger_pending_spawns_if_visible(self) -> None:
        if not self.pending_stagger_spawn or not self.isVisible() or not self.glyph_controller:
            return

        self.pending_stagger_spawn = False
        QTimer.singleShot(60, self.glyph_controller.trigger_pending_spawns)

    def drawBackground(
            self,
            painter:   QPainter,
            rectangle: QRectF
        ) -> None:

        painter.fillRect(rectangle, self.cached_background_color)

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        self.draw_waveform(painter, rectangle)
        self.draw_beat_lines(painter, rectangle)
        self.draw_ruler(painter, rectangle)

    def draw_waveform(
            self,
            painter:   QPainter,
            rectangle: QRectF
        ) -> None:

        if self.playback_manager.data is None or len(self.playback_manager.data) == 0:
            return

        waveform_y = Styles.Metrics.Tracks.RulerHeight
        tile_width = self.tile_width

        if self.scale_anim_active:
            alpha = self.scale_controller.waveform_fade_opacity

            if alpha <= 0.0:
                return

            painter.save()
            painter.setOpacity(alpha)

            for index, tile in self.waveform_fade_tiles.items():
                draw_x = index * tile_width

                if draw_x + tile_width < rectangle.left() or draw_x > rectangle.right():
                    continue

                painter.drawPixmap(draw_x, waveform_y, tile)

            painter.restore()

            return

        start_tile = int(rectangle.left() // tile_width)
        end_tile   = int(rectangle.right() // tile_width)

        for index in range(start_tile, end_tile + 1):
            tile = self.waveform_tiles.get(index)

            if tile is None:
                if not self.scale_anim_active:
                    self.waveform_controller.request_tile(index)

                continue

            draw_x = index * tile_width

            if draw_x > rectangle.right() or draw_x + tile_width < rectangle.left():
                continue

            alpha = self.scale_controller.tile_fade_alphas.get(index, 1.0)
            tile_height = tile.height() / tile.devicePixelRatio()

            if alpha <= 0.0:
                continue

            if not self.scale_anim_active and alpha >= 1.0:
                painter.fillRect(
                    QRectF(draw_x, waveform_y, tile_width, tile_height),
                    self.cached_background_color
                )

            painter.save()
            painter.setOpacity(alpha)
            painter.drawPixmap(draw_x, waveform_y, tile)
            painter.restore()

    def draw_ruler(
            self,
            painter:   QPainter,
            rectangle: QRectF
        ) -> None:

        painter.setFont(self.ruler_font)
        painter.setPen(self.cached_ruler_pen)

        start_second = int(rectangle.left() / self.px_per_sec)
        end_second   = int(rectangle.right() / self.px_per_sec)

        ruler_lines  = []
        ruler_height = Styles.Metrics.Tracks.RulerHeight

        for second in range(start_second, end_second + 1):
            x = second * self.px_per_sec
            ruler_lines.append(QLineF(x, 0, x, 8))
            painter.drawText(QPointF(x + 5, ruler_height - 10), str(second))

        if ruler_lines:
            painter.drawLines(ruler_lines)

    def draw_beat_lines(
            self,
            painter:   QPainter,
            rectangle: QRectF
        ) -> None:

        if not self.composition.beats:
            return

        painter.setPen(self.cached_beat_pen)

        line_height     = Styles.Metrics.Waveform.Height + Styles.Metrics.Tracks.RulerHeight
        rectangle_right = rectangle.right()
        rectangle_left  = rectangle.left()
        beat_lines      = []

        for beat in self.composition.beats:
            x = beat * self.px_per_sec

            if x > rectangle_right:
                break

            if x >= rectangle_left:
                beat_lines.append(QLineF(x, 0, x, line_height))

        if beat_lines:
            painter.drawLines(beat_lines)

    def invalidate_track_grid_cache(self, *args: object) -> None:
        self.track_grid_dirty = True

    def check_is_over_glyph(
            self,
            track_name:            str,
            hitbox_x:              float,
            hitbox_width:          float,
            hitbox_scene_rect:     QRectF
        ) -> bool:

        if not self.glyph_controller or self.px_per_sec <= 0.0:
            return False

        label_start_ms = (hitbox_x / self.px_per_sec) * 1000.0
        label_end_ms   = ((hitbox_x + hitbox_width) / self.px_per_sec) * 1000.0

        intervals = self.glyph_controller.occlusion_controller.track_intervals.get(track_name, ())

        for start_ms, end_ms in intervals:
            if start_ms > label_end_ms:
                break
            
            if end_ms > label_start_ms:
                return True

        for item in self.glyph_controller.drag_session:
            if item.track != track_name or item.is_occluded:
                continue
            
            if item.start_ms <= label_end_ms and (item.start_ms + item.duration_ms) >= label_start_ms:
                return True

        for glyph_id in (self.glyph_controller.expanded_stack or ()):
            item = self.glyph_controller.glyph_items.get(glyph_id)
            
            if not item or not item.isVisible() or item.opacity() <= 0:
                continue
            
            if hitbox_scene_rect.intersects(item.sceneBoundingRect()):
                return True

        return False

    def draw_track_grid(
            self,
            painter:   QPainter,
            rectangle: QRectF | None = None
        ) -> None:

        if not self.track_names:
            return

        box_spacing = self.box_spacing
        row_height  = self.row_height
        box_height  = self.box_height
        label_width = Styles.Metrics.Tracks.LabelWidth

        start_y               = Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height + box_spacing
        row_stride            = row_height + box_spacing
        offset_y              = (row_height - box_height) / 2.0
        label_available_width = label_width - 2.0 * box_spacing

        viewport_rectangle = self.viewport().rect()
        viewport_height    = viewport_rectangle.height()
        viewport_transform = self.viewportTransform()

        visible_scene_top    = self.mapToScene(0, 0).y()
        visible_scene_bottom = self.mapToScene(0, viewport_height).y()

        start_index = max(0, int((visible_scene_top - start_y - offset_y - box_height) // row_stride))
        end_index   = min(len(self.track_names), int((visible_scene_bottom - start_y - offset_y) // row_stride) + 2)

        if start_index >= end_index:
            return

        scene_x = self.mapToScene(int(box_spacing), 0).x()

        cache_invalid = (
            self.track_grid_dirty or
            self.cached_label_scene_x != scene_x or
            self.cached_label_px_per_sec != self.px_per_sec
        )

        if cache_invalid:
            self.cached_label_scene_x    = scene_x
            self.cached_label_px_per_sec = self.px_per_sec
            self.cached_track_over_glyph.clear()
            self.track_grid_dirty        = False

        painter.save()
        painter.resetTransform()

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        dynamic_font_size = max(7, min(12, int(round(box_height * 0.38))))
        name_font         = Utils.NType(dynamic_font_size)
        hint_font         = Utils.NType(max(6, min(9, int(round(dynamic_font_size * 0.75)))))

        for index in range(start_index, end_index):
            track_name     = self.track_names[index]
            top_y          = start_y + index * row_stride + offset_y
            viewport_top_y = viewport_transform.map(QPointF(0.0, top_y)).y()

            if viewport_top_y + box_height < 0.0 or viewport_top_y > float(viewport_height):
                continue

            label_viewport_rectangle = QRectF(box_spacing, viewport_top_y, label_available_width, box_height)
            label_scene_rectangle    = QRectF(scene_x, top_y, label_available_width, box_height)

            is_dimmed = self.keyboard_controller.is_track_dimmed(track_name) if self.keyboard_controller else False
            key_hint  = self.keyboard_controller.get_key_hint_for_track(track_name) if self.keyboard_controller else None

            painter.setFont(name_font)
            text_span = float(painter.fontMetrics().horizontalAdvance(track_name))

            if key_hint is not None:
                painter.setFont(hint_font)
                text_span += 3.0 + float(painter.fontMetrics().horizontalAdvance(key_hint))

            hitbox_width   = min(label_available_width, text_span + 2.0)
            hitbox_scene_x = scene_x + (label_available_width - hitbox_width) / 2.0
            hitbox_scene_rect = QRectF(hitbox_scene_x, top_y, hitbox_width, box_height)

            if track_name in self.cached_track_over_glyph:
                is_over_glyph = self.cached_track_over_glyph[track_name]
            
            else:
                is_over_glyph = self.check_is_over_glyph(
                    track_name,
                    hitbox_scene_x,
                    hitbox_width,
                    hitbox_scene_rect
                )

                self.cached_track_over_glyph[track_name] = is_over_glyph

            text_pen = self.resolve_track_label_pen(index, is_over_glyph, is_dimmed)

            if key_hint is not None:
                painter.setFont(name_font)
                name_width = painter.fontMetrics().horizontalAdvance(track_name)

                painter.setFont(hint_font)
                hint_width = painter.fontMetrics().horizontalAdvance(key_hint)

                spacing          = 3.0
                total_text_span  = name_width + spacing + hint_width
                start_x          = label_viewport_rectangle.left() + (label_viewport_rectangle.width() - total_text_span) / 2.0
                rectangle_top    = label_viewport_rectangle.top()
                rectangle_height = label_viewport_rectangle.height()

                name_rectangle = QRectF(start_x, rectangle_top, name_width, rectangle_height)
                hint_rectangle = QRectF(start_x + name_width + spacing, rectangle_top + 1.0, hint_width, rectangle_height)

                painter.setFont(name_font)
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
            track_index:   int,
            is_over_glyph: bool,
            is_dimmed:     bool
        ) -> QPen:

        target_ratio = 1.0 if is_over_glyph else 0.0

        if track_index not in self.track_label_targets:
            handle = LoomEngine.ui_engine.bind(
                owner      = self,
                name       = f"track_label_black_{track_index}",
                base_value = target_ratio,
                mix_mode   = LoomEngine.MixMode.REPLACE,
                on_change  = lambda value, index = track_index: self.on_track_label_black_ratio_changed(index, value)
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
            return QPen(QColor(105, 105, 105)) if is_dimmed else self.cached_track_name_white_pen

        if black_ratio >= 0.999:
            return self.cached_track_name_black_pen

        base_channel = 105 if is_dimmed else 255
        channel      = int(round(base_channel * (1.0 - black_ratio)))

        return QPen(QColor(channel, channel, channel))

    def apply_edge_bump(
            self,
            offset_px:  float,
            edge_side:  int,
            edge_alpha: float
        ) -> None:

        self.edge_bump_offset = offset_px
        self.edge_bump_side   = edge_side
        self.edge_bump_alpha  = edge_alpha

        transform = QTransform()

        if abs(offset_px) > 0.001:
            transform.translate(offset_px, 0.0)

        self.setTransform(transform)
        self.viewport().update()

    def draw_edge_bump_indicator(
            self,
            painter: QPainter
        ) -> None:

        if self.edge_bump_alpha <= 0.001 or self.edge_bump_side == 0:
            return

        viewport_rectangle = self.viewport().rect()
        view_width         = float(viewport_rectangle.width())
        view_height        = float(viewport_rectangle.height())

        glow_width = 36.0
        alpha_byte = int(max(0, min(255, round(self.edge_bump_alpha * 180.0))))

        painter.save()

        if self.edge_bump_side == -1:
            gradient = QLinearGradient(0.0, 0.0, glow_width, 0.0)
            gradient.setColorAt(0.0, QColor(215, 25, 33, alpha_byte))
            gradient.setColorAt(1.0, QColor(215, 25, 33, 0))

            glow_rectangle = QRectF(0.0, 0.0, glow_width, view_height)
            line_rectangle = QRectF(0.0, 0.0, 3.0, view_height)

        else:
            gradient = QLinearGradient(view_width, 0.0, view_width - glow_width, 0.0)
            gradient.setColorAt(0.0, QColor(215, 25, 33, alpha_byte))
            gradient.setColorAt(1.0, QColor(215, 25, 33, 0))

            glow_rectangle = QRectF(view_width - glow_width, 0.0, glow_width, view_height)
            line_rectangle = QRectF(view_width - 3.0, 0.0, 3.0, view_height)

        painter.fillRect(glow_rectangle, QBrush(gradient))

        line_alpha = int(max(0, min(255, round(self.edge_bump_alpha * 240.0))))
        painter.fillRect(line_rectangle, QColor(215, 25, 33, line_alpha))

        painter.restore()

    def drawForeground(
            self,
            painter:   QPainter,
            rectangle: QRectF
        ) -> None:

        painter.resetTransform()

        self.draw_track_grid(painter)
        self.draw_edge_bump_indicator(painter)

        self.prepare_foreground_mask()

        if not self.cached_foreground_mask:
            return

        painter.drawPixmap(0, 0, self.cached_foreground_mask)

    def prepare_foreground_mask(self) -> None:
        view_rect = self.viewport().rect()

        if view_rect.isEmpty():
            self.cached_foreground_mask = None
            self.cached_foreground_size = None

            return

        size = (view_rect.width(), view_rect.height())

        if self.cached_foreground_mask is not None and self.cached_foreground_size == size:
            return

        radius = 16
        image  = QImage(size[0], size[1], QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)

        painter = QPainter(image)

        if Constants.current_settings["antialiasing"]:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        full = QPainterPath()
        full.addRect(QRectF(0.0, 0.0, float(size[0]), float(size[1])))

        rounded = QPainterPath()
        rounded.addRoundedRect(QRectF(0.0, 0.0, float(size[0]), float(size[1])), radius, radius)

        mask = full.subtracted(rounded)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.cached_foreground_color)
        painter.drawPath(mask)
        painter.end()

        self.cached_foreground_mask = QPixmap.fromImage(image)
        self.cached_foreground_size = size

    # Playhead Delegation

    def get_playhead_position_px(self) -> float:
        return self.playback_controller.get_playhead_position_px()

    def get_target_playhead_position_px(self) -> float:
        return self.playback_controller.get_target_playhead_position_px()

    def set_playhead_position_px(
            self,
            position_px: float,
            animate:     bool = False
        ) -> None:

        self.playback_controller.set_playhead_position_px(position_px, animate)

    def get_playhead_position_ms(self) -> float:
        return self.playback_controller.get_playhead_position_ms()

    def set_playhead_position_ms(
            self,
            position_ms: float,
            animate:     bool = False
        ) -> None:

        self.playback_controller.set_playhead_position_ms(position_ms, animate)

    def scroll_to_playhead(self, animate: bool = False) -> None:
        self.scroll_controller.scroll_to_playhead(animate = animate)

    def scroll_to_normalized_position(
            self,
            normalized_position: float,
            animate:             bool = False
        ) -> None:

        self.scroll_controller.scroll_to_normalized_position(normalized_position)

    def sync_scroll_to_playhead(self) -> None:
        self.scroll_controller.sync_scroll_to_playhead()

    # Scaling Delegation

    def scale_view(
            self,
            delta:             float        = 0.0,
            force_update:      bool         = False,
            anchor_viewport_x: float | None = None
        ) -> None:

        self.scale_controller.scale_view(
            delta,
            force_update,
            anchor_viewport_x
        )

    def on_scale_animation_state_changed(self, is_active: bool) -> None:
        if is_active and self.scene_index_method_before_scaling is None:
            self.scene_index_method_before_scaling = self.scene.itemIndexMethod()
            self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)

        elif not is_active and self.scene_index_method_before_scaling is not None:
            self.scene.setItemIndexMethod(self.scene_index_method_before_scaling)
            self.scene_index_method_before_scaling = None

        if self.glyph_controller:
            self.glyph_controller.set_caching_active(not is_active)

    # Scrolling

    def start_scroll_tick(self) -> None:
        if self.scroll_tick_connected:
            return

        self.scroll_controller.reset_tick_clock()
        LoomEngine.ui_engine.updated.connect(self.on_scroll_tick)
        self.scroll_tick_connected = True

    def stop_scroll_tick(self) -> None:
        if not self.scroll_tick_connected:
            return

        LoomEngine.ui_engine.updated.disconnect(self.on_scroll_tick)
        self.scroll_tick_connected = False

    def on_scroll_tick(self) -> None:
        if not self.scroll_controller:
            self.stop_scroll_tick()

            return

        is_idle = self.scroll_controller.tick()

        if is_idle:
            self.stop_scroll_tick()

    # Context Menu Delegation

    def brightness_control_popup(self) -> None:
        self.context_menu_controller.brightness_control_popup()

    def duration_control_popup(self) -> None:
        self.context_menu_controller.duration_control_popup()

    # Event Handlers

    def media_drop_target(self, position: QPoint) -> tuple[str, int] | None:
        if not self.composition or not self.glyph_controller or self.px_per_sec <= 0.0:
            return None

        device = Constants.DEVICES.get(self.composition.model)

        if not device or not device.is_matrix:
            return None

        scene_position = self.mapToScene(position)
        top_header     = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        first_row_y    = top_header + self.box_spacing
        row_stride     = self.row_height + self.box_spacing

        master_track = next(
            (track for track in self.track_names if device.is_master_track(track)),
            None
        )

        if (
                master_track is None
                or scene_position.x() < 0.0
                or scene_position.y() < first_row_y
            ):
            return None

        row_index = int((scene_position.y() - first_row_y) // row_stride)

        if row_index < 0 or row_index >= len(self.track_names):
            return None

        start_ms = max(0, int((scene_position.x() / self.px_per_sec) * 1000.0))

        return master_track, start_ms

    @staticmethod
    def supported_media_urls(event: QDropEvent | QDragEnterEvent | QDragMoveEvent) -> list[str]:
        supported_paths = []

        for url in event.mimeData().urls():
            path = url.toLocalFile()

            if MediaConverter.is_image_file(path) or MediaConverter.is_video_file(path):
                supported_paths.append(path)

        return supported_paths

    def is_matrix_media_drop_allowed(self) -> bool:
        if not self.composition:
            return False

        device = Constants.DEVICES.get(self.composition.model)

        return bool(device and device.is_matrix)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self.is_matrix_media_drop_allowed() and self.supported_media_urls(event):
            event.acceptProposedAction()
            return

        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if self.is_matrix_media_drop_allowed() and self.supported_media_urls(event):
            event.acceptProposedAction()
            return

        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        target = self.media_drop_target(event.position().toPoint())
        paths  = self.supported_media_urls(event)

        if target is None or not paths:
            event.ignore()
            return

        track_name, start_ms = target
        device = Constants.DEVICES[self.composition.model]

        for path in paths:
            initial_duration = None

            if MediaConverter.is_video_file(path):
                probed_duration  = MediaConverter.probe_video_duration_ms(path)
                initial_duration = probed_duration if probed_duration > 0 else None

            glyph_id = self.glyph_controller.spawn_media_glyph(
                track_name,
                start_ms,
                initial_duration = initial_duration
            )

            if glyph_id is None:
                continue

            if MediaConverter.is_video_file(path):
                worker = MediaConverter.VideoConversionWorker(
                    glyph_id,
                    path,
                    device,
                    self.composition.model,
                    start_ms,
                    self.composition.new_video_asset_path()
                )
                worker.video_ready.connect(self.handle_video_import_ready)
                worker.failed.connect(self.handle_media_import_failed)

            else:
                worker = MediaConverter.ImageConversionWorker(glyph_id, path, device)
                worker.image_ready.connect(self.handle_image_import_ready)
                worker.failed.connect(self.handle_media_import_failed)

            self.media_import_workers[glyph_id] = worker
            worker.finished.connect(worker.deleteLater)
            worker.start()

        event.acceptProposedAction()

    def handle_video_import_ready(self, glyph_id: int, video_data: dict, events: list[dict]) -> None:
        worker = self.media_import_workers.pop(glyph_id, None)

        if worker is None:
            return

        glyph  = self.composition.get_glyph(glyph_id) if self.composition else None

        if not glyph and isinstance(worker, MediaConverter.VideoConversionWorker):
            if os.path.exists(worker.output_path):
                os.remove(worker.output_path)

            return

        if self.glyph_controller:
            self.glyph_controller.complete_media_glyph(
                glyph_id,
                int(video_data["duration_ms"]),
                video_data = video_data,
                events     = events,
                events_start_ms = worker.start_ms
            )

    def handle_image_import_ready(
            self,
            glyph_id: int,
            segments: list[int] | None,
            levels:   list[float] | None
        ) -> None:
        worker = self.media_import_workers.pop(glyph_id, None)

        if worker is None:
            return

        glyph = self.composition.get_glyph(glyph_id) if self.composition else None

        if self.glyph_controller and glyph:
            self.glyph_controller.complete_media_glyph(
                glyph_id,
                glyph["duration"],
                segments = segments,
                levels   = levels
            )

    def handle_media_import_failed(self, glyph_id: int, error_message: str) -> None:
        worker = self.media_import_workers.pop(glyph_id, None)

        if worker is None:
            return

        if self.glyph_controller:
            self.glyph_controller.delete_glyphs([glyph_id], push_undo = False)

        QMessageBox.warning(self, "Media import failed", error_message)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.context_menu_controller.handle_context_menu(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        self.scroll_controller.process_wheel_event(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.NativeGesture:
            gesture_event: QNativeGestureEvent = event

            if gesture_event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.scroll_controller.process_pinch_event(gesture_event.value())

                return True

        return super().event(event)

    def viewportEvent(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Gesture:
            gesture_event: QGestureEvent = event
            pinch_gesture: QPinchGesture = gesture_event.gesture(Qt.GestureType.PinchGesture)

            if pinch_gesture and pinch_gesture.changeFlags() & QPinchGesture.ChangeFlag.ScaleFactorChanged:
                self.scroll_controller.process_pinch_event(pinch_gesture.scaleFactor() - 1.0)

            return True

        return super().viewportEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.mouse_controller.process_mouse_press_event(event)

        if event.isAccepted():
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.mouse_controller.process_mouse_move_event(event)

        return super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.mouse_controller.process_mouse_release_event(event)

        return super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return

        item_under_mouse = self.itemAt(event.pos())

        if isinstance(item_under_mouse, Widgets.GlyphItem):
            super().mouseDoubleClickEvent(event)
            return

        top_header_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)

        if event.position().y() < top_header_height:
            super().mouseDoubleClickEvent(event)
            return

        scene_pos  = self.mapToScene(event.pos())
        scene_x    = scene_pos.x()
        scene_y    = scene_pos.y()
        start_y    = top_header_height + self.box_spacing
        row_stride = self.row_height + self.box_spacing

        if scene_y >= start_y and scene_x >= 0.0 and self.glyph_controller:
            row_index = int((scene_y - start_y) // row_stride)

            if 0 <= row_index < len(self.track_names):
                track_name = self.track_names[row_index]
                time_ms    = int(max(0.0, (scene_x / self.px_per_sec) * 1000.0))

                self.glyph_controller.spawn_glyph_at(track_name, time_ms)
                event.accept()

                return

        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.mouse_controller.process_mouse_leave_event(event)

        return super().leaveEvent(event)

    def showEvent(self, event: QEvent) -> None:
        super().showEvent(event)
        self.update_scene_rect()
        self.viewport().update()
        self.trigger_pending_spawns_if_visible()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.update_scene_rect()
        self.viewport().update()

    def on_debug_setting_changed(
            self,
            key:   str,
            value: object
        ) -> None:

        if key != "glyph_cache_debug_window":
            return

        self.sync_cache_debug_window()

    def sync_cache_debug_window(self) -> None:
        should_show = bool(Constants.current_settings.get("glyph_cache_debug_window", False)) and self.composition is not None

        if should_show:
            if self.cache_debug_window is None:
                self.cache_debug_window = Windows.GlyphCacheDebugWindow(self)
                self.cache_debug_window.show()

            return

        if self.cache_debug_window is not None:
            self.cache_debug_window.exit()
            self.cache_debug_window = None