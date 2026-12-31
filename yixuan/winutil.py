from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from .logging_setup import get_logger

logger = get_logger()

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t


@dataclass(frozen=True)
class ForegroundWindowInfo:
    """Best-effort snapshot of the current foreground window."""

    hwnd: int
    pid: int
    process_name: str
    executable_path: str
    window_class: str
    client_rect: tuple[int, int, int, int] | None = None
    monitor_rect: tuple[int, int, int, int] | None = None
    is_fullscreen: bool = False


@dataclass(frozen=True)
class PhysicalMonitor:
    name: str
    left: int
    top: int
    right: int
    bottom: int
    primary: bool

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def as_mss_region(self) -> dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
        }


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    wintypes.HMONITOR,
    wintypes.HDC,
    ctypes.POINTER(_RECT),
    wintypes.LPARAM,
)

user32.EnumDisplayMonitors.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(_RECT),
    _MONITORENUMPROC,
    wintypes.LPARAM,
]
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [_POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
user32.ClientToScreen.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetFocus.argtypes = [wintypes.HWND]
user32.SetFocus.restype = wintypes.HWND
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD


def enable_dpi_awareness() -> None:
    """Use physical pixels consistently for capture, hooks and Qt overlay geometry."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        if fn(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        if shcore.SetProcessDpiAwareness(2) == 0:
            return
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def get_physical_monitors() -> list[PhysicalMonitor]:
    monitors: list[PhysicalMonitor] = []

    def callback(hmonitor, _hdc, _rect, _data):
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            monitors.append(
                PhysicalMonitor(
                    name=info.szDevice,
                    left=int(info.rcMonitor.left),
                    top=int(info.rcMonitor.top),
                    right=int(info.rcMonitor.right),
                    bottom=int(info.rcMonitor.bottom),
                    primary=bool(info.dwFlags & 1),
                )
            )
        return True

    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(callback), 0)
    return monitors


def get_cursor_position_physical() -> tuple[int, int]:
    point = _POINT()
    if user32.GetCursorPos(ctypes.byref(point)):
        return int(point.x), int(point.y)
    return 0, 0


def get_foreground_hwnd() -> int:
    hwnd = user32.GetForegroundWindow()
    return int(hwnd or 0)


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MONITOR_DEFAULTTONEAREST = 2
_FULLSCREEN_TOLERANCE = 3


def _client_rect_in_screen(hwnd: int) -> tuple[int, int, int, int] | None:
    rect = _RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    top_left = _POINT(rect.left, rect.top)
    bottom_right = _POINT(rect.right, rect.bottom)
    if not user32.ClientToScreen(hwnd, ctypes.byref(top_left)):
        return None
    if not user32.ClientToScreen(hwnd, ctypes.byref(bottom_right)):
        return None
    result = (
        int(top_left.x),
        int(top_left.y),
        int(bottom_right.x),
        int(bottom_right.y),
    )
    if result[2] <= result[0] or result[3] <= result[1]:
        return None
    return result


def _monitor_rect_for_window(hwnd: int) -> tuple[int, int, int, int] | None:
    monitor = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
    if not monitor:
        return None
    info = _MONITORINFOEXW()
    info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    return (
        int(info.rcMonitor.left),
        int(info.rcMonitor.top),
        int(info.rcMonitor.right),
        int(info.rcMonitor.bottom),
    )


def rect_covers_monitor(
    rect: tuple[int, int, int, int] | None,
    monitor: tuple[int, int, int, int] | None,
    *,
    tolerance: int = _FULLSCREEN_TOLERANCE,
) -> bool:
    """Check whether a client rectangle fills its monitor (fullscreen/borderless)."""

    if rect is None or monitor is None:
        return False
    return all(
        abs(int(a) - int(b)) <= tolerance for a, b in zip(rect, monitor, strict=True)
    )


def _process_image_path(pid: int) -> str:
    if pid <= 0:
        return ""
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        ):
            return ""
        return str(buffer.value)
    finally:
        kernel32.CloseHandle(handle)


def _window_class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    length = int(user32.GetClassNameW(hwnd, buffer, len(buffer)))
    if length <= 0:
        return ""
    return str(buffer.value)


def get_foreground_window_info() -> ForegroundWindowInfo | None:
    """Return process, class and fullscreen state for the foreground window.

    The function avoids raising for ordinary Win32 failures: a window can
    disappear between calls while Alt+Tab is held, and the game-mode timer
    must remain resilient in that case.
    """

    hwnd = get_foreground_hwnd()
    if not hwnd:
        return None

    pid_value = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_value))
    pid = int(pid_value.value)
    executable_path = _process_image_path(pid)
    process_name = Path(executable_path).name if executable_path else ""
    window_class = _window_class_name(hwnd)
    client_rect = _client_rect_in_screen(hwnd)
    monitor_rect = _monitor_rect_for_window(hwnd)
    is_fullscreen = rect_covers_monitor(client_rect, monitor_rect)
    return ForegroundWindowInfo(
        hwnd=hwnd,
        pid=pid,
        process_name=process_name,
        executable_path=executable_path,
        window_class=window_class,
        client_rect=client_rect,
        monitor_rect=monitor_rect,
        is_fullscreen=is_fullscreen,
    )


def get_root_hwnd_at(x: int, y: int) -> int:
    hwnd = user32.WindowFromPoint(_POINT(int(x), int(y)))
    if not hwnd:
        return 0
    root = user32.GetAncestor(hwnd, 2)  # GA_ROOT
    return int(root or hwnd or 0)


def is_point_in_window_root(x: int, y: int, root_hwnd: int) -> bool:
    return root_hwnd != 0 and get_root_hwnd_at(x, y) == int(root_hwnd)


def force_foreground(hwnd: int) -> bool:
    """Best-effort foreground activation for a tray-triggered tool window."""
    if not hwnd:
        return False
    try:
        target = int(hwnd)
        current_thread = int(kernel32.GetCurrentThreadId())
        foreground = int(user32.GetForegroundWindow() or 0)
        foreground_thread = 0
        target_thread = 0
        if foreground:
            foreground_thread = int(
                user32.GetWindowThreadProcessId(foreground, None) or 0
            )
        target_thread = int(user32.GetWindowThreadProcessId(target, None) or 0)

        attached: list[int] = []
        for thread_id in {foreground_thread, target_thread}:
            if thread_id and thread_id != current_thread:
                if user32.AttachThreadInput(current_thread, thread_id, True):
                    attached.append(thread_id)
        try:
            user32.ShowWindow(target, 5)  # SW_SHOW
            user32.BringWindowToTop(target)
            user32.SetForegroundWindow(target)
            user32.SetFocus(target)
        finally:
            for thread_id in attached:
                user32.AttachThreadInput(current_thread, thread_id, False)
        return int(user32.GetForegroundWindow() or 0) == target
    except OSError:
        return False


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}" --background'
    project_root = Path(__file__).resolve().parents[1]
    main_py = project_root / "main.py"
    python_exe = Path(sys.executable).resolve()
    pythonw = python_exe.with_name("pythonw.exe")
    if pythonw.exists():
        python_exe = pythonw
    return f'"{python_exe}" "{main_py}" --background'


def is_autostart_enabled() -> bool:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            winreg.QueryValueEx(key, "YiXuan")
            return True
    except (FileNotFoundError, OSError):
        return False


def set_autostart(enabled: bool) -> bool:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                winreg.SetValueEx(key, "YiXuan", 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(key, "YiXuan")
                except FileNotFoundError:
                    pass
        return is_autostart_enabled() == enabled
    except OSError as exc:
        logger.exception("Failed to update autostart: %s", exc)
        return False


def sync_autostart(enabled: bool) -> bool:
    """Keep the Run registry value aligned with the user's saved setting."""
    if not enabled:
        return set_autostart(False) if is_autostart_enabled() else True
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            current, _ = winreg.QueryValueEx(key, "YiXuan")
        if str(current) == startup_command():
            return True
    except (FileNotFoundError, OSError):
        pass
    return set_autostart(True)
