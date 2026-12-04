@echo off
REM =====================================================================
REM  LP Ghana AI - legacy launcher name.
REM  The split 1-6 selection menu has been removed: every component now
REM  starts together in ONE unified window. This file simply forwards to
REM  launcher.bat so no existing shortcut breaks.
REM =====================================================================
setlocal
cd /d "%~dp0"
call "%~dp0launcher.bat" %*
endlocal
