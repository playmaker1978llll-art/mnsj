# -*- coding: utf-8 -*-
"""模板采集器：抓沙盒游戏窗口快照(mss实测最可靠)→框选→存模板/测试匹配。供 v0.2 流程引擎使用。"""
import os, cv2, time, threading
import core, match
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox, QListWidget, QRubberBand)
from PySide6.QtCore import Qt, QRect, QPoint, QSize, QTimer
from PySide6.QtGui import QPixmap, QImage

import sys
BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
TPL_DIR = os.path.join(BASE, "templates")
_SNAP_LK = threading.Lock()                   # 进程内互斥：抓帧期间的置顶状态不得被并发切换/覆盖（防多线程抓帧互相污染）
NAMES = ["进入游戏", "广告关闭X", "联机大厅", "联机房间", "创建按钮", "创建沙盒房间", "地图选择", "人数滑块右端",
         "标签入口", "添加标签", "多人生成", "快建房", "标签确定", "房间创建", "招募", "沙盒联机", "互动UI", "钟表"]
os.makedirs(TPL_DIR, exist_ok=True)


def snap(hwnd, fg=True):                      # 抓窗口画面：临时置顶(TOPMOST)保证不被遮挡→mss→恢复
    with _SNAP_LK:
        r = core.win_rect(hwnd)
        if not r or r[2] < 100 or r[3] < 100: return None   # 句柄失效(0尺寸)保护：返回None，绝不让mss抛ScreenShotError
        if fg:
            try: core._u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0011)  # TOPMOST|NOMOVE|NOSIZE
            except Exception: pass
            time.sleep(0.3)
        img = match.grab(r)
        if fg:
            try: core._u.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0011)  # 取消置顶
            except Exception: pass
        return img


def targets():                                # 运行中沙盒的候选窗口 [(显示名, hwnd)]
    out = []
    for box in core.boxes():
        for p in core.pids(box):
            for h in core.hwnds_of(p):
                r = core.win_rect(h)
                if r[2] * r[3] > 20000: out.append((f"{box} {r[2]}x{r[3]}", h))
    return out


class CropLabel(QLabel):                      # 快照预览框：拖拽框选
    def __init__(self):
        super().__init__(); self.setMouseTracking(True)
        self._rubber = None; self._origin = QPoint(); self._sel = None; self._scale = 1.0
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)

    def set_pix(self, pm, scale): self._scale = scale; self.setPixmap(pm)

    def mousePressEvent(self, e):
        self._origin = e.pos(); self._rubber = QRubberBand(QRubberBand.Rectangle, self)
        self._rubber.setGeometry(QRect(self._origin, QSize())); self._rubber.show()

    def mouseMoveEvent(self, e): self._rubber.setGeometry(QRect(self._origin, e.pos()).normalized()) if self._rubber else None

    def mouseReleaseEvent(self, e):
        if self._rubber: self._sel = QRect(self._origin, e.pos()).normalized(); self._rubber.hide()

    def sel_rect(self):                        # 原图坐标 (x,y,w,h)
        if not self._sel: return None
        s = self._scale; r = self._sel
        return (int(r.x() / s), int(r.y() / s), int(r.width() / s), int(r.height() / s))


