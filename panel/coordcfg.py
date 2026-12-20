# -*- coding: utf-8 -*-
"""坐标配置模块 v1.0（独立窗口，集成于总控面板，不影响主流程）：
- 画布=游戏窗口快照；[更换坐标]→捕获等待态：仅监听下一次鼠标点击（单次触发+300ms防抖+Esc取消），
  捕获点=配置窗口画布内相对坐标（换算为窗口比例存储，绝不使用屏幕全局坐标）。
- 可为每个流程步骤单独配置：点击类(xy)与拖动类(起点frm/终点to)——拖动自动适配捕获点，消除光标偏移。
- 保存至 config.json → coord_overrides，可随时修改/重置。"""
import os, json, time
import cv2
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox, QListWidget, QListWidgetItem)
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QImage
import core, capture, flow

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(BASE, "config.json")


def load_overrides():
    try:
        return (json.load(open(CFG, encoding="utf-8")).get("coord_overrides") or {})
    except Exception:
        return {}


def save_overrides(ov):
    try:
        c = json.load(open(CFG, encoding="utf-8"))
        c["coord_overrides"] = ov
        json.dump(c, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    except Exception:
        pass


def slots_from_flow():
    """从 flow.json 生成可配置项：click_xy→(xy)；drag→(frm,to)；模板点击步→(xy兜底/可选)"""
    out = []
    for s in flow.load_flow():
        n = s.get("name", "?")
        if s.get("act") == "drag":
            out.append((n, "frm", n + " · 拖动起点"))
            out.append((n, "to", n + " · 拖动终点(最大人数端)"))
        elif s.get("act") == "click_xy":
            out.append((n, "xy", n + " · 点击点"))
    return out


def pos_to_ratio(px, py, scale, imgw, imgh):
    """画布像素坐标 → 窗口比例坐标（含越界钳制）"""
    ix = int(px / max(0.1, scale)); iy = int(py / max(0.1, scale))
    ix = max(0, min(imgw - 1, ix)); iy = max(0, min(imgh - 1, iy))
    return [round(ix / imgw, 4), round(iy / imgh, 4)]


class CoordView(QLabel):                     # 画布：显示快照并捕获单次点击
    def __init__(self, on_pick):
        super().__init__(); self.on_pick = on_pick
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.setStyleSheet("background:#222;color:#999")
        self.px = None; self.scale = 1.0; self.armed = False; self.armed_at = 0.0
        self.imgw = self.imgh = 0

    def set_snapshot(self, img):
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]; self.imgw, self.imgh = w, h
        self.scale = min(1.0, 860 / w)
        self.px = QPixmap.fromImage(QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy())
        self.setPixmap(self.px); self.setFixedSize(int(w * self.scale), int(h * self.scale))

    def arm(self):
        self.armed = True; self.armed_at = time.time()

    def disarm(self):
        self.armed = False

    def mousePressEvent(self, e):
        if not self.armed or self.px is None: return
        if time.time() - self.armed_at < 0.3: return          # 防抖：进入捕获后的瞬时点击忽略
        self.armed = False                                     # 单次触发：捕获一次后自动退出等待态
        self.on_pick(pos_to_ratio(e.pos().x(), e.pos().y(), self.scale, self.imgw, self.imgh))

    def keyPressEvent(self, e):                                # Esc 取消捕获
        if e.key() == Qt.Key_Escape and self.armed:
            self.armed = False; self.on_pick(None)


