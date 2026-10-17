@echo off
setlocal enabledelayedexpansion
title MiniWorld Panel - One-click Env Setup
cd /d "%~dp0"
echo ================================================
echo   One-click env setup: Python + venv + deps
echo ================================================

set "PY="
for /f "delims=" %%x in ('where python 2^>nul') do (
  if not defined PY "%%x" --version >nul 2>nul && set "PY=%%x"
)
if not defined PY (
  echo [1/4] Python not found. Trying winget auto install...
  where winget >nul 2>nul && winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  for /f "delims=" %%x in ('where python 2^>nul') do (
    if not defined PY "%%x" --version >nul 2>nul && set "PY=%%x"
  )
)
if not defined PY (
  echo [1/4] winget not available. Downloading Python 3.12.10 from Huawei mirror...
  powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest 'https://repo.huaweicloud.com/python/3.12.10/python-3.12.10-amd64.exe' -OutFile '%TEMP%\python312.exe'"
  if exist "%TEMP%\python312.exe" "%TEMP%\python312.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 >nul 2>nul
  if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
)
if not defined PY (
  echo [ERROR] Auto install failed. Install Python from python.org, check Add python.exe to PATH, then run again.
  pause & exit /b 1
)
echo [1/4] Python: !PY!

echo [2/4] Rebuilding venv...
"%PY%" -m venv --clear .venv
if errorlevel 1 ( echo [ERROR] venv create failed. Check disk free space. & pause & exit /b 1 )
set "VPY=%~dp0.venv\Scripts\python.exe"

echo [3/4] Installing deps (Tsinghua mirror, needs internet)...
"%VPY%" -m pip install --upgrade pip -q
"%VPY%" -m pip install -r panel\requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 ( echo [ERROR] Deps install failed. Check network and retry. & pause & exit /b 1 )

echo [4/4] Verifying imports...
"%VPY%" -B -X utf8 -c "import PySide6, cv2, mss, win32gui, pyautogui, pynput, numpy; print('ALL OK')"
if errorlevel 1 ( echo [ERROR] Verify failed. Send the error above to developer. & pause & exit /b 1 )

echo.
echo ================================================
echo   Setup OK! Launching panel...
echo ================================================
pause
call panel\run.bat