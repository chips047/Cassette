from __future__ import annotations

import re
import math
import random
import string

from PyQt6.QtGui import (
    QBrush,
    QPainter,
    QTransform,
    QTextCursor,
    QTextOption,
    QTextDocument
)

from PyQt6.QtCore import (
    Qt,
    QEvent,
    QRectF,
    QPointF,
    pyqtSignal,
    pyqtProperty
)

from PyQt6.QtWidgets import (
    QLabel,
    QWidget
)

from System.Common import (
    Utils,
    Styles
)

from System.Interface import Timing

from System.Interface.Animation import (
    Lifecycle,
    LoomEngine
)

# Animated Text Effects

class AnimatedTextEffectsMixin:
    effect_pattern = re.compile(
        r"\*\*\*/(.*?)/\*\*\*|\*\*/(.*?)/\*\*|\*/(.*?)/\*",
        re.DOTALL
    )

    def init_text_effects(
            self,
            text:      str,
            rich_text: bool = False
        ) -> None:

        self.rich_animated_text       = rich_text
        self.effect_modes             = {}
        self.rendered_text            = ""
        self.glitched_character_index = None
        self.glitched_character       = None
        self.motion_active            = False
        self.has_motion_effects       = False
        self.glitch_indices           = []
        self.effect_stopwatch         = LoomEngine.ui_engine.backend.create_stopwatch()

        self.text_effect_phase_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "text_effect_phase",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_text_effect_frame
        )

        self.glitch_effect_timer = Timing.Timer(
            interval    = 1000,
            callback    = self.on_glitch_effect_tick,
            single_shot = True,
            parent      = self
        )

        self.set_animated_text(text)

    def parse_effect_text(self, text: str) -> tuple[str, dict[int, str]]:
        output          = []
        modes           = {}
        source_position = 0
        output_position = 0

        for match in self.effect_pattern.finditer(text):
            prefix = text[source_position:match.start()]
            output.extend(prefix)
            output_position += len(prefix)

            effect_text = next(group for group in match.groups() if group is not None)
            effect_mode = ("wave", "glitch", "shake")[
                next(
                    index for index, group in enumerate(match.groups()) if group is not None
                )
            ]

            output.extend(effect_text)

            for index in range(len(effect_text)):
                modes[output_position + index] = effect_mode

            output_position += len(effect_text)
            source_position = match.end()

        suffix = text[source_position:]
        output.extend(suffix)

        return "".join(output), modes

    def set_animated_text(self, text: str) -> None:
        self.rendered_text, source_modes = self.parse_effect_text(text)

        if self.rich_animated_text:
            self.rendered_text, source_modes = self.strip_code_markers(
                self.rendered_text,
                source_modes
            )

        self.effect_modes = {}
        visible_position = 0

        for character_index, character in enumerate(self.rendered_text):
            if character_index in source_modes:
                self.effect_modes[visible_position] = source_modes[character_index]

            visible_position += len(character.encode("utf-16-le")) // 2

        self.has_motion_effects = any(mode in {"shake", "wave"} for mode in self.effect_modes.values())
        
        self.glitch_indices     = [
            index
            for index, mode in self.effect_modes.items()
            if mode == "glitch"
        ]

        self.glitched_character_index = None
        self.glitched_character       = None

        self.update_text_effect_drivers()
        self.update()

    @staticmethod
    def strip_code_markers(text: str, modes: dict[int, str]) -> tuple[str, dict[int, str]]:
        formatted_text  = []
        formatted_modes = {}
        source_position = 0
        output_position = 0

        for match in re.finditer(r"`([^`]*)`", text):
            prefix = text[source_position:match.start()]
            formatted_text.extend(prefix)

            for index in range(len(prefix)):
                if source_position + index in modes:
                    formatted_modes[output_position + index] = modes[source_position + index]
            
            output_position += len(prefix)

            code_text = match.group(1)
            formatted_text.extend(code_text)
            code_start = match.start(1)
            
            for index in range(len(code_text)):
                if code_start + index in modes:
                    formatted_modes[output_position + index] = modes[code_start + index]
            
            output_position += len(code_text)
            source_position = match.end()

        suffix = text[source_position:]
        formatted_text.extend(suffix)
        
        for index in range(len(suffix)):
            if source_position + index in modes:
                formatted_modes[output_position + index] = modes[source_position + index]

        return "".join(formatted_text), formatted_modes

    def start_motion_effect(self) -> None:
        if self.motion_active:
            return

        self.motion_active = True
        self.effect_stopwatch.start()

        self.text_effect_phase_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = 1000,
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            snap_to_start              = True,
            loop                       = True
        )

    def stop_motion_effect(self) -> None:
        if not self.motion_active:
            return

        self.motion_active = False
        self.text_effect_phase_handle.stop()

    def schedule_next_glitch(self) -> None:
        if not self.glitch_indices or not self.isVisible():
            return

        self.glitch_effect_timer.start(random.randint(2000, 6000))

    def update_text_effect_drivers(self) -> None:
        self.glitch_effect_timer.stop()

        if not self.isVisible():
            self.stop_motion_effect()
            return

        if self.has_motion_effects:
            self.start_motion_effect()

        else:
            self.stop_motion_effect()

        if self.glitch_indices:
            self.schedule_next_glitch()

    def on_text_effect_frame(self, value: float) -> None:
        if not self.motion_active:
            return

        self.update()

    def on_glitch_effect_tick(self) -> None:
        if not self.glitch_indices or not self.isVisible():
            self.glitched_character_index = None
            self.glitched_character       = None
            return

        if self.glitched_character_index is not None:
            self.glitched_character_index = None
            self.glitched_character       = None
            self.schedule_next_glitch()
            self.update()
            return

        self.glitched_character_index = random.choice(self.glitch_indices)
        self.glitched_character       = random.choice(string.ascii_letters + string.digits + "!@#$%&?")
        self.glitch_effect_timer.start(70)
        self.update()

    def showEvent(self, event: QEvent) -> None:
        super().showEvent(event)
        self.update_text_effect_drivers()

    def hideEvent(self, event: QEvent) -> None:
        super().hideEvent(event)
        self.stop_motion_effect()
        self.glitch_effect_timer.stop()
        self.glitched_character_index = None
        self.glitched_character       = None

    def draw_animated_document(
            self,
            painter:   QPainter,
            rectangle: QRectF,
            alignment: Qt.AlignmentFlag | int,
            document:  QTextDocument
        ) -> None:

        document.setDefaultFont(self.font())
        document.setDocumentMargin(0)
        document.setTextWidth(rectangle.width())

        text_option = document.defaultTextOption()
        text_option.setAlignment(
            alignment & (
                Qt.AlignmentFlag.AlignLeft    |
                Qt.AlignmentFlag.AlignRight   |
                Qt.AlignmentFlag.AlignHCenter |
                Qt.AlignmentFlag.AlignJustify
            )
        )
        
        text_option.setWrapMode(
            QTextOption.WrapMode.WordWrap if self.wordWrap()
            else QTextOption.WrapMode.NoWrap
        )

        document.setDefaultTextOption(text_option)
        document_size = document.size()

        if alignment & Qt.AlignmentFlag.AlignVCenter:
            offset_y = (rectangle.height() - document_size.height()) / 2.0

        elif alignment & Qt.AlignmentFlag.AlignBottom:
            offset_y = rectangle.height() - document_size.height()

        else:
            offset_y = 0.0

        painter.save()
        painter.translate(rectangle.topLeft())
        painter.translate(0.0, offset_y)

        document_layout = document.documentLayout()
        cursor          = QTextCursor(document)
        block           = document.begin()
        effect_time     = float(self.effect_stopwatch.elapsed()) / 1000.0

        while block.isValid():
            block_layout    = block.layout()
            block_rectangle = document_layout.blockBoundingRect(block)
            block_text      = block.text()
            utf16_positions = []
            block_position  = 0

            for character in block_text:
                utf16_positions.append((block_position, character))
                block_position += len(character.encode("utf-16-le")) // 2

            for line_index in range(block_layout.lineCount()):
                line       = block_layout.lineAt(line_index)
                line_start = line.textStart()
                line_end   = line_start + line.textLength()
                baseline_y = block_rectangle.y() + line.y() + line.ascent()

                for character_position, character in utf16_positions:
                    if not line_start <= character_position < line_end:
                        continue

                    document_position = block.position() + character_position
                    cursor.setPosition(document_position)
                    character_format = cursor.charFormat()
                    font             = character_format.font()

                    if not font.family():
                        font = self.font()

                    painter.setFont(font)
                    
                    foreground = character_format.foreground()

                    if foreground.style() != Qt.BrushStyle.NoBrush:
                        painter.setPen(foreground.color())
                    
                    else:
                        painter.setPen(self.palette().windowText().color())

                    x              = line.cursorToX(character_position)[0]
                    advance        = line.cursorToX(character_position + len(character.encode("utf-16-le")) // 2)[0] - x
                    effect         = self.effect_modes.get(document_position)
                    offset_x       = 0.0
                    offset_y       = 0.0
                    draw_character = character

                    if effect == "shake":
                        phase = effect_time * 22.0 + document_position * 3.1
                        offset_x = 1.5 * math.sin(phase)
                        offset_y = 1.5 * math.cos(phase * 1.37)

                    elif effect == "wave":
                        phase = effect_time * 5.0 - document_position * 0.65
                        offset_y = 4.0 * math.sin(phase)

                    if document_position == self.glitched_character_index:
                        draw_character = self.glitched_character or character
                        offset_x += (advance - painter.fontMetrics().horizontalAdvance(draw_character)) / 2.0

                    painter.drawText(
                        QPointF(block_rectangle.x() + x + offset_x, baseline_y + offset_y),
                        draw_character
                    )

            block = block.next()

        painter.restore()

# Glitch Mixin

class TextGlitchMixin:
    def init_glitch(self, text: str) -> None:
        self.glitch_original_text = text
        self.glitch_order         = []
        self.glitch_characters    = string.ascii_uppercase
        self.glitch_is_active     = False

        self.glitch_progress_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "glitch_progress",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_glitch_progress_changed
        )

    def start_glitch(self, duration_ms: int = 1000) -> None:
        self.glitch_is_active = True
        self.glitch_order     = [
            index
            for index, character in enumerate(self.glitch_original_text)
            if character not in " `\n"
        ]

        if not self.glitch_order:
            self.finish_glitch()
            return

        random.shuffle(self.glitch_order)

        self.glitch_progress_handle.play_curve(
            keyframes                  = [(0.0, 0.0), (1.0, 1.0)],
            duration_ms                = max(1, duration_ms),
            easing_function            = LoomEngine.Easing.linear,
            multiply_duration_by_speed = False,
            finished                   = self.finish_glitch
        )

    def on_glitch_progress_changed(self, progress: float) -> None:
        if not self.glitch_is_active:
            return

        total_glitchable = len(self.glitch_order)

        if total_glitchable == 0 or progress >= 1.0:
            self.finish_glitch()
            return

        expected_solved = round(total_glitchable * progress)
        solved_indices  = set(self.glitch_order[:expected_solved])

        new_text = [
            character if (character in " `\n" or index in solved_indices) else random.choice(self.glitch_characters)
            for index, character in enumerate(self.glitch_original_text)
        ]

        self.setText("".join(new_text))

    def finish_glitch(self) -> None:
        self.glitch_is_active = False
        self.setText(self.glitch_original_text)

    def update_glitch_source_text(self, text: str) -> None:
        self.glitch_original_text = text

