from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yixuan import winutil


class StartupCommandTests(unittest.TestCase):
    def test_frozen_executable_uses_itself_in_background_mode(self) -> None:
        exe = Path(tempfile.gettempdir()) / "YiXuan Test" / "YiXuan.exe"
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(sys, "executable", str(exe)),
        ):
            self.assertEqual(
                winutil.startup_command(),
                f'"{exe.resolve()}" --background',
            )

    def test_source_launch_prefers_pythonw_and_quotes_paths(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "Yi Xuan"
            module_file = root / "yixuan" / "winutil.py"
            module_file.parent.mkdir(parents=True)
            python_exe = root / ".venv" / "Scripts" / "python.exe"
            python_exe.parent.mkdir(parents=True)
            python_exe.touch()
            pythonw = python_exe.with_name("pythonw.exe")
            pythonw.touch()
            with (
                mock.patch.object(sys, "frozen", False, create=True),
                mock.patch.object(sys, "executable", str(python_exe)),
                mock.patch.object(winutil, "__file__", str(module_file)),
            ):
                self.assertEqual(
                    winutil.startup_command(),
                    f'"{pythonw.resolve()}" "{root / "main.py"}" --background',
                )

    def test_source_launch_falls_back_to_console_interpreter(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            module_file = root / "yixuan" / "winutil.py"
            module_file.parent.mkdir(parents=True)
            python_exe = root / ".venv" / "Scripts" / "python.exe"
            python_exe.parent.mkdir(parents=True)
            python_exe.touch()
            with (
                mock.patch.object(sys, "frozen", False, create=True),
                mock.patch.object(sys, "executable", str(python_exe)),
                mock.patch.object(winutil, "__file__", str(module_file)),
            ):
                self.assertEqual(
                    winutil.startup_command(),
                    f'"{python_exe.resolve()}" "{root / "main.py"}" --background',
                )


class FullscreenRectTests(unittest.TestCase):
    def test_rect_matching_monitor_is_fullscreen(self) -> None:
        monitor = (0, 0, 1920, 1080)
        self.assertTrue(winutil.rect_covers_monitor(monitor, monitor))
        self.assertTrue(
            winutil.rect_covers_monitor((1, -2, 1919, 1079), monitor)
        )

    def test_maximised_or_windowed_rect_is_not_fullscreen(self) -> None:
        monitor = (0, 0, 1920, 1080)
        self.assertFalse(
            winutil.rect_covers_monitor((-8, -8, 1928, 1088), monitor)
        )
        self.assertFalse(
            winutil.rect_covers_monitor((0, 0, 1920, 1040), monitor)
        )

    def test_negative_coordinate_secondary_monitor_is_supported(self) -> None:
        monitor = (-2560, 0, 0, 1440)
        self.assertTrue(
            winutil.rect_covers_monitor(monitor, monitor)
        )
        self.assertFalse(
            winutil.rect_covers_monitor((0, 0, 2560, 1440), monitor)
        )

    def test_missing_rectangles_are_not_fullscreen(self) -> None:
        self.assertFalse(winutil.rect_covers_monitor(None, (0, 0, 1920, 1080)))
        self.assertFalse(winutil.rect_covers_monitor((0, 0, 1920, 1080), None))


if __name__ == "__main__":
    unittest.main()
