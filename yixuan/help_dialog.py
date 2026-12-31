from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .theme import CARD_QSS, HELP_EXTRA_QSS
from .winutil import force_foreground

TRIGGER_LABELS = {
    "xbutton2": "鼠标前进侧键（XButton2）",
    "xbutton1": "鼠标后退侧键（XButton1）",
    "both": "鼠标前进 / 后退两个侧键",
}


class HelpDialog(QDialog):
    """Frameless, reusable quick-start and binding dialog."""

    rebind_requested = Signal()
    try_now = Signal()
    closed = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self._closed_emitted = False
        self._trigger = "xbutton2"
        self._enabled = True
        self._pause_reason = ""
        self.finished.connect(self._emit_closed)

        self.setObjectName("helpWindow")
        self.setWindowTitle("你好，世界 - 使用说明")
        # Tool keeps this transient guide off the Windows taskbar, matching
        # the selection overlay and result card. Only the tray icon remains.
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(False)
        self.setFixedWidth(640)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.card = QFrame()
        self.card.setObjectName("helpCard")
        root.addWidget(self.card)

        body = QVBoxLayout(self.card)
        body.setContentsMargins(28, 24, 28, 24)
        body.setSpacing(0)

        header = QHBoxLayout()
        header.setSpacing(11)
        logo = QLabel("你")
        logo.setObjectName("logoBadge")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(38, 38)
        header.addWidget(logo)

        brand_box = QVBoxLayout()
        brand_box.setSpacing(1)
        brand = QLabel("你好，世界")
        brand.setObjectName("brandTitle")
        brand_sub = QLabel("全局英文框选翻译")
        brand_sub.setObjectName("eyebrow")
        brand_box.addWidget(brand)
        brand_box.addWidget(brand_sub)
        header.addLayout(brand_box)
        header.addStretch(1)

        close_button = QPushButton("×")
        close_button.setObjectName("closeButton")
        close_button.setFixedSize(30, 30)
        close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        close_button.setToolTip("关闭（Esc）")
        close_button.setAccessibleName("关闭使用说明")
        close_button.clicked.connect(self.reject)
        header.addWidget(close_button, 0, Qt.AlignmentFlag.AlignTop)
        body.addLayout(header)

        body.addSpacing(20)

        hero = QLabel("选中即译，用完即隐")
        hero.setObjectName("heroTitle")
        body.addWidget(hero)
        body.addSpacing(7)
        subtitle = QLabel(
            "平时只在系统托盘安静驻留，不占任务栏。需要翻译时，按一下鼠标上侧键即可开始框选。"
        )
        subtitle.setObjectName("heroSubtitle")
        subtitle.setWordWrap(True)
        body.addWidget(subtitle)

        body.addSpacing(17)

        steps_panel = QFrame()
        steps_panel.setObjectName("stepsPanel")
        steps_layout = QVBoxLayout(steps_panel)
        steps_layout.setContentsMargins(16, 15, 16, 15)
        steps_layout.setSpacing(13)
        steps_layout.addWidget(
            self._make_step(
                "1",
                "按下鼠标上侧键",
                "默认使用前进侧键。若你的鼠标侧键顺序不同，可在下方重新绑定。",
            )
        )
        steps_layout.addWidget(
            self._make_step(
                "2",
                "拖动框选屏幕上的英文",
                "松开鼠标后自动截取选区并识别文字；右键或 Esc 可随时取消。",
            )
        )
        steps_layout.addWidget(
            self._make_step(
                "3",
                "查看、复制或重新框选",
                "点击结果卡外部会自动收起；Ctrl+C 可复制译文，也可一键重新框选。",
            )
        )
        body.addWidget(steps_panel)

        body.addSpacing(13)

        trigger_panel = QFrame()
        trigger_panel.setObjectName("triggerPanel")
        trigger_layout = QHBoxLayout(trigger_panel)
        trigger_layout.setContentsMargins(14, 10, 14, 10)
        trigger_layout.setSpacing(12)
        trigger_caption = QLabel("当前触发键")
        trigger_caption.setObjectName("triggerCaption")
        trigger_layout.addWidget(trigger_caption)
        self.trigger_value = QLabel("")
        self.trigger_value.setObjectName("triggerValue")
        trigger_layout.addWidget(self.trigger_value)
        trigger_layout.addStretch(1)
        self.binding_hint = QLabel("")
        self.binding_hint.setObjectName("bindingHint")
        self.binding_hint.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        trigger_layout.addWidget(self.binding_hint)
        body.addWidget(trigger_panel)

        body.addSpacing(12)

        privacy = QLabel(
            "隐私说明：文字识别在本机完成，截图不会上传；只有识别出的英文会发送给在线翻译服务，软件不保存截图或译文。"
        )
        privacy.setObjectName("privacyNote")
        privacy.setWordWrap(True)
        body.addWidget(privacy)

        body.addSpacing(18)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.rebind_button = QPushButton("重新绑定鼠标侧键")
        self.rebind_button.setObjectName("secondaryButton")
        self.rebind_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rebind_button.clicked.connect(self.rebind_requested.emit)
        footer.addWidget(self.rebind_button)
        footer.addStretch(1)

        self.try_button = QPushButton("立即试用")
        self.try_button.setObjectName("primaryButton")
        self.try_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.try_button.setMinimumWidth(112)
        self.try_button.clicked.connect(self._on_try)
        footer.addWidget(self.try_button)
        body.addLayout(footer)

        self.setStyleSheet(CARD_QSS + HELP_EXTRA_QSS)
        self.set_trigger(self._trigger, self._enabled)

    def _make_step(self, number: str, title: str, description: str) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        badge = QLabel(number)
        badge.setObjectName("stepNumber")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(26, 26)
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        title_label = QLabel(title)
        title_label.setObjectName("stepTitle")
        description_label = QLabel(description)
        description_label.setObjectName("stepBody")
        description_label.setWordWrap(True)
        description_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        text_box.addWidget(title_label)
        text_box.addWidget(description_label)
        layout.addLayout(text_box, 1)
        return row

    def set_trigger(
        self,
        trigger: str,
        enabled: bool,
        *,
        paused_reason: str | None = None,
    ) -> None:
        self._trigger = trigger if trigger in TRIGGER_LABELS else "xbutton2"
        self._enabled = bool(enabled)
        self._pause_reason = str(paused_reason).strip() if paused_reason else ""
        self.trigger_value.setText(TRIGGER_LABELS[self._trigger])
        self._set_binding_hint(self._status_text(), active=False)

    def set_binding(self, active: bool, message: str | None = None) -> None:
        if active:
            self._set_binding_hint("请在 12 秒内按一下鼠标侧键…", active=True)
        elif message:
            self._set_binding_hint(message, active=False)
        else:
            self._set_binding_hint(self._status_text(), active=False)

    def _status_text(self) -> str:
        if self._enabled:
            return "已启用"
        if self._pause_reason:
            return f"{self._pause_reason}，已暂停"
        return "已暂停"

    def _set_binding_hint(self, text: str, active: bool) -> None:
        self.binding_hint.setText(text)
        self.binding_hint.setProperty("active", "true" if active else "false")
        self.binding_hint.style().unpolish(self.binding_hint)
        self.binding_hint.style().polish(self.binding_hint)

    def _on_try(self) -> None:
        self.try_now.emit()
        self.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        self._closed_emitted = False
        super().showEvent(event)
        self.adjustSize()
        self._center_on_active_screen()
        self.raise_()
        self.activateWindow()
        force_foreground(int(self.winId()))
        self.try_button.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _center_on_active_screen(self) -> None:
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        position = QPoint(
            area.center().x() - self.width() // 2,
            area.center().y() - self.height() // 2,
        )
        self.move(position)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def _emit_closed(self, _result: int = 0) -> None:
        if not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._emit_closed()
        super().closeEvent(event)