# Transform Mixin

class TransformAnimationMixin:
    def init_transform_animation(self) -> None:
        self.animation_alignment = None

        self.scale_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "scale",
            base_value = 1.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_transform_changed
        )

        self.rotation_handle = LoomEngine.ui_engine.bind(
            owner      = self,
            name       = "rotation",
            base_value = 0.0,
            mix_mode   = LoomEngine.MixMode.REPLACE,
            on_change  = self.on_transform_changed
        )

    def set_animation_alignment(self, alignment: Qt.AlignmentFlag | int) -> None:
        self.animation_alignment = alignment
        self.update()

    def set_scale(
            self,
            value:       float,
            duration_ms: int = 200
        ) -> None:

        self.scale_handle.set_target(value, duration_ms = duration_ms)

    def set_rotation(
            self,
            value:       float,
            duration_ms: int = 200
        ) -> None:

        self.rotation_handle.set_target(value, duration_ms = duration_ms)

    def pulse_scale(
            self,
            peak_scale:  float = 1.2,
            duration_ms: int   = 100
        ) -> None:

        self.scale_handle.play_curve(
            keyframes                  = [(0.0, peak_scale), (1.0, 1.0)],
            duration_ms                = duration_ms,
            easing_function            = LoomEngine.Easing.ease_out_cubic,
            multiply_duration_by_speed = False
        )

    def pulse_rotation(
            self,
            peak_angle:  float,
            duration_ms: int = 100
        ) -> None:

        self.rotation_handle.play_curve(
            keyframes       = [(0.0, 0.0), (0.5, peak_angle), (1.0, 0.0)],
            duration_ms     = duration_ms,
            easing_function = LoomEngine.Easing.ease_out_cubic
        )

    def on_transform_changed(self, value: float) -> None:
        self.update()

    def build_paint_transform(
            self,
            rectangle:      QRectF           | object,
            text_alignment: Qt.AlignmentFlag | int
        ) -> QTransform:

        alignment = self.animation_alignment if self.animation_alignment is not None else text_alignment

        if alignment & Qt.AlignmentFlag.AlignLeft:
            origin_x = 0.0

        elif alignment & Qt.AlignmentFlag.AlignRight:
            origin_x = float(rectangle.width())

        else:
            origin_x = rectangle.width() / 2.0

        if alignment & Qt.AlignmentFlag.AlignTop:
            origin_y = 0.0

        elif alignment & Qt.AlignmentFlag.AlignBottom:
            origin_y = float(rectangle.height())

        else:
            origin_y = rectangle.height() / 2.0

        scale     = float(self.scale_handle.value)
        rotation  = float(self.rotation_handle.value)
        transform = QTransform()

        transform.translate(origin_x, origin_y)
        transform.scale(scale, scale)
        transform.rotate(rotation)
        transform.translate(-origin_x, -origin_y)

        return transform

    def paint_transformed(
            self,
            draw_content: object,
            opacity:      float = 1.0
        ) -> None:

        painter = QPainter(self)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setOpacity(opacity)

        rectangle = self.contentsRect()
        alignment = self.alignment()

        painter.setTransform(self.build_paint_transform(rectangle, alignment))

        draw_content(painter, rectangle, alignment)

        painter.end()

