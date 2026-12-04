@echo off
REM ============================================================
REM  LP Ghana AI - Remote API v2 Dispatcher  (individual project)
REM  /api/v2/controller/display-bible client (live / preview / cooldown).
REM ------------------------------------------------------------
REM  Double-click : runs the offline test suite (46/46).
REM  With arguments, they are forwarded to the dispatcher, e.g.:
REM    lp_dispatcher.bat --check
REM    lp_dispatcher.bat --text "John 3:16" --dry-run --json
REM ============================================================
setlocal
cd /d "%~dp0"
if "%~1"=="" (
    .\venv\Scripts\python.exe lp_dispatcher.py --test
) else (
    .\venv\Scripts\python.exe lp_dispatcher.py %*
)
endlocal
