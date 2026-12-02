from __future__ import annotations

import os
import json
import time
import shutil
import random
import difflib
import mimetypes
import webbrowser

from loguru import logger

from PyQt6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPixmap,
    QPaintEvent,
    QDropEvent,
    QHideEvent,
    QShowEvent,
    QEnterEvent,
    QFocusEvent,
    QMouseEvent,
    QResizeEvent,
    QDragMoveEvent,
    QDragEnterEvent,
    QDragLeaveEvent
)

from PyQt6.QtCore import (
    Qt,
    QSize,
    QRect,
    QEvent,
    QTimer,
    QObject,
    pyqtSignal
)

from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QWidget,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QApplication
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

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine,
    WindowAnimator
)

from System.Interface.Widgets.ScrollArea import ElasticScrollArea
from System.Interface.Windows.Helpers    import DropFeedbackMixin

from System.Services import (
    Player,
    Encoder,
    ProjectSaver,
    RealTimeVisualizer
)

# Search Calculation

def normalize_text(text: str) -> str:
    return " ".join(text.casefold().split())

def get_search_score(
        search_query:       str,
        project_identifier: str,
        title:              str,
        artist:             str,
        model:              str
    ) -> float:

    normalized_query = normalize_text(search_query)

    if not normalized_query:
        return 1.0

    normalized_title      = normalize_text(title)
    normalized_artist     = normalize_text(artist)
    normalized_model      = normalize_text(model)
    normalized_identifier = normalize_text(project_identifier)

    tokens = normalized_query.split()

    if normalized_query in normalized_title:
        return 1.0 + (len(normalized_query) / max(len(normalized_title), 1))

    all_fields = f"{normalized_title} {normalized_artist} {normalized_model} {normalized_identifier}"

    if all(token in all_fields for token in tokens):
        title_hits = sum(1 for token in tokens if token in normalized_title)

        return 0.8 + (0.2 * title_hits / len(tokens))

    title_ratio = difflib.SequenceMatcher(None, normalized_query, normalized_title).ratio()

    if title_ratio > 0.6:
        return title_ratio

    other_fields = f"{normalized_artist} {normalized_identifier} {normalized_model}"

    if normalized_query in other_fields:
        return 0.5

    return 0.0

# Project Discovery

def get_projects_info(songs_folder: str) -> dict[str, dict[str, object]]:
    projects: dict[str, dict[str, object]] = {}

    os.makedirs(songs_folder, exist_ok = True)

    for project_name in os.listdir(songs_folder):
        if not project_name.isdigit():
            continue

        project_path = os.path.join(songs_folder, project_name)

        if not os.path.isdir(project_path):
            continue

        audio_path: str | None = None
        json_path:  str | None = None

        for file_name in os.listdir(project_path):
            lower_name = file_name.casefold()

            if lower_name.endswith((".mp3", ".wav", ".ogg", ".flac")):
                audio_path = os.path.join(project_path, file_name)

                continue

            if lower_name.endswith(".json"):
                json_path = os.path.join(project_path, file_name)

        if not audio_path or not json_path:
            logger.warning(f"Project '{project_name}' is missing audio or JSON file. Removing.")
            shutil.rmtree(project_path, ignore_errors = True)

            continue

        try:
            with open(json_path, "r", encoding = "utf-8") as file_handle:
                save_data = json.load(file_handle)

        except Exception:
            continue

        try:
            audio_data = save_data["audio"]
            model_code = save_data["model"]
            model_info = Constants.DEVICES[model_code]

            title  = audio_data["title"]
            artist = audio_data["artist"]

        except Exception:
            continue

        projects[project_name] = {
            "audio_path": audio_path,
            "save":       save_data,
            "title":      title,
            "artist":     artist,
            "model":      model_info.short_name,
            "progress":   save_data.get("progress", 0.0)
        }

    return projects

# Project Deletion Transition

