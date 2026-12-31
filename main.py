from __future__ import annotations

import ctypes
import sys
import threading

from yixuan.logging_setup import setup_logging
from yixuan.winutil import enable_dpi_awareness

# DPI awareness must be configured before Qt creates any native windows.
enable_dpi_awareness()

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon  # noqa: E402

from yixuan import __app_name__, __app_id__  # noqa: E402
from yixuan.app import DesktopTranslator, SINGLE_INSTANCE_SERVER, SingleInstance  # noqa: E402
from yixuan.theme import make_app_icon  # noqa: E402

CUSTOM_ARGS = {"--background", "--show-help"}


def _set_windows_app_id() -> None:
    # Windows 10/11 turns tray balloon messages into toast notifications. The
    # title bar of an unregistered toast shows the raw AppUserModelID, so use
    # the friendly product name here instead of an ASCII reverse-DNS id.
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(__app_name__)
    except (AttributeError, OSError):
        pass


def _install_exception_hooks(logger) -> None:
    def handle_exception(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical(
            "Unhandled exception",
            exc_info=(exc_type, exc_value, exc_tb),
        )

    def handle_thread_exception(args: threading.ExceptHookArgs) -> None:
        logger.critical(
            "Unhandled exception in thread %s",
            getattr(args.thread, "name", "unknown"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = handle_exception
    threading.excepthook = handle_thread_exception


def main(argv: list[str] | None = None) -> int:
    logger = setup_logging()
    _install_exception_hooks(logger)
    _set_windows_app_id()

    raw_args = list(sys.argv if argv is None else argv)
    background = "--background" in raw_args
    force_help = "--show-help" in raw_args
    qt_args = [arg for arg in raw_args if arg not in CUSTOM_ARGS]

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(qt_args)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setApplicationName(__app_id__)
    app.setApplicationDisplayName(__app_name__)
    app.setOrganizationName(__app_id__)
    app.setWindowIcon(make_app_icon())

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(
            None,
            "你好，世界无法启动",
            "当前系统托盘不可用。请确认 Windows 资源管理器正在运行后再启动你好，世界。",
        )
        return 2

    instance = SingleInstance(SINGLE_INSTANCE_SERVER)
    launch_message = "show" if (force_help or not background) else "ping"
    if not instance.listen(launch_message):
        logger.info("An existing YiXuan instance is already running")
        return 0

    controller = DesktopTranslator(instance)
    instance.message_received.connect(controller.handle_second_instance)
    app.aboutToQuit.connect(controller.shutdown)

    controller.start(background=background, show_help=force_help)
    exit_code = app.exec()
    controller.shutdown()
    instance.close()
    logger.info("YiXuan exited code=%s", exit_code)
    return int(exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
