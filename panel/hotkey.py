# -*- coding: utf-8 -*-
"""快捷键管理模块 v1.0：全局快捷键（默认 F9）暂停/恢复光标控制。
组成：组合解析(parse/fmt) · 全局监听(pynput 低级钩子，后台/最小化均生效) · 状态切换(threading.Event，无延迟)
     · 冲突检测(内置黑名单 + Windows RegisterHotKey 实测) · 恢复默认 · 配置持久化(回调交给面板写 config.json)。
状态语义：resume_evt 已置位=「光标控制中」；已清除=「已暂停等待快捷键唤醒」。
日志：_hotkey.log（追加，超限自动截断；监听线程内全程 try/except，任何异常都不影响主程序）。"""
import ctypes, os, re, threading, time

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
DEBOUNCE = 0.25                                       # 触发防抖：同一按键在此时长内的重复触发被忽略（长按/连击不抖动）
PAUSE_LOG_SEC = 60                                    # 暂停待命期间的心跳日志间隔（区分"用户主动暂停"与"卡死"）
WATCH_INTERVAL = 5                                    # 监听守护巡检间隔（线程异常退出后自动重新拉起）
WATCH_BACKOFF = 60                                    # 连续拉起失败后的重试退避（防日志刷屏）

_u32 = ctypes.WinDLL("user32", use_last_error=True)   # 用于 RegisterHotKey 实测（use_last_error 取真错误码）
resume_evt = threading.Event(); resume_evt.set()      # set=光标控制中；clear=已暂停等待唤醒
_lock = threading.RLock()
_cur = DEFAULT                                        # 当前暂停快捷键（规范化小写串，如 f9 / ctrl+alt+f9）
_stop_combo = None                                    # 可选：面板急停键（与暂停键共用同一监听，避免多实例钩子）
_listener = None
_persist = _state_cb = _logfn = _stop_cb = None
_stats = {"toggles": 0, "ignored": 0, "restarts": 0}
_last_toggle = 0.0                                    # 上次生效触发时刻（防抖用）
_enabled = False                                      # 是否已启动监听（守护线程据此巡检）
_watchdog = None
_watch_fail = 0                                       # 连续拉起失败次数（退避用）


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
    vk = getattr(key, "vk", None)                     # 无名称键：按虚拟键码兜底（覆盖注入事件/通用修饰键，如工具的SendInput）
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
    if not m: return None
    mods, vk = m
    try:
        HKID = 0xB1D0
        if _u32.RegisterHotKey(None, HKID, mods, vk):
            _u32.UnregisterHotKey(None, HKID); return True
        return False if ctypes.get_last_error() == 1409 else None   # 1409=ERROR_HOTKEY_ALREADY_REGISTERED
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
        warns.append("系统实测：该组合已被系统或其他程序注册占用（保存后可能无响应）")
    return warns


# ---------- 状态：暂停 / 恢复 ----------
def paused(): return not resume_evt.is_set()          # True=已暂停等待唤醒（释放光标控制）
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
def info(): return {"combo": _cur, "disp": _disp(), "paused": paused(), **_stats}


def health():                                         # 运行健康快照（供面板/排查使用）
    t = _listener
    return {"listener_alive": bool(t and t.is_alive()), "enabled": _enabled,
            "paused": paused(), "watchdog_alive": bool(_watchdog and _watchdog.is_alive()), **_stats}


def force_resume(reason=""):                          # 强制恢复（兜底恢复通道：保证暂停状态一定可解除）
    try:
        if paused():
            resume_evt.set()
            _log("强制恢复光标控制%s" % ("（原因：%s）" % reason if reason else ""))
            if _state_cb:
                try: _state_cb(False)
                except Exception: pass
            return True
    except Exception as e:
        try: _log("强制恢复异常：%r" % (e,))
        except Exception: pass
    return False


def _toggle():                                        # 到达快捷键：双向切换 暂停 ⇄ 恢复（防抖 + 全兜底）
    global _last_toggle
    try:
        now = time.time()
        with _lock:
            if now - _last_toggle < DEBOUNCE:         # 防抖：长按连击/重复上报不产生连续抖动
                _stats["ignored"] += 1
                if _stats["ignored"] % 20 == 1:       # 限频记录，便于排查"按键抖动"
                    _log("忽略重复触发（防抖 %.2fs 内，累计 %d 次）" % (DEBOUNCE, _stats["ignored"]))
                return
            _last_toggle = now
            if paused():
                resume_evt.set(); msg = "已恢复运行（重新获取光标控制）"
            else:
                resume_evt.clear(); msg = "已暂停待命（释放光标控制，等待再次触发恢复）"
            _stats["toggles"] += 1
    except Exception as e:                             # 状态切换本身异常绝不外抛（否则会污染 Windows 钩子回调）
        try: _log("快捷键切换异常（已捕获）：%r" % (e,))
        except Exception: pass
        return
    try: _log("快捷键 %s 触发：%s" % (_disp(), msg))   # 日志/回调独立兜底：任一失败都不影响已生效的暂停状态
    except Exception: pass
    if _state_cb:
        try: _state_cb(paused())
        except Exception: pass