class ProjectDeletionGlitchOverlay(QWidget):
    finished = pyqtSignal()

    duration_ms     = 175
    pulse_times_ms  = (0, 60)
    pulse_window_ms = 28

    def __init__(self, snapshot: QPixmap, parent: QWidget) -> None:
        super().__init__(parent)

        self.snapshot   = QPixmap(snapshot)
        self.started_at = 0.0

        self.timer = QTimer(self)
        self.timer.setInterval(5)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.advance_frame)

    def start(self) -> None:
        self.started_at = time.monotonic()
        parent_widget   = self.parentWidget()

        if parent_widget is None:
            raise RuntimeError("Project deletion overlay requires a parent widget")

        self.setGeometry(parent_widget.rect())
        self.show()
        self.raise_()
        self.timer.start()
        self.update()

    def advance_frame(self) -> None:
        elapsed_ms = (time.monotonic() - self.started_at) * 1000.0

        if elapsed_ms >= self.duration_ms:
            self.timer.stop()
            self.finished.emit()
            return

        if any(
            pulse_time <= elapsed_ms < pulse_time + self.pulse_window_ms
            for pulse_time in self.pulse_times_ms
        ):
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        if self.snapshot.isNull():
            return

        elapsed_ms  = (time.monotonic() - self.started_at) * 1000.0
        pulse_index = next(
            (
                index
                for index, pulse_time in enumerate(self.pulse_times_ms)
                if pulse_time <= elapsed_ms < pulse_time + self.pulse_window_ms
            ),
            None
        )
        width  = min(self.width(), self.snapshot.width())
        height = min(self.height(), self.snapshot.height())

        painter = QPainter(self)
        painter.setClipRect(_event.rect())
        painter.drawPixmap(0, 0, self.snapshot)

        if pulse_index is None:
            painter.end()

            return

        band_count = 16 + pulse_index * 10
        max_shift  = max(1, int(width * (0.035 + pulse_index * 0.025)))

        for _ in range(band_count):
            band_y      = random.randrange(max(1, height))
            band_height = random.randint(2, max(3, height // 24))
            band_height = min(band_height, height - band_y)
            offset_x    = random.randint(-max_shift, max_shift)
            band_rect   = QRect(offset_x, band_y, width, band_height)
            source_rect = QRect(0, band_y, width, band_height)

            painter.drawPixmap(band_rect, self.snapshot, source_rect)
            painter.fillRect(
                band_rect,
                QColor(
                    random.choice((0, 255, 255)),
                    random.choice((0, 32, 255)),
                    random.choice((0, 255)),
                    random.randint(24, 112)
                )
            )

        for _ in range(120 + pulse_index * 50):
            noise_x     = random.randrange(max(1, width))
            noise_y     = random.randrange(max(1, height))
            noise_size  = random.randint(1, 4)
            noise_color = random.choice((
                QColor(255, 255, 255, 120),
                QColor(255, 0, 180, 130),
                QColor(0, 240, 255, 130),
                QColor(0, 0, 0, 150)
            ))
            painter.fillRect(
                noise_x,
                noise_y,
                noise_size,
                noise_size,
                noise_color
            )

# Track Item Widget

class TrackItemWidget(Lifecycle.LoomAnimationMixin, QWidget):
    edit_clicked               = pyqtSignal(str)
    audio_clicked              = pyqtSignal(str)
    project_deleted            = pyqtSignal()
    project_deletion_requested = pyqtSignal(object)

    def __init__(
            self,
            project_identifier: str,
            title:              str,
            artist:             str,
            subtitle:           str,
            main_menu:          QWidget | None = None
        ) -> None:

        super().__init__(main_menu)

        self.project_identifier = project_identifier
        self.main_menu          = main_menu
        self.action_buttons     = []
        self.is_deleting        = False
        self.original_title     = title
        self.original_subtitle  = f"{artist}  {subtitle}"

        self.setFixedHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.background_frame = QFrame(self)
        self.background_frame.setStyleSheet(Styles.Controls.TrackCard)
        self.background_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(0)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self.background_frame)

        content_layout = QVBoxLayout(self.background_frame)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(4)

        top_layout  = QHBoxLayout()
        info_layout = QVBoxLayout()
        info_layout.setSpacing(4)

        self.title_label = QLabel(title)
        self.title_label.setFont(Utils.NType(11.5))
        self.title_label.setStyleSheet(Styles.Other.Font)
        self.title_label.setMinimumWidth(0)

        self.artist_label = QLabel(self.original_subtitle)
        self.artist_label.setFont(Utils.NType(9))
        self.artist_label.setStyleSheet(Styles.Other.SecondFont)
        self.artist_label.setMinimumWidth(0)

        info_layout.addWidget(self.title_label)
        info_layout.addWidget(self.artist_label)
        info_layout.addStretch()

        top_layout.addLayout(info_layout)
        top_layout.addStretch()

        bottom_layout = QHBoxLayout()
        bottom_layout.setContentsMargins(0, 16, 0, 0)

        icons_layout = QHBoxLayout()
        icons_layout.setSpacing(4)

        icons_data = [
            ("Save.png",     self.on_export_clicked),
            ("Edit.png",     self.on_edit_clicked),
            ("Settings.png", self.on_audio_clicked),
            ("Delete.png",   self.on_delete_clicked)
        ]

        for icon_name, slot_handler in icons_data:
            button = Widgets.IconButtonSmall(
                QIcon(f"System/Assets/Icons/ProjectMenu/{icon_name}")
            )
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(slot_handler)
            icons_layout.addWidget(button)
            self.action_buttons.append(button)

        bottom_layout.addLayout(icons_layout)
        bottom_layout.addStretch()

        content_layout.addLayout(top_layout)
        content_layout.addLayout(bottom_layout)

        self.setup_card_animations()

    # Setup

    def setup_card_animations(self) -> None:
        self.button_hover_scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "card_button_hover_scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_button_hover_scale_changed
        )

    # Size Hints

    def sizeHint(self) -> QSize:
        return QSize(0, 120)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 120)

    # Events

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)

        if self.is_deleting:
            return

        self.button_hover_scale_handle.set_target(
            value           = 0.975,
            duration_ms     = 140,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)

        if self.is_deleting:
            return

        self.button_hover_scale_handle.set_target(
            value           = 1.0,
            duration_ms     = 160,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def hideEvent(self, event: QHideEvent) -> None:
        self.button_hover_scale_handle.stop_targeting()
        self.button_hover_scale_handle.set_base(1.0)
        self.on_button_hover_scale_changed(1.0)
        super().hideEvent(event)

    # Animation Callbacks

    def on_button_hover_scale_changed(self, value: float) -> None:
        scale_value = float(value)

        for button in self.action_buttons:
            button.set_external_scale(scale_value)

    # Information Update

    def update_information(
            self,
            title:    str,
            artist:   str,
            subtitle: str
        ) -> None:

        self.original_title    = title
        self.original_subtitle = f"{artist}  {subtitle}"

        self.title_label.setText(self.original_title)
        self.artist_label.setText(self.original_subtitle)

    # Action Handlers

    def on_edit_clicked(self) -> None:
        self.edit_clicked.emit(self.project_identifier)

    def on_audio_clicked(self) -> None:
        self.audio_clicked.emit(self.project_identifier)

    def on_delete_clicked(self) -> None:
        if self.is_deleting:
            return

        dialog = Windows.DialogWindow("Remove?")

        if not dialog.exec():
            return

        self.is_deleting = True
        self.setEnabled(False)

        self.project_deletion_requested.emit(self)

    def finalize_deletion(self) -> str | None:
        project_path = Utils.get_user_path(
            str(self.project_identifier),
            "Cassette/Songs"
        )

        try:
            if os.path.exists(project_path):
                shutil.rmtree(project_path)

        except OSError as exception:
            logger.exception(f"Failed to remove project {self.project_identifier}")

            return str(exception)

        self.project_deleted.emit()

        return None

    def on_export_clicked(self) -> None:
        composition = ProjectSaver.MinimalComposition(self.project_identifier)
        Windows.ExportDialogWindow(composition).exec()

# Main Menu Widget

class MainMenu(DropFeedbackMixin, QWidget):
    composition_created = pyqtSignal(object)
    edit_requested      = pyqtSignal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.projects_info:           dict[str, dict[str, object]]         = {}
        self.track_widgets:           dict[str, TrackItemWidget]           = {}
        self.search_box:              Widgets.SearchTextbox | None         = None
        self.version_button:          Widgets.OptionButton | None          = None
        self.cached_update_info:      dict[str, object] | None             = None
        self.deletion_glitch_overlay: ProjectDeletionGlitchOverlay | None  = None
        self.current_column_count:    int                                  = 2
        self.project_deletion_times:  list[float]                          = []

        self.minimum_column_width_px: int                                  = 340
        self.grid_spacing_px:         int                                  = 12

        self.init_drop_feedback()
        self.window_animator = WindowAnimator.WindowAnimator.get()

        self.container = QFrame(self)
        self.container.setStyleSheet(Styles.Controls.TitleCard)

        self.setAcceptDrops(True)
        self.setup_ui()

        RealTimeVisualizer.rt_visualizer.start_scanning_loop()

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(self.container)

    # UI Setup

    def setup_ui(self) -> None:
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(12, 12, 12, 12)
        container_layout.setSpacing(12)

        title_container = QFrame()
        title_container.setStyleSheet(Styles.Controls.ContainerCard)

        title_layout = QVBoxLayout(title_container)
        title_layout.setContentsMargins(20, 16, 20, 16)

        self.title_label = Widgets.TitleLabel(Utils.get_some_title())
        self.title_label.setFont(Utils.NType(19))
        self.title_label.setContentsMargins(0, 0, 0, 0)
        self.title_label.setStyleSheet("background-color: transparent; color: #ffffff;")
        self.title_label.set_animation_alignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        title_layout.addWidget(self.title_label)
        container_layout.addWidget(title_container)

        button_container = QFrame()
        button_container.setStyleSheet(Styles.Controls.ContainerCard)

        button_layout = QVBoxLayout(button_container)
        button_layout.setContentsMargins(4, 4, 4, 4)
        button_layout.setSpacing(8)

        button_panel = self.create_button_panel()
        button_layout.addWidget(button_panel)

        self.search_box = Widgets.SearchTextbox()
        self.search_box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.search_box.installEventFilter(self)
        self.search_box.safeTextChanged.connect(self.apply_search_filter)

        button_layout.addWidget(self.search_box)
        container_layout.addWidget(button_container)

        self.scroll_area = ElasticScrollArea(self, Styles.Colors.Background)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.tracks_grid_widget = QWidget()
        self.tracks_grid_layout = QGridLayout(self.tracks_grid_widget)
        self.tracks_grid_layout.setSpacing(self.grid_spacing_px)
        self.tracks_grid_layout.setContentsMargins(0, 0, 0, 0)

        self.apply_column_stretches(self.current_column_count)

        self.tracks_grid_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Maximum
        )

        self.scroll_area.add_widget(self.tracks_grid_widget)
        container_layout.addWidget(self.scroll_area)

    def create_button_panel(self) -> QWidget:
        panel        = QWidget()
        panel_layout = QHBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(8)

        version_path = Utils.get_resource_path("version")
        version_text = "0.0.0"

        try:
            with open(version_path, "r", encoding = "utf-8") as file_handle:
                version_text = file_handle.read().strip()

        except OSError:
            pass

        buttons_configuration = [
            ("New composition",   True,  self.on_new_composition),
            ("Glyphtone Trimmer", False, self.on_glyphtone_editor),
            ("Import",            False, self.on_import),
            ("Go to glyphtones",  False, self.on_glyphtones),
            ("Settings",          False, self.on_settings),
            (version_text,        False, self.on_about)
        ]

        for text_label, is_accented, callback_handler in buttons_configuration:
            option_button = Widgets.OptionButton(
                text_label,
                is_accented,
                callback_handler
            )
            
            option_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

            if callback_handler == self.on_about:
                self.version_button = option_button

            panel_layout.addWidget(option_button)

        panel.setStyleSheet(Styles.Other.Transparent)

        return panel

    # Update State

    def set_available_update(self, release_information: dict[str, object]) -> None:
        self.cached_update_info = release_information

        if self.version_button is not None:
            self.version_button.setText("Update available")

    # Grid Dimension Management

    def calculate_optimal_column_count(self) -> int:
        viewport_width = self.scroll_area.viewport().width()

        if viewport_width <= 0:
            viewport_width = self.width() - 24

        calculated_columns = viewport_width // self.minimum_column_width_px

        return max(2, min(5, calculated_columns))

    def apply_column_stretches(self, column_count: int) -> None:
        for column_index in range(10):
            self.tracks_grid_layout.setColumnStretch(column_index, 0)

        for column_index in range(column_count):
            self.tracks_grid_layout.setColumnStretch(column_index, 1)

    # Search & Grid Layout

    def get_visible_projects(self, search_text: str) -> list[tuple[str, dict[str, object]]]:
        projects = list(self.projects_info.items())

        if not search_text:
            return sorted(projects, key = lambda item: int(item[0]))

        ranked_projects = []

        for project_identifier, project_data in projects:
            score = get_search_score(
                search_text,
                project_identifier,
                str(project_data["title"]),
                str(project_data["artist"]),
                str(project_data["model"])
            )

            if score <= 0.0:
                continue

            ranked_projects.append((score, project_identifier, project_data))

        ranked_projects.sort(key = lambda item: (-item[0], int(item[1])))

        return [
            (project_identifier, project_data)
            for score, project_identifier, project_data in ranked_projects
        ]

    def refresh_tracks(self) -> None:
        songs_directory    = Utils.get_user_path("", "Cassette/Songs")
        self.projects_info = get_projects_info(songs_directory)

        for existing_identifier in list(self.track_widgets.keys()):
            if existing_identifier in self.projects_info:
                continue

            widget = self.track_widgets.pop(existing_identifier)
            widget.deleteLater()

        for project_identifier, project_data in self.projects_info.items():
            title_text    = str(project_data["title"])
            artist_text   = str(project_data["artist"])
            subtitle_text = f"- {project_data['model'] or ''} - {project_data.get('progress', 0.0)}%"

            if project_identifier in self.track_widgets:
                self.track_widgets[project_identifier].update_information(
                    title_text,
                    artist_text,
                    subtitle_text
                )

                continue

            track_item = TrackItemWidget(
                project_identifier,
                title_text,
                artist_text,
                subtitle_text,
                self
            )

            track_item.edit_clicked.connect(self.on_edit_project)
            track_item.audio_clicked.connect(self.on_audio_settings)
            track_item.project_deleted.connect(self.on_project_deleted)
            track_item.project_deletion_requested.connect(self.begin_project_deletion)

            self.track_widgets[project_identifier] = track_item

        search_query = self.search_box.text() if self.search_box else ""
        self.apply_search_filter(search_query)

    def begin_project_deletion(self, track_item: TrackItemWidget) -> None:
        if self.deletion_glitch_overlay is not None:
            track_item.is_deleting = False
            track_item.setEnabled(True)

            return

        overlay = ProjectDeletionGlitchOverlay(self.grab(), self)
        self.deletion_glitch_overlay = overlay
        overlay.finished.connect(
            lambda: self.finish_project_deletion(track_item, overlay)
        )
        Player.ui_player.play_sound("Alerts/CompositionDelete")
        overlay.start()

    def finish_project_deletion(
            self,
            track_item: TrackItemWidget,
            overlay:    ProjectDeletionGlitchOverlay
        ) -> None:

        deletion_error = track_item.finalize_deletion()
        self.refresh_tracks()

        self.deletion_glitch_overlay = None
        overlay.hide()
        overlay.deleteLater()

        if deletion_error is not None:
            track_item.is_deleting = False
            track_item.setEnabled(True)
            Windows.ErrorWindow("Project deletion failed", deletion_error).exec()

    def on_project_deleted(self) -> None:
        current_time                = time.monotonic()
        self.project_deletion_times = [
            deletion_time
            for deletion_time in self.project_deletion_times
            if current_time - deletion_time <= 30.0
        ]
        self.project_deletion_times.append(current_time)

        if len(self.project_deletion_times) < 5 or not self.search_box:
            return

        self.search_box.setPlaceholderText("Creative crisis, I guess.")
        self.search_box.random_quote_enabled = False

    def apply_search_filter(self, search_text: str) -> None:
        for index in reversed(range(self.tracks_grid_layout.count())):
            layout_item = self.tracks_grid_layout.takeAt(index)
            grid_widget = layout_item.widget()

            if not grid_widget:
                continue

            grid_widget.hide()

        visible_projects = self.get_visible_projects(search_text)

        self.current_column_count = self.calculate_optimal_column_count()
        self.apply_column_stretches(self.current_column_count)

        for index, (project_identifier, _) in enumerate(visible_projects):
            row_index    = index // self.current_column_count
            column_index = index % self.current_column_count

            matched_widget = self.track_widgets.get(project_identifier)

            if not matched_widget:
                continue

            self.tracks_grid_layout.addWidget(matched_widget, row_index, column_index)
            matched_widget.show()

        self.scroll_area.raw_scroll_position = 0.0
        self.scroll_area.velocity_speed      = 0.0
        self.scroll_area.apply_content_position()
        self.scroll_area.update_canvas_geometry()

    def reset_search(self) -> None:
        if not self.search_box:
            return

        self.search_box.clear()

    # Focus Management

    def refocus_search_box(self) -> None:
        if not self.isVisible():
            return

        if not self.search_box:
            return

        if not self.search_box.isVisible():
            return

        active_modal_widget = QApplication.activeModalWidget()

        if active_modal_widget is not None:
            return

        active_window = QApplication.activeWindow()

        if active_window is not None and active_window is not self.window():
            return

        if not self.search_box.hasFocus():
            self.search_box.setFocus()

    # Events & Filtering

    def eventFilter(
            self,
            watched_object: QObject,
            event:          QEvent
        ) -> bool:

        if watched_object is not self.search_box:
            return super().eventFilter(watched_object, event)

        if event.type() == QEvent.Type.FocusIn and not self.isVisible():
            self.search_box.clearFocus()

            return True

        if event.type() == QEvent.Type.FocusOut:
            if not self.isVisible():
                return super().eventFilter(watched_object, event)

            focus_event = event

            if isinstance(focus_event, QFocusEvent):
                should_ignore_reason = focus_event.reason() in (
                    Qt.FocusReason.ActiveWindowFocusReason,
                    Qt.FocusReason.PopupFocusReason
                )

                if not should_ignore_reason and self.window().isActiveWindow():
                    QTimer.singleShot(0, self.refocus_search_box)

        return super().eventFilter(watched_object, event)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)

        if not self.search_box:
            return

        self.search_box.clearFocus()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)

        if not self.isVisible():
            return

        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refocus_search_box()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        super().mousePressEvent(event)

        if not self.isVisible():
            return

        self.refocus_search_box()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)

        new_column_count = self.calculate_optimal_column_count()

        if new_column_count == self.current_column_count:
            return

        search_query = self.search_box.text() if self.search_box else ""
        self.apply_search_filter(search_query)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.reset_search()
        self.refresh_tracks()
        self.refocus_search_box()

    # Drag & Drop Events

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.begin_drag_feedback(drop_speed = 1.1)
        self.window_animator.scale_handle.set_target(0.97, 200)

        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.end_drag_feedback(drop_speed = 0.9, play_drop = True)
        self.window_animator.scale_handle.set_target(1.0, 200)

        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self.stop_drag_loop_sound()
        self.window_animator.scale_handle.set_target(1.0, 160)

        file_to_process  = None
        audio_extensions = (".wav", ".mp3", ".ogg", ".flac", ".opus", ".mp4", ".mkv", ".mov", ".avi", ".webm")

        for url in event.mimeData().urls():
            candidate_path = url.toLocalFile()
            mime_type      = mimetypes.guess_type(candidate_path)[0] or ""

            if (
                mime_type.startswith("audio") or
                mime_type.startswith("video") or
                mime_type == "application/ogg" or
                candidate_path.lower().endswith(audio_extensions)
            ):
                file_to_process = candidate_path

                break

        if not file_to_process:
            Player.ui_player.play_sound("Alerts/Errors/MegaCritical")
            error_title = random.choice(
                [
                    "Uhhm, no.",
                    "Huh?",
                    "How do I read that?",
                    "That's not music.",
                    "I only eat audio and video files.",
                    "Nice try, but no.",
                    "Wrong tape.",
                    "Maybe try a .wav?"
                ]
            )
            self.title_label.setText(error_title)
            self.title_label.update_glitch_source_text(error_title)
            self.title_label.start_glitch(600)
            self.title_label.pulse_scale(1.08, 220)

            super().dropEvent(event)

            return

        Player.ui_player.play_sound(
            "Controls/DragDrop/Drop",
            speed       = 0.9,
            setting_key = "drag_drop_sounds"
        )

        is_shift = bool((event.modifiers() | QApplication.keyboardModifiers()) & Qt.KeyboardModifier.ShiftModifier)

        if Encoder.is_glyph_ogg(file_to_process):
            if is_shift:
                self.process_imported_glyph_ogg(file_to_process)

            else:
                self.open_import_with_glyph_ogg(file_to_process)

        else:
            self.process_new_composition(file_to_process)

        event.acceptProposedAction()

        super().dropEvent(event)

    # Actions & Dialogs

    def process_new_composition(self, file_path: str) -> None:
        Player.player.emergency_stop(600)

        audio_dialog = Windows.AudioSetupDialog(file_path)

        if not audio_dialog.exec():
            return

        composition = ProjectSaver.Composition(
            file_path,
            audio_dialog.saved_settings
        )

        self.composition_created.emit(composition)

    def process_imported_glyph_ogg(self, file_path: str) -> None:
        if not Windows.ImportWindow.confirm_import_rules(self):
            return

        Player.player.emergency_stop(600)

        try:
            model, glyphs = Encoder.ogg_to_glyphs(file_path)
            duration_ms   = int(round(Encoder.get_audio_duration(file_path) * 1000.0))

        except Encoder.ZeroGlyphsError:
            Windows.ErrorWindow("No glyphs?", "The OGG file doesn't contain any valid glyphs.").exec()

            return

        except Encoder.LabelsNoModelError:
            Windows.ErrorWindow("Woops.", "Unable to determine the model from the OGG file.").exec()

            return

        except Encoder.UnknownFileFormatError:
            Windows.ErrorWindow("Woops.", "Invalid or corrupted glyph OGG file.").exec()

            return

        settings = {
            "model": model,
            "audio": {
                "bpm":           120,
                "beats":         [],
                "start_ms":      0,
                "end_ms":        duration_ms,
                "fade_in":       0,
                "fade_out":      0,
                "fade_in_type":  "fade",
                "fade_out_type": "fade"
            },
            "glyphs": glyphs
        }

        composition = ProjectSaver.Composition(file_path, settings)

        self.composition_created.emit(composition)

    def open_import_with_glyph_ogg(self, file_path: str) -> None:
        if not Windows.ImportWindow.confirm_import_rules(self):
            return

        Player.player.emergency_stop(600)

        import_window = Windows.ImportWindow(audio_path = file_path)

        if not import_window.exec():
            return

        composition = ProjectSaver.Composition(
            import_window.audio_path,
            import_window.saved_settings
        )

        self.composition_created.emit(composition)

    def on_import(self) -> None:
        if not Windows.ImportWindow.confirm_import_rules(self):
            return

        Player.player.emergency_stop(600)

        import_window = Windows.ImportWindow()

        if not import_window.exec():
            return

        composition = ProjectSaver.Composition(
            import_window.audio_path,
            import_window.saved_settings
        )

        self.composition_created.emit(composition)

    def on_edit_project(self, project_identifier: str) -> None:
        Player.player.emergency_stop(600)

        self.setEnabled(False)
        self.edit_requested.emit(project_identifier)

    def on_audio_settings(self, project_identifier: str) -> None:
        Player.player.emergency_stop(600)

        try:
            composition  = ProjectSaver.Composition(identifier = int(project_identifier))
            audio_window = Windows.ExistingAudioSetupDialog(composition)

            if not audio_window.exec():
                return

            self.refresh_tracks()

        except Exception as exception:
            Windows.ErrorWindow("Audio edit failed", str(exception)).exec()

    def on_glyphtone_editor(self) -> None:
        file_path = self.ask_for_file()

        if not file_path:
            return

        Player.player.emergency_stop(600)
        Windows.GlyphtoneEditor(file_path).exec()

    def on_settings(self) -> None:
        settings_dialog = Windows.SettingsWindow()
        settings_dialog.initialize_settings(Constants.SettingsDict())
        settings_dialog.exec()

    def on_about(self) -> None:
        modifiers = QApplication.keyboardModifiers()

        has_shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        has_alt   = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        has_ctrl  = bool(modifiers & Qt.KeyboardModifier.ControlModifier)

        if has_shift and has_ctrl:
            Windows.WalterWindow().exec()

            return

        elif has_shift:
            Windows.ByteBeatWindow().exec()

            return

        elif has_alt:
            Windows.AboutWindow(more_information = True).exec()

            return

        Windows.AboutWindow(cached_update_information = self.cached_update_info).exec()

    def on_glyphtones(self) -> None:
        webbrowser.open("https://glyphtones.firu.dev/")

    def ask_for_file(self) -> str | None:
        file_dialog = QFileDialog(
            self,
            "Open Audio File",
            "",
            "Audio Files (*.wav *.mp3 *.ogg *.flac *.opus *.mp4 *.mkv *.mov);;All Files (*)"
        )

        file_dialog.setOptions(QFileDialog.Option.ReadOnly)

        if file_dialog.exec() != QFileDialog.DialogCode.Accepted:
            return None

        return file_dialog.selectedFiles()[0]

    def on_new_composition(self) -> None:
        file_path = self.ask_for_file()

        if not file_path:
            return

        QApplication.processEvents()
        self.process_new_composition(file_path)