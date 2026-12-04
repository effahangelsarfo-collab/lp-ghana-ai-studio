# -*- coding: utf-8 -*-
"""Launch an exe briefly and report whether the Studio window appears."""
import ctypes
import subprocess
import sys
import time
from ctypes import wintypes

exe = sys.argv[1]
args = [exe, "--no-autostart-listener"]
process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
user32 = ctypes.WinDLL("user32", use_last_error=True)
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
titles = []


def callback(hwnd, _lparam):
    length = user32.GetWindowTextLengthW(hwnd)
    if length:
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        text = buffer.value
        if text.strip():
            titles.append(text)
    return True


deadline = time.time() + 90
found = False
while time.time() < deadline:
    titles.clear()
    user32.EnumWindows(EnumWindowsProc(callback), 0)
    if any("LP Ghana AI Studio" in title for title in titles):
        found = True
        break
    if process.poll() is not None:
        break
    time.sleep(0.5)

print("WINDOW_FOUND", found, flush=True)
print("TITLES", [t for t in titles if "LP Ghana" in t or "LPGhana" in t][:10], flush=True)
print("PROCESS_RC", process.poll(), flush=True)
if process.poll() is None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
print("DONE", flush=True)
