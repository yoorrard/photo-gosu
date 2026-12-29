@echo off
setlocal
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Please follow the installation steps in README.md first.
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -I -B "%~dp0launch.py" %*
if errorlevel 1 pause
