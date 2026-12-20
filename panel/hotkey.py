# -*- coding: utf-8 -*-
"""快捷键管理模块 v2.0：真正的系统级全局热键（暂停/恢复 + 急停）+ 用户接管自动暂停。
组成：
  · 系统级热键通道(Win32 RegisterHotKey + 独立线程消息循环)：面板失焦/最小化/光标不在面板/
    游戏全屏时同样响应；不依赖键盘钩子是否被系统或安全软件拦截。
  · 钩子兜底通道(pynput 低级钩子)：系统级注册被占用/失败时仍可用；两条通道共用同一防抖计时，
    同一次按键最多只触发一次（不会因为"双通道"而重复暂停/重复急停）。
  · 重复注册防护：同一组合只注册一次(ID 复用)，改键先注销旧 ID 再注册新 ID，退出时全部 UnregisterHotKey。
  · 用户接管检测：真实鼠标/键盘操作 → 自动暂停自动化（可关闭）；程序自身模拟输入经 note_self_input()
    设置宽限期，宽限内的键鼠事件不判为用户接管。
  · 组合解析/展示/冲突检测/恢复默认/配置持久化（回调交给面板写 config.json）。
状态语义：resume_evt 已置位=「光标控制中」；已清除=「已暂停等待唤醒」。
日志：_hotkey.log（追加，超限自动截断；监听线程内全程 try/except，任何异常都不影响主程序）。"""
import ctypes, os, re, threading, time
from ctypes import wintypes

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, "_hotkey.log")
DEFAULT = "f9"                                        # 默认暂停快捷键
MODS = ("ctrl", "alt", "shift", "win")                # 修饰键（固定顺序，序列化/展示一致）
MODSET = set(MODS)
MOD_ALIAS = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift",
             "win": "win", "windows": "win", "super": "win", "cmd": "win", "meta": "win"}
NAMED = {"space", "tab", "enter", "esc", "delete", "insert", "home", "end",
         "pageup", "pagedown", "up", "down", "left", "right"}
CANON = {"ctrl_l": "ctrl", "ctrl_r": "ctrl", "ctrl": "ctrl", "alt_l": "alt", "alt_r": "alt", "alt": "alt", "alt_gr": "alt",
         "shift": "shift", "shift_l": "shift", "shift_r": "shift", "cmd": "win", "cmd_l": "win", "cmd_r": "win",
         "escape": "esc", "page_up": "pageup", "page_down": "pagedown", "return": "enter"}
BLACKLIST = {                                         # 系统/常用软件高频快捷键（保存时提示，不强制阻止）
    frozenset({"ctrl", "c"}): "系统/编辑器「复制」", frozenset({"ctrl", "v"}): "系统/编辑器「粘贴」",
    frozenset({"ctrl", "x"}): "系统/编辑器「剪切」", frozenset({"ctrl", "z"}): "系统/编辑器「撤销」",
    frozenset({"ctrl", "a"}): "系统/编辑器「全选」", frozenset({"ctrl", "s"}): "多数软件「保存」",
    frozenset({"ctrl", "f"}): "多数软件「查找」", frozenset({"ctrl", "p"}): "多数软件「打印」",
    frozenset({"ctrl", "alt", "a"}): "QQ/微信默认「截图」", frozenset({"alt", "a"}): "微信默认「截图」",
    frozenset({"ctrl", "alt", "z"}): "QQ 默认「提取消息」",
    frozenset({"ctrl", "shift", "esc"}): "Windows「任务管理器」", frozenset({"alt", "f4"}): "Windows「关闭当前窗口」",
    frozenset({"alt", "tab"}): "Windows「切换窗口」", frozenset({"ctrl", "space"}): "输入法「中英文切换」",
    frozenset({"win", "d"}): "Windows「显示桌面」", frozenset({"win", "e"}): "Windows「文件资源管理器」",
    frozenset({"win", "l"}): "Windows「锁定计算机」", frozenset({"win", "r"}): "Windows「运行」",
    frozenset({"win", "s"}): "Windows「搜索」", frozenset({"win", "tab"}): "Windows「任务视图」",
    frozenset({"f1"}): "多数软件「帮助」", frozenset({"f5"}): "浏览器/工具「刷新」",
    frozenset({"f11"}): "浏览器「全屏」", frozenset({"f12"}): "浏览器/IDE「开发者工具」",
}
VK_NAMED = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "delete": 0x2E, "insert": 0x2D,
            "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28,
            "left": 0x25, "right": 0x27}
