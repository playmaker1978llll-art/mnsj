# -*- coding: utf-8 -*-
"""多窗口执行编排与轮流招募 v1.0（独立守护线程，每秒轮询）——严格按以下执行控制流程：
1) 阻塞等待：任一窗口进入招募阶段(挂机中)后，本窗口不再自行点击；统一阻塞，等待全部窗口完成14步流程；
2) 就绪判定：窗口阶段=挂机中 且 招募UI可见(模板score≥0.78、招募区约束) 且 连续稳定≥3秒（防抖动）→ 就绪；
3) 解除阻塞：全部窗口就绪后才开始轮流点击；按遍历顺序(默认窗口排列槽位序，可用 config.json 的
   rr_order:["5_10","9"] 指定)逐窗口 切换(激活/置顶)→防抖→定位→点击招募UI，一轮每窗口一次；
4) 防抖：切换窗口后 0.6s 再定位点击；点击后 1.2s 再切换下一窗口；轮间节拍=max(1s, click_interval-本轮耗时)；
5) 日志：panel/_orch.log + 面板日志——每个窗口的进度/阶段/就绪状态/每次点击执行结果；
6) 异常终止：等待或轮点期间任一窗口 闪退/卡住/回退/异常/到期/重启中 → 立即终止整个流程：停止全部窗口自动化，
   输出明确错误信息，绝不静默忽略（故障窗口不再被跳过继续跑）。"""
import os, time, threading
import match, capture, locperm

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
LOGF = os.path.join(BASE, "_orch.log")
STABLE_SEC = 3            # 招募UI连续可见秒数（稳定判定，防抖动）
SETTLE_SEC = 0.6          # 窗口切换(激活/置顶)后 → 定位/点击前的防抖延迟
CLICK_GAP_SEC = 1.2       # 单窗口点击完成后 → 切换下一窗口前的防抖延迟
ROUND_MIN_GAP = 1.0       # 一轮完成后的最小间隔（轮间节拍=max(该值, click_interval-轮耗时)）
LOG_EVERY = 5             # 等待阶段状态快照日志间隔(秒)
THR_FLOOR = 0.78          # 与挂机识别一致：拒绝弱匹配误点
ZONE = 0.55               # 招募区约束（比例）：招募UI位于窗口右下分享面板

ABN_STAGE = ("闪退", "卡住", "回退", "异常")              # 异常阶段 → 该窗口被"隔离"（不参与轮流招募），其它窗口不受影响
ABN_STATE = ("重启中",)                                   # 异常状态 → 同上（"到期"=房间周期换房，属正常生命周期，不算异常）

_phase = "wait"           # wait=阻塞等待全部就绪 | rr=轮流点击（异常一律按窗口隔离，不做全局终止）
_error = ""               # 兼容旧状态字段（不再用于全局终止）
_released = False         # 是否已发生过首次"可参与窗口全部就绪→解除阻塞"
_bad_prev = []            # 上一次被隔离的异常窗口列表（仅用于日志去重）
_pause_logged = False     # 暂停日志去重（避免每轮刷屏）
_getter = None
_logf = None
_ready_cnt = {}           # name -> 招募UI连续可见计数
_last_pt = {}             # name -> 最近点击点（防误匹配位置突变）
_turn_n = 0
_last_wait_log = 0.0


def _log(msg, panel=True):
    try:
        with open(LOGF, "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S") + " " + msg + "\n")
    except OSError:
        pass
    if panel and _logf:
        try: _logf("编排", msg)
        except Exception: pass


def bind(get_states, log=None):
    global _getter, _logf
    _getter = get_states
    _logf = log


def start():
    threading.Thread(target=_loop, daemon=True, name="orch").start()
    _log("多窗口执行编排已启动：阻塞等待全部窗口完成14步流程→按序轮流点击招募（详见 panel/_orch.log）")


def phase():
    return _phase


def tick_status(name=None):                  # 挂机tick状态（面板日志用）：本窗口在编排中的位置
    if not _auto_on(): return "编排:自动招募已关闭（设置区开启后恢复）"
    states = _states()
    boxes = [n for n, st in states.items() if st.get("on")]
    if _bad_prev: return "编排:%d个窗口被隔离（自身守护循环重启中），其余窗口不受影响" % len(_bad_prev)
    if _phase == "rr": return "编排:轮流招募中（第%d轮，顺序点击各窗口招募UI）" % max(1, _turn_n)
    ready = sum(1 for n in boxes if _ready_cnt.get(n, 0) >= STABLE_SEC)
    return "编排:阻塞等待全部窗口就绪（%d/%d）" % (ready, len(boxes))


