@echo off
cd /d "%~dp0"
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0..\venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [ERROR] Python env not found: %PY%
  echo Run setup_env.bat in project root first, then retry.
  pause
  exit /b 1
)
echo [1/3] Checking Python env...
"%PY%" -B -X utf8 -c "import sys;open(r'%~dp0_boot.log','w',encoding='utf-8').write('boot ok')" 2>"%~dp0_boot_err.log"
if errorlevel 1 (
  echo [ERROR] Python env broken. Detail below:
  type "%~dp0_boot.log" 2>nul
  type "%~dp0_boot_err.log" 2>nul
  echo Fix: run setup_env.bat in project root.
  pause
  exit /b 1
)
echo [2/3] Verifying dependencies...
"%PY%" -B -X utf8 -c "import PySide6, cv2, mss, win32gui, pyautogui, pynput, numpy; print('deps ok')" 2>"%~dp0_deps.log"
if errorlevel 1 (
  echo [ERROR] Dependencies broken. Detail below:
  type "%~dp0_deps.log"
  echo Fix: run setup_env.bat in project root.
  pause
  exit /b 1
)
echo [3/3] Launching panel...
set "PYW=%~dp0..\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=%~dp0..\venv\Scripts\pythonw.exe"
start "" "%PYW%" -B -X utf8 "%~dp0main.py"
>nul timeout /t 2
tasklist /fi "IMAGENAME eq pythonw.exe" | find /i "pythonw.exe" >nul && echo OK: Panel process is running. || echo [ERROR] Panel did not start. Send panel\_crash.log to developer.
pause