DEBOUNCE = 0.25                                       # 暂停键防抖：同一次按键（含双通道重复上报）只切一次
STOP_DEBOUNCE = 1.0                                   # 急停键防抖：避免双通道/长按重复停全部沙盒
PAUSE_LOG_SEC = 60                                    # 暂停待命期间的心跳日志间隔（区分"用户主动暂停"与"卡死"）
WATCH_INTERVAL = 5                                    # 监听守护巡检间隔（线程异常退出后自动重新拉起）
WATCH_BACKOFF = 60                                    # 连续拉起失败后的重试退避（防日志刷屏）
TAKEOVER_GRACE = 1.0                                  # 程序自身模拟输入的宽限期（秒）：期内键鼠事件不算用户接管
START_GRACE = 3.0                                     # 自动化刚启动/刚恢复后的宽限（秒）：避免"点了启动、一动鼠标就暂停"
HK_BASE_ID = 0xB1E0                                   # 系统级热键 ID 起始值（与探测 ID 0xB1D0 分开，避免自撞）
HK_ID_SPAN = 0x1E                                     # ID 池大小（实际最多 2 个组合，足够复用）
WM_HOTKEY, WM_QUIT, WM_CTL = 0x0312, 0x0012, 0x8000 + 0x51   # WM_CTL=线程内"重新同步注册"指令
MOD_NOREPEAT = 0x4000                                 # 长按不重复触发（Win7+；不支持时自动退回普通注册）
ERR_ALREADY_REG = 1409                                # ERROR_HOTKEY_ALREADY_REGISTERED

try:                                                  # 系统级热键资源：非 Windows 环境不阻断模块导入（面板其它功能照常）
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
except Exception:
    _u32 = _k32 = None

resume_evt = threading.Event(); resume_evt.set()      # set=光标控制中；clear=已暂停等待唤醒
_lock = threading.RLock()
_cur = DEFAULT                                        # 当前暂停快捷键（规范化小写串，如 f9 / ctrl+alt+f9）
_stop_combo = None                                    # 可选：面板急停键（与暂停键共用同一套通道）
_listener = None                                      # pynput 钩子线程（兜底通道）
_kb_listener = _ms_listener = None                    # pynput 监听对象（退出时需 stop）
_persist = _state_cb = _logfn = _stop_cb = None
_stats = {"toggles": 0, "ignored": 0, "restarts": 0, "win32": 0, "hook": 0, "stops": 0, "takeovers": 0}
_last_toggle = 0.0                                    # 上次暂停键生效时刻（防抖用）
_last_stop = 0.0                                      # 上次急停生效时刻（防抖用）
_enabled = False                                      # 是否已启动监听（守护线程据此巡检）
_watchdog = None
_watch_fail = 0                                       # 连续拉起失败次数（退避用）
_pause_reason = ""                                    # 暂停来源："hotkey"=快捷键 / "user"=用户接管
_takeover_on = True                                   # 用户接管自动暂停开关
_busy_cb = None                                       # 自动化是否在跑（None=默认视为在跑）
_self_until = 0.0                                     # 程序自身输入宽限截止时刻
_busy_since = 0.0                                     # 自动化"转为在跑"的时刻（启动宽限期起点）
_last_pt = None                                       # 最近一次鼠标位置（判断"真实移动"用）
_capturing = False                                    # 面板正在捕获新快捷键：期间临时注销系统热键（否则按键被系统吞掉收不到）
# 系统级热键线程状态：reg=slot→{id,mods,vk}（已注册）；ids=热键ID→slots；fail=slot→失败原因
_win = {"thread": None, "tid": 0, "reg": {}, "ids": {}, "fail": {}, "next_id": HK_BASE_ID, "last_fail": ""}


def _log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    try:                                              # 日志超64KB自动保留尾部，防长期运行膨胀
        if os.path.exists(LOG) and os.path.getsize(LOG) > 65536:
            open(LOG, "w", encoding="utf-8").write(open(LOG, encoding="utf-8", errors="ignore").read()[-32768:])
        with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    except OSError: pass
    if _logfn:
        try: _logfn("快捷键", msg)
        except Exception: pass


# ---------- 组合解析 / 展示 / 虚拟键映射 ----------
VK_GENERIC = {0x10: "shift", 0x11: "ctrl", 0x12: "alt", 0x5B: "win", 0x5C: "win"}   # 通用/左右修饰键码
VK_NAMED2 = {0x20: "space", 0x09: "tab", 0x0D: "enter", 0x1B: "esc", 0x2E: "delete", 0x2D: "insert",
             0x24: "home", 0x23: "end", 0x21: "pageup", 0x22: "pagedown", 0x26: "up", 0x28: "down",
             0x25: "left", 0x27: "right"}


