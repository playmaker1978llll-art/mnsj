# -*- coding: utf-8 -*-
"""招募识别（独立工具窗口）v1.1：
支持鼠标拖拽框选划定招募目标位置——[截图]后直接在画面上拖拽框选招募按钮区域，[框选为招募目标]即保存为
自动招募的识别与点击目标（保存为 templates/招募.png，可[恢复内置模板]还原）；原有一键识别/点击保留。
识别内核与挂机自动化一致：多尺度匹配 + 防误判三道校验（阈值≥0.78 / 招募区约束 / 标题栏关闭×禁区）。"""
import os, shutil
import cv2
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox, QRubberBand)
from PySide6.QtCore import Qt, QRect, QPoint, QSize
from PySide6.QtGui import QPixmap, QImage, QPainter, QPen, QColor
import core, capture, match, flow

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(BASE, "templates", "招募.png")
TPL_BAK = os.path.join(BASE, "templates", "招募_内置备份.png")
THR_FLOOR = 0.78                 # 与挂机自动化一致：拒绝弱匹配误判
ZONE = 0.55                      # 招募区约束（比例）：命中须位于窗口右下分享面板


class SelView(QLabel):           # 画布：支持鼠标拖拽框选（在原图上划定招募目标区域）
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.setStyleSheet("background:#222;color:#999")
        self.scale = 1.0; self._rubber = None; self._origin = QPoint(); self._sel = None

    def set_pix(self, pm, scale, mark=None):     # 显示画面（可选画圈标记）；拖拽框选状态保留
        self.scale = scale
        if mark:
            p = QPainter(pm); p.setPen(QPen(QColor(255, 40, 40), 3))
            s = max(12, int(pm.width() * 0.05))
            p.drawEllipse(mark[0] - s, mark[1] - s, s * 2, s * 2); p.end()
        self._base = pm
        self.setPixmap(pm.scaled(int(pm.width() * scale), int(pm.height() * scale)))
        self.setFixedSize(int(pm.width() * scale), int(pm.height() * scale))

    def clear_sel(self):
        self._sel = None
        if getattr(self, "_base", None): self.setPixmap(self._base.scaled(int(self._base.width() * self.scale), int(self._base.height() * self.scale)))

    def mousePressEvent(self, e):                 # 开始拖拽框选
        if not getattr(self, "_base", None): return
        self._origin = e.pos()
        self._rubber = QRubberBand(QRubberBand.Rectangle, self)
        self._rubber.setGeometry(QRect(self._origin, QSize())); self._rubber.show()

    def mouseMoveEvent(self, e):
        if self._rubber: self._rubber.setGeometry(QRect(self._origin, e.pos()).normalized())

    def mouseReleaseEvent(self, e):
        if self._rubber:
            self._sel = QRect(self._origin, e.pos()).normalized(); self._rubber.hide()

    def sel_rect_img(self):                       # 框选区域（原图坐标 x,y,w,h）；缩放自动换算
        if not self._sel: return None
        s = max(0.01, self.scale); r = self._sel
        return (int(r.x() / s), int(r.y() / s), int(r.width() / s), int(r.height() / s))


