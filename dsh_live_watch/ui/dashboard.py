"""Live status and storyboard widgets for the desktop control panel."""

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

COLORS = {"ok": "#59e3c3", "warn": "#f2c079", "bad": "#fa9e98", "off": "#a1afbd"}

STYLE = """
#liveWatch { background: #10141c; color: #e8eff5; }
QWidget { font-family: 'Microsoft YaHei UI'; font-size: 13px; color: #e8eff5; }
QLabel[role="muted"] { color: #a0afc4; }
QLabel[role="title"] { font-size: 23px; font-weight: 700; }
QLabel[role="section"] { font-size: 15px; font-weight: 650; }
QWidget#statusCard { background: #1b222e; border: 1px solid #303d4e; border-radius: 8px; }
QWidget#storyboardPreview { background: #0b1018; border: 1px solid #303d4e; border-radius: 8px; }
QSplitter::handle { background: transparent; width: 12px; }
QTabWidget::pane { background: #1a212c; border: 1px solid #303d4e; border-radius: 6px; }
QTabBar::tab { background: #10141c; color: #b0c2d1; padding: 8px 9px; border-bottom: 2px solid transparent; margin-right: 2px; }
QTabWidget#settingsTabs QTabBar::tab { padding: 8px 6px; margin-right: 0; }
QTabBar::tab:selected { background: #193c3c; color: #b6fae4; border-bottom: 2px solid #59e3c3; }
QScrollArea { background: transparent; }
QScrollArea > QWidget > QWidget { background: #1a212c; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget, QPlainTextEdit {
  background: #111721; border: 1px solid #303d4e; border-radius: 5px; padding: 4px 7px;
  selection-background-color: #325c66; selection-color: #ffffff;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPushButton:focus {
  border: 1px solid #59e3c3;
}
QComboBox QAbstractItemView { background: #15232e; selection-background-color: #325c66; }
QPushButton { background: #232d3c; border: 1px solid #344256; border-radius: 6px; padding: 7px 10px; }
QPushButton:hover { background: #334458; }
QPushButton#applySettings, QPushButton#captureControl { background: #61e6c7; color: #0f2927; font-weight: 700; border: 1px solid #61e6c7; }
QPushButton#applySettings:hover, QPushButton#captureControl:hover { background: #adf6df; }
QPushButton:disabled, QPushButton#applySettings:disabled, QPushButton#captureControl:disabled { background: #26333d; color: #90a0ad; border: 1px solid #3a4853; }
QDialog, QMessageBox, QMenu { background: #1a212c; }
QMenu::item { padding: 7px 22px; }
QMenu::item:selected, QListWidget::item:selected { background: #204b4c; }
QListWidget::item { padding: 6px; }
QTabBar::tab:!selected:hover { color: #ffffff; background: #232d3c; }
QScrollBar:vertical { background: #161c26; width: 10px; }
QScrollBar::handle:vertical { background: #455369; border-radius: 4px; min-height: 26px; }
QScrollBar::handle:vertical:hover { background: #64748b; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
QToolTip { background: #e8eff5; color: #142230; border: 1px solid #344256; padding: 4px; }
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
        line = QHBoxLayout()
        line.setSpacing(7)
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        line.addWidget(self.dot)
        line.addWidget(self.title, 1)
        box.addLayout(line)
        self.level = None
        box.addWidget(self.detail, 1, Qt.AlignTop)
        self.setMinimumHeight(76)

    def update_state(self, level: str, text: str, diagnostic: str = "") -> None:
        if self.level != level:
            self.level = level
            self.dot.setStyleSheet(f"background: {COLORS[level]}; border-radius: 4px;")
            ink = "#e8eff5" if level == "off" else COLORS[level]
            self.detail.setStyleSheet(f"color: {ink}; font-weight: 600;")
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
        painter.setBrush(QColor("#0b1018"))
        painter.setPen(QColor("#303d4e"))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)
        area = self.rect().adjusted(12, 12, -12, -12)
        if self._pixmap.isNull():
            if area.height() > 116 and len(self._message) < 36:
                painter.save()
                painter.translate(area.center().x(), area.center().y() - 16)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor("#193438"))
                painter.drawRoundedRect(-30, -21, 60, 42, 10, 10)
                painter.setBrush(QColor("#59e3c3"))
                painter.drawPolygon([QPoint(-6, -10), QPoint(11, 0), QPoint(-6, 10)])
                painter.restore()
                area.adjust(0, 48, 0, 0)
            painter.setPen(QColor("#a0afc4"))
            painter.drawText(area, Qt.AlignCenter | Qt.TextWordWrap, self._message)
            return
        size = self._pixmap.size().scaled(area.size(), Qt.KeepAspectRatio)
        target = QRect(area.center().x() - size.width() // 2, area.center().y() - size.height() // 2,
                       size.width(), size.height())
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(target, self._pixmap)