def canonical(key):                                   # pynput 按键对象 → 规范化 token；无法识别返回 None
    name = getattr(key, "name", None)
    if name:
        n = CANON.get(name, name)
        if n in NAMED or n in MODSET or re.fullmatch(r"f([1-9]|1\d|2[0-4])", n): return n
        return None
    vk = getattr(key, "vk", None)                     # 无名称键：按虚拟键码兜底（覆盖注入事件/通用修饰键）
    if vk is not None:
        if vk in VK_GENERIC: return VK_GENERIC[vk]
        if 0x70 <= vk <= 0x87: return "f%d" % (vk - 0x6F)          # F1-F24
        if 0x30 <= vk <= 0x39: return chr(vk)                      # 数字 0-9
        if 0x41 <= vk <= 0x5A: return chr(vk + 32)                 # 字母 A-Z
        if vk in VK_NAMED2: return VK_NAMED2[vk]
    ch = getattr(key, "char", None)
    return ch.lower() if ch and len(ch) == 1 and ch.isalnum() else None


def parse(combo):                                     # 字符串 → frozenset 规范化集合；无效返回 None（必须恰含1个主键）
    if not combo: return None
    keys = set()
    for t in [x.strip().lower() for x in str(combo).replace(" ", "").split("+")]:
        if not t: continue
        if t in MOD_ALIAS: keys.add(MOD_ALIAS[t])
        elif t in NAMED or re.fullmatch(r"f([1-9]|1\d|2[0-4])", t) or re.fullmatch(r"[a-z0-9]", t): keys.add(t)
        else: return None
    if len(keys - MODSET) != 1: return None
    return frozenset(keys)


def _ordered(keys):
    return [m for m in MODS if m in keys] + sorted(k for k in keys if k not in MODSET)


def fmt(keys):                                        # 集合 → 展示串（Ctrl+Alt+F9）
    return "+".join(t.capitalize() for t in _ordered(keys)) if keys else ""


def _key_str(keys): return "+".join(_ordered(keys))    # 集合 → 规范化存储串（ctrl+alt+f9）


def vk_of(keys):                                      # 集合 → (mods, vk) 供 RegisterHotKey；无法映射返回 None
    mods = (0x0002 if "ctrl" in keys else 0) | (0x0001 if "alt" in keys else 0) \
         | (0x0004 if "shift" in keys else 0) | (0x0008 if "win" in keys else 0)
    mains = [k for k in keys if k not in MODSET]
    if len(mains) != 1: return None
    k = mains[0]
    if re.fullmatch(r"f([1-9]|1\d|2[0-4])", k): vk = 0x70 + int(k[1:]) - 1
    elif re.fullmatch(r"[a-z]", k): vk = 0x41 + ord(k) - ord("a")
    elif re.fullmatch(r"\d", k): vk = 0x30 + int(k)
    elif k in VK_NAMED: vk = VK_NAMED[k]
    else: return None
    return mods, vk


def _probe(keys):                                     # 实测占用：True=可注册；False=已被占用；None=无法实测
    m = vk_of(keys)
    if not m or _u32 is None: return None
    mods, vk = m
    try:
        with _lock:                                   # 与热键线程的注册表互斥（避免读到正在变更的字典）
            own = [(hk["mods"], hk["vk"]) for hk in _win["reg"].values()]
        if (mods, vk) in own: return True             # 本程序自己已注册的组合不算"被占用"（否则改键时误报冲突）
        HKID = 0xB1D0                                 # 探测专用 ID：与正式注册 ID 段分开
        if _u32.RegisterHotKey(None, HKID, mods, vk):
            _u32.UnregisterHotKey(None, HKID); return True
        return False if ctypes.get_last_error() == ERR_ALREADY_REG else None
    except Exception:
        return None


def conflict_check(combo, stop_combo=None):           # 冲突检测 → 提示列表（仅提示，不阻止保存）
    p = parse(combo)
    if not p: return ["无法识别的快捷键组合"]
    warns = []
    if stop_combo and p == parse(stop_combo):
        warns.append("与「全局急停」快捷键（%s）重复：急停与暂停会同时触发，建议区分" % fmt(parse(stop_combo)))
    if p in BLACKLIST:
        warns.append("与常用快捷键冲突：%s" % BLACKLIST[p])
    if not (p & MODSET):
        warns.append("未包含修饰键（Ctrl/Alt/Shift/Win）：会拦截正常按键输入，建议改为带修饰键的组合")
    if _probe(p) is False:
        warns.append("系统实测：该组合已被系统或其他程序注册占用（保存后系统级通道可能无响应，钩子通道仍生效）")
    return warns


