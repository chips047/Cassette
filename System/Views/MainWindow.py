from __future__ import annotations

# hi vro (1)

import os
import random

from loguru    import logger
from functools import partial
from datetime  import datetime

from PyQt6.QtCore import (
    Qt,
    QPoint,
    QTimer,
    pyqtSlot,
    QEasingCurve,
    QPropertyAnimation
)

from PyQt6.QtGui import (
    QPixmap,
    QPainter,
    QShortcut,
    QMoveEvent,
    QCloseEvent,
    QResizeEvent,
    QKeySequence
)

from PyQt6.QtWidgets import (
    QWidget,
    QMainWindow,
    QApplication,
    QStackedWidget,
    QGraphicsOpacityEffect
)

from System.Common import (
    Utils,
    Styles,
    Constants
)

from System.Interface import (
    Widgets,
    Windows
)

from System.Services import (
    Player,
    ProjectSaver,
    RealTimeVisualizer
)

from System.Interface.Animation import (
    LoomEngine,
    WindowAnimator
)

from System.Views.Editor import (
    PortalGunOverlay,
    AuditContainerWidget
)

from System.Interface.ADHDMode      import ADHDModeManager
from System.Interface.WindowEffects import WindowEffectManager

from System.Views.ProjectWindow import MainMenu
from System.Views.Compositor    import CompositorWidget

class TransitionPage(QWidget):
    def __init__(self, content_widget: QWidget) -> None:
        super().__init__()

        self.content_widget = content_widget
        self.content_widget.setParent(self)
        self.content_widget.setGeometry(self.rect())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.content_widget.setGeometry(self.rect())

class ApplicationWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()

        self.effect_manager       = WindowEffectManager(self)
        self.adhd_mode_manager    = ADHDModeManager(self)
        self.is_closing           = False
        self.is_shutdown_complete = False

        self.setWindowTitle("Cassette")
        self.resize(1000, 640)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        WindowAnimator.animator.attach(self)

        self.main_menu_widget       = MainMenu(self)
        self.compositor_widget      = CompositorWidget(self)
        self.audit_container_widget = None
        self.transition_pages       = {}

        for widget, opacity in (
            (self.main_menu_widget, 1.0),
            (self.compositor_widget, 0.0)
        ):
            opacity_effect = QGraphicsOpacityEffect(widget)
            opacity_effect.setOpacity(opacity)
            opacity_effect.setEnabled(opacity < 0.999)
            widget.setGraphicsEffect(opacity_effect)

            page = TransitionPage(widget)
            self.transition_pages[widget] = page

            self.stack.addWidget(page)

        self.main_menu_widget.edit_requested.connect(self.on_edit_requested)
        self.main_menu_widget.composition_created.connect(self.show_compositor_view)
        self.compositor_widget.back_to_main_menu_requested.connect(self.show_main_menu_view)
        self.compositor_widget.loading_finished.connect(self.show_compositor_view_after_transition)

        self.stack.setCurrentWidget(self.transition_pages[self.main_menu_widget])
        self.setStyleSheet(f"background-color: {Styles.Colors.Background};")

        self.intro_overlay = Widgets.StartupFadeOverlay(self)
        self.intro_overlay.finished.connect(self.handle_intro_finished)

        self.setup_animations()
        self.setup_screenshot_shortcut()

        self.cursor_overlay = Widgets.AnimatedCursorOverlay(self)

    # Window Events

    def moveEvent(self, event: QMoveEvent) -> None:
        super().moveEvent(event)

        self.effect_manager.process_window_move(
            event.pos().x(),
            event.pos().y()
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        self.effect_manager.process_window_resize(
            event.size().width(),
            event.size().height()
        )

        for index in range(self.stack.count()):
            page = self.stack.widget(index)
            page.resize(self.stack.size())

            if page.layout():
                page.layout().activate()

        if self.entry_move_animation.state() == QPropertyAnimation.State.Running:
            self.sync_entry_animation_geometry()

        if self.intro_overlay is None:
            return

        self.intro_overlay.resize(
            event.size().width(),
            event.size().height()
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        event.ignore()

        if self.is_closing:
            return

        if self.stack.currentWidget() == self.transition_pages[self.main_menu_widget]:
            return self.begin_shutdown()

        if not Constants.current_settings.get("quit_dialog"):
            return self.begin_shutdown()

        quit_window   = Windows.QuitWindow()
        quit_accepted = quit_window.exec()

        if not quit_accepted:
            return

        self.begin_shutdown()

    def close(self) -> None:
        close_event = QCloseEvent()
        self.closeEvent(close_event)

    # Screenshot Management

    def setup_screenshot_shortcut(self) -> None:
        self.screenshot_shortcut = QShortcut(QKeySequence("Ctrl+Shift+S"), self)
        self.screenshot_shortcut.activated.connect(self.capture_4k_screenshot)

    def capture_4k_screenshot(self) -> None:
        def wind():
            w = Windows.SettingsWindow()
            w.initialize_settings(Constants.SettingsDict())
            QTimer.singleShot(500, w.on_cancel)
            w.exec()

        for i in range(50):
            QTimer.singleShot(i * 2000, wind)

        return
        target_width  = 3840
        source_width  = self.width()
        source_height = self.height()

        if source_width <= 0 or source_height <= 0:
            logger.warning("Cannot capture screenshot, window has invalid size")
            return

        scale_factor  = target_width / float(source_width)
        target_height = round(source_height * scale_factor)

        pixmap = QPixmap(target_width, target_height)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.TextAntialiasing      |
            QPainter.RenderHint.SmoothPixmapTransform
        )

        painter.scale(scale_factor, scale_factor)
        self.render(painter)
        painter.end()

        screenshots_directory = os.path.join(os.getcwd(), "Screenshots")
        os.makedirs(screenshots_directory, exist_ok = True)

        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        file_path = os.path.join(screenshots_directory, f"Cassette_4K_{timestamp}.png")

        did_save_successfully = pixmap.save(file_path, "PNG")

        if did_save_successfully:
            logger.info(f"Saved 4K screenshot: {file_path} ({target_width}x{target_height}, scale {scale_factor:.2f}x)")
            Player.ui_player.play_sound("App/Eject")
        
        else:
            logger.error(f"Failed to save 4K screenshot to: {file_path}")

    # Data Updates

    def process_new_songs_data(self, information: str) -> None:
        with open("System/Assets/Songs.txt", "w", encoding = "utf-8") as file:
            file.write(information)

    def process_new_about_data(self, information: str) -> None:
        with open("System/Assets/About.txt", "w", encoding = "utf-8") as file:
            file.write(information)

    def process_available_update(self, release_information: dict[str, object]) -> None:
        version_tag = str(release_information.get("tag_name", "unknown"))
        current_version_file_path = Utils.get_resource_path("version")

        if not os.path.exists(current_version_file_path):
            return

        with open(current_version_file_path, "r", encoding = "utf-8") as version_file:
            current_version = version_file.read().strip()

        if not Utils.is_newer_version(version_tag, current_version):
            return

        self.main_menu_widget.set_available_update(release_information)

    def handle_resource_loaded(
            self,
            resource_identifier: str,
            data:                object
        ) -> None:

        if resource_identifier == "release" and isinstance(data, dict):
            self.process_available_update(data)

        elif resource_identifier == "songs":
            self.process_new_songs_data(str(data))

        elif resource_identifier == "about":
            self.process_new_about_data(str(data))

    # Animation Setup

    @staticmethod
    def create_fadeout_animation(target_effect: QGraphicsOpacityEffect) -> QPropertyAnimation:
        animation = QPropertyAnimation(target_effect, b"opacity")
        animation.setDuration(300)
        animation.setStartValue(1.0)
        animation.setEndValue(0.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        return animation

    def setup_animations(self) -> None:
        self.entry_move_animation = QPropertyAnimation(None, b"pos")
        self.entry_fade_animation = QPropertyAnimation(None, b"opacity")

        self.main_menu_fadeout  = self.create_fadeout_animation(self.main_menu_widget.graphicsEffect())
        self.compositor_fadeout = self.create_fadeout_animation(self.compositor_widget.graphicsEffect())

        self.entry_move_animation.setDuration(1000)
        self.entry_move_animation.setEasingCurve(QEasingCurve.Type.OutElastic)

        self.entry_fade_animation.setDuration(400)
        self.entry_fade_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.entry_fade_animation.finished.connect(self.handle_entry_fade_finished)

        self.compositor_fadeout.finished.connect(self.handle_compositor_fadeout_finished)

    # View Transitions

    def show_compositor_view(self, composition: ProjectSaver.Composition) -> None:
        self.compositor_widget.load_composition(composition)

    def on_edit_requested(self, project_identifier: str) -> None:
        opacity_effect = self.main_menu_widget.graphicsEffect()

        if isinstance(opacity_effect, QGraphicsOpacityEffect):
            opacity_effect.setEnabled(True)

        self.main_menu_fadeout.start()

        QTimer.singleShot(
            1000,
            partial(
                self.load_project_after_transition,
                project_identifier
            )
        )

    def load_project_after_transition(self, project_identifier: str) -> None:
        self.main_menu_widget.setVisible(False)

        try:
            logger.info(f"Loading project {project_identifier}...")
            composition = ProjectSaver.Composition(identifier = int(project_identifier))
            self.compositor_widget.load_composition(composition)

        except Exception as exception:
            logger.error(f"Failed to load project: {exception}")
            self.restore_main_menu_after_failed_load()

    def restore_main_menu_after_failed_load(self) -> None:
        self.main_menu_widget.setEnabled(True)
        self.animate_widget_entry(self.main_menu_widget)

        Player.ui_player.play_sound(f"Alerts/Errors/Critical{random.randint(1, 3)}")

    @pyqtSlot()
    def show_compositor_view_after_transition(self) -> None:
        self.main_menu_widget.setVisible(False)
        self.animate_widget_entry(self.compositor_widget)

        Player.ui_player.play_sound("App/Eject")

    def show_main_menu_view_after_transition(self) -> None:
        self.compositor_widget.setVisible(False)
        opacity_effect = self.compositor_widget.graphicsEffect()

        if isinstance(opacity_effect, QGraphicsOpacityEffect):
            opacity_effect.setEnabled(False)

        self.animate_widget_entry(self.main_menu_widget)

        Player.ui_player.play_sound("App/Eject")

    @pyqtSlot()
    def handle_compositor_fadeout_finished(self) -> None:
        self.show_main_menu_view_after_transition()

    @pyqtSlot()
    def show_main_menu_view(self) -> None:
        self.compositor_widget.content_widget.unload_composition()
        self.main_menu_widget.setEnabled(True)

        opacity_effect = self.compositor_widget.graphicsEffect()

        if isinstance(opacity_effect, QGraphicsOpacityEffect):
            opacity_effect.setEnabled(True)

        self.compositor_fadeout.start()

    def animate_widget_entry(self, widget: QWidget) -> None:
        page = self.transition_pages[widget]
        self.stack.setCurrentWidget(page)
        widget.setGeometry(page.rect())
        widget.setVisible(True)

        opacity_effect = widget.graphicsEffect()

        if isinstance(opacity_effect, QGraphicsOpacityEffect):
            opacity_effect.setOpacity(0.0)
            opacity_effect.setEnabled(True)
            opacity_effect.update()

        self.entry_move_animation.setTargetObject(widget)
        self.sync_entry_animation_geometry()

        self.entry_fade_animation.setTargetObject(opacity_effect)
        self.entry_fade_animation.setStartValue(0.0)
        self.entry_fade_animation.setEndValue(1.0)

        self.entry_move_animation.start()
        self.entry_fade_animation.start()

    @pyqtSlot()
    def handle_entry_fade_finished(self) -> None:
        opacity_effect = self.entry_fade_animation.targetObject()

        if isinstance(opacity_effect, QGraphicsOpacityEffect) and opacity_effect.opacity() >= 0.999:
            opacity_effect.setEnabled(False)

            if opacity_effect.parent() is self.compositor_widget:
                self.compositor_widget.update()
                self.compositor_widget.content_widget.viewport().update()

    def sync_entry_animation_geometry(self) -> None:
        widget = self.entry_move_animation.targetObject()

        if not isinstance(widget, QWidget) or widget.parentWidget() is None:
            return

        page_rectangle = widget.parentWidget().rect()
        self.entry_move_animation.setStartValue(
            QPoint(page_rectangle.x(), page_rectangle.y() + Constants.ENTRY_VERTICAL_OFFSET_PX)
        )
        self.entry_move_animation.setEndValue(page_rectangle.topLeft())

    # Easter Eggs

    @pyqtSlot()
    def handle_intro_finished(self) -> None:
        self.intro_overlay = None
        self.effect_manager.check_calendar_events()

        self.update_thread = Utils.UpdateChecker()
        self.update_thread.resource_loaded.connect(self.handle_resource_loaded)
        self.update_thread.fetch_all()

        if Windows.should_show_version_prank():
            QTimer.singleShot(600, self.display_version_prank_window)

        is_backrooms_seen = bool(Constants.current_settings.get("_backrooms_seen", False))

        if not is_backrooms_seen and random.random() < 0.008:
            Constants.current_settings.set_value("_backrooms_seen", True)
            QTimer.singleShot(1000, self.trigger_audit_collapse_ee)

        portal_gun_seen = bool(Constants.current_settings.get("_portal_gun_seen", False))

        if not portal_gun_seen and random.random() > 0.995:
            Constants.current_settings.set_value("_portal_gun_seen", True)
            QTimer.singleShot(1400, self.spawn_portal_gun_ee)

    def spawn_portal_gun_ee(self) -> None:
        if self.stack.currentWidget() != self.transition_pages[self.main_menu_widget]:
            return

        self.portal_gun_overlay = PortalGunOverlay(self)
        self.portal_gun_overlay.spawn_falling_gun()

    def trigger_audit_collapse_ee(self) -> None:
        animator = WindowAnimator.animator

        if animator is None:
            return

        Player.ui_player.play_sound(
            name                   = ".vault/Anomaly/Connection",
            enable_tone_randomizer = False
        )

        QTimer.singleShot(
            500, lambda: animator.start_corrupt_collapse(
                4500,
                on_finished = self.switch_to_audit_view
            )
        )

    def display_version_prank_window(self) -> None:
        prank_window = Windows.VersionPrankWindow(parent = self)
        prank_window.exec()

    def switch_to_audit_view(self) -> None:
        self.audit_container_widget = AuditContainerWidget(self)
        self.stack.addWidget(self.audit_container_widget)
        self.stack.setCurrentWidget(self.audit_container_widget)

        animator = WindowAnimator.animator

        if animator is not None:
            animator.finish_visual_transformation()

        self.audit_container_widget.setFocus()

    # Application Lifecycle

    def play_exit_effects(self) -> bool:
        Player.ui_player.play_sound("App/Close", setting_key = "shutdown_sound")

        content = self.compositor_widget.content_widget

        if not content.composition:
            return False

        content.glyph_visualizer.exit(False)

        return True

    def begin_shutdown(self) -> None:
        if self.is_closing:
            logger.warning("Shutdown already in progress, ignoring additional close request.")
            return

        self.is_closing = True
        self.hide()

        content_widget = self.compositor_widget.content_widget

        if content_widget.composition:
            content_widget.composition.update_progress()
            content_widget.composition.syncer.exit_app()
            logger.debug("Signaled Cassette Receiver to exit")

        has_audio_to_fade = Player.player.is_playing and content_widget.composition

        if has_audio_to_fade:
            self.shutdown_with_audio_fade()
        
        else:
            self.shutdown_without_audio_fade()

    def shutdown_with_audio_fade(self) -> None:
        logger.debug("Playing exit effects with audio slowdown")

        speed_percent = float(Constants.current_settings.get("animation_speed_percent", 100))
        multiplier    = speed_percent / 100.0
        player        = Player.player

        remaining_ms  = max(0.0, player.duration_ms - player.get_position())
        fade_duration = Constants.EXIT_FADE_BASE_MS     * multiplier
        effects_delay = Constants.EXIT_EFFECTS_DELAY_MS * multiplier
        quit_delay    = effects_delay * 2

        if quit_delay > remaining_ms:
            scale = remaining_ms / quit_delay if quit_delay else 0.0

            fade_duration *= scale
            effects_delay *= scale
            quit_delay    *= scale

        quit_delay = max(quit_delay, effects_delay + Constants.EXIT_CLOSE_SOUND_DURATION_MS)

        fade_duration = int(fade_duration)
        effects_delay = int(effects_delay)
        quit_delay    = int(quit_delay)

        Player.player.set_speed(0.0, fade_duration, use_engine_multiplier = False)

        self.exit_effects_timer = QTimer(self)
        self.exit_effects_timer.setSingleShot(True)
        self.exit_effects_timer.timeout.connect(self.play_exit_effects)
        self.exit_effects_timer.start(effects_delay)

        self.exit_quit_timer = QTimer(self)
        self.exit_quit_timer.setSingleShot(True)
        self.exit_quit_timer.timeout.connect(self.complete_shutdown)
        self.exit_quit_timer.start(quit_delay)

    def shutdown_without_audio_fade(self) -> None:
        speed_percent    = float(Constants.current_settings.get("animation_speed_percent", 100))
        multiplier       = speed_percent / 100.0
        has_exit_effects = self.play_exit_effects()

        duration = (
            int(Constants.NO_AUDIO_EXIT_DELAY_MS * multiplier)
            if has_exit_effects
            else Constants.NO_AUDIO_EXIT_DELAY_MS
        )

        QTimer.singleShot(duration, self.complete_shutdown)

    def complete_shutdown(self) -> None:
        if self.is_shutdown_complete:
            return

        self.is_shutdown_complete = True

        logger.debug("Completing shutdown process, cleaning up resources")

        content_widget = self.compositor_widget.content_widget

        if content_widget.glyph_visualizer is not None:
            content_widget.glyph_visualizer.really_close()
            content_widget.glyph_visualizer = None

        if content_widget.cache_debug_window is not None:
            content_widget.cache_debug_window.really_close()
            content_widget.cache_debug_window = None

        if content_widget.waveform_controller is not None:
            content_widget.waveform_controller.advance_generation_and_clear()
            content_widget.waveform_controller.thread_pool.waitForDone(300)

        if content_widget.composition is not None:
            content_widget.composition.cleanup()

        if self.update_thread is not None:
            try:
                self.update_thread.quit()
                self.update_thread.wait(200)

            except Exception:
                pass

        RealTimeVisualizer.rt_visualizer.cleanup()

        Player.player.full_shutdown()
        Player.ui_player.cleanup()

        if self.adhd_mode_manager is not None:
            self.adhd_mode_manager.cleanup()
            self.adhd_mode_manager = None

        LoomEngine.ui_engine.clear()

        application = QApplication.instance()

        if application:
            logger.debug("Exiting application. Bye.")
            application.quit()