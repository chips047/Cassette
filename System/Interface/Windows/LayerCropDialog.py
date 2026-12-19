from __future__ import annotations

from PyQt6.QtCore import (
    Qt,
    QRectF
)

from PyQt6.QtGui     import QImage
from PyQt6.QtWidgets import QWidget

from System.Interface import Widgets

from System.Interface.Windows.FloatingWindowGPU import FloatingWindowGPU

# Per Layer Crop Dialog

class LayerCropDialog(FloatingWindowGPU):
    def __init__(
            self,
            image:           QImage,
            initial_crop:    QRectF  | None = None,
            on_crop_changed: object  | None = None,
            parent:          QWidget | None = None
        ) -> None:

        super().__init__(
            "Crop Layer",
            parent                     = parent,
            max_tilt_angle             = 10,
            enable_audioplayer_effects = False
        )

        self.initial_crop_rectangle = QRectF(initial_crop) if initial_crop and initial_crop.isValid() else QRectF(
            0.0,
            0.0,
            float(image.width()),
            float(image.height())
        )

        self.on_crop_changed_hook   = on_crop_changed

        self.crop_widget = Widgets.ImageCropWidget(preview_size_px = 380)
        self.crop_widget.set_image(image)
        self.crop_widget.set_crop_rect(self.initial_crop_rectangle, animated = False)
        self.crop_widget.crop_changed.connect(self.handle_crop_changed)

        button_row = Widgets.ButtonRow(
            [
                (Widgets.ButtonWithOutline, "Reset Crop", self.reset_crop),
                (Widgets.ButtonWithOutline, "Cancel",     self.on_cancel),
                (Widgets.NothingButton,     "Done",       self.on_ok, False)
            ],
            button_width = 120
        )
        self.reset_button = button_row.get_button("Reset Crop")

        self.content_layout.addWidget(self.crop_widget, 0, Qt.AlignmentFlag.AlignCenter)
        self.content_layout.addLayout(button_row)
        self.update_reset_button_state()
        self.adjustSize()

    # Actions

    def update_reset_button_state(self) -> None:
        if self.reset_button is not None:
            self.reset_button.setEnabled(not self.crop_widget.is_full_crop())

    def handle_crop_changed(self, crop_rectangle: QRectF) -> None:
        self.update_reset_button_state()

        if callable(self.on_crop_changed_hook):
            self.on_crop_changed_hook(crop_rectangle)

    def reset_crop(self) -> None:
        self.crop_widget.reset_crop(animated = True)
        self.update_reset_button_state()

    def on_cancel(self) -> None:
        if callable(self.on_crop_changed_hook):
            self.on_crop_changed_hook(self.initial_crop_rectangle)

        super().on_cancel()