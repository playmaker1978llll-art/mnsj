# -*- coding: utf-8 -*-
"""Sandboxie 控制层（纯 CLI 版）：启动/终止/清沙/列PID/沙盒枚举/窗口查找与副屏平铺。不依赖 SbieDll，无需管理员。"""
import ctypes, subprocess, os, re, time
from ctypes import wintypes

try: ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 每显示器DPI感知：窗口/截图/点击坐标统一为物理像素
except Exception: ctypes.windll.user32.SetProcessDPIAware()

import sys
_PANEL = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
_PROJ = os.path.dirname(_PANEL)
_S = os.path.join(_PROJ, "Sandboxie-Plus")


def _svc_dir():                              # 服务安装目录（只读注册表探测，本目录不通时的备胎）
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\SbieSvc")
        return winreg.QueryValueEx(k, "ImagePath")[0].strip('"').rsplit("\\", 1)[0]
    except Exception:
        return _S


SBIE = _S if os.path.exists(_S + r"\Start.exe") else _svc_dir()   # 沙盒目录：优先项目内便携版，其次系统安装目录（面板可改）
_RESERVED = ("GlobalSettings", "UserSettings", "Template")   # 配置保留节，不是沙盒
_START, _DONE = SBIE + r"\Start.exe", False


def _ver(p):                                 # 读文件四段版本号（ctypes，不依赖pywin32）；失败返回None
    try:
        size = ctypes.windll.version.GetFileVersionInfoSizeW(p, None)
        if not size: return None
        buf = ctypes.create_string_buffer(size)
        if not ctypes.windll.version.GetFileVersionInfoW(p, 0, size, buf): return None
        ptr, ln = ctypes.c_void_p(), ctypes.c_uint()
        if not ctypes.windll.version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)): return None
        class FI(ctypes.Structure):
            _fields_ = [("sig", ctypes.c_ulong), ("sv", ctypes.c_ulong), ("ms", ctypes.c_ulong), ("ls", ctypes.c_ulong)]
        fi = ctypes.cast(ptr, ctypes.POINTER(FI)).contents
        return (fi.ms >> 16, fi.ms & 0xFFFF, fi.ls >> 16, fi.ls & 0xFFFF)
    except Exception:
        return None


def _pick_start():                           # 选与服务/驱动同版本的 Start.exe：版本错配会让沙盒弹"启动程序失败"(SBIE2337)且任何程序都起不来
    global _START, _DONE
    if _DONE: return _START
    b = (boxes_ini() or ["DefaultBox"])[0]
    svc = _svc_dir()
    svc_ver = _ver(os.path.join(svc, "SbieSvc.exe"))
    cands = list(dict.fromkeys(d for d in (svc, SBIE) if os.path.exists(os.path.join(d, "Start.exe"))))
    def rank(d):                             # 与服务同版本最优先；其次服务目录；最后项目内便携版
        return 0 if (svc_ver and _ver(os.path.join(d, "Start.exe")) == svc_ver) else (1 if d == svc else 2)
    for d in sorted(cands, key=rank):
        try:
            if subprocess.run([os.path.join(d, "Start.exe"), "/box:" + b, "/listpids"], capture_output=True, timeout=10, creationflags=0x08000000).returncode == 0:
                _START = os.path.join(d, "Start.exe"); break
        except (OSError, subprocess.TimeoutExpired): continue
    _DONE = True
    return _START


def sbie_home():                             # 当前生效的 Sandboxie 运行目录（供面板拉起同版本 SandMan）
    return os.path.dirname(_pick_start())


def boxes_ini():                             # 沙盒名：只读解析配置（系统级+本目录双份，UTF-16/8 自动识别）
    files = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Sandboxie.ini"), os.path.join(SBIE, "Sandboxie.ini")]
    out = []
    for p in files:
        try:                                  # 单文件异常（被占用/无权限/编码异常）不影响其余来源，绝不抛异常打断调用方（面板刷新/启动流程）
            if not os.path.exists(p): continue
            with open(p, "rb") as f: raw = f.read()
            txt = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", errors="ignore")
            out += [b for b in re.findall(r"^\[([^\]]+)\]", txt, re.M) if not b.startswith(_RESERVED)]
        except Exception:
            continue
    return sorted(set(out))


def boxes(): return boxes_ini()


def pids(box):                               # 沙盒内进程 PID 列表（闪退检测核心；输出: 首行数量+每行PID）
    try:
        r = subprocess.run([_pick_start(), "/box:" + box, "/listpids"], capture_output=True, timeout=15, creationflags=0x08000000)
        lines = r.stdout.decode("utf-8", errors="ignore").split()
        return [int(x) for x in lines[1:]] if lines and lines[0].isdigit() else []
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []


