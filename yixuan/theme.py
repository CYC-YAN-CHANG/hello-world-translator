from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

ACCENT = "#38BDF8"
ACCENT_BLUE = "#3B82F6"
TEXT_PRIMARY = "#F8FAFC"
TEXT_SECONDARY = "#A8B8CC"
TEXT_MUTED = "#7F91A8"

# Result-card palette: Google Translate-inspired light material surface.
RESULT_BLUE = "#1A73E8"
RESULT_SURFACE = "#FFFFFF"
RESULT_TEXT = "#202124"
RESULT_TEXT_SECONDARY = "#5F6368"
RESULT_SOURCE_TEXT = "#3C4043"

CARD_QSS = """
QFrame#helpCard, QFrame#toastCard, QFrame#card {
    background-color: #FFFFFF;
    border: 1px solid #DADCE0;
    border-radius: 24px;
}
QFrame#helpCard {
    border-radius: 24px;
}
QLabel#logoBadge {
    background-color: #1A73E8;
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    font-family: "Microsoft YaHei UI";
    font-size: 15px;
    font-weight: 700;
}
QLabel#brandTitle {
    color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 13px;
    font-weight: 600;
}
QLabel#eyebrow {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 10px;
    font-weight: 500;
}
QPushButton#closeButton {
    color: #5F6368;
    background-color: transparent;
    border: none;
    border-radius: 15px;
    font-family: "Segoe UI";
    font-size: 20px;
    font-weight: 400;
    padding: 0px 0px 3px 0px;
}
QPushButton#closeButton:hover {
    color: #202124;
    background-color: #F1F3F4;
}
QPushButton#closeButton:pressed {
    background-color: #E8EAED;
}
QPushButton#primaryButton {
    color: #FFFFFF;
    background-color: #1A73E8;
    border: none;
    border-radius: 14px;
    padding: 9px 20px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QPushButton#primaryButton:hover {
    background-color: #1765CC;
}
QPushButton#primaryButton:pressed {
    background-color: #1558B0;
}
QPushButton#primaryButton:disabled {
    color: #A8C7FA;
    background-color: #E8F0FE;
}
QPushButton#secondaryButton {
    color: #1A73E8;
    background-color: transparent;
    border: none;
    border-radius: 14px;
    padding: 9px 16px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QPushButton#secondaryButton:hover {
    background-color: #F1F3F4;
}
QPushButton#secondaryButton:pressed {
    background-color: #E8EAED;
}
QLabel#helpTitle {
    color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 20px;
    font-weight: 700;
}
QLabel#helpSubtitle {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
}
QLabel#stepTitle {
    color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
    font-weight: 600;
}
QLabel#stepBody {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 400;
}
QLabel#privacyNote {
    color: #5F6368;
    background-color: #F8F9FA;
    border: 1px solid #EEF0F3;
    border-radius: 12px;
    padding: 10px 12px;
    font-family: "Microsoft YaHei UI";
    font-size: 10px;
}
QLabel#toastTitle {
    color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 13px;
    font-weight: 600;
}
QLabel#toastBody {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
}
"""

RESULT_CARD_QSS = """
QFrame#card {
    background-color: #FFFFFF;
    border: 1px solid #DADCE0;
    border-radius: 20px;
}
QFrame#dragHandle {
    background-color: transparent;
    border: none;
}
QLabel#logoBadge {
    background-color: #1A73E8;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    font-family: "Microsoft YaHei UI";
    font-size: 14px;
    font-weight: 700;
}
QLabel#brandTitle {
    color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 13px;
    font-weight: 600;
}
QLabel#eyebrow {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 9px;
    font-weight: 500;
}
QLabel#badge {
    color: #5F6368;
    background-color: #F1F3F4;
    border: none;
    border-radius: 11px;
    padding: 4px 10px;
    font-family: "Microsoft YaHei UI";
    font-size: 10px;
    font-weight: 600;
}
QLabel#badge[kind="success"] {
    color: #137333;
    background-color: #E6F4EA;
}
QLabel#badge[kind="error"] {
    color: #C5221F;
    background-color: #FCE8E6;
}
QLabel#badge[kind="muted"] {
    color: #5F6368;
    background-color: #F1F3F4;
}
QPushButton#closeButton {
    color: #5F6368;
    background-color: transparent;
    border: none;
    border-radius: 14px;
    font-family: "Segoe UI";
    font-size: 19px;
    font-weight: 400;
    padding: 0px 0px 3px 0px;
}
QPushButton#closeButton:hover {
    color: #202124;
    background-color: #F1F3F4;
}
QPushButton#closeButton:pressed {
    background-color: #E8EAED;
}
QLabel#languageSource {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 500;
}
QLabel#languageTarget {
    color: #1A73E8;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QFrame#languageUnderline {
    background-color: #1A73E8;
    border: none;
    border-radius: 1px;
}
QLabel#translationLabel {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QTextBrowser#translationView {
    color: #202124;
    background: transparent;
    border: none;
    padding: 0px;
    selection-background-color: #D2E3FC;
    selection-color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 24px;
    font-weight: 600;
}
QTextBrowser#translationView[state="muted"] {
    color: #5F6368;
    font-size: 14px;
    font-weight: 500;
}
QTextBrowser#translationView[state="error"] {
    color: #202124;
    font-size: 17px;
    font-weight: 700;
}
QFrame#sourcePanel {
    background-color: #F8F9FA;
    border: 1px solid #EEF0F3;
    border-radius: 12px;
}
QLabel#sourceLabel {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QTextBrowser#sourceView {
    color: #3C4043;
    background: transparent;
    border: none;
    padding: 0px;
    selection-background-color: #D2E3FC;
    selection-color: #202124;
    font-family: "Segoe UI", "Microsoft YaHei UI";
    font-size: 15px;
    font-weight: 500;
}
QLabel#detailLabel {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}
QLabel#statusLabel {
    color: #80868B;
    font-family: "Microsoft YaHei UI";
    font-size: 10px;
    font-weight: 500;
}
QPushButton#primaryButton {
    color: #FFFFFF;
    background-color: #1A73E8;
    border: none;
    border-radius: 14px;
    padding: 8px 18px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QPushButton#primaryButton:hover {
    background-color: #1765CC;
}
QPushButton#primaryButton:pressed {
    background-color: #1558B0;
}
QPushButton#primaryButton:disabled {
    color: #A8C7FA;
    background-color: #E8F0FE;
}
QPushButton#secondaryButton {
    color: #1A73E8;
    background-color: transparent;
    border: none;
    border-radius: 14px;
    padding: 8px 15px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QPushButton#secondaryButton:hover {
    background-color: #F1F3F4;
}
QPushButton#secondaryButton:pressed {
    background-color: #E8EAED;
}
"""

