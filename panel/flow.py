# -*- coding: utf-8 -*-
"""流程引擎 v0.3：启动后按 flow.json 步骤自动识别点击(关广告/建房间/挂机)，闪退任意阶段自动重启。
步骤可自由改写：panel\flow.json（模板名对应 templates/ 下采集的图）
点击输入层（v0.3 重做，解决"自动化抢光标"）：
  1) 默认(config.input_mode=auto)先向目标窗口 PostMessage 投递鼠标消息：不移动物理光标、不抢前台、不切焦点；
  2) 步骤校验发现"点了没推进" → 该窗口升级为物理点击（core.click_physical：保存光标→点击→立即还原），
     累计两个窗口升级后整机降级为物理点击（避免每步都先白点一次）；config.input_mode 可强制 message/physical；
  3) 拖拽/改窗口尺寸这类必须模拟输入的场景同样保存并还原光标，且把移动拆成固定少量步进（降低移动频率）；
  4) 所有物理输入前调用 hotkey.note_self_input()，让"用户操作自动暂停"不会把程序自己的动作当成用户接管。
点击未触发下一步时：自动将输入光标向下微调一小段(≤30px)并持续重试，直到成功识别并进入下一步流程为止；
该微调仅在本步骤的失败重试中生效（不干扰正常跳转，步骤结束即失效，不影响后续步骤的正常光标定位）"""
import os, json, time, threading, cv2
import core, match, capture, popupguard, hotkey, locperm, tasksched, orch
import adguard

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))   # 打包后=exe目录
CFG = os.path.join(BASE, "config.json")
FLOW_F = os.path.join(BASE, "flow.json")
TPL = lambda n: os.path.join(capture.TPL_DIR, n + ".png")
FLOW = [                                              # 默认流程（首次自动生成 flow.json 供修改）
    {"name": "进入游戏", "tpl": "进入游戏", "act": "click", "timeout": 120},
    {"name": "关闭广告", "tpl": "广告关闭X", "act": "close_loop", "timeout": 90},
    {"name": "联机大厅", "tpl": "联机大厅", "act": "click", "timeout": 60},
    {"name": "联机房间", "tpl": "联机房间", "act": "click", "timeout": 60},
    {"name": "创建按钮", "tpl": "创建按钮", "act": "click", "timeout": 60},
    {"name": "创建沙盒房间", "tpl": "创建沙盒房间", "act": "click", "timeout": 60},
    {"name": "地图点击(纯坐标)", "act": "click_xy", "xy": [0.5, 0.45], "timeout": 20},
    {"name": "选择地图", "tpl": "地图选择", "act": "click", "timeout": 60},
    {"name": "人数滑块拉满", "act": "drag", "frm": [0.3, 0.75], "to": [0.97, 0.75], "timeout": 20},
    {"name": "标签入口", "tpl": "标签入口", "act": "click", "timeout": 30},
    {"name": "添加标签", "tpl": "添加标签", "act": "click", "timeout": 30},
    {"name": "多人生成", "tpl": "多人生成", "act": "click", "timeout": 30},
    {"name": "快建房", "tpl": "快建房", "act": "click", "timeout": 30},
    {"name": "标签确定", "tpl": "标签确定", "act": "click", "timeout": 30},
    {"name": "房间创建", "tpl": "房间创建", "act": "click", "timeout": 60},
]


def cfg():
    return {"match_confidence": 0.5, "click_interval": 1.0, "room_hours": 2.0, "tile_shift_cm": 1.0,
            **({} if not os.path.exists(CFG) else json.load(open(CFG, encoding="utf-8")))}