# Title Label

class TitleLabel(
        Lifecycle.LoomAnimationMixin,
        AnimatedTextEffectsMixin,
        TextGlitchMixin,
        TransformAnimationMixin,
        QLabel
    ):

    def __init__(
            self,
            text:   str,
            parent: QWidget | None = None
        ) -> None:

        super().__init__(text, parent)

        self.paint_opacity_value = 1.0

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.init_glitch(text)
        self.init_transform_animation()
        self.init_text_effects(text)

        super().setText(self.rendered_text)

        self.setContentsMargins(
            0,
            0,
            0,
            4
        )
        self.setFont(Utils.NType(12))
        self.setStyleSheet(Styles.Other.Font + Styles.Other.Transparent)

    def setText(self, text: str) -> None:
        source_text = text

        self.set_animated_text(text)
        super().setText(self.rendered_text)

        if not self.glitch_is_active:
            self.update_glitch_source_text(source_text)

    # Properties

    @pyqtProperty(float)
    def paint_opacity(self) -> float:
        return self.paint_opacity_value

    @paint_opacity.setter
    def paint_opacity(self, opacity: float) -> None:
        self.paint_opacity_value = max(0.0, min(1.0, opacity))
        self.update()

    # Events

    def paintEvent(self, event: QEvent) -> None:
        self.paint_transformed(self.draw_content, self.paint_opacity_value)

    def draw_content(
            self,
            painter:   QPainter,
            rectangle: object,
            alignment: object
        ) -> None:

        if not self.effect_modes:
            painter.setPen(self.palette().windowText().color())
            painter.setFont(self.font())
            text_flags = alignment | (Qt.TextFlag.TextWordWrap if self.wordWrap() else 0)
            painter.drawText(rectangle, text_flags, self.rendered_text)
            
            return

        document = QTextDocument()
        document.setPlainText(self.rendered_text)
        
        self.draw_animated_document(
            painter,
            rectangle,
            alignment,
            document
        )