HELP_EXTRA_QSS = """
QDialog#helpWindow {
    background: transparent;
}
QLabel#heroTitle {
    color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 26px;
    font-weight: 700;
}
QLabel#heroSubtitle {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
    line-height: 1.5;
}
QFrame#stepsPanel {
    background-color: #F8F9FA;
    border: 1px solid #EEF0F3;
    border-radius: 14px;
}
QLabel#stepNumber {
    color: #1A73E8;
    background-color: #E8F0FE;
    border: none;
    border-radius: 13px;
    font-family: "Segoe UI";
    font-size: 11px;
    font-weight: 700;
}
QFrame#triggerPanel {
    background-color: #F8F9FA;
    border: 1px solid #EEF0F3;
    border-radius: 12px;
}
QLabel#triggerCaption {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 10px;
    font-weight: 500;
}
QLabel#triggerValue {
    color: #202124;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
    font-weight: 600;
}
QLabel#bindingHint {
    color: #137333;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QLabel#bindingHint[active="true"] {
    color: #B06000;
}
QLabel#saveNote {
    color: #5F6368;
    font-family: "Microsoft YaHei UI";
    font-size: 10px;
}
QPushButton#linkButton {
    color: #1A73E8;
    background: transparent;
    border: none;
    padding: 3px 0px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
QPushButton#linkButton:hover {
    color: #1765CC;
}
"""

MENU_QSS = """
QMenu {
    background-color: #101C2C;
    color: #DCE7F4;
    border: 1px solid #2A4560;
    border-radius: 10px;
    padding: 7px;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}
QMenu::item {
    min-width: 210px;
    padding: 8px 28px 8px 26px;
    margin: 1px 2px;
    border-radius: 7px;
}
QMenu::item:selected {
    background-color: #1B3852;
    color: #FFFFFF;
}
QMenu::item:disabled {
    color: #6F8AA5;
    background: transparent;
    font-weight: 700;
}
QMenu::item:checked {
    color: #E0F2FE;
}
QMenu::indicator {
    width: 14px;
    height: 14px;
    left: 8px;
}
QMenu::indicator:unchecked {
    border: 1px solid #47647E;
    border-radius: 4px;
    background-color: #13263A;
}
QMenu::indicator:checked {
    border: 1px solid #38BDF8;
    border-radius: 4px;
    background-color: #0EA5E9;
}
QMenu::separator {
    height: 1px;
    background-color: #263E55;
    margin: 6px 8px;
}
QMenu::right-arrow {
    width: 10px;
    height: 10px;
}
"""


@lru_cache(maxsize=1)
def make_app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
        icon.addPixmap(_render_icon(size))
    return icon


def _render_icon(size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    inset = max(1.0, size * 0.055)
    rect = QRectF(inset, inset, size - 2 * inset, size - 2 * inset)
    radius = size * 0.25

    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, QColor("#2563EB"))
    gradient.setColorAt(0.55, QColor("#0EA5E9"))
    gradient.setColorAt(1.0, QColor("#22D3EE"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(rect, radius, radius)

    highlight = QRadialGradient(
        QPointF(size * 0.28, size * 0.20), size * 0.70
    )
    highlight.setColorAt(0.0, QColor(255, 255, 255, 62))
    highlight.setColorAt(0.55, QColor(255, 255, 255, 12))
    highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setBrush(highlight)
    painter.drawRoundedRect(rect, radius, radius)

    border = QPen(QColor(255, 255, 255, 70), max(1.0, size * 0.018))
    painter.setPen(border)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)

    font = QFont("Microsoft YaHei UI")
    font.setBold(True)
    font.setPixelSize(max(9, int(size * 0.50)))
    painter.setFont(font)
    painter.setPen(QColor(255, 255, 255, 250))
    text_rect = QRectF(0, -size * 0.015, size, size)
    painter.drawText(
        text_rect,
        int(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter),
        "译",
    )
    painter.end()
    return pixmap


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path