# ---------- 状态：暂停 / 恢复 ----------
def paused(): return not resume_evt.is_set()          # True=已暂停等待唤醒（释放光标控制）
def paused_reason(): return _pause_reason              # ""=运行中；"hotkey"=快捷键暂停；"user"=用户接管暂停
def wait_resume():                                    # 暂停期间阻塞等待恢复（供流程步骤挂起用）
    """带心跳与异常兜底：仍保持"暂停即挂起"语义，但不会静默永久卡死——
    处于暂停时每 PAUSE_LOG_SEC 输出一次状态（便于区分"用户主动暂停"与"程序卡死"），
    且任何异常都立即放行（绝不让等待逻辑本身成为新的崩溃点）。"""
    if not paused(): return
    t0 = last = time.time()
    try:
        while paused():
            resume_evt.wait(timeout=WATCH_INTERVAL)   # 分片等待：既保持挂起语义，又能周期性记录心跳
            now = time.time()
            if now - last >= PAUSE_LOG_SEC:
                last = now
                _log("仍处于暂停待命（已等待 %.0f 秒）：按 %s 可恢复运行" % (now - t0, _disp()))
    except Exception as e:
        _log("等待恢复时异常（已忽略并立即继续）：%r" % (e,))
def current(): return _cur
def _disp(): return fmt(parse(_cur)) or str(_cur).upper()
def current_disp(): return _disp()
def info(): return {"combo": _cur, "disp": _disp(), "paused": paused(), "pause_reason": _pause_reason,
                    "takeover": _takeover_on, **_stats}


def health():                                         # 运行健康快照（供面板/排查使用）
    with _lock:
        registered, fails = sorted(_win["reg"].keys()), dict(_win["fail"])
    return {"listener_alive": bool(_listener and _listener.is_alive()), "enabled": _enabled,
            "paused": paused(), "pause_reason": _pause_reason,
            "watchdog_alive": bool(_watchdog and _watchdog.is_alive()),
            "win32_alive": bool(_win["thread"] and _win["thread"].is_alive()),
            "win32_registered": registered, "win32_fail": fails,
            "takeover": _takeover_on, "capturing": _capturing, **_stats}


def force_resume(reason=""):                          # 强制恢复（兜底恢复通道：保证暂停状态一定可解除）
    global _pause_reason
    try:
        if paused():
            resume_evt.set(); _pause_reason = ""
            note_self_input(START_GRACE)
            _log("强制恢复光标控制%s" % ("（原因：%s）" % reason if reason else ""))
            if _state_cb:
                try: _state_cb(False)
                except Exception: pass
            return True
    except Exception as e:
        try: _log("强制恢复异常：%r" % (e,))
        except Exception: pass
    return False


# ---------- 程序自身输入声明 / 用户接管检测 ----------
def note_self_input(sec=TAKEOVER_GRACE):
    """声明"接下来的这段时间内的键鼠事件来自本程序"（物理点击/拖拽/恢复光标前后调用）。
    宽限期内捕获到的鼠标移动/点击/按键一律不判为用户接管，避免自动化把自己的动作当成用户操作。"""
    global _self_until
    try: _self_until = max(_self_until, time.time() + float(sec))
    except Exception: _self_until = time.time() + TAKEOVER_GRACE


def set_takeover(enabled=True, busy=None):
    """用户接管自动暂停开关；busy=回调，返回自动化当前是否在跑（False 时不做接管判定）"""
    global _takeover_on, _busy_cb
    _takeover_on = bool(enabled)
    if busy is not None: _busy_cb = busy


def set_capture(on):
    """面板捕获新快捷键期间调用：临时注销系统级热键（否则组合被系统吞掉，界面收不到按键），
    捕获结束立即恢复；期间暂停键/急停不响应（避免改键途中误触发自动化）。"""
    global _capturing
    _capturing = bool(on)
    _win_wake()
    try: _log("键位捕获%s：系统级热键%s" % ("开始" if _capturing else "结束", "已临时注销" if _capturing else "已恢复"))
    except Exception: pass


def _user_activity(src=""):
    """检测到真实用户操作 → 自动暂停（只在自动化运行且未暂停时生效，重复事件不会重复处理）"""
    global _pause_reason, _busy_since
    try:
        if not _takeover_on or paused(): return
        if time.time() < _self_until: return                     # 程序自身模拟输入的宽限期
        if _busy_cb is not None:
            try:
                busy = bool(_busy_cb())
            except Exception:
                busy = False
        else:
            busy = True
        now = time.time()
        if not busy:
            _busy_since = 0.0                                     # 自动化未在跑：不判定接管
            return
        if not _busy_since:
            _busy_since = now                                     # 刚转为"在跑"：先给一个启动宽限期
            return
        if now - _busy_since < START_GRACE: return
        resume_evt.clear(); _pause_reason = "user"
        _stats["takeovers"] += 1
        _log("检测到用户%s操作 → 已自动暂停自动化（按 %s 恢复；面板可关闭「用户操作自动暂停」）" % (src or "键鼠", _disp()))
        if _state_cb:
            try: _state_cb(True)
            except Exception: pass
    except Exception:
        pass


