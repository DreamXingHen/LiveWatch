"""Dialogs for reviewing stored decisions and editing scoped rules."""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QInputDialog, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)


def manage_rules(parent, storage, default_scope: str) -> None:
    dialog = QDialog(parent)
    dialog.setWindowTitle("助手规则")
    dialog.resize(620, 350)
    layout = QVBoxLayout(dialog)
    items = QListWidget()
    layout.addWidget(items)
    actions = QHBoxLayout()
    layout.addLayout(actions)

    def refresh():
        items.clear()
        for rule in storage.rules(None):
            status = "启用" if rule["enabled"] else "停用"
            item = QListWidgetItem(f"{rule['scope']} · 第 {rule['version']} 版 · {status}\n{rule['text']}")
            item.setData(Qt.UserRole, rule)
            items.addItem(item)

    def selected():
        item = items.currentItem()
        return item.data(Qt.UserRole) if item else None

    def change(operation):
        try:
            operation()
            refresh()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(dialog, "规则保存失败", str(exc))

    def edit(rule=None):
        scope, ok = QInputDialog.getText(dialog, "规则范围", "程序名（例如 editor.exe，* 表示全局）",
                                         text=rule["scope"] if rule else default_scope)
        if not ok:
            return
        instruction, ok = QInputDialog.getMultiLineText(dialog, "画面判断规则", "告诉助手看见什么、如何回应",
                                                        rule["text"] if rule else "")
        if ok:
            change(lambda: storage.save_rule(scope, instruction, rule_id=rule["id"] if rule else None,
                                             enabled=bool(rule["enabled"]) if rule else True))

    def toggle():
        rule = selected()
        if rule:
            change(lambda: storage.save_rule(rule["scope"], rule["text"], rule_id=rule["id"],
                                             enabled=not rule["enabled"]))

    def restore():
        rule = selected()
        if rule and rule["version"] > 1:
            version, ok = QInputDialog.getInt(dialog, "还原规则", "选择要还原的版本",
                                              rule["version"] - 1, 1, rule["version"] - 1)
            if ok:
                change(lambda: storage.restore_rule(rule["id"], version))

    for label, callback in [("新增", lambda: edit()), ("编辑", lambda: selected() and edit(selected())),
                            ("启用或停用", toggle), ("还原版本", restore), ("关闭", dialog.accept)]:
        button = QPushButton(label)
        button.clicked.connect(callback)
        actions.addWidget(button)
    refresh()
    dialog.exec()


def show_history(parent, storage) -> None:
    dialog = QDialog(parent)
    dialog.setWindowTitle("最近的观察和反馈")
    dialog.resize(700, 440)
    layout = QVBoxLayout(dialog)
    result = QPlainTextEdit()
    result.setReadOnly(True)
    lines = []
    actions = {"silent": "静默", "fast": "本地提示", "deep": "交给 agent"}
    feedbacks = {"useful": "有用", "false_alarm": "误报", "missed": "应当提醒"}
    for event in storage.recent(50):
        timestamp = datetime.fromtimestamp(event["captured_at"]).strftime("%Y-%m-%d %H:%M:%S")
        lines.extend([
            f"{timestamp}  {actions.get(event.get('route'), '观察')}  {event.get('process') or event.get('source', '')}",
            event.get("summary") or event.get("label", ""),
            event.get("reason", ""),
        ])
        if event.get("feedback"):
            lines.append(f"反馈 · {feedbacks.get(event['feedback'], event['feedback'])}")
        if event.get("agent_result"):
            lines.append(f"agent · {event['agent_result']}")
        lines.append("")
    result.setPlainText("\n".join(lines) or "暂无记录")
    layout.addWidget(result)
    close = QPushButton("关闭")
    close.clicked.connect(dialog.accept)
    layout.addWidget(close)
    dialog.exec()
