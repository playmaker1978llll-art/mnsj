@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo  迷你世界沙盒多开面板 · 一键打包（单文件 mnsj.exe）
echo  项目根: %CD%
echo ============================================================

echo [1/4] 检查 Python ...
where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 python，请先安装 Python 3.10~3.12 并勾选 "Add python.exe to PATH"
  pause & exit /b 1
)
python -c "import sys; print('  Python', sys.version.split()[0])"

echo [2/4] 安装/校验依赖（版本已固定）...
python -m pip install --disable-pip-version-check -r "panel\requirements.txt"
if errorlevel 1 (
  echo [错误] 依赖安装失败：请检查网络/代理后重试
  pause & exit /b 1
)

echo [3/4] PyInstaller 打包（单文件/窗口模式，可能耗时数分钟）...
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
python -m PyInstaller --noconfirm --clean --distpath "%CD%\dist" --workpath "%CD%\build" "panel\mnsj.spec"
if errorlevel 1 (
  echo [错误] 打包失败：详见上方 PyInstaller 输出与 build\mnsj\warn-mnsj.txt
  pause & exit /b 1
)

echo [4/4] 完成
if exist "dist\mnsj.exe" (
  echo   产物: %CD%\dist\mnsj.exe
  for %%F in ("dist\mnsj.exe") do echo   大小: %%~zF 字节
  echo.
  echo   使用说明：
  echo   1^) 把 mnsj.exe 放到项目根目录（与 miniworldLauncher、Sandboxie-Plus 同级）
  echo   2^) 双击运行：首次会引导选择 Sandboxie-Plus 目录 / Polaris.exe，选择后自动记住
  echo   3^) config.json、templates、日志都在 exe 同目录（不可写时自动改用 %%APPDATA%%\mnsj）
) else (
  echo [错误] 未生成 dist\mnsj.exe
)
echo.
pause
