from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from tests.qt_support import ensure_qt_app
from yixuan import __app_name__
from yixuan.help_dialog import HelpDialog, TRIGGER_LABELS
from yixuan.result_card import RESULT_RESERVED_HEIGHT, ResultCard
from yixuan.winutil import is_point_in_window_root


class HelpDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def test_guide_is_a_tool_window_without_a_taskbar_button(self) -> None:
        import ctypes

        dialog = HelpDialog()
        try:
            self.assertEqual(dialog.windowType(), Qt.WindowType.Tool)
            dialog.show()
            self.app.processEvents()
            hwnd = int(dialog.winId())
            exstyle = ctypes.windll.user32.GetWindowLongPtrW(hwnd, -20)
            self.assertTrue(exstyle & 0x00000080, "WS_EX_TOOLWINDOW must hide the guide from the taskbar")
            self.assertFalse(exstyle & 0x00040000, "WS_EX_APPWINDOW would force a taskbar button")
        finally:
            dialog.close()

    def _close_button(self, dialog: HelpDialog) -> QPushButton:
        for button in dialog.findChildren(QPushButton):
            if button.accessibleName() == "关闭使用说明":
                return button
        self.fail("HelpDialog close button not found")

    def test_close_paths_emit_closed_exactly_once_per_show(self) -> None:
        dialog = HelpDialog()
        closed: list[bool] = []
        dialog.closed.connect(lambda: closed.append(True))
        try:
            dialog.show()
            self.app.processEvents()
            QTest.mouseClick(self._close_button(dialog), Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertEqual(len(closed), 1)
            self.assertFalse(dialog.isVisible())

            dialog.show()
            self.app.processEvents()
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
            self.app.processEvents()
            self.assertEqual(len(closed), 2)

            dialog.show()
            self.app.processEvents()
            dialog.accept()
            self.app.processEvents()
            self.assertEqual(len(closed), 3)
        finally:
            dialog.close()

    def test_guide_uses_product_brand(self) -> None:
        dialog = HelpDialog()
        try:
            self.assertEqual(__app_name__, "你好，世界")
            self.assertEqual(dialog.windowTitle(), "你好，世界 - 使用说明")
            labels = [label.text() for label in dialog.findChildren(QLabel)]
            self.assertIn("你好，世界", labels)
            self.assertIn("你", labels)
        finally:
            dialog.close()

    def test_guide_has_no_drop_shadow_or_transparent_outer_margin(self) -> None:
        dialog = HelpDialog()
        try:
            self.assertIsNone(dialog.graphicsEffect())
            self.assertIsNone(dialog.card.graphicsEffect())
            margins = dialog.layout().contentsMargins()
            self.assertEqual(
                (margins.left(), margins.top(), margins.right(), margins.bottom()),
                (0, 0, 0, 0),
            )
        finally:
            dialog.close()

    def test_guide_uses_matching_light_surface(self) -> None:
        dialog = HelpDialog()
        try:
            dialog.show()
            self.app.processEvents()
            QTest.qWait(30)
            image = dialog.grab().toImage()
            dpr = dialog.devicePixelRatioF()
            sample = image.pixelColor(
                round(12 * dpr), round(image.height() * 0.5)
            )
            self.assertGreaterEqual(sample.red(), 240)
            self.assertGreaterEqual(sample.green(), 240)
            self.assertGreaterEqual(sample.blue(), 240)
        finally:
            dialog.close()

    def test_trigger_and_binding_status_visual_state(self) -> None:
        dialog = HelpDialog()
        try:
            dialog.set_trigger("xbutton1", True)
            self.assertEqual(dialog.trigger_value.text(), TRIGGER_LABELS["xbutton1"])
            self.assertEqual(dialog.binding_hint.text(), "已启用")
            self.assertEqual(dialog.binding_hint.property("active"), "false")

            dialog.set_binding(True)
            self.assertIn("12 秒", dialog.binding_hint.text())
            self.assertEqual(dialog.binding_hint.property("active"), "true")

            dialog.set_binding(False, "已绑定，可立即使用")
            self.assertEqual(dialog.binding_hint.text(), "已绑定，可立即使用")
            self.assertEqual(dialog.binding_hint.property("active"), "false")

            dialog.set_trigger("xbutton2", False)
            self.assertEqual(dialog.binding_hint.text(), "已暂停")
            dialog.set_binding(False)
            self.assertEqual(dialog.binding_hint.text(), "已暂停")

            dialog.set_trigger(
                "xbutton2", False, paused_reason="游戏运行中"
            )
            self.assertEqual(
                dialog.binding_hint.text(), "游戏运行中，已暂停"
            )
            dialog.set_binding(True)
            self.assertIn("12 秒", dialog.binding_hint.text())
            dialog.set_binding(False)
            self.assertEqual(
                dialog.binding_hint.text(), "游戏运行中，已暂停"
            )

            dialog.set_trigger("invalid", True)
            self.assertEqual(dialog.trigger_value.text(), TRIGGER_LABELS["xbutton2"])
        finally:
            dialog.close()

    def test_try_now_button_emits_and_closes(self) -> None:
        dialog = HelpDialog()
        tried: list[bool] = []
        closed: list[bool] = []
        dialog.try_now.connect(lambda: tried.append(True))
        dialog.closed.connect(lambda: closed.append(True))
        try:
            dialog.show()
            self.app.processEvents()
            QTest.mouseClick(dialog.try_button, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertEqual(tried, [True])
            self.assertEqual(closed, [True])
            self.assertFalse(dialog.isVisible())
        finally:
            dialog.close()


class ResultCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def make_card(self, anchor: QRect | None = None) -> ResultCard:
        card = ResultCard(anchor or QRect(400, 220, 300, 80))
        self.addCleanup(self._safe_close, card)
        return card

    @staticmethod
    def _safe_close(card: ResultCard) -> None:
        try:
            if card.isVisible():
                card.close()
        except RuntimeError:
            pass

    @staticmethod
    def _visible(card: ResultCard) -> bool:
        try:
            return card.isVisible()
        except RuntimeError:
            # WA_DeleteOnClose has already released the native window.
            return False

    @staticmethod
    def _send_mouse(
        widget,
        event_type: QEvent.Type,
        local: QPoint,
        global_pos: QPoint,
        *,
        button: Qt.MouseButton,
        buttons: Qt.MouseButton,
    ) -> None:
        event = QMouseEvent(
            event_type,
            QPointF(local),
            QPointF(global_pos),
            button,
            buttons,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, event)

    def _drag_widget(
        self,
        widget,
        dx: int,
        dy: int,
    ) -> tuple[QPoint, QPoint]:
        local_start = widget.rect().center()
        global_start = widget.mapToGlobal(local_start)
        global_end = global_start + QPoint(dx, dy)
        local_end = local_start + QPoint(dx, dy)
        self._send_mouse(
            widget,
            QEvent.Type.MouseButtonPress,
            local_start,
            global_start,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        self._send_mouse(
            widget,
            QEvent.Type.MouseMove,
            local_end,
            global_end,
            button=Qt.MouseButton.NoButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        self._send_mouse(
            widget,
            QEvent.Type.MouseButtonRelease,
            local_end,
            global_end,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.NoButton,
        )
        self.app.processEvents()
        return global_start, global_end

    def test_result_card_uses_product_brand(self) -> None:
        card = self.make_card()
        self.assertEqual(card.windowTitle(), "你好，世界 - 翻译结果")
        labels = [label.text() for label in card.findChildren(QLabel)]
        self.assertIn("你好，世界", labels)
        self.assertIn("你", labels)

    def test_result_card_has_no_drop_shadow_or_transparent_outer_margin(self) -> None:
        card = self.make_card()
        card.show_success("Hello", "你好，世界", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)

        self.assertIsNone(card.graphicsEffect())
        self.assertIsNone(card.card.graphicsEffect())
        margins = card.layout().contentsMargins()
        self.assertEqual(
            (margins.left(), margins.top(), margins.right(), margins.bottom()),
            (0, 0, 0, 0),
        )
        self.assertEqual(card.card.pos(), QPoint(0, 0))
        self.assertEqual(card.card.size(), card.size())

    def test_success_prioritizes_chinese_and_keeps_english_source_readable(self) -> None:
        card = self.make_card()
        card.show_success(
            "Hello from the other side.",
            "来自另一边的问候。",
            "微软 Bing",
        )

        self.assertEqual(card.translation_label.text(), "中文译文")
        self.assertEqual(card.source_label.text(), "英文原文")
        self.assertEqual(card.source_box.objectName(), "sourcePanel")
        self.assertFalse(card.source_box.isHidden())
        self.assertGreaterEqual(card.translation_view.font().pixelSize(), 22)
        self.assertGreaterEqual(card.source_view.font().pixelSize(), 14)
        self.assertGreater(
            card.translation_view.font().pixelSize(),
            card.source_view.font().pixelSize(),
        )
        self.assertGreaterEqual(card.translation_view.font().weight(), 600)
        self.assertGreaterEqual(card.source_view.font().weight(), 500)
        self.assertEqual(card.language_source.text(), "英语")
        self.assertEqual(card.language_target.text(), "简体中文")
        self.assertFalse(card.language_underline.isHidden())
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        self.assertLess(
            card.translation_view.geometry().top(),
            card.source_box.geometry().top(),
        )
        image = card.grab().toImage()
        dpr = card.devicePixelRatioF()
        sample = image.pixelColor(round(10 * dpr), round(image.height() * 0.5))
        self.assertGreaterEqual(sample.red(), 240)
        self.assertGreaterEqual(sample.green(), 240)
        self.assertGreaterEqual(sample.blue(), 240)

    def test_language_direction_strip_shares_one_center_line(self) -> None:
        card = self.make_card()
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)

        def bounds(widget) -> QRect:
            top_left = widget.mapTo(card, QPoint(0, 0))
            return QRect(top_left, widget.size())

        source = bounds(card.language_source)
        arrow = bounds(card.language_arrow)
        target = bounds(card.language_target)
        underline = bounds(card.language_underline)

        centers = [source.center().y(), arrow.center().y(), target.center().y()]
        self.assertLessEqual(max(centers) - min(centers), 1)
        self.assertLess(source.right(), arrow.left())
        self.assertLess(arrow.right(), target.left())
        self.assertEqual(underline.left(), target.left())
        self.assertGreaterEqual(underline.top(), target.bottom() + 3)

    def test_state_transitions_update_text_badges_and_actions(self) -> None:
        card = self.make_card()
        card.show_loading()
        self.assertEqual(card._mode, "loading")
        self.assertEqual(card.badge.text(), "正在识别")
        self.assertTrue(card.primary_button.isHidden())
        self.assertEqual(card.secondary_button.text(), "取消")

        card.show_translating("Hello from the other side.")
        self.assertEqual(card._mode, "translating")
        self.assertEqual(card.badge.text(), "正在翻译")
        self.assertEqual(card.source_view.toPlainText(), "Hello from the other side.")
        self.assertFalse(card.source_box.isHidden())
        self.assertTrue(card.primary_button.isHidden())

        card.show_success(
            "Hello from the other side.",
            "来自另一边的问候。",
            "微软 Bing",
            elapsed_seconds=0.82,
        )
        self.assertEqual(card._mode, "success")
        self.assertIn("翻译完成", card.badge.text())
        self.assertIn("0.8s", card.badge.text())
        self.assertEqual(card.translation_view.toPlainText(), "来自另一边的问候。")
        self.assertEqual(card.status_label.text(), "微软 Bing")
        self.assertFalse(card.primary_button.isHidden())
        self.assertTrue(card.primary_button.isEnabled())
        self.assertEqual(card.primary_button.text(), "复制译文")
        self.assertEqual(card.secondary_button.text(), "重新框选")
        self.assertEqual(card.auto_close_timer.interval(), 40_000)

        card.show_error(
            "暂时没有翻译成功",
            "请检查网络后重试。",
            source="Hello.",
            allow_retry=True,
        )
        self.assertEqual(card._mode, "error_retry")
        self.assertEqual(card.badge.text(), "翻译失败")
        self.assertEqual(card.detail_label.text(), "请检查网络后重试。")
        self.assertEqual(card.primary_button.text(), "重试翻译")
        self.assertTrue(card.primary_button.isEnabled())
        self.assertEqual(card.status_label.text(), "")

        card.show_error("没有发现英文", "请重新框选。", allow_retry=False)
        self.assertEqual(card._mode, "error")
        self.assertEqual(card.badge.text(), "未识别")
        self.assertTrue(card.primary_button.isHidden())
        self.assertEqual(card.secondary_button.text(), "重新框选")

    def test_copy_button_updates_clipboard_feedback_and_resets(self) -> None:
        card = self.make_card()
        card.show_success("Hello world", "你好，世界", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        self.assertTrue(card.isVisible())
        QTest.mouseClick(card.primary_button, Qt.MouseButton.LeftButton)
        self.assertEqual(QApplication.clipboard().text(), "你好，世界")
        self.assertEqual(card.primary_button.text(), "已复制 ✓")
        self.assertEqual(card.status_label.text(), "已复制到剪贴板")
        QTest.qWait(1900)
        self.assertTrue(card.isVisible())
        self.assertEqual(card.primary_button.text(), "复制译文")
        self.assertEqual(card.status_label.text(), "微软 Bing")

    def test_closing_card_cancels_pending_copy_reset_timer(self) -> None:
        errors: list[object] = []
        original_hook = sys.excepthook
        sys.excepthook = lambda *args: errors.append(args)
        try:
            card = self.make_card()
            card.show_success("Hello world", "你好，世界", "微软 Bing")
            card.show()
            self.app.processEvents()
            QTest.qWait(30)
            QTest.mouseClick(card.primary_button, Qt.MouseButton.LeftButton)
            self.assertTrue(card.copy_reset_timer.isActive())
            card.close()
            self.app.processEvents()
            QTest.qWait(1950)
            self.app.processEvents()
            self.assertEqual(errors, [])
        finally:
            sys.excepthook = original_hook

    def test_ctrl_c_copies_when_focus_is_outside_text_view(self) -> None:
        QApplication.clipboard().setText("before")
        card = self.make_card()
        card.show_success("Hello world", "你好，世界", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        card.close_button.setFocus()
        QTest.keyClick(card, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(QApplication.clipboard().text(), "你好，世界")
        self.assertEqual(card.primary_button.text(), "已复制 ✓")

    def test_retry_button_emits_once_and_disables_until_next_state(self) -> None:
        card = self.make_card()
        retried: list[bool] = []
        card.retry_requested.connect(lambda: retried.append(True))
        card.show_error(
            "暂时没有翻译成功",
            "网络错误",
            source="Hello.",
            allow_retry=True,
        )
        QTest.mouseClick(card.primary_button, Qt.MouseButton.LeftButton)
        self.assertEqual(retried, [True])
        self.assertFalse(card.primary_button.isEnabled())
        self.assertEqual(card.primary_button.text(), "正在重试…")

        card.show_translating("Hello.")
        self.assertEqual(card._mode, "translating")

    def test_reselect_emits_and_close_emits_once(self) -> None:
        card = self.make_card()
        reselected: list[bool] = []
        closed: list[bool] = []
        card.reselect_requested.connect(lambda: reselected.append(True))
        card.closed.connect(lambda: closed.append(True))
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.mouseClick(card.secondary_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(reselected, [True])
        self.assertEqual(closed, [True])

    def test_escape_and_close_button_close_once(self) -> None:
        for how in ("escape", "button"):
            card = self.make_card()
            closed: list[bool] = []
            card.closed.connect(lambda: closed.append(True))
            card.show_success("Hello", "你好", "微软 Bing")
            card.show()
            self.app.processEvents()
            if how == "escape":
                QTest.keyClick(card, Qt.Key.Key_Escape)
            else:
                QTest.mouseClick(card.close_button, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertEqual(closed, [True])
            self.assertFalse(self._visible(card))

    def test_header_drag_moves_card_and_keeps_position_across_states(self) -> None:
        card = self.make_card()
        card.show_success("Hello", "你好，世界。", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        original = card.pos()

        self._drag_widget(card.drag_handle, 42, 31)
        moved = card.pos()
        self.assertTrue(card._user_positioned)
        self.assertEqual(moved.x(), original.x() + 42)
        self.assertEqual(moved.y(), original.y() + 31)

        card.show_translating("A longer source sentence for the next state.")
        self.assertEqual(card.pos(), moved)
        card.show_success(
            "A longer source sentence for the next state.",
            "这是下一状态的中文译文，卡片不应跳回框选位置。",
            "微软 Bing",
            elapsed_seconds=0.6,
        )
        self.assertEqual(card.pos(), moved)

    def test_small_header_movement_below_drag_threshold_does_not_move_card(self) -> None:
        card = self.make_card()
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        original = card.pos()

        self._drag_widget(card.drag_handle, 3, 2)
        self.assertEqual(card.pos(), original)
        self.assertFalse(card._user_positioned)

    def test_dragged_card_is_clamped_inside_available_screen(self) -> None:
        screen = QApplication.primaryScreen()
        self.assertIsNotNone(screen)
        area = screen.availableGeometry()
        card = self.make_card()
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        global_start = card.drag_handle.mapToGlobal(card.drag_handle.rect().center())
        far = QPoint(area.right() + 900, area.bottom() + 900)
        delta = far - global_start
        local_end = card.drag_handle.rect().center() + delta

        self._send_mouse(
            card.drag_handle,
            QEvent.Type.MouseButtonPress,
            card.drag_handle.rect().center(),
            global_start,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        self._send_mouse(
            card.drag_handle,
            QEvent.Type.MouseMove,
            local_end,
            far,
            button=Qt.MouseButton.NoButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        self._send_mouse(
            card.drag_handle,
            QEvent.Type.MouseButtonRelease,
            local_end,
            far,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.NoButton,
        )
        self.app.processEvents()

        self.assertTrue(card._user_positioned)
        self.assertGreaterEqual(card.x(), area.left() + 6)
        self.assertLessEqual(card.x() + card.width(), area.right() - 5)
        self.assertGreaterEqual(card.y(), area.top() + 6)
        self.assertLessEqual(card.y() + card.height(), area.bottom() - 5)

    def test_only_the_header_area_drags_the_window(self) -> None:
        card = self.make_card()
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        original = card.pos()
        self.assertTrue(card.drag_handle.isAncestorOf(card.drag_grip))

        self._drag_widget(card.translation_view, 36, 24)
        self.assertEqual(card.pos(), original)
        self.assertFalse(card._user_positioned)
        self.assertTrue(
            card.translation_view.textInteractionFlags()
            & Qt.TextInteractionFlag.TextSelectableByMouse
        )

    def test_long_translation_scrolls_within_height_limit(self) -> None:
        card = self.make_card()
        long_translation = "这是一段很长的测试译文。" * 400
        card.show_success("A very long source text", long_translation, "微软 Bing")
        self.assertLessEqual(card.translation_view.height(), 330)
        self.assertEqual(
            card.translation_view.verticalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAsNeeded,
        )

    def test_card_flips_above_bottom_anchor_and_clamps_to_screen(self) -> None:
        screen = QApplication.primaryScreen()
        self.assertIsNotNone(screen)
        area = screen.availableGeometry()
        anchor = QRect(area.right() - 70, area.bottom() - 34, 150, 32)
        card = self.make_card(anchor)
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        self.assertGreaterEqual(card.y(), area.top() + 6)
        self.assertLessEqual(card.y() + card.height(), area.bottom() - 5)
        self.assertGreaterEqual(card.x(), area.left() + 6)
        self.assertLessEqual(card.x() + card.width(), area.right() - 5)

    def test_card_placed_below_selection_stays_put_while_result_expands(self) -> None:
        screen = QApplication.primaryScreen()
        self.assertIsNotNone(screen)
        area = screen.availableGeometry()
        anchor = QRect(area.left() + 90, area.top() + 40, 420, 56)
        card = self.make_card(anchor)
        card.show_loading()
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        placed = card.pos()
        self.assertEqual(placed.y(), anchor.bottom() + 8)
        self.assertLessEqual(
            placed.y() + RESULT_RESERVED_HEIGHT, area.bottom() - 5
        )

        card.show_translating(
            "The quick brown fox jumps over the lazy dog.\n"
            "Artificial intelligence is changing the way we work."
        )
        self.app.processEvents()
        self.assertEqual(card.pos(), placed)

        card.show_success(
            "The quick brown fox jumps over the lazy dog.\n"
            "Artificial intelligence is changing the way we work.",
            "敏捷的棕色狐狸跳过了那只懒狗。\n人工智能正在改变我们的工作方式。",
            "微软 Bing",
            elapsed_seconds=1.2,
        )
        self.app.processEvents()
        self.assertEqual(card.pos(), placed)
        self.assertLessEqual(card.y() + card.height(), area.bottom() - 5)

    def test_card_near_screen_bottom_keeps_one_top_edge_across_all_states(self) -> None:
        screen = QApplication.primaryScreen()
        self.assertIsNotNone(screen)
        area = screen.availableGeometry()
        # A paragraph in the lower half leaves neither full side free: the
        # card must still be placed once and grow from that fixed top edge.
        anchor = QRect(
            area.left() + max(40, area.width() // 7),
            area.top() + round(area.height() * 0.34),
            min(900, max(240, area.width() // 2)),
            round(area.height() * 0.30),
        )
        card = self.make_card(anchor)
        card.show_loading()
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        placed = card.pos()
        self.assertGreater(placed.y(), area.top() + 6)
        self.assertLess(placed.y(), anchor.bottom())

        source = "\n".join(
            [
                "The quick brown fox jumps over the lazy dog.",
                "Artificial intelligence is changing the way we work.",
                "Click the button below to continue.",
                "Privacy and security should always come first.",
            ]
        )
        translation = "\n".join(
            [
                "敏捷的棕色狐狸跳过了那只懒狗。",
                "人工智能正在改变我们的工作方式。",
                "请点击下面的按钮继续。",
                "隐私和安全应始终放在首位。",
            ]
        )
        card.show_translating(source)
        self.app.processEvents()
        self.assertEqual(card.pos(), placed)

        card.show_success(source, translation, "微软 Bing", elapsed_seconds=1.5)
        self.app.processEvents()
        self.assertEqual(card.pos(), placed)
        self.assertLessEqual(card.height(), RESULT_RESERVED_HEIGHT)
        self.assertGreaterEqual(card.y(), area.top() + 6)
        self.assertLessEqual(card.y() + card.height(), area.bottom() - 5)

    def test_long_result_scrolls_instead_of_moving_card_near_screen_bottom(self) -> None:
        screen = QApplication.primaryScreen()
        self.assertIsNotNone(screen)
        area = screen.availableGeometry()
        anchor = QRect(
            area.left() + max(40, area.width() // 7),
            area.top() + round(area.height() * 0.34),
            min(900, max(240, area.width() // 2)),
            round(area.height() * 0.30),
        )
        card = self.make_card(anchor)
        card.show_loading()
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        placed = card.pos()

        long_source = (
            "This is a deliberately long English source passage used to "
            "verify the layout stays fixed while both reading panels scroll. "
        ) * 30
        long_translation = "这是一段很长的中文测试译文，用来确认结果卡不会因为内容变长而移动位置。" * 80
        card.show_success(
            long_source,
            long_translation,
            "微软 Bing",
            elapsed_seconds=1.6,
        )
        self.app.processEvents()

        self.assertEqual(card.pos(), placed)
        self.assertLessEqual(card.y() + card.height(), area.bottom() - 5)
        self.assertLess(card.translation_view.height(), 330)
        self.assertEqual(
            card.translation_view.verticalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAsNeeded,
        )
        self.assertEqual(
            card.source_view.verticalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAsNeeded,
        )

    def test_dragging_loading_card_to_bottom_reserves_room_for_result(self) -> None:
        screen = QApplication.primaryScreen()
        self.assertIsNotNone(screen)
        area = screen.availableGeometry()
        card = self.make_card(QRect(area.left() + 70, area.top() + 70, 420, 64))
        card.show_loading()
        card.show()
        self.app.processEvents()
        QTest.qWait(30)

        handle = card.drag_handle
        local_start = handle.rect().center()
        global_start = handle.mapToGlobal(local_start)
        # Drag well past the bottom edge, as a real user would when trying to
        # park the card at the bottom of the desktop.
        global_end = QPoint(global_start.x(), area.bottom() + 600)
        delta = global_end - global_start
        self._send_mouse(
            handle,
            QEvent.Type.MouseButtonPress,
            local_start,
            global_start,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        self._send_mouse(
            handle,
            QEvent.Type.MouseMove,
            local_start + delta,
            global_end,
            button=Qt.MouseButton.NoButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        self._send_mouse(
            handle,
            QEvent.Type.MouseButtonRelease,
            local_start + delta,
            global_end,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.NoButton,
        )
        self.app.processEvents()
        dragged = card.pos()
        self.assertTrue(card._user_positioned)
        self.assertGreaterEqual(dragged.y(), area.top() + 6)
        if area.height() - 12 >= RESULT_RESERVED_HEIGHT:
            self.assertLessEqual(
                dragged.y() + RESULT_RESERVED_HEIGHT, area.bottom() - 5
            )

        source = "\n".join(
            [
                "The quick brown fox jumps over the lazy dog.",
                "Artificial intelligence is changing the way we work.",
                "Click the button below to continue.",
                "Privacy and security should always come first.",
            ]
        )
        translation = "\n".join(
            [
                "敏捷的棕色狐狸跳过了那只懒狗。",
                "人工智能正在改变我们的工作方式。",
                "请点击下面的按钮继续。",
                "隐私和安全应始终放在首位。",
            ]
        )
        card.show_success(source, translation, "微软 Bing", elapsed_seconds=1.4)
        self.app.processEvents()

        self.assertEqual(card.pos(), dragged)
        self.assertLessEqual(card.y() + card.height(), area.bottom() - 5)

    def test_dragging_while_loading_keeps_position_when_result_expands(self) -> None:
        card = self.make_card(QRect(260, 300, 700, 220))
        card.show_loading()
        card.show()
        self.app.processEvents()
        QTest.qWait(30)
        original = card.pos()

        self._drag_widget(card.drag_handle, -60, 90)
        moved = card.pos()
        self.assertTrue(card._user_positioned)
        self.assertEqual(moved, original + QPoint(-60, 90))

        card.show_translating(
            "The quick brown fox jumps over the lazy dog.\n"
            "Artificial intelligence is changing the way we work."
        )
        self.app.processEvents()
        self.assertEqual(card.pos(), moved)

        card.show_success(
            "The quick brown fox jumps over the lazy dog.\n"
            "Artificial intelligence is changing the way we work.",
            "敏捷的棕色狐狸跳过了那只懒狗。\n人工智能正在改变我们的工作方式。",
            "微软 Bing",
            elapsed_seconds=1.4,
        )
        self.app.processEvents()
        self.assertEqual(card.pos(), moved)

    def test_real_window_point_hit_test_distinguishes_inside_and_outside(self) -> None:
        card = self.make_card(QRect(400, 220, 300, 80))
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        card._activate_self()
        self.app.processEvents()
        QTest.qWait(30)
        root = int(card.winId())
        center = card.mapToGlobal(card.rect().center())
        self.assertTrue(is_point_in_window_root(center.x(), center.y(), root))
        area = QApplication.primaryScreen().availableGeometry()
        outside = QPoint(area.left() + 2, area.top() + 2)
        self.assertFalse(is_point_in_window_root(outside.x(), outside.y(), root))

    def test_foreground_left_closes_visible_card(self) -> None:
        card = self.make_card()
        card.show_success("Hello", "你好", "微软 Bing")
        card.show()
        self.app.processEvents()
        with patch("yixuan.result_card.get_foreground_hwnd", return_value=int(card.winId())):
            card._close_if_foreground_left()
        self.assertTrue(card.isVisible())
        with patch("yixuan.result_card.get_foreground_hwnd", return_value=0):
            card._close_if_foreground_left()
        self.app.processEvents()
        self.assertFalse(self._visible(card))


if __name__ == "__main__":
    unittest.main()
