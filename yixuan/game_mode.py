from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .logging_setup import get_logger
from .winutil import ForegroundWindowInfo, get_foreground_window_info

logger = get_logger()


@dataclass(frozen=True)
class GameWindow:
    """A foreground window that is very likely an actively played game."""

    hwnd: int
    process_name: str
    executable_path: str
    window_class: str

    @property
    def display_name(self) -> str:
        return self.process_name or self.window_class or "未知游戏"


# Full-screen browser videos, presentations, editors, meetings and ordinary
# Windows surfaces must not pause translation. Process names are compared in
# lower case. Explicit game signals are checked after this exclusion list so a
# launcher executable can never be mistaken for a game merely by its folder.
_NON_GAME_PROCESSES = frozenset(
    {
        # Browsers
        "chrome.exe",
        "msedge.exe",
        "firefox.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "arc.exe",
        "chromium.exe",
        "iexplore.exe",
        "360chrome.exe",
        "qqbrowser.exe",
        "sogouexplorer.exe",
        # Windows shell and system surfaces
        "explorer.exe",
        "progman.exe",
        "dwm.exe",
        "logonui.exe",
        "lockapp.exe",
        "applicationframehost.exe",
        "systemsettings.exe",
        "taskmgr.exe",
        "control.exe",
        "searchhost.exe",
        "searchapp.exe",
        "shellexperiencehost.exe",
        "startmenuexperiencehost.exe",
        # Office, document and note apps
        "winword.exe",
        "excel.exe",
        "powerpnt.exe",
        "onenote.exe",
        "outlook.exe",
        "wps.exe",
        "et.exe",
        "wpp.exe",
        "acrord32.exe",
        "acrobat.exe",
        "sumatrapdf.exe",
        "notepad.exe",
        "notepad++.exe",
        # Editors and developer tools
        "code.exe",
        "code-insiders.exe",
        "cursor.exe",
        "sublime_text.exe",
        "devenv.exe",
        "idea64.exe",
        "pycharm64.exe",
        "webstorm64.exe",
        "windowsterminal.exe",
        "wt.exe",
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        # Communication and meetings
        "wechat.exe",
        "weixin.exe",
        "qq.exe",
        "qqnt.exe",
        "wxwork.exe",
        "dingtalk.exe",
        "feishu.exe",
        "lark.exe",
        "zoom.exe",
        "teams.exe",
        "ms-teams.exe",
        "wemeetapp.exe",
        "tencentmeeting.exe",
        "telegram.exe",
        "discord.exe",
        # Media players
        "vlc.exe",
        "mpv.exe",
        "potplayermini.exe",
        "potplayermini64.exe",
        "wmplayer.exe",
        "cloudmusic.exe",
        "microsoft.photos.exe",
        "photos.exe",
        "video.ui.exe",
        "music.ui.exe",
        # Screen capture, remote desktop and virtual-machine windows
        "obs.exe",
        "obs32.exe",
        "obs64.exe",
        "streamlabs.exe",
        "mstsc.exe",
        "vmware-vmx.exe",
        "vmplayer.exe",
        "virtualboxvm.exe",
        # PDF and creative-work canvases can also cover a whole monitor
        "foxitpdfreader.exe",
        "foxitreader.exe",
        "foxitphantompdf.exe",
        "irfanview.exe",
        "irfanview64.exe",
        "photoshop.exe",
        "illustrator.exe",
        # Game launchers themselves are ordinary desktop apps when focused
        "steam.exe",
        "steamwebhelper.exe",
        "epicgameslauncher.exe",
        "wegame.exe",
        "riotclientservices.exe",
        "riotclientux.exe",
        "battle.net.exe",
        "galaxyclient.exe",
        "eadesktop.exe",
        "origin.exe",
        "ubisoftconnect.exe",
        # Translation tool itself
        "你好，世界.exe",
        "yixuan.exe",
    }
)

_NON_GAME_WINDOW_CLASSES = frozenset(
    {
        "progman",
        "workerw",
        "shell_traywnd",
        "shell_dll_defview",
        "multitaskingviewframe",
        "foregroundstaging",
        "applicationframewindow",
        "windows.ui.core.corewindow",
        "chrome_widgetwin_0",
        "chrome_widgetwin_1",
        "mozillaWindowClass".casefold(),
        "cabinetwclass",
        "notepad",
        "opusapp",
        "pptframeclass",
        "xlmain",
        "acroviewa",
        "acroviewr",
        "sunavenwndclass",
    }
)

