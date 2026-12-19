from __future__ import annotations

import random

from loguru import logger

from PyQt6.QtCore import (
    Qt,
    QRect,
    QTimer,
    pyqtSignal,
    pyqtProperty,
    QEasingCurve,
    QPropertyAnimation
)

from PyQt6.QtGui import (
    QColor,
    QPixmap,
    QPainter,
    QPaintEvent,
    QFontMetrics
)

from PyQt6.QtWidgets import QWidget

from System.Common import (
    Utils,
    Constants
)

from System.Services import Player

from System.Interface.WindowEffects import WindowEffectManager

class StartupFadeOverlay(QWidget):
    finished = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        self.current_background_opacity = 1.0
        self.current_pixmap             = None

        self.main_text                  = None
        self.main_font                  = None
        self.main_text_rectangle        = None

        self.ee_text                    = None
        self.ee_font                    = None
        self.ee_text_rectangle          = None

        self.background_fade_animation = QPropertyAnimation(
            self,
            b"background_opacity"
        )

        self.background_fade_animation.setDuration(400)
        self.background_fade_animation.setStartValue(1.0)
        self.background_fade_animation.setEndValue(0.0)
        self.background_fade_animation.setEasingCurve(QEasingCurve.Type.OutExpo)
        self.background_fade_animation.finished.connect(self.handle_fade_finished)

    @pyqtProperty(float)
    def background_opacity(self) -> float:
        return self.current_background_opacity

    @background_opacity.setter
    def background_opacity(self, value: float) -> None:
        self.current_background_opacity = float(value)
        self.update()

    def start_overlay(self, default_hold_ms: int = 600) -> None:
        logger.debug("Starting startup fade overlay")

        parent_widget = self.parentWidget()

        if parent_widget is None:
            return

        self.setGeometry(parent_widget.rect())
        self.show()

        is_new_user    = Constants.current_settings.get("_new_user", True)
        hold_time_ms   = default_hold_ms

        self.main_font = Utils.NType(30)
        self.ee_font   = Utils.NType(9)

        if is_new_user:
            Constants.current_settings.set_value("_is_og_user", False)
            self.main_text           = "Get ready."
            self.main_text_rectangle = self.rect()

            Constants.current_settings.set_value("_new_user", False)

            Player.ui_player.play_sound(
                name                   = "App/Start",
                setting_key            = "startup_sound",
                enable_tone_randomizer = False,
                volume                 = 0.5
            )

            QTimer.singleShot(
                hold_time_ms,
                self.background_fade_animation.start
            )

            return

        startup_ee = WindowEffectManager.choose_startup_ee()

        if startup_ee is None:
            self.main_text           = "Cassette"
            self.main_text_rectangle = self.rect()

            Player.ui_player.play_sound(
                name                   = "App/Start",
                setting_key            = "startup_sound",
                enable_tone_randomizer = False
            )

            QTimer.singleShot(
                hold_time_ms,
                self.background_fade_animation.start
            )

            return

        content      = startup_ee["content"]
        hold_time_ms = int(startup_ee.get("duration", default_hold_ms))

        if WindowEffectManager.is_image(str(content)):
            self.main_text = None
            pixmap         = QPixmap(str(content))

            if startup_ee.get("scale", True):
                self.current_pixmap = pixmap.scaled(
                    self.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                )

            else:
                self.current_pixmap = pixmap

        else:
            self.main_text           = "Cassette"
            self.main_text_rectangle = self.rect()
            self.ee_text             = str(content)

            metrics     = QFontMetrics(self.ee_font)
            rectangle   = metrics.boundingRect(self.ee_text)
            text_width  = rectangle.width() + 20
            text_height = rectangle.height() + 20
            margin_px   = 80

            random_horizontal_position = random.randint(
                margin_px,
                max(margin_px, self.width() - text_width - margin_px)
            )

            random_vertical_position = random.randint(
                margin_px,
                max(margin_px, self.height() - text_height - margin_px)
            )

            self.ee_text_rectangle = QRect(
                random_horizontal_position,
                random_vertical_position,
                text_width,
                text_height
            )

        if "fade" in startup_ee:
            self.background_fade_animation.setDuration(int(startup_ee["fade"]))

        sound_name = startup_ee.get("sound", "App/Start")

        Player.ui_player.play_sound(
            name                   = sound_name,
            setting_key            = "startup_sound" if sound_name == "App/Start" else None,
            enable_tone_randomizer = False
        )

        QTimer.singleShot(
            hold_time_ms,
            self.background_fade_animation.start
        )

    def handle_fade_finished(self) -> None:
        logger.debug("Startup fade animation finished, closing overlay")

        self.close()
        self.finished.emit()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing          |
            QPainter.RenderHint.SmoothPixmapTransform
        )

        background_alpha = int(self.current_background_opacity * 255)

        painter.fillRect(self.rect(), QColor(
            0,
            0,
            0,
            background_alpha
        ))
        painter.setOpacity(self.current_background_opacity)

        if self.current_pixmap and not self.current_pixmap.isNull():
            center_x = (self.width() - self.current_pixmap.width()) // 2
            center_y = (self.height() - self.current_pixmap.height()) // 2

            painter.drawPixmap(center_x, center_y, self.current_pixmap)
            return

        painter.setPen(QColor(255, 255, 255))

        if self.main_text and self.main_text_rectangle:
            painter.setFont(self.main_font)
            painter.drawText(self.main_text_rectangle, int(Qt.AlignmentFlag.AlignCenter), self.main_text)

        if self.ee_text and self.ee_text_rectangle:
            painter.setFont(self.ee_font)
            painter.drawText(self.ee_text_rectangle, int(Qt.AlignmentFlag.AlignCenter), self.ee_text)