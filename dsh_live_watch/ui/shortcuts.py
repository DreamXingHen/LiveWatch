"""Optional Windows global shortcuts. Bind to the main HWND, never hook the keyboard."""
import ctypes as c
from ctypes import wintypes as w
import re
import weakref

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QTimer

ACTIONS = dict(privacy='隐私暂停', capture='画面采集', recording='录像', voice='语音监听', pause='暂停观察')
MODS = dict(ctrl=2, alt=1, shift=4, win=8)
user = c.windll.user32
user.RegisterHotKey.argtypes = [w.HWND, c.c_int, w.UINT, w.UINT]
user.UnregisterHotKey.argtypes = [w.HWND, c.c_int]


def parse(value):
    *mods, key = [part.strip().lower() for part in value.split('+')]
    if not mods or len(set(mods)) != len(mods) or any(m not in MODS for m in mods):
        raise ValueError('快捷键需带 Ctrl、Alt、Shift 或 Win，例如 Ctrl+Alt+P')
    if re.fullmatch('[a-z0-9]', key):
        code = ord(key.upper())
    elif re.fullmatch('f([1-9]|1[01])', key):
        code = 111 + int(key[1:])
    else:
        raise ValueError('主键支持字母、数字或 F1–F11')
    return 0x4000 | sum(MODS[m] for m in mods), code


class Shortcuts:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.active = {}

    def apply(self, values):
        desired = {parse(values[k]): k for k in ACTIONS if values.get(k)}
        if len(desired) != sum(bool(values.get(k)) for k in ACTIONS):
            raise ValueError('多个操作不能使用相同快捷键')
        added = {}
        for combo in desired.keys() - self.active.keys():
            ident = next(n for n in range(101, 112) if n not in self.active.values() and n not in added.values())
            if not user.RegisterHotKey(self.hwnd, ident, *combo):
                for n in added.values():
                    user.UnregisterHotKey(self.hwnd, n)
                raise ValueError(f'{values[desired[combo]]} 注册失败，可能被占用')
            added[combo] = ident
        for combo in self.active.keys() - desired.keys():
            user.UnregisterHotKey(self.hwnd, self.active.pop(combo))
        self.active.update(added)
        self.actions = {n: desired[key] for key, n in self.active.items()}


class HotkeyFilter(QAbstractNativeEventFilter):
    """Only installed by the Windows desktop entry point."""
    def __init__(self, window):
        super().__init__()
        self.window = weakref.ref(window)
        QCoreApplication.instance().installNativeEventFilter(self)

    def close(self):
        QCoreApplication.instance().removeNativeEventFilter(self)

    def nativeEventFilter(self, kind, message):
        window = self.window()
        if window is None or kind != b'windows_generic_MSG':
            return False
        msg = w.MSG.from_address(int(message))
        if msg.message == 0x312 and msg.hWnd == window.keys.hwnd:
            action = getattr(window.keys, 'actions', {}).get(msg.wParam)
            if action:
                QTimer.singleShot(0, lambda: window.trigger_shortcut(action))
                return True
        return False
