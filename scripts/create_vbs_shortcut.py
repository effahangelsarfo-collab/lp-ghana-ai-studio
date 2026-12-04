# -*- coding: utf-8 -*-
"""Create a Desktop shortcut that launches the VBS script, not an exe app."""
from pathlib import Path
import win32com.client

DESKTOP = Path(r"C:\Users\DELL\Desktop")
PROJECT = DESKTOP / "LP Ghana AI"
VBS = PROJECT / "studio_launch.vbs"
ICON = PROJECT / "assets" / "lp_ghana_icon.ico"
WSCRIPT = Path(r"C:\Windows\System32\wscript.exe")
LNK = DESKTOP / "LP Ghana AI Studio (Script).lnk"

shell = win32com.client.Dispatch("WScript.Shell")
shortcut = shell.CreateShortCut(str(LNK))
shortcut.TargetPath = str(WSCRIPT)
shortcut.Arguments = f'"{VBS}"'
shortcut.WorkingDirectory = str(PROJECT)
shortcut.IconLocation = f"{ICON},0"
shortcut.Description = "LP Ghana AI Studio - script launcher"
shortcut.Save()

check = shell.CreateShortCut(str(LNK))
print("SHORTCUT", LNK)
print("TARGET", check.TargetPath)
print("ARGS", check.Arguments)
print("ICON", check.IconLocation)
