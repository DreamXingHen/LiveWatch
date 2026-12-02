"""Live status and storyboard widgets for the desktop control panel."""

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

COLORS = {"ok": "#69d9b4", "warn": "#f2c079", "bad": "#fa9e98", "off": "#a1afbd"}

STYLE = """
#liveWatch { background: #111a23; color: #e8eff5; }
QWidget { font-family: 'Microsoft YaHei UI'; font-size: 13px; color: #e8eff5; }
QLabel[role="muted"] { color: #a9bbcc; }
QLabel[role="title"] { font-size: 28px; font-weight: 700; }
QLabel[role="section"] { font-size: 15px; font-weight: 650; }
QWidget#statusCard { background: #1a2935; border: 1px solid #304553; border-radius: 8px; }
QWidget#storyboardPreview { background: #0d151d; border: 1px solid #304553; border-radius: 8px; }
QSplitter::handle { background: transparent; width: 12px; }
QTabWidget::pane { background: #16222c; border: 1px solid #304553; border-radius: 6px; }
QTabBar::tab { background: transparent; color: #b0c2d1; padding: 8px 14px; margin-right: 3px; }
QTabBar::tab:selected { background: #263c46; color: #b6fae4; border-top: 2px solid #69d9b4; }
QScrollArea { background: transparent; }
QScrollArea > QWidget > QWidget { background: #16222c; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget, QPlainTextEdit {
  background: #101a23; border: 1px solid #304553; border-radius: 5px; padding: 4px 7px;
  selection-background-color: #325c66; selection-color: #ffffff;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPushButton:focus {
  border: 1px solid #69d9b4;
}
QComboBox QAbstractItemView { background: #15232e; selection-background-color: #325c66; }
QPushButton { background: #233644; border: 1px solid #395364; border-radius: 6px; padding: 7px 11px; }
QPushButton:hover { background: #304a59; }
QPushButton#applySettings, QPushButton#captureControl { background: #86e9c9; color: #0f2927; font-weight: 700; border: 1px solid #86e9c9; }
QPushButton#applySettings:hover, QPushButton#captureControl:hover { background: #adf6df; }
QPushButton:disabled, QPushButton#applySettings:disabled, QPushButton#captureControl:disabled { background: #26333d; color: #90a0ad; border: 1px solid #3a4853; }
QToolTip { background: #e8eff5; color: #142230; border: 1px solid #395364; padding: 4px; }
"""


class StatusCard(QWidget):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("statusCard")
        self.setAttribute(Qt.WA_StyledBackground)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 9, 12, 9)
        box.setSpacing(4)
        self.title = QLabel(title)
        self.title.setProperty("role", "muted")
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.PlainText)
        self.detail.setWordWrap(True)
        box.addWidget(self.title)
        box.addWidget(self.detail, 1, Qt.AlignTop)
        self.setMinimumHeight(76)

    def update_state(self, level: str, text: str, diagnostic: str = "") -> None:
        self.detail.setStyleSheet(f"color: {COLORS[level]}; font-weight: 600;")
        self.detail.setText(text)
        self.setToolTip(diagnostic or text)


class StoryboardPreview(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("storyboardPreview")
        self.setMinimumHeight(150)
        self._pixmap = QPixmap()
        self._message = "等待第一张故事板"

    def set_image(self, jpeg: bytes, message: str) -> None:
        self._pixmap = QPixmap()
        if jpeg:
            self._pixmap.loadFromData(jpeg)
        self._message = message
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#0d151d"))
        painter.setPen(QColor("#304553"))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)
        area = self.rect().adjusted(12, 12, -12, -12)
        if self._pixmap.isNull():
            painter.setPen(QColor("#a9bbcc"))
            painter.drawText(area, Qt.AlignCenter | Qt.TextWordWrap, self._message)
            return
        size = self._pixmap.size().scaled(area.size(), Qt.KeepAspectRatio)
        target = QRect(area.center().x() - size.width() // 2, area.center().y() - size.height() // 2,
                       size.width(), size.height())
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(target, self._pixmap)
