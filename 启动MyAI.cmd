@echo off
setlocal
chcp 65001 >nul
set "MYAI_START_DIR=%~dp0"
if not exist "%MYAI_START_DIR%.venv\Scripts\pythonw.exe" (
  echo 当前项目还没有 .venv 虚拟环境，请按 QUICKSTART_V1.7.md 准备运行环境。
  pause
  exit /b 1
)
"%MYAI_START_DIR%.venv\Scripts\python.exe" -I -B -c "import tzlocal, tzdata; from zoneinfo import ZoneInfo; from tzlocal import get_localzone_name; ZoneInfo(get_localzone_name())"
if errorlevel 1 (
  echo 启动环境检查失败，请保留上方错误信息。
  pause
  exit /b 1
)
start "" /D "%MYAI_START_DIR%" "%MYAI_START_DIR%.venv\Scripts\pythonw.exe" "%MYAI_START_DIR%gui.py"
endlocal