# ---------- 系统级热键通道（Win32 RegisterHotKey + 线程消息循环） ----------
def _win_plans():
    """当前需要注册的组合：{(mods,vk): [slot...]}；同一组合只注册一次（暂停/急停配成同一键时共用一条注册）"""
    if _capturing: return {}, {}                      # 面板捕获新快捷键期间：临时全部注销，保证按键能到达界面
    want, fails = {}, {}
    for slot, combo in (("pause", _cur), ("stop", _stop_combo)):
        if not combo: continue
        keys = parse(combo)
        m = vk_of(keys) if keys else None
        if not m:
            fails[slot] = "该组合无法注册为系统热键"
            continue
        want.setdefault(m, []).append(slot)
    return want, fails


def _next_hkid():                                     # 分配热键 ID（只在注册表已清空前使用，ID 池足够复用）
    hkid = _win["next_id"]
    _win["next_id"] = hkid + 1 if hkid < HK_BASE_ID + HK_ID_SPAN else HK_BASE_ID
    return hkid


def _win_apply():                                     # 只在本线程内调用：把注册状态同步到当前配置
    """幂等：期望状态与现状一致时直接返回（绝不重复注册）；不一致则先注销全部旧 ID 再按组合各注册一次
    （同一组合只注册一条，暂停/急停配成同一键时共用该条注册，触发时两个动作都执行）。"""
    with _lock:                                       # 注册表与 _probe/health 互斥（跨线程读写的唯一入口）
        reg, ids = _win["reg"], _win["ids"]
        want, fails = _win_plans()
        want_state = {s: k for k, ss in want.items() for s in ss}
        cur_state = {s: (hk["mods"], hk["vk"]) for s, hk in reg.items()}
        if cur_state == want_state and ids:
            _win["fail"] = fails
            return
        for hkid in list(ids):                        # ① 全量注销旧注册（改键/急停变化时不留孤儿 ID）
            try: _u32.UnregisterHotKey(None, hkid)
            except Exception: pass
        ids.clear(); reg.clear()
        for (mods, vk), slots in want.items():        # ② 每个组合注册一次
            hkid = _next_hkid()
            ok = False
            try: ok = bool(_u32.RegisterHotKey(None, hkid, mods | MOD_NOREPEAT, vk))
            except Exception: ok = False
            if not ok:                                # 老系统不支持 MOD_NOREPEAT：退回普通注册（防抖兜住长按）
                try: ok = bool(_u32.RegisterHotKey(None, hkid, mods, vk))
                except Exception: ok = False
            if not ok:
                for s in slots: fails[s] = "已被其它程序占用或系统拒绝（RegisterHotKey 失败）"
                continue
            ids[hkid] = tuple(slots)
            for s in slots: reg[s] = {"id": hkid, "mods": mods, "vk": vk}
        _win["fail"] = fails
    txt = "；".join("%s=%s" % (s, r) for s, r in fails.items())
    if txt != _win["last_fail"]:                      # 仅变化时记一条（防日志刷屏）
        _win["last_fail"] = txt
        if txt: _log("系统级热键未注册成功（%s）：已由 pynput 钩子通道兜底" % txt)


def _win_thread():
    try:
        _win["tid"] = int(_k32.GetCurrentThreadId())
        msg = wintypes.MSG()
        _u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # PM_NOREMOVE：先建立线程消息队列，WM_HOTKEY 才有落点
        _win_apply()
        while True:
            r = _u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1: break                   # WM_QUIT / 取消息失败：退出并释放
            if msg.message == WM_HOTKEY:
                for s in _win["ids"].get(int(msg.wParam) & 0xFFFF, ()): _fire(s, "win32")
            elif msg.message == WM_CTL:
                _win_apply()                              # 改键/急停键变化：线程内重新同步注册
            _u32.TranslateMessage(ctypes.byref(msg)); _u32.DispatchMessageW(ctypes.byref(msg))
    except Exception as e:
        _log("系统级热键线程异常退出（钩子通道仍生效）：%r" % e)
    finally:
        with _lock:
            for hk in list(_win["reg"].values()):
                try: _u32.UnregisterHotKey(None, hk["id"])
                except Exception: pass
            _win["reg"].clear(); _win["ids"].clear(); _win["tid"] = 0
        if _win["thread"] is threading.current_thread():
            _win["thread"] = None
        _log("系统级热键通道已退出（热键已注销）")