# ---------- 监听（pynput 低级钩子：窗口最小化/后台均生效） ----------
def _listen():
    global _listener
    try:                                              # 外层兜底：监听线程自身异常不再静默死亡（原实现线程异常后快捷键永久失效且无法恢复）
        from pynput import keyboard
        pressed, fired = set(), set()

        def combo_now():
            with _lock: return parse(_cur), (parse(_stop_combo) if _stop_combo else None)

        def on_press(key):
            try:
                c = canonical(key)                    # 规范化；不认识的键直接忽略
                if not c: return
                pressed.add(c)
                cur, stop = combo_now()
                if cur and cur <= pressed and "pause" not in fired:
                    fired.add("pause"); _toggle()
                if stop and stop <= pressed and "stop" not in fired:
                    fired.add("stop")
                    if _stop_cb:
                        try: _stop_cb()
                        except Exception as e: _log("急停回调异常: %r" % e)
            except Exception as e:
                _log("按键处理异常: %r" % e)

        def on_release(key):                          # 组合任一键松开→解除“已触发”锁，下一次按下可再触发
            try:
                c = canonical(key)
                if not c: return
                pressed.discard(c)
                cur, stop = combo_now()
                if not (cur and cur <= pressed): fired.discard("pause")
                if not (stop and stop <= pressed): fired.discard("stop")
            except Exception: pass

        _log("全局快捷键监听线程已启动（暂停=%s，急停=%s；后台/最小化均生效）" % (_disp(), str(_stop_combo or "-").upper()))
        with keyboard.Listener(on_press=on_press, on_release=on_release, daemon=True) as l:
            l.join()
    except Exception as e:
        _log("快捷键监听线程异常退出（需 pip 安装 pynput / 权限不足）：%r" % e)
    finally:
        _listener = None                              # 允许下次 start() 重新拉起监听（幂等标记复位）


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


def _watch():                                         # 监听守护：线程意外退出 → 自动重新拉起（保证 F9 永远可恢复暂停）
    global _watch_fail
    while True:
        try:
            time.sleep(WATCH_INTERVAL)
            if not _enabled: continue
            t = _listener
            if t is not None and t.is_alive():
                if _watch_fail:                       # 之前失败过、现已健康 → 复位计数并记一条恢复
                    _log("监听守护：快捷键监听已恢复正常")
                    _watch_fail = 0
                continue
            _watch_fail += 1
            if _watch_fail == 1 or _watch_fail % 12 == 1:      # 首次与每约1分钟记一条，防日志刷屏
                _log("监听守护：快捷键监听不在运行，正在自动重新拉起（第 %d 次）" % _watch_fail)
            _spawn()
            time.sleep(1.5)                           # 宽限期：确认线程是否真的存活（避免"起手即死"导致计数被误复位）
            t2 = _listener
            if t2 is not None and t2.is_alive():
                _log("监听守护：快捷键监听已重新拉起（累计重启 %d 次）" % (_stats["restarts"] + 1))
                _stats["restarts"] += 1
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
        ok = _spawn()
        with _lock:                                   # 监听守护：与监听线程成对启动（只启一个）
            if _watchdog is None or not _watchdog.is_alive():
                _watchdog = threading.Thread(target=_watch, daemon=True, name="hotkey-watchdog")
                _watchdog.start()
        return ok
    except Exception as e:                            # 启动整体兜底：快捷键模块异常绝不影响面板其它功能
        _log("快捷键模块启动异常（已捕获）：%r" % e)
        return False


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
    return _cur


def set_combo(combo, save=True, check=True):          # 更新快捷键 → (ok, 提示, 冲突列表)；save=写 config.json
    global _cur
    p = parse(combo)
    if not p: return False, "无法识别的快捷键组合：%s" % combo, []
    warns = conflict_check(combo, _stop_combo) if check else []
    old_disp = _disp()
    with _lock: _cur = _key_str(p)
    if save and _persist:
        try: _persist(_cur)
        except Exception as e: _log("快捷键持久化失败: %r" % e)
    _log("暂停快捷键已更新：%s → %s%s" % (old_disp, fmt(p), "（已保存到 config.json，重启自动加载）" if save else ""))
    return True, "暂停快捷键已更新为 %s" % fmt(p), warns


def reset_default(save=True):                         # 一键恢复默认 F9
    ok, msg, warns = set_combo(DEFAULT, save=save, check=False)
    if ok: _log("已恢复默认暂停快捷键：%s" % fmt(parse(DEFAULT)))
    return ok, msg, warns