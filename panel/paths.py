# -*- coding: utf-8 -*-
"""运行路径解析（开发运行 / PyInstaller 冻结运行统一入口，v1.0）

三个根目录，职责分离，避免"把可写文件写进临时解包目录"：
  · RES_DIR  只读资源根：冻结（单文件 exe）= sys._MEIPASS 解包目录；开发运行 = panel 目录。
  · DATA_DIR 可写数据根：冻结 = exe 同目录（不可写时退回 %APPDATA%\\mnsj）；开发运行 = panel 目录。
              config.json / flow.json / winsync.json / templates / 全部日志都落在这里。
  · PANEL_DIR 本模块所在目录（开发时=panel）；PROJ_DIR 项目根（用于定位 Sandboxie-Plus、miniworldLauncher）。

首次（冻结）运行会把打包内的 templates/ 与 flow.json 复制到 DATA_DIR（仅补齐缺失文件，绝不覆盖用户改过的内容），
之后所有读写都走 DATA_DIR —— 单文件 exe 的解包目录是临时的，退出即删，绝不能写。
"""
import os, shutil, sys

FROZEN = bool(getattr(sys, "frozen", False))
PANEL_DIR = os.path.dirname(os.path.abspath(__file__))
EXE_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else PANEL_DIR
RES_DIR = os.path.abspath(getattr(sys, "_MEIPASS", "") or EXE_DIR)
APPDATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "mnsj")


def _writable(d):                                     # 目录可写探测（失败不影响启动，仅用于选目录）
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, "._wtest")
        with open(probe, "w", encoding="utf-8") as f: f.write("1")
        os.remove(probe)
        return True
    except Exception:
        return False


def _pick_data_dir():                                 # 可写数据根：exe 同目录 → %APPDATA%\mnsj → panel 目录
    if not FROZEN: return PANEL_DIR
    if _writable(EXE_DIR): return EXE_DIR
    try: os.makedirs(APPDATA_DIR, exist_ok=True)
    except Exception: pass
    return APPDATA_DIR


def _pick_proj_dir():                                 # 项目根：冻结版允许 exe 放在项目根或项目根\panel
    if not FROZEN: return os.path.dirname(PANEL_DIR)
    for d in (EXE_DIR, os.path.dirname(EXE_DIR)):
        if d and (os.path.isdir(os.path.join(d, "miniworldLauncher")) or
                  os.path.isdir(os.path.join(d, "Sandboxie-Plus")) or
                  os.path.exists(os.path.join(d, "Sandboxie.ini"))):
            return d
    return EXE_DIR


DATA_DIR = _pick_data_dir()
PROJ_DIR = _pick_proj_dir()
PROJ_CANDIDATES = tuple(dict.fromkeys([PROJ_DIR, EXE_DIR, os.path.dirname(EXE_DIR)]))
TPL_DIR = os.path.join(DATA_DIR, "templates")


def res(*p):                                          # 只读资源（打包进 exe 的内容）
    return os.path.join(RES_DIR, *p)


def data(*p):                                         # 可写数据（配置/模板/日志）
    return os.path.join(DATA_DIR, *p)


def _copy_missing(src, dst):                          # 仅补齐缺失文件（不覆盖、不改时间戳）
    try:
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
            return True
    except Exception:
        pass
    return False


def bootstrap():                                      # 冻结运行：把内置模板/默认流程引导到可写目录
    if not FROZEN: return
    try: os.makedirs(TPL_DIR, exist_ok=True)
    except Exception: return
    src_tpl = res("templates")
    if os.path.isdir(src_tpl):
        try:
            for n in os.listdir(src_tpl):
                if n.lower().endswith(".png"): _copy_missing(os.path.join(src_tpl, n), os.path.join(TPL_DIR, n))
        except Exception:
            pass
    _copy_missing(res("flow.json"), data("flow.json"))          # 默认流程：用户可改，改的是 DATA_DIR 副本


bootstrap()
