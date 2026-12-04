# -*- coding: utf-8 -*-
"""Create the Desktop shortcut that launches the Studio without a PyInstaller exe.

The launcher exe was repeatedly damaged (CArchive/VCRUNTIME extraction errors),
apparently by antivirus treatment of the PyInstaller stub. The stable path is a
plain shortcut to the deployed venv's pythonw.exe with the app script as an
argument. No embedded archive is involved.
"""
from pathlib import Path

import win32com.client

DESKTOP = Path(r"C:\Users\DELL\Desktop")
PROJECT = DESKTOP / "LP Ghana AI"
PYTHONW = PROJECT / "venv" / "Scripts" / "pythonw.exe"
APP = PROJECT / "lp_ghana_ai_app.py"
ICON = PROJECT / "assets" / "lp_ghana_icon.ico"
LNK = DESKTOP / "LP Ghana AI Studio.lnk"

if not PYTHONW.is_file():
    raise SystemExit(f"missing pythonw: {PYTHONW}")
if not APP.is_file():
    raise SystemExit(f"missing app: {APP}")
if not ICON.is_file():
    raise SystemExit(f"missing icon: {ICON}")

shell = win32com.client.Dispatch("WScript.Shell")
shortcut = shell.CreateShortCut(str(LNK))
shortcut.TargetPath = str(PYTHONW)
shortcut.Arguments = f'"{APP}" --unified-all'
shortcut.WorkingDirectory = str(PROJECT)
shortcut.IconLocation = f"{ICON},0"
shortcut.Description = "LP Ghana AI Studio"
shortcut.Save()

check = shell.CreateShortCut(str(LNK))
print("SHORTCUT", LNK)
print("TARGET", check.TargetPath)
print("ARGS", check.Arguments)
print("ICON", check.IconLocation)
print("WORKDIR", check.WorkingDirectory)