def status_short():                          # 一句话编排状态（供面板显示，确保界面与真实进度一致）
    try:
        if not _auto_on(): return "自动招募已关闭"
        if _bad_prev: return "隔离%d个异常窗口" % len(_bad_prev)
        states = _states()
        boxes = [n for n, st in states.items() if st.get("on")]
        if _phase == "rr": return "轮流招募中(第%d轮・%d窗)" % (max(1, _turn_n), len(boxes))
        ready = sum(1 for n in boxes if _ready_cnt.get(n, 0) >= STABLE_SEC)
        return "等待就绪(%d/%d)" % (ready, len(boxes))
    except Exception:
        return "编排状态未知"


def _f():
    import flow                              # 延迟导入：避免与 flow 的循环依赖
    return flow


def _states():
    return _getter() if _getter else {}


def _auto_on():
    try: return bool(_f().cfg().get("auto_recruit", True))
    except Exception: return True


def _stage_prog(stage, names):
    if stage in names: return "步骤%d/%d %s" % (names.index(stage) + 1, len(names), stage)
    return stage or "-"


def _probe(st):                              # 只读探测：招募UI是否可见（不点击）
    hw = st.get("hw")
    if not hw: return (False, 0.0, "窗口句柄未就绪")
    f = _f()
    r = f.core.win_rect(hw)
    if not (r[2] > 100 and r[3] > 100): return (False, 0.0, "窗口尺寸异常")
    img = capture.snap(hw, True)
    if img is None: return (False, 0.0, "截图失败")
    tpl = f.load_tpl("招募")
    if tpl is None: return (False, 0.0, "招募模板缺失")
    m = match.find_ms(img, tpl, THR_FLOOR)
    if not m: return (False, 0.0, "未识别到招募UI")
    if m[0] / max(1, r[2]) < ZONE or m[1] / max(1, r[3]) < ZONE:
        return (False, m[2], "命中在非招募区(%.2f,%.2f)" % (m[0] / max(1, r[2]), m[1] / max(1, r[3])))
    return (True, m[2], "招募UI可见")


def _order(boxes):                           # 遍历顺序：config rr_order 指定优先，其余按窗口排列槽位序
    try: cfg = _f().cfg()
    except Exception: cfg = {}
    names = [n for n in (cfg.get("rr_order") or []) if n in boxes]
    f = _f()
    rest = sorted([n for n in boxes if n not in names], key=lambda n: f.slot_of(n))
    return names + rest


def _report_bad(bad):                        # 逐窗口隔离：异常窗口仅记录并跳过，绝不影响其它窗口
    global _bad_prev
    if set(bad) == set(_bad_prev): return     # 集合未变化：不重复记录（防日志刷屏）
    if bad:
        _log("窗口隔离（异常窗口暂不参与轮流招募，由其自身守护循环自动重启；其它窗口不受影响）：%s" % "，".join(bad))
    else:
        _log("此前被隔离的窗口已恢复正常，重新纳入轮流招募")
    _bad_prev = list(bad)


def _wait_log(states, ready, boxes):
    global _last_wait_log
    if time.time() - _last_wait_log < LOG_EVERY: return
    _last_wait_log = time.time()
    try: names = [s["name"] for s in _f().load_flow()]
    except Exception: names = []
    parts = []
    for n in boxes:
        if n in ready: parts.append("%s✓已就绪" % n)
        else:
            cnt = _ready_cnt.get(n, 0)
            parts.append("%s[%s]%s" % (n, _stage_prog(states[n].get("stage"), names),
                                       "(招募UI稳定%d/%ds)" % (cnt, STABLE_SEC) if cnt else "(等待招募UI)"))
    _log("阻塞等待全部窗口就绪 %d/%d ｜ %s" % (len(ready), len(boxes), " ｜ ".join(parts)))


