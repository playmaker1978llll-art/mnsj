# -*- coding: utf-8 -*-
"""识别引擎：屏幕区域截图 + OpenCV 模板匹配。imread/imwrite 支持中文路径。"""
import cv2, mss, numpy as np, os

_shot = None


def imread(p):                               # cv2 不支持中文路径，用 np.fromfile 解码
    return cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)


def imwrite(p, img):                         # 中文路径编码写入，返回是否成功
    cv2.imencode(".png", img)[1].tofile(p)
    return os.path.exists(p)


def grab(region):                            # region=(x,y,w,h) 抓图返回 BGR 数组
    global _shot
    if _shot is None: _shot = mss.mss()
    img = np.array(_shot.grab({"left": region[0], "top": region[1], "width": region[2], "height": region[3]}))
    return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)


def find(screen, tpl, thr=.5):               # 返回 (cx,cy,score) 或 None；thr=相似度阈值
    if screen is None or tpl is None: return None
    if screen.shape[0] < tpl.shape[0] or screen.shape[1] < tpl.shape[1]: return None
    r = cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(r)
    return (int(loc[0] + tpl.shape[1] / 2), int(loc[1] + tpl.shape[0] / 2), float(mx)) if mx >= thr else None


def find_ms(screen, tpl, thr=.5):            # 多尺度匹配：窗口尺寸变化也能命中，返回屏幕坐标+最高分
    if screen is None or tpl is None: return None
    best = None
    for s in (1.0, 0.8, 0.9, 1.1, 1.2, 1.3, 1.4, 0.7, 0.65, 0.6, 0.55, 0.5, 0.45, 0.4, 0.35):   # 全尺寸段覆盖：亚像素级缩放步进减小“边缘低分命中”
        t = tpl if s == 1.0 else cv2.resize(tpl, (max(8, int(tpl.shape[1] * s)), max(8, int(tpl.shape[0] * s))))
        if (r := find(screen, t, thr)) and (best is None or r[2] > best[2]): best = r
    return best                              # 修正：find 已返回屏幕坐标，不能再用缩放系数反算（原除以s会导致点击右下方偏移）


def find_file(region, tpl_path, thr=.5):     # 对屏幕区域找模板文件
    tpl = imread(tpl_path)
    return None if tpl is None else find(grab(region), tpl, thr)