# These executables are game clients whose names are stable even when the
# user installed the game outside a standard launcher folder.
_GAME_PROCESSES = frozenset(
    {
        "valorant.exe",
        "valorant-win64-shipping.exe",
        "league of legends.exe",
        "genshinimpact.exe",
        "yuanshen.exe",
        "starrail.exe",
        "zenlesszonezero.exe",
        "cs2.exe",
        "csgo.exe",
        "dota2.exe",
        "overwatch.exe",
        "r5apex.exe",
        "fortniteclient-win64-shipping.exe",
        "gta5.exe",
        "rdr2.exe",
        "cyberpunk2077.exe",
        "eldenring.exe",
        "minecraft.windows.exe",
        "minecraftlauncher.exe",
        "robloxplayerbeta.exe",
        "wow.exe",
        "hearthstone.exe",
        "diablo iv.exe",
    }
)

_GAME_PATH_MARKERS = (
    "\\steamapps\\common\\",
    "\\steamapps\\workshop\\",
    "\\epic games\\",
    "\\wegameapps\\",
    "\\riot games\\",
    "\\battle.net\\",
    "\\xboxgames\\",
    "\\gog games\\",
    "\\gog galaxy\\games\\",
    "\\ubisoft game launcher\\games\\",
    "\\ea games\\",
    "\\origin games\\",
    "\\microsoft games\\",
    "\\rockstar games\\",
    "\\itch\\apps\\",
    "\\amazon games\\",
)

# Engine window classes are a strong signal for games even in windowed mode.
# Unreal, Unity and SDL/GLFW are also used by a handful of non-game apps, but
# pausing the side button for them is safer than injecting a side button into
# an interactive 3D application. Browser/Office/meeting whitelists above still
# win when a process happens to use a Chromium/CEF window class.
_GAME_WINDOW_CLASS_MARKERS = (
    "unitywndclass",
    "unrealwindow",
    "sdl_app",
    "glfw30",
    "glfw31",
    "riotwindowclass",
    "ciwindow",
    "valve001",
    "source2",
    "lwjgl",
)


def _normalise_path(path: str) -> str:
    return path.replace("/", "\\").casefold()


def is_game_window(info: ForegroundWindowInfo | None) -> bool:
    """Return True when the foreground window should trigger game protection.

    The classifier is intentionally conservative. Only the foreground window
    is considered, so an idle game in the background, a browser playing a
    full-screen video, or a presentation never pauses translation.
    """

    if info is None or not info.hwnd:
        return False

    process = (info.process_name or "").strip().casefold()
    window_class = (info.window_class or "").strip().casefold()
    executable_path = _normalise_path(info.executable_path or "")

    if process in _NON_GAME_PROCESSES:
        return False

    if process in _GAME_PROCESSES:
        return True

    if any(marker in executable_path for marker in _GAME_PATH_MARKERS):
        return True

    if any(marker in window_class for marker in _GAME_WINDOW_CLASS_MARKERS):
        return True

    if window_class in _NON_GAME_WINDOW_CLASSES:
        return False

    # Unknown full-screen windows are treated as games. Together with the
    # path/class/name checks above this covers exclusive full-screen, borderless
    # full-screen and most common windowed games without pausing normal desktop
    # programs.
    return bool(info.is_fullscreen)


class GameDetector:
    """Queries the current foreground window and returns a game when active."""

    def __init__(
        self,
        probe: Callable[[], ForegroundWindowInfo | None] | None = None,
        *,
        enabled: bool = True,
    ) -> None:
        self._probe = probe or get_foreground_window_info
        self._enabled = bool(enabled)

    @classmethod
    def disabled(cls) -> "GameDetector":
        return cls(probe=lambda: None, enabled=False)

    def current_game(self) -> GameWindow | None:
        if not self._enabled:
            return None
        try:
            info = self._probe()
        except Exception:
            # A transient access-denied or a window disappearing between two
            # Win32 calls must never crash the tray timer or pause translation.
            logger.debug("Unable to inspect foreground window for game mode", exc_info=True)
            return None
        if not is_game_window(info):
            return None
        assert info is not None
        return GameWindow(
            hwnd=info.hwnd,
            process_name=info.process_name,
            executable_path=info.executable_path,
            window_class=info.window_class,
        )
