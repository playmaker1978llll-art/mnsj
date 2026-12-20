# -*- coding: utf-8 -*-
"""窗口同步控制工具 v1.0（类 MuMu 多开同步；独立工具窗口，集成于总控面板）

原理：全局低级钩子(pynput, 不吞事件)捕获键鼠 → 以 **PostMessage 后台消息** 方式分发到多个已勾选目标窗口
      （不抢占前台、不切换焦点、不注入 DLL），因此支持"后台窗口同步"。
· 键盘：WM_KEYDOWN/WM_KEYUP（lParam 含扫描码/扩展位/抬起位）；可选补充 WM_CHAR 字符输入
· 鼠标：WM_MOUSEMOVE / WM_LBUTTON* / WM_MBUTTON* / WM_RBUTTON* / WM_MOUSEWHEEL
        坐标由屏幕坐标换算为各目标窗口客户区坐标（各窗口尺寸不同也能对应同一相对位置）
· 句柄缓存：窗口列表带 TTL 缓存（避免频繁枚举）；分发只使用内存中缓存的句柄，绝不逐事件重新枚举
· 死窗自愈：IsWindow 校验失败 → 自动移出同步列表并提示（不会阻塞其它窗口）
· 低延迟：点击/按键在钩子内即时分发（每窗口一次 PostMessage，微秒级）；鼠标移动合并限流（默认≤125Hz）

已知限制（诚实说明）：PostMessage 对采用 RawInput/DirectInput 独占读取的游戏可能无效——这类程序
不处理窗口消息队列；本工具对常规 Win32/GDI、浏览器、模拟器窗口、以及沙盒内窗口普遍有效。
"""
import os, json, time, threading
import ctypes
from ctypes import wintypes

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
CFGF = os.path.join(BASE, "winsync.json")

# ---------------- Win32 ----------------
_u = ctypes.windll.user32
_k = ctypes.windll.kernel32
_u.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
_u.IsWindow.argtypes = [wintypes.HWND]; _u.IsWindow.restype = wintypes.BOOL
_u.IsWindowVisible.argtypes = [wintypes.HWND]; _u.IsWindowVisible.restype = wintypes.BOOL
_u.GetWindowTextLengthW.argtypes = [wintypes.HWND]; _u.GetWindowTextLengthW.restype = ctypes.c_int
_u.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
_u.GetClassNameW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
_u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
_u.PostMessageW.restype = wintypes.BOOL
_u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
_u.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]; _u.MapVirtualKeyW.restype = ctypes.c_uint
_k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]; _k.OpenProcess.restype = wintypes.HANDLE
_k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_wchar_p, ctypes.POINTER(wintypes.DWORD)]
_k.CloseHandle.argtypes = [wintypes.HANDLE]

WM_KEYDOWN, WM_KEYUP, WM_CHAR, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0102, 0x0104, 0x0105
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0204, 0x0205, 0x0207, 0x0208
WM_MOUSEWHEEL = 0x020A
MK_L, MK_R, MK_M = 0x0001, 0x0002, 0x0010
MAPVK_VK_TO_VSC = 0
# 需要置"扩展键"位的虚拟键（方向键/编辑键/右修饰键/Win 键等）
EXT_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
           0x6F, 0xA3, 0xA5, 0x0D}
SKIP_CLASS = ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow")
SKIP_TITLE = ("迷你世界沙盒多开面板", "窗口同步")
LIST_TTL = 1.5            # 窗口列表缓存有效期（秒）：避免列表频繁枚举（需求9）
MOVE_MIN_MS = 8           # 鼠标移动合并间隔（≈125Hz 上限，兼顾低延迟与不刷爆消息队列）
PRUNE_SEC = 0.5           # 死窗巡检间隔


def _lp(x, y):            # MAKELPARAM
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def _proc_name(pid):      # 进程可执行文件名（失败返回 ""，绝不抛异常）
    try:
        h = _k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h: return ""
        buf = ctypes.create_unicode_buffer(512); n = wintypes.DWORD(512)
        ok = _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        _k.CloseHandle(h)
        return os.path.basename(buf.value) if ok else ""
    except Exception:
        return ""


