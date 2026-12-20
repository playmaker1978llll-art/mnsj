# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（单文件 · 窗口模式 · 无控制台）

用法（项目根目录执行）：
    python -m PyInstaller --noconfirm --clean --distpath dist --workpath build panel/mnsj.spec
产物：dist/mnsj.exe（单文件，内置 Python / PySide6 / OpenCV / pynput 等依赖）

资源与可写目录的分工（见 panel/paths.py）：
  · 打进去的 datas（templates、默认 flow.json）在运行时解包到 sys._MEIPASS，只读；
  · 首次启动由 paths.bootstrap() 复制到 exe 同目录（不可写时 %APPDATA%\\mnsj），
    此后 config.json / 模板 / 全部日志都读写这个可写目录，退出后解包目录被删除也不影响数据；
  · 不打包 config.json：避免把开发机上的路径写死进 exe（缺失时由代码内默认值生成）。
"""
import os

SPEC_DIR = os.path.abspath(SPECPATH)          # panel/ 目录（PyInstaller 执行 spec 时提供 SPECPATH）
ROOT = os.path.dirname(SPEC_DIR)              # 项目根

a = Analysis(
    [os.path.join(SPEC_DIR, "main.py")],
    pathex=[SPEC_DIR],
    binaries=[],
    datas=[
        (os.path.join(SPEC_DIR, "templates"), "templates"),   # 图像模板（只读资源）
        (os.path.join(SPEC_DIR, "flow.json"), "."),           # 默认流程步骤（只读资源）
    ],
    hiddenimports=[
        # pynput 的两个 Windows 后端为运行时按平台动态导入，静态分析抓不到，必须显式声明
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
        "pynput._util.win32",
        # mss 的平台后端同样在工厂函数里按平台动态导入
        "mss.windows",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 面板未使用的大件，剔除以压体积/降误报
        "tkinter", "matplotlib", "PyQt5", "PyQt6", "PySide2",
        "IPython", "pytest", "pandas", "scipy", "setuptools._distutils",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,            # 单文件模式：binaries + datas 全部塞进 exe，运行时解包到 _MEIPASS
    [],
    name="mnsj",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # 不用 UPX：避免杀软误报 / 驱动级工具兼容问题
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,      # 窗口模式：不弹黑色控制台；panic/崩溃走面板日志与 MessageBox
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
