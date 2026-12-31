from __future__ import annotations

import unittest

from yixuan.game_mode import GameDetector, is_game_window
from yixuan.winutil import ForegroundWindowInfo


def window_info(
    *,
    hwnd: int = 101,
    process_name: str = "unknown.exe",
    executable_path: str = r"C:\Apps\Unknown\unknown.exe",
    window_class: str = "OrdinaryWindow",
    is_fullscreen: bool = False,
) -> ForegroundWindowInfo:
    return ForegroundWindowInfo(
        hwnd=hwnd,
        pid=4321,
        process_name=process_name,
        executable_path=executable_path,
        window_class=window_class,
        is_fullscreen=is_fullscreen,
    )


class GameWindowClassifierTests(unittest.TestCase):
    def test_unknown_fullscreen_window_is_detected_as_game(self) -> None:
        self.assertTrue(
            is_game_window(
                window_info(
                    process_name="MyAdventure.exe",
                    executable_path=r"D:\Games\MyAdventure\MyAdventure.exe",
                    window_class="MyGameWindow",
                    is_fullscreen=True,
                )
            )
        )

    def test_windowed_unknown_application_is_not_treated_as_game(self) -> None:
        self.assertFalse(
            is_game_window(
                window_info(
                    process_name="utility.exe",
                    executable_path=r"D:\Tools\utility\utility.exe",
                    window_class="UtilityWindow",
                    is_fullscreen=False,
                )
            )
        )

    def test_browser_fullscreen_video_is_not_treated_as_game(self) -> None:
        for process in (
            "chrome.exe",
            "msedge.exe",
            "firefox.exe",
            "brave.exe",
            "360chrome.exe",
        ):
            with self.subTest(process=process):
                self.assertFalse(
                    is_game_window(
                        window_info(
                            process_name=process,
                            executable_path=rf"C:\Program Files\Browser\{process}",
                            window_class="Chrome_WidgetWin_1",
                            is_fullscreen=True,
                        )
                    )
                )

    def test_office_explorer_and_meeting_fullscreen_are_excluded(self) -> None:
        for process in (
            "POWERPNT.EXE",
            "WINWORD.EXE",
            "explorer.exe",
            "wemeetapp.exe",
            "zoom.exe",
            "Code.exe",
        ):
            with self.subTest(process=process):
                self.assertFalse(
                    is_game_window(
                        window_info(
                            process_name=process,
                            executable_path=rf"C:\Program Files\Work\{process}",
                            window_class="SomeWindow",
                            is_fullscreen=True,
                        )
                    )
                )

    def test_media_remote_and_creative_fullscreen_are_excluded(self) -> None:
        for process in (
            "Microsoft.Photos.exe",
            "Video.UI.exe",
            "obs64.exe",
            "mstsc.exe",
            "VMware-vmx.exe",
            "foxitpdfreader.exe",
            "Photoshop.exe",
        ):
            with self.subTest(process=process):
                self.assertFalse(
                    is_game_window(
                        window_info(
                            process_name=process,
                            executable_path=f"C:/Program Files/Work/{process}",
                            window_class="SomeWindow",
                            is_fullscreen=True,
                        )
                    )
                )

    def test_known_game_install_path_is_detected_even_when_windowed(self) -> None:
        paths = (
            r"D:\SteamLibrary\steamapps\common\Example Game\example.exe",
            r"E:\Epic Games\ExampleGame\Binaries\Win64\example.exe",
            r"D:\WeGameApps\Example\example.exe",
            r"C:\Riot Games\Example\Game\example.exe",
        )
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue(
                    is_game_window(
                        window_info(
                            process_name="example.exe",
                            executable_path=path.replace("\\", "/").upper(),
                            window_class="OrdinaryWindow",
                            is_fullscreen=False,
                        )
                    )
                )

    def test_game_engine_window_class_is_detected_when_windowed(self) -> None:
        for window_class in (
            "UnityWndClass",
            "UnrealWindow",
            "SDL_app",
            "GLFW30",
            "RiotWindowClass",
        ):
            with self.subTest(window_class=window_class):
                self.assertTrue(
                    is_game_window(
                        window_info(
                            process_name="client.exe",
                            executable_path=r"D:\CustomGames\client.exe",
                            window_class=window_class,
                            is_fullscreen=False,
                        )
                    )
                )

    def test_known_game_executable_is_detected_without_fullscreen(self) -> None:
        for process in ("VALORANT.exe", "cs2.exe", "Minecraft.Windows.exe"):
            with self.subTest(process=process):
                self.assertTrue(
                    is_game_window(
                        window_info(
                            process_name=process,
                            executable_path=rf"X:\Elsewhere\{process}",
                            window_class="OrdinaryWindow",
                            is_fullscreen=False,
                        )
                    )
                )

    def test_game_launchers_are_not_mistaken_for_games(self) -> None:
        launchers = (
            (
                "EpicGamesLauncher.exe",
                r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win32\EpicGamesLauncher.exe",
            ),
            (
                "steam.exe",
                r"D:\SteamLibrary\steamapps\common\Steam\steam.exe",
            ),
            (
                "WeGame.exe",
                r"C:\Program Files (x86)\WeGameApps\WeGame\WeGame.exe",
            ),
        )
        for process, path in launchers:
            with self.subTest(process=process):
                self.assertFalse(
                    is_game_window(
                        window_info(
                            process_name=process,
                            executable_path=path,
                            window_class="Chrome_WidgetWin_1",
                            is_fullscreen=True,
                        )
                    )
                )

    def test_browser_engine_window_class_does_not_pause_non_browser_tools(self) -> None:
        self.assertFalse(
            is_game_window(
                window_info(
                    process_name="custom-desktop.exe",
                    executable_path=r"D:\Apps\custom-desktop.exe",
                    window_class="Chrome_WidgetWin_1",
                    is_fullscreen=True,
                )
            )
        )

    def test_translator_and_invalid_windows_are_never_games(self) -> None:
        self.assertFalse(
            is_game_window(
                window_info(
                    process_name="你好，世界.exe",
                    executable_path=r"D:\Apps\你好，世界\你好，世界.exe",
                    window_class="Qt51514QWindowIcon",
                    is_fullscreen=True,
                )
            )
        )
        self.assertFalse(is_game_window(None))
        self.assertFalse(is_game_window(window_info(hwnd=0, is_fullscreen=True)))