def _enum_windows():      # 候选窗口列表 [{hwnd,title,proc,pid,w,h}]（只读枚举，异常安全）
    out, self_pid = [], os.getpid()
    try:
        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(h, _l):
            try:
                if not _u.IsWindowVisible(h): return True
                ln = _u.GetWindowTextLengthW(h)
                if ln <= 0: return True
                tb = ctypes.create_unicode_buffer(ln + 1); _u.GetWindowTextW(h, tb, ln + 1)
                title = tb.value.strip()
                if not title or any(k in title for k in SKIP_TITLE): return True
                cls = ctypes.create_unicode_buffer(256); _u.GetClassNameW(h, cls, 256)
                if cls.value in SKIP_CLASS: return True
                pid = wintypes.DWORD(); _u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pid.value == self_pid: return True           # 排除本程序（面板/本工具自身）
                r = wintypes.RECT(); _u.GetWindowRect(h, ctypes.byref(r))
                w, hh = r.right - r.left, r.bottom - r.top
                if w < 40 or hh < 40: return True
                out.append({"hwnd": h, "title": title, "pid": pid.value,
                            "proc": _proc_name(pid.value), "w": w, "h": hh})
            except Exception:
                pass
            return True
        _u.EnumWindows(cb, 0)
    except Exception:
        pass
    return out


class Engine:
    """同步引擎：捕获 + 后台分发。线程安全；任何异常都只记录，不影响钩子存活。"""

    def __init__(self, log=None, on_dead=None):
        self._lk = threading.Lock()
        self.sel = {}                    # hwnd -> {"title","proc","paused"}（已选目标，句柄缓存于此）
        self.types = {"keyboard": True, "mouse_left": True, "mouse_right": True, "mouse_move": True,
                      "mouse_middle": False, "wheel": False, "char": False}
        self.stats = {"events": 0, "sent": 0, "skipped": 0, "dead": 0}
        self.log = log or (lambda *a: None)
        self.on_dead = on_dead or (lambda hwnd, title: None)
        self._running = False
        self._kb = self._ms = self._th = None
        self._mv = None                  # 待发送的移动坐标 (x, y)
        self._mv_t = 0.0
        self._btn = set()                # 当前按下的鼠标按钮（用于移动时携带按键状态）
        self._list_cache, self._list_t = None, 0.0

    # ---------- 目标管理（UI 调用）----------
    def set_target(self, hwnd, title, proc, selected, paused=False):
        with self._lk:
            if selected: self.sel[hwnd] = {"title": title, "proc": proc, "paused": bool(paused)}
            else: self.sel.pop(hwnd, None)

    def set_paused(self, hwnd, paused):
        with self._lk:
            if hwnd in self.sel: self.sel[hwnd]["paused"] = bool(paused)

    def clear(self):
        with self._lk: self.sel.clear()

    def selected(self):
        with self._lk: return {h: dict(v) for h, v in self.sel.items()}

    def windows(self, force=False):       # 候选窗口列表（带 TTL 缓存：避免频繁枚举，需求9）
        now = time.time()
        if force or not self._list_cache or now - self._list_t > LIST_TTL:
            self._list_cache, self._list_t = _enum_windows(), now
        return list(self._list_cache)

    # ---------- 开关 ----------
    def running(self):
        return self._running

    def start(self):
        if self._running: return True
        try:
            from pynput import keyboard, mouse
            self._kb = keyboard.Listener(on_press=self._on_press, on_release=self._on_release, suppress=False)
            self._ms = mouse.Listener(on_move=self._on_move, on_click=self._on_click,
                                      on_scroll=self._on_scroll, suppress=False)
            self._kb.daemon = True; self._ms.daemon = True
            self._kb.start(); self._ms.start()
            self._running = True
            self._th = threading.Thread(target=self._loop, daemon=True, name="winsync")
            self._th.start()
            self.log("窗口同步：已启动（捕获键盘/鼠标 → PostMessage 后台分发）")
            return True
        except Exception as e:
            self.log("窗口同步：启动失败（需 pip 安装 pynput）：%r" % e)
            self._running = False
            return False

    def stop(self):
        self._running = False
        for h in (self._kb, self._ms):
            try:
                if h: h.stop()
            except Exception:
                pass
        self._kb = self._ms = None
        self.log("窗口同步：已停止")
        return True

    # ---------- 目标快照 / 死窗自愈 ----------
    def _targets(self):
        with self._lk:
            items = [(h, v["paused"]) for h, v in self.sel.items() if not v["paused"]]
        live = []
        for h, paused in items:
            if _u.IsWindow(h):
                live.append(h)
            else:
                self._drop(h)
        return live

    def _drop(self, hwnd):                 # 死窗：移出同步列表 + 提示（需求10）
        with self._lk:
            info = self.sel.pop(hwnd, None)
        if info is not None:
            self.stats["dead"] += 1
            self.log("窗口同步：目标窗口已关闭/不可用，已自动移出同步列表 → %s(%s)" % (info["title"], info["proc"]))
            try: self.on_dead(hwnd, info["title"])
            except Exception: pass

    # ---------- 捕获回调（钩子线程；全程兜底，绝不外抛）----------
    def _on_press(self, key):
        if not self._running or not self.types.get("keyboard"): return
        try:
            vk = _vk_of(key)
            if vk is None: return
            self.stats["events"] += 1
            self._keys(vk, False)
            if self.types.get("char"):
                ch = getattr(key, "char", None)
                if ch: self._chars(ch)
        except Exception:
            pass

    def _on_release(self, key):
        if not self._running or not self.types.get("keyboard"): return
        try:
            vk = _vk_of(key)
            if vk is None: return
            self._keys(vk, True)
        except Exception:
            pass

    def _on_move(self, x, y):              # 合并限流：只记最新位置，由分发线程按节拍送出
        if not self._running or not self.types.get("mouse_move"): return
        try:
            self._mv = (int(x), int(y))
        except Exception:
            pass

    def _on_click(self, x, y, button, pressed):
        if not self._running: return
        try:
            name = getattr(button, "name", str(button))
            msg, mk = {"left": (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_L), "right": (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_R),
                       "middle": (WM_MBUTTONDOWN, WM_MBUTTONUP, MK_M)}.get(name, (None, None, None))
            if msg is None: return
            key = {"left": "mouse_left", "right": "mouse_right", "middle": "mouse_middle"}[name]
            if not self.types.get(key): return
            self.stats["events"] += 1
            if pressed: self._btn.add(mk)
            else: self._btn.discard(mk)
            self._mouse(msg[0] if pressed else msg[1], int(x), int(y))
        except Exception:
            pass

    def _on_scroll(self, x, y, dx, dy):
        if not self._running or not self.types.get("wheel"): return
        try:
            self.stats["events"] += 1
            self._wheel(int(x), int(y), int(dy) * 120)
        except Exception:
            pass

    # ---------- 分发（PostMessage：不抢前台，支持后台窗口）----------
    def _keys(self, vk, up):
        sc = _u.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        ext = 1 if vk in EXT_VKS else 0
        lp = 1 | ((sc & 0xFF) << 16) | (ext << 24) | ((1 if up else 0) << 30) | ((1 if up else 0) << 31)
        msg = (WM_SYSKEYUP if ext and up else WM_SYSKEYDOWN) if ext else (WM_KEYUP if up else WM_KEYDOWN)
        for h in self._targets():
            try:
                if _u.PostMessageW(h, msg, vk, lp): self.stats["sent"] += 1
            except Exception:
                pass

    def _chars(self, ch):
        for c in ch:
            for h in self._targets():
                try:
                    if _u.PostMessageW(h, WM_CHAR, ord(c), 1): self.stats["sent"] += 1
                except Exception:
                    pass

    def _client(self, h, sx, sy):          # 屏幕坐标 → 目标窗口客户区坐标（含边界钳制；不可映射返回 None）
        try:
            r = wintypes.RECT(); _u.GetClientRect(h, ctypes.byref(r))
            if r.right <= 0 or r.bottom <= 0: return None          # 最小化/无客户区：无法映射
            pt = wintypes.POINT(int(sx), int(sy))
            if not _u.ScreenToClient(h, ctypes.byref(pt)): return None
            x = max(0, min(r.right - 1, pt.x)); y = max(0, min(r.bottom - 1, pt.y))
            return x, y
        except Exception:
            return None

    def _mouse(self, msg, sx, sy):
        for h in self._targets():
            p = self._client(h, sx, sy)
            if not p: continue
            btn = 0
            for m in self._btn: btn |= m
            try:
                if _u.PostMessageW(h, msg, btn, _lp(p[0], p[1])): self.stats["sent"] += 1
            except Exception:
                pass

    def _wheel(self, sx, sy, delta):
        for h in self._targets():
            try:
                w = ((delta & 0xFFFF) << 16) | (sum(self._btn) & 0xFFFF)
                if _u.PostMessageW(h, WM_MOUSEWHEEL, w, _lp(sx, sy)): self.stats["sent"] += 1   # 滚轮用屏幕坐标
            except Exception:
                pass

    def _loop(self):                       # 分发线程：移动限流 + 死窗巡检
        last_prune = 0.0
        while self._running:
            try:
                now = time.time()
                if self._mv is not None and (now - self._mv_t) * 1000 >= MOVE_MIN_MS:
                    x, y = self._mv; self._mv = None; self._mv_t = now
                    self.stats["events"] += 1
                    self._mouse(WM_MOUSEMOVE, x, y)
                if now - last_prune >= PRUNE_SEC:
                    last_prune = now
                    self._targets()            # 顺带巡检死窗（需求10）
                time.sleep(MOVE_MIN_MS / 1000.0)
            except Exception:
                time.sleep(0.05)