def _win_start():                                     # 拉起系统级热键线程（幂等）
    if _u32 is None: return False
    with _lock:
        t = _win["thread"]
        if t is not None and t.is_alive(): return True
        try:
            t = threading.Thread(target=_win_thread, daemon=True, name="hotkey-win32")
            t.start(); _win["thread"] = t
            _log("系统级全局热键已启动（RegisterHotKey：面板失焦/最小化/光标不在面板均生效）")
            return True
        except Exception as e:
            _log("系统级热键通道启动失败（钩子通道兜底）：%r" % e)
            return False


def _win_wake():                                      # 通知热键线程重新同步注册（改键后立即生效）
    t, tid = _win["thread"], _win["tid"]
    if not tid or _u32 is None or t is None or not t.is_alive(): return False   # 线程已退出：不向可能被系统复用的线程ID投递
    try: return bool(_u32.PostThreadMessageW(tid, WM_CTL, 0, 0))
    except Exception: return False


def _win_stop():
    global _win
    t, tid = _win["thread"], _win["tid"]
    try:
        if tid and t is not None and t.is_alive() and _u32 is not None:
            _u32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
    except Exception: pass
    if t is not None and t.is_alive():
        try: t.join(timeout=1.5)
        except Exception: pass
    if _u32 is not None:                              # 兜底：线程未能自行注销时按记录直接注销（绝不残留占用）
        with _lock:
            for hk in list(_win["reg"].values()):
                try: _u32.UnregisterHotKey(None, hk["id"])
                except Exception: pass
            _win["reg"].clear(); _win["ids"].clear()


# ---------- 触发：暂停 / 急停（两条通道共用，防抖保证同一次按键只生效一次） ----------
def _fire(slot, ch=""):
    if slot == "pause": _toggle(ch)
    elif slot == "stop": _stop(ch)


def _toggle(ch=""):
    global _last_toggle, _pause_reason
    if _capturing: return                             # 改键捕获中：不响应，避免误暂停
    try:
        now = time.time()
        with _lock:
            if now - _last_toggle < DEBOUNCE:         # 防抖：长按连击/双通道重复上报不产生连续抖动
                _stats["ignored"] += 1
                if _stats["ignored"] % 20 == 1:       # 限频记录，便于排查"按键抖动"
                    _log("忽略重复触发（防抖 %.2fs 内，累计 %d 次）" % (DEBOUNCE, _stats["ignored"]))
                return
            _last_toggle = now
            if ch: _stats[ch] = _stats.get(ch, 0) + 1
            if paused():
                resume_evt.set(); _pause_reason = ""; msg = "已恢复运行（重新获取光标控制）"
                note_self_input(START_GRACE)          # 恢复后宽限：避免"刚恢复就被自己的动作/鼠标余动再次暂停"
            else:
                resume_evt.clear(); _pause_reason = "hotkey"; msg = "已暂停待命（释放光标控制，等待再次触发恢复）"
            _stats["toggles"] += 1
    except Exception as e:                             # 状态切换本身异常绝不外抛（否则会污染 Windows 钩子回调）
        try: _log("快捷键切换异常（已捕获）：%r" % (e,))
        except Exception: pass
        return
    try: _log("快捷键 %s 触发（%s）：%s" % (_disp(), "系统级" if ch == "win32" else "钩子", msg))
    except Exception: pass
    if _state_cb:
        try: _state_cb(paused())
        except Exception: pass


def _stop(ch=""):                                     # 急停：立即停止全部沙盒（双通道去重，避免重复停两遍）
    global _last_stop
    if _capturing: return                             # 改键捕获中：不响应，避免误停全部沙盒
    try:
        now = time.time()
        with _lock:
            if now - _last_stop < STOP_DEBOUNCE: return
            _last_stop = now
            if ch: _stats[ch] = _stats.get(ch, 0) + 1
            _stats["stops"] += 1
    except Exception:
        return
    try: _log("急停快捷键 %s 触发（%s）" % (str(_stop_combo or "").upper(), "系统级" if ch == "win32" else "钩子"))
    except Exception: pass
    if _stop_cb:
        try: _stop_cb()
        except Exception as e: _log("急停回调异常: %r" % e)


