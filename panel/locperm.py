# -*- coding: utf-8 -*-
"""位置（预设坐标）权限管理 v1.0：完全跟随系统权限模型——按需获取、用完即释放、仅招募阶段可用。
【一致性/隐私】
- 本程序不申请、不调用任何操作系统位置(GPS)权限与接口；"位置信息"=用户在面板中预先设置的窗口内坐标（招募点击点等）。
- 权限状态机：RELEASED(默认；应用重启后必为已释放) ⇄ GRANTED(仅招募阶段授予)。
- 自动释放：应用重启(初始即RELEASED)、退出招募阶段(房间时间到/停止/进程退出)、切换到其他业务模块(步骤流程/看守)。
- 不干扰其他应用：不触碰系统位置服务、不占用全局位置资源；释放状态下零坐标读取、零光标操作。
- 日志：panel/_locperm.log（获取/释放/拒绝均有据可查）。"""
import os, time, threading

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
LOGF = os.path.join(BASE, "_locperm.log")
RECRUIT_STAGE = "挂机中"                      # 唯一允许使用预设位置的业务场景

_lock = threading.Lock()
_state = {"granted": False, "stage": "", "since": 0.0, "acq": 0, "deny": 0, "rel": 0}


def _log(msg):
    try:
        with open(LOGF, "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S") + " " + msg + "\n")
    except OSError:
        pass


def acquire(stage, enabled=True):
    """申请位置权限（唯一获取入口）：仅招募阶段授予，其余阶段一律拒绝"""
    with _lock:
        if not enabled:
            _state["deny"] += 1; _log("拒绝：招募功能未启用 stage=%s" % stage); return False
        if stage != RECRUIT_STAGE:
            _state["deny"] += 1; _log("拒绝：非招募阶段 stage=%s" % stage); return False
        if not _state["granted"]:
            _state.update(granted=True, stage=stage, since=time.time(), acq=_state["acq"] + 1)
            _log("已获取位置权限（仅招募阶段）stage=%s 第%d次" % (stage, _state["acq"]))
        return True


def release(reason=""):
    """释放位置权限：重启(初始)/退出招募阶段/切换模块/停止（幂等）"""
    with _lock:
        if _state["granted"]:
            _state.update(granted=False, stage="", rel=_state["rel"] + 1)
            _log("已释放位置权限 reason=%s" % (reason or "stage_exit"))


def use():
    """位置消费闸：仅 GRANTED 时允许读取/使用预设坐标"""
    with _lock:
        return _state["granted"]


def status():
    with _lock:
        return dict(_state)


_log("模块加载：初始状态 RELEASED（应用启动/重启后位置权限必为已释放）")