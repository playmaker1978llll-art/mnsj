# -*- coding: utf-8 -*-
"""多窗口任务调度与优先级管理 v1.0（集成于总控面板，独立守护线程）：
- 每秒追踪全部沙盒窗口：任务进度(阶段序号+挂机时间进度)、当前执行阶段、光标占用状态；
- 优先级规则：默认"进度最慢的窗口"优先级最高；若某窗口长时间处于招募阶段并持续占用全局光标 → 动态降级；
  调整后重排全部窗口，确保"进度最慢的非光标占用窗口"获得最高执行优先级；
- 防抖动：候选排序需连续稳定 N 秒才生效（短暂波动不切换）；
- 执行权限落实：click_abs 等光标操作经 schedule 闸门按优先级放行（上限等待，绝不死锁）；
- 死锁保护：所有窗口均占用光标超时 → 强制释放并恢复调度；
- 日志：panel/_sched.log 记录每次调整的原因/窗口/前后优先级值。"""
import os, time, threading

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
LOGF = os.path.join(BASE, "_sched.log")
STABLE_SEC = 5           # 防抖动：候选排序连续稳定秒数
HOLD_LOW_SEC = 35        # 招募阶段 60 秒内累计光标占用超过该秒数 → 判定"长时间占用"并降级
ALL_HOLD_RELEASE = 5     # 所有窗口均占用光标持续超过该秒数 → 超时强制释放
OP_WAIT_MAX = 3.0        # 调度闸门单次等待上限（超时放行，保证无死锁）

_lock = threading.Lock()
_boxes = {}              # name -> {state_getter 提供的数据引用}
_order = []              # 当前已生效的优先级顺序（高→低）
_pending, _pend_cnt = None, 0
_getter = None           # 状态源（bind() 注入；此处显式初始化，避免 bind 之前被调用时 NameError）
_last_log = 0.0
_ops = {}                # name -> 最近一次光标操作时间戳列表（滚动60s）
_holding = {}            # name -> 最近一次 op_start 时间
_all_hold_since = 0.0
_cur_box = threading.local()
_steps_n = 14            # 流程总步数（用于进度换算）


def _log(msg):
    try:
        with open(LOGF, "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S") + " " + msg + "\n")
    except OSError:
        pass


def bind(get_states, steps_n=None):
    """注册状态源：get_states() → {box名: 状态dict}（面板 st 字典）"""
    global _getter
    _getter = get_states
    if steps_n: 
        global _steps_n; _steps_n = steps_n


def progress(st):                              # 任务进度：流程阶段序号（越大越靠后）；挂机中=已完成流程
    stage = st.get("stage") or "-"
    try:
        import flow
        names = [s["name"] for s in flow.load_flow()]
    except Exception:
        names = []
    if stage == "挂机中":
        return _steps_n + 0.5                  # 招募阶段（流程已跑完）
    return names.index(stage) if stage in names else 0


def cursor_sec_60(name):                       # 近60秒光标累计占用秒数
    now = time.time()
    lst = [t for t in _ops.get(name, []) if now - t < 60]
    _ops[name] = lst
    return len(lst) * 0.35                      # 每次点击约0.35s占用（实测）


def rank():                                    # 计算候选排序（高→低优先级）
    states = _getter() if _getter else {}
    rows = []
    for name, st in states.items():
        if not st.get("on") and st.get("state") in ("已停止",): continue
        p = progress(st)
        cs = cursor_sec_60(name)
        low = (st.get("stage") == "挂机中") and cs >= HOLD_LOW_SEC   # 招募阶段长时间占用光标 → 降级
        rows.append({"name": name, "prog": round(p, 2), "stage": st.get("stage"),
                     "hold": cs, "low": low, "score": p + (1000 if low else 0)})
    rows.sort(key=lambda r: r["score"])        # 分数低=进度慢=优先级高（降级者最后）
    return rows


def _eval():
    global _order, _pending, _pend_cnt, _all_hold_since
    rows = rank()
    names = [r["name"] for r in rows]
    if not names: return
    hold_names = [n for n in names if time.time() - _holding.get(n, 0) < 2.0]
    if hold_names and len(hold_names) == len(names):            # 全部窗口占用光标
        if not _all_hold_since: _all_hold_since = time.time()
        elif time.time() - _all_hold_since > ALL_HOLD_RELEASE:  # 超时强制释放，防死锁
            for n in hold_names: _holding[n] = 0
            _log("死锁保护：全部窗口(%d个)光标占用超时%.0fs → 强制释放并恢复调度" % (len(hold_names), ALL_HOLD_RELEASE))
            _all_hold_since = 0
    else:
        _all_hold_since = 0
    if names == _order: return
    if names == _pending: _pend_cnt += 1
    else: _pending, _pend_cnt = names, 1
    if _pend_cnt >= STABLE_SEC:                                 # 防抖动：稳定后才生效
        reason = []
        for r in rows:
            reason.append("%s 进度%.2f%s" % (r["name"], r["prog"], "(光标长占降级)" if r["low"] else ""))
        _log("优先级排序调整（原因=进度最慢优先/光标长占降级；已稳定%ds）：%s ｜ 旧序：%s" %
             (STABLE_SEC, " > ".join(reason), " > ".join(_order) or "无"))
        _order = list(names)
        for r in rows: r["rank"] = names.index(r["name"]) + 1


def _loop():
    while True:
        try:
            _eval()
        except Exception:
            pass
        time.sleep(1)


def start():
    threading.Thread(target=_loop, daemon=True, name="sched").start()
    _log("调度守护线程已启动（每秒追踪全部窗口；防抖%ds；全占用超时%ds）" % (STABLE_SEC, ALL_HOLD_RELEASE))


def set_box(name):                             # 沙盒线程标记当前窗口（供闸门识别）
    _cur_box.name = name


def op_start(pause_check=None):                # 光标操作前：按优先级让行（上限等待，绝不死锁）
    name = getattr(_cur_box, "name", None)
    if not name: return
    t0 = time.time()
    while time.time() - t0 < OP_WAIT_MAX:
        if pause_check and pause_check(): break
        with _lock:
            higher = [n for n in _order[:_order.index(name)] if n in _holding and time.time() - _holding.get(n, 0) < OP_WAIT_MAX] if name in _order else []
        if not higher: break
        time.sleep(0.05)
    _holding[name] = time.time()
    _ops.setdefault(name, []).append(time.time())


def op_end():
    name = getattr(_cur_box, "name", None)
    if name: _holding[name] = time.time()      # 视为占用至下次评估（2s 内仍计占用，招募每秒点击即持续占用）


def current_order():
    return list(_order)