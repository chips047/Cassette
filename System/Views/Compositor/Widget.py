from __future__ import annotations

from loguru import logger

from PyQt6.QtGui import (
    QIcon,
    QHideEvent,
    QCloseEvent
)

from PyQt6.QtCore import (
    Qt,
    QSize,
    QTimer,
    pyqtSignal
)

from PyQt6.QtWidgets import (
    QLabel,
    QWidget,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Services import (
    Audio,
    Player,
    ProjectSaver,
    RealTimeVisualizer
)

from System.Interface import (
    Timing,
    Widgets,
    Windows
)

from System.Interface.Animation        import LoomEngine
from System.Interface.Widgets.Controls import BaseControlWidget

from . import Timeline

# Main Compositor Widget

class CompositorWidget(QWidget):
    back_to_main_menu_requested = pyqtSignal()
    loading_finished            = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.setStyleSheet("background-color: #1e1e1e;")

        self.playback_manager = Player.player

        self.is_ejecting                   = False
        self.pending_mini_preview_position = None
        self.pending_visual_reset          = False
        self.cache_debug_window            = None

        self.status_update_timer = QTimer(self)
        self.status_update_timer.setSingleShot(True)
        self.status_update_timer.setInterval(0)
        self.status_update_timer.timeout.connect(self.update_status_bar)

        self.preview_tick_timer = Timing.Timer(
            interval = Constants.FPS_30,
            callback = self.on_preview_tick,
            parent   = self
        )

        self.overall_layout = QVBoxLayout(self)
        self.overall_layout.setContentsMargins(
            8,
            8,
            8,
            8
        )
        
        self.overall_layout.setSpacing(8)

        self.build_controls()
        self.setup_layout()
        self.connect_signals()
        self.configure_focus()

    # Setup

    def build_controls(self) -> None:
        self.top_control_bar_widget = QWidget()
        self.top_control_bar_layout = QHBoxLayout(self.top_control_bar_widget)
        self.top_control_bar_layout.setContentsMargins(
            0,
            0,
            0,
            0
        )
        self.top_control_bar_layout.setSpacing(8)

        self.eject_button        = Widgets.Button("Eject")
        self.export_button       = Widgets.NothingButton("Export")
        self.top_status_label    = QLabel(Constants.STATUS_BAR_DEFAULT)
        self.mini_preview_widget = Widgets.MiniWaveformPreview()

        self.eject_button.register_shortcut("Ctrl + W", "Ctrl+W")
        self.export_button.register_shortcut("Ctrl + Shift + E", "Ctrl+Shift+E")

        default_duration   = int(Constants.current_settings.get("default_glyph_duration_ms", Constants.DEFAULT_DURATION))
        default_brightness = int(Constants.current_settings.get("default_glyph_brightness", Constants.DEFAULT_BRIGHTNESS))

        self.glyph_dur_control = Widgets.DraggableValueControl(
            QIcon("System/Assets/Icons/Compositor/Duration.png"),
            "Duration",
            default_duration,
            5,
            5000,
            5,
            "ms"
        )

        self.brightness_control = Widgets.DraggableValueControl(
            QIcon("System/Assets/Icons/Compositor/Brightness.png"),
            "Brightness",
            default_brightness,
            5,
            100,
            5,
            "%"
        )

        self.playspeed_button = Widgets.CycleButton(
            QIcon("System/Assets/Icons/Compositor/Speed.png"),
            "Speed",
            [
                ("1x",   1.0),
                ("0.5x", 0.5),
                ("0.2x", 0.2)
            ]
        )

        self.default_effect = Widgets.CycleButton(
            QIcon("System/Assets/Icons/Compositor/Effect.png"),
            "Effect",
            [
                ("None", "none"),
                ("Fade out", "fade_out"),
                ("Fade in", "fade_in"),
                ("Fade in out", "fade_in_out")
            ]
        )

        self.register_keybind_tooltip(self.glyph_dur_control,  "D")
        self.register_keybind_tooltip(self.brightness_control, "B / [ ]")
        self.register_keybind_tooltip(self.playspeed_button,   "S")
        self.register_keybind_tooltip(self.default_effect,     "E")

        self.device_status_button = Widgets.ButtonWithOutline(
            icon                 = QIcon("System/Assets/Icons/Compositor/Receiver.png"),
            enable_glitch_effect = False
        )

        self.device_status_button.register_shortcut("Ctrl + Shift + D", "Ctrl+Shift+D")

        self.device_status_button.setFixedSize(
            Styles.Metrics.ElementHeight,
            Styles.Metrics.ElementHeight
        )

        self.device_status_button.setIconSize(QSize(20, 20))

        self.top_status_label.setFont(Utils.NDot(11))
        self.top_status_label.setFixedHeight(Styles.Metrics.ElementHeight)
        self.top_status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.top_status_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.top_status_label.setStyleSheet(Styles.Other.StatusBar)

    def register_keybind_tooltip(self, widget: BaseControlWidget, keybind_text: str) -> None:
        widget.set_keybind(keybind_text)
        widget.hovered.connect(lambda: Widgets.Popups.keybind_popup.handle_hover(target_widget=widget))
        widget.hovered_long.connect(lambda: Widgets.Popups.keybind_popup.handle_long_hover(target_widget=widget))

    def setup_layout(self) -> None:
        control_bar = self.top_control_bar_layout

        control_bar.addWidget(self.eject_button)
        control_bar.addWidget(self.mini_preview_widget, 1)
        control_bar.addWidget(self.glyph_dur_control)
        control_bar.addWidget(self.brightness_control)
        control_bar.addWidget(self.playspeed_button)
        control_bar.addWidget(self.default_effect)
        control_bar.addWidget(self.device_status_button)
        control_bar.addWidget(self.export_button)

        self.overall_layout.addWidget(self.top_control_bar_widget)
        self.overall_layout.addWidget(self.top_status_label)

        self.content_widget = Timeline.ScrollableContent(self)
        self.overall_layout.addWidget(self.content_widget)

    def connect_signals(self) -> None:
        self.export_button.clicked.connect(self.export_ringtone)
        self.eject_button.clicked.connect(self.unload_composition)

        self.playspeed_button.state_changed.connect(self.on_playspeed_state_changed)
        self.default_effect.state_changed.connect(self.on_default_effect_changed)
        self.device_status_button.clicked.connect(self.open_device_status_window)

        self.content_widget.speed_cycle_requested.connect(self.playspeed_button.next_state)
        self.content_widget.effect_cycle_requested.connect(self.default_effect.next_state)

        self.mini_preview_widget.preview_clicked.connect(self.on_mini_preview_clicked)
        self.glyph_dur_control.valueChanged.connect(self.on_duration_control_changed)
        self.brightness_control.valueChanged.connect(self.on_brightness_control_changed)

        Player.bpm_informer.beat_4.connect(self.apply_mini_preview_position)

        self.content_widget.playback_controller.playback_started.connect(self.schedule_status_bar_update)
        self.content_widget.playback_controller.playback_stopped.connect(self.schedule_status_bar_update)
        self.content_widget.playback_controller.ruler_scrub_started.connect(self.schedule_status_bar_update)
        self.content_widget.playback_controller.ruler_scrub_ended.connect(self.schedule_status_bar_update)
        self.content_widget.glyph_controller.selection_changed.connect(self.schedule_status_bar_update)
        self.content_widget.glyph_controller.elements_changed.connect(self.schedule_status_bar_update)
        self.content_widget.glyph_controller.hovered_item_changed.connect(self.schedule_status_bar_update)
        self.content_widget.glyph_drag_controller.drag_state_changed.connect(self.schedule_status_bar_update)

        RealTimeVisualizer.rt_visualizer.status_changed.connect(self.schedule_status_bar_update)

    def configure_focus(self) -> None:
        for child_widget in self.findChildren(QWidget):
            if child_widget is self.content_widget:
                continue

            child_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.content_widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # Slots

    def on_preview_tick(self) -> None:
        if self.playback_manager.is_playing:
            current_position = self.mini_preview_widget.playhead_position
            target_position  = self.pending_mini_preview_position

            if target_position is None or abs(target_position - current_position) < 0.02:
                self.preview_tick_timer.stop()

                return

        if self.pending_mini_preview_position is None:
            self.preview_tick_timer.stop()

            return

        self.apply_mini_preview_position()

    def on_mini_preview_clicked(self, normalized_position: float) -> None:
        if self.playback_manager.is_playing:
            self.playback_manager.toggle_playback()

        self.content_widget.scroll_to_normalized_position(normalized_position)

    def on_playspeed_state_changed(
            self,
            state_index: int,
            speed_value: float
        ) -> None:

        self.playback_manager.set_speed(speed_value, 700)
        Player.bpm_informer.sync_cursor_flash_time()
        self.content_widget.speed_control_used.emit()

    def on_default_effect_changed(
            self,
            state_index:  int,
            effect_value: str
        ) -> None:

        if not self.content_widget.composition:
            return

        self.content_widget.composition.set_default_effect(effect_value)

    def on_duration_control_changed(self, duration_ms: int) -> None:
        if not self.content_widget.composition:
            return

        self.content_widget.composition.set_duration(duration_ms)

    def on_brightness_control_changed(self, brightness_percent: int) -> None:
        if not self.content_widget.composition:
            return

        self.content_widget.composition.set_brightness(brightness_percent)

    # Lifecycle

    def load_composition(self, composition: ProjectSaver.Composition) -> None:
        if self.is_ejecting or self.playback_manager.is_playing or self.playback_manager.is_stopping:
            self.interrupt_eject_and_load(composition)
            return

        self.finish_composition_loading(composition)

    def interrupt_eject_and_load(self, composition: ProjectSaver.Composition) -> None:
        self.is_ejecting = False
        self.content_widget.playback_controller.stop_playhead_tracking()

        self.playback_manager.emergency_stop(
            duration_ms = 600,
            on_finish   = lambda: self.finish_composition_loading(composition)
        )

    def unload_composition(self) -> None:
        logger.warning("Unloading composition from compositor widget and clearing state")

        if self.content_widget.composition:
            self.content_widget.composition.update_progress()

        self.close_active_tutorial()

        self.setEnabled(False)

        self.back_to_main_menu_requested.emit()

        if self.playback_manager.is_playing:
            self.is_ejecting = True

            self.content_widget.playback_controller.stop_playhead_tracking()
            self.playback_manager.fade_out_and_stop(
                duration_ms = Constants.EJECT_FADE_DURATION_MS,
                easing      = LoomEngine.Easing.ease_out_quart
            )

            speed_percent = float(Constants.current_settings.get("animation_speed_percent", 100))
            multiplier    = speed_percent / 100.0

            scaled_fade_duration = int(Constants.EJECT_FADE_DURATION_MS * multiplier)

            QTimer.singleShot(scaled_fade_duration, self.clear_ejecting_flag)

        self.status_update_timer.stop()
        self.preview_tick_timer.stop()
        self.top_status_label.setText(Constants.STATUS_BAR_DEFAULT)

        Player.bpm_informer.reset_cursor_flash_time(
            bpm   = 120.0,
            speed = 1.0
        )

        if self.content_widget.composition:
            self.content_widget.composition.syncer.stop()

        try:
            self.content_widget.playhead_moved_normalized.disconnect(self.on_playhead_position_changed)

        except (TypeError, RuntimeError):
            pass

        if self.isVisible():
            self.pending_visual_reset = True
            return

        self.reset_visual_controls()

    def reset_visual_controls(self) -> None:
        self.pending_visual_reset          = False
        self.pending_mini_preview_position = None

        self.mini_preview_widget.audio     = None
        self.mini_preview_widget.pixmap    = None

        self.mini_preview_widget.set_playhead_position(0.0)
        self.mini_preview_widget.update()

        self.default_effect.reset()
        self.playspeed_button.reset()

        self.glyph_dur_control.set_value(int(Constants.current_settings.get("default_glyph_duration_ms", Constants.DEFAULT_DURATION)))
        self.brightness_control.set_value(int(Constants.current_settings.get("default_glyph_brightness", Constants.DEFAULT_BRIGHTNESS)))

    def finish_composition_loading(self, composition: ProjectSaver.Composition) -> None:
        if self.pending_visual_reset:
            self.reset_visual_controls()

        self.is_ejecting = False

        audio_path = composition.get_playback_audio_path()

        try:
            self.playback_manager.load_audio(audio_path)

        except Audio.CorruptedFileError as error:
            logger.error("Failed to load audio file {}: {}", audio_path, error)
            Windows.ErrorWindow("Load Error", str(error)).exec()
            self.back_to_main_menu_requested.emit()

            return

        Player.bpm_informer.set_bpm(composition.bpm)
        Player.bpm_informer.set_speed(self.playback_manager.base_speed)
        Player.bpm_informer.sync_cursor_flash_time()

        self.content_widget.load_composition(composition)
        self.glyph_dur_control.set_value(composition.duration_ms)
        self.brightness_control.set_value(composition.brightness)

        self.mini_preview_widget.set_audio_data(self.playback_manager.data)
        self.content_widget.playhead_moved_normalized.connect(self.on_playhead_position_changed)

        self.on_elements_changed()
        self.update_status_bar()

        self.setEnabled(True)

        self.loading_finished.emit()

        self.window().activateWindow()
        self.content_widget.check_tutorial()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.content_widget.composition:
            self.content_widget.composition.update_progress()

        super().closeEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)

        if self.pending_visual_reset:
            self.reset_visual_controls()

    def clear_ejecting_flag(self) -> None:
        self.is_ejecting = False

    def close_active_tutorial(self) -> None:
        tutorial = self.content_widget.tutorial_window

        if tutorial is None:
            return

        tutorial.eject_close()
        self.content_widget.tutorial_window = None

    def on_playhead_position_changed(self, normalized_position: float) -> None:
        current_position = self.pending_mini_preview_position

        if current_position is None:
            current_position = self.mini_preview_widget.playhead_position

        preview_width = max(1, self.mini_preview_widget.width())
        threshold     = 1.0 / float(preview_width)

        difference = abs(normalized_position - current_position)

        if difference < threshold:
            return

        self.pending_mini_preview_position = normalized_position

        is_large_jump = difference > 0.05

        if (
            (not self.playback_manager.is_playing or is_large_jump) and
            not self.preview_tick_timer.isActive()
        ):
            self.preview_tick_timer.start()

    def apply_mini_preview_position(self) -> None:
        if self.pending_mini_preview_position is None:
            return

        target_position                    = self.pending_mini_preview_position
        self.pending_mini_preview_position = None

        self.mini_preview_widget.set_playhead_position(target_position)

    # Status Bar

    @staticmethod
    def format_status_time_ms(milliseconds: float) -> str:
        total_ms = max(0, int(round(milliseconds)))
        minutes  = total_ms // 60000
        seconds  = (total_ms % 60000) // 1000
        millis   = total_ms % 1000

        return f"{minutes}:{seconds:02d}.{millis:03d}"

    @staticmethod
    def describe_glyph_brief(glyph_data: dict, device: Constants.DeviceConfig) -> str:
        start_ms = glyph_data["start"]
        end_ms   = start_ms + glyph_data["duration"]
        parts    = [
            f"Track {glyph_data['track']}",
            f"{start_ms} - {end_ms} ms ({glyph_data['duration']} ms)"
        ]

        if glyph_data.get("video"):
            contrast = glyph_data["video"].get("contrast", 50)
            parts.append(f"Video ({contrast}%)")

        elif "effect" in glyph_data and glyph_data["effect"]["name"] != "Fade":
            parts.append(f"Effect: {glyph_data['effect']['name']}")

        elif "effect" in glyph_data and glyph_data["effect"]["name"] == "Fade":
            keyframes = glyph_data["effect"].get("settings", {}).get("keyframes", [])

            if keyframes:
                parts.append(f"Fade: {int(keyframes[0][1])}% -> {int(keyframes[-1][1])}%")

        elif "keyframes" in glyph_data and glyph_data["keyframes"]:
            keyframes = glyph_data["keyframes"]
            parts.append(f"Fade: {int(keyframes[0][1])}% -> {int(keyframes[-1][1])}%")

        elif "brightness" in glyph_data:
            parts.append(f"{glyph_data['brightness']}%")

        if "segments" in glyph_data:
            total_segments = device.get_track_segment_count(glyph_data["track"]) or 0

            if total_segments > 0:
                parts.append(f"{len(glyph_data['segments'])}/{total_segments} segs")

            else:
                parts.append(f"{len(glyph_data['segments'])} segs")

        return "  •  ".join(parts)

    def schedule_status_bar_update(self, *arguments: object) -> None:
        if not self.status_update_timer.isActive():
            self.status_update_timer.start()

    def update_status_bar(self, *arguments: object) -> None:
        composition = self.content_widget.composition

        if not composition:
            self.top_status_label.setText(Constants.STATUS_BAR_DEFAULT)
            return

        device         = Constants.DEVICES[composition.model]
        selected_items = self.content_widget.glyph_controller.get_selected_glyph_items()
        hovered_item   = self.content_widget.glyph_controller.hovered_item

        if self.content_widget.glyph_drag_controller.is_dragging:
            detail_text = "Moving"

        elif selected_items:
            if len(selected_items) == 1 and selected_items[0].data is not None:
                detail_text = self.describe_glyph_brief(selected_items[0].data, device)

            else:
                min_start     = min(item.start_ms for item in selected_items)
                max_end       = max(item.start_ms + item.duration_ms for item in selected_items)
                span_ms       = max_end - min_start
                track_order   = self.content_widget.track_names
                unique_tracks = sorted(
                    {item.track for item in selected_items},
                    key = lambda name: track_order.index(name) if name in track_order else 999
                )
                tracks_label  = ", ".join(unique_tracks) if len(unique_tracks) <= 4 else f"{len(unique_tracks)} tracks"
                detail_text   = f"{len(selected_items)} selected  •  {min_start} - {max_end} ms (Span {span_ms} ms)  •  Tracks: {tracks_label}"

        elif self.playback_manager.is_playing or self.playback_manager.is_scrubbing:
            detail_text = "Playing"

        elif hovered_item is not None and hovered_item.data is not None:
            detail_text = f"Hover  •  {self.describe_glyph_brief(hovered_item.data, device)}"

        else:
            glyph_count = len(composition.glyphs)
            bpm_value   = int(round(composition.bpm or 120))
            total_text  = self.format_status_time_ms(self.playback_manager.duration_ms)
            detail_text = f"{device.short_name}  •  {bpm_value} BPM  •  {glyph_count} glyph{'s' if glyph_count != 1 else ''}  •  {total_text}"

        primary_text = f"Cassette  •  {detail_text}"
        syncer       = RealTimeVisualizer.rt_visualizer

        if syncer.client_socket is not None:
            mode_label   = "USB" if syncer.connection_mode == "cable" else "Wi-Fi"
            primary_text = f"{primary_text}  •  Phone: {mode_label}"

        if self.top_status_label.text() != primary_text:
            self.top_status_label.setText(primary_text)

    # Misc

    def export_ringtone(self) -> None:
        Windows.ExportDialogWindow(self.content_widget.composition).exec()

    def on_elements_changed(self) -> None:
        has_glyphs = bool(self.content_widget.glyph_controller and self.content_widget.glyph_controller.glyph_items)
        self.export_button.setEnabled(has_glyphs)

    def open_device_status_window(self) -> None:
        Windows.DeviceStatusWindow(parent = self).exec()