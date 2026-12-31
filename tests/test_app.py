from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image
from PySide6.QtCore import QObject, QRect, Signal
from PySide6.QtWidgets import QApplication

from tests.qt_support import ensure_qt_app
from yixuan.app import DesktopTranslator, SingleInstance
from yixuan.capture import SelectionResult
from yixuan.config import ConfigStore
from yixuan.game_mode import GameWindow
from yixuan.ocr_engine import NoEnglishError, NoTextError, OcrEngineError, OcrResult
from yixuan.translator import TranslationError, TranslationResult


class FakeHook(QObject):
    triggered = Signal(int)
    bound = Signal(int)
    clicked = Signal(int, int, int)
    failed = Signal(str)

    def __init__(self, trigger: str = "xbutton2", enabled: bool = True) -> None:
        super().__init__()
        self.trigger = trigger
        self.enabled = enabled
        self.binding = False
        self.binding_timeout = 0.0
        self.start_calls = 0
        self.stop_calls = 0
        self.cancel_binding_calls = 0
        self.enabled_calls: list[bool] = []
        self.trigger_calls: list[str] = []

    @property
    def is_binding(self) -> bool:
        return self.binding

    def start(self) -> None:
        self.start_calls += 1

    def stop(self) -> None:
        self.stop_calls += 1

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self.enabled_calls.append(bool(enabled))

    def set_trigger(self, trigger: str) -> None:
        self.trigger = trigger
        self.trigger_calls.append(trigger)

    def begin_binding(self, timeout_seconds: float = 12.0) -> None:
        self.binding = True
        self.binding_timeout = timeout_seconds

    def cancel_binding(self) -> None:
        self.binding = False
        self.binding_timeout = 0.0
        self.cancel_binding_calls += 1

    def simulate_bound(self, button: int = 1) -> None:
        self.binding = False
        self.bound.emit(button)


class FakeCapture(QObject):
    selection_made = Signal(object)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._active = False
        self.start_calls = 0
        self.cancel_calls = 0
        self.close_calls = 0

    @property
    def is_active(self) -> bool:
        return self._active

    def start(self) -> None:
        self.start_calls += 1
        self._active = True

    def cancel(self) -> None:
        if not self._active:
            return
        self._active = False
        self.cancel_calls += 1
        self.cancelled.emit()

    def close(self) -> None:
        self.close_calls += 1
        self._active = False


class FakeOCR:
    def __init__(self) -> None:
        self.calls: list[Image.Image] = []
        self.error: Exception | None = None
        self.result = OcrResult(
            text="Hello world",
            lines=("Hello world",),
            confidence=0.98,
            elapsed_seconds=0.01,
        )
        self.entered = threading.Event()
        self.release: threading.Event | None = None

    def warm_up(self) -> None:
        pass

    def recognize(self, crop: Image.Image) -> OcrResult:
        self.calls.append(crop)
        self.entered.set()
        if self.release is not None and not self.release.wait(3.0):
            raise OcrEngineError("test gate timed out")
        if self.error is not None:
            raise self.error
        return self.result


class FakeTranslator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.outcomes: list[Exception | TranslationResult] = []
        self.entered = threading.Event()
        self.release: threading.Event | None = None

    def translate(self, text: str, provider: str = "auto") -> TranslationResult:
        self.calls.append((text, provider))
        self.entered.set()
        if self.release is not None and not self.release.wait(3.0):
            raise TranslationError("test gate timed out", ["gate"])
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return TranslationResult(
            text="你好，世界",
            provider_key="bing",
            provider_name="微软 Bing",
        )


class FakeGameDetector:
    def __init__(self) -> None:
        self.game: GameWindow | None = None
        self.calls = 0
        self.error: Exception | None = None

    def current_game(self) -> GameWindow | None:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.game


def sample_game(name: str = "ExampleGame.exe") -> GameWindow:
    return GameWindow(
        hwnd=9876,
        process_name=name,
        executable_path=rf"D:\SteamLibrary\steamapps\common\Example\{name}",
        window_class="UnityWndClass",
    )


class DesktopTranslatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="yixuan-test-")
        self.addCleanup(self.temp_dir.cleanup)
        self.config_path = Path(self.temp_dir.name) / "config.json"
        self.store = ConfigStore(self.config_path)
        self.store.load()
        self.created: list[DesktopTranslator] = []

    def tearDown(self) -> None:
        for controller in reversed(self.created):
            try:
                controller.shutdown()
            except RuntimeError:
                pass
        self.app.processEvents()

    def make_controller(
        self,
        *,
        ocr: FakeOCR | None = None,
        translator: FakeTranslator | None = None,
        game_detector: FakeGameDetector | None = None,
        with_tray: bool = False,
    ) -> tuple[DesktopTranslator, FakeHook, FakeCapture, FakeOCR, FakeTranslator]:
        hook = FakeHook()
        capture = FakeCapture()
        fake_ocr = ocr or FakeOCR()
        fake_translator = translator or FakeTranslator()
        controller = DesktopTranslator(
            config_store=self.store,
            translator=fake_translator,
            ocr=fake_ocr,
            hook=hook,
            capture_controller=capture,
            manage_autostart=False,
            with_tray=with_tray,
            game_detector=game_detector,
        )
        self.created.append(controller)
        return controller, hook, capture, fake_ocr, fake_translator

    def wait_until(self, predicate, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.app.processEvents()
        self.fail("condition was not met before timeout")

    @staticmethod
    def selection(color: str = "white") -> SelectionResult:
        return SelectionResult(
            crop=Image.new("RGB", (180, 44), color),
            logical_rect=QRect(240, 180, 180, 44),
            physical_rect=(300, 225, 180, 44),
            screen_name="DISPLAY1",
        )

    def test_constructor_connects_all_hook_signals_and_hook_failure_is_reported(self) -> None:
        controller, hook, _capture, _ocr, _translator = self.make_controller()
        with patch.object(controller, "_notify") as notify:
            hook.failed.emit("Windows 错误 5")
        self.app.processEvents()
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[0], "鼠标侧键监听没有启动")

    def test_full_pipeline_moves_through_loading_translating_and_success(self) -> None:
        ocr = FakeOCR()
        ocr.release = threading.Event()
        self.addCleanup(ocr.release.set)
        translator = FakeTranslator()
        translator.release = threading.Event()
        self.addCleanup(translator.release.set)
        controller, _hook, capture, _ocr, _translator = self.make_controller(
            ocr=ocr, translator=translator
        )

        capture._active = False
        capture.selection_made.emit(self.selection())
        self.assertTrue(ocr.entered.wait(2.0), "OCR worker never started")
        self.wait_until(lambda: controller._result_card is not None)
        card = controller._result_card
        self.assertIsNotNone(card)
        self.assertEqual(card._mode, "loading")
        self.assertEqual(card.badge.text(), "正在识别")

        ocr.release.set()
        self.assertTrue(translator.entered.wait(2.0), "translator worker never started")
        self.wait_until(lambda: card._mode == "translating")
        self.assertEqual(card.badge.text(), "正在翻译")
        self.assertEqual(card.source_view.toPlainText(), "Hello world")
        self.assertEqual(translator.calls, [("Hello world", "auto")])

        translator.release.set()
        self.wait_until(lambda: card._mode == "success")
        self.assertEqual(card.translation_view.toPlainText(), "你好，世界")
        self.assertEqual(card.status_label.text(), "微软 Bing")
        self.assertEqual(card.primary_button.text(), "复制译文")
        self.assertEqual(card.secondary_button.text(), "重新框选")
        self.assertEqual(controller._last_source, "Hello world")

    def test_ocr_failures_show_actionable_error_states(self) -> None:
        cases = (
            (NoTextError("none"), "没有识别到文字", "未识别"),
            (NoEnglishError("你好"), "没有发现英文", "未识别"),
            (OcrEngineError("broken"), "本地文字识别没有成功", "识别出错"),
            (RuntimeError("unexpected"), "本地文字识别没有成功", "识别出错"),
        )
        for error, expected_title, expected_badge in cases:
            with self.subTest(error=type(error).__name__):
                controller, _hook, capture, ocr, _translator = self.make_controller()
                ocr.error = error
                capture.selection_made.emit(self.selection())
                self.wait_until(
                    lambda: controller._result_card is not None
                    and controller._result_card._mode == "error"
                )
                card = controller._result_card
                self.assertEqual(card.translation_view.toPlainText(), expected_title)
                self.assertEqual(card.badge.text(), expected_badge)
                self.assertTrue(card.primary_button.isHidden())
                self.assertEqual(card.secondary_button.text(), "重新框选")

    def test_translation_failure_can_retry_and_succeed(self) -> None:
        translator = FakeTranslator()
        translator.outcomes = [
            TranslationError("network down", ["Bing: timeout"]),
            TranslationResult("重试后的译文", "bing", "微软 Bing"),
        ]
        controller, _hook, capture, _ocr, _translator = self.make_controller(
            translator=translator
        )
        capture.selection_made.emit(self.selection())
        self.wait_until(
            lambda: controller._result_card is not None
            and controller._result_card._mode == "error_retry"
        )
        card = controller._result_card
        self.assertEqual(card.badge.text(), "翻译失败")
        self.assertEqual(card.translation_view.toPlainText(), "暂时没有翻译成功")
        self.assertEqual(card.source_view.toPlainText(), "Hello world")
        self.assertEqual(card.primary_button.text(), "重试翻译")
        self.assertTrue(card.primary_button.isEnabled())

        card.primary_button.click()
        self.wait_until(lambda: controller._result_card is card and card._mode == "success")
        self.assertEqual(card.translation_view.toPlainText(), "重试后的译文")
        self.assertEqual(card.status_label.text(), "微软 Bing")
        self.assertEqual([call[0] for call in translator.calls], ["Hello world", "Hello world"])

    def test_translation_unexpected_error_also_offers_retry(self) -> None:
        translator = FakeTranslator()
        translator.outcomes = [RuntimeError("unexpected"), TranslationResult("恢复", "bing", "微软 Bing")]
        controller, _hook, capture, _ocr, _translator = self.make_controller(
            translator=translator
        )
        capture.selection_made.emit(self.selection())
        self.wait_until(
            lambda: controller._result_card is not None
            and controller._result_card._mode == "error_retry"
        )
        card = controller._result_card
        self.assertEqual(card.primary_button.text(), "重试翻译")
        card.primary_button.click()
        self.wait_until(lambda: controller._result_card is card and card._mode == "success")
        self.assertEqual(card.translation_view.toPlainText(), "恢复")

    def test_reselect_closes_card_and_reopens_capture(self) -> None:
        controller, _hook, capture, _ocr, _translator = self.make_controller()
        capture.selection_made.emit(self.selection())
        self.wait_until(
            lambda: controller._result_card is not None
            and controller._result_card._mode == "success"
        )
        card = controller._result_card
        card._on_secondary()
        self.wait_until(lambda: capture.start_calls == 1)
        self.assertIsNone(controller._result_card)
        self.assertTrue(capture.is_active)

    def test_old_job_result_cannot_overwrite_newer_selection(self) -> None:
        first_ocr = FakeOCR()
        first_ocr.release = threading.Event()
        self.addCleanup(first_ocr.release.set)
        translator = FakeTranslator()
        controller, _hook, capture, _ocr, _translator = self.make_controller(
            ocr=first_ocr, translator=translator
        )

        capture.selection_made.emit(self.selection("white"))
        self.assertTrue(first_ocr.entered.wait(2.0))
        old_card = controller._result_card
        old_token = controller._job_token

        first_ocr.result = OcrResult(
            text="New selection",
            lines=("New selection",),
            confidence=0.99,
            elapsed_seconds=0.01,
        )
        # Cancel the in-flight job before releasing its fake OCR call.  This
        # models a real superseded worker deterministically instead of racing
        # the old and new jobs for the fake's single queued translation.
        translator.outcomes = [TranslationResult("新选区译文", "bing", "微软 Bing")]
        capture.selection_made.emit(self.selection("black"))
        first_ocr.release.set()

        self.wait_until(
            lambda: controller._result_card is not None
            and controller._result_card is not old_card
            and controller._result_card._mode == "success"
        )
        new_card = controller._result_card
        self.assertEqual(new_card.translation_view.toPlainText(), "新选区译文")
        self.assertNotEqual(controller._job_token, old_token)

        # A late queued signal from the superseded job must be ignored as well.
        controller._on_translated(
            old_token,
            OcrResult("stale", ("stale",), 0.9, 0.01),
            TranslationResult("旧译文", "bing", "微软 Bing"),
            1.0,
        )
        self.assertEqual(new_card.translation_view.toPlainText(), "新选区译文")
        self.assertEqual(controller._last_source, "New selection")

    def test_pause_hides_side_button_cancels_work_and_resume_restarts_capture(self) -> None:
        controller, hook, capture, _ocr, _translator = self.make_controller()
        capture.selection_made.emit(self.selection())
        self.wait_until(
            lambda: controller._result_card is not None
            and controller._result_card._mode == "success"
        )
        capture._active = True

        controller._on_enabled_toggled(False)
        self.assertFalse(controller.config.get("enabled"))
        self.assertFalse(hook.enabled)
        self.assertEqual(capture.cancel_calls, 1)
        self.assertIsNone(controller._result_card)
        self.assertIn("已暂停", controller.help_dialog.binding_hint.text())

        hook.triggered.emit(2)
        time.sleep(0.07)
        self.app.processEvents()
        self.assertEqual(capture.start_calls, 0)

        controller._on_enabled_toggled(True)
        self.assertTrue(controller.config.get("enabled"))
        self.assertTrue(hook.enabled)
        hook.triggered.emit(2)
        self.wait_until(lambda: capture.start_calls == 1)

    def test_trigger_provider_enabled_and_autostart_settings_persist(self) -> None:
        controller, hook, _capture, _ocr, _translator = self.make_controller()

        controller._on_trigger_choice("xbutton1")
        controller._on_trigger_choice("invalid")
        self.assertEqual(hook.trigger, "xbutton1")
        self.assertEqual(controller.config.get("trigger"), "xbutton1")

        controller._on_provider_choice("google")
        controller._on_provider_choice("invalid")
        self.assertEqual(controller.config.get("provider"), "google")

        controller._on_enabled_toggled(False)
        self.assertFalse(controller.config.get("enabled"))

        controller._manage_autostart = True
        with patch("yixuan.app.set_autostart", return_value=True) as set_auto:
            controller._on_autostart_toggled(True)
        set_auto.assert_called_once_with(True)
        self.assertTrue(controller.config.get("autostart"))

        saved = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["trigger"], "xbutton1")
        self.assertEqual(saved["provider"], "google")
        self.assertFalse(saved["enabled"])
        self.assertTrue(saved["autostart"])
        reloaded = ConfigStore(self.config_path)
        reloaded.load()
        self.assertEqual(reloaded.data, controller.config.data)

    def test_side_button_binding_success_timeout_and_dialog_close(self) -> None:
        controller, hook, _capture, _ocr, _translator = self.make_controller()

        controller._begin_binding()
        self.assertTrue(hook.is_binding)
        self.assertEqual(hook.binding_timeout, 12.0)
        self.assertEqual(controller.help_dialog.binding_hint.property("active"), "true")
        serial = controller._binding_serial
        controller._on_binding_timeout(serial)
        self.assertFalse(hook.is_binding)
        self.assertIn("没有检测到", controller.help_dialog.binding_hint.text())

        controller._begin_binding()
        hook.simulate_bound(1)
        self.app.processEvents()
        self.assertEqual(controller.config.get("trigger"), "xbutton1")
        self.assertEqual(hook.trigger, "xbutton1")
        self.assertIn("已绑定", controller.help_dialog.binding_hint.text())

        controller._begin_binding()
        controller.help_dialog.closed.emit()
        self.app.processEvents()
        self.assertFalse(hook.is_binding)

    def test_global_click_inside_keeps_card_and_outside_closes_it(self) -> None:
        controller, _hook, capture, _ocr, _translator = self.make_controller()
        capture.selection_made.emit(self.selection())
        self.wait_until(
            lambda: controller._result_card is not None
            and controller._result_card._mode == "success"
        )
        card = controller._result_card
        self.assertIsNotNone(card)

        with patch("yixuan.app.is_point_in_window_root", return_value=True) as inside:
            controller._on_global_click(420, 210, 0x0201)
        self.assertTrue(inside.called)
        self.app.processEvents()
        self.assertIs(controller._result_card, card)

        with patch("yixuan.app.is_point_in_window_root", return_value=False):
            controller._on_global_click(10, 10, 0x0201)
        self.wait_until(lambda: controller._result_card is None)
        self.assertEqual(card._closed_emitted, True)

    def test_second_instance_messages_are_handled(self) -> None:
        controller, _hook, _capture, _ocr, _translator = self.make_controller()
        with patch.object(controller, "_schedule_capture") as schedule:
            controller.handle_second_instance("capture")
        schedule.assert_called_once_with(30)

        with patch.object(controller, "show_help") as show_help, patch.object(
            controller, "_notify"
        ) as notify:
            controller.handle_second_instance("show")
        show_help.assert_called_once_with()
        notify.assert_called_once()

    def test_single_instance_forwards_launch_message(self) -> None:
        name = f"YiXuan-Test-{uuid.uuid4().hex}"
        first = SingleInstance(name)
        second = SingleInstance(name)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        self.addCleanup(lambda: first._server.removeServer(name))
        messages: list[str] = []
        first.message_received.connect(messages.append)
        try:
            self.assertTrue(first.listen("ping"))
            self.assertFalse(second.listen("show"))
            self.wait_until(lambda: messages == ["show"])
        finally:
            first.close()
            second.close()

    def test_game_entry_pauses_cleans_work_and_exit_resumes_once(self) -> None:
        detector = FakeGameDetector()
        controller, hook, capture, _ocr, _translator = self.make_controller(
            game_detector=detector
        )
        capture.selection_made.emit(self.selection())
        self.wait_until(
            lambda: controller._result_card is not None
            and controller._result_card._mode == "success"
        )
        capture._active = True
        hook.begin_binding(12.0)
        controller.help_dialog.show()
        self.app.processEvents()

        detector.game = sample_game()
        with patch.object(controller, "_notify") as notify:
            controller._poll_game_mode()

            self.assertTrue(controller._game_active)
            self.assertTrue(controller.config.get("enabled"))
            self.assertFalse(hook.enabled)
            self.assertFalse(capture.is_active)
            self.assertEqual(capture.cancel_calls, 1)
            self.assertFalse(hook.is_binding)
            self.assertIsNone(controller._result_card)
            self.assertFalse(controller.help_dialog.isVisible())
            self.assertIn("游戏运行中，已暂停", controller.help_dialog.binding_hint.text())
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[0], "游戏运行时，翻译已暂停")

            # Repeated polling while the game remains open must not repeat the toast.
            controller._poll_game_mode()
            notify.assert_called_once()

            detector.game = None
            controller._poll_game_mode()
            self.assertFalse(controller._game_active)
            self.assertTrue(hook.enabled)
            self.assertTrue(controller.config.get("enabled"))
            self.assertEqual(notify.call_count, 2)
            self.assertEqual(notify.call_args.args[0], "翻译已恢复")

            controller._poll_game_mode()
            self.assertEqual(notify.call_count, 2)

    def test_game_exit_does_not_override_manual_pause(self) -> None:
        detector = FakeGameDetector()
        controller, hook, _capture, _ocr, _translator = self.make_controller(
            game_detector=detector
        )
        with patch.object(controller, "_notify"):
            detector.game = sample_game()
            controller._poll_game_mode()
            self.assertTrue(controller._game_active)
            self.assertFalse(hook.enabled)

            controller._on_enabled_toggled(False)
            self.assertFalse(controller.config.get("enabled"))
            self.assertFalse(hook.enabled)

            detector.game = None
            controller._poll_game_mode()
            self.assertFalse(controller._game_active)
            self.assertFalse(controller.config.get("enabled"))
            self.assertFalse(hook.enabled)
            self.assertEqual(controller.help_dialog.binding_hint.text(), "已暂停")

    def test_enabling_during_game_waits_until_game_exit(self) -> None:
        detector = FakeGameDetector()
        controller, hook, _capture, _ocr, _translator = self.make_controller(
            game_detector=detector
        )
        with patch.object(controller, "_notify") as notify:
            controller._on_enabled_toggled(False)
            notify.reset_mock()

            detector.game = sample_game()
            controller._poll_game_mode()
            self.assertTrue(controller._game_active)
            self.assertFalse(hook.enabled)
            notify.assert_not_called()

            controller._on_enabled_toggled(True)
            self.assertTrue(controller.config.get("enabled"))
            self.assertFalse(hook.enabled)
            self.assertIn("游戏运行中，已暂停", controller.help_dialog.binding_hint.text())
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[0], "游戏运行中，翻译保持暂停")

            controller._poll_game_mode()
            self.assertFalse(hook.enabled)

            detector.game = None
            controller._poll_game_mode()
            self.assertTrue(hook.enabled)
            self.assertTrue(controller.config.get("enabled"))
            self.assertEqual(notify.call_args.args[0], "翻译已恢复")

    def test_game_probe_failure_keeps_translation_running(self) -> None:
        detector = FakeGameDetector()
        detector.error = OSError("foreground window vanished")
        controller, hook, _capture, _ocr, _translator = self.make_controller(
            game_detector=detector
        )
        with patch.object(controller, "_notify") as notify:
            controller._poll_game_mode()
        self.assertFalse(controller._game_active)
        self.assertTrue(hook.enabled)
        notify.assert_not_called()

    def test_game_mode_blocks_every_capture_and_binding_entry_point(self) -> None:
        detector = FakeGameDetector()
        controller, hook, capture, _ocr, _translator = self.make_controller(
            game_detector=detector
        )
        with patch.object(controller, "_notify"):
            detector.game = sample_game()
            controller._poll_game_mode()

            hook.triggered.emit(2)
            controller._on_tray_capture()
            controller._on_help_try_now()
            controller._schedule_capture(0)
            time.sleep(0.08)
            self.app.processEvents()
            self.assertEqual(capture.start_calls, 0)
            self.assertTrue(controller.config.get("enabled"))

            controller._begin_binding()
            self.assertFalse(hook.is_binding)
            self.assertEqual(
                controller.help_dialog.binding_hint.text(),
                "游戏运行中暂不可绑定",
            )

    def test_game_state_is_explicit_in_tray_header_tooltip_and_action(self) -> None:
        detector = FakeGameDetector()
        controller, _hook, _capture, _ocr, _translator = self.make_controller(
            game_detector=detector,
            with_tray=True,
        )
        self.assertIsNotNone(controller.tray)
        self.assertIsNotNone(controller.tray_menu)
        assert controller.tray is not None
        assert controller.tray_menu is not None
        self.assertEqual(
            controller.header_action.text(), "你好，世界  ·  英文 → 简体中文"
        )

        with patch.object(controller, "_notify"):
            detector.game = sample_game()
            controller._poll_game_mode()
            self.assertEqual(
                controller.header_action.text(), "你好，世界  ·  游戏运行中已暂停"
            )
            self.assertTrue(controller.enabled_action.isChecked())
            self.assertIn("游戏结束后恢复", controller.enabled_action.text())
            self.assertFalse(controller.capture_action.isEnabled())
            self.assertFalse(controller.rebind_action.isEnabled())
            self.assertIn("游戏运行中已暂停", controller.tray.toolTip())

            detector.game = None
            controller._poll_game_mode()
            self.assertEqual(
                controller.header_action.text(), "你好，世界  ·  英文 → 简体中文"
            )
            self.assertEqual(controller.enabled_action.text(), "启用全局翻译")
            self.assertTrue(controller.capture_action.isEnabled())
            self.assertTrue(controller.rebind_action.isEnabled())
            self.assertIn("框选翻译", controller.tray.toolTip())

    def test_help_is_deferred_while_game_is_active(self) -> None:
        detector = FakeGameDetector()
        detector.game = sample_game()
        controller, hook, _capture, _ocr, _translator = self.make_controller(
            game_detector=detector
        )
        with (
            patch.object(controller, "_notify"),
            patch.object(QApplication, "quit"),
            patch.object(controller.help_dialog, "show") as show_help_dialog,
        ):
            controller.start(show_help=True)
            self.wait_until(lambda: controller._pending_help_after_game)
            show_help_dialog.assert_not_called()

            # A later explicit request should inherit the pending binding action.
            controller.show_help(start_binding=True)
            self.assertTrue(controller._pending_help_start_binding)
            show_help_dialog.assert_not_called()

            detector.game = None
            controller._poll_game_mode()
            self.wait_until(lambda: show_help_dialog.called)
            self.wait_until(lambda: hook.is_binding)
            self.assertFalse(controller._pending_help_after_game)
            self.assertFalse(controller._pending_help_start_binding)

    def test_game_monitor_starts_with_controller_and_stops_on_shutdown(self) -> None:
        detector = FakeGameDetector()
        controller, _hook, _capture, _ocr, _translator = self.make_controller(
            game_detector=detector
        )
        with (
            patch.object(controller, "_notify"),
            patch.object(QApplication, "quit"),
        ):
            controller.start(background=True)
            self.assertGreaterEqual(detector.calls, 1)
            self.assertTrue(controller._game_timer.isActive())
            controller.shutdown()
        self.assertFalse(controller._game_timer.isActive())


    def test_shutdown_is_idempotent_and_cleans_every_surface(self) -> None:
        controller, hook, capture, _ocr, _translator = self.make_controller()
        capture._active = True
        controller.help_dialog.show()
        self.app.processEvents()
        with patch.object(QApplication, "quit"):
            controller.shutdown()
            controller.shutdown()
        self.assertTrue(controller._shutting_down)
        self.assertEqual(hook.stop_calls, 1)
        self.assertEqual(capture.close_calls, 1)
        self.assertIsNone(controller._result_card)
        self.assertFalse(controller.help_dialog.isVisible())


if __name__ == "__main__":
    unittest.main()