# Description Label

class DescriptionLabel(
        Lifecycle.LoomAnimationMixin,
        AnimatedTextEffectsMixin,
        TextGlitchMixin,
        TransformAnimationMixin,
        QLabel
    ):

    def __init__(
            self,
            text:          str,
            maximum_width: int | None = None
        ) -> None:

        super().__init__(self.formatted(text))

        self.paint_opacity_value = 1.0
        
        self.init_glitch(text)
        self.init_transform_animation()
        self.init_text_effects(text, rich_text = True)
        self.formatted_html = self.formatted(self.rendered_text)
        
        super().setText(self.formatted_html)

        self.setFont(Utils.NType(10))
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setStyleSheet(Styles.Other.Label)
        self.setWordWrap(True)

        if not maximum_width:
            return

        self.setMaximumWidth(maximum_width)

    # Properties

    @pyqtProperty(float)
    def paint_opacity(self) -> float:
        return self.paint_opacity_value

    @paint_opacity.setter
    def paint_opacity(self, opacity: float) -> None:
        self.paint_opacity_value = max(0.0, min(1.0, opacity))
        self.update()

    # Formatting

    def formatted(self, text: str) -> str:
        text = re.sub(
            r"`([^`]*)`",
            r'<span style="color: #ffffff; font-weight: bold;">\1</span>',
            text
        )

        text = text.replace("\n", "<br>")

        return f'<span style="color: {Styles.Colors.FontColor};">{text}</span>'

    def setText(self, text: str) -> None:
        source_text = text

        self.set_animated_text(text)
        self.formatted_html = self.formatted(self.rendered_text)
        super().setText(self.formatted_html)

        if not self.glitch_is_active:
            self.update_glitch_source_text(source_text)

    # Events

    def paintEvent(self, event: QEvent) -> None:
        self.paint_transformed(self.draw_content, self.paint_opacity_value)

    def draw_content(
            self,
            painter:   QPainter,
            rectangle: object,
            alignment: object
        ) -> None:

        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setHtml(self.formatted_html)

        if not self.effect_modes:
            document.setDefaultFont(self.font())
            document.setTextWidth(rectangle.width())
            document_height = document.size().height()

            if alignment & Qt.AlignmentFlag.AlignVCenter:
                offset_y = (rectangle.height() - document_height) / 2.0

            elif alignment & Qt.AlignmentFlag.AlignBottom:
                offset_y = rectangle.height() - document_height

            else:
                offset_y = 0.0

            painter.save()
            painter.translate(rectangle.topLeft())
            painter.translate(0, offset_y)
            document.drawContents(painter)
            painter.restore()
            
            return

        self.draw_animated_document(
            painter,
            rectangle,
            alignment,
            document
        )

# Image Label

class Image(QLabel):
    clicked = pyqtSignal()

    def __init__(self, pixmap: object) -> None:
        super().__init__()

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_image(pixmap)

    def update_image(self, pixmap: object) -> None:
        self.setPixmap(pixmap)

    def mousePressEvent(self, event: QEvent) -> None:
        self.clicked.emit()