class GameDetectorTests(unittest.TestCase):
    def test_detector_returns_compact_game_window(self) -> None:
        info = window_info(
            process_name="ExampleGame.exe",
            executable_path=r"D:\SteamLibrary\steamapps\common\Example\ExampleGame.exe",
            window_class="UnityWndClass",
            is_fullscreen=True,
        )
        detector = GameDetector(probe=lambda: info)
        game = detector.current_game()
        self.assertIsNotNone(game)
        assert game is not None
        self.assertEqual(game.hwnd, info.hwnd)
        self.assertEqual(game.process_name, "ExampleGame.exe")
        self.assertEqual(game.display_name, "ExampleGame.exe")

    def test_detector_returns_none_for_ordinary_window(self) -> None:
        detector = GameDetector(probe=lambda: window_info(is_fullscreen=False))
        self.assertIsNone(detector.current_game())

    def test_detector_absorbs_transient_probe_errors(self) -> None:
        def broken_probe():
            raise OSError("window disappeared")

        detector = GameDetector(probe=broken_probe)
        self.assertIsNone(detector.current_game())

    def test_disabled_detector_does_not_call_probe(self) -> None:
        calls: list[bool] = []

        def probe():
            calls.append(True)
            return window_info(is_fullscreen=True)

        detector = GameDetector(probe=probe, enabled=False)
        self.assertIsNone(detector.current_game())
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
