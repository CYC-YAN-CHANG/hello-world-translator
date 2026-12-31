from __future__ import annotations

import threading
import time
from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QCursor
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import __app_name__
from .capture import CaptureController, SelectionResult
from .config import ConfigStore
from .game_mode import GameDetector, GameWindow
from .help_dialog import TRIGGER_LABELS, HelpDialog
from .logging_setup import get_logger
from .mouse_hook import MouseHook
from .ocr_engine import (
    EnglishOCR,
    NoEnglishError,
    NoTextError,
    OcrEngineError,
    OcrResult,
)
from .result_card import ResultCard
from .theme import MENU_QSS, make_app_icon
from .translator import (
    PROVIDER_LABELS,
    TranslationError,
    TranslationResult,
    Translator,
)
from .winutil import (
    force_foreground,
    is_point_in_window_root,
    is_autostart_enabled,
    set_autostart,
    sync_autostart,
)

logger = get_logger()

SINGLE_INSTANCE_SERVER = "YiXuan-Desktop-Translator-v1"


class JobSignals(QObject):
    recognized = Signal(int, object)
    translated = Signal(int, object, object, float)
    ocr_failed = Signal(int, str, str, str)
    translation_failed = Signal(int, str, str)


class SingleInstance(QObject):
    """Named local socket used to keep exactly one tray process alive."""

    message_received = Signal(str)

    def __init__(self, name: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self._sockets: list[QLocalSocket] = []
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._accept_connections)

    def listen(self, launch_message: str = "show") -> bool:
        probe = QLocalSocket()
        probe.connectToServer(self._name)
        if probe.waitForConnected(180):
            probe.write(launch_message.encode("utf-8"))
            probe.flush()
            probe.waitForBytesWritten(350)
            # Pump the current process once so an in-process server (used by
            # tests and embedded callers) can accept the payload before the
            # short-lived probe socket is destroyed. In the real second
            # process this is a harmless no-op before main() returns.
            QCoreApplication.processEvents()
            probe.disconnectFromServer()
            QCoreApplication.processEvents()
            return False

        QLocalServer.removeServer(self._name)
        return bool(self._server.listen(self._name))

    def close(self) -> None:
        for socket in list(self._sockets):
            self._release_socket(socket)
        self._sockets.clear()
        self._server.close()

    def _release_socket(self, socket: QLocalSocket) -> None:
        """Detach and schedule a connection socket for safe deletion."""
        try:
            self._sockets.remove(socket)
        except ValueError:
            pass
        for signal, slot in (
            (socket.readyRead, self._on_socket_ready),
            (socket.disconnected, self._on_socket_disconnected),
        ):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        try:
            socket.close()
            socket.deleteLater()
        except RuntimeError:
            pass

    def _accept_connections(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                continue
            self._sockets.append(socket)
            socket.readyRead.connect(self._on_socket_ready)
            socket.disconnected.connect(self._on_socket_disconnected)
            if socket.bytesAvailable():
                self._read_socket(socket)

    def _on_socket_ready(self) -> None:
        socket = self.sender()
        if isinstance(socket, QLocalSocket):
            self._read_socket(socket)

    def _on_socket_disconnected(self) -> None:
        socket = self.sender()
        if isinstance(socket, QLocalSocket):
            self._release_socket(socket)

    def _read_socket(self, socket: QLocalSocket) -> None:
        try:
            if not socket.bytesAvailable():
                return
            message = bytes(socket.readAll()).decode("utf-8", errors="ignore").strip()
        except RuntimeError:
            return
        if message:
            self.message_received.emit(message)


class DesktopTranslator(QObject):
    """Owns the tray, global mouse hook, capture flow and background workers."""

    def __init__(
        self,
        instance: SingleInstance | None = None,
        *,
        config_store: ConfigStore | None = None,
        translator: Translator | None = None,
        ocr: EnglishOCR | None = None,
        hook: MouseHook | None = None,
        capture_controller: CaptureController | None = None,
        manage_autostart: bool = True,
        with_tray: bool = True,
        game_detector: GameDetector | None = None,
    ) -> None:
        super().__init__()
        self.instance = instance
        self.config = config_store or ConfigStore()
        self.config.load()
        self._manage_autostart = manage_autostart

        if manage_autostart:
            saved_autostart = bool(self.config.get("autostart", False))
            actual = sync_autostart(saved_autostart) and is_autostart_enabled()
            if saved_autostart and not actual:
                logger.warning("Autostart synchronization failed; disabling setting")
                self.config.update(autostart=False)

        self.translator = translator or Translator()
        self.ocr = ocr or EnglishOCR()
        self.capture = capture_controller or CaptureController()
        self.hook = hook or MouseHook(
            trigger=str(self.config.get("trigger", "xbutton2")),
            enabled=bool(self.config.get("enabled", True)),
        )

        self._with_tray = with_tray
        self._game_detector = game_detector or (
            GameDetector() if with_tray else GameDetector.disabled()
        )
        self._game_active = False
        self._game_window: GameWindow | None = None
        self._pending_help_after_game = False
        self._pending_help_start_binding = False
        self._shutting_down = False
        self._job_token = 0
        self._cancel_event: threading.Event | None = None
        self._result_card: ResultCard | None = None
        self._last_source = ""
        self._capture_serial = 0
        self._binding_serial = 0
        self._warmup_thread: threading.Thread | None = None
        self._workers: set[threading.Thread] = set()
        self._workers_lock = threading.Lock()

        self._signals = JobSignals(self)
        self._signals.recognized.connect(self._on_recognized)
        self._signals.translated.connect(self._on_translated)
        self._signals.ocr_failed.connect(self._on_ocr_failed)
        self._signals.translation_failed.connect(self._on_translation_failed)

        self.capture.selection_made.connect(self._on_selection_made)
        self.capture.cancelled.connect(self._on_capture_cancelled)
        self.capture.failed.connect(self._on_capture_failed)

        self.hook.triggered.connect(self._on_hook_triggered)
        self.hook.bound.connect(self._on_hook_bound)
        self.hook.clicked.connect(self._on_global_click)
        self.hook.failed.connect(self._on_hook_failed)

        self.help_dialog = HelpDialog()
        self.help_dialog.rebind_requested.connect(self._begin_binding)
        self.help_dialog.try_now.connect(self._on_help_try_now)
        self.help_dialog.closed.connect(self._on_help_closed)

        self.tray: QSystemTrayIcon | None = None
        self.tray_menu: QMenu | None = None
        self._build_tray()

        self._game_timer = QTimer(self)
        self._game_timer.setInterval(800)
        self._game_timer.timeout.connect(self._poll_game_mode)

    # ------------------------------------------------------------------ setup
    def _build_tray(self) -> None:
        if not self._with_tray:
            return

        menu = QMenu()
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        menu.setStyleSheet(MENU_QSS)
        self.tray_menu = menu

        self.header_action = QAction("你好，世界  ·  英文 → 简体中文", self)
        self.header_action.setEnabled(False)
        menu.addAction(self.header_action)
        menu.addSeparator()

        self.enabled_action = QAction("启用全局翻译", self)
        self.enabled_action.setCheckable(True)
        self.enabled_action.setChecked(bool(self.config.get("enabled", True)))
        self.enabled_action.toggled.connect(self._on_enabled_toggled)
        menu.addAction(self.enabled_action)

        self.capture_action = QAction("立即框选翻译", self)
        self.capture_action.triggered.connect(self._on_tray_capture)
        menu.addAction(self.capture_action)

        menu.addSeparator()

        self.trigger_menu = self._make_submenu(menu, "触发按键")
        self.trigger_group = QActionGroup(self)
        self.trigger_group.setExclusive(True)
        self.trigger_actions: dict[str, QAction] = {}
        for key, text in (
            ("xbutton2", "前进侧键（XButton2，默认）"),
            ("xbutton1", "后退侧键（XButton1）"),
            ("both", "两个侧键都启用"),
        ):
            action = QAction(text, self)
            action.setCheckable(True)
            action.setData(key)
            action.triggered.connect(lambda checked=False, k=key: self._on_trigger_choice(k))
            self.trigger_group.addAction(action)
            self.trigger_menu.addAction(action)
            self.trigger_actions[key] = action
        self.trigger_menu.addSeparator()
        self.rebind_action = QAction("按下侧键重新绑定…", self)
        self.rebind_action.triggered.connect(self._on_rebind_action)
        self.trigger_menu.addAction(self.rebind_action)

        self.provider_menu = self._make_submenu(menu, "翻译服务")
        self.provider_group = QActionGroup(self)
        self.provider_group.setExclusive(True)
        self.provider_actions: dict[str, QAction] = {}
        for key, label in (
            ("auto", "自动选择（推荐）"),
            ("bing", "微软 Bing"),
            ("mymemory", "MyMemory"),
            ("google", "Google 翻译"),
        ):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setData(key)
            action.triggered.connect(lambda checked=False, p=key: self._on_provider_choice(p))
            self.provider_group.addAction(action)
            self.provider_menu.addAction(action)
            self.provider_actions[key] = action

        self.autostart_action = QAction("开机自动运行", self)
        self.autostart_action.setCheckable(True)
        self.autostart_action.setChecked(bool(self.config.get("autostart", False)))
        self.autostart_action.toggled.connect(self._on_autostart_toggled)
        menu.addAction(self.autostart_action)

        menu.addSeparator()

        self.help_action = QAction("使用说明", self)
        self.help_action.triggered.connect(lambda: self.show_help())
        menu.addAction(self.help_action)

        self.quit_action = QAction("退出你好，世界", self)
        self.quit_action.triggered.connect(self.shutdown)
        menu.addAction(self.quit_action)

        self.tray = QSystemTrayIcon(make_app_icon(), self)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self._refresh_ui_state()

    def _make_submenu(self, parent: QMenu, title: str) -> QMenu:
        submenu = QMenu(title, parent)
        submenu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        submenu.setStyleSheet(MENU_QSS)
        parent.addMenu(submenu)
        return submenu

    # ---------------------------------------------------------------- lifecycle
    def start(self, *, background: bool = False, show_help: bool = False) -> None:
        if self.tray is not None:
            self.tray.show()

        # Inspect synchronously before the mouse hook starts so a game already
        # in the foreground can never receive an injected side-button event.
        # The tray is shown first so the one-time pause notice is visible.
        self._poll_game_mode()
        self.hook.start()
        self._game_timer.start()

        self._warmup_thread = threading.Thread(
            target=self._warm_up_ocr,
            name="YiXuanOcrWarmup",
            daemon=True,
        )
        QTimer.singleShot(900, self._warmup_thread.start)

        first_run = not bool(self.config.get("welcome_shown", False))
        if show_help:
            QTimer.singleShot(120, lambda: self.show_help())
        elif first_run and not background:
            self.config.update(welcome_shown=True)
            QTimer.singleShot(280, lambda: self.show_help())
        elif not background and self.tray is not None:
            QTimer.singleShot(420, self._notify_running_in_tray)

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._game_timer.stop()
        logger.info("YiXuan shutting down")
        self._capture_serial += 1
        self._binding_serial += 1
        self._cancel_current_job()
        self._join_workers(0.6)
        try:
            self.hook.stop()
        except Exception:
            logger.exception("Failed to stop mouse hook")
        try:
            self.capture.close()
        except Exception:
            logger.exception("Failed to close capture controller")
        self._discard_card(invalidate=False)
        if self.help_dialog.isVisible():
            self.help_dialog.hide()
        if self.tray is not None:
            self.tray.hide()
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(0, app.quit)

    def _warm_up_ocr(self) -> None:
        if self._shutting_down:
            return
        try:
            started = time.perf_counter()
            self.ocr.warm_up()
            logger.info("OCR warm-up done in %.2fs", time.perf_counter() - started)
        except Exception:
            logger.exception("OCR warm-up failed")

    # ----------------------------------------------------------- game mode
    def _user_enabled(self) -> bool:
        """The user's saved preference, independent of temporary game pauses."""

        return bool(self.config.get("enabled", True))

    def _effective_enabled(self) -> bool:
        """Whether the global side button should currently be active."""

        return self._user_enabled() and not self._game_active

    def _poll_game_mode(self) -> None:
        if self._shutting_down:
            return
        try:
            game = self._game_detector.current_game()
        except Exception:
            logger.exception("Game-mode probe failed; keeping current state")
            return
        is_active = game is not None
        if is_active == self._game_active:
            self._game_window = game
            return

        self._game_active = is_active
        self._game_window = game
        if is_active:
            self._enter_game_pause(game)
        else:
            self._leave_game_pause()

    def _enter_game_pause(self, game: GameWindow | None) -> None:
        logger.info(
            "Game window detected: %s (class=%s); translation paused",
            game.display_name if game is not None else "unknown",
            game.window_class if game is not None else "",
        )
        self._binding_serial += 1
        self.hook.cancel_binding()
        self._capture_serial += 1
        if self.capture.is_active:
            self.capture.cancel()
        self._cancel_current_job()
        self._discard_card(invalidate=False)
        if self.help_dialog.isVisible():
            self.help_dialog.hide()
        self.hook.set_enabled(False)
        self._refresh_ui_state()
        if self._user_enabled():
            self._notify(
                "游戏运行时，翻译已暂停",
                "已暂时释放鼠标侧键，避免与游戏操作冲突；切回桌面或退出游戏后会自动恢复。",
                ms=4500,
            )

    def _leave_game_pause(self) -> None:
        should_enable = self._user_enabled()
        self.hook.set_enabled(should_enable)
        self._refresh_ui_state()
        if should_enable:
            logger.info("Game window left; translation automatically resumed")
            self._notify(
                "翻译已恢复",
                "已离开游戏窗口，鼠标上侧键已自动恢复框选翻译。",
            )
        else:
            logger.info("Game window left; translation remains paused by user")
        self._show_deferred_help_after_game()

    def _show_deferred_help_after_game(self) -> None:
        if not self._pending_help_after_game or self._shutting_down:
            return
        self._pending_help_after_game = False
        start_binding = self._pending_help_start_binding
        self._pending_help_start_binding = False
        logger.info("Showing help deferred while game was running")
        QTimer.singleShot(
            160,
            lambda sb=start_binding: self.show_help(start_binding=sb),
        )

    # -------------------------------------------------------------- UI actions
    def _refresh_ui_state(self) -> None:
        enabled = self._user_enabled()
        game_paused = self._game_active and enabled
        effective_enabled = enabled and not self._game_active
        trigger = str(self.config.get("trigger", "xbutton2"))
        provider = str(self.config.get("provider", "auto"))
        autostart = bool(self.config.get("autostart", False))
        if trigger not in TRIGGER_LABELS:
            trigger = "xbutton2"
        if provider not in PROVIDER_LABELS:
            provider = "auto"

        if self._with_tray and self.tray_menu is not None:
            self.enabled_action.blockSignals(True)
            self.enabled_action.setChecked(enabled)
            self.enabled_action.setText(
                "启用全局翻译（游戏结束后恢复）"
                if game_paused
                else "启用全局翻译"
            )
            self.enabled_action.blockSignals(False)
            self.capture_action.setEnabled(effective_enabled)
            self.rebind_action.setEnabled(not self._game_active)
            if game_paused:
                header = "你好，世界  ·  游戏运行中已暂停"
            elif enabled:
                header = "你好，世界  ·  英文 → 简体中文"
            else:
                header = "你好，世界  ·  已暂停"
            self.header_action.setText(header)
            self.trigger_menu.setTitle(f"触发按键：{self._short_trigger_label(trigger)}")
            for key, action in self.trigger_actions.items():
                action.setChecked(key == trigger)
            self.provider_menu.setTitle(f"翻译服务：{PROVIDER_LABELS[provider]}")
            for key, action in self.provider_actions.items():
                action.setChecked(key == provider)
            self.autostart_action.blockSignals(True)
            self.autostart_action.setChecked(autostart)
            self.autostart_action.blockSignals(False)
            if self.tray is not None:
                if game_paused:
                    tooltip = "你好，世界 · 游戏运行中已暂停（离开游戏后自动恢复）"
                elif enabled:
                    tooltip = "你好，世界 · 按鼠标上侧键框选翻译"
                else:
                    tooltip = "你好，世界 · 已暂停（右键托盘图标启用）"
                self.tray.setToolTip(tooltip)
        self.help_dialog.set_trigger(
            trigger,
            effective_enabled,
            paused_reason="游戏运行中" if game_paused else None,
        )

    @staticmethod
    def _short_trigger_label(trigger: str) -> str:
        return {
            "xbutton1": "后退侧键",
            "xbutton2": "前进侧键",
            "both": "两个侧键",
        }.get(trigger, "前进侧键")

    def _notify_running_in_tray(self) -> None:
        if self.tray is not None and self.tray.isVisible():
            self.tray.showMessage(
                "你好，世界正在后台运行",
                "按一下鼠标上侧键即可框选英文；右键托盘图标可调整设置。",
                QSystemTrayIcon.MessageIcon.Information,
                3500,
            )

    def _notify(self, title: str, body: str, icon=QSystemTrayIcon.MessageIcon.Information, ms: int = 3500) -> None:
        if self.tray is not None and self.tray.isVisible():
            self.tray.showMessage(title, body, icon, ms)

    def show_help(self, *, start_binding: bool = False) -> None:
        if self._shutting_down:
            return
        if self._game_active:
            # Never cover a running game with a tray/help window. Remember the
            # request and show it once the foreground returns to the desktop.
            self._pending_help_after_game = True
            self._pending_help_start_binding = (
                self._pending_help_start_binding or start_binding
            )
            logger.info("Help requested during game; deferred until game exits")
            return
        self._refresh_ui_state()
        self.help_dialog.show()
        if start_binding:
            QTimer.singleShot(120, self._begin_binding)

    def _on_enabled_toggled(self, checked: bool) -> None:
        if self._shutting_down:
            return
        self.config.update(enabled=bool(checked))
        effective = bool(checked) and not self._game_active
        self.hook.set_enabled(effective)
        if not checked:
            self._capture_serial += 1
            if self.capture.is_active:
                self.capture.cancel()
            self._cancel_current_job()
            self._discard_card(invalidate=False)
        self._refresh_ui_state()
        logger.info(
            "Global translation enabled=%s game_active=%s effective=%s",
            checked,
            self._game_active,
            effective,
        )
        if checked and self._game_active:
            self._notify(
                "游戏运行中，翻译保持暂停",
                "已记住你的启用选择；切回桌面或退出游戏后会自动恢复。",
                ms=4200,
            )
        elif checked:
            self._notify("你好，世界已启用", "按鼠标上侧键即可开始框选翻译。")
        elif self._game_active:
            self._notify(
                "你好，世界已暂停",
                "退出游戏后不会自动恢复；可在托盘菜单重新启用。",
            )
        else:
            self._notify("你好，世界已暂停", "鼠标侧键已恢复正常功能，可在托盘菜单重新启用。")

    def _on_trigger_choice(self, key: str) -> None:
        if key not in TRIGGER_LABELS:
            return
        self.config.update(trigger=key)
        self.hook.set_trigger(key)
        self._refresh_ui_state()

    def _on_provider_choice(self, key: str) -> None:
        if key not in PROVIDER_LABELS:
            return
        self.config.update(provider=key)
        self._refresh_ui_state()

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._shutting_down or not self._manage_autostart:
            return
        ok = set_autostart(bool(checked))
        if ok:
            self.config.update(autostart=bool(checked))
            self._notify(
                "开机启动已开启" if checked else "开机启动已关闭",
                "下次登录 Windows 后你好，世界会自动驻留托盘。"
                if checked
                else "你好，世界不会随 Windows 自动启动。",
            )
        else:
            logger.error("Could not change autostart to %s", checked)
            self._notify(
                "无法修改开机启动",
                "Windows 拒绝了启动项设置，请稍后重试。",
                QSystemTrayIcon.MessageIcon.Warning,
                4500,
            )
        self._refresh_ui_state()

    def _on_rebind_action(self) -> None:
        self.show_help(start_binding=True)

    def _on_tray_capture(self) -> None:
        if not self._effective_enabled():
            return
        # Let the popup menu finish hiding before taking screen snapshots.
        self._schedule_capture(190)

    def _on_help_try_now(self) -> None:
        if self._game_active:
            self._notify(
                "游戏运行时，翻译已暂停",
                "切回桌面或退出游戏后会自动恢复框选翻译。",
            )
            return
        if not self._user_enabled():
            self.config.update(enabled=True)
            self.hook.set_enabled(True)
            self._refresh_ui_state()
        self._schedule_capture(80)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            if self._effective_enabled():
                self._schedule_capture(20)

    def _on_hook_failed(self, message: str) -> None:
        """Report a global mouse-hook start failure without crashing the tray app."""
        if self._shutting_down:
            return
        logger.error("Global mouse hook failed: %s", message)
        self._notify(
            "鼠标侧键监听没有启动",
            "请重新启动你好，世界；也可以右键托盘图标，选择“立即框选翻译”。",
            QSystemTrayIcon.MessageIcon.Warning,
            6500,
        )

    # --------------------------------------------------------------- binding
    def _begin_binding(self) -> None:
        if self._shutting_down:
            return
        if self._game_active:
            self.help_dialog.set_binding(False, "游戏运行中暂不可绑定")
            return
        self._binding_serial += 1
        serial = self._binding_serial
        self.hook.begin_binding(12.0)
        self.help_dialog.set_binding(True)
        logger.info("Waiting for side-button binding")
        QTimer.singleShot(
            12_150,
            lambda s=serial: self._on_binding_timeout(s),
        )

    def _on_binding_timeout(self, serial: int) -> None:
        if serial != self._binding_serial or not self.hook.is_binding:
            return
        self.hook.cancel_binding()
        self.help_dialog.set_binding(False, "没有检测到，请再试一次")
        logger.info("Side-button binding timed out")

    def _on_hook_bound(self, button: int) -> None:
        self._binding_serial += 1
        key = "xbutton1" if button == 1 else "xbutton2"
        self.config.update(trigger=key)
        self.hook.set_trigger(key)
        self._refresh_ui_state()
        self.help_dialog.set_binding(False, "已绑定，可立即使用")
        logger.info("Side button bound trigger=%s", key)
        self._notify(
            "侧键绑定成功",
            f"现在按下{TRIGGER_LABELS[key]}即可框选翻译。",
        )
        if self.help_dialog.isVisible():
            self.help_dialog.raise_()
            force_foreground(int(self.help_dialog.winId()))

    def _on_help_closed(self) -> None:
        self._binding_serial += 1
        self.hook.cancel_binding()
        self.help_dialog.set_binding(False)

    # --------------------------------------------------------------- capture
    def _on_hook_triggered(self, _button: int) -> None:
        if self._shutting_down or not self._effective_enabled():
            return
        logger.info("Capture triggered from side button")
        self._schedule_capture(28)

    def _schedule_capture(self, delay_ms: int) -> None:
        if self._shutting_down or not self._effective_enabled():
            return
        self._prepare_for_capture()
        self._capture_serial += 1
        serial = self._capture_serial
        QTimer.singleShot(
            max(0, delay_ms),
            lambda s=serial: self._capture_now(s),
        )

    def _prepare_for_capture(self) -> None:
        self._binding_serial += 1
        self.hook.cancel_binding()
        if self.help_dialog.isVisible():
            self.help_dialog.hide()
        if self.capture.is_active:
            self.capture.cancel()
        self._cancel_current_job()
        self._discard_card(invalidate=False)

    def _capture_now(self, serial: int) -> None:
        if serial != self._capture_serial or self._shutting_down:
            return
        if not self._effective_enabled() or self.capture.is_active:
            return
        logger.info("Opening selection overlay")
        self.capture.start()

    def _on_capture_cancelled(self) -> None:
        logger.info("Capture cancelled by user")

    def _on_capture_failed(self, message: str) -> None:
        logger.error("Capture failed: %s", message)
        self._notify(
            "无法开始框选",
            message,
            QSystemTrayIcon.MessageIcon.Warning,
            4500,
        )

    def _on_selection_made(self, raw_result: object) -> None:
        if not isinstance(raw_result, SelectionResult) or self._shutting_down:
            return
        self._cancel_current_job()
        self._discard_card(invalidate=False)
        self._last_source = ""

        card = ResultCard(raw_result.logical_rect)
        card.retry_requested.connect(self._on_retry_requested)
        card.reselect_requested.connect(self._on_reselect_requested)
        card.closed.connect(lambda c=card: self._on_card_closed(c))
        self._result_card = card
        card.show_loading()
        card.show()
        self._start_ocr_translate_job(raw_result.crop)

    def _on_reselect_requested(self) -> None:
        self._schedule_capture(65)

    def _on_card_closed(self, card: ResultCard) -> None:
        if self._result_card is not card:
            return
        self._result_card = None
        self._cancel_current_job()
        logger.info("Result card closed")

    def _discard_card(self, *, invalidate: bool) -> None:
        if invalidate:
            self._cancel_current_job()
        card = self._result_card
        self._result_card = None
        if card is not None:
            try:
                card.close()
            except RuntimeError:
                pass

    def _on_global_click(self, _x: int, _y: int, _message: int) -> None:
        card = self._result_card
        if card is None or not card.isVisible() or self.capture.is_active:
            return
        try:
            if not is_point_in_window_root(_x, _y, int(card.winId())):
                card.close()
        except RuntimeError:
            self._result_card = None

    # -------------------------------------------------------------- job flow
    def _new_job(self) -> tuple[int, threading.Event]:
        self._cancel_current_job()
        self._job_token += 1
        event = threading.Event()
        self._cancel_event = event
        return self._job_token, event

    def _cancel_current_job(self) -> None:
        self._job_token += 1
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._cancel_event = None

    def _spawn_worker(self, name: str, target: Callable[..., None], *args) -> None:
        """Start a tracked daemon worker so shutdown can wait for it briefly."""

        def runner() -> None:
            try:
                target(*args)
            finally:
                with self._workers_lock:
                    self._workers.discard(threading.current_thread())

        worker = threading.Thread(target=runner, name=name, daemon=True)
        with self._workers_lock:
            self._workers.add(worker)
        worker.start()

    def _join_workers(self, timeout: float) -> None:
        """Give active workers a bounded amount of time to finish."""
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            with self._workers_lock:
                alive = [w for w in self._workers if w.is_alive()]
            if not alive:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            alive[0].join(min(remaining, 0.05))

    def _start_ocr_translate_job(self, crop) -> None:
        token, cancel = self._new_job()
        provider = str(self.config.get("provider", "auto"))
        self._spawn_worker(
            f"YiXuanOcrTranslate-{token}",
            self._ocr_translate_worker,
            token,
            cancel,
            crop,
            provider,
        )

    def _start_translate_only_job(self, source: str) -> None:
        token, cancel = self._new_job()
        provider = str(self.config.get("provider", "auto"))
        self._spawn_worker(
            f"YiXuanTranslate-{token}",
            self._translate_only_worker,
            token,
            cancel,
            source,
            provider,
        )

    def _ocr_translate_worker(
        self,
        token: int,
        cancel: threading.Event,
        crop,
        provider: str,
    ) -> None:
        if cancel.is_set():
            return
        started = time.perf_counter()
        try:
            ocr_result = self.ocr.recognize(crop)
        except NoTextError:
            if cancel.is_set():
                return
            self._signals.ocr_failed.emit(
                token,
                "未识别",
                "没有识别到文字",
                "请尽量框选清晰、完整、对比明显的英文内容。",
            )
            return
        except NoEnglishError:
            if cancel.is_set():
                return
            self._signals.ocr_failed.emit(
                token,
                "未识别",
                "没有发现英文",
                "框选区域里没有可翻译的英文，请重新框选。",
            )
            return
        except OcrEngineError:
            if cancel.is_set():
                return
            logger.exception("OCR engine error in job %s", token)
            self._signals.ocr_failed.emit(
                token,
                "识别出错",
                "本地文字识别没有成功",
                "请重新框选试一次；如果仍然失败，请查看日志或重启你好，世界。",
            )
            return
        except Exception:
            if cancel.is_set():
                return
            logger.exception("Unexpected OCR error in job %s", token)
            self._signals.ocr_failed.emit(
                token,
                "识别出错",
                "本地文字识别没有成功",
                "请重新框选试一次；如果仍然失败，请查看日志或重启你好，世界。",
            )
            return

        if cancel.is_set():
            return
        self._signals.recognized.emit(token, ocr_result)

        if cancel.is_set():
            return
        try:
            translation = self.translator.translate(ocr_result.text, provider)
        except TranslationError as exc:
            if cancel.is_set():
                return
            logger.warning(
                "Translation failed job=%s attempts=%s",
                token,
                " | ".join(exc.attempts),
            )
            self._signals.translation_failed.emit(
                token,
                "请检查网络后重试，也可以在托盘菜单切换翻译服务。",
                ocr_result.text,
            )
            return
        except Exception:
            if cancel.is_set():
                return
            logger.exception("Unexpected translation error in job %s", token)
            self._signals.translation_failed.emit(
                token,
                "翻译服务暂时不可用，请稍后重试。",
                ocr_result.text,
            )
            return

        if cancel.is_set():
            return
        self._signals.translated.emit(
            token,
            ocr_result,
            translation,
            time.perf_counter() - started,
        )

    def _translate_only_worker(
        self,
        token: int,
        cancel: threading.Event,
        source: str,
        provider: str,
    ) -> None:
        if cancel.is_set():
            return
        started = time.perf_counter()
        try:
            translation = self.translator.translate(source, provider)
        except TranslationError as exc:
            if cancel.is_set():
                return
            logger.warning(
                "Retry translation failed job=%s attempts=%s",
                token,
                " | ".join(exc.attempts),
            )
            self._signals.translation_failed.emit(
                token,
                "请检查网络后重试，也可以在托盘菜单切换翻译服务。",
                source,
            )
            return
        except Exception:
            if cancel.is_set():
                return
            logger.exception("Unexpected retry translation error in job %s", token)
            self._signals.translation_failed.emit(
                token,
                "翻译服务暂时不可用，请稍后重试。",
                source,
            )
            return
        if cancel.is_set():
            return
        self._signals.translated.emit(
            token,
            None,
            translation,
            time.perf_counter() - started,
        )

    def _on_recognized(self, token: int, raw_result: object) -> None:
        if token != self._job_token or self._shutting_down:
            return
        card = self._result_card
        if card is None or not isinstance(raw_result, OcrResult):
            return
        self._last_source = raw_result.text
        try:
            card.show_translating(raw_result.text)
        except RuntimeError:
            self._result_card = None

    def _on_translated(
        self,
        token: int,
        raw_ocr: object,
        raw_translation: object,
        elapsed: float,
    ) -> None:
        if token != self._job_token or self._shutting_down:
            return
        card = self._result_card
        if card is None or not isinstance(raw_translation, TranslationResult):
            return
        if isinstance(raw_ocr, OcrResult):
            source = raw_ocr.text
            self._last_source = source
        else:
            source = self._last_source
        self._cancel_event = None
        try:
            card.show_success(
                source,
                raw_translation.text,
                raw_translation.provider_name,
                elapsed_seconds=elapsed,
            )
        except RuntimeError:
            self._result_card = None

    def _on_ocr_failed(self, token: int, badge: str, title: str, detail: str) -> None:
        if token != self._job_token or self._shutting_down:
            return
        card = self._result_card
        if card is None:
            return
        self._cancel_event = None
        try:
            card.show_error(title, detail, allow_retry=False, badge_text=badge)
        except RuntimeError:
            self._result_card = None

    def _on_translation_failed(self, token: int, detail: str, source: str) -> None:
        if token != self._job_token or self._shutting_down:
            return
        card = self._result_card
        if card is None:
            return
        self._last_source = source
        self._cancel_event = None
        try:
            card.show_error(
                "暂时没有翻译成功",
                detail,
                source=source,
                allow_retry=True,
            )
        except RuntimeError:
            self._result_card = None

    def _on_retry_requested(self) -> None:
        if self._shutting_down or self._result_card is None or not self._last_source:
            return
        card = self._result_card
        self._start_translate_only_job(self._last_source)
        try:
            card.show_translating(self._last_source)
        except RuntimeError:
            self._result_card = None

    # ------------------------------------------------------- second instance
    def handle_second_instance(self, message: str) -> None:
        if self._shutting_down:
            return
        if message == "capture":
            self._schedule_capture(30)
        elif message == "show":
            if self._game_active:
                self.show_help()
                self._notify(
                    "游戏运行时，翻译已暂停",
                    "退出游戏后会为你打开使用说明并恢复框选翻译。",
                    ms=4200,
                )
            else:
                self.show_help()
                self._notify(
                    "你好，世界已在后台运行",
                    "按鼠标上侧键框选英文；这里已为你打开使用说明。",
                )