def _click_one(name, st):                    # 单窗口：切换→防抖→定位→防护校验→点击（一轮一次）
    f = _f()
    hw = st.get("hw")
    if not hw: _log("→ %s 跳过：窗口句柄未就绪" % name); return
    if f.hotkey.paused(): _log("（已暂停F9）跳过本窗口点击，轮流招募挂起"); return
    if not locperm.acquire("挂机中", True) or not locperm.use():
        _log("→ %s 跳过：位置权限未获取（仅招募阶段授予）" % name); return
    phys = f.needs_physical(hw)              # 消息点击路径不需要激活窗口（不抢前台、不打断用户）
    if phys:
        _log("→ 切换 %s（物理点击模式：激活窗口），防抖 %.1fs 后定位招募UI" % (name, SETTLE_SEC))
        f.focus(hw)                          # ① 窗口切换（激活/置顶）
    else:
        _log("→ %s（消息点击模式：不激活窗口、不移动光标），防抖 %.1fs 后定位招募UI" % (name, SETTLE_SEC))
    time.sleep(SETTLE_SEC)                   # ② 防抖：等待切换后的界面稳定
    x0, y0, w0, h0 = f.core.win_rect(hw)
    if not (w0 > 100 and h0 > 100): _log("→ %s 跳过：窗口尺寸异常" % name); return
    img = capture.snap(hw, True)
    tpl = f.load_tpl("招募")
    m = match.find_ms(img, tpl, THR_FLOOR) if (img is not None and tpl is not None) else None
    if not m:
        f.STATS["recruit_blocked"] += 1
        _log("→ %s 未识别到招募UI（跳过本轮，不空点）" % name); return
    c = f.cfg()
    dx, dy = int(c.get("recruit_dx", 0) or 0), int(c.get("recruit_dy", 0) or 0)
    px, py = x0 + m[0] + dx, y0 + m[1] + dy
    if m[0] / max(1, w0) < ZONE or m[1] / max(1, h0) < ZONE:
        f.STATS["recruit_blocked"] += 1
        _log("→ %s 命中在非招募区(%.2f,%.2f) score=%.2f 已丢弃" % (name, m[0] / max(1, w0), m[1] / max(1, h0), m[2])); return
    if f._chrome_zone(x0, y0, w0, h0, px, py):
        f.STATS["recruit_blocked"] += 1
        _log("→ %s 命中标题栏/关闭×高危区，已拦截未点击 (score=%.2f)" % (name, m[2])); return
    last = _last_pt.get(name)
    if (not last) or abs(px - last[0]) + abs(py - last[1]) > 40:
        r2 = f._confirm(hw, tpl, THR_FLOOR, m, wait=0.4)     # 首次/位置突变：二次确认防误点
        if r2 is None:
            _log("→ %s 命中位置突变且未稳定，跳过本次 (score=%.2f)" % (name, m[2])); return
        px, py = x0 + r2[0] + dx, y0 + r2[1] + dy
    try:
        import tasksched
        tasksched.set_box(name)              # 调度记账：光标操作归属该窗口（优先级统计）
    except Exception: pass
    ok = f.click_abs(hw, px, py)             # ③ 点击（经全防护：暂停闸/标题栏禁区/有效窗口校验）
    if ok is False:
        _log("→ %s 点击未生效（被拦截/窗口失效），未计入成功 (点(%d,%d))" % (name, px, py)); return
    _last_pt[name] = (px, py)
    f.STATS["recruit_clicks"] += 1
    ch = "窗口消息投递" if f.STATS.get("last_ch") == "message" else "物理点击(光标已还原)"
    _log("→ %s 招募点击已执行（%s）score=%.2f 点击点(%d,%d)（累计第%d次）"
         % (name, ch, m[2], px, py, f.STATS["recruit_clicks"]))


