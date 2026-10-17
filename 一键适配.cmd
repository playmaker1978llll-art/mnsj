@echo off
cd /d "%~dp0"
echo [BOOT] %date% %time% > setup_log.txt
call setup_env.bat >> setup_log.txt 2>&1
echo [EXIT] last_error=%errorlevel% >> setup_log.txt
echo ================================================
echo  Setup window keeps open. If this flashed away,
echo  the bat file is BLOCKED by Windows - see below:
echo  1. Right-click setup_env.bat - Properties
echo  2. Check "Unblock" at bottom - Apply - OK
echo  3. Also add folder to antivirus whitelist
echo ================================================
type setup_log.txt
pause