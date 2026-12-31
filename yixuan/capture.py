from __future__ import annotations

import math
import time
from dataclasses import dataclass

import mss
from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QApplication, QWidget

from .logging_setup import get_logger
from .theme import ACCENT
from .winutil import (
    PhysicalMonitor,
    force_foreground,
    get_cursor_position_physical,
    get_physical_monitors,
)

logger = get_logger()


@dataclass
class MonitorSnapshot:
    name: str
    logical_rect: QRect
    physical: PhysicalMonitor
    qimage: QImage
    pil_image: Image.Image


@dataclass
class SelectionResult:
    crop: Image.Image
    logical_rect: QRect
    physical_rect: tuple[int, int, int, int]
    screen_name: str


def _match_physical_monitors(screens) -> list[PhysicalMonitor]:
    physical = get_physical_monitors()
    by_name = {monitor.name.lower(): monitor for monitor in physical}
    matched: list[PhysicalMonitor] = []
    remaining = list(physical)
    for screen in screens:
        name = screen.name().lower()
        candidate = by_name.get(name)
        if candidate is None and remaining:
            candidate = remaining[0]
        if candidate is None:
            # Extremely defensive fallback; Qt normally exposes at least one screen.
            geometry = screen.geometry()
            candidate = PhysicalMonitor(
                name=screen.name(),
                left=geometry.left(),
                top=geometry.top(),
                right=geometry.right() + 1,
                bottom=geometry.bottom() + 1,
                primary=screen == QApplication.primaryScreen(),
            )
        matched.append(candidate)
        if candidate in remaining:
            remaining.remove(candidate)
    return matched


def capture_snapshots() -> list[MonitorSnapshot]:
    screens = QApplication.screens()
    physical_monitors = _match_physical_monitors(screens)
    snapshots: list[MonitorSnapshot] = []
    with mss.mss() as sct:
        for screen, physical in zip(screens, physical_monitors):
            shot = sct.grab(physical.as_mss_region())
            pil_image = Image.frombytes(
                "RGB", shot.size, shot.bgra, "raw", "BGRX"
            )
            raw = pil_image.tobytes("raw", "RGB")
            qimage = QImage(
                raw,
                pil_image.width,
                pil_image.height,
                pil_image.width * 3,
                QImage.Format.Format_RGB888,
            ).copy()
            snapshots.append(
                MonitorSnapshot(
                    name=screen.name(),
                    logical_rect=screen.geometry(),
                    physical=physical,
                    qimage=qimage,
                    pil_image=pil_image,
                )
            )
    return snapshots


