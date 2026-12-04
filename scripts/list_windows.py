# -*- coding: utf-8 -*-
"""Print current top-level window titles (no process spawning)."""
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
titles = []


def callback(hwnd, _lparam):
    length = user32.GetWindowTextLengthW(hwnd)
    if length:
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if buffer.value.strip():
            titles.append(buffer.value)
    return True


user32.EnumWindows(EnumWindowsProc(callback), 0)
for title in titles:
    if "LP Ghana" in title or "LPGhana" in title:
        print("WINDOW", title)
print("TOTAL", len(titles))
