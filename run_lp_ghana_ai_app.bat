@echo off
REM =====================================================================
REM  LP Ghana AI - Unified Control Application
REM  Single window / single entry point:
REM    Start / Stop Live Listener -> faster-whisper -> bilingual parser
REM    -> LP Ghana LIVE projection (HTTP API v2 or embedded controller).
REM =====================================================================
setlocal
cd /d "%~dp0"
.\venv\Scripts\python.exe lp_ghana_ai_app.py %*
endlocal
