from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from PySide6.QtCore import QObject, Signal

from .logging_setup import get_logger
from .winutil import LRESULT, ULONG_PTR

logger = get_logger()

WH_MOUSE_LL = 14
WM_QUIT = 0x0012
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
XBUTTON1 = 0x0001
XBUTTON2 = 0x0002

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int,
    HOOKPROC,
    ctypes.c_void_p,
    wintypes.DWORD,
]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [
    ctypes.c_void_p,
    ctypes.c_int,
    WPARAM,
    LPARAM,
]
user32.CallNextHookEx.restype = LRESULT
user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostThreadMessageW.argtypes = [
    wintypes.DWORD,
    wintypes.UINT,
    WPARAM,
    LPARAM,
]
user32.PostThreadMessageW.restype = wintypes.BOOL
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = ctypes.c_void_p
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD


class MouseHook(QObject):
    """Low-level Windows mouse hook running in its own message-loop thread."""

    triggered = Signal(int)
    bound = Signal(int)
    clicked = Signal(int, int, int)
    failed = Signal(str)

    def __init__(self, trigger: str = "xbutton2", enabled: bool = True) -> None:
        super().__init__()
        self._trigger = trigger
        self._enabled = enabled
        self._binding = False
        self._binding_until = 0.0
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hook_handle: int | None = None
        self._proc_ref = HOOKPROC(self._hook_proc)
        self._last_trigger = 0.0
        self._lock = threading.Lock()
        self._ready_event = threading.Event()

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread and thread.is_alive() and self._hook_handle)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._message_loop,
            name="YiXuanMouseHook",
            daemon=True,
        )
        self._thread.start()
        # Make start/stop deterministic even if the app exits immediately.
        if not self._ready_event.wait(timeout=1.5):
            logger.error("Timed out while starting global mouse hook")

    def stop(self) -> None:
        thread = self._thread
        if thread and thread.is_alive():
            self._ready_event.wait(timeout=1.2)
            thread_id = self._thread_id
            if thread_id:
                user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            thread.join(timeout=2.0)
            if thread.is_alive() and self._thread_id:
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
                thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = 0

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def set_trigger(self, trigger: str) -> None:
        if trigger not in {"xbutton1", "xbutton2", "both"}:
            trigger = "xbutton2"
        self._trigger = trigger

    def begin_binding(self, timeout_seconds: float = 12.0) -> None:
        self._binding_until = time.monotonic() + max(1.0, timeout_seconds)
        self._binding = True

    def cancel_binding(self) -> None:
        self._binding = False
        self._binding_until = 0.0

    @property
    def is_binding(self) -> bool:
        if self._binding and time.monotonic() > self._binding_until:
            self._binding = False
            self._binding_until = 0.0
        return self._binding

    def _message_loop(self) -> None:
        self._thread_id = int(kernel32.GetCurrentThreadId())
        module = kernel32.GetModuleHandleW(None)
        hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc_ref, module, 0)
        if not hook:
            error_code = ctypes.get_last_error()
            message = f"无法安装全局鼠标监听（Windows 错误 {error_code}）"
            logger.error(message)
            self._ready_event.set()
            self.failed.emit(message)
            return

        self._hook_handle = int(hook)
        self._ready_event.set()
        logger.info("Global mouse hook installed")
        msg = wintypes.MSG()
        try:
            while True:
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if self._hook_handle:
                user32.UnhookWindowsHookEx(ctypes.c_void_p(self._hook_handle))
            self._hook_handle = None
            self._thread_id = 0
            logger.info("Global mouse hook stopped")

    def _hook_proc(self, n_code: int, w_param: int, l_param: int) -> int:
        try:
            if n_code >= 0:
                message = w_param & 0xFFFF
                if message == WM_XBUTTONDOWN:
                    info = ctypes.cast(
                        l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)
                    ).contents
                    button = (int(info.mouseData) >> 16) & 0xFFFF
                    if button in (XBUTTON1, XBUTTON2):
                        now = time.monotonic()
                        binding = self._binding
                        if binding and now <= self._binding_until:
                            self._binding = False
                            self._binding_until = 0.0
                            self.bound.emit(button)
                            return 1
                        if binding:
                            # The binding window elapsed; swallow this stale
                            # press instead of accidentally opening capture.
                            self._binding = False
                            self._binding_until = 0.0
                            return 1
                        if self._enabled and self._button_matches(button):
                            if now - self._last_trigger >= 0.32:
                                self._last_trigger = now
                                self.triggered.emit(button)
                            # Always consume a configured side-button press so a
                            # browser/app does not navigate while translating.
                            return 1
                elif message in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN):
                    info = ctypes.cast(
                        l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)
                    ).contents
                    self.clicked.emit(int(info.pt.x), int(info.pt.y), message)
        except Exception:
            logger.exception("Unhandled exception in low-level mouse hook")
        return int(user32.CallNextHookEx(None, n_code, w_param, l_param))

    def _button_matches(self, button: int) -> bool:
        mode = self._trigger
        if mode == "both":
            return True
        if mode == "xbutton1":
            return button == XBUTTON1
        return button == XBUTTON2