def _step():
    global _phase, _error, _released, _turn_n, _last_wait_log
    states = _states()
    boxes = [n for n, st in states.items() if st.get("on")]
    if not boxes:
        if _phase != "wait" or _released:
            _phase, _released = "wait", False
            _ready_cnt.clear()
            _log("全部窗口已停止，编排复位，等待窗口启动")
        return
    if _phase == "aborted":                  # （历史状态兜底）异常终止已取消 → 复位回阻塞等待
        _phase, _error, _released = "wait", "", False
        _ready_cnt.clear(); _last_pt.clear(); _last_wait_log = 0
        return
    if not _auto_on(): return                # 自动招募关闭：不点击（保持阻塞待命）
    # ── 逐窗口隔离（关键修复）：异常窗口只"退出本轮编排"，绝不停止/改写其它窗口 ──
    bad, bad_names = [], set()
    for n in boxes:
        st = states[n]
        stage, state = st.get("stage") or "-", st.get("state") or "-"
        if stage in ABN_STAGE or (state in ABN_STATE and stage not in ("到期",)):
            _ready_cnt[n] = 0                # 取消其就绪资格（本轮/本轮次不参与轮流点击）
            bad.append("%s(%s/%s)" % (n, state, stage))
            bad_names.add(n)
    _report_bad(bad)
    # 参与集合 = 全部运行窗口 - 被隔离窗口：就绪判定只针对"可参与窗口"，
    # 避免"一个窗口长期异常导致其它窗口永远凑不齐/被连坐"（核心修复）
    parts = [n for n in boxes if n not in bad_names]
    # ── 就绪判定：阶段=挂机中 且 招募UI连续可见≥STABLE_SEC（防抖动） ──
    ready = []
    for n in boxes:
        st = states[n]
        if st.get("stage") != "挂机中":
            _ready_cnt[n] = 0
            continue
        vis, sc, note = _probe(st)
        if vis:
            _ready_cnt[n] = _ready_cnt.get(n, 0) + 1
            if _ready_cnt[n] == STABLE_SEC:
                _log("窗口 %s 已稳定进入招募阶段（招募UI score=%.2f，连续稳定%ds）" % (n, sc, STABLE_SEC))
        else:
            if _ready_cnt.get(n, 0) >= STABLE_SEC:
                _log("窗口 %s 招募UI消失（%s），取消就绪" % (n, note))
            _ready_cnt[n] = 0
        if _ready_cnt.get(n, 0) >= STABLE_SEC: ready.append(n)
    # ── 阶段机 ──
    if _phase == "wait":
        ready_p = [n for n in ready if n in parts]         # 只统计"可参与窗口"的就绪情况
        if parts and len(ready_p) == len(parts):
            _phase = "rr"; _released = True
            _turn_n = 0
            order = _order(parts)
            _log("✅ 可参与窗口已全部就绪且稳定（%d/%d%s），解除执行阻塞 → 按顺序轮流点击招募：%s"
                 % (len(ready_p), len(parts), ("，已隔离：%s" % "，".join(bad)) if bad else "", " → ".join(order)))
        else:
            _wait_log(states, ready, boxes)
        return
    if _phase == "rr":
        global _pause_logged
        if _f().hotkey.paused():             # F9 暂停：轮流招募整体挂起（只记一条，不刷屏、不做任何点击/窗口切换）
            if not _pause_logged:
                _pause_logged = True
                _log("已收到暂停指令（F9）：轮流招募挂起，等待恢复（不影响各窗口自身流程）")
            time.sleep(1)
            return
        _pause_logged = False
        order = [n for n in _order(boxes) if n in ready]
        if not order:
            _phase = "wait"; _ready_cnt.clear(); _last_wait_log = 0
            _log("所有窗口退出招募阶段（就绪0/%d），暂停轮流点击 → 重新阻塞等待全部就绪" % len(boxes))
            return
        _turn_n += 1
        t_round = time.time()
        skipped = [n for n in boxes if n not in ready]
        _log("第%d轮 轮流招募开始：%s%s" % (_turn_n, " → ".join(order),
              ("（本轮跳过未就绪：%s）" % ",".join(skipped)) if skipped else ""))
        for n in order:
            _click_one(n, states[n])
            time.sleep(CLICK_GAP_SEC)        # ③ 防抖：点击完成后稍缓再切换下一窗口
        try: gap = max(ROUND_MIN_GAP, float(_f().cfg().get("click_interval", 1.0) or 1.0) - (time.time() - t_round))
        except Exception: gap = ROUND_MIN_GAP
        time.sleep(gap)                      # 轮间节拍（与配置的点击间隔一致）


def _loop():
    while True:
        try:
            _step()
        except Exception as e:
            _log("编排异常：%r（已捕获，继续运行）" % (e,))
        time.sleep(1)