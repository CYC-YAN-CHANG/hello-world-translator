from __future__ import annotations

import ctypes
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication

from yixuan import mouse_hook as mouse_module
from yixuan.mouse_hook import (
    MouseHook,
    WM_LBUTTONDOWN,
    WM_XBUTTONDOWN,
    XBUTTON1,
    XBUTTON2,
)


class MouseHookUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hook = MouseHook()
        self.calls: dict[str, list] = {"triggered": [], "bound": [], "clicked": []}
        self.hook.triggered.connect(self.calls["triggered"].append)
        self.hook.bound.connect(self.calls["bound"].append)
        self.hook.clicked.connect(lambda x, y, m: self.calls["clicked"].append((x, y, m)))

    def _x_event(self, button: int, *, down: bool = True) -> int:
        info = mouse_module._MSLLHOOKSTRUCT()
        info.mouseData = int(button) << 16
        message = WM_XBUTTONDOWN if down else mouse_module.WM_XBUTTONUP
        return self.hook._hook_proc(0, message, ctypes.addressof(info))

    def test_trigger_matching_modes(self) -> None:
        self.assertTrue(self.hook._button_matches(XBUTTON2))
        self.assertFalse(self.hook._button_matches(XBUTTON1))
        self.hook.set_trigger("xbutton1")
        self.assertTrue(self.hook._button_matches(XBUTTON1))
        self.assertFalse(self.hook._button_matches(XBUTTON2))
        self.hook.set_trigger("both")
        self.assertTrue(self.hook._button_matches(XBUTTON1))
        self.assertTrue(self.hook._button_matches(XBUTTON2))
        self.hook.set_trigger("invalid")
        self.assertEqual(self.hook._trigger, "xbutton2")

    def test_configured_side_button_is_consumed_and_emits_trigger(self) -> None:
        self.assertEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["triggered"], [XBUTTON2])

    def test_unconfigured_side_button_passes_through(self) -> None:
        self.assertNotEqual(self._x_event(XBUTTON1), 1)
        self.assertEqual(self.calls["triggered"], [])

    def test_disabled_hook_passes_side_button_through(self) -> None:
        self.hook.set_enabled(False)
        self.assertNotEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["triggered"], [])
        self.hook.set_enabled(True)
        self.assertEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["triggered"], [XBUTTON2])

    def test_rapid_second_press_is_consumed_but_debounced(self) -> None:
        with mock.patch.object(mouse_module.time, "monotonic", return_value=100.0):
            self.assertEqual(self._x_event(XBUTTON2), 1)
            self.assertEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["triggered"], [XBUTTON2])
        with mock.patch.object(mouse_module.time, "monotonic", return_value=100.33):
            self.assertEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["triggered"], [XBUTTON2, XBUTTON2])

    def test_binding_captures_next_side_button_without_triggering(self) -> None:
        self.hook.begin_binding(2.0)
        self.assertTrue(self.hook.is_binding)
        self.assertEqual(self._x_event(XBUTTON1), 1)
        self.assertFalse(self.hook.is_binding)
        self.assertEqual(self.calls["bound"], [XBUTTON1])
        self.assertEqual(self.calls["triggered"], [])

    def test_stale_binding_press_is_swallowed_once(self) -> None:
        self.hook._binding = True
        self.hook._binding_until = time.monotonic() - 1.0
        self.assertEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["bound"], [])
        self.assertEqual(self.calls["triggered"], [])
        self.assertFalse(self.hook._binding)
        self.assertEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["triggered"], [XBUTTON2])

    def test_cancel_binding_restores_normal_trigger(self) -> None:
        self.hook.begin_binding(2.0)
        self.hook.cancel_binding()
        self.assertEqual(self._x_event(XBUTTON2), 1)
        self.assertEqual(self.calls["bound"], [])
        self.assertEqual(self.calls["triggered"], [XBUTTON2])

    def test_click_position_and_message_are_forwarded(self) -> None:
        info = mouse_module._MSLLHOOKSTRUCT()
        info.pt.x = 321
        info.pt.y = 654
        result = self.hook._hook_proc(0, WM_LBUTTONDOWN, ctypes.addressof(info))
        self.assertNotEqual(result, 1)
        self.assertEqual(self.calls["clicked"], [(321, 654, WM_LBUTTONDOWN)])


class RealMouseHookTests(unittest.TestCase):
    def test_real_hook_starts_captures_rebinds_and_stops_cleanly(self) -> None:
        app = QCoreApplication.instance() or QCoreApplication([])
        hook = MouseHook(trigger="xbutton2", enabled=True)
        events: dict[str, list] = {"triggered": [], "bound": []}
        hook.triggered.connect(events["triggered"].append)
        hook.bound.connect(events["bound"].append)
        try:
            hook.start()
            self.assertTrue(hook.is_running, "low-level mouse hook did not install")
            thread = hook._thread
            self.assertIsNotNone(thread)

            user32 = mouse_module.user32
            user32.mouse_event.argtypes = [
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
                ctypes.c_size_t,
            ]
            user32.mouse_event.restype = ctypes.wintypes.BOOL
            # SendInput-style low-word button selector is accepted by mouse_event here;
            # the hook receives it in the high word of mouseData as documented.
            user32.mouse_event(0x0080, 0, 0, XBUTTON2, 0)
            user32.mouse_event(0x0100, 0, 0, XBUTTON2, 0)
            deadline = time.monotonic() + 1.5
            while not events["triggered"] and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            self.assertEqual(events["triggered"], [XBUTTON2])

            hook.begin_binding(2.0)
            user32.mouse_event(0x0080, 0, 0, XBUTTON1, 0)
            user32.mouse_event(0x0100, 0, 0, XBUTTON1, 0)
            deadline = time.monotonic() + 1.5
            while not events["bound"] and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            self.assertEqual(events["bound"], [XBUTTON1])
        finally:
            hook.stop()
        self.assertIsNotNone(thread)
        self.assertFalse(thread.is_alive(), "hook thread still alive after stop")
        self.assertFalse(hook.is_running)
        self.assertIsNone(hook._hook_handle)


if __name__ == "__main__":
    unittest.main()
