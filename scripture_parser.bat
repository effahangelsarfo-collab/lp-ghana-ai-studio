@echo off
REM ============================================================
REM  LP Ghana AI - Scripture & Intent Parser  (individual project)
REM  Fuzzy 66-book matcher + COMMAND GATE (Akan/Twi/English).
REM ------------------------------------------------------------
REM  Double-click : runs the offline test suite (92/92).
REM  With arguments, they are forwarded to the parser, e.g.:
REM    scripture_parser.bat --text "Yɛnkan Yohane ti 3 nkyekyɛm 16"
REM    scripture_parser.bat --text "John 3:16" --dry-run --json
REM ============================================================
setlocal
cd /d "%~dp0"
if "%~1"=="" (
    .\venv\Scripts\python.exe scripture_parser.py --test
) else (
    .\venv\Scripts\python.exe scripture_parser.py %*
)
endlocal