class CoordCfgWin(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("坐标配置（独立窗口）"); self.resize(900, 800)
        self.hw = None; self.cur = None                        # 当前配置项 (step, slot)
        root = QVBoxLayout(self); root.setSpacing(6)
        top = QHBoxLayout()
        self.win_box = QComboBox(); b_rf = QPushButton("刷新窗口"); b_sn = QPushButton("抓取画面")
        b_rf.clicked.connect(self.reload_targets); b_sn.clicked.connect(self.do_snap)
        for w in (QLabel("游戏窗口:"), self.win_box, b_rf, b_sn): top.addWidget(w)
        top.addStretch(1); root.addLayout(top)
        self.view = CoordView(self._on_pick); root.addWidget(self.view)
        bar = QHBoxLayout()
        self.cur_lb = QLabel("当前项：未选择"); self.cur_lb.setStyleSheet("color:#3C4350;font-weight:600;")
        self.b_pick = QPushButton("更换坐标"); self.b_pick.clicked.connect(self.do_pick)
        self.b_pick.setEnabled(False)
        self.b_rst = QPushButton("重置当前项"); self.b_rst.clicked.connect(self.do_reset)
        bar.addWidget(self.cur_lb, 1); bar.addWidget(self.b_pick); bar.addWidget(self.b_rst)
        root.addLayout(bar)
        self.status = QLabel("① 选窗口→抓取画面  ② 在下方清单选择要配置的操作  ③ 点[更换坐标]后，点击画布上的目标位置（仅捕获一次，Esc取消）")
        self.status.setStyleSheet("color:#B08A5A;"); self.status.setWordWrap(True); root.addWidget(self.status)
        self.list = QListWidget(); self.list.currentItemChanged.connect(self._sel)
        root.addWidget(self.list, 1)
        self.reload_targets(); self.reload_list()

    def reload_targets(self):
        self.win_box.clear(); self.tgs = capture.targets()
        self.win_box.addItems([n for n, _ in self.tgs]); self.hw = self.tgs[self.win_box.currentIndex()][1] if self.tgs else None

    def reload_list(self):
        self.list.clear(); self.ov = load_overrides(); self.slots = slots_from_flow()
        for st, slot, disp in self.slots:
            cur = (self.ov.get(st) or {}).get(slot)
            txt = "%s   当前: %s" % (disp, ("%.3f,%.3f" % (cur[0], cur[1])) if cur else "默认(flow.json)")
            it = QListWidgetItem(txt); it.setData(Qt.UserRole, (st, slot)); self.list.addItem(it)

    def _sel(self, it, _):
        if not it: return
        self.cur = it.data(Qt.UserRole)
        self.cur_lb.setText("当前项：" + self.cur[0] + " · " + self.cur[1]); self.b_pick.setEnabled(True)

    def do_snap(self):
        self.hw = self.tgs[self.win_box.currentIndex()][1] if self.tgs else None
        if not self.hw: self.status.setText("无候选窗口，先启动游戏"); return
        img = capture.snap(self.hw, True)
        if img is None: self.status.setText("抓图失败（窗口失效）"); return
        self.view.set_snapshot(img); self.status.setText("画面已抓取：选择配置项后点[更换坐标]，再点击画布上的目标位置")

    def do_pick(self):
        if not self.cur: return
        if self.view.px is None: self.status.setText("请先[抓取画面]"); return
        self.view.arm(); self.status.setText("捕获等待中：请点击画布上的目标位置（仅一次；Esc取消）")

    def _on_pick(self, ratio):                                  # 捕获回调（None=取消）
        if ratio is None: self.status.setText("已取消捕获"); return
        st, slot = self.cur
        self.ov.setdefault(st, {})[slot] = ratio
        save_overrides(self.ov)                                 # 持久化
        self.status.setText("已保存：%s · %s = (%.4f, %.4f)（已写入 config.json，可随时修改/重置）" % (st, slot, ratio[0], ratio[1]))
        self.reload_list()

    def do_reset(self):
        if not self.cur: return
        st, slot = self.cur
        if st in self.ov and slot in self.ov[st]:
            self.ov[st].pop(slot)
            if not self.ov[st]: self.ov.pop(st)
            save_overrides(self.ov); self.status.setText("已重置：%s · %s → 恢复默认" % (st, slot)); self.reload_list()
        else:
            self.status.setText("该项当前就是默认值，无需重置")