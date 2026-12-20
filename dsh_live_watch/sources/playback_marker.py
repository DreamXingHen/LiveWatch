"""Playback marker scoped to this Windows session, without text or audio."""
import ctypes as c
from ctypes import wintypes as w

NAME = r'Local\PersonalTTS.Speaking.v1'
api = c.WinDLL('kernel32')
api.CloseHandle.argtypes = [w.HANDLE]

api.OpenEventW.restype = w.HANDLE
api.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]


def speaking():
    handle = api.OpenEventW(0x100000, False, NAME)
    if handle:
        api.CloseHandle(handle)
    return bool(handle)
