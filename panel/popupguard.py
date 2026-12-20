# -*- coding: utf-8 -*-
"""弹窗拦截 v1.0：非侵入式监听并自动关闭 Sandboxie「文件恢复」弹窗（默认随程序生效，无需用户配置）。
机制：daemon 监听线程枚举顶层窗口 → 标题匹配（中/英文）→ 校验属主为 Sandboxie 组件 → PostMessage WM_CLOSE（不抢焦点、不注入、不模拟点击）。
日志：_popupguard.log（追加，超限自动截断）；线程内全程 try/except，任何异常都不会影响主程序。"""
import ctypes, os, threading, time
from ctypes import wintypes

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, "_popupguard.log")
TITLE_KEYS = ("文件恢复", "File Recovery")                 # 兼容中英文界面的“文件恢复”窗口（标题形如 "<沙盒名> - 文件恢复"）
PROC_KEYS = ("sandman", "sbiectrl", "sbie", "sandboxie")   # 仅关闭沙盒组件自己的窗口，避免误关同名窗口
POLL = 0.15
STAT = {"closed": 0, "seen": 0}

_u = ctypes.windll.user32
_k = ctypes.windll.kernel32
_u.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
_u.IsWindowVisible.argtypes = [wintypes.HWND]; _u.IsWindowVisible.restype = wintypes.BOOL
_u.IsWindow.argtypes = [wintypes.HWND]; _u.IsWindow.restype = wintypes.BOOL
_u.GetWindowTextLengthW.argtypes = [wintypes.HWND]; _u.GetWindowTextLengthW.restype = ctypes.c_int
_u.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
_u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
_k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]; _k.OpenProcess.restype = wintypes.HANDLE
_k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_wchar_p, ctypes.POINTER(wintypes.DWORD)]
_k.CloseHandle.argtypes = [wintypes.HANDLE]

_logfn = None
_started = False


def _log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    try:                                                   # 日志超64KB自动保留尾部，防长期运行膨胀
        if os.path.exists(LOG) and os.path.getsize(LOG) > 65536:
            open(LOG, "w", encoding="utf-8").write(open(LOG, encoding="utf-8", errors="ignore").read()[-32768:])
        with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    except OSError: pass
    if _logfn:
        try: _logfn("弹窗拦截", msg)
        except Exception: pass


def _proc_name(pid):
    try:
        h = _k.OpenProcess(0x1000, False, pid)             # PROCESS_QUERY_LIMITED_INFORMATION
        if not h: return ""
        buf = ctypes.create_unicode_buffer(512); n = wintypes.DWORD(512)
        ok = _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        _k.CloseHandle(h)
        return buf.value.lower() if ok else ""
    except Exception:
        return ""


def _close_one(h, title):
    try:
        _u.PostMessageW(h, 0x0010, None, None)             # WM_CLOSE（非阻塞、不抢焦点）
        time.sleep(0.35)
        if _u.IsWindow(h):
            _u.PostMessageW(h, 0x0112, ctypes.c_void_p(0xF060), None)   # WM_SYSCOMMAND/SC_CLOSE 兜底
            time.sleep(0.35)
        STAT["closed"] += 1
        _log("已自动关闭弹窗: %s（%s）" % (title, "已关闭" if not _u.IsWindow(h) else "已发送关闭指令"))
    except Exception:
        pass


def _scan_once():
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _):
        try:
            if not _u.IsWindowVisible(h): return True
            ln = _u.GetWindowTextLengthW(h)
            if ln <= 0: return True
            buf = ctypes.create_unicode_buffer(ln + 1)
            _u.GetWindowTextW(h, buf, ln + 1)
            title = buf.value
            if not any(k in title for k in TITLE_KEYS): return True
            pid = wintypes.DWORD()
            _u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            exe = _proc_name(pid.value)
            if not any(k in exe for k in PROC_KEYS):
                _log("同名窗口属主非沙盒组件，跳过: %s (%s)" % (title, exe or "未知进程"))
                return True
            STAT["seen"] += 1
            _close_one(h, title)
        except Exception:
            pass
        return True
    try: _u.EnumWindows(cb, 0)
    except Exception: pass


def start(log=None):
    """启动拦截线程（幂等；默认随程序启动自动调用，无需用户配置）"""
    global _logfn, _started
    if log: _logfn = log
    if _started: return True
    _started = True

    def loop():
        _log("弹窗拦截已启动（监听: %s，轮询 %.2fs）" % ("/".join(TITLE_KEYS), POLL))
        while True:
            try: _scan_once()
            except Exception: pass
            time.sleep(POLL)
    threading.Thread(target=loop, daemon=True, name="popupguard").start()
    return True