def load_flow():                                     # 流程：flow.json 优先，缺文件自动生成
    if not os.path.exists(FLOW_F): json.dump(FLOW, open(FLOW_F, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    try: return json.load(open(FLOW_F, encoding="utf-8"))
    except Exception: return FLOW


def load_tpl(n):                                     # 模板图；缺失返回 None（步骤跳过）
    p = TPL(n)
    return match.imread(p) if os.path.exists(p) else None


# ---------- 排列最高优先级：窗口一出现立即缩放+按出现顺序排列（右下角起/右到左/下到上） ----------
SLOTS = {}                                           # 槽位登记：窗口首次出现顺序 → 排列位置（闪退重启保持原槽位，顺序稳定）
HWNDS = {}                                           # 运行中窗口登记：box → hwnd（排列时零子进程开销）
_SLOT_LK = threading.Lock()
_HW_LK = threading.Lock()
_ARRANGE_LK = threading.Lock()


def slot_of(box):
    with _SLOT_LK:
        if box not in SLOTS: SLOTS[box] = len(SLOTS)
        return SLOTS[box]


def reg_hw(box, hw):
    with _HW_LK: HWNDS[box] = hw


def arrange(cget, log=None):                         # 全部运行窗口按槽位对齐尺寸+位置；失效句柄自动清理
    with _ARRANGE_LK:
        c = cget()
        w, h = int(c.get("afk_w") or 810), int(c.get("afk_h") or 380)
        ig = set(c.get("ignore_boxes") or [])
        with _HW_LK: reg = dict(HWNDS)
        items = []
        for b2, hw in reg.items():
            if b2 in ig or not hw: continue
            r = core.win_rect(hw)
            if not (r[2] > 100 and r[3] > 100):      # 窗口已失效：登出登记表，防止残留句柄被误排
                with _HW_LK: HWNDS.pop(b2, None)
                continue
            items.append((slot_of(b2), hw))
        items.sort()
        core.SHIFT_CM = float(c.get("tile_shift_cm") or 1.0)     # 排列整体上移量（默认1厘米）
        core.tile([h2 for _, h2 in items], w, h)
        if log:
            log("排列", "已按槽位对齐 %d 个窗口（%dx%d，右下角起/右到左/下到上）：%s"
                % (len(items), w, h, " ".join("#%d@%s" % (s + 1, core.win_rect(h2)[:2]) for s, h2 in items)))
        return [h2 for _, h2 in items]


def thr_eff(thr, w0):                                # 小窗渲染模糊自适应阈值：810×380 下模板约按0.35~0.45匹配（实测≈0.75）
    return min(thr, 0.62) if 0 < w0 < 1100 else thr


def focus(hw):                                       # 激活游戏窗口：纯 API 优先；被前台锁拒绝时才模拟一次点击并立刻还原光标
    if core.force_foreground(hw): return True
    x, y, w, _ = core.win_rect(hw)
    if not (w > 100): return False
    hotkey.note_self_input()                          # 声明这条物理点击属于程序自身（不触发"用户接管暂停"）
    try: return core.click_physical(x + w // 2, y + 10)
    finally: hotkey.note_self_input()


def _chrome_zone(x0, y0, w0, h0, px, py):            # 窗口标题栏/右上角关闭(×)高危区判定：命中与点击一律拦截（光标异常防护核心）
    rx, ry = px - x0, py - y0
    if ry < 30: return True                          # 整个标题栏条带（含系统按钮排）
    if rx > w0 - 55 and ry < 55: return True         # 右上角 × 热区
    return False


def _confirm(hw, tpl, thr, r, tol=10, wait=0.7):     # 二次确认：连续两帧同位置命中才算稳定（过渡动画/闪烁帧绝不点击）
    time.sleep(wait)
    x0, y0, w0, _ = core.win_rect(hw)
    img = capture.snap(hw, True)
    r2 = match.find_ms(img, tpl, thr_eff(thr, w0)) if img is not None else None
    return r2 if (r2 and abs(r2[0] - r[0]) <= tol and abs(r2[1] - r[1]) <= tol) else None


def _pause_wait(hw, log=None, bstate=None):          # 暂停待命等待（F9）：保持"暂停即停手"语义
    """关键修复：F9 暂停**绝不**导致沙盒被重启/判失败。
    · 仅当该沙盒被用户停止（bstate["on"] 为 False）时才退出等待，交由上层正常收尾；
    · 窗口句柄瞬时无效（游戏重启/动画帧）**不再**判失败（原实现会 fail → step_fail → 杀沙盒重启，
      表现为"一按 F9 所有沙盒都变成卡住"）；
    · 期间每 60 秒输出一次心跳，便于区分"用户主动暂停"与"程序卡死"。"""
    if not hotkey.paused(): return True
    t0 = last = time.time()
    while hotkey.paused():
        if bstate is not None and not bstate.get("on"):
            if log: log("暂停待命期间该沙盒已被停止，退出等待（不视为失败）")
            return False
        time.sleep(0.5)
        now = time.time()
        if now - last >= 60:
            last = now
            if log: log("仍处于暂停待命（已 %.0f 秒）：按快捷键可恢复；程序未卡死" % (now - t0))
    return True


# ---------- 输入层：消息点击优先 / 物理点击兜底（物理操作一律保存并还原光标） ----------
_INPUT_LK = threading.Lock()
_PHYS_HW = set()                                     # 需要改用物理点击的窗口句柄（消息点击未被游戏响应）
_PHYS_ALL = False                                    # 全局降级：整机游戏都不响应窗口消息
_ESC_N = 0                                           # 升级次数（两次即全局降级，避免每步都先白点一次）
_MODE_CACHE = {"t": 0.0, "v": "auto"}                # input_mode 缓存：挂机每秒点击，不重复读配置文件


def _input_mode():                                   # config.input_mode：auto(默认)/message/physical（2秒缓存）
    now = time.time()
    if now - _MODE_CACHE["t"] < 2.0: return _MODE_CACHE["v"]
    try: v = str(cfg().get("input_mode") or "auto").lower()
    except Exception: v = "auto"
    _MODE_CACHE.update(t=now, v=v)
    return v


def _phys_needed(hw):                                # 该窗口是否必须走物理点击
    with _INPUT_LK: return _PHYS_ALL or hw in _PHYS_HW


def escalate(hw, why=""):                            # 消息点击未能推进流程 → 升级为物理点击；返回 ""/"window"/"global"
    global _PHYS_ALL, _ESC_N
    with _INPUT_LK:
        if _PHYS_ALL or hw in _PHYS_HW: return ""
        _PHYS_HW.add(hw); _ESC_N += 1
        _PHYS_ALL = _ESC_N >= 2
        level = "global" if _PHYS_ALL else "window"
    STATS["escalated"] += 1
    STATS["escalate_why"].append({"why": why, "level": level})
    return level


def input_state():                                   # 输入层状态快照（面板/报告用）
    with _INPUT_LK:
        return {"mode": _input_mode(), "physical_all": _PHYS_ALL,
                "physical_windows": len(_PHYS_HW), "escalations": _ESC_N}


def _escalate_log(hw, L, name):                      # 升级为物理点击 + 明确日志（只在新升级时输出一条）
    lv = escalate(hw, name)
    if lv == "global":
        L("%s: 窗口消息点击连续未推进流程 → 已全局切换为物理点击（每次点击后自动还原光标）" % name)
    elif lv == "window":
        L("%s: 窗口消息点击未推进流程 → 本窗口改用物理点击（每次点击后自动还原光标）" % name)
    return lv


needs_physical = _phys_needed                        # 对外别名：调用方据此判断"是否必须激活窗口（会抢前台）"


def click_abs(hw, x, y, top=True):
    """点击（含全部防护）。消息优先 → 物理兜底；返回 True=已执行，False=被拦截/窗口失效/暂停（调用方不得计成功）。
    · 消息路径：PostMessage 投递鼠标消息，物理光标零移动、不抢前台、不切焦点（自动化可后台进行）；
    · 物理路径：core.click_physical 保存原光标位置 → 一次跳转点击 → 立即还原（尽量不打扰用户）。"""
    if hotkey.paused(): return False                 # 快捷键暂停待命：不点击/不抢焦点/不置顶，释放光标控制
    r = core.win_rect(hw)
    if not (r[2] > 100 and r[3] > 100): return False # 窗口失效不点
    if _chrome_zone(r[0], r[1], r[2], r[3], x, y): return False   # 标题栏/关闭×绝对禁区：任何调用路径都不点
    tasksched.op_start(pause_check=hotkey.paused)    # 调度闸门：按优先级让行（上限等待，绝不死锁）
    mode = _input_mode()
    try:
        if top: core._u.SetWindowPos(hw, -1, 0, 0, 0, 0, 0x0013)  # HWND_TOPMOST|NOSIZE|NOMOVE|NOACTIVATE
        try:
            if mode != "physical" and not _phys_needed(hw):
                if core.post_click(hw, x, y):
                    STATS["msg_click"] += 1; STATS["last_ch"] = "message"
                    return True                      # 消息点击已投递：不动物理光标
                STATS["msg_fail"] += 1
                escalate(hw, "鼠标消息投递失败")
            hotkey.note_self_input()                 # 物理输入宽限：程序自身动作不判为用户接管
            try:
                focus(hw); time.sleep(0.05)
                ok = core.click_physical(x, y)
                if ok: STATS["phys_click"] += 1; STATS["last_ch"] = "physical"
                time.sleep(0.05)
                return ok
            finally:
                hotkey.note_self_input()             # 覆盖"还原光标"这次移动，避免误触接管暂停
        finally:
            if top: core._u.SetWindowPos(hw, -2, 0, 0, 0, 0, 0x0013)  # HWND_NOTOPMOST 恢复
    finally:
        tasksched.op_end()


def click_rel(hw, rx, ry, ny=0):                     # 比例坐标点击；ny=光标向下微调像素（仅"点击未触发下一步"重试时使用，默认0=常规定位）
    if hotkey.paused(): return
    x0, y0, w, h = core.win_rect(hw)
    click_abs(hw, x0 + w * rx, y0 + h * ry + ny)


def drag_rel(hw, r1, r2):                            # 比例坐标拖动（人数滑块拉到最右）；拖前临时置顶，结束后光标还原
    if hotkey.paused(): return
    x0, y0, w, h = core.win_rect(hw)
    p1 = (x0 + w * r1[0], y0 + h * r1[1]); p2 = (x0 + w * r2[0], y0 + h * r2[1])
    hotkey.note_self_input(2.5)                      # 拖动是持续输入：宽限时间按拖动时长放宽
    try:
        core._u.SetWindowPos(hw, -1, 0, 0, 0, 0, 0x0013)
        focus(hw)
        core.drag_physical(p1, p2)                   # 固定少量步进 + 结束后还原光标
    finally:
        core._u.SetWindowPos(hw, -2, 0, 0, 0, 0, 0x0013)
        hotkey.note_self_input()


STATS = {"steps": {}, "tpl_hit": 0, "blind": 0, "fallback": 0, "popups": 0, "dev": [],
         "recruit_ticks": 0, "recruit_clicks": 0, "paused_ticks": 0, "recruit_blocked": 0, "nudge": 0,
         "msg_click": 0, "phys_click": 0, "msg_fail": 0, "escalated": 0, "escalate_why": [], "last_ch": ""}   # 输入层统计（报告用）
NOX_STAGES = {"创建沙盒房间", "地图点击(纯坐标)", "选择地图", "人数滑块拉满", "标签入口",
              "多人生成", "快建房", "标签确定", "房间创建"}   # 创建房间阶段：该阶段内停用×关闭按钮检测（退出后自动恢复）
NUDGE_STEP_PX = 6                                    # 点击未触发下一步：每次将输入光标向下微调的距离(px)
NUDGE_MAX_PX = 30                                    # 向下微调累计上限：控制在合理视觉范围内，避免过度偏移
STEP_GAP = 1.0                                       # 每条指令（步骤）之间的固定间隔：1 秒（避免连续操作过快导致界面响应异常）


def exec_step(hw, step, thr, timeout=60, log=None, bstate=None):  # 单步骤；返回 ok|skip|fail|stopped（模板优先定位点击，超时可xy兜底，并记录校准偏差）
    def L(m):
        if log: log(m)
    if not _pause_wait(hw, L, bstate): return "stopped"   # 暂停待命：等快捷键恢复；仅"沙盒被用户停止"时才以 stopped 正常收尾（绝不判失败/重启）
    tpl = load_tpl(step["tpl"]) if "tpl" in step else None
    act, timeout = step.get("act", "click"), step.get("timeout", timeout)
    _ovr = (cfg().get("coord_overrides") or {}).get(step.get("name", ""))   # 坐标配置模块：步骤级坐标覆盖（点击/拖动自动适配捕获点）
    if _ovr:
        step = dict(step)
        for _k in ("xy", "frm", "to"):
            if _k in _ovr: step[_k] = _ovr[_k]
    if act == "ad_clear":                            # 启动阶段广告智能处理：仅右上带检测广告关闭×(排除系统大退×)；无广告快速通过
        blank, bad_win = 0, 0                        # bad_win=窗口瞬时无效计数（广告切换/缩放动画帧容忍，避免误判 step_fail 触发杀沙盒重启）
        for _ in range(timeout):
            try:                                     # 单帧全兜底：广告链路任何异常都不得上抛（上抛会被判"守护异常"→杀沙盒→游戏直接退出）
                if hotkey.paused() and not _pause_wait(hw, L, bstate): return "stopped"   # 暂停待命（仅在沙盒被停止时正常收尾）
                x0, y0, w0, h0 = core.win_rect(hw)
                if not (w0 > 100 and h0 > 100):      # 窗口瞬时无效：容忍连续若干帧，超限才判失败（原实现一帧无效即 fail→重启）
                    bad_win += 1
                    if bad_win >= 10:
                        L("关闭广告: 连续%d帧窗口无效，判定该步骤失败" % bad_win); return "fail"
                    time.sleep(1); continue
                bad_win = 0
                img = capture.snap(hw, True)
                okad, pt, sc = adguard.detect(img)
                if okad and pt:
                    ok2, pt2, sc2 = adguard.confirm(capture.snap(hw, True), pt)   # 二次帧确认：过渡动画帧不点
                    if ok2:
                        hit = click_abs(hw, x0 + pt2[0], y0 + pt2[1])   # click_abs 兜底：系统标题栏/大退×仍被绝对拦截
                        if hit is False:                              # 被防护拦截/窗口失效：绝不虚报"已点击成功"
                            L("关闭广告: 广告×点击被防护拦截(未执行) score=%.2f 点(%d,%d)，继续观察" % (sc2, x0 + pt2[0], y0 + pt2[1]))
                            time.sleep(1); continue
                        L("关闭广告: 检测到游戏内广告关闭× score=%.2f 已点击(%d,%d)" % (sc2, x0 + pt2[0], y0 + pt2[1]))
                        time.sleep(1.2)
                        _a = core.win_rect(hw)                       # 点击后存活校验：窗口消失=疑似误点到关闭按钮，明确告警（便于定位模板/阈值问题）
                        if not (_a[2] > 100 and _a[3] > 100):
                            L("关闭广告: ⚠ 点击后游戏窗口已消失，疑似误点到窗口关闭按钮，请检查「广告关闭X」模板与阈值")
                        return "ok"
                    L("关闭广告: 疑似广告×未通过二次确认，继续观察")
                else:
                    blank += 1
                    if blank >= 6: return "ok"           # 连续6轮(~7s)未见广告：判定无广告继续（不等待/无弹窗/无卡顿）
            except Exception as e:                   # 广告链路单帧异常只记录不中断（修复：原实现异常上抛→判守护异常→杀沙盒→游戏直接退出）
                L("关闭广告: 本帧处理异常（已忽略，继续观察）：%r" % (e,))
            time.sleep(1)
        return "ok"
    if act in ("click_xy", "drag") or tpl is not None:
        if act == "click_xy":
            ny = 0                                   # 光标向下微调量：仅本步骤失败重试时累计，步骤结束后归零（不影响后续步骤正常定位）
            time.sleep(step.get("delay", 0)); STATS["blind"] += 1; click_rel(hw, *step["xy"], ny); time.sleep(2)
            if step.get("until_gone_tpl"):          # 反向校验：点击后模板必须消失，否则光标向下微调重按
                gone = load_tpl(step["until_gone_tpl"])
                if gone is not None:
                    thr2 = step.get("until_gone_thr", 0.7)
                    for _ in range(step.get("timeout", 30)):
                        if match.find_ms(capture.snap(hw, True), gone, thr2) is None: return "ok"
                        _escalate_log(hw, L, step.get("name", "?"))
                        ny = min(ny + NUDGE_STEP_PX, NUDGE_MAX_PX); STATS["nudge"] += 1
                        L("%s: 点击未触发下一步(目标未消失)，光标向下微调+%dpx 重试" % (step.get("name", "?"), ny))
                        click_rel(hw, *step["xy"], ny); time.sleep(2)
                    return "fail"
            if step.get("until_appear_tpl"):    # 正向验证：目标页面出现才算成功，否则光标向下微调重按
                ap = load_tpl(step["until_appear_tpl"])
                if ap is not None:
                    for _ in range(step.get("appear_timeout") or step.get("timeout", 30)):
                        if match.find_ms(capture.snap(hw, True), ap, step.get("until_appear_thr", 0.5)): return "ok"
                        _escalate_log(hw, L, step.get("name", "?"))
                        ny = min(ny + NUDGE_STEP_PX, NUDGE_MAX_PX); STATS["nudge"] += 1
                        L("%s: 点击未触发下一步(目标未出现)，光标向下微调+%dpx 重试" % (step.get("name", "?"), ny))
                        click_rel(hw, *step["xy"], ny); time.sleep(2)
                    return "fail"
            return "ok"
        if act == "drag": drag_rel(hw, step["frm"], step["to"]); time.sleep(1); return "ok"
        clicked = False
        chrome_n = 0
        ny = 0                                       # 光标向下微调量：点击未触发下一步时按步进累计，步骤结束即失效
        for _ in range(timeout):                     # 模板动作：每秒找一次（多尺度匹配；置顶抓图防被其他窗口遮挡）
            if hotkey.paused() and not _pause_wait(hw, L, bstate): return "stopped"    # 暂停待命：挂起本步骤（仅在沙盒被停止时正常收尾）
            x0, y0, w0, h0 = core.win_rect(hw)        # 窗口内坐标→屏幕绝对坐标
            if not (w0 > 100 and h0 > 100): return "fail"   # 窗口句柄已失效(0尺寸)：立即失败走重启，不空等超时
            img = capture.snap(hw, True)
            r = match.find_ms(img, tpl, thr_eff(step.get("thr", thr), w0)) if img is not None else None
            if r and not step.get("allow_chrome") and _chrome_zone(x0, y0, w0, h0, x0 + r[0], y0 + r[1]):
                chrome_n += 1
                if chrome_n == 1 or chrome_n % 10 == 0:   # 限频：首次与每10次记一条，防长等待刷屏
                    L("%s: 命中落在标题栏/关闭×高危区，已丢弃×%d (窗口内%d,%d score=%.2f)" % (step.get("name", "?"), chrome_n, r[0], r[1], r[2]))
                r = None                             # 防误点：绝不点窗口标题栏与右上角关闭按钮（过渡帧误匹配防护）
            if r is None and clicked and step.get("until_gone"):
                return "ok"                          # 点击后目标已消失（消失发生在下一轮识别）：立即完成，不再空等到超时
            if r and act == "click":
                r2 = _confirm(hw, tpl, step.get("thr", thr), r)   # 二次确认：过渡动画/闪烁帧不点，防误匹配点击
                if r2 is None:
                    L("%s: 命中未稳定(过渡/闪烁帧)，继续确认…" % step.get("name", "?"))
                    time.sleep(1); continue
                r = r2
                dev = ""
                if step.get("xy"):                    # 坐标校准：记录 模板命中点 与 预设坐标 的偏差（供报告统计）
                    px, py = int(x0 + w0 * step["xy"][0]), int(y0 + h0 * step["xy"][1])
                    dx, dy = int(x0 + r[0] - px), int(y0 + r[1] - py)
                    STATS["dev"].append({"step": step.get("name", ""), "dx": dx, "dy": dy, "score": round(r[2], 3)})
                    dev = " | 预设点(%d,%d) 偏差(%+d,%+d)px" % (px, py, dx, dy)
                STATS["tpl_hit"] += 1
                cpx, cpy = int(x0 + r[0]), int(y0 + r[1] + ny)
                L("%s: 模板定位点击 score=%.2f 点击点(%d,%d)%s%s" % (step.get("name", "?"), r[2], cpx, cpy, dev,
                  " ｜ 已向下微调+%dpx" % ny if ny else ""))
                click_abs(hw, cpx, cpy); time.sleep(2); clicked = True
                if step.get("until_appear_tpl"):      # 正向验证：点完目标弹窗/页面必须出现
                    ap = load_tpl(step["until_appear_tpl"])
                    for _ in range(step.get("appear_timeout", 12)):
                        if ap is not None and match.find_ms(capture.snap(hw, True), ap, step.get("until_appear_thr", 0.5)): return "ok"
                        time.sleep(1)
                    _escalate_log(hw, L, step.get("name", "?"))
                    ny = min(ny + NUDGE_STEP_PX, NUDGE_MAX_PX); STATS["nudge"] += 1
                    L("%s: 点击未触发下一步(目标未出现)，光标向下微调+%dpx 重试" % (step.get("name", "?"), ny))
                    continue
                if step.get("until_gone"):            # 推进校验：点完按钮必须消失才算成功，否则光标向下微调重试
                    if match.find_ms(capture.snap(hw, True), tpl, step.get("thr", thr)) is None: return "ok"
                    _escalate_log(hw, L, step.get("name", "?"))
                    ny = min(ny + NUDGE_STEP_PX, NUDGE_MAX_PX); STATS["nudge"] += 1
                    L("%s: 点击未触发下一步(目标未消失)，光标向下微调+%dpx 重试" % (step.get("name", "?"), ny))
                    continue
                return "ok"
            if r and act == "wait": return "ok"
            if r and act == "close_loop": STATS["popups"] += 1; click_abs(hw, x0 + r[0], y0 + r[1]); time.sleep(1); continue
            if act == "close_loop" and r is None: return "ok"   # 关完所有广告=找不到×
            time.sleep(1)
        if step.get("xy"):                           # 模板超时未命中：预设坐标兜底点击（防流程卡死；计入统计便于后续校准）
            STATS["fallback"] += 1
            L("%s: 模板未命中 → 预设坐标兜底点击(%.2f,%.2f)" % (step.get("name", "?"), step["xy"][0], step["xy"][1]))
            click_rel(hw, *step["xy"]); time.sleep(2)
            if step.get("until_gone"):
                if match.find_ms(capture.snap(hw, True), tpl, step.get("thr", thr)) is None: return "ok"
                _escalate_log(hw, L, step.get("name", "?"))
                return "fail"
            return "ok"
        _escalate_log(hw, L, step.get("name", "?"))  # 整步失败：先记升级（下一轮/后续步骤不再先白点消息）
        return "fail"
    return "skip"                                   # 模板缺失：跳过该步继续


def afk_tick(hw, b, thr, log=None, box=None):        # 挂机每tick：编排模式——本窗口只做状态守卫并登记（等待全体就绪）
    """招募点击不再由各窗口自行执行：由编排线程(orch)在全部窗口稳定进入招募阶段后，按遍历顺序
    统一切换窗口并逐个点击招募UI；本tick只负责 暂停/开关/位置权限 守卫，并返回编排状态供日志。"""
    if hotkey.paused(): return "paused"              # 快捷键暂停：跳过操作但保持循环存活（不抓图不点击）
    x0, y0, w0, h0 = core.win_rect(hw)
    if not (w0 > 100 and h0 > 100): return "no_window"   # 句柄失效(0尺寸)保护：跳过本tick，绝不触发mss异常
    c = cfg()                                        # 每tick重读配置：面板调整立即生效，无需重启
    if not c.get("auto_recruit", True):              # 招募功能选项（面板设置区"自动招募"开关）
        if not b.get("_rc_off_logged"):
            b["_rc_off_logged"] = True
            if log: log("自动招募已关闭（面板设置区可开启），本阶段不执行招募点击")
        return "off"
    b["_rc_off_logged"] = False
    if not locperm.acquire("挂机中", bool(c.get("auto_recruit", True))) or not locperm.use():
        return "no_perm"                             # 位置权限仅招募阶段授予；未获取则绝不读取/使用预设位置
    return orch.tick_status(box)                     # 编排状态：阻塞等待全部窗口就绪 / 轮流招募中 / 异常终止


def hit_test(hw):                                # WM_NCHITTEST：右下角是否可调尺寸区(17=HTBOTTOMRIGHT)
    r = core.win_rect(hw)
    return core._u.SendMessageW(hw, 0x0084, 0, ((r[3] - 3) & 0xFFFF) << 16 | (r[2] - 3)) == 17


def drag_resize(hw, tw, th):                     # 兜底：拖右下角边缘改尺寸（先HITTEST校验；固定少量步进 + 结束后光标还原）
    x, y, w, h = core.win_rect(hw)
    if abs(w - tw) < 20 and abs(h - th) < 20: return
    hotkey.note_self_input(2.5)
    try:
        focus(hw)
        if not hit_test(hw): return
        core.drag_physical((x + w - 3, y + h - 3), (x + tw, y + th), steps=12, hold=0.03)
        time.sleep(0.4)
    finally:
        hotkey.note_self_input()


def set_size(hw, w, h):                          # 后台直接改窗口尺寸（DPI修复后SetWindowPos有效）；失败拖拽兜底
    core._u.SetWindowPos(hw, None, 0, 0, w, h, 0x0014 | 0x0002)  # NOZORDER|NOACTIVATE|NOMOVE
    time.sleep(0.8)
    x, y, ww, hh = core.win_rect(hw)
    if abs(ww - w) > 30 or abs(hh - h) > 30: drag_resize(hw, w, h)
    return core.win_rect(hw)


def at_login(hw, thr):                            # 画面是否回到登录界面（进入游戏按钮可见=掉线/异常回退）
    tpl = load_tpl("进入游戏")
    if tpl is None: return False
    img = capture.snap(hw, True)
    return img is not None and match.find_ms(img, tpl, max(thr, 0.6)) is not None


def run_loop(box, b, do_flow, log=None):             # 沙盒主循环；返回 crash|timeout|stopped|step_fail|relogin
    hw, c = b["hw"], cfg()
    tasksched.set_box(box)                           # 标记当前线程归属窗口（调度闸门按优先级放行光标操作）
    slg = (lambda m: log(box, m)) if log else None   # 步骤日志统一补上沙盒名（log 回调签名为 (box, msg)）
    locperm.release("进入步骤流程/切换业务模块")      # 退出招募阶段/切换模块 → 自动释放位置权限（非招募阶段零位置调用）
    if do_flow:                                      # 步骤阶段（全尺寸窗口下模板匹配）
        # try/finally 保证：无论中途异常/返回，×检测阶段开关一定复位（修复原实现异常退出后 PAUSED 永久停用广告检测）
        try:
            for stp in load_flow():
                b["stage"] = stp["name"]
                _nox = stp["name"] in NOX_STAGES     # 创建房间阶段：×关闭按钮检测自动停用（退出该阶段后自动恢复）
                if _nox != b.get("_nox"):
                    b["_nox"] = _nox
                    try: adguard.PAUSED = _nox
                    except Exception: pass
                    if log: log(box, "创建房间阶段：×关闭按钮检测逻辑已自动停用（退出该阶段后自动恢复）" if _nox
                                else "已退出创建房间阶段：×关闭按钮检测逻辑已恢复")
                try:                                 # 单步异常兜底：任何未预期异常都不再上抛（上抛=守护异常→杀沙盒重启）
                    r = exec_step(hw, stp, c["match_confidence"], log=slg, bstate=b)
                except Exception as e:
                    r = "fail"
                    if log: log(box, "步骤「%s」执行异常（已捕获，按失败处理）：%r" % (stp["name"], e))
                d = STATS["steps"].setdefault(stp["name"], {"ok": 0, "fail": 0, "skip": 0})   # 步骤覆盖统计（报告用）
                d[r] = d.get(r, 0) + 1
                if r == "stopped": return "stopped"  # 暂停期间被用户停止：正常收尾，不计失败/不重启（修复"面板进度与实际不符"）
                if r == "fail":                      # 卡住留证：截图存 templates/_fail.png 便于排查
                    try: match.imwrite(os.path.join(capture.TPL_DIR, "_fail.png"), capture.snap(hw, True))
                    except Exception: pass
                if r == "fail": return "step_fail"
                if not b["on"] or not core.pids(box): return "crash"
                if at_login(hw, c["match_confidence"]): return "relogin"   # 中途弹回登录界面立即重启该沙盒
                time.sleep(STEP_GAP)                 # 每条指令间隔 1 秒（步骤间固定间隔；失败/停止/闪退路径不等待，便于快速恢复）
        finally:
            if b.get("_nox"):                        # 阶段标记兜底恢复（如设置变更/中途异常返回/退出循环）
                b["_nox"] = False
                try: adguard.PAUSED = False
                except Exception: pass
                if log: log(box, "已退出创建房间阶段：×关闭按钮检测逻辑已恢复")
        b["deadline"] = time.time() + c["room_hours"] * 3600   # 挂机从第一次点击重新倒计时
        b["stage"] = "挂机中"
        if c.get("tile_half"):                      # 挂机阶段：按槽位再对齐一次（尺寸自窗口出现起就已是预设值）
            try: arrange(cfg, slg)
            except Exception: pass
    if do_flow and log:                              # 挂机循环启动日志（确认每秒点击任务真的在跑）
        log(box, "进入挂机循环：每秒招募点击任务已启动（间隔%.2fs，窗口%s）" % (c["click_interval"], core.win_rect(hw)))
    while True:                                      # 挂机/看守循环
        if not b["on"]: locperm.release("沙盒已停止"); return "stopped"
        if not core.pids(box): locperm.release("游戏进程退出"); return "crash"
        if time.time() >= b["deadline"]: locperm.release("退出招募阶段(房间时间到)"); return "timeout"
        t_tick = time.time()
        if do_flow:
            try:
                r = afk_tick(hw, b, c["match_confidence"], log=(lambda m: log(box, m)) if log else None, box=box)
            except Exception as e:                   # 单tick异常只记录不中断（保证点击循环持续运行）
                r = "tick异常:%r" % (e,)
            STATS["recruit_ticks"] += 1
            if r == "paused":                                    # 暂停待命：循环存活但零操作，日志只报首次
                STATS["paused_ticks"] += 1
                if not b.get("pause_logged"):
                    b["pause_logged"] = True
                    if log: log(box, "已收到暂停指令：释放光标控制，每秒点击已挂起（再次按快捷键恢复）")
            else: b["pause_logged"] = False
            n = b.setdefault("tick_n", 0)
            if r.startswith("编排:轮流招募") and not b.get("scene_ok"):   # 首次进入轮流招募：每窗口记录一次（状态变化留痕）
                b["scene_ok"] = True
                if log: log(box, "本窗口已进入轮流招募阶段（招募UI点击由编排线程按遍历顺序统一执行）")
            if log and (n < 3 or n % 10 == 0):                   # 状态日志：前3次逐条，其后每10次一条
                log(box, "挂机状态[第%d次]: %s" % (n + 1, r))
            b["tick_n"] = n + 1
        time.sleep(max(0.05, 1.0 - (time.time() - t_tick)))   # 状态tick固定1秒（点击节拍由编排线程按 click_interval 控制）


def box_worker(box, b, cget, log):                   # 每沙盒守护循环（外层异常兜底：任何异常都不再静默杀死线程）
    popupguard.start(log)                            # 沙盒启动即确保弹窗拦截生效（默认启用，无人工配置）
    while True:
        try:
            _box_loop(box, b, cget, log)
        except Exception as e:
            log(box, "守护异常：%r（已捕获，3秒后自动重启该沙盒）" % (e,))
            b.update(restarts=b["restarts"] + 1, state="重启中", stage="异常", hw=None)
            try: core.kill(box)
            except Exception: pass
            time.sleep(3)


def _box_loop(box, b, cget, log):                    # 主逻辑：启动→窗口出现立即缩放+排列(最高优先级)→流程/挂机/重启
    while True:
        if not b["on"]: locperm.release("面板停止/切换"); time.sleep(.5); continue
        exe = cget().get("exe_path") or ""
        if not os.path.exists(exe):                  # 路径无效直接停：避免 Sandboxie 反复弹"启动程序失败"通知
            log(box, f"游戏EXE无效：{exe or '(空)'}，已停止该沙盒；请在面板重新选择 Polaris.exe")
            b.update(on=False, state="已停止", stage="-", hw=None); continue
        b.update(state="启动中", stage="-")
        core.run(box, exe)
        hw = None
        t_lim = time.time() + cget().get("start_timeout", 90)
        ps, t_ps = [], 0.0
        while time.time() < t_lim:                   # 0.2s 高频窗口轮询：窗口一出现立即处理（PID枚举1s刷新一次，窗口查询是纯API）
            if not b["on"]: break
            if time.time() - t_ps >= 1.0: ps, t_ps = core.pids(box), time.time()
            if (tw := core.top_window(box, ps)): hw = tw; break
            time.sleep(0.2)
        if not b["on"]: b.update(state="已停止", hw=None); continue
        if not hw: log(box, "启动超时，重试"); core.kill(box); time.sleep(1); continue
        c = cget()
        aw, ah = int(c.get("afk_w") or 810), int(c.get("afk_h") or 380)
        b["slot"] = slot_of(box)                     # 槽位=窗口出现顺序：先出现的占右下角，其后向左/向上延展（闪退重启保持）
        reg_hw(box, hw[0])
        try: set_size(hw[0], aw, ah)                 # 窗口一出现立即缩放到用户预设尺寸（不等14步流程）
        except Exception: pass
        try: arrange(cget, log)                      # 立即排列全部运行窗口（最高优先级）
        except Exception as e: log(box, "立即排列异常：%r" % e)
        log(box, "窗口已出现：立即缩放 %dx%d 并按出现顺序排列（槽位#%d，右下角起/右到左/下到上）" % (aw, ah, b["slot"] + 1))
        b.update(state="运行中", stage="准备流程" if c.get("auto_flow", True) else "已进界面", hw=hw[0])
        if not b["deadline"]: b["deadline"] = time.time() + cget()["room_hours"] * 3600
        reason = run_loop(box, b, cget().get("auto_flow", True), log)
        if reason == "stopped": continue
        b["restarts"] += 1
        msg = {"timeout": ("倒计时到，重启沙盒", "到期"), "crash": (f"闪退，自动重启(第{b['restarts']}次)", "闪退"), "step_fail": ("流程卡住，重启沙盒", "卡住"), "relogin": ("流程回退到登录页，重启沙盒", "回退")}[reason]
        log(box, msg[0]); b.update(state="重启中", stage=msg[1], hw=None)
        core.kill(box); b["deadline"] = 0
        if not cget()["auto_restart"]: b.update(on=False, state="已停止")
        time.sleep(2)