class FindWin(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("招募识别（独立工具）"); self.resize(900, 820)
        self.hw = None; self._img = None; self._pt = None
        root = QVBoxLayout(self); root.setSpacing(6)
        top = QHBoxLayout()
        self.win_box = QComboBox()
        b1 = QPushButton("刷新窗口"); b1.clicked.connect(self.reload_targets)
        b2 = QPushButton("截图"); b2.clicked.connect(self.do_snap)
        b3 = QPushButton("识别招募"); b3.clicked.connect(self.do_find)
        self.b_click = QPushButton("点击该位置"); self.b_click.setEnabled(False); self.b_click.clicked.connect(self.do_click)
        for w in (QLabel("游戏窗口:"), self.win_box, b1, b2, b3, self.b_click): top.addWidget(w)
        top.addStretch(1); root.addLayout(top)
        mid = QHBoxLayout()
        self.b_box = QPushButton("框选为招募目标"); self.b_box.clicked.connect(self.do_boxsave)
        self.b_rst = QPushButton("恢复内置模板"); self.b_rst.clicked.connect(self.do_restore)
        mid.addWidget(self.b_box); mid.addWidget(self.b_rst); mid.addStretch(1)
        root.addLayout(mid)
        self.view = SelView(); self.view.setText("① 选窗口→[截图]  ② 在画面上【按住鼠标拖拽框选】招募按钮区域  ③ [框选为招募目标]保存（自动招募将精准匹配并点击该位置）")
        root.addWidget(self.view, 1)
        self.status = QLabel("-"); self.status.setStyleSheet("color:#3C4350;font-weight:600;")
        self.status.setWordWrap(True); root.addWidget(self.status)
        self.reload_targets()

    def reload_targets(self):
        self.win_box.clear(); self.tgs = capture.targets()
        self.win_box.addItems([n for n, _ in self.tgs]); self.hw = self.tgs[self.win_box.currentIndex()][1] if self.tgs else None

    def _show(self, img, mark=None):
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB); h, w = rgb.shape[:2]
        scale = min(1.0, 860 / w)
        pm = QPixmap.fromImage(QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy())
        self.view.set_pix(pm, scale, mark)

    def do_snap(self):
        self.hw = self.tgs[self.win_box.currentIndex()][1] if self.tgs else None
        if not self.hw: self.status.setText("无候选窗口：请先启动游戏沙盒"); return
        img = capture.snap(self.hw, True)
        if img is None: self.status.setText("截图失败（窗口失效）"); return
        self._img = img; self._pt = None; self.b_click.setEnabled(False)
        self._show(img)
        self.status.setText("截图已就绪 %dx%d：可[识别招募]，或在画面上拖拽框选招募按钮后点[框选为招募目标]" % (img.shape[1], img.shape[0]))

    def do_find(self):
        if self._img is None: self.status.setText("请先[截图]"); return
        tpl = match.imread(TPL) if os.path.exists(TPL) else None
        if tpl is None: self.status.setText("缺少 templates/招募.png（可拖拽框选后保存）"); return
        h, w = self._img.shape[:2]
        r = match.find_ms(self._img, tpl, THR_FLOOR)
        if not r: self.status.setText("未识别到招募按钮（阈值≥%.2f 无命中；若画面上有，请拖拽框选后[框选为招募目标]）" % THR_FLOOR); return
        x, y, sc = int(r[0]), int(r[1]), r[2]
        self._pt = None; self._show(self._img)
        if x / w < ZONE or y / h < ZONE:
            self.status.setText("命中在非招募区(%.2f,%.2f) score=%.2f → 防误判丢弃（招募按钮应在窗口右下分享面板）" % (x / w, y / h, sc)); return
        if flow._chrome_zone(0, 0, w, h, x, y):
            self.status.setText("命中在标题栏/关闭×禁区 score=%.2f → 已丢弃" % sc); return
        self._pt = (x, y); self.b_click.setEnabled(True)
        self._show(self._img, mark=(x, y))
        self.status.setText("✓ 识别到招募：score=%.2f 窗口内(%d,%d) 比例(%.3f,%.3f)（红圈=识别点；可[点击该位置]验证）" % (sc, x, y, x / w, y / h))

    def do_boxsave(self):                         # 保存拖拽框选区域为招募目标（自动招募使用）
        if self._img is None: self.status.setText("请先[截图]"); return
        sel = self.view.sel_rect_img()
        if not sel: self.status.setText("请先在画面上按住鼠标拖拽框选招募按钮区域"); return
        x, y, w, h = sel
        ih, iw = self._img.shape[:2]
        x = max(0, min(iw - 1, x)); y = max(0, min(ih - 1, y))
        w = max(1, min(iw - x, w)); h = max(1, min(ih - y, h))
        if w < 8 or h < 8: self.status.setText("框选区域过小(%dx%d)，请重新框选招募按钮本体" % (w, h)); return
        try:
            if os.path.exists(TPL) and not os.path.exists(TPL_BAK): shutil.copyfile(TPL, TPL_BAK)   # 首次自定义保存内置模板
            match.imwrite(TPL, self._img[y:y + h, x:x + w])
        except Exception as e:
            self.status.setText("保存失败：%r" % (e,)); return
        cx, cy = x + w // 2, y + h // 2
        self._show(self._img, mark=(cx, cy))
        self.status.setText("已框选为招募目标 (%d,%d %dx%d，中心(%d,%d))：自动招募将精准匹配该区域并点击其位置；"
                            "可用[恢复内置模板]还原" % (x, y, w, h, cx, cy))

    def do_restore(self):
        if not os.path.exists(TPL_BAK): self.status.setText("无内置模板备份可恢复（当前即为内置模板）"); return
        try:
            shutil.copyfile(TPL_BAK, TPL)
        except Exception as e:
            self.status.setText("恢复失败：%r" % (e,)); return
        self.status.setText("已恢复内置招募模板（重启自动招募后生效；匹配即时生效）")

    def do_click(self):
        if not self._pt or not self.hw: self.status.setText("先[识别招募]"); return
        x0, y0, w0, h0 = core.win_rect(self.hw)
        r = flow.click_abs(self.hw, x0 + self._pt[0], y0 + self._pt[1])   # 经全防护（暂停闸/标题栏禁区/有效窗口校验）
        self.status.setText("已点击 (%d,%d)%s" % (x0 + self._pt[0], y0 + self._pt[1], "" if r is not False else " —— 被防护拦截未执行"))