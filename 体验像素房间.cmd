@echo off
setlocal
cd /d "%~dp0"
set "MYAI_DATA_DIR=%LOCALAPPDATA%\MyAI-ROOM-P1\data"
set "MYAI_DB_PATH=%LOCALAPPDATA%\MyAI-ROOM-P1\memory.db"
set "MYAI_SETTINGS_PATH=%LOCALAPPDATA%\MyAI-ROOM-P1\settings.json"
set "MYAI_UI_PREFS_PATH=%LOCALAPPDATA%\MyAI-ROOM-P1\ui_prefs.json"
set "MYAI_LOAD_DOTENV=0"
set "TEXT_PROVIDER=ollama"
set "OLLAMA_MODEL=qwen3.5:2b"
set "OLLAMA_BASE_URL=http://127.0.0.1:11434"
set "ROOM_PY=python"
if exist "..\..\R001_M0.1\.venv\Scripts\python.exe" set "ROOM_PY=..\..\R001_M0.1\.venv\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "ROOM_PY=.venv\Scripts\python.exe"
"%ROOM_PY%" gui.py
if errorlevel 1 pause
