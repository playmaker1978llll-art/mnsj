@echo off
setlocal
rem ============================================================
rem  迷你世界沙盒多开面板 · 首次入库 + 提交脚本 (Windows)
rem  说明：本项目此前没有 .git 仓库，本脚本会 git init 并完成首次提交。
rem  用法：装好 Git 后，双击本文件；或在项目根目录执行 git_init_commit.cmd
rem  提示：如尚未配置提交身份（只需一次）：
rem        git config --global user.name  "你的名字"
rem        git config --global user.email "你的邮箱"
rem ============================================================
cd /d "%~dp0"

where git >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 git。请先安装：winget install --id Git.Git -e --source winget
  echo        安装后请重开终端再运行本脚本。
  pause
  exit /b 1
)
git --version

git config user.email >nul 2>nul
if errorlevel 1 (
  echo.
  echo [提示] 尚未配置 git 提交身份，请先执行下面两条命令后重试：
  echo        git config --global user.name  "你的名字"
  echo        git config --global user.email "你的邮箱"
  pause
  exit /b 1
)

if not exist .git (
  echo [1/4] 初始化仓库...
  git init
  git branch -M main
) else (
  echo [1/4] 仓库已存在，跳过初始化
)

echo [2/4] 暂存改动...
git add -A

echo [3/4] 当前待提交清单：
git status --short

echo [4/4] 提交...
git commit -m "fix(panel): F9 不再连坐全部沙盒 + 面板进度与实际一致 + 异常按窗口隔离" -m "1) orch 移除全局终止与状态改写，改为逐窗口隔离：单个沙盒异常不再停止其它沙盒，也不再与真实运行状态不一致；2) F9 暂停不再因窗口瞬时无效被判 step_fail 而重启沙盒，暂停期间仅当该沙盒被用户停止才以 stopped 正常收尾；3) 面板阶段显示叠加编排状态与已暂停标注，进度与实际操作一致。测试：专项 21/21 通过；真机烟测 F9 高频切换 95 次 0 异常、_crash.log 无新增；F9 专项 19/19、广告与流程回归 5/5 通过。"
if errorlevel 1 (
  echo [错误] 提交失败（常见原因：未配置提交身份，或没有可提交的改动）
  pause
  exit /b 1
)

echo.
echo [完成] 已提交。查看历史：git log --oneline
pause
