from __future__ import annotations

import os
import bisect

from OpenGL import GL

from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from PyQt6.QtGui import (
    QCursor,
    QPainter,
    QDropEvent,
    QHideEvent,
    QShowEvent,
    QTransform,
    QMouseEvent,
    QWheelEvent,
    QResizeEvent,
    QDragMoveEvent,
    QDragEnterEvent,
    QDragLeaveEvent,
    QContextMenuEvent
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QPoint,
    QRectF,
    QTimer,
    QObject,
    QPointF,
    pyqtSignal
)

from PyQt6.QtWidgets import (
    QWidget,
    QApplication,
    QGraphicsView,
    QPinchGesture,
    QGraphicsScene
)

from System.Common import (
    Styles,
    Constants
)

from System.Services import (
    Player,
    ProjectSaver,
    MediaConverter
)

from System.Interface import (
    Widgets,
    Windows
)

from System.Interface.Animation import LoomEngine

from . import (
    Actions,
    Controllers
)

from .TimelineRenderer import TimelineRenderer

# Scrollable Content View

class ScrollableContent(QGraphicsView):
    zoom_changed              = pyqtSignal(float)
    content_scrolled          = pyqtSignal(float)
    dialog_cancelled          = pyqtSignal(str)
    playhead_moved_ms         = pyqtSignal(float)
    speed_control_used        = pyqtSignal()
    context_menu_opened       = pyqtSignal()
    speed_cycle_requested     = pyqtSignal()
    effect_cycle_requested    = pyqtSignal()
    playhead_moved_normalized = pyqtSignal(float)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)

        self.playback_manager                  = parent.playback_manager
        self.composition                       = None
        self.track_names                       = []
        self.cache_debug_window                = None

        self.total_content_width               = 0.0
        self.edge_bump_offset                  = 0.0
        self.edge_bump_side                    = 0
        self.edge_bump_alpha                   = 0.0

        self.tutorial_window                   = None
        self.glyph_visualizer                  = None

        self.waveform_fade_tiles               = {}
        self.composition_connections           = []

        self.pending_stagger_spawn             = False
        self.pending_visual_unload             = False
        self.scroll_tick_connected             = False
        self.scene_index_method_before_scaling = None
        self.is_scale_index_suspended          = False
        self.is_drag_index_suspended           = False
        self.drop_ghost_paths                  = []
        self.drop_ghost_duration_ms            = 0
        self.drop_ghost_label                  = ""
        self.drop_ghost_active                 = False

        # dis timers just to sync asap after qt enters event loop

        self.visualizer_highlight_timer = QTimer(self)
        self.visualizer_highlight_timer.setSingleShot(True)
        self.visualizer_highlight_timer.setInterval(0)
        self.visualizer_highlight_timer.timeout.connect(self.sync_visualizer_highlights)

        self.viewport_update_timer = QTimer(self)
        self.viewport_update_timer.setSingleShot(True)
        self.viewport_update_timer.setInterval(0)
        self.viewport_update_timer.timeout.connect(self.viewport().update)

        self.stack_indicator_timer = QTimer(self)
        self.stack_indicator_timer.setSingleShot(True)
        self.stack_indicator_timer.setInterval(0)
        self.stack_indicator_timer.timeout.connect(self.refresh_stack_indicators_coalesced)

        self.renderer = TimelineRenderer(self)

        self.configure_view()
        self.setup_scene_items()
        self.init_controllers()
        self.connect_signals()

    # Setup And Configuration

    def configure_view(self) -> None:
        if Constants.current_settings["gpu"]:
            self.gl_viewport = QOpenGLWidget()
            self.setViewport(self.gl_viewport)

        self.setOptimizationFlags(
            QGraphicsView.OptimizationFlag.DontSavePainterState |
            QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing
        )

        self.viewport().setProperty("suppress_size_cursor", True)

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
        self.setStyleSheet("border: none;")

    def setup_scene_items(self) -> None:
        self.tooltip        = Widgets.Tooltip(self)
        self.playhead       = Widgets.PlayheadItem(self)
        self.marquee_item   = Widgets.MarqueeItem(self.playback_manager)
        self.playhead_hover = Widgets.HoverPlayheadItem(self, Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        self.drop_ghost     = Widgets.DropGhostItem(self)

        for item in (self.drop_ghost, self.playhead, self.playhead_hover, self.marquee_item):
            self.scene.addItem(item)

        self.playhead_hover.hide()
        self.drop_ghost.hide()

    def init_controllers(self) -> None:
        self.history_controller      = Controllers.HistoryController(self)
        self.stack_controller        = Controllers.StackController(self)
        self.playback_controller     = Controllers.PlaybackController(self.playback_manager, self)
        self.scroll_controller       = Controllers.ScrollController(self)
        self.scale_controller        = Controllers.ScaleController(self)
        self.waveform_controller     = Controllers.WaveformController(self)
        self.context_menu_controller = Controllers.ContextMenuController(self)
        self.mouse_controller        = Controllers.MouseController(self)
        self.keyboard_controller     = Controllers.KeyboardController(self, self)
        self.nudge_controller        = Controllers.NudgeController(self)
        self.media_import_controller = Controllers.MediaImportController(self)
        self.glyph_controller        = Controllers.GlyphController(self.scene, self, self)
        self.glyph_drag_controller   = Controllers.GlyphDragController(self.glyph_controller, self)
        self.glyph_edit_controller   = Controllers.GlyphEditController(self.glyph_controller, self)
        self.glyph_fade_controller   = Controllers.GlyphFadeController(self.glyph_controller, self)

        self.context_menu_controller.set_view(self)

    # Signal Routing

    def bind_composition_signal(
            self,
            signal: object,
            slot:   object
        ) -> None:

        self.composition_connections.append(signal.connect(slot))

    def connect_signals(self) -> None:
        self.renderer.viewport_update_requested.connect(self.viewport().update)

        self.history_controller.tooltip_requested.connect(self.display_tooltip)
        self.history_controller.history_changed.connect(self.viewport().update)
        self.history_controller.action_applied.connect(self.handle_history_action_applied)

        self.stack_controller.occlusion_reveal_requested.connect(lambda items: self.glyph_controller.occlusion_controller.reveal_glyphs(items))
        self.stack_controller.viewport_update_requested.connect(self.viewport().update)
        self.stack_controller.stack_expanded.connect(self.glyph_controller.occlusion_controller.set_expanded_stack)
        self.stack_controller.stack_expanded.connect(self.renderer.invalidate_track_grid_cache)
        self.stack_controller.stack_collapsed.connect(lambda: self.glyph_controller.occlusion_controller.set_expanded_stack(None))
        self.stack_controller.stack_collapsed.connect(self.glyph_controller.refresh_all_occlusion)
        self.stack_controller.stack_collapsed.connect(self.renderer.invalidate_track_grid_cache)

        self.playback_controller.playhead_moved_ms.connect(self.playhead_moved_ms.emit)
        self.playback_controller.playhead_moved_normalized.connect(self.playhead_moved_normalized.emit)
        self.playback_controller.playhead_updated_px.connect(self.handle_playhead_updated_px)
        self.playback_controller.playback_started.connect(self.scroll_controller.on_playback_started)
        self.playback_controller.playback_stopped.connect(self.scroll_controller.on_playback_stopped)
        self.playback_controller.playhead_target_set_px.connect(self.playhead.set_target_x)
        self.playback_controller.playhead_target_set_px.connect(self.scroll_controller.set_playhead_target_px)
        self.playback_controller.playback_started.connect(self.sync_environment)
        self.playback_controller.playback_stopped.connect(self.sync_environment)
        self.playback_controller.ruler_scrub_started.connect(lambda position: self.sync_environment())
        self.playback_controller.ruler_scrub_ended.connect(self.sync_environment)
        self.playback_controller.ruler_scrub_started.connect(lambda position: self.scroll_controller.on_ruler_scrub_started())
        self.playback_controller.ruler_scrub_started.connect(self.handle_ruler_scrub_started)
        self.playback_controller.ruler_scrub_updated.connect(self.handle_ruler_scrub_updated)
        self.playback_controller.ruler_scrub_ended.connect(self.handle_ruler_scrub_ended)
        self.playback_controller.syncer_play_requested.connect(self.handle_syncer_play)
        self.playback_controller.syncer_stop_requested.connect(self.handle_syncer_stop)
        self.playback_controller.visualizer_play_requested.connect(self.handle_visualizer_play)
        self.playback_controller.visualizer_stop_requested.connect(self.handle_visualizer_stop)

        self.scale_controller.zoom_changed.connect(self.zoom_changed.emit)
        self.scale_controller.animation_state_changed.connect(self.scroll_controller.set_scale_animation_active)
        self.scale_controller.animation_state_changed.connect(self.on_scale_animation_state_changed)
        self.scale_controller.vertical_scale_changed.connect(self.handle_vertical_scale_changed)
        self.scale_controller.tooltip_requested.connect(self.display_tooltip)
        self.scale_controller.scroll_to_anchor_requested.connect(self.handle_scroll_to_anchor)
        self.scale_controller.viewport_update_requested.connect(self.viewport().update)
        self.scale_controller.scale_started.connect(self.on_scale_started)
        self.scale_controller.scale_finished.connect(self.waveform_controller.advance_generation_and_clear)
        self.scale_controller.scale_finished.connect(self.clear_waveform_fade_tiles)
        self.scale_controller.view_synchronized.connect(self.playback_controller.handle_view_synchronized)
        self.scale_controller.scale_finished.connect(self.update_scene_rect)
        self.scale_controller.scale_updated.connect(self.glyph_controller.update_all_glyphs)
        self.scale_controller.scale_finished.connect(self.glyph_controller.update_all_glyphs)

        self.waveform_controller.tile_ready.connect(lambda index, pixmap: self.scale_controller.handle_tile_ready(index, pixmap.isNull()))
        self.waveform_controller.viewport_update_requested.connect(self.viewport().update)

        self.scroll_controller.horizontal_scroll_requested.connect(self.handle_scroll_horizontal_delta)
        self.scroll_controller.vertical_scroll_requested.connect(self.handle_scroll_vertical_delta)
        self.scroll_controller.vertical_zoom_requested.connect(self.scale_controller.zoom_vertical)
        self.scroll_controller.scale_requested.connect(self.handle_scale_requested)
        self.scroll_controller.edge_bump_changed.connect(self.apply_edge_bump)
        self.scroll_controller.content_scrolled.connect(self.content_scrolled.emit)
        self.scroll_controller.user_scrolled.connect(self.handle_user_scroll)
        self.scroll_controller.playhead_position_px_requested.connect(self.playback_controller.set_playhead_position_px)

        self.mouse_controller.marquee_started.connect(self.handle_marquee_started)
        self.mouse_controller.marquee_updated.connect(self.handle_marquee_updated)
        self.mouse_controller.marquee_ended.connect(self.handle_marquee_ended)
        self.mouse_controller.ruler_pressed.connect(self.handle_ruler_pressed)
        self.mouse_controller.ruler_dragged.connect(self.handle_ruler_dragged)
        self.mouse_controller.ruler_released.connect(self.handle_ruler_released)
        self.mouse_controller.ruler_hovered.connect(self.handle_ruler_hovered)
        self.mouse_controller.ruler_unhovered.connect(self.playhead_hover.hide_animated)
        self.mouse_controller.track_label_hovered.connect(self.schedule_visualizer_highlights)
        self.mouse_controller.track_label_clicked.connect(self.handle_track_label_clicked)
        self.mouse_controller.empty_area_double_clicked.connect(self.handle_empty_area_double_clicked)
        self.mouse_controller.drag_scroll_requested.connect(self.handle_drag_scroll_requested)
        self.mouse_controller.drag_scroll_stopped.connect(self.scroll_controller.stop_drag)
        self.mouse_controller.scrub_scroll_requested.connect(self.handle_scrub_scroll_requested)
        self.mouse_controller.scrub_scroll_stopped.connect(self.scroll_controller.stop_scrub_drag)
        self.mouse_controller.selection_cleared.connect(self.handle_selection_cleared)

        self.glyph_controller.action_pushed.connect(self.history_controller.push_action)
        self.glyph_controller.elements_changed.connect(self.parent().on_elements_changed)
        self.glyph_controller.elements_changed.connect(self.stack_controller.sync_expanded_stack)
        self.glyph_controller.elements_changed.connect(self.renderer.invalidate_track_grid_cache)
        self.glyph_controller.elements_changed.connect(self.schedule_stack_indicator_refresh)
        self.glyph_controller.occlusion_updated.connect(self.renderer.invalidate_track_grid_cache)
        self.glyph_controller.elements_changed.connect(self.schedule_visualizer_highlights)
        self.glyph_controller.hovered_item_changed.connect(self.schedule_visualizer_highlights)
        self.glyph_controller.selection_changed.connect(self.sync_environment)
        self.glyph_controller.selection_changed.connect(self.schedule_visualizer_highlights)
        self.glyph_controller.selection_changed.connect(self.schedule_viewport_update)
        self.glyph_controller.scene_rect_requested.connect(self.update_scene_rect)
        self.glyph_controller.stack_toggle_requested.connect(self.stack_controller.toggle_stack)
        self.glyph_controller.stack_outside_click_pressed.connect(self.stack_controller.collapse_if_outside)
        self.glyph_controller.tooltip_requested.connect(lambda text: self.display_tooltip(text, attach_to_selected = True))

        self.glyph_drag_controller.action_pushed.connect(self.history_controller.push_action)
        self.glyph_drag_controller.drag_state_changed.connect(self.mouse_controller.set_glyphs_dragging)
        self.glyph_drag_controller.drag_state_changed.connect(self.on_glyph_drag_state_changed)
        self.glyph_drag_controller.drag_state_changed.connect(self.renderer.invalidate_track_grid_cache)
        self.glyph_drag_controller.glyph_drag_progress.connect(self.renderer.invalidate_track_grid_cache)
        self.glyph_drag_controller.scene_rect_requested.connect(self.update_scene_rect)
        self.glyph_drag_controller.occlusion_refresh_requested.connect(self.glyph_controller.refresh_all_occlusion)
        self.glyph_drag_controller.tooltip_requested.connect(lambda text: self.display_tooltip(text, attach_to_selected = True))
        self.glyph_drag_controller.glyph_moved_or_resized.connect(self.renderer.invalidate_track_grid_cache)
        self.glyph_drag_controller.glyph_moved_or_resized.connect(self.schedule_stack_indicator_refresh)

        self.glyph_edit_controller.action_pushed.connect(self.history_controller.push_action)
        self.glyph_edit_controller.elements_changed.connect(self.glyph_controller.elements_changed.emit)
        self.glyph_edit_controller.scene_rect_requested.connect(self.update_scene_rect)
        self.glyph_edit_controller.occlusion_refresh_requested.connect(self.glyph_controller.refresh_all_occlusion)
        self.glyph_edit_controller.tooltip_requested.connect(lambda text: self.display_tooltip(text, attach_to_selected = True))

        self.glyph_fade_controller.action_pushed.connect(self.history_controller.push_action)
        self.glyph_fade_controller.elements_changed.connect(self.glyph_controller.elements_changed.emit)
        self.glyph_fade_controller.tooltip_requested.connect(lambda text: self.display_tooltip(text, attach_to_selected = True))

        self.nudge_controller.glyphs_nudged.connect(lambda ids, animate: self.glyph_controller.update_glyphs(ids, animate_movement = animate))
        self.nudge_controller.glyphs_nudged.connect(self.renderer.invalidate_track_grid_cache)
        self.nudge_controller.nudge_action_committed.connect(self.handle_nudge_committed)
        self.nudge_controller.glyph_property_changed.connect(self.glyph_edit_controller.glyph_property_changed.emit)
        self.nudge_controller.tooltip_requested.connect(self.display_tooltip)

        self.media_import_controller.media_glyph_spawned.connect(self.handle_media_glyph_spawned)
        self.media_import_controller.media_glyph_completed.connect(self.handle_media_glyph_completed)
        self.media_import_controller.media_glyph_failed.connect(self.handle_media_glyph_failed)
        self.media_import_controller.tooltip_requested.connect(self.display_tooltip)

        self.keyboard_controller.undo_requested.connect(self.handle_undo_requested)
        self.keyboard_controller.redo_requested.connect(self.handle_redo_requested)
        self.keyboard_controller.escape_requested.connect(self.handle_escape)
        self.keyboard_controller.speed_cycle_requested.connect(self.speed_cycle_requested.emit)
        self.keyboard_controller.effect_cycle_requested.connect(self.effect_cycle_requested.emit)
        self.keyboard_controller.brightness_dialog_requested.connect(self.context_menu_controller.request_brightness_popup)
        self.keyboard_controller.duration_dialog_requested.connect(self.context_menu_controller.request_duration_popup)
        self.keyboard_controller.segments_dialog_requested.connect(self.context_menu_controller.request_segments_popup)
        self.keyboard_controller.horizontal_zoom_requested.connect(self.scale_view)
        self.keyboard_controller.vertical_zoom_requested.connect(self.scale_controller.zoom_vertical)
        self.keyboard_controller.vertical_zoom_reset_requested.connect(self.scale_controller.reset_vertical_zoom)
        self.keyboard_controller.zoom_selection_requested.connect(self.handle_zoom_selection)
        self.keyboard_controller.zoom_fit_requested.connect(self.handle_zoom_fit)
        self.keyboard_controller.nudge_session_finished.connect(self.nudge_controller.finish_nudge_session)
        self.keyboard_controller.vertical_refusal_reset.connect(self.glyph_edit_controller.reset_vertical_refusal_lock)
        self.keyboard_controller.play_pause_toggle_requested.connect(self.handle_play_pause_toggle)
        self.keyboard_controller.playhead_manual_jump_requested.connect(self.handle_playhead_manual_jump)
        self.keyboard_controller.playhead_manual_move_requested.connect(self.handle_playhead_manual_move)
        self.keyboard_controller.tooltip_requested.connect(self.display_tooltip)
        self.keyboard_controller.bank_changed.connect(lambda _: self.viewport().update())
        self.keyboard_controller.copy_requested.connect(self.glyph_controller.copy_glyphs)
        self.keyboard_controller.paste_requested.connect(
            lambda: self.glyph_controller.paste_glyphs(
                current_anchor_ms = self.get_playhead_position_ms(),
                audio_duration_ms = self.playback_manager.duration_ms
            )
        )
        self.keyboard_controller.cut_requested.connect(self.glyph_controller.cut_glyphs)
        self.keyboard_controller.duplicate_requested.connect(
            lambda: self.glyph_controller.duplicate_selected_glyphs(
                current_anchor_ms = self.get_playhead_position_ms(),
                audio_duration_ms = self.playback_manager.duration_ms
            )
        )
        self.keyboard_controller.select_all_requested.connect(self.glyph_controller.select_all_glyphs)
        self.keyboard_controller.select_track_requested.connect(self.glyph_controller.select_all_on_same_track)
        self.keyboard_controller.delete_requested.connect(lambda: self.glyph_controller.delete_selected_glyphs(lock_sound = True))
        self.keyboard_controller.brightness_adjust_requested.connect(self.glyph_edit_controller.adjust_selected_brightness)
        self.keyboard_controller.spawn_track_glyph_requested.connect(
            lambda track: self.glyph_controller.spawn_glyph_at(
                track,
                int(self.get_playhead_position_ms()),
                self.playback_manager.duration_ms
            )
        )
        self.keyboard_controller.move_track_up_requested.connect(lambda: self.glyph_edit_controller.move_selected_glyphs_vertical(-1))
        self.keyboard_controller.move_track_down_requested.connect(lambda: self.glyph_edit_controller.move_selected_glyphs_vertical(1))
        self.keyboard_controller.shift_segments_requested.connect(self.glyph_edit_controller.shift_selected_glyph_segments)
        self.keyboard_controller.shift_matrix_rows_requested.connect(self.glyph_edit_controller.shift_selected_matrix_glyphs_vertical)
        self.keyboard_controller.scale_matrix_glyphs_requested.connect(self.glyph_edit_controller.scale_selected_matrix_glyphs)
        self.keyboard_controller.align_glyph_ends_requested.connect(
            lambda: self.glyph_edit_controller.align_selected_glyphs_to_playhead(
                True,
                self.get_playhead_position_ms(),
                self.playback_manager.duration_ms
            )
        )
        self.keyboard_controller.align_glyph_starts_requested.connect(
            lambda: self.glyph_edit_controller.align_selected_glyphs_to_playhead(
                False,
                self.get_playhead_position_ms(),
                self.playback_manager.duration_ms
            )
        )
        self.keyboard_controller.navigate_glyph_requested.connect(self.handle_navigate_glyph)
        self.keyboard_controller.nudge_horizontal_requested.connect(
            lambda delta: self.nudge_controller.nudge_horizontal(
                self.glyph_controller.get_selected_glyph_ids(),
                delta,
                self.playback_manager.duration_ms
            )
        )
        self.keyboard_controller.nudge_duration_requested.connect(
            lambda delta: self.nudge_controller.nudge_duration(
                self.glyph_controller.get_selected_glyph_ids(),
                delta,
                self.playback_manager.duration_ms
            )
        )

        self.context_menu_controller.context_menu_opened.connect(self.context_menu_opened.emit)
        self.context_menu_controller.dialog_cancelled.connect(self.dialog_cancelled.emit)
        self.context_menu_controller.delete_requested.connect(self.glyph_controller.delete_selected_glyphs)
        self.context_menu_controller.copy_requested.connect(self.glyph_controller.copy_glyphs)
        self.context_menu_controller.paste_requested.connect(
            lambda: self.glyph_controller.paste_glyphs(
                current_anchor_ms = self.get_playhead_position_ms(),
                audio_duration_ms = self.playback_manager.duration_ms
            )
        )
        self.context_menu_controller.cut_requested.connect(self.glyph_controller.cut_glyphs)
        self.context_menu_controller.select_all_requested.connect(self.glyph_controller.select_all_glyphs)
        self.context_menu_controller.apply_effect_requested.connect(self.glyph_edit_controller.apply_effect_to_glyphs)
        self.context_menu_controller.apply_segments_requested.connect(self.glyph_edit_controller.apply_segments_to_glyphs)
        self.context_menu_controller.reset_segments_requested.connect(self.glyph_edit_controller.reset_selected_glyph_segments)
        self.context_menu_controller.spawn_glyph_at_requested.connect(lambda track, ms: self.glyph_controller.spawn_glyph_at(track, ms, self.playback_manager.duration_ms))
        self.context_menu_controller.paste_at_requested.connect(
            lambda ms: self.glyph_controller.paste_glyphs(
                target_start_ms   = ms,
                audio_duration_ms = self.playback_manager.duration_ms
            )
        )

        self.horizontalScrollBar().valueChanged.connect(self.on_horizontal_scroll_changed)
        self.verticalScrollBar().valueChanged.connect(self.on_vertical_scroll_changed)
        self.scene.selectionChanged.connect(self.sync_environment)

    # Properties Forwarding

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
        self.playback_controller.set_px_per_sec(value)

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
    def waveform_tiles(self) -> dict[int, object]:
        return self.waveform_controller.waveform_tiles

    @property
    def tile_width(self) -> int:
        return self.waveform_controller.tile_width

    # Lifecycle

    def load_composition(self, composition: ProjectSaver.Composition) -> None:
        if self.pending_visual_unload:
            self.finalize_visual_unload()

        self.composition = composition
        self.track_names = composition.track_names

        self.waveform_controller.set_audio_data(self.playback_manager.data)
        self.playback_controller.attach_playback_signals()

        for controller in (
            self.nudge_controller,
            self.media_import_controller,
            self.glyph_controller,
            self.glyph_drag_controller,
            self.glyph_edit_controller,
            self.glyph_fade_controller
        ):
            controller.set_composition(composition)

        self.bind_composition_signal(self.playback_manager.speed_changed, self.composition.syncer.set_speed)
        self.bind_composition_signal(self.composition.syncer.error_occurred, self.show_error_dialog)
        self.bind_composition_signal(self.composition.syncer.high_ping_detected, self.handle_high_ping_warning)

        self.scale_controller.setup_initial_vertical_scale(len(self.track_names))
        self.glyph_visualizer = Windows.GlyphVisualizer(self, self.composition.model)

        self.update_scene_rect()
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().minimum())
        self.playback_controller.set_playhead_position_ms(0.0, animate = False)
        self.pending_stagger_spawn = True

        self.glyph_controller.create_glyph_items(
            list(self.composition.glyphs.keys()),
            reset_selection = True,
            set_selected    = False,
            animate_spawn   = True,
            stagger_spawn   = True
        )

        self.renderer.invalidate_track_grid_cache()
        self.update()
        self.viewport().update()
        QTimer.singleShot(0, self.finalize_scene_layout)

        self.glyph_visualizer.show()
        self.bind_composition_signal(self.playhead_moved_ms, self.glyph_visualizer.on_playhead_scrubbed)
        self.composition.glyphs.visualizator_changed_callback = self.glyph_visualizer.on_visualizator_data_changed

        self.glyph_visualizer.set_schedule(self.composition.glyphs.visualizator_data)
        self.glyph_visualizer.update_levels_for_time(0.0)

        self.sync_environment()
        QTimer.singleShot(0, self.stack_controller.refresh_indicators_from_environment)

    def unload_composition(self) -> None:
        if self.composition:
            self.composition.cancel_video_expansions()
            self.composition.update_progress()
            self.composition.syncer.stop()
            self.composition.syncer.set_speed(1.0)
            self.composition.syncer.full_load({})
            self.composition.syncer.set_composition(None)

        for connection in self.composition_connections:
            QObject.disconnect(connection)

        self.composition_connections.clear()

        self.visualizer_highlight_timer.stop()
        self.viewport_update_timer.stop()
        self.clear_drop_ghost()
        self.stop_scroll_tick()
        self.playback_controller.suspend_for_unload()
        self.media_import_controller.cancel_all_imports()

        if self.glyph_visualizer:
            self.glyph_visualizer.exit()
            self.glyph_visualizer = None

        if self.isVisible():
            self.pending_visual_unload = True
            return

        self.finalize_visual_unload()

    def finalize_visual_unload(self) -> None:
        self.pending_visual_unload = False

        self.scroll_controller.cleanup()
        self.horizontalScrollBar().setValue(0)
        self.verticalScrollBar().setValue(0)
        self.playback_controller.cleanup()
        self.scale_controller.cleanup()
        self.stack_controller.cleanup()
        self.history_controller.clear()
        self.clear_waveform_fade_tiles()
        self.waveform_controller.advance_generation_and_clear()
        self.waveform_controller.thread_pool.waitForDone(300)
        self.renderer.cleanup()

        try:
            for controller in (
                self.nudge_controller,
                self.media_import_controller,
                self.glyph_drag_controller,
                self.glyph_edit_controller,
                self.glyph_fade_controller,
                self.glyph_controller
            ):
                controller.cleanup()

        finally:
            if self.composition:
                self.composition.cleanup()
                self.composition = None

            self.track_names = []

        viewport = self.viewport()

        if isinstance(viewport, QOpenGLWidget) and viewport.isValid() and viewport.isVisible():
            try:
                viewport.makeCurrent()
                GL.glClearColor(
                    0.0,
                    0.0,
                    0.0,
                    1.0
                )
                GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
                viewport.doneCurrent()

            except Exception:
                pass

        self.scene.update()
        viewport.update()

        import gc
        gc.collect()

    # Synchronization Helpers

    def sync_scroll_metrics(self) -> None:
        self.scroll_controller.update_scroll_metrics(
            self.horizontalScrollBar().value(),
            self.horizontalScrollBar().minimum(),
            self.horizontalScrollBar().maximum(),
            float(self.viewport().width())
        )

    def sync_vertical_metrics(self) -> None:
        viewport_height = float(self.viewport().height())
        visible_bottom  = self.mapToScene(0, int(viewport_height)).y()

        self.scroll_controller.update_vertical_metrics(
            self.verticalScrollBar().value(),
            self.verticalScrollBar().minimum(),
            self.verticalScrollBar().maximum()
        )

        self.mouse_controller.set_visible_bottom(visible_bottom)
        
        self.stack_controller.set_environment(
            self.composition,
            self.glyph_controller.glyph_items,
            self.box_height,
            self.box_spacing,
            self.mapToScene(0, 0).y(),
            visible_bottom
        )

    def sync_environment(self) -> None:
        is_playing    = self.playback_manager.is_playing
        is_scrubbing  = self.playback_manager.is_scrubbing
        has_selection = bool(self.glyph_controller.get_selected_glyph_ids())

        self.mouse_controller.set_environment(
            self.px_per_sec,
            self.total_content_width,
            self.row_height,
            self.box_spacing,
            self.track_names,
            is_playing,
            is_scrubbing
        )

        self.sync_vertical_metrics()

        self.keyboard_controller.set_environment(
            self.track_names,
            has_selection,
            is_playing
        )

        self.playback_controller.set_px_per_sec(self.px_per_sec)
        self.playback_controller.set_total_content_width(self.total_content_width)
        self.waveform_controller.set_total_content_width(self.total_content_width)

        self.sync_scroll_metrics()
        
        self.scroll_controller.set_playhead_state(
            self.playback_controller.get_playhead_position_px(),
            self.playback_controller.get_target_playhead_position_px(),
            is_playing,
            is_scrubbing
        )

    # Geometry Updates

    def update_scene_rect(self) -> None:
        audio_duration_sec = self.playback_manager.duration_ms / 1000.0

        if audio_duration_sec > 0:
            visible_duration_sec = audio_duration_sec

        elif self.composition:
            glyph_end_ms = max(
                (
                    glyph["start"] + glyph["duration"]
                    for glyph in self.composition.glyphs.values()
                ),
                default = 0
            )
            visible_duration_sec = glyph_end_ms / 1000.0

        else:
            visible_duration_sec = 0.0
        
        viewport_width       = self.viewport().width()

        scale_clamped = False

        if audio_duration_sec > 0:
            minimum_scale = max(viewport_width / audio_duration_sec, 20.0)

            if self.px_per_sec < minimum_scale:
                self.px_per_sec        = minimum_scale
                self.target_px_per_sec = minimum_scale
                scale_clamped          = True

        width      = visible_duration_sec * self.px_per_sec
        top_margin = Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height
        row_stride = self.row_height + self.box_spacing

        if self.track_names:
            self.playhead.set_height(float(top_margin + len(self.track_names) * row_stride))

        else:
            self.playhead.set_height(None)

        total_height = max(top_margin + len(self.track_names) * row_stride + 100, self.viewport().height())

        self.setSceneRect(
            0,
            0,
            width,
            total_height
        )
        
        self.total_content_width = width
        self.sync_environment()

        if scale_clamped:
            self.waveform_controller.advance_generation_and_clear()
            self.glyph_controller.update_all_glyphs(animate_movement = False)

        self.glyph_controller.update_viewport_visibility()

    def finalize_scene_layout(self) -> None:
        self.update_scene_rect()

        if self.isVisible() and self.viewport().width() > 0 and self.viewport().height() > 0:
            self.viewport().repaint()

        else:
            self.viewport().update()

        self.trigger_pending_spawns_if_visible()

    def trigger_pending_spawns_if_visible(self) -> None:
        if not self.pending_stagger_spawn or not self.isVisible():
            return

        self.pending_stagger_spawn = False
        QTimer.singleShot(60, self.glyph_controller.trigger_pending_spawns)

    # Painting Delegation

    def drawBackground(self, painter: QPainter, rectangle: QRectF) -> None:
        beats = self.composition.beats if self.composition else []
        
        self.renderer.draw_background(
            painter,
            rectangle,
            self.playback_manager.data,
            self.tile_width,
            self.waveform_tiles,
            self.waveform_fade_tiles,
            self.scale_controller.tile_fade_alphas,
            self.scale_anim_active,
            self.scale_controller.waveform_fade_opacity,
            self.px_per_sec,
            beats,
            self.waveform_controller.request_tile
        )

    def is_over_glyph(
            self,
            track:        str,
            hitbox_x:     float,
            hitbox_width: float,
            top_y:        float,
            box_height:   float
        ) -> bool:

        if self.px_per_sec <= 0.0:
            return False

        label_start_ms = (hitbox_x / self.px_per_sec) * 1000.0
        label_end_ms   = ((hitbox_x + hitbox_width) / self.px_per_sec) * 1000.0

        occlusion       = self.glyph_controller.occlusion_controller
        intervals       = occlusion.track_intervals.get(track, ())
        interval_starts = occlusion.track_interval_starts.get(track, ())

        if intervals and interval_starts:
            candidate_index = bisect.bisect_right(interval_starts, label_end_ms) - 1

            if candidate_index >= 0 and intervals[candidate_index][1] > label_start_ms:
                return True

        for item in self.glyph_drag_controller.drag_session:
            if item.track != track or item.is_occluded:
                continue

            if item.start_ms <= label_end_ms and (item.start_ms + item.duration_ms) >= label_start_ms:
                return True

        hitbox_scene_rectangle = QRectF(
            hitbox_x,
            top_y,
            hitbox_width,
            box_height
        )

        for glyph_id in (self.stack_controller.expanded_stack or ()):
            item = self.glyph_controller.glyph_items.get(glyph_id)

            if not item or not item.isVisible() or item.opacity() <= 0:
                continue

            if hitbox_scene_rectangle.intersects(item.sceneBoundingRect()):
                return True

        return False

    def drawForeground(self, painter: QPainter, rectangle: QRectF) -> None:
        viewport_rectangle = QRectF(self.viewport().rect())
        viewport_transform = self.viewportTransform()
        visible_top        = self.mapToScene(0, 0).y()
        visible_bottom     = self.mapToScene(0, self.viewport().height()).y()
        scene_x            = self.mapToScene(int(self.box_spacing), 0).x()

        self.renderer.draw_foreground(
            painter,
            viewport_rectangle,
            self.track_names,
            self.row_height,
            self.box_height,
            self.box_spacing,
            self.px_per_sec,
            viewport_transform,
            visible_top,
            visible_bottom,
            scene_x,
            self.edge_bump_offset,
            self.edge_bump_side,
            self.edge_bump_alpha,
            self.is_over_glyph,
            self.keyboard_controller.is_track_dimmed,
            self.keyboard_controller.get_key_hint_for_track,
            lambda index, value: self.viewport().update(),
            self.compute_offscreen_indicator_targets()
        )

    def calculate_viewport_pan_for_ms(self, time_ms: float) -> float:
        viewport_width = self.viewport().width()

        if viewport_width <= 0 or self.px_per_sec <= 0.0:
            return 0.0

        scene_x    = (float(time_ms) / 1000.0) * self.px_per_sec
        viewport_x = scene_x - self.horizontalScrollBar().value()
        ratio      = viewport_x / float(viewport_width)

        return max(-1.0, min(1.0, (ratio - 0.5) * 2.0))

    def calculate_viewport_pan_for_items(self, items: list[Widgets.GlyphItem]) -> float:
        if not items:
            return 0.0

        center_ms = sum(float(item.start_ms) + float(item.duration_ms) * 0.5 for item in items) / float(len(items))

        return self.calculate_viewport_pan_for_ms(center_ms)

    def calculate_track_pitch(
            self,
            track_name: str,
            base_speed: float = 1.0
        ) -> float:

        if not self.track_names or track_name not in self.track_names:
            return base_speed

        track_count = len(self.track_names)

        if track_count <= 1:
            return base_speed

        track_index = self.track_names.index(track_name)
        ratio       = float(track_index) / float(track_count - 1)

        return base_speed * (1.18 - ratio * 0.36)

    def resolve_highlight_payload_for_item(self, item: Widgets.GlyphItem) -> dict | None:
        data = item.data

        if not data or not self.composition:
            return None

        if data.get("video"):
            video_events = self.composition.cached_video_effects.get(item.glyph_id, [])
            first_frame  = next((event for event in video_events if event.get("segments")), None)

            if first_frame is not None:
                return first_frame

        return data

    def schedule_viewport_update(self, *arguments: object) -> None:
        if not self.viewport_update_timer.isActive():
            self.viewport_update_timer.start()

    def schedule_stack_indicator_refresh(self, *arguments: object) -> None:
        if not self.stack_indicator_timer.isActive():
            self.stack_indicator_timer.start()

    def refresh_stack_indicators_coalesced(self) -> None:
        self.stack_controller.refresh_indicators_from_environment()

    def schedule_visualizer_highlights(self, *arguments: object) -> None:
        if not self.visualizer_highlight_timer.isActive():
            self.visualizer_highlight_timer.start()

    def sync_visualizer_highlights(self, *arguments: object) -> None:
        if self.glyph_visualizer is None or not self.composition:
            return

        highlight_entries = []

        for item in self.glyph_controller.get_selected_glyph_items():
            payload = self.resolve_highlight_payload_for_item(item)

            if payload is not None:
                highlight_entries.append((payload, 0.45))

        hovered_item = self.glyph_controller.hovered_item

        if hovered_item is not None:
            payload = self.resolve_highlight_payload_for_item(hovered_item)

            if payload is not None:
                highlight_entries.append((payload, 0.90))

        hovered_track = self.mouse_controller.hovered_track_label

        if hovered_track is not None:
            highlight_entries.append(({"track": hovered_track}, 0.70))

        self.glyph_visualizer.set_highlights(highlight_entries)

    def compute_offscreen_indicator_targets(self) -> dict[str, tuple[bool, float, float]]:
        targets = {
            "left":   (False, 0.0, 4.0),
            "right":  (False, 0.0, 4.0),
            "top":    (False, 0.0, 4.0),
            "bottom": (False, 0.0, 4.0)
        }

        selected_items = self.glyph_controller.get_selected_glyph_items()

        if not selected_items:
            return targets

        view_width         = float(self.viewport().width())
        view_height        = float(self.viewport().height())
        margin_px          = 6.0
        thickness_px       = 4.0
        viewport_transform = self.viewportTransform()

        if view_width <= margin_px * 2.0 or view_height <= margin_px * 2.0:
            return targets

        active_edges     = self.renderer.offscreen_indicator_active
        left_visible     = []
        left_all         = []
        right_visible    = []
        right_all        = []
        top_all          = []
        bottom_all       = []

        height_px        = float(self.box_height)
        geometry_version = self.glyph_controller.geometry_version
        is_translation   = viewport_transform.type() == QTransform.TransformationType.TxTranslate
        translate_x      = viewport_transform.dx()
        translate_y      = viewport_transform.dy()

        for item in selected_items:
            if item.geometry_version == geometry_version:
                scene_x  = float(item.pos().x())
                scene_y  = float(item.pos().y())
                width_px = item.visual_width_px

            else:
                scene_x  = item.ms_to_px(item.start_ms)
                scene_y  = item.calculate_y_pos()
                width_px = item.ms_to_px(item.duration_ms)

            if is_translation:
                vx1 = scene_x + translate_x
                vy1 = scene_y + translate_y
                vx2 = vx1 + width_px
                vy2 = vy1 + height_px

            else:
                top_left     = viewport_transform.map(QPointF(scene_x, scene_y))
                bottom_right = viewport_transform.map(QPointF(scene_x + width_px, scene_y + height_px))
                vx1, vy1     = top_left.x(), top_left.y()
                vx2, vy2     = bottom_right.x(), bottom_right.y()

            if vx2 <= 0.0:
                left_all.append((item.track, vy1, vy2))

                if vy2 > 0.0 and vy1 < view_height:
                    left_visible.append((item.track, vy1, vy2))

            if vx1 >= view_width:
                right_all.append((item.track, vy1, vy2))

                if vy2 > 0.0 and vy1 < view_height:
                    right_visible.append((item.track, vy1, vy2))

            if vy2 <= 0.0:
                top_all.append((vx1, vx2))

            if vy1 >= view_height:
                bottom_all.append((vx1, vx2))

        max_vertical_len = max(thickness_px, view_height - margin_px * 2.0)
        left_claimed     = False
        right_claimed    = False

        for edge_name, visible_bucket, all_bucket in (
            ("left",  left_visible,  left_all),
            ("right", right_visible, right_all)
        ):
            if visible_bucket:
                unique_tracks      = {entry[0] for entry in visible_bucket}
                desired_height     = min(max_vertical_len, max(thickness_px, float(len(unique_tracks)) * float(self.box_height)))
                half_height        = desired_height * 0.5
                mid_y              = sum((entry[1] + entry[2]) * 0.5 for entry in visible_bucket) / float(len(visible_bucket))
                clamped_center     = max(margin_px + half_height, min(view_height - margin_px - half_height, mid_y))
                targets[edge_name] = (True, clamped_center, desired_height)
                continue

            if all_bucket and edge_name in active_edges:
                mid_y = sum((entry[1] + entry[2]) * 0.5 for entry in all_bucket) / float(len(all_bucket))
                dot_y = margin_px + thickness_px * 0.5 if mid_y <= 0.0 else view_height - margin_px - thickness_px * 0.5

                targets[edge_name] = (True, dot_y, thickness_px)

                if edge_name == "left":
                    left_claimed = True

                else:
                    right_claimed = True

        top_items = [
            entry
            for entry in top_all
            if not (left_claimed and entry[1] <= 0.0) and not (right_claimed and entry[0] >= view_width)
        ]

        bottom_items = [
            entry
            for entry in bottom_all
            if not (left_claimed and entry[1] <= 0.0) and not (right_claimed and entry[0] >= view_width)
        ]

        min_span_left  = margin_px
        max_span_right = view_width - margin_px

        for edge_name, bucket in (("top", top_items), ("bottom", bottom_items)):
            if not bucket:
                continue

            first_left = min(entry[0] for entry in bucket)
            last_right = max(entry[1] for entry in bucket)

            if last_right <= min_span_left:
                targets[edge_name] = (True, min_span_left + thickness_px * 0.5, thickness_px)
                continue

            if first_left >= max_span_right:
                targets[edge_name] = (True, max_span_right - thickness_px * 0.5, thickness_px)
                continue

            clamped_left  = max(min_span_left, first_left)
            clamped_right = min(max_span_right, last_right)
            length_px     = max(thickness_px, clamped_right - clamped_left)
            center_x      = (clamped_left + clamped_right) * 0.5

            targets[edge_name] = (True, center_x, length_px)

        return targets

    # Edge Bumps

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

    # Scaling Handler

    def on_scale_started(self) -> None:
        visible_range = self.mapToScene(self.viewport().rect()).boundingRect()
        first_tile    = max(0, int(visible_range.left() // self.tile_width) - 1)
        last_tile     = int(visible_range.right() // self.tile_width) + 1

        self.waveform_fade_tiles = {
            index: tile
            for index in range(first_tile, last_tile + 1)
            if (tile := self.waveform_tiles.get(index)) is not None
        }

    def clear_waveform_fade_tiles(self) -> None:
        self.waveform_fade_tiles.clear()

    def scale_view(
            self,
            delta:             float        = 0.0,
            force_update:      bool         = False,
            anchor_viewport_x: float | None = None
        ) -> None:

        if anchor_viewport_x is None:
            mouse_local = self.viewport().mapFromGlobal(QCursor.pos())

            if 0 <= mouse_local.x() <= self.viewport().width():
                anchor_viewport_x = float(mouse_local.x())

        duration_sec = self.playback_manager.duration_ms / 1000.0
        
        self.scale_controller.scale_view(
            delta,
            duration_sec,
            float(self.viewport().width()),
            float(self.horizontalScrollBar().value()),
            anchor_viewport_x
        )

    def handle_scale_requested(self, delta: float, anchor_x: float) -> None:
        anchor = None if anchor_x < 0.0 else anchor_x
        self.scale_view(delta, anchor_viewport_x = anchor)

    def sync_scene_index_method(self) -> None:
        should_disable = self.is_scale_index_suspended or self.is_drag_index_suspended

        if should_disable and self.scene_index_method_before_scaling is None:
            self.scene_index_method_before_scaling = self.scene.itemIndexMethod()
            self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
            return

        if not should_disable and self.scene_index_method_before_scaling is not None:
            self.scene.setItemIndexMethod(self.scene_index_method_before_scaling)
            self.scene_index_method_before_scaling = None

    def on_glyph_drag_state_changed(self, is_dragging: bool) -> None:
        self.is_drag_index_suspended = is_dragging
        self.sync_scene_index_method()

    def on_scale_animation_state_changed(self, is_active: bool) -> None:
        self.is_scale_index_suspended = is_active
        self.sync_scene_index_method()
        self.glyph_controller.set_caching_active(not is_active)

    def handle_vertical_scale_changed(self, zoom: float) -> None:
        self.renderer.invalidate_track_grid_cache()
        self.update_scene_rect()
        self.glyph_controller.update_all_glyphs(animate_movement = False)
        self.viewport().update()

    def handle_scroll_to_anchor(self, anchor_ms: float, anchor_view: float) -> None:
        self.update_scene_rect()
        new_anchor_px    = (anchor_ms / 1000.0) * self.px_per_sec
        new_scroll_value = round(new_anchor_px - anchor_view)
        self.horizontalScrollBar().setValue(new_scroll_value)
        self.sync_environment()

        if self.should_dispatch_synthetic_mouse_move():
            self.dispatch_synthetic_mouse_move()

    # Playback And Playhead Slots

    def get_playhead_position_px(self) -> float:
        return self.playback_controller.get_playhead_position_px()

    def get_target_playhead_position_px(self) -> float:
        return self.playback_controller.get_target_playhead_position_px()

    def set_playhead_position_px(self, position_px: float, animate: bool = False) -> None:
        self.playback_controller.set_playhead_position_px(position_px, animate)

    def get_playhead_position_ms(self) -> float:
        return self.playback_controller.get_playhead_position_ms()

    def set_playhead_position_ms(self, position_ms: float, animate: bool = False) -> None:
        self.playback_controller.set_playhead_position_ms(position_ms, animate)

    def scroll_to_playhead(self, animate: bool = False) -> None:
        self.scroll_controller.scroll_to_playhead(animate = animate)

    def scroll_to_normalized_position(self, normalized_position: float, animate: bool = False) -> None:
        self.scroll_controller.scroll_to_normalized_position(normalized_position, self.total_content_width)

    def handle_playhead_updated_px(self, position_px: float) -> None:
        self.scroll_controller.on_playhead_moved(position_px)

        if self.should_dispatch_synthetic_mouse_move():
            self.dispatch_synthetic_mouse_move()

    def handle_syncer_play(self, position_ms: float) -> None:
        if self.composition:
            self.composition.syncer.play(position_ms)

    def handle_syncer_stop(self) -> None:
        if self.composition:
            self.composition.syncer.stop()

    def handle_visualizer_play(self, position_ms: float) -> None:
        if self.glyph_visualizer and self.composition:
            self.glyph_visualizer.set_schedule(self.composition.glyphs.visualizator_data)
            self.glyph_visualizer.play_all(position_ms)

    def handle_visualizer_stop(self) -> None:
        if self.glyph_visualizer:
            self.glyph_visualizer.stop_all()

    def handle_ruler_scrub_started(self, position_ms: float) -> None:
        if self.composition:
            self.composition.syncer.stop()

        if self.glyph_visualizer:
            self.glyph_visualizer.on_playhead_scrubbed(position_ms)

    def handle_ruler_scrub_updated(self, position_ms: float) -> None:
        if self.glyph_visualizer:
            self.glyph_visualizer.on_playhead_scrubbed(position_ms)

    def handle_ruler_scrub_ended(self) -> None:
        pass

    def handle_play_pause_toggle(self, loop_mode: bool) -> None:
        if loop_mode:
            if self.playback_manager.is_playing:
                self.playback_manager.loop = not self.playback_manager.loop
                status                     = "enabled" if self.playback_manager.loop else "disabled"
                self.display_tooltip(f"Loop {status}")
                
                return

            self.playback_manager.loop = True
            self.display_tooltip("Loop playback started")

            position_ms = self.get_playhead_position_ms()
            duration_ms = self.playback_manager.duration_ms

            if duration_ms > 0 and position_ms >= (duration_ms - 50.0):
                self.set_playhead_position_ms(0.0)
                self.horizontalScrollBar().setValue(0)
                self.scroll_to_playhead()
                position_ms = 0.0

            self.playback_manager.toggle_playback(position_ms)
            
            return

        if not self.playback_manager.is_playing:
            self.playback_manager.loop = False

        position_ms = self.get_playhead_position_ms()
        duration_ms = self.playback_manager.duration_ms

        if duration_ms > 0 and position_ms >= (duration_ms - 50.0):
            self.set_playhead_position_ms(0.0)
            self.horizontalScrollBar().setValue(0)
            self.scroll_to_playhead()
            self.playback_manager.toggle_playback(0.0)
            
            return

        self.playback_manager.toggle_playback(position_ms)

    def handle_playhead_manual_jump(
            self,
            target_ms:  float,
            sound_name: str,
            lock_tag:   str
        ) -> None:

        position_ms = self.playback_manager.duration_ms if target_ms < 0.0 else target_ms

        Player.ui_player.play_sound(
            name        = sound_name,
            volume      = 0.5,
            lock_tag    = lock_tag,
            setting_key = "timeline_jump_sounds"
        )
        
        self.set_playhead_position_ms(position_ms, animate = True)
        self.scroll_to_playhead(animate = True)

    def handle_playhead_manual_move(self, delta_px: int) -> None:
        if self.playback_manager.is_playing:
            return

        tone = 1.0 + delta_px / 200.0
        pan  = self.calculate_playhead_pan()

        Player.ui_player.play_sound(
            name        = "Controls/Playhead/Move",
            speed       = tone,
            volume      = 0.2,
            pan         = pan,
            setting_key = "playhead_sounds"
        )

        current_x = self.get_playhead_position_px()
        target_x  = max(0.0, min(self.total_content_width, current_x + delta_px))
        
        self.set_playhead_position_px(target_x, animate = True)

    def calculate_playhead_pan(self) -> float:
        return self.calculate_viewport_pan_for_ms(self.get_playhead_position_ms())

    # Scroll Ticking Management

    def on_horizontal_scroll_changed(self, value: int) -> None:
        self.sync_scroll_metrics()
        self.glyph_controller.update_viewport_visibility()

        if self.should_dispatch_synthetic_mouse_move():
            self.dispatch_synthetic_mouse_move()

    def on_vertical_scroll_changed(self, value: int) -> None:
        self.sync_vertical_metrics()
        self.glyph_controller.update_viewport_visibility()
        self.viewport().update()

    def handle_scroll_horizontal_delta(self, delta_px: int) -> None:
        scrollbar = self.horizontalScrollBar()
        scrollbar.setValue(scrollbar.value() + delta_px)

    def handle_scroll_vertical_delta(self, delta_px: int) -> None:
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.value() + delta_px)

    def handle_user_scroll(self) -> None:
        self.start_scroll_tick()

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
        is_idle = self.scroll_controller.tick()

        if self.should_dispatch_synthetic_mouse_move():
            self.dispatch_synthetic_mouse_move()

        if is_idle:
            self.stop_scroll_tick()

    # Synthetic Mouse Events

    def should_dispatch_synthetic_mouse_move(self) -> bool:
        if not self.isVisible():
            return False

        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return False

        is_dragging_in_timeline = (
            self.mouse_controller.is_marquee_selecting or
            self.mouse_controller.is_dragging_glyphs   or
            self.mouse_controller.is_scrubbing_ruler
        )

        if is_dragging_in_timeline:
            return True

        should_sync = (
            self.playback_manager.is_playing             or
            self.scroll_controller.is_auto_scroll_active or
            self.scroll_controller.is_flying             or
            self.scroll_controller.drag_is_active        or
            self.scroll_controller.is_scrubbing          or
            self.mouse_controller.is_hovering_ruler      or
            self.playhead_hover.isVisible()
        )

        if not should_sync:
            return False

        viewport           = self.viewport()
        widget_under_mouse = QApplication.widgetAt(QCursor.pos())

        return widget_under_mouse is viewport or (widget_under_mouse is not None and viewport.isAncestorOf(widget_under_mouse))

    def dispatch_synthetic_mouse_move(self) -> None:
        global_position    = QCursor.pos()
        viewport_point     = self.viewport().mapFromGlobal(global_position)

        mouse_buttons      = QApplication.mouseButtons()
        keyboard_modifiers = QApplication.queryKeyboardModifiers()

        synthetic_event = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(viewport_point),
            QPointF(global_position),
            Qt.MouseButton.NoButton,
            mouse_buttons,
            keyboard_modifiers
        )

        QApplication.sendEvent(self.viewport(), synthetic_event)

    # Mouse Events Delegation

    def handle_marquee_started(self, start_point: QPointF) -> None:
        self.glyph_controller.begin_bulk_selection()
        self.marquee_item.start_marquee(start_point)

    def handle_marquee_updated(self, end_point: QPointF) -> None:
        self.marquee_item.update_end_point(end_point, animate = False)

    def handle_marquee_ended(self) -> None:
        self.marquee_item.end_marquee()
        self.glyph_controller.end_bulk_selection()
        self.scroll_controller.reset_edge_hit_state()

    def handle_ruler_pressed(self, scene_x: float) -> None:
        if self.playhead_hover.isVisible():
            self.playhead_hover.hide_animated()

        position_ms = (scene_x / self.px_per_sec) * 1000.0 if self.px_per_sec > 0.0 else 0.0
        self.playback_controller.begin_ruler_scrub(position_ms, animate_playhead = True)

    def handle_ruler_dragged(self, scene_x: float, viewport_point: QPoint) -> None:
        position_ms = (scene_x / self.px_per_sec) * 1000.0 if self.px_per_sec > 0.0 else 0.0
        self.playback_controller.update_ruler_scrub(position_ms)
        self.scroll_controller.process_scrub_drag_position(viewport_point.x())

    def handle_ruler_released(self) -> None:
        self.playback_controller.end_ruler_scrub()
        self.scroll_controller.reset_edge_hit_state()

    def handle_ruler_hovered(self, scene_x: float) -> None:
        self.playhead_hover.show_at(scene_x, immediate = self.playback_manager.is_playing)

    def handle_track_label_clicked(self, track_name: str) -> None:
        playhead_ms = int(self.get_playhead_position_ms())
        audio_delay = Constants.current_settings.get("audio_delay_ms", 0)

        if self.playback_manager.is_playing and audio_delay != 0:
            playhead_ms = max(0, playhead_ms + audio_delay)

        self.glyph_controller.spawn_glyph_at(track_name, playhead_ms, self.playback_manager.duration_ms)

    def handle_empty_area_double_clicked(self, track_name: str, time_ms: int) -> None:
        self.glyph_controller.spawn_glyph_at(track_name, time_ms, self.playback_manager.duration_ms)

    def handle_drag_scroll_requested(self, point: QPoint | QPointF) -> None:
        target_point = point.toPoint() if isinstance(point, QPointF) else point

        if target_point.x() < 0 or target_point.x() > self.width() or target_point.y() < 0 or target_point.y() > self.height():
            local_x = float(self.viewport().mapFromGlobal(target_point).x())

        else:
            local_x = float(target_point.x())

        self.scroll_controller.process_drag_position(local_x)

    def handle_scrub_scroll_requested(self, point: QPoint | QPointF) -> None:
        target_point = point.toPoint() if isinstance(point, QPointF) else point

        if target_point.x() < 0 or target_point.x() > self.width() or target_point.y() < 0 or target_point.y() > self.height():
            local_x = float(self.viewport().mapFromGlobal(target_point).x())

        else:
            local_x = float(target_point.x())

        self.scroll_controller.process_scrub_drag_position(local_x)

    def handle_selection_cleared(self) -> None:
        self.glyph_controller.clear_selection()

    # Keyboard And Navigation Handlers

    def handle_history_action_applied(
            self,
            action:  object,
            is_undo: bool
        ) -> None:

        if not self.composition:
            return

        if self.playback_manager.is_playing:
            self.scroll_controller.notify_user_scroll()

        affected_glyphs = action.get_affected_glyphs(is_undo)

        if not affected_glyphs or self.px_per_sec <= 0.0:
            return

        min_x    = min(float(glyph["start"]) for glyph in affected_glyphs) / 1000.0 * self.px_per_sec
        max_x    = max(float(glyph["start"]) + float(glyph["duration"]) for glyph in affected_glyphs) / 1000.0 * self.px_per_sec

        scroll_x = float(self.horizontalScrollBar().value())
        view_w   = float(self.viewport().width())

        if max_x <= scroll_x + 12.0 or min_x >= scroll_x + view_w - 12.0:
            target_scroll_x = (min_x + max_x) * 0.5 - view_w * 0.5
            self.scroll_controller.smooth_scroll_horizontal_to(target_scroll_x)

        top_margin_px = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height) + self.box_spacing
        row_stride    = self.row_height + self.box_spacing
        offset_y      = (self.row_height - self.box_height) * 0.5

        y_ranges = [
            (
                top_margin_px + float(self.track_names.index(glyph["track"])) * row_stride + offset_y,
                top_margin_px + float(self.track_names.index(glyph["track"])) * row_stride + offset_y + self.box_height
            )
            for glyph in affected_glyphs
            if glyph["track"] in self.track_names
        ]

        if not y_ranges:
            return

        min_y    = min(pair[0] for pair in y_ranges)
        max_y    = max(pair[1] for pair in y_ranges)
        scroll_y = float(self.verticalScrollBar().value())
        view_h   = float(self.viewport().height())

        if max_y <= scroll_y + 8.0 or min_y >= scroll_y + view_h - 8.0:
            target_scroll_y = (min_y + max_y) * 0.5 - view_h * 0.5
            self.scroll_controller.smooth_scroll_vertical_to(target_scroll_y)

    def handle_undo_requested(self) -> None:
        self.nudge_controller.finish_nudge_session()
        self.glyph_drag_controller.cancel_drag()
        self.history_controller.undo()
        self.viewport().update()

    def handle_redo_requested(self) -> None:
        self.nudge_controller.finish_nudge_session()
        self.glyph_drag_controller.cancel_drag()
        self.history_controller.redo()
        self.viewport().update()

    def handle_navigate_glyph(self, direction: int) -> None:
        target_start_ms = self.glyph_controller.navigate_glyph(direction, self.get_playhead_position_ms())

        if target_start_ms is not None and self.total_content_width > 0:
            target_px           = target_start_ms / 1000.0 * self.px_per_sec
            normalized_position = target_px / self.total_content_width
            
            self.scroll_to_normalized_position(normalized_position)

    def handle_zoom_selection(self) -> None:
        selected_items = self.glyph_controller.get_selected_glyph_items()
        
        self.scale_controller.zoom_to_selection(
            selected_items,
            self.playback_manager.duration_ms,
            float(self.viewport().width()),
            float(self.horizontalScrollBar().value()),
            float(self.horizontalScrollBar().maximum())
        )

    def handle_zoom_fit(self) -> None:
        self.scale_controller.zoom_to_fit(
            self.playback_manager.duration_ms,
            float(self.viewport().width()),
            float(self.horizontalScrollBar().value())
        )

    def handle_escape(self) -> None:
        if self.stack_controller.expanded_stack:
            all_ids = list(self.glyph_controller.glyph_items.keys())
            self.stack_controller.collapse_stack(all_ids, self.glyph_controller.glyph_items, self.composition)
            
            return

        self.glyph_controller.clear_selection()

    def handle_nudge_committed(
            self,
            before:         dict,
            after:          dict,
            property_names: set
        ) -> None:

        self.history_controller.push_action(Actions.ActionModify(self.glyph_controller, before, after))

        if "duration" in property_names and self.composition:
            for glyph_id, glyph in after.items():
                if glyph.get("video"):
                    self.composition.start_video_expansion(glyph_id, glyph)

        self.stack_controller.refresh_stack_indicators(self.glyph_controller.glyph_items, self.composition, force = True)
        self.glyph_controller.refresh_all_occlusion()

    # Media Import Handlers

    def handle_media_glyph_spawned(
            self,
            glyph_id:    int,
            track:       str,
            start_ms:    int,
            duration_ms: int
        ) -> None:

        self.glyph_controller.create_glyph_items([glyph_id])

        if self.composition:
            self.composition.syncer.pulse_track(track)

        self.update_scene_rect()

    def handle_media_glyph_completed(
            self,
            glyph_id:        int,
            duration:        int,
            video_data:      dict        | None,
            events:          list[dict]  | None,
            events_start_ms: int         | None,
            segments:        list[int]   | None,
            levels:          list[float] | None
        ) -> None:

        self.glyph_edit_controller.complete_media_glyph(
            glyph_id,
            duration,
            self.playback_manager.duration_ms,
            video_data,
            events,
            events_start_ms,
            segments,
            levels
        )

        self.update_scene_rect()

    def handle_media_glyph_failed(
            self,
            glyph_id:      int,
            error_message: str
        ) -> None:

        self.glyph_controller.delete_glyphs([glyph_id], push_undo = False)
        Windows.ErrorWindow("Media import failed", error_message, parent = self).exec()

    # Tooltips

    def display_tooltip(self, text: str, attach_to_selected: bool = False) -> None:
        self.tooltip.show_tooltip_at(text, plan_hide = True, attach_to_selected = attach_to_selected)

    # Qt Event Handlers

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if not self.composition:
            return

        scene_position = self.mapToScene(event.pos())
        items          = self.scene.items(scene_position)
        glyph_item     = next((item for item in items if isinstance(item, Widgets.GlyphItem) and not item.is_occluded), None)

        if glyph_item and (event.modifiers() & Qt.KeyboardModifier.AltModifier):
            event.accept()
            return

        pan = self.calculate_window_pan(event.globalPos())

        if glyph_item:
            glyph_item.marquee_select_animation()

            if not glyph_item.isSelected():
                self.glyph_controller.clear_selection()
                glyph_item.setSelected(True)

            selected_items = self.glyph_controller.get_selected_glyph_items()
            selected_ids   = [item.glyph_id for item in selected_items]
            glyph          = self.composition.get_glyph(glyph_item.glyph_id)

            if glyph:
                self.context_menu_controller.open_for_glyphs(
                    event.globalPos(),
                    selected_ids,
                    selected_items,
                    glyph,
                    self.composition,
                    pan
                )

            return

        top_height = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height)
        start_y    = top_height + self.box_spacing
        row_stride = self.row_height + self.box_spacing
        track_name = None

        if scene_position.y() >= start_y and self.track_names:
            row_index = int((scene_position.y() - start_y) // row_stride)

            if 0 <= row_index < len(self.track_names):
                track_name = self.track_names[row_index]

        click_ms = int(max(0.0, (max(0.0, scene_position.x()) / self.px_per_sec) * 1000.0))

        self.context_menu_controller.open_for_empty_area(
            event.globalPos(),
            track_name,
            click_ms,
            bool(self.glyph_controller.copied_data),
            bool(self.glyph_controller.glyph_items),
            pan
        )

    def calculate_window_pan(self, global_position: QPoint) -> float:
        window = self.window()

        if not window or window.width() <= 0:
            return 0.0

        relative_x = (global_position.x() - window.geometry().x()) / window.width()

        return max(-1.0, min(1.0, relative_x * 2.0 - 1.0))

    def wheelEvent(self, event: QWheelEvent) -> None:
        self.scroll_controller.process_wheel_event(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.NativeGesture:
            gesture_event = event

            if gesture_event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.scroll_controller.process_pinch_event(gesture_event.value())
                return True

        return super().event(event)

    def viewportEvent(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Gesture:
            gesture_event = event
            pinch_gesture = gesture_event.gesture(Qt.GestureType.PinchGesture)

            if pinch_gesture and pinch_gesture.changeFlags() & QPinchGesture.ChangeFlag.ScaleFactorChanged:
                self.scroll_controller.process_pinch_event(pinch_gesture.scaleFactor() - 1.0)

            return True

        return super().viewportEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        scene_position = self.mapToScene(event.pos())
        items          = self.scene.items(scene_position)

        has_glyph      = any(isinstance(item, Widgets.GlyphItem) and not item.is_occluded for item in items)
        has_item       = bool(self.itemAt(event.pos()))

        consumed = self.mouse_controller.process_mouse_press(
            event,
            scene_position,
            has_glyph,
            has_item
        )

        if not consumed:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        scene_position = self.mapToScene(event.pos())
        self.mouse_controller.process_mouse_move(event, scene_position, event.pos())
        
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.mouse_controller.process_mouse_release(event)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        scene_position = self.mapToScene(event.pos())
        items          = self.scene.items(scene_position)
        has_glyph      = any(isinstance(item, Widgets.GlyphItem) and not item.is_occluded for item in items)

        handled = self.stack_controller.handle_double_click(
            event,
            scene_position,
            has_glyph,
            items,
            self.glyph_controller,
            self.composition,
            float(self.viewport().height()),
            self.mapToScene(0, 0).y(),
            self.mapToScene(0, int(self.viewport().height())).y()
        )

        if handled:
            event.accept()
            return

        consumed = self.mouse_controller.process_double_click(event, scene_position, has_glyph)

        if not consumed:
            super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.mouse_controller.handle_leave()
        super().leaveEvent(event)

    def refresh_viewport_after_show(self) -> None:
        if not self.isVisible():
            return

        self.update_scene_rect()
        self.viewport().update()
        self.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.update_scene_rect()

        if self.viewport().width() > 0 and self.viewport().height() > 0:
            self.viewport().repaint()

        else:
            self.viewport().update()

        QTimer.singleShot(0, self.refresh_viewport_after_show)
        self.trigger_pending_spawns_if_visible()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)

        if self.pending_visual_unload:
            self.finalize_visual_unload()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.update_scene_rect()
        self.viewport().update()

    def prepare_drop_ghost(self, event: QDragEnterEvent) -> None:
        paths = self.media_import_controller.supported_media_urls(event)

        if not paths or not self.composition:
            self.clear_drop_ghost()
            return

        first_path  = paths[0]
        file_name   = os.path.basename(first_path)
        duration_ms = int(self.composition.duration_ms)

        if MediaConverter.is_video_file(first_path):
            probed_ms = MediaConverter.probe_video_duration_ms(first_path)

            if probed_ms > 0:
                duration_ms = probed_ms

        self.drop_ghost_paths       = paths
        self.drop_ghost_duration_ms = max(10, duration_ms)
        self.drop_ghost_label       = f"{file_name} (+{len(paths) - 1})" if len(paths) > 1 else file_name

    def update_drop_ghost(self, viewport_point: QPoint) -> None:
        if not self.composition:
            self.clear_drop_ghost()
            return

        scene_position = self.mapToScene(viewport_point)
        target         = self.media_import_controller.resolve_drop_target(
            viewport_point,
            scene_position,
            self.px_per_sec,
            self.box_spacing,
            self.row_height,
            self.track_names
        )

        if target is None:
            self.clear_drop_ghost()
            return

        track_name, start_ms = target
        audio_duration_ms    = self.playback_manager.duration_ms
        resolved_duration    = self.drop_ghost_duration_ms

        if audio_duration_ms > 0:
            remaining_ms = int(audio_duration_ms) - start_ms

            if remaining_ms < 10:
                self.clear_drop_ghost()
                return

            resolved_duration = min(resolved_duration, remaining_ms)

        top_margin_px = float(Styles.Metrics.Tracks.RulerHeight + Styles.Metrics.Waveform.Height) + self.box_spacing
        row_stride    = self.row_height + self.box_spacing
        track_index   = self.track_names.index(track_name)
        offset_y      = (self.row_height - self.box_height) * 0.5
        target_y_px   = top_margin_px + float(track_index) * row_stride + offset_y
        start_px      = (float(start_ms) / 1000.0) * self.px_per_sec
        width_px      = (float(resolved_duration) / 1000.0) * self.px_per_sec
        label         = f"{self.drop_ghost_label}  •  {start_ms} ms"

        if not self.drop_ghost_active:
            self.drop_ghost_active = True
            self.drop_ghost.show_ghost(
                start_px,
                target_y_px,
                width_px,
                self.box_height,
                label
            )

            return

        self.drop_ghost.update_target(
            start_px,
            target_y_px,
            width_px,
            self.box_height,
            label
        )

    def clear_drop_ghost(self) -> None:
        self.drop_ghost_active = False
        self.drop_ghost.hide_ghost()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self.media_import_controller.validate_drag_event(event, self.composition):
            self.prepare_drop_ghost(event)
            self.update_drop_ghost(event.position().toPoint())
            event.acceptProposedAction()

            return

        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if self.media_import_controller.validate_drag_event(event, self.composition):
            self.update_drop_ghost(event.position().toPoint())
            event.acceptProposedAction()
            return

        self.clear_drop_ghost()
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.clear_drop_ghost()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.clear_drop_ghost()

        if not self.composition:
            event.ignore()
            return

        scene_position = self.mapToScene(event.position().toPoint())
        target         = self.media_import_controller.resolve_drop_target(
            event.position().toPoint(),
            scene_position,
            self.px_per_sec,
            self.box_spacing,
            self.row_height,
            self.track_names
        )

        paths = self.media_import_controller.supported_media_urls(event)

        if target is None or not paths:
            event.ignore()
            return

        track_name, start_ms = target
        self.media_import_controller.import_media_files(
            paths,
            track_name,
            start_ms,
            self.playback_manager.duration_ms
        )
        
        event.acceptProposedAction()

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

    def handle_high_ping_warning(self, latency_ms: float) -> None:
        self.display_tooltip(f"High phone latency: {int(latency_ms)} ms")