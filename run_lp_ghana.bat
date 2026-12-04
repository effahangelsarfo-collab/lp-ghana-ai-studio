@echo off
REM ============================================================
REM  LP Ghana - the OpenLP rebrand application itself  (individual project)
REM  Launches the LP Ghana projection GUI (the OpenLP fork).
REM ------------------------------------------------------------
REM  Requires:
REM    * the Remote plugin enabled  (Settings > Remote, port 4316)
REM    * the English + Akan/Twi Bibles imported (Settings > Bibles)
REM  Any extra arguments are forwarded to OpenLP, e.g.:
REM    run_lp_ghana.bat --help
REM ============================================================
setlocal
cd /d "%~dp0\lp_ghana_src"
..\venv\Scripts\python.exe -m openlp %*
endlocal