class SelectionOverlay(QWidget):
    finished = Signal(object)

    def __init__(self, snapshot: MonitorSnapshot) -> None:
        super().__init__(None)
        self.snapshot = snapshot
        self._drag_start: QPointF | None = None
        self._drag_current: QPointF | None = None
        self._selecting = False
        self._completed = False
        self._cursor_pos: QPointF | None = None
        self._warning_until = 0.0

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(snapshot.logical_rect)
        self.setWindowTitle("你好，世界 - 框选英文")

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.raise_()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        target = QRectF(self.rect())
        painter.drawImage(target, self.snapshot.qimage)
        painter.fillRect(target, QColor(3, 8, 18, 128))

        selection = self._selection_rect()
        if selection is not None:
            painter.save()
            painter.setClipRect(selection)
            painter.drawImage(target, self.snapshot.qimage)
            painter.restore()

            # Soft outer glow, crisp cyan border and subtle inner white edge.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(56, 189, 248, 55), 7))
            painter.drawRoundedRect(selection.adjusted(-1, -1, 1, 1), 4, 4)
            painter.setPen(QPen(QColor(ACCENT), 2.2))
            painter.drawRoundedRect(selection, 3, 3)
            painter.setPen(QPen(QColor(255, 255, 255, 135), 0.8))
            painter.drawRoundedRect(selection.adjusted(1.2, 1.2, -1.2, -1.2), 2.5, 2.5)

            # Corner handles.
            painter.setPen(QPen(QColor("#0EA5E9"), 1.5))
            painter.setBrush(QColor(255, 255, 255, 245))
            for point in (
                selection.topLeft(),
                selection.topRight(),
                selection.bottomLeft(),
                selection.bottomRight(),
            ):
                painter.drawRoundedRect(
                    QRectF(point.x() - 3.2, point.y() - 3.2, 6.4, 6.4), 1.5, 1.5
                )
            self._draw_size_pill(painter, selection)

        if self._cursor_pos is not None and not self._selecting:
            pen = QPen(QColor(125, 211, 252, 72), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            c = self._cursor_pos
            painter.drawLine(QPointF(0, c.y()), QPointF(self.width(), c.y()))
            painter.drawLine(QPointF(c.x(), 0), QPointF(c.x(), self.height()))

        self._draw_hint(painter)
        painter.end()

    def _selection_rect(self) -> QRectF | None:
        if self._drag_start is None or self._drag_current is None:
            return None
        rect = QRectF(self._drag_start, self._drag_current).normalized()
        rect = rect.intersected(QRectF(self.rect()))
        if rect.width() < 1 or rect.height() < 1:
            return None
        return rect

    def _draw_size_pill(self, painter: QPainter, selection: QRectF) -> None:
        text = f"{int(round(selection.width()))} × {int(round(selection.height()))}"
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        width = metrics.horizontalAdvance(text) + 18
        height = 25
        x = selection.left()
        y = selection.top() - height - 8
        if y < 12:
            y = selection.top() + 8
        if x + width > self.width() - 8:
            x = self.width() - width - 8
        pill = QRectF(x, y, width, height)
        painter.setPen(QPen(QColor(125, 211, 252, 90), 1))
        painter.setBrush(QColor(9, 22, 38, 225))
        painter.drawRoundedRect(pill, 8, 8)
        painter.setPen(QColor("#E0F2FE"))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_hint(self, painter: QPainter) -> None:
        warning = time.monotonic() < self._warning_until
        title = "选区太小，请重新拖动" if warning else "拖动框选英文"
        tail = "" if warning else "  ·  右键或 Esc 取消"
        title_font = QFont("Microsoft YaHei UI")
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        tail_font = QFont("Microsoft YaHei UI")
        tail_font.setPixelSize(11)
        tail_font.setWeight(QFont.Weight.Normal)

        title_metrics = QFontMetricsF(title_font)
        tail_metrics = QFontMetricsF(tail_font)
        title_width = title_metrics.horizontalAdvance(title)
        tail_width = tail_metrics.horizontalAdvance(tail)
        total_width = title_width + tail_width + 44
        height = 38
        x = (self.width() - total_width) / 2
        y = 20
        bar = QRectF(x, y, total_width, height)

        painter.setPen(
            QPen(QColor(248, 113, 113, 120) if warning else QColor(125, 211, 252, 72), 1)
        )
        painter.setBrush(QColor(7, 17, 31, 225))
        painter.drawRoundedRect(bar, 12, 12)

        # Small accent dot / icon.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#F87171" if warning else ACCENT))
        painter.drawEllipse(QPointF(x + 17, y + height / 2), 3.5, 3.5)

        text_x = x + 29
        baseline_y = y + height / 2 + 4.7
        painter.setFont(title_font)
        painter.setPen(QColor("#F8FAFC"))
        painter.drawText(QPointF(text_x, baseline_y), title)
        if tail:
            painter.setFont(tail_font)
            painter.setPen(QColor("#92A6BD"))
            painter.drawText(QPointF(text_x + title_width, baseline_y), tail)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self._complete(None)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position()
            self._drag_current = event.position()
            self._selecting = True
            self.setCursor(Qt.CursorShape.CrossCursor)
            self.update()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._cursor_pos = event.position()
        if self._selecting:
            self._drag_current = event.position()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or not self._selecting:
            return
        self._drag_current = event.position()
        self._selecting = False
        selection = self._selection_rect()
        if selection is None or selection.width() < 8 or selection.height() < 8:
            self._drag_start = None
            self._drag_current = None
            self._warning_until = time.monotonic() + 1.2
            self.update()
            QTimer.singleShot(1250, self.update)
            return
        self._complete(self._make_result(selection))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._complete(None)
            return
        super().keyPressEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._cursor_pos = event.position()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._cursor_pos = None
        self.update()
        super().leaveEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._completed:
            self._completed = True
            self.finished.emit(None)
        super().closeEvent(event)

    def _complete(self, result: SelectionResult | None) -> None:
        if self._completed:
            return
        self._completed = True
        self.finished.emit(result)
        self.close()

    def _make_result(self, selection: QRectF) -> SelectionResult:
        pil = self.snapshot.pil_image
        image_w, image_h = pil.size
        scale_x = image_w / max(1, self.width())
        scale_y = image_h / max(1, self.height())

        left = max(0, min(image_w - 1, int(math.floor(selection.left() * scale_x))))
        top = max(0, min(image_h - 1, int(math.floor(selection.top() * scale_y))))
        right = max(left + 1, min(image_w, int(math.ceil(selection.right() * scale_x))))
        bottom = max(top + 1, min(image_h, int(math.ceil(selection.bottom() * scale_y))))

        # Add a tiny amount of physical padding so tightly framed ascenders and
        # descenders are not clipped during OCR. The visible selection stays exact.
        padding = 4
        crop_left = max(0, left - padding)
        crop_top = max(0, top - padding)
        crop_right = min(image_w, right + padding)
        crop_bottom = min(image_h, bottom + padding)
        crop = pil.crop((crop_left, crop_top, crop_right, crop_bottom)).copy()

        offset = self.snapshot.logical_rect.topLeft()
        logical = selection.toAlignedRect().translated(offset)
        physical = self.snapshot.physical
        physical_rect = (
            physical.left + left,
            physical.top + top,
            right - left,
            bottom - top,
        )
        return SelectionResult(
            crop=crop,
            logical_rect=logical,
            physical_rect=physical_rect,
            screen_name=self.snapshot.name,
        )


class CaptureController(QWidget):
    selection_made = Signal(object)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self) -> None:
        super().__init__(None)
        self._overlays: list[SelectionOverlay] = []
        self._active = False
        self.hide()

    @property
    def is_active(self) -> bool:
        return self._active

    def start(self) -> None:
        if self._active:
            self.cancel()
        try:
            snapshots = capture_snapshots()
        except Exception as exc:
            logger.exception("Screen capture failed")
            self.failed.emit(f"无法截取屏幕：{exc}")
            return
        if not snapshots:
            self.failed.emit("没有检测到可用屏幕")
            return

        self._active = True
        try:
            for snapshot in snapshots:
                overlay = SelectionOverlay(snapshot)
                overlay.finished.connect(self._on_overlay_finished)
                self._overlays.append(overlay)
            for overlay in self._overlays:
                overlay.show()

            cursor_x, cursor_y = get_cursor_position_physical()
            target = self._overlay_for_physical_point(cursor_x, cursor_y)
            if target is None:
                target = self._overlays[0]
            target.raise_()
            target.activateWindow()
            force_foreground(int(target.winId()))
            target.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        except Exception as exc:
            logger.exception("Could not show selection overlay")
            self._close_overlays()
            self._active = False
            self.failed.emit(f"无法打开框选层：{exc}")

    def cancel(self) -> None:
        if not self._active:
            return
        self._active = False
        overlays = list(self._overlays)
        self._overlays.clear()
        for overlay in overlays:
            overlay.close()
        self.cancelled.emit()

    def _overlay_for_physical_point(self, x: int, y: int) -> SelectionOverlay | None:
        for overlay in self._overlays:
            physical = overlay.snapshot.physical
            if physical.left <= x < physical.right and physical.top <= y < physical.bottom:
                return overlay
        return None

    def _on_overlay_finished(self, result: object) -> None:
        if not self._active:
            return
        self._active = False
        overlays = list(self._overlays)
        self._overlays.clear()
        for overlay in overlays:
            if overlay.isVisible():
                overlay.close()
        if isinstance(result, SelectionResult):
            logger.info(
                "Selection completed physical=%s crop=%sx%s",
                result.physical_rect,
                result.crop.width,
                result.crop.height,
            )
            self.selection_made.emit(result)
        else:
            logger.info("Selection cancelled")
            self.cancelled.emit()

    def _close_overlays(self) -> None:
        overlays = list(self._overlays)
        self._overlays.clear()
        for overlay in overlays:
            if overlay.isVisible():
                overlay.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._close_overlays()
        self._active = False
        super().closeEvent(event)
