from __future__ import annotations

# firstly, i love kitkat

import os
import sys

if not getattr(sys, "frozen", False):
    import faulthandler
    faulthandler.enable()

from loguru import logger

from PyQt6.QtCore import Qt

from PyQt6.QtGui import (
    QIcon,
    QFontDatabase,
    QSurfaceFormat
)

from PyQt6.QtWidgets import QApplication

from System.Common import (
    Constants,
    CrashHandler
)

from System.Common           import Utils
from System.Services         import RealTimeVisualizer
from System.Views.MainWindow import ApplicationWindow

if getattr(sys, "frozen", False):
    base_directory = sys._MEIPASS

else:
    base_directory = os.path.dirname(os.path.abspath(__file__))

os.chdir(base_directory)
sys.path.insert(0, base_directory)

CrashHandler.install_crash_handlers()

def main() -> None:
    logger.debug("Configuring OpenGL surface format")

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseDesktopOpenGL)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_CompressHighFrequencyEvents, False)

    surface_format = QSurfaceFormat()
    surface_format.setVersion(4, 1)
    surface_format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    surface_format.setOption(QSurfaceFormat.FormatOption.DeprecatedFunctions, False)
    surface_format.setSwapBehavior(QSurfaceFormat.SwapBehavior.TripleBuffer)
    surface_format.setAlphaBufferSize(8)

    if msaa_samples := Constants.current_settings.get("msaa"):
        logger.debug(f"Enabling MSAA with {msaa_samples} samples")
        surface_format.setSamples(msaa_samples)

    QSurfaceFormat.setDefaultFormat(surface_format)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

    application = QApplication(sys.argv)
    application.setStyle("Fusion")

    logger.debug("Configuring application settings")
    Constants.prepare_default_settings(Constants.SettingsDict())
    Constants.load_settings()
    RealTimeVisualizer.rt_visualizer.start_scanning_loop()

    font_paths = [
        Utils.get_resource_path("System/Assets/Fonts/NDot57.otf"),
        Utils.get_resource_path("System/Assets/Fonts/NType82.otf")
    ]

    for font_path in font_paths:
        if QFontDatabase.addApplicationFont(font_path) != -1:
            logger.debug(f"Loaded font: {font_path}")
            continue

        logger.error(f"Failed to load font: {font_path}")

    platform_extension = {"win32": "ico", "darwin": "icns"}.get(sys.platform, "png")
    application_icon   = QIcon(f"System/Assets/Icons/Cassette/AppIcon.{platform_extension}")
    application.setWindowIcon(application_icon)

    main_window = ApplicationWindow()
    main_window.show()
    main_window.intro_overlay.start_overlay(200)

    sys.exit(application.exec())

if __name__ == "__main__":
    logger.debug("Hello.")
    main()