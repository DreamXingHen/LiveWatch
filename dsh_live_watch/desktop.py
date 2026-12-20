"""Per-installation Windows desktop integration. No service or administrator rights."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
from pathlib import Path
import winreg

ROOT = Path(__file__).resolve().parents[1]
APP = 'LiveWatch'
IDENTITY = APP + '-' + hashlib.sha256(str(ROOT).casefold().encode()).hexdigest()[:16]
RUN = r'Software\Microsoft\Windows\CurrentVersion\Run'
COMMAND = f'"{ROOT / (APP + ".exe")}"'


class Instance:
    """An auto-reset event both elects the first panel and signals it to come forward."""
    def __init__(self, name=IDENTITY):
        self.api = api = c.WinDLL('kernel32', use_last_error=True)
        api.CreateEventW.restype = w.HANDLE
        api.CreateEventW.argtypes = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR]
        api.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        api.SetEvent.argtypes = api.CloseHandle.argtypes = [w.HANDLE]
        c.set_last_error(0)
        self.handle = api.CreateEventW(None, False, False, 'Local\\' + name)
        if not self.handle:
            raise c.WinError(c.get_last_error())
        self.primary = c.get_last_error() != 183
        if not self.primary:
            api.SetEvent(self.handle)
            self.close()

    def requested(self):
        return bool(self.handle and self.api.WaitForSingleObject(self.handle, 0) == 0)

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return winreg.QueryValueEx(key, IDENTITY)[0] == COMMAND
    except OSError:
        return False


def set_startup(enabled):
    if startup_enabled() == enabled:
        return
    if enabled and not (ROOT / (APP + '.exe')).is_file():
        raise OSError('请将启动器放回软件目录后再启用登录启动')
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, IDENTITY, 0, winreg.REG_SZ, COMMAND)
        else:
            winreg.DeleteValue(key, IDENTITY)
