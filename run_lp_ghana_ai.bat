@echo off
REM =====================================================================
REM  LP Ghana AI - unified live listener (GPU ASR + fuzzy parser + API v2)
REM =====================================================================
REM  Full chain:
REM    lp_ghana_listener.py   -> faster-whisper CUDA int8, 16 kHz mono mic
REM    scripture_parser.py    -> rapidfuzz 66-book match + COMMAND GATE
REM    lp_dispatcher.py       -> /api/v2/controller/display-bible, 8s cooldown
REM    run_lp_ghana_ai.py     -> non-blocking async orchestration + status
REM
REM  Before running, in LP Ghana:
REM    Settings > Remote : enable the Remote plugin, port 4316
REM    Settings > Bibles : enable Dual Language display, pick Akan + English
REM
REM  Configuration: copy .env.example to .env and edit (all keys optional).
REM  Remote Auth is OFF by default; if you turn it on, set
REM  LP_GHANA_API_USERNAME / LP_GHANA_API_PASSWORD in .env.
REM
REM  Quick checks (no microphone / GPU needed):
REM    run_lp_ghana_ai.bat --check
REM    run_lp_ghana_ai.bat --test "Yɛnkan Yohane ti 3 nkyekyɛm 16"
REM    run_lp_ghana_ai.bat --test "Turn to John 3:16" --dry-run --json
REM    run_lp_ghana_ai.bat --mock --dry-run
REM
REM  If the GPU/CUDA runtime is unavailable:
REM    run_lp_ghana_ai.bat --asr-device cpu --model medium
REM  CUDA int8 needs cublas64_12.dll (pip install nvidia-cublas-cu12==12.9.1.4).
REM =====================================================================
setlocal
cd /d "%~dp0"
.\venv\Scripts\python.exe run_lp_ghana_ai.py --dashboard %*
endlocal
