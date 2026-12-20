# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point: `py -m editor`."""

from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from .env import Settings
    from .ui.main_window import MainWindow
    from .ui.theme import apply_theme
    from .ui.widgets import WheelGuard

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    if sys.platform == "darwin":
        from PySide6.QtGui import QSurfaceFormat

        # Set the core profile before Qt creates shared contexts on macOS.
        fmt = QSurfaceFormat()
        fmt.setVersion(4, 1)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        fmt.setDepthBufferSize(24)
        QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication(sys.argv)
    app.setApplicationName("D7 Database Editor")
    if "--maps" in sys.argv[1:]:
        app.setApplicationDisplayName("D7 Map Editor")
    settings = Settings.load()
    apply_theme(app, settings.theme)
    guard = WheelGuard(app)
    app.installEventFilter(guard)
    start_mode = "maps" if "--maps" in sys.argv[1:] else None
    window = MainWindow(settings, start_mode)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
