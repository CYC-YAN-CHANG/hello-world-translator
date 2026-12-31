from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .logging_setup import get_logger
from .theme import (
    RESULT_CARD_QSS,
    RESULT_SOURCE_TEXT,
    RESULT_TEXT,
    RESULT_TEXT_SECONDARY,
)
from .winutil import force_foreground, get_foreground_hwnd

logger = get_logger()

OUTER_MARGIN = 0
CARD_WIDTH = 484
CARD_PADDING_X = 24
CONTENT_WIDTH = CARD_WIDTH - OUTER_MARGIN * 2 - CARD_PADDING_X * 2
# First placement reserves room for the expanded result layout (a typical
# four-line translation plus the English source panel).  The card then grows
# downward from that fixed top edge, so loading -> translating -> success
# never makes the window jump to the other side of the selection.
RESULT_RESERVED_HEIGHT = 512

_VIEW_BASE_QSS = (
    "QTextBrowser { background: transparent; border: none; padding: 0;"
    " selection-background-color: #D2E3FC; selection-color: #202124; }"
    "QScrollBar:vertical { width: 6px; background: transparent; margin: 2px 0; }"
    "QScrollBar::handle:vertical { background: #BDC1C6; min-height: 24px; border-radius: 3px; }"
    "QScrollBar::handle:vertical:hover { background: #9AA0A6; }"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
    "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
)


class SelectableTextView(QTextBrowser):
    def __init__(self, object_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFrameShadow(QFrame.Shadow.Plain)
        self.setContentsMargins(0, 0, 0, 0)
        self.document().setDocumentMargin(0)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet(_VIEW_BASE_QSS)
        self._min_height = 0
        self._natural_height = 0

    def set_text(
        self,
        text: str,
        *,
        pixel_size: int,
        weight: QFont.Weight,
        color: str,
        min_height: int,
        max_height: int,
    ) -> None:
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(pixel_size)
        font.setWeight(weight)
        self.setFont(font)
        self.document().setDefaultFont(font)
        self.setStyleSheet(
            _VIEW_BASE_QSS + f"QTextBrowser {{ color: {color}; }}"
        )
        self.document().setPlainText(text)
        self.document().setTextWidth(CONTENT_WIDTH)
        content_height = self.document().size().height()
        desired = int(math.ceil(content_height)) + 7
        if desired > max_height:
            self.document().setTextWidth(CONTENT_WIDTH - 12)
            desired = int(math.ceil(self.document().size().height())) + 7
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        else:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._min_height = min_height
        self._natural_height = desired
        self.setFixedHeight(max(min_height, min(max_height, desired)))
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.setTextCursor(cursor)

    def shrink_by(self, amount: int) -> int:
        """Give up viewport height so an expanded card never has to move."""
        if amount <= 0:
            return 0
        current = self.height()
        target = max(self._min_height, current - amount)
        if target >= current:
            return 0
        self.setFixedHeight(target)
        if target < self._natural_height:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        return current - target


class DragGrip(QWidget):
    """A quiet six-dot grip that hints the header can be moved."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(12, 24)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#BDC1C6"))
        for x in (3.5, 8.5):
            for y in (7.0, 12.0, 17.0):
                painter.drawEllipse(QPointF(x, y), 1.25, 1.25)
        painter.end()


class LanguageDirectionArrow(QWidget):
    """A vector arrow that stays optically centered with both language labels."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("languageArrow")
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAccessibleName("翻译方向：英语到简体中文")

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor("#9AA0A6"), 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        center_y = self.height() / 2.0
        start_x = 2.5
        end_x = 13.5
        head = 3.6
        painter.drawLine(QPointF(start_x, center_y), QPointF(end_x, center_y))
        painter.drawLine(
            QPointF(end_x - head, center_y - head), QPointF(end_x, center_y)
        )
        painter.drawLine(
            QPointF(end_x - head, center_y + head), QPointF(end_x, center_y)
        )
        painter.end()


class DragHandle(QFrame):
    """Drag the result card by its header while preserving child controls."""

    def __init__(self, owner: ResultCard) -> None:
        super().__init__(owner.card)
        self._owner = owner
        self._press_global: QPoint | None = None
        self._last_global: QPoint | None = None
        self._dragging = False
        self.setObjectName("dragHandle")
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("按住标题栏可拖动")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._last_global = QPoint(self._press_global)
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press_global is None:
            super().mouseMoveEvent(event)
            return
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            event.accept()
            return
        current = event.globalPosition().toPoint()
        if not self._dragging:
            if (current - self._press_global).manhattanLength() < QApplication.startDragDistance():
                event.accept()
                return
            self._dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            delta = current - self._press_global
        else:
            assert self._last_global is not None
            delta = current - self._last_global
        self._last_global = current
        self._owner._move_dragged_window(delta, current)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._press_global is not None:
            current = event.globalPosition().toPoint()
            if self._dragging and self._last_global is not None:
                delta = current - self._last_global
                if not delta.isNull():
                    self._owner._move_dragged_window(delta, current)
                self._owner._finish_window_drag(current)
            self._press_global = None
            self._last_global = None
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)