def run(box, exe):                           # 在沙盒中启动游戏（工作目录=游戏目录，否则游戏加载不到自身资源而崩溃）
    try:
        subprocess.Popen([_pick_start(), "/box:" + box, exe], cwd=os.path.dirname(exe), creationflags=0x08000000)
        return True
    except Exception:                        # 启动失败（路径/权限异常）不抛异常：由调用方按"启动超时"正常重试
        return False


def kill(box):                               # 终止沙盒内全部进程
    try: subprocess.Popen([_pick_start(), "/box:" + box, "/terminate"], creationflags=0x08000000)
    except Exception: pass


def clean(box):                              # 清空沙盒内容（慎用：会清登录态）
    try: subprocess.Popen([_pick_start(), "/box:" + box, "delete_sandbox_silent"], creationflags=0x08000000)
    except Exception: pass


_u = ctypes.windll.user32
_k = ctypes.windll.kernel32


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def monitor_rects():                         # [(是否主屏, 工作区x,y,w,h)]
    out = []
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def cb(m, dc, r, _):
        info = MONITORINFO(); info.cbSize = ctypes.sizeof(MONITORINFO)
        _u.GetMonitorInfoW(m, ctypes.byref(info))
        out.append((bool(info.dwFlags & 1), (info.rcWork.left, info.rcWork.top, info.rcWork.right - info.rcWork.left, info.rcWork.bottom - info.rcWork.top)))
        return True
    _u.EnumDisplayMonitors(None, None, cb, 0)
    return out


def workspace():                             # 目标屏工作区：优先副屏，无副屏退回主屏
    ms = monitor_rects()
    return ([r for p, r in ms if not p] or [r for p, r in ms] or [(0, 0, _u.GetSystemMetrics(0), _u.GetSystemMetrics(1))])[0]


def win_rect(hwnd):                          # 窗口屏幕矩形 (x,y,w,h)
    r = wintypes.RECT(); _u.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def hwnds_of(pid):                           # 某 PID 的全部可见顶层窗口句柄
    out = []
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _):
        p = wintypes.DWORD(); _u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and _u.IsWindowVisible(h): out.append(h)
        return True
    _u.EnumWindows(cb, 0)
    return out


def top_window(box, pids_ex=None):           # 沙盒内面积最大的可见窗口 (hwnd, rect)
    best = None
    for p in (pids_ex or pids(box)):
        for h in hwnds_of(p):
            r = win_rect(h)
            if r[2] * r[3] > 20000 and (best is None or r[2] * r[3] > best[1][2] * best[1][3]): best = (h, r)
    return best


SHIFT_CM = 1.0                               # 排列整体上移量（厘米；按系统 DPI 换算像素，1cm≈47px@120DPI）


def _lift_px():                              # 上移像素量（DPI感知；失败回退96DPI估算）
    try:
        hdc = _u.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)   # LOGPIXELSX
        _u.ReleaseDC(0, hdc)
        return int(round(dpi / 2.54 * SHIFT_CM))
    except Exception:
        return int(round(96 / 2.54 * SHIFT_CM))