# ---------- 钩子兜底通道（pynput 低级钩子：系统级注册被占用时仍可用 + 用户接管检测） ----------
def _listen():
    global _listener, _kb_listener, _ms_listener
    try:                                              # 外层兜底：监听线程自身异常不再静默死亡
        from pynput import keyboard, mouse
        pressed, fired = set(), set()

        def combo_now():
            with _lock: return parse(_cur), (parse(_stop_combo) if _stop_combo else None)

        def on_press(key):
            try:
                c = canonical(key)                    # 规范化；不认识的键直接忽略
                if not c: return
                if c not in MODSET: _user_active("键盘")   # 接管检测（修饰键可能是程序模拟的 Alt，忽略）
                pressed.add(c)
                cur, stop = combo_now()
                if cur and cur <= pressed and "pause" not in fired:
                    fired.add("pause"); _toggle("hook")
                if stop and stop <= pressed and "stop" not in fired:
                    fired.add("stop"); _stop("hook")
            except Exception as e:
                _log("按键处理异常: %r" % e)

        def on_release(key):                          # 组合任一键松开→解除"已触发"锁，下一次按下可再触发
            try:
                c = canonical(key)
                if not c: return
                pressed.discard(c)
                cur, stop = combo_now()
                if not (cur and cur <= pressed): fired.discard("pause")
                if not (stop and stop <= pressed): fired.discard("stop")
            except Exception: pass

        def on_move(x, y):                            # 接管检测：真实移动（非程序自身宽限期内、幅度≥4px）
            global _last_pt
            try:
                if time.time() < _self_until: _last_pt = (int(x), int(y)); return
                if _last_pt and abs(int(x) - _last_pt[0]) + abs(int(y) - _last_pt[1]) < 4:
                    _last_pt = (int(x), int(y)); return
                _last_pt = (int(x), int(y)); _user_active("鼠标移动")
            except Exception: pass

        def on_click(x, y, button, pressed_):
            try:
                if pressed_ and time.time() >= _self_until: _user_active("鼠标点击")
            except Exception: pass

        def on_scroll(x, y, dx, dy):
            try:
                if time.time() >= _self_until: _user_active("滚轮")
            except Exception: pass

        _log("全局快捷键监听线程已启动（暂停=%s，急停=%s；后台/最小化均生效）" % (_disp(), str(_stop_combo or "-").upper()))
        _kb_listener = keyboard.Listener(on_press=on_press, on_release=on_release, daemon=True)
        _kb_listener.start()
        try:
            _ms_listener = mouse.Listener(on_move=on_move, on_click=on_click, on_scroll=on_scroll, daemon=True)
            _ms_listener.start()
        except Exception as e:                        # 鼠标监听失败不影响快捷键；接管检测降级为"仅键盘"
            _ms_listener = None
            _log("鼠标接管检测启动失败（快捷键不受影响）：%r" % e)
        _kb_listener.join()
    except Exception as e:
        _log("快捷键监听线程异常退出（需 pip 安装 pynput / 权限不足）：%r" % e)
    finally:
        for l in (_kb_listener, _ms_listener):
            if l is not None:
                try: l.stop()
                except Exception: pass
        _kb_listener = _ms_listener = None
        _listener = None                              # 允许下次 start() 重新拉起监听（幂等标记复位）


def _user_active(src=""):                             # 钩子回调里调用：接管检测（内部全兜底）
    try: _user_activity(src)
    except Exception: pass


def _spawn():                                         # 拉起单个监听线程（幂等、加锁）；供 start 与守护线程共用
    global _listener
    with _lock:
        t = _listener
        if t is not None and t.is_alive(): return True
        try:
            t = threading.Thread(target=_listen, daemon=True, name="hotkey")
            t.start(); _listener = t
            return True
        except Exception as e:
            _log("监听启动失败（需 pip 安装 pynput）: %r" % e)
            return False


