# -*- coding: utf-8 -*-
"""启动阶段广告检测 v1.1：仅识别游戏内原生广告的关闭×（内容区右上带），严格排除系统窗口/游戏窗口的"大退"关闭按钮。
判定链：右上带 ROI(跳过系统标题栏) → 广告关闭×模板多尺度匹配(阈值0.68) → 二次帧确认(±8px) → 交由 click_abs 点击（其标题栏/系统×兜底拦截依然生效）。
v1.1 健壮性加固（异常排查修复）：
  · 模板带 mtime 缓存：不再每帧读盘（原实现每帧读盘 2 次），文件缺失/损坏一律返回安全默认值，绝不抛异常上抛打断流程；
  · 全函数 try/except 兜底：任何底层异常（cv2/mss/IO）都降级为"未检测到广告"，不再升级为杀沙盒/重启；
  · 分数不再返回 NaN（原实现返回 float("nan")，与阈值比较恒为 False，日志显示 nan），统一返回 0.0。
实证基准：图一(广告态) score=0.955 命中；图三(正常态) 未命中(参考最高仅0.560)，阈值0.68处零误判。"""
import os
import cv2, numpy as np
import core, match

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(BASE, "templates", "广告关闭X.png")
THR = 0.68                      # 判定阈值（实测正常态最高0.56，裕度充足）
ROI_TOP = 34                    # 跳过系统标题栏条带（大退按钮所在处，严格排除）
ROI_RX, ROI_BY = 0.70, 0.32     # 右上带：x∈[0.70W, W]，y∈[34, 0.32H]
WHITE_MAX = 0.45                # 背景校验：候选周边"接近白色"占比超过此值 → 判为白色弹窗自身×（非广告），拒绝
PAUSED = False                  # 阶段开关：创建房间阶段由流程置 True（该阶段停用×检测，退出后恢复）

_tpl_cache = {"path": None, "mtime": None, "img": None}   # 模板缓存：按文件 mtime 失效（避免每帧读盘）


def _tpl():                     # 读取模板（带缓存）；文件缺失/损坏返回 None（绝不抛异常）
    try:
        if not os.path.exists(TPL): return None
        m = os.path.getmtime(TPL)
        if _tpl_cache["path"] == TPL and _tpl_cache["mtime"] == m: return _tpl_cache["img"]
        img = match.imread(TPL)
        if img is None: return None
        _tpl_cache.update(path=TPL, mtime=m, img=img)
        return img
    except Exception:
        return None


def _roi(img):
    h, w = img.shape[:2]
    return img[ROI_TOP:int(h * ROI_BY), int(w * ROI_RX):], (int(w * ROI_RX), ROI_TOP)


def _white_ratio(img, x, y):    # 候选点周边区域"近白"占比（广告×位于暗色遮罩/贴图上，游戏弹窗×位于白色面板上）
    try:
        h, w = img.shape[:2]
        bw, bh = max(75, int(w * 0.12)), max(55, int(h * 0.14))
        c = img[max(0, y - bh):min(h, y + bh), max(0, x - bw):min(w, x + bw)]
        if c.size == 0: return 0.0
        hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
        return float(((hsv[:, :, 2] > 225) & (hsv[:, :, 1] < 40)).mean())
    except Exception:
        return 0.0


def detect(img, thr=THR):
    """检测画面中是否存在广告关闭× → (bool, 关闭点窗口内(x,y) 或 None, 分数)；任何异常都安全降级为未检测到"""
    try:
        if PAUSED: return False, None, 0.0            # 创建房间阶段停用（由流程阶段开关控制，退出后恢复）
        if img is None: return False, None, 0.0
        tpl = _tpl()
        if tpl is None: return False, None, 0.0
        h, w = img.shape[:2]
        if h <= ROI_TOP or tpl.shape[0] > (int(h * ROI_BY) - ROI_TOP): return False, None, 0.0   # ROI 太小：安全跳过
        roi, (ox, oy) = _roi(img)
        r = match.find_ms(roi, tpl, thr)              # 多尺度：任意窗口尺寸均可命中
        if not r: return False, None, 0.0
        x, y = ox + r[0], oy + r[1]
        if _white_ratio(img, x, y) > WHITE_MAX:       # 背景校验：白色弹窗自身×（如"添加标签"对话框）不是广告
            return False, None, float(r[2])
        return True, (x, y), float(r[2])
    except Exception:
        return False, None, 0.0


def confirm(img2, pt, tol=8, thr=THR):
    """二次帧确认：同一位置(±tol)再次命中才算稳定（过渡动画帧不算）；异常安全降级为未确认"""
    try:
        ok, pt2, sc = detect(img2, thr)
        if ok and pt2 and abs(pt2[0] - pt[0]) <= tol and abs(pt2[1] - pt[1]) <= tol:
            return True, pt2, sc
        return False, None, sc
    except Exception:
        return False, None, 0.0