def tile(hwnds, w=1000, h=600):              # 网格：右下角起、右到左、下到上；整体上移 SHIFT_CM 厘米（默认1厘米）
    if not hwnds: return
    wx, wy, sw, sh = workspace()
    lift = _lift_px()
    cols = max(1, sw // max(1, w))           # 一行可容纳的列数
    for i, hw in enumerate(hwnds):
        r, c = divmod(i, cols)
        x = wx + max(0, sw - (c + 1) * w)    # 从右下角起：同行向左延展
        y = max(wy, wy + max(0, sh - (r + 1) * h) - lift)   # 一行排满向上换行 + 整体上移1厘米（不越出工作区顶部）
        _u.SetWindowPos(hw, None, x, y, w, h, 0x0014)  # NOZORDER|NOACTIVATE


# ---------- 输入层：窗口消息优先、物理输入兜底（物理操作一律保存并恢复光标） ----------
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
MK_LBUTTON = 0x0001
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004


def _h(hw):                                  # 句柄统一按指针传：避免 64 位下 HWND 被当成 int 截断
    return ctypes.c_void_p(int(hw)) if hw else None


def _lp(x, y):                               # MAKELPARAM（客户区坐标 → lParam）
    return wintypes.LPARAM(((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF))


def cursor_pos():                            # 当前物理光标位置 (x,y)；失败返回 None
    try:
        p = wintypes.POINT()
        return (int(p.x), int(p.y)) if _u.GetCursorPos(ctypes.byref(p)) else None
    except Exception:
        return None


def set_cursor(x, y):                        # 直接设置物理光标位置（不产生移动轨迹，抢光标感最低）
    try: return bool(_u.SetCursorPos(int(x), int(y)))
    except Exception: return False


def screen_to_client(hw, sx, sy):            # 屏幕坐标 → 目标窗口客户区坐标；不可映射返回 None
    try:
        if not _u.IsWindow(_h(hw)): return None
        pt = wintypes.POINT(int(sx), int(sy))
        if not _u.ScreenToClient(_h(hw), ctypes.byref(pt)): return None
        r = wintypes.RECT()
        if not _u.GetClientRect(_h(hw), ctypes.byref(r)): return None
        if r.right <= 0 or r.bottom <= 0: return None
        if not (0 <= pt.x < r.right and 0 <= pt.y < r.bottom): return None   # 点不在客户区：不投递
        return int(pt.x), int(pt.y)
    except Exception:
        return None


def post_click(hw, sx, sy, hold=0.03):
    """向目标窗口投递鼠标消息（WM_MOUSEMOVE + WM_LBUTTONDOWN/UP）：不移动物理光标、不抢前台。
    返回 True=消息已成功投递（游戏是否响应由流程的模板校验判定，不响应时由调用方降级为物理点击）。"""
    try:
        p = screen_to_client(hw, sx, sy)
        if not p: return False
        lp = _lp(p[0], p[1])
        if not _u.PostMessageW(_h(hw), WM_MOUSEMOVE, 0, lp): return False
        if not _u.PostMessageW(_h(hw), WM_LBUTTONDOWN, MK_LBUTTON, lp): return False
        time.sleep(hold)
        _u.PostMessageW(_h(hw), WM_LBUTTONUP, 0, lp)
        return True
    except Exception:
        return False


def click_physical(sx, sy, hold=0.04, restore=True):
    """物理点击（确实必须模拟输入时使用）：保存原光标位置 → 一次跳转点击 → 立即恢复原位。
    与 pyautogui 的"移动轨迹+点击"相比，光标只跳 2 次且不在目标上停留，尽量不打扰用户。"""
    pos = cursor_pos() if restore else None
    try:
        if not set_cursor(sx, sy): return False
        cur = cursor_pos()                            # 光标没到位（被锁屏/权限拦截）宁可不点，避免点到错误位置
        if cur and (abs(cur[0] - int(sx)) > 2 or abs(cur[1] - int(sy)) > 2): return False
        time.sleep(0.02)
        _u.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(hold)
        _u.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return True
    except Exception:
        return False
    finally:
        if pos: set_cursor(*pos)             # 无论成功失败都还原光标（用户视角"光标没被抢走"）


def drag_physical(p1, p2, steps=10, hold=0.02, restore=True):
    """物理拖动（人数滑块等必须拖拽的场景）：同样保存/恢复光标，并把移动拆成固定少量步进
    （原 pyautogui 按时间连续插值，移动频率高、抢光标感强）。"""
    pos = cursor_pos() if restore else None
    try:
        if not set_cursor(p1[0], p1[1]): return False
        cur = cursor_pos()                            # 起点没到位：不做拖动（避免拖到错误控件/误改窗口）
        if cur and (abs(cur[0] - int(p1[0])) > 2 or abs(cur[1] - int(p1[1])) > 2): return False
        time.sleep(0.05)
        _u.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(hold)
        for i in range(1, max(1, int(steps)) + 1):
            x = p1[0] + (p2[0] - p1[0]) * i / steps
            y = p1[1] + (p2[1] - p1[1]) * i / steps
            set_cursor(x, y); time.sleep(hold)
        _u.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return True
    except Exception:
        return False
    finally:
        if pos: set_cursor(*pos)


def force_foreground(hw):
    """把目标窗口切到前台（纯 API：AttachThreadInput 绕过前台锁 + BringWindowToTop），不模拟鼠标点击。
    返回 True=已在前台。仅在物理点击前需要，消息点击路径完全不调用（不抢焦点）。"""
    try:
        if not hw or not _u.IsWindow(_h(hw)): return False
        _u.ShowWindow(_h(hw), 9)                       # SW_RESTORE
        tgt = int(hw) & 0xFFFFFFFF                     # 统一按 32 位句柄比较（默认 restype 会按有符号截断）
        if (int(_u.GetForegroundWindow() or 0) & 0xFFFFFFFF) == tgt: return True
        fg = int(_u.GetForegroundWindow() or 0) & 0xFFFFFFFF
        tid_cur = _k.GetCurrentThreadId()
        tid_fg = _u.GetWindowThreadProcessId(_h(fg), None) if fg else 0
        attached = False
        if tid_fg and tid_fg != tid_cur:
            attached = bool(_u.AttachThreadInput(tid_cur, tid_fg, True))
        try:
            _u.BringWindowToTop(_h(hw))
            _u.SetForegroundWindow(_h(hw))
        finally:
            if attached: _u.AttachThreadInput(tid_cur, tid_fg, False)
        return (int(_u.GetForegroundWindow() or 0) & 0xFFFFFFFF) == tgt
    except Exception:
        return False