def _vk_of(key):                              # pynput 按键对象 → 虚拟键码（失败返回 None）
    for src in (key, getattr(key, "value", None)):
        v = getattr(src, "vk", None)
        if v: return int(v)
    ch = getattr(key, "char", None)
    if ch and len(ch) == 1 and ch.isalnum():
        return ord(ch.upper())
    return None


# ==================== 可视化界面 ====================
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QHeaderView, QCheckBox, QLineEdit, QSpinBox, QAbstractItemView)
from PySide6.QtCore import Qt, QTimer


class SyncWin(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("窗口同步（多窗口同步控制）"); self.resize(940, 700)
        self.eng = Engine(log=self._log, on_dead=self._on_dead)
        self._rows = {}                       # hwnd -> (chk_sync, chk_pause)
        self._load()
        root = QVBoxLayout(self); root.setSpacing(8)

        # ① 同步开关 + 状态
        top = QHBoxLayout()
        self.b_toggle = QPushButton("启动同步"); self.b_toggle.setCheckable(True); self.b_toggle.setMinimumHeight(34)
        self.b_toggle.setStyleSheet("QPushButton{font-weight:700;} QPushButton:checked{background:#2FB344;color:#fff;}")
        self.b_toggle.clicked.connect(self._toggle)
        self.lb_state = QLabel("已停止"); self.lb_state.setStyleSheet("font-weight:700;")
        self.lb_stat = QLabel("-"); self.lb_stat.setStyleSheet("color:#8A9099;")
        top.addWidget(self.b_toggle); top.addWidget(self.lb_state); top.addStretch(1); top.addWidget(self.lb_stat)
        root.addLayout(top)

        # ② 操作类型（需求8）
        types = QHBoxLayout(); types.addWidget(QLabel("同步操作："))
        self.cb = {}
        for key, txt in (("keyboard", "键盘"), ("mouse_left", "鼠标左键"), ("mouse_right", "鼠标右键"),
                         ("mouse_move", "鼠标移动"), ("mouse_middle", "鼠标中键"), ("wheel", "滚轮"),
                         ("char", "字符输入(WM_CHAR)")):
            c = QCheckBox(txt); c.setChecked(self.eng.types.get(key, False))
            c.stateChanged.connect(lambda _s, k=key: self._on_type(k))
            self.cb[key] = c; types.addWidget(c)
        types.addStretch(1); root.addLayout(types)

        # ③ 窗口列表工具条
        bar = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText("按标题或进程名筛选…"); self.search.setFixedWidth(240)
        self.search.textChanged.connect(lambda _: self.reload())
        b_rf = QPushButton("立即刷新"); b_rf.clicked.connect(lambda: self.reload(force=True))
        self.cb_auto = QCheckBox("自动刷新"); self.cb_auto.setChecked(True)
        self.sp_sec = QSpinBox(); self.sp_sec.setRange(1, 60); self.sp_sec.setValue(3); self.sp_sec.setSuffix(" 秒")
        self.sp_sec.valueChanged.connect(self._apply_auto)
        b_selall = QPushButton("全选"); b_selall.clicked.connect(lambda: self._check_all(True))
        b_selnone = QPushButton("清空选择"); b_selnone.clicked.connect(lambda: self._check_all(False))
        for w in (QLabel("搜索:"), self.search, b_rf, self.cb_auto, self.sp_sec, b_selall, b_selnone):
            bar.addWidget(w)
        bar.addStretch(1); root.addLayout(bar)

        # ④ 窗口表格：勾选同步 / 暂停 / 标题 / 进程 / 句柄 / 尺寸
        self.tb = QTableWidget(0, 6)
        self.tb.setHorizontalHeaderLabels(["同步", "暂停", "窗口标题", "进程", "句柄", "尺寸"])
        self.tb.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tb.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tb.verticalHeader().setVisible(False)
        hh = self.tb.horizontalHeader()
        for i, mode in ((0, QHeaderView.Fixed), (1, QHeaderView.Fixed), (2, QHeaderView.Stretch),
                        (3, QHeaderView.ResizeToContents), (4, QHeaderView.ResizeToContents), (5, QHeaderView.ResizeToContents)):
            hh.setSectionResizeMode(i, mode)
        self.tb.setColumnWidth(0, 52); self.tb.setColumnWidth(1, 52)
        root.addWidget(self.tb, 1)

        self.tip = QLabel("提示：勾选“同步”的窗口会收到键鼠事件（后台即可，无需切到前台）；勾选“暂停”可单独暂停该窗口接收。"
                          "运行中会实时提示已关闭的窗口。")
        self.tip.setWordWrap(True); self.tip.setStyleSheet("color:#8A9099;")
        root.addWidget(self.tip)
        self.status = QLabel("-"); self.status.setWordWrap(True); self.status.setStyleSheet("color:#3C4350;")
        root.addWidget(self.status)

        self.timer = QTimer(self); self.timer.timeout.connect(self._tick); self.timer.start(500)
        self._apply_auto(); self.reload(force=True)

    # ---------- 配置 ----------
    def _load(self):
        try:
            d = json.load(open(CFGF, encoding="utf-8"))
            self.eng.types.update({k: bool(v) for k, v in (d.get("types") or {}).items() if k in self.eng.types})
            self._auto = bool(d.get("auto_refresh", True)); self._sec = int(d.get("refresh_sec", 3))
        except Exception:
            self._auto, self._sec = True, 3

    def _save(self):
        try:
            json.dump({"types": self.eng.types, "auto_refresh": self._auto, "refresh_sec": self._sec},
                      open(CFGF, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        except Exception as e:
            self._log("窗口同步：配置保存失败（本次运行内生效）：%r" % e)

    def _on_type(self, key):
        self.eng.types[key] = self.cb[key].isChecked(); self._save()

    def _apply_auto(self):
        self._auto = self.cb_auto.isChecked(); self._sec = self.sp_sec.value()
        self.timer.setInterval(500 if self.eng.running() else 500)
        if self._auto: self._auto_t = self._auto_t if hasattr(self, "_auto_t") else 0.0
        self._save()

    # ---------- 列表 ----------
    def reload(self, force=False):
        try:
            items = self.eng.windows(force=force)
            q = self.search.text().strip().lower()
            if q: items = [w for w in items if q in w["title"].lower() or q in (w["proc"] or "").lower()]
            sel = self.eng.selected()
            keep = {w["hwnd"] for w in items}
            for h in list(self._rows):                    # 列表里消失的窗口：行移除（句柄缓存同步清理）
                if h not in keep: self._del_row(h)
            self.tb.setRowCount(len(items))
            for i, w in enumerate(items):
                h = w["hwnd"]
                if h not in self._rows: self._mk_row(h)
                chk, pau = self._rows[h]
                chk.setChecked(h in sel)
                pau.setChecked(bool(sel.get(h, {}).get("paused", False)))
                for col, txt in ((2, w["title"]), (3, w["proc"] or "-"), (4, "0x%X" % h), (5, "%dx%d" % (w["w"], w["h"]))):
                    it = QTableWidgetItem(txt); self.tb.setItem(i, col, it)
                self.tb.setCellWidget(i, 0, chk); self.tb.setCellWidget(i, 1, pau)
            self.status.setText("共 %d 个候选窗口，已选 %d 个 ｜ 仅列出可见且有标题的窗口（已排除本程序自身）"
                                % (len(items), len(sel)))
        except Exception as e:
            self._log("窗口同步：刷新列表异常：%r" % e)

    def _mk_row(self, hwnd):
        chk = QCheckBox(); pau = QCheckBox()
        chk.stateChanged.connect(lambda _s, h=hwnd: self._on_sel(h))
        pau.stateChanged.connect(lambda _s, h=hwnd: self._on_pause(h))
        self._rows[hwnd] = (chk, pau)

    def _del_row(self, hwnd):                             # 行/句柄缓存清理
        self._rows.pop(hwnd, None)
        self.eng.set_target(hwnd, "", "", False)

    def _row_info(self, hwnd):                            # 取标题/进程（从当前列表缓存）
        for w in (self.eng._list_cache or []):
            if w["hwnd"] == hwnd: return w["title"], w["proc"]
        return "", ""

    def _on_sel(self, hwnd):
        t, p = self._row_info(hwnd)
        chk, pau = self._rows[hwnd]
        self.eng.set_target(hwnd, t, p, chk.isChecked(), pau.isChecked())
        self.status.setText("已选 %d 个窗口" % len(self.eng.selected()))

    def _on_pause(self, hwnd):
        self.eng.set_paused(hwnd, self._rows[hwnd][1].isChecked())

    def _check_all(self, on):
        for h in list(self._rows):
            self._rows[h][0].setChecked(bool(on))

    # ---------- 开关 / 计时 ----------
    def _toggle(self):
        if self.b_toggle.isChecked():
            if self.eng.start(): self.b_toggle.setText("停止同步")
            else: self.b_toggle.setChecked(False)
        else:
            self.eng.stop(); self.b_toggle.setText("启动同步")
        self._render()

    def _tick(self):
        if self._auto and time.time() - getattr(self, "_auto_t", 0) >= self._sec:
            self._auto_t = time.time(); self.reload(force=True)
        self._render()

    def _render(self):
        try:
            run = self.eng.running()
            self.lb_state.setText("同步中" if run else "已停止")
            self.lb_state.setStyleSheet("font-weight:700;color:%s;" % ("#2FB344" if run else "#9AA1AC"))
            s = self.eng.stats
            self.lb_stat.setText("已选 %d ｜ 事件 %d ｜ 投递 %d ｜ 移出失效窗口 %d"
                                 % (len(self.eng.selected()), s["events"], s["sent"], s["dead"]))
        except Exception:
            pass

    def _on_dead(self, hwnd, title):                      # 死窗回调（引擎线程 → 界面安全刷新）
        try:
            self._rows.pop(hwnd, None)
            QTimer.singleShot(0, lambda: self.reload(force=True))
        except Exception:
            pass

    def _log(self, msg):
        try:
            self.status.setText(str(msg))
        except Exception:
            pass

    def closeEvent(self, e):
        try: self.eng.stop()
        except Exception: pass
        super().closeEvent(e)
