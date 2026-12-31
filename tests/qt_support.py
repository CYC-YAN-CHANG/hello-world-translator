from __future__ import annotations

from PySide6.QtWidgets import QApplication

from yixuan.winutil import enable_dpi_awareness


def ensure_qt_app() -> QApplication:
    """Create the real Windows Qt application once for UI/desktop tests."""
    existing = QApplication.instance()
    if existing is not None:
        return existing
    # The real application enables DPI awareness before any QApplication is
    # constructed; mirror that so logical and physical geometry match production.
    enable_dpi_awareness()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    return app
