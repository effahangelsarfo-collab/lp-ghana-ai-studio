@echo off
REM =====================================================================
REM  LP Ghana AI Studio - SINGLE UNIFIED WINDOW (no selection menu)
REM  One double-click opens one window containing transcript, detections,
REM  live display, main output, scripture browser, preview, queue and the
REM  embedded LP Ghana projection interface.
REM  Primary exe: ..\LP Ghana AI Studio.exe on the Desktop.
REM =====================================================================
setlocal
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

if exist "%~dp0..\LP Ghana AI Studio.exe" (
    start "" "%~dp0..\LP Ghana AI Studio.exe" %*
) else if exist "%~dp0venv\Scripts\pythonw.exe" (
    start "" "%~dp0venv\Scripts\pythonw.exe" lp_ghana_ai_app.py --unified-all %*
) else if exist "%~dp0venv\Scripts\python.exe" (
    start "" "%~dp0venv\Scripts\python.exe" lp_ghana_ai_app.py --unified-all %*
) else (
    echo Python environment not found. Run setup first ^(see requirements.txt^).
    pause
)
endlocal