def _watch():                                         # 频道守护：任一线程意外退出 → 自动重新拉起
    global _watch_fail
    while True:
        try:
            time.sleep(WATCH_INTERVAL)
            if not _enabled: continue
            t = _listener
            healthy = bool(t is not None and t.is_alive())
            wt = _win["thread"]
            win_ok = bool(wt is not None and wt.is_alive())
            if healthy and (win_ok or _u32 is None):
                if _watch_fail:                       # 之前失败过、现已健康 → 复位计数并记一条恢复
                    _log("监听守护：快捷键监听已恢复正常")
                    _watch_fail = 0
                continue
            _watch_fail += 1
            if _watch_fail == 1 or _watch_fail % 12 == 1:      # 首次与每约1分钟记一条，防日志刷屏
                _log("监听守护：快捷键通道不在运行，正在自动重新拉起（第 %d 次）" % _watch_fail)
            if not win_ok: _win_start()               # 系统级通道优先（面板失焦也生效）
            if not healthy: _spawn()                  # 钩子通道（系统级注册失败时兜底）
            time.sleep(1.5)                           # 宽限期：确认线程是否真的存活（避免"起手即死"导致计数被误复位）
            t2 = _listener
            wt2 = _win["thread"]
            if (t2 is not None and t2.is_alive()) or (wt2 is not None and wt2.is_alive()):
                _stats["restarts"] += 1
                _log("监听守护：快捷键通道已重新拉起（累计重启 %d 次）" % _stats["restarts"])
                _watch_fail = 0
            elif _watch_fail > 3:                     # 连续失败退避（如 pynput 缺失，避免线程/日志抖动）
                time.sleep(WATCH_BACKOFF)
        except Exception as e:
            try: _log("监听守护异常（已捕获，继续巡检）：%r" % e)
            except Exception: pass


def start(persist=None, state_cb=None, log=None, stop_combo=None, stop_cb=None):   # 幂等；面板启动时调用
    global _persist, _state_cb, _logfn, _stop_combo, _stop_cb, _enabled, _watchdog
    try:
        if persist: _persist = persist
        if state_cb: _state_cb = state_cb
        if log: _logfn = log
        if stop_combo: _stop_combo = stop_combo
        if stop_cb: _stop_cb = stop_cb
        _enabled = True
        _win_start()                                  # ① 系统级热键（真正的全局：失焦/最小化仍响应）
        _win_wake()                                   # 急停键可能刚被设置：让热键线程按最新组合同步一次
        ok = _spawn() or bool(_win["thread"] and _win["thread"].is_alive())   # ② 钩子兜底（同时承担接管检测）
        with _lock:                                   # 监听守护：与监听线程成对启动（只启一个）
            if _watchdog is None or not _watchdog.is_alive():
                _watchdog = threading.Thread(target=_watch, daemon=True, name="hotkey-watchdog")
                _watchdog.start()
        return ok
    except Exception as e:                            # 启动整体兜底：快捷键模块异常绝不影响面板其它功能
        _log("快捷键模块启动异常（已捕获）：%r" % e)
        return False


def shutdown(reason="面板退出"):                       # 退出/重载：注销系统热键 + 停止钩子监听（幂等）
    global _enabled, _listener, _kb_listener, _ms_listener, _watchdog
    _enabled = False
    for l in (_kb_listener, _ms_listener):
        if l is not None:
            try: l.stop()
            except Exception: pass
    _kb_listener = _ms_listener = None
    try: _win_stop()
    except Exception as e:
        try: _log("系统级热键释放异常（已忽略）：%r" % (e,))
        except Exception: pass
    _watchdog = None
    _listener = None
    try: _log("快捷键模块已释放（%s）：系统级热键已注销、钩子已停止" % reason)
    except Exception: pass


# ---------- 配置：加载 / 保存 / 恢复默认 ----------
def load(combo):                                      # 启动时从配置加载（无效回退默认）
    global _cur
    p = parse(combo or "")
    if p:
        with _lock: _cur = _key_str(p)
        _log("已从配置文件加载暂停快捷键：%s" % fmt(p))
    else:
        if combo: _log("配置中的快捷键 %r 无法识别，已回退默认 %s" % (combo, fmt(parse(DEFAULT))))
        with _lock: _cur = DEFAULT
    _win_wake()                                       # 已启动时立即按新组合重新注册
    return _cur


def set_combo(combo, save=True, check=True):          # 更新快捷键 → (ok, 提示, 冲突列表)；save=写 config.json
    global _cur
    p = parse(combo)
    if not p: return False, "无法识别的快捷键组合：%s" % combo, []
    warns = conflict_check(combo, _stop_combo) if check else []
    old_disp = _disp()
    with _lock: _cur = _key_str(p)
    _win_wake()                                       # 先注销旧 ID 再注册新 ID（由热键线程执行，避免重复注册）
    if save and _persist:
        try: _persist(_cur)
        except Exception as e: _log("快捷键持久化失败: %r" % e)
    _log("暂停快捷键已更新：%s → %s%s" % (old_disp, fmt(p), "（已保存到 config.json，重启自动加载）" if save else ""))
    return True, "暂停快捷键已更新为 %s" % fmt(p), warns


def reset_default(save=True):                         # 一键恢复默认 F9
    ok, msg, warns = set_combo(DEFAULT, save=save, check=False)
    if ok: _log("已恢复默认暂停快捷键：%s" % fmt(parse(DEFAULT)))
    return ok, msg, warns