class CaptureWin(QWidget):
    def __init__(self, thr=0.5):
        super().__init__(); self.setWindowTitle("模板采集器 v0.2"); self.resize(820, 740)
        self.hw = None; self.screen = None; self.thr = thr
        root = QVBoxLayout(self); root.setSpacing(5)
        top = QHBoxLayout()
        self.win_box = QComboBox(); self.new_tg = QPushButton("刷新窗口")
        self.new_tg.clicked.connect(self.reload_targets)
        self.snap_btn = QPushButton("抓快照"); self.snap_btn.clicked.connect(self.do_snap)
        for w in (QLabel("窗口:"), self.win_box, self.new_tg, self.snap_btn): top.addWidget(w)
        top.addStretch(1); root.addLayout(top)
        self.view = CropLabel(); self.view.setText("点[抓快照]获取游戏画面，再按住鼠标框选要识别的元素")
        self.view.setStyleSheet("background:#222;color:#999"); root.addWidget(self.view, 1)
        opt = QHBoxLayout()
        self.name_box = QComboBox(); self.name_box.setEditable(True); self.name_box.addItems(NAMES)
        opt.addWidget(QLabel("模板名:")); opt.addWidget(self.name_box, 1)
        for t, f in (("保存所选区域", self.do_save), ("测试匹配", self.do_test)): b = QPushButton(t); b.clicked.connect(f); opt.addWidget(b)
        self.result = QLabel("-"); opt.addWidget(self.result); opt.addStretch(1)
        root.addLayout(opt)
        self.list = QListWidget(); self.list.currentTextChanged.connect(lambda _: self.do_test()); self.reload_list()
        root.addWidget(self.list, 1)
        self.reload_targets()

    def reload_targets(self):
        self.win_box.clear(); self.tgs = targets()
        self.win_box.addItems([n for n, _ in self.tgs]); self.hw = self.tgs[self.win_box.currentIndex()][1] if self.tgs else None

    def hide_grab(self, then):                 # 隐藏采集器→置顶游戏窗抓图→回调
        self.hide(); QTimer.singleShot(450, lambda: (self.show(), then()))

    def do_snap(self):
        if self.tgs: self.hw = self.tgs[self.win_box.currentIndex()][1]
        if not self.hw: self.result.setText("无候选窗口，先启动游戏"); return
        self.hide_grab(self._show_snap)

    def _show_snap(self):
        self.screen = snap(self.hw)
        if self.screen is None: self.result.setText("截图失败"); return
        img = cv2.cvtColor(self.screen, cv2.COLOR_BGR2RGB); h, w = img.shape[:2]
        scale = min(1.0, 760 / w)
        self.view.set_pix(QPixmap.fromImage(QImage(img.data, w, h, w * 3, QImage.Format_RGB888).copy()), scale)
        self.result.setText(f"快照 {w}x{h} 就绪：框选后点保存")

    def do_save(self):
        if self.screen is None or not self.view.sel_rect(): self.result.setText("先抓快照并框选区域"); return
        x, y, w, h = self.view.sel_rect()
        if w < 5 or h < 5: self.result.setText("框选区域太小"); return
        name = self.name_box.currentText().strip() or "未命名"
        if not match.imwrite(os.path.join(TPL_DIR, name + ".png"), self.screen[y:y + h, x:x + w]):
            self.result.setText("保存失败"); return
        self.result.setText(f"已保存 templates/{name}.png ({w}x{h})"); self.reload_list()

    def do_test(self):                          # 选中模板对当前窗口实时匹配，显示分数
        name = self.list.currentItem().text() if self.list.currentItem() else ""
        if not name or not self.hw: self.result.setText("无模板或窗口"); return
        self.hide_grab(lambda: self._test(name))

    def _test(self, name):
        try:                                    # 列表项无扩展名：补 .png；任何异常只提示不崩溃（修复FileNotFoundError导致面板退出）
            p = os.path.join(TPL_DIR, name if name.lower().endswith(".png") else name + ".png")
            tpl = match.imread(p) if os.path.exists(p) else None
            if tpl is None: self.result.setText("模板缺失"); return
            r = match.find(snap(self.hw, False), tpl, self.thr)
            self.result.setText(f"{name}: {'命中 x={} y={} score={:.2f}'.format(*r) if r else '未命中(可降相似度)'}")
        except Exception as e:
            self.result.setText("测试失败：%r" % e)

    def reload_list(self):
        self.list.clear()
        self.list.addItems(sorted(f.rsplit(".", 1)[0] for f in os.listdir(TPL_DIR) if f.endswith(".png") and not f.startswith("_")))