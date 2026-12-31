from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt

from tests.qt_support import ensure_qt_app
from yixuan import capture as capture_module
from yixuan.capture import (
    CaptureController,
    MonitorSnapshot,
    SelectionOverlay,
    SelectionResult,
    _match_physical_monitors,
)
from yixuan.winutil import PhysicalMonitor


def make_snapshot(
    *,
    physical: PhysicalMonitor | None = None,
    logical: QRect | None = None,
    size: tuple[int, int] = (2000, 1000),
) -> MonitorSnapshot:
    physical = physical or PhysicalMonitor("DISPLAY1", 2000, 0, 4000, 1000, True)
    logical = logical or QRect(1000, 0, 1000, 500)
    pil = Image.new("RGB", size, (36, 46, 58))
    raw = pil.tobytes("raw", "RGB")
    qimage = QImage(
        raw,
        pil.width,
        pil.height,
        pil.width * 3,
        QImage.Format.Format_RGB888,
    ).copy()
    return MonitorSnapshot(
        name="DISPLAY1",
        logical_rect=logical,
        physical=physical,
        qimage=qimage,
        pil_image=pil,
    )


class MonitorMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def test_matches_physical_monitors_by_name_then_fallback(self) -> None:
        monitors = [
            PhysicalMonitor("DISPLAY2", 1920, 0, 3840, 1080, False),
            PhysicalMonitor("DISPLAY1", 0, 0, 1920, 1080, True),
        ]
        screens = [
            SimpleNamespace(name=lambda: "display1", geometry=lambda: QRect(0, 0, 1536, 864)),
            SimpleNamespace(name=lambda: "unknown", geometry=lambda: QRect(1536, 0, 1536, 864)),
        ]
        with patch.object(capture_module, "get_physical_monitors", return_value=monitors):
            matched = _match_physical_monitors(screens)
        self.assertEqual([m.name for m in matched], ["DISPLAY1", "DISPLAY2"])
        self.assertEqual(matched[0].left, 0)
        self.assertEqual(matched[1].left, 1920)

    def test_overlay_for_physical_point_respects_half_open_monitor_bounds(self) -> None:
        left_overlay = SimpleNamespace(
            snapshot=SimpleNamespace(
                physical=PhysicalMonitor("LEFT", 0, 0, 1920, 1080, True)
            )
        )
        right_overlay = SimpleNamespace(
            snapshot=SimpleNamespace(
                physical=PhysicalMonitor("RIGHT", 1920, 0, 3840, 1080, False)
            )
        )
        fake_controller = SimpleNamespace(_overlays=[left_overlay, right_overlay])

        self.assertIs(
            CaptureController._overlay_for_physical_point(fake_controller, 1919, 1079),
            left_overlay,
        )
        self.assertIs(
            CaptureController._overlay_for_physical_point(fake_controller, 1920, 0),
            right_overlay,
        )
        self.assertIsNone(
            CaptureController._overlay_for_physical_point(fake_controller, 3840, 0)
        )
        self.assertIsNone(
            CaptureController._overlay_for_physical_point(fake_controller, 500, -1)
        )


class SelectionGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self.snapshot = make_snapshot()
        self.overlay = SelectionOverlay(self.snapshot)

    def tearDown(self) -> None:
        try:
            self.overlay.close()
        except RuntimeError:
            pass

    def test_overlay_uses_product_brand_in_window_title(self) -> None:
        self.assertEqual(self.overlay.windowTitle(), "你好，世界 - 框选英文")

    def test_maps_logical_selection_to_physical_pixels_and_crop(self) -> None:
        result = self.overlay._make_result(QRectF(100, 50, 200, 100))

        # Logical widget is 1000x500 while the captured monitor is 2000x1000.
        self.assertEqual(result.physical_rect, (2200, 100, 400, 200))
        self.assertEqual(result.logical_rect, QRect(1100, 50, 200, 100))
        self.assertEqual(result.screen_name, "DISPLAY1")
        # Four physical pixels of padding are included on every side.
        self.assertEqual(result.crop.size, (408, 208))
        self.assertEqual(result.crop.getpixel((0, 0)), (36, 46, 58))

    def test_125_percent_dpi_drag_maps_logical_widget_to_physical_crop(self) -> None:
        snapshot = make_snapshot(
            physical=PhysicalMonitor("DISPLAY1", 0, 0, 1920, 1080, True),
            logical=QRect(0, 0, 1536, 864),
            size=(1920, 1080),
        )
        overlay = SelectionOverlay(snapshot)
        try:
            # A physical mouse drag from (220, 230) to (1500, 680) arrives in
            # this 1.25x widget as logical local coordinates (176, 184) to
            # (1200, 544). The crop must stay at the real physical position.
            result = overlay._make_result(QRectF(176, 184, 1024, 360))
        finally:
            overlay.close()

        self.assertEqual(result.physical_rect, (220, 230, 1280, 450))
        self.assertEqual(result.logical_rect, QRect(176, 184, 1024, 360))
        self.assertEqual(result.crop.size, (1288, 458))

    def test_padding_is_clamped_at_monitor_edges(self) -> None:
        left_top = self.overlay._make_result(QRectF(0, 0, 5, 5))
        self.assertEqual(left_top.physical_rect, (2000, 0, 10, 10))
        self.assertEqual(left_top.crop.size, (14, 14))

        right_bottom = self.overlay._make_result(QRectF(995, 495, 5, 5))
        self.assertEqual(right_bottom.physical_rect, (3990, 990, 10, 10))
        self.assertEqual(right_bottom.crop.size, (14, 14))

    def test_reverse_drag_is_normalized_and_clamped_to_widget(self) -> None:
        self.overlay._drag_start = QPointF(300, 200)
        self.overlay._drag_current = QPointF(100, 50)
        selection = self.overlay._selection_rect()
        self.assertIsNotNone(selection)
        assert selection is not None
        self.assertEqual(selection, QRectF(100, 50, 200, 150))

        self.overlay._drag_start = QPointF(900, 450)
        self.overlay._drag_current = QPointF(1200, 900)
        selection = self.overlay._selection_rect()
        self.assertIsNotNone(selection)
        assert selection is not None
        self.assertEqual(selection, QRectF(900, 450, 100, 50))

    def test_selection_smaller_than_one_pixel_is_none(self) -> None:
        self.overlay._drag_start = QPointF(10, 10)
        self.overlay._drag_current = QPointF(10.5, 10.5)
        self.assertIsNone(self.overlay._selection_rect())

    def test_completion_signal_is_emitted_only_once(self) -> None:
        finished: list[object] = []
        self.overlay.finished.connect(finished.append)
        self.overlay._complete(None)
        self.overlay._complete(self.overlay._make_result(QRectF(10, 10, 20, 20)))
        self.assertEqual(finished, [None])

    def test_right_click_and_escape_cancel_selection(self) -> None:
        for action in ("right", "escape"):
            overlay = SelectionOverlay(self.snapshot)
            finished: list[object] = []
            overlay.finished.connect(finished.append)
            if action == "right":
                QTest.mouseClick(overlay, Qt.MouseButton.RightButton)
            else:
                QTest.keyClick(overlay, Qt.Key.Key_Escape)
            self.assertEqual(finished, [None])
            self.assertEqual(len(finished), 1)


class CaptureControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def test_cancel_closes_overlays_and_emits_once(self) -> None:
        snapshots = [make_snapshot()]
        controller = CaptureController()
        cancelled: list[bool] = []
        controller.cancelled.connect(lambda: cancelled.append(True))
        with (
            patch.object(capture_module, "capture_snapshots", return_value=snapshots),
            patch.object(capture_module, "get_cursor_position_physical", return_value=(2100, 100)),
            patch.object(capture_module.SelectionOverlay, "show"),
            patch.object(capture_module, "force_foreground", return_value=True),
        ):
            controller.start()
            self.assertTrue(controller.is_active)
            self.assertEqual(len(controller._overlays), 1)
            controller.cancel()
            controller.cancel()
        self.assertFalse(controller.is_active)
        self.assertEqual(cancelled, [True])
        self.assertEqual(controller._overlays, [])

    def test_overlay_completion_emits_selection_once_and_closes_all(self) -> None:
        snapshots = [make_snapshot(), make_snapshot(logical=QRect(0, 0, 1000, 500))]
        controller = CaptureController()
        selected: list[object] = []
        cancelled: list[bool] = []
        controller.selection_made.connect(selected.append)
        controller.cancelled.connect(lambda: cancelled.append(True))
        with (
            patch.object(capture_module, "capture_snapshots", return_value=snapshots),
            patch.object(capture_module, "get_cursor_position_physical", return_value=(2100, 100)),
            patch.object(capture_module.SelectionOverlay, "show"),
            patch.object(capture_module, "force_foreground", return_value=True),
        ):
            controller.start()
            overlays = list(controller._overlays)
            result = overlays[0]._make_result(QRectF(10, 10, 80, 40))
            overlays[0]._complete(result)
        self.assertFalse(controller.is_active)
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], result)
        self.assertEqual(cancelled, [])
        self.assertEqual(controller._overlays, [])

    def test_capture_failure_is_reported_without_activating_overlay(self) -> None:
        controller = CaptureController()
        errors: list[str] = []
        controller.failed.connect(errors.append)
        with patch.object(capture_module, "capture_snapshots", side_effect=RuntimeError("boom")):
            controller.start()
        self.assertFalse(controller.is_active)
        self.assertEqual(len(errors), 1)
        self.assertIn("boom", errors[0])

    def test_real_qt_drag_completes_and_returns_exact_logical_selection(self) -> None:
        snapshot = make_snapshot()
        overlay = SelectionOverlay(snapshot)
        finished: list[object] = []
        overlay.finished.connect(finished.append)
        overlay.show()
        self.app.processEvents()
        QTest.qWait(30)
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(120, 90))
        QTest.mouseMove(overlay, QPoint(430, 210), delay=20)
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(430, 210))
        self.app.processEvents()
        self.assertEqual(len(finished), 1)
        result = finished[0]
        self.assertIsInstance(result, SelectionResult)
        assert isinstance(result, SelectionResult)
        self.assertGreater(result.logical_rect.width(), 250)
        self.assertGreater(result.logical_rect.height(), 90)
        self.assertGreater(result.crop.width, 500)
        self.assertGreater(result.crop.height, 180)

    def test_small_drag_warns_without_completing(self) -> None:
        snapshot = make_snapshot()
        overlay = SelectionOverlay(snapshot)
        finished: list[object] = []
        overlay.finished.connect(finished.append)
        overlay.show()
        self.app.processEvents()
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
        QTest.mouseMove(overlay, QPoint(103, 103), delay=10)
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(103, 103))
        self.app.processEvents()
        self.assertEqual(finished, [])
        self.assertTrue(overlay.isVisible())
        self.assertGreater(overlay._warning_until, 0.0)
        overlay.close()


class RealCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def test_real_desktop_capture_matches_primary_physical_resolution(self) -> None:
        snapshots = capture_module.capture_snapshots()
        self.assertGreaterEqual(len(snapshots), 1)
        for snapshot in snapshots:
            self.assertGreater(snapshot.pil_image.width * snapshot.pil_image.height, 0)
            self.assertEqual(snapshot.pil_image.size, (snapshot.physical.width, snapshot.physical.height))
            self.assertEqual(snapshot.qimage.size().width(), snapshot.physical.width)
            self.assertEqual(snapshot.qimage.size().height(), snapshot.physical.height)
            self.assertEqual(snapshot.qimage.pixelColor(0, 0).isValid(), True)


if __name__ == "__main__":
    unittest.main()
