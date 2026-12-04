# LP Ghana AI Studio

Offline-first worship projection studio with scripture detection, English/Twi listening, Akan bridge, slides, songs, direct multi-monitor output, and OpenLP/NDI integration.

## Run from source

```bat
py -3 -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\python.exe lp_ghana_ai_app.py
```

The main window is a single unified Studio workspace. No separate control window or numbered menu is required.

## Tests

```bat
venv\Scripts\python.exe scripts\test_continuous_stream.py
```

Current status: 195/195 tests passing.

## Packaging

- PyInstaller one-dir spec: `LP_Ghana_AI_Studio.spec`
- Inno Setup script: `installer.iss`
- Built standalone output: `dist\LP_Ghana_AI_Studio\`
- Bundled resources are resolved through `paths.py`; writable state goes under `%APPDATA%\LP_Ghana_AI_Studio` in frozen builds.

Build:

```bat
pyinstaller LP_Ghana_AI_Studio.spec --noconfirm
```

## Notes

The repository intentionally excludes `venv/`, old build/dist folders, logs, local runtime state, and stale executable launchers. Use `LP_Ghana_AI_Studio.spec` as the current build definition.
