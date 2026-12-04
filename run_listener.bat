@echo off
REM ---------------------------------------------------------------------------
REM LP Ghana - Live AI Audio Listener launcher
REM Double-click this file (or the desktop shortcut) to start the listener.
REM
REM Requires LP Ghana to be running with the Remote API enabled, and the two
REM Bibles (English + Akan/Twi) imported and selected in Settings -> Bibles.
REM Uses local NVIDIA GPU (CUDA int8) with faster-whisper large-v3, beam size 1
REM and a 1-worker layout for the 4GB Quadro T2000. Use --model medium if VRAM
REM is insufficient. Live mode sends detected verses to the projector via
REM /api/v2/controller/display-bible (the same language-aware projector the
REM embedded listener uses). VAD is ON by default; add --no-vad only if speech
REM is being filtered out.
REM CUDA int8 also needs cublas64_12.dll (pip install nvidia-cublas-cu12==12.9.1.4).
REM A CPU-only torch wheel does NOT provide it. If the GPU is unavailable, run:
REM   run_listener.bat --asr-device cpu --model medium
REM
REM Any extra arguments you type are forwarded to the listener, e.g.:
REM   run_listener.bat --device 1        (use microphone device #1)
REM   run_listener.bat --no-vad          (disable voice-activity filtering)
REM   run_listener.bat --dry-run         (log API calls without projecting)
REM ---------------------------------------------------------------------------
cd /d "C:\Users\DELL\WorkBuddy AI\2026-11-11-15-05-59"
.\venv\Scripts\python.exe lp_ghana_listener.py --stt whisper --model large-v3 --asr-device cuda --compute-type int8 --gpu-index 0 --beam-size 1 --action live %*
pause
