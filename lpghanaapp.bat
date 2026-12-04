@echo off
REM Legacy dashboard launcher - now forwards to the ONE unified launcher.
setlocal
cd /d "%~dp0"
call "%~dp0launcher.bat" %*
endlocal