class ResultCard(QWidget):
    retry_requested = Signal()
    reselect_requested = Signal()
    closed = Signal()

    def __init__(self, anchor_rect: QRect, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.anchor_rect = QRect(anchor_rect)
        self._mode = "loading"
        self._source_text = ""
        self._translation_text = ""
        self._provider_name = ""
        self._ever_active = False
        self._closing = False
        self._closed_emitted = False
        self._copy_reset_token = 0
        self._user_positioned = False
        self._placed = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle("你好，世界 - 翻译结果")
        self.setFixedWidth(CARD_WIDTH)
        self.setMouseTracking(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(OUTER_MARGIN, OUTER_MARGIN, OUTER_MARGIN, OUTER_MARGIN)
        root.setSpacing(0)

        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setMouseTracking(True)
        root.addWidget(self.card)

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(CARD_PADDING_X, 16, CARD_PADDING_X, 16)
        card_layout.setSpacing(0)

        # Header: the title area is a drag handle; close stays independently clickable.
        header = QHBoxLayout()
        header.setSpacing(8)

        self.drag_handle = DragHandle(self)
        drag_layout = QHBoxLayout(self.drag_handle)
        drag_layout.setContentsMargins(0, 0, 0, 0)
        drag_layout.setSpacing(10)

        logo = QLabel("你")
        logo.setObjectName("logoBadge")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(30, 30)
        logo.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        drag_layout.addWidget(logo)

        brand_box = QVBoxLayout()
        brand_box.setSpacing(1)
        brand_title = QLabel("你好，世界")
        brand_title.setObjectName("brandTitle")
        brand_subtitle = QLabel("框选即译")
        brand_subtitle.setObjectName("eyebrow")
        brand_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        brand_subtitle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        brand_box.addWidget(brand_title)
        brand_box.addWidget(brand_subtitle)
        drag_layout.addLayout(brand_box)
        drag_layout.addStretch(1)

        self.badge = QLabel("正在识别")
        self.badge.setObjectName("badge")
        self.badge.setProperty("kind", "muted")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        drag_layout.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.drag_grip = DragGrip(self.drag_handle)
        drag_layout.addWidget(self.drag_grip, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.drag_handle, 1)

        self.close_button = QPushButton("×")
        self.close_button.setObjectName("closeButton")
        self.close_button.setFixedSize(28, 28)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setToolTip("关闭（Esc）")
        self.close_button.setAccessibleName("关闭翻译结果")
        self.close_button.clicked.connect(self.close)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        card_layout.addLayout(header)

        # Language strip: source, vector arrow and target share one centered
        # grid row. The underline occupies its own row so it cannot pull the
        # target text off the optical center line.
        language_grid = QGridLayout()
        language_grid.setContentsMargins(0, 0, 0, 0)
        language_grid.setHorizontalSpacing(8)
        language_grid.setVerticalSpacing(3)

        self.language_source = QLabel("英语")
        self.language_source.setObjectName("languageSource")
        self.language_source.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.language_source.setFixedHeight(16)

        self.language_arrow = LanguageDirectionArrow(self.card)

        self.language_target = QLabel("简体中文")
        self.language_target.setObjectName("languageTarget")
        self.language_target.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.language_target.setFixedHeight(16)

        self.language_underline = QFrame()
        self.language_underline.setObjectName("languageUnderline")
        self.language_underline.setFixedSize(44, 3)

        language_grid.addWidget(
            self.language_source, 0, 0, Qt.AlignmentFlag.AlignVCenter
        )
        language_grid.addWidget(
            self.language_arrow, 0, 1, Qt.AlignmentFlag.AlignVCenter
        )
        language_grid.addWidget(
            self.language_target, 0, 2, Qt.AlignmentFlag.AlignVCenter
        )
        language_grid.addWidget(
            self.language_underline, 1, 2, Qt.AlignmentFlag.AlignLeft
        )
        language_grid.setColumnStretch(3, 1)
        card_layout.addSpacing(11)
        card_layout.addLayout(language_grid)
        card_layout.addSpacing(15)

        # Main translation area: the Chinese result is the primary visual focus.
        translation_header = QHBoxLayout()
        translation_header.setSpacing(0)
        self.translation_label = QLabel("中文译文")
        self.translation_label.setObjectName("translationLabel")
        translation_header.addWidget(self.translation_label)
        translation_header.addStretch(1)
        card_layout.addLayout(translation_header)
        card_layout.addSpacing(6)

        self.translation_view = SelectableTextView("translationView", self.card)
        self.translation_view.setAccessibleName("中文译文")
        card_layout.addWidget(self.translation_view)

        self.detail_label = QLabel("")
        self.detail_label.setObjectName("detailLabel")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.detail_label.hide()
        card_layout.addSpacing(7)
        card_layout.addWidget(self.detail_label)

        # Source area: a soft neutral reading surface keeps the English clear
        # without competing with the Chinese result.
        self.source_box = QFrame(self.card)
        self.source_box.setObjectName("sourcePanel")
        self.source_box.setMouseTracking(True)
        source_layout = QVBoxLayout(self.source_box)
        source_layout.setContentsMargins(14, 10, 14, 11)
        source_layout.setSpacing(0)

        source_header = QHBoxLayout()
        source_header.setSpacing(0)
        self.source_label = QLabel("英文原文")
        self.source_label.setObjectName("sourceLabel")
        source_header.addWidget(self.source_label)
        source_header.addStretch(1)
        source_layout.addLayout(source_header)
        source_layout.addSpacing(5)

        self.source_view = SelectableTextView("sourceView", self.source_box)
        self.source_view.setAccessibleName("英文原文")
        source_layout.addWidget(self.source_view)
        self.source_box.hide()
        card_layout.addSpacing(14)
        card_layout.addWidget(self.source_box)

        # Footer
        self.footer = QHBoxLayout()
        self.footer.setSpacing(8)
        self.status_label = QLabel("")
        self.status_label.setObjectName("statusLabel")
        self.footer.addWidget(self.status_label)
        self.footer.addStretch(1)

        self.secondary_button = QPushButton("取消")
        self.secondary_button.setObjectName("secondaryButton")
        self.secondary_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary_button.setAccessibleName("次要操作")
        self.secondary_button.clicked.connect(self._on_secondary)
        self.footer.addWidget(self.secondary_button)

        self.primary_button = QPushButton("复制译文")
        self.primary_button.setObjectName("primaryButton")
        self.primary_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary_button.setAccessibleName("复制译文")
        self.primary_button.clicked.connect(self._on_primary)
        self.footer.addWidget(self.primary_button)
        card_layout.addSpacing(14)
        card_layout.addLayout(self.footer)

        self.auto_close_timer = QTimer(self)
        self.auto_close_timer.setSingleShot(True)
        self.auto_close_timer.timeout.connect(self.close)
        # Owned by the card so closing (and deleting) the card cancels any
        # pending "已复制 ✓" reset instead of firing into a dead C++ object.
        self.copy_reset_timer = QTimer(self)
        self.copy_reset_timer.setSingleShot(True)
        self.copy_reset_timer.timeout.connect(self._on_copy_reset_timeout)
        self.setStyleSheet(RESULT_CARD_QSS)

    def show_loading(self, title: str = "正在识别英文…") -> None:
        self.auto_close_timer.stop()
        self.copy_reset_timer.stop()
        self._mode = "loading"
        self._source_text = ""
        self._translation_text = ""
        self._provider_name = ""
        self._set_badge("正在识别", "muted")
        self.translation_view.set_text(
            title,
            pixel_size=14,
            weight=QFont.Weight.Medium,
            color=RESULT_TEXT_SECONDARY,
            min_height=44,
            max_height=92,
        )
        self.detail_label.hide()
        self._show_source("")
        self.secondary_button.setText("取消")
        self.secondary_button.show()
        self.primary_button.hide()
        self.status_label.setText("")
        self._relayout()

    def show_translating(self, source: str) -> None:
        self.auto_close_timer.stop()
        self.copy_reset_timer.stop()
        self._mode = "translating"
        self._source_text = source
        self._translation_text = ""
        self._provider_name = ""
        self._set_badge("正在翻译", "muted")
        self.translation_view.set_text(
            "正在生成中文译文…",
            pixel_size=14,
            weight=QFont.Weight.Medium,
            color=RESULT_TEXT_SECONDARY,
            min_height=44,
            max_height=92,
        )
        self.detail_label.hide()
        self._show_source(source)
        self.secondary_button.setText("取消")
        self.secondary_button.show()
        self.primary_button.hide()
        self.status_label.setText("")
        self._relayout()

    def show_success(
        self,
        source: str,
        translation: str,
        provider_name: str,
        elapsed_seconds: float | None = None,
    ) -> None:
        self.auto_close_timer.stop()
        self.copy_reset_timer.stop()
        self._mode = "success"
        self._source_text = source
        self._translation_text = translation
        self._provider_name = provider_name
        elapsed = f" · {elapsed_seconds:.1f}s" if elapsed_seconds is not None else ""
        self._set_badge(f"翻译完成{elapsed}", "success")
        self.translation_view.set_text(
            translation,
            pixel_size=24,
            weight=QFont.Weight.DemiBold,
            color=RESULT_TEXT,
            min_height=64,
            max_height=330,
        )
        self.detail_label.hide()
        self._show_source(source)
        self.secondary_button.setText("重新框选")
        self.secondary_button.show()
        self.primary_button.setText("复制译文")
        self.primary_button.setAccessibleName("复制译文")
        self.primary_button.show()
        self.primary_button.setEnabled(True)
        self.status_label.setText(self._provider_name)
        self._relayout()
        self.auto_close_timer.start(40_000)

    def show_error(
        self,
        title: str,
        detail: str,
        source: str = "",
        allow_retry: bool = False,
        badge_text: str | None = None,
    ) -> None:
        self.auto_close_timer.stop()
        self.copy_reset_timer.stop()
        self._mode = "error_retry" if allow_retry else "error"
        self._source_text = source
        self._translation_text = ""
        self._provider_name = ""
        if badge_text is None:
            badge_text = "翻译失败" if allow_retry else "未识别"
        self._set_badge(badge_text, "error")
        self.translation_view.set_text(
            title,
            pixel_size=17,
            weight=QFont.Weight.Bold,
            color=RESULT_TEXT,
            min_height=38,
            max_height=88,
        )
        self.detail_label.setText(detail)
        self.detail_label.show()
        self._show_source(source)
        self.secondary_button.setText("重新框选")
        self.secondary_button.show()
        if allow_retry:
            self.primary_button.setText("重试翻译")
            self.primary_button.setAccessibleName("重试翻译")
            self.primary_button.show()
            self.primary_button.setEnabled(True)
        else:
            self.primary_button.hide()
        self.status_label.setText("")
        self._relayout()
        self.auto_close_timer.start(45_000)

    def _set_badge(self, text: str, kind: str) -> None:
        self.badge.setText(text)
        self.badge.setProperty("kind", kind)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def _show_source(self, source: str) -> None:
        source = source.strip()
        if not source:
            self.source_box.hide()
            return
        self.source_view.set_text(
            source,
            pixel_size=15,
            weight=QFont.Weight.Medium,
            color=RESULT_SOURCE_TEXT,
            min_height=24,
            max_height=168,
        )
        self.source_box.show()

    def _relayout(self) -> None:
        self.layout().activate()
        self.adjustSize()
        if not self.isVisible():
            return
        if self._placed or self._user_positioned:
            # Once on screen the window keeps its top-left corner across state
            # changes. If the expanded content would not fit below that edge,
            # let the text views scroll inside the card instead of moving it.
            self._fit_within_available_height()
        else:
            self._position_near_anchor()
            self._placed = True

    def _screen_for_position(self, preferred_global: QPoint | None = None):
        if preferred_global is not None:
            screen = QApplication.screenAt(preferred_global)
            if screen is not None:
                return screen
        screen = QApplication.screenAt(self.frameGeometry().center())
        if screen is not None:
            return screen
        screen = QApplication.screenAt(self.anchor_rect.center())
        if screen is not None:
            return screen
        return QApplication.primaryScreen()

    def _fit_within_available_height(self) -> None:
        screen = self._screen_for_position()
        if screen is None:
            return
        available = screen.availableGeometry()
        room = available.bottom() - 5 - self.y()
        for _ in range(4):
            overflow = self.height() - room
            if overflow <= 0:
                return
            shrunk = self.translation_view.shrink_by(overflow)
            if shrunk == 0 and self.source_box.isVisible():
                shrunk = self.source_view.shrink_by(overflow)
            if shrunk == 0:
                break
            # Nested layouts cache their hints; invalidate both levels before
            # asking the top-level window to shrink to the new content height.
            self.card.updateGeometry()
            self.card.layout().invalidate()
            self.card.layout().activate()
            self.layout().invalidate()
            self.layout().activate()
            self.adjustSize()
        if self.height() > room:
            # Extremely small work area: keep the whole card visible.
            self._clamp_to_screen()

    def _clamp_position(
        self,
        position: QPoint,
        available: QRect,
        *,
        reserve_height: int | None = None,
    ) -> QPoint:
        width = self.width()
        height = self.height() if reserve_height is None else reserve_height
        min_x = available.left() + 6
        max_x = available.right() - width - 5
        if max_x < min_x:
            x = min_x
        else:
            x = max(min_x, min(position.x(), max_x))
        min_y = available.top() + 6
        max_y = available.bottom() - height - 5
        if max_y < min_y:
            y = min_y
        else:
            y = max(min_y, min(position.y(), max_y))
        return QPoint(int(x), int(y))

    def _position_near_anchor(self) -> None:
        screen = QApplication.screenAt(self.anchor_rect.center())
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        gap = 8
        min_y = available.top() + 6
        max_y = available.bottom() - 5
        # Reserve the expanded result height so a card shown below the
        # selection still fits once the translation and source panel arrive.
        reserve = max(RESULT_RESERVED_HEIGHT, self.height())
        reserve = min(reserve, max(self.height(), available.height() - 12))
        below_y = self.anchor_rect.bottom() + gap
        above_y = self.anchor_rect.top() - reserve - gap
        room_below = max_y - below_y - reserve
        room_above = above_y - min_y
        if room_below >= 0:
            y = below_y
        elif room_above >= 0:
            y = above_y
        elif room_below >= room_above:
            # Neither side fits the whole card: stay on the roomier side and
            # keep the reserved layout on screen from the first frame.
            y = max_y - reserve
        else:
            y = min_y
        x = self.anchor_rect.left() - OUTER_MARGIN
        self.move(self._clamp_position(QPoint(int(x), int(y)), available))

    def _clamp_to_screen(self, preferred_global: QPoint | None = None) -> None:
        screen = self._screen_for_position(preferred_global)
        if screen is None:
            return
        self.move(self._clamp_position(self.pos(), screen.availableGeometry()))

    def _move_dragged_window(self, delta: QPoint, cursor_global: QPoint) -> None:
        self._user_positioned = True
        screen = self._screen_for_position(cursor_global)
        target = self.pos() + delta
        if screen is None:
            self.move(target)
            return
        self.move(
            self._clamp_position(
                target,
                screen.availableGeometry(),
                reserve_height=self._drag_reserve_height(),
            )
        )

    def _drag_reserve_height(self) -> int:
        # Keep enough space below a dragged in-progress card for the result to
        # grow into, so dragging while OCR/translation runs never triggers a
        # later upward jump when the success layout arrives.
        if self._mode in {"loading", "translating", "error_retry"}:
            return max(self.height(), RESULT_RESERVED_HEIGHT)
        return self.height()

    def _finish_window_drag(self, cursor_global: QPoint) -> None:
        if not self._user_positioned:
            return
        screen = self._screen_for_position(cursor_global)
        if screen is None:
            return
        self.move(
            self._clamp_position(
                self.pos(),
                screen.availableGeometry(),
                reserve_height=self._drag_reserve_height(),
            )
        )

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._relayout()
        QTimer.singleShot(0, self._activate_self)

    def _activate_self(self) -> None:
        if not self.isVisible():
            return
        self.raise_()
        self.activateWindow()
        force_foreground(int(self.winId()))
        self.close_button.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                self._ever_active = True
            elif self._ever_active and self.isVisible():
                QTimer.singleShot(160, self._close_if_foreground_left)
        super().changeEvent(event)

    def _close_if_foreground_left(self) -> None:
        if not self.isVisible() or self._closing:
            return
        if get_foreground_hwnd() != int(self.winId()):
            self.close()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        if (
            event.key() == Qt.Key.Key_C
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
            and self._translation_text
            and not self.translation_view.hasFocus()
        ):
            self._copy_translation()
            return
        super().keyPressEvent(event)

    def _on_primary(self) -> None:
        if self._mode == "success":
            self._copy_translation()
        elif self._mode == "error_retry":
            self.primary_button.setEnabled(False)
            self.primary_button.setText("正在重试…")
            self.status_label.setText("正在重新连接翻译服务")
            self.retry_requested.emit()

    def _on_secondary(self) -> None:
        if self._mode == "loading" or self._mode == "translating":
            self.close()
            return
        self.reselect_requested.emit()
        self.close()

    def _copy_translation(self) -> None:
        if not self._translation_text:
            return
        clipboard = QApplication.clipboard()
        clipboard.setText(self._translation_text)
        self._copy_reset_token += 1
        self.primary_button.setText("已复制 ✓")
        self.status_label.setText("已复制到剪贴板")
        self.auto_close_timer.start(20_000)
        self.copy_reset_timer.start(1800)

    def _on_copy_reset_timeout(self) -> None:
        self._reset_copy_button(self._copy_reset_token)

    def _reset_copy_button(self, token: int) -> None:
        if token != self._copy_reset_token or self._mode != "success":
            return
        self.primary_button.setText("复制译文")
        self.status_label.setText(self._provider_name)

    def enterEvent(self, event) -> None:  # noqa: N802
        self.auto_close_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._mode in {"success", "error", "error_retry"}:
            self.auto_close_timer.start(15_000)
        super().leaveEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        self.auto_close_timer.stop()
        if not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()
        super().closeEvent(event)
