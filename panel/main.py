# -*- coding: utf-8 -*-
"""迷你世界沙盒多开面板 v2：仪表盘风格界面（参考设计稿：浅灰底+白色圆角卡片+柔和渐变统计卡+药丸控件+右侧设置栏）。
顶部信息栏 + 左侧主区（统计卡/环境状态/沙盒控制/运行日志）+ 右侧栏（游戏与参数/快捷操作）。功能与旧版一致。"""
import json, os, sys, time, threading, queue, subprocess, ctypes, traceback
import paths, envadapt

BASE = paths.DATA_DIR                                            # 可写数据根（打包后=exe 同目录或 %APPDATA%\mnsj）
PROJ = paths.PROJ_DIR                                            # 项目根：定位 miniworldLauncher / Sandboxie-Plus
CFG = paths.data("config.json")

ENVR = envadapt.ensure(CFG)                                      # 启动即自动检测+适配（环境报告/适配日志无人值守生成）
if ENVR["run_mode"] == "unsupported": envadapt.abort_unsupported(ENVR); sys.exit(0)
try:
    import core, capture, flow, popupguard, hotkey, coordcfg, recruitfind, tasksched, orch, winsync
    from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
                                   QPushButton, QDoubleSpinBox, QCheckBox, QPlainTextEdit, QFileDialog, QFrame, QScrollArea, QMessageBox)
    from PySide6.QtCore import QTimer, Qt, Signal, QEvent
except Exception as e:                                           # 依赖缺失/损坏：给出明确提示而不是闪退
    envadapt.abort_deps(ENVR, e); sys.exit(1)

QSS = """
QWidget { font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif; font-size: 12px; }
QWidget#root { background: #E9EBEF; }
QFrame#card { background: #FFFFFF; border: 1px solid #E8EAEF; border-radius: 14px; }
QFrame#cardGray { background: #F4F5F8; border: 1px solid #ECEEF3; border-radius: 14px; }
QFrame#gradA { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FCE4EC, stop:1 #F8DFC9); border: none; border-radius: 16px; }
QFrame#gradB { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #D8F3F4, stop:1 #CFE0FB); border: none; border-radius: 16px; }
QFrame#boxrow { background: transparent; border-bottom: 1px solid #F1F3F7; }
QFrame#boxrow:hover { background: #FAFBFF; }
QLabel#drop { background: #F7F9FC; border: 2px dashed #C9D4E8; border-radius: 12px; color: #7A828E; font-size: 12px; padding: 10px; }
QLabel#drop[hot="true"] { background: #EEF3FF; border: 2px dashed #2E6BFF; color: #2E6BFF; font-weight: 600; }
QLabel { background: transparent; color: #1B1F27; }
QPushButton[pill="primary"] { background: #2E6BFF; color: #FFFFFF; border: none; border-radius: 15px; padding: 6px 20px; font-weight: 600; }
QPushButton[pill="primary"]:hover { background: #2559D6; }
QPushButton[pill="ghost"] { background: #FFFFFF; color: #3C4350; border: 1px solid #E2E6EE; border-radius: 15px; padding: 6px 20px; font-weight: 600; }
QPushButton[pill="ghost"]:hover { background: #F4F6FA; }
QPushButton[pill="soft"] { background: #F1F3F7; color: #3C4350; border: none; border-radius: 13px; padding: 5px 16px; font-weight: 600; }
QPushButton[pill="soft"]:hover { background: #E6E9F1; }
QPushButton#miniStart { background: #EEF3FF; color: #2E6BFF; border: none; border-radius: 12px; padding: 3px 16px; font-weight: 600; }
QPushButton#miniStart:hover { background: #DFE9FF; }
QPushButton#miniStop { background: #F4F5F8; color: #5A6270; border: none; border-radius: 12px; padding: 3px 16px; font-weight: 600; }
QPushButton#miniStop:hover { background: #E9ECF2; }
QLineEdit { background: #F7F8FA; border: 1px solid #E6E9EF; border-radius: 9px; padding: 5px 10px; color: #1B1F27; }
QLineEdit:focus { border: 1px solid #2E6BFF; background: #FFFFFF; }
QLineEdit#search { background: #F1F3F7; border: none; border-radius: 16px; padding: 6px 14px; color: #3C4350; }
QDoubleSpinBox { background: #F7F8FA; border: 1px solid #E6E9EF; border-radius: 9px; padding: 4px 8px; color: #1B1F27; min-width: 70px; }
QCheckBox { color: #3C4350; spacing: 6px; }
QCheckBox::indicator { width: 15px; height: 15px; border-radius: 5px; border: 1px solid #C9D1DE; background: #FFFFFF; }
QCheckBox::indicator:checked { background: #2E6BFF; border: 1px solid #2E6BFF; }
QPlainTextEdit#log { background: #FAFBFC; border: 1px solid #EDEFF3; border-radius: 10px; color: #4A5260; padding: 4px; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }
QScrollBar::handle:vertical { background: #D6DAE3; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""
W_NAME, W_ST, W_SG, W_CD, W_CN = 100, 92, 130, 92, 72   # 沙盒行各列宽度（对齐表头）


def _local_exe():                                                # 优先项目内的游戏本体（换电脑/换目录自动定位）
    cand = os.path.join(PROJ, "miniworldLauncher", "Polaris.exe")
    return cand if os.path.exists(cand) else ""


def norm_exe(p):                                                 # 游戏EXE自动修正：去引号/补.exe/回退项目内本体，防无效路径触发沙盒"启动程序失败"弹窗
    p = str(p or "").strip().strip('"')
    if p and os.path.exists(p): return p
    if p and not p.lower().endswith(".exe") and os.path.exists(p + ".exe"): return p + ".exe"
    return _local_exe() or p


DEF = {"exe_path": _local_exe(), "click_interval": 1.0, "match_confidence": 0.5,
       "room_hours": 2.0, "tile_auto": True, "tile_half": True, "auto_restart": True, "auto_flow": True, "start_timeout": 90,
       "pause_hotkey": hotkey.DEFAULT, "recruit_dx": 0, "recruit_dy": 0, "tile_shift_cm": 1.0, "auto_recruit": True,
       "ignore_boxes": ["DefaultBox"], "input_mode": "auto", "auto_pause_input": True}
cfg = DEF | (json.load(open(CFG, encoding="utf-8")) if os.path.exists(CFG) else {})
_old_exe = str(cfg.get("exe_path") or "")
cfg["exe_path"] = norm_exe(_old_exe)
if cfg["exe_path"] != _old_exe:                                  # 换电脑/写错路径→启动即自动修正并落盘
    try: json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    except OSError: pass
if cfg.get("sandboxie_dir"): core.SBIE = cfg["sandboxie_dir"]
st, logq = {}, queue.Queue()


def boxes():                                  # 沙盒名（CLI/配置解析，已过滤保留节与忽略列表）
    return [b for b in core.boxes() if b not in cfg["ignore_boxes"]]


def log(box, msg): logq.put(time.strftime("%H:%M:%S") + f" [{box}] {msg}")


for _m in ENVR.get("startup_log", []): log("环境", _m)            # 适配结论进面板日志
if cfg["exe_path"] != _old_exe: log("环境", f"游戏EXE路径已自动修正: {_old_exe or '(空)'} → {cfg['exe_path']}")


def _save_cfg_file():                        # 面板创建前的配置落盘（启动引导用；失败不阻断启动）
    try:
        json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        log("环境", "配置写入失败（本次运行内仍生效）：%r" % e); return False


def _frozen_ext_setup():                     # 打包版启动引导：只检查两个外部依赖，缺失则让用户选路径并记住
    """Sandboxie-Plus 是驱动级依赖、不能打进 exe；游戏本体属于用户资源。两者都不在 exe 内，
    所以打包版只做这两项检测：缺失时弹窗引导选择（写入 config.json，下次启动不再问），不阻断进面板。"""
    if not paths.FROZEN: return
    for _ in range(4):
        miss = envadapt.frozen_missing(cfg)
        if not (miss["sandboxie"] or miss["game"]): break
        if miss["sandboxie"]:
            d = QFileDialog.getExistingDirectory(None, "选择 Sandboxie-Plus 目录（内含 Start.exe）",
                                                 PROJ or os.path.expanduser("~"))
            if not d: break
            if not os.path.exists(os.path.join(d, "Start.exe")):
                QMessageBox.warning(None, "目录不正确", "该目录下没有 Start.exe。\n请选择 Sandboxie-Plus 的安装目录或便携目录。")
                continue
            cfg["sandboxie_dir"] = d
            try: core.SBIE = d
            except Exception: pass
            _save_cfg_file(); log("环境", "已记住 Sandboxie-Plus 目录：%s" % d)
        if miss["game"]:
            p, _ = QFileDialog.getOpenFileName(None, "选择迷你世界游戏本体（Polaris.exe）",
                                               PROJ or os.path.expanduser("~"), "游戏本体 (*.exe)")
            if not p: break
            p = norm_exe(p)
            if not os.path.exists(p):
                QMessageBox.warning(None, "文件不正确", "未找到所选文件，请重新选择 Polaris.exe。")
                continue
            cfg["exe_path"] = p
            _save_cfg_file(); log("环境", "已记住游戏本体路径：%s" % p)
    miss = envadapt.frozen_missing(cfg)
    names = [n for n, k in (("Sandboxie-Plus（Start.exe）", "sandboxie"), ("游戏本体（Polaris.exe）", "game")) if miss[k]]
    if names:
        QMessageBox.information(None, "仍缺少外部依赖",
            "仍缺少：\n· " + "\n· ".join(names) +
            "\n\n可先进入面板再补：\n· 游戏本体：把 Polaris.exe 拖到「游戏与参数」拖拽区，或点「浏览」\n"
            "· Sandboxie-Plus：把它放在 exe 同级目录，或在面板日志提示的数据目录里改 config.json 的 sandboxie_dir\n\n"
            "说明：沙盒依赖 Sandboxie 的驱动与服务，无法打进 exe，需要单独安装。")
    else:
        cfg["run_mode"] = "full"; ENVR["run_mode"] = "full"; _save_cfg_file()
        log("环境", "外部依赖已就绪：Sandboxie-Plus 与游戏本体均已定位（路径已记住）")


def lnk_target(p):                            # 快捷方式解析真实 exe 路径（解析失败按原路径处理，绝不因此崩溃）
    if not str(p).lower().endswith(".lnk"): return p
    try:
        import win32com.client
        return win32com.client.Dispatch("WScript.Shell").CreateShortcut(p).Targetpath or p
    except Exception as e:
        log("面板", f"快捷方式解析失败（按原路径处理）: {e}"); return p


def new_box(): return {"on": False, "state": "已停止", "stage": "-", "deadline": 0, "restarts": 0, "hw": None}


def worker(box):                              # 每沙盒常驻守护线程（循环体在 flow.box_worker，与自测复用）
    flow.box_worker(box, st[box], lambda: cfg, log)


class DropZone(QLabel):                       # 专用拖拽区：拖入游戏本体即触发一键换版本管线（高亮反馈）
    dropped = Signal(list)
    entered = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("drop"); self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignCenter); self.setWordWrap(True); self.setMinimumHeight(76)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls(): e.acceptProposedAction(); self.entered.emit(True)
        else: e.ignore()

    def dragLeaveEvent(self, e): self.entered.emit(False)

    def dropEvent(self, e):
        self.entered.emit(False)
        self.dropped.emit([u.toLocalFile() for u in e.mimeData().urls()])
        e.acceptProposedAction()


class Panel(QWidget):
    hk_sig = Signal(bool)                        # 快捷键状态跨线程通知（监听线程 emit → UI线程槽，无延迟刷新药丸）

    def __init__(self):
        super().__init__()
        self.setObjectName("root"); self.setWindowTitle("迷你世界沙盒多开面板")
        self.resize(1220, 1000); self.setMinimumSize(1080, 700)
        self.setAcceptDrops(True); self._tick = 0; self._capturing = False; self.setStyleSheet(QSS)
        self.hk_sig.connect(self._hk_apply)
        root = QVBoxLayout(self); root.setContentsMargins(22, 18, 22, 20); root.setSpacing(14)
        root.addLayout(self._header())
        body = QHBoxLayout(); body.setSpacing(14)
        left = QVBoxLayout(); left.setSpacing(14)
        left.addLayout(self._stats_row())
        left.addWidget(self._env_card())
        left.addWidget(self._boxes_card(), 1)
        left.addWidget(self._log_card())
        right = QVBoxLayout(); right.setSpacing(14)
        right.addWidget(self._settings_card())
        right.addWidget(self._quick_card())
        right.addStretch(1)
        rw = QWidget(); rw.setFixedWidth(370); rw.setLayout(right)
        rsa = QScrollArea(); rsa.setWidgetResizable(True); rsa.setFrameShape(QFrame.NoFrame)   # 右侧栏可滚动：参数增多不被压缩
        rsa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); rsa.setFixedWidth(386); rsa.setWidget(rw)
        body.addLayout(left, 1); body.addWidget(rsa)
        root.addLayout(body, 1)
        self._fill_env()
        [self._add_box(b) for b in boxes()]
        self._sync_game_meta()
        self.timer = QTimer(self); self.timer.timeout.connect(self.refresh); self.timer.start(500)
        x, y, _, _ = core.workspace(); self.move(x + 40, y + 40)   # 面板显示在副屏（无副屏则主屏）
        self._hotkey(); self.refresh()
        log("面板", "自动化输入方式：%s（auto=优先向游戏窗口发鼠标消息，不动物理光标；游戏不响应时自动降级物理点击并还原光标）"
            % str(cfg.get("input_mode") or "auto"))
        popupguard.start(log)                    # 默认随程序启动生效：自动关闭沙盒「文件恢复」弹窗（非侵入式监听）
        tasksched.bind(lambda: dict(st), steps_n=len(flow.load_flow()))   # 多窗口调度：每秒追踪全部窗口进度/阶段/光标占用
        tasksched.start()                        # 优先级排序/防抖动/死锁保护；调整日志见数据目录下的 _sched.log
        orch.bind(lambda: dict(st), log=log)     # 多窗口执行编排：阻塞等待全部窗口完成流程并稳定进入招募阶段
        orch.start()                             # 全体就绪后按遍历顺序轮流切换窗口点击招募UI；日志见数据目录下的 _orch.log

    # ---------- 顶部信息栏 ----------
    def _header(self):
        row = QHBoxLayout(); row.setSpacing(12)
        ic = QLabel("迷"); ic.setFixedSize(44, 44); ic.setAlignment(Qt.AlignCenter)
        ic.setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #4F86FF,stop:1 #2E6BFF);"
                         "color:#fff;border-radius:22px;font-size:18px;font-weight:700;")
        tv = QVBoxLayout(); tv.setSpacing(0)
        t1 = QLabel("迷你世界沙盒多开"); t1.setStyleSheet("font-size:17px;font-weight:700;")
        t2 = QLabel("Sandbox 多开总控 · 环境自动适配已完成"); t2.setStyleSheet("color:#8A9099;font-size:11px;")
        tv.addWidget(t1); tv.addWidget(t2)
        self.hk_pill = QLabel(); self.hk_pill.setToolTip("全局快捷键状态：触发暂停键即释放/恢复光标控制（默认 F9，可在右侧修改）")
        self.search = QLineEdit(); self.search.setObjectName("search"); self.search.setPlaceholderText("筛选沙盒…")
        self.search.setFixedWidth(230); self.search.textChanged.connect(self._filter)
        rf = QPushButton("↻"); rf.setFixedSize(36, 36); rf.setToolTip("刷新沙盒列表（同步 SandMan 增删的沙盒）")
        rf.setStyleSheet("QPushButton{background:#FFFFFF;border:1px solid #E8EAEF;border-radius:18px;color:#3C4350;font-size:15px;}"
                         "QPushButton:hover{background:#F4F6FA;}")
        rf.clicked.connect(self.recount)
        row.addWidget(ic); row.addLayout(tv); row.addStretch(1); row.addWidget(self.hk_pill); row.addWidget(self.search); row.addWidget(rf)
        return row

    # ---------- 统计卡（渐变，参考设计稿）----------
    def _stat_card(self, obj, title, num, sub):
        f = QFrame(); f.setObjectName(obj); f.setFixedHeight(124)
        v = QVBoxLayout(f); v.setContentsMargins(20, 14, 20, 14); v.setSpacing(2)
        t = QLabel(title); t.setStyleSheet("color:#4A5260;font-size:12px;font-weight:600;")
        n = QLabel(num); n.setStyleSheet("font-size:30px;font-weight:800;color:#1B1F27;")
        s = QLabel(sub); s.setStyleSheet("color:#6B7280;font-size:11px;")
        v.addWidget(t); v.addStretch(1); v.addWidget(n); v.addWidget(s)
        return f, n

    def _stats_row(self):
        h = QHBoxLayout(); h.setSpacing(14)
        self.card_run, self.num_run = self._stat_card("gradA", "运行中的沙盒", "0/0", "当前多开运行状态")
        self.card_max, self.num_max = self._stat_card("gradB", "建议最大沙盒", str(cfg.get("max_boxes") or "-"), "按内存与 CPU 自动推荐")
        h.addWidget(self.card_run, 1); h.addWidget(self.card_max, 1)
        return h

    def _fill_env(self):                       # 环境状态卡内容：引擎版本/报告路径/最近提醒
        try: ver = ".".join(map(str, core._ver(os.path.join(core.sbie_home(), "Start.exe")) or []))
        except Exception: ver = ""
        self.env_sub.setText("沙盒引擎 %s · 检测报告 _env_report.txt · 适配日志 _env_adapt.log（均在数据目录）" % (ver or "未知"))
        for txt, color in (("SbieSvc 运行中", "#2FB344"), ("运行模式 " + {"full": "完整多开", "limited": "受限"}.get(ENVR.get("run_mode"), ENVR.get("run_mode", "")), "#2E6BFF")):
            lb = QLabel(txt); lb.setStyleSheet("background:#FFFFFF;color:%s;border:1px solid #E8EAEF;border-radius:12px;padding:3px 12px;font-size:11px;font-weight:600;" % color)
            self.env_badges.addWidget(lb)

    def _env_card(self):
        f = QFrame(); f.setObjectName("cardGray")
        h = QHBoxLayout(f); h.setContentsMargins(18, 12, 18, 12); h.setSpacing(10)
        v = QVBoxLayout(); v.setSpacing(1)
        t = QLabel("环境状态"); t.setStyleSheet("font-weight:700;font-size:13px;")
        self.env_sub = QLabel("检测中…"); self.env_sub.setStyleSheet("color:#8A9099;font-size:11px;")
        v.addWidget(t); v.addWidget(self.env_sub)
        h.addLayout(v); h.addStretch(1)
        self.env_badges = QHBoxLayout(); self.env_badges.setSpacing(6); h.addLayout(self.env_badges)
        return f

    # ---------- 沙盒控制卡 ----------
    def _boxes_card(self):
        f = QFrame(); f.setObjectName("card")
        v = QVBoxLayout(f); v.setContentsMargins(18, 14, 18, 14); v.setSpacing(8)
        head = QHBoxLayout()
        tv = QVBoxLayout(); tv.setSpacing(1)
        t = QLabel("沙盒控制"); t.setStyleSheet("font-weight:700;font-size:14px;")
        self.bx_sub = QLabel("共 %d 个沙盒 · 逐行启动/停止，状态与倒计时实时刷新" % len(boxes())); self.bx_sub.setStyleSheet("color:#8A9099;font-size:11px;")
        tv.addWidget(t); tv.addWidget(self.bx_sub)
        head.addLayout(tv); head.addStretch(1)
        b_all = QPushButton("全部启动"); b_all.setProperty("pill", "primary"); b_all.clicked.connect(lambda: [self.start_box(b) for b in st])
        b_stop = QPushButton("全部停止"); b_stop.setProperty("pill", "ghost"); b_stop.clicked.connect(lambda: [self.stop_box(b) for b in st])
        head.addWidget(b_all); head.addWidget(b_stop); v.addLayout(head)
        cols = QHBoxLayout(); cols.setContentsMargins(6, 0, 6, 0); cols.setSpacing(0)
        for txt, w in (("沙盒名", W_NAME), ("状态", W_ST), ("阶段", W_SG), ("倒计时", W_CD), ("重启", W_CN)):
            lb = QLabel(txt); lb.setStyleSheet("color:#9AA1AC;font-size:11px;"); lb.setFixedWidth(w); cols.addWidget(lb)
        cols.addStretch(1)
        for x in ("操作",): lb = QLabel(x); lb.setStyleSheet("color:#9AA1AC;font-size:11px;"); lb.setFixedWidth(120); cols.addWidget(lb)
        v.addLayout(cols)
        self.rows_box = QVBoxLayout(); self.rows_box.setSpacing(2)
        inner = QWidget(); inner.setStyleSheet("background:transparent;"); inner.setLayout(self.rows_box)
        sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame); sa.setWidget(inner)
        v.addWidget(sa, 1)
        return f

    def _add_box(self, box):                   # 动态插入沙盒行
        st[box] = new_box(); st[box]["row"] = self._box_row(box); self.rows_box.addWidget(st[box]["row"])

    def _box_row(self, box):                   # 每沙盒一行：名称/状态灯/阶段/倒计时/重启次数/启动停止
        w = QFrame(); w.setObjectName("boxrow")
        h = QHBoxLayout(w); h.setContentsMargins(6, 6, 6, 6); h.setSpacing(0)
        b = st[box]
        b["lbl"] = QLabel(box); b["lbl"].setStyleSheet("font-weight:600;"); b["lbl"].setFixedWidth(W_NAME)
        b["st"] = QLabel("● 已停止"); b["st"].setFixedWidth(W_ST)
        b["sg"] = QLabel("-"); b["sg"].setFixedWidth(W_SG); b["sg"].setStyleSheet("color:#5A6270;")
        b["cd"] = QLabel("--:--:--"); b["cd"].setFixedWidth(W_CD); b["cd"].setStyleSheet("color:#5A6270;")
        b["cn"] = QLabel("重启0次"); b["cn"].setFixedWidth(W_CN); b["cn"].setStyleSheet("color:#9AA1AC;")
        b1 = QPushButton("启动"); b1.setObjectName("miniStart"); b1.clicked.connect(lambda _, x=box: self.start_box(x))
        b2 = QPushButton("停止"); b2.setObjectName("miniStop"); b2.clicked.connect(lambda _, x=box: self.stop_box(x))
        for wd in (b["lbl"], b["st"], b["sg"], b["cd"], b["cn"]): h.addWidget(wd)
        h.addStretch(1)
        h.addWidget(b1); h.addSpacing(6); h.addWidget(b2)
        return w

    def _filter(self, text):                   # 顶部搜索：按名称筛选沙盒行
        kw = (text or "").strip().lower()
        for box, b in st.items():
            if b.get("row"): b["row"].setVisible(kw in box.lower())

    # ---------- 右侧：游戏与参数 ----------
    def _field(self, txt):
        lb = QLabel(txt); lb.setStyleSheet("color:#6B7280;font-size:12px;"); return lb

    def _spin(self, key, lo, hi, step, dec, tip=""):
        w = QDoubleSpinBox(); w.setRange(lo, hi); w.setSingleStep(step); w.setDecimals(dec); w.setValue(cfg.get(key, 0) or 0)
        if tip: w.setToolTip(tip)
        w.valueChanged.connect(lambda v, k=key, d=dec: (cfg.__setitem__(k, int(v) if d == 0 else v), self.save_cfg()))
        return w

    def _settings_card(self):
        f = QFrame(); f.setObjectName("card")
        v = QVBoxLayout(f); v.setContentsMargins(18, 14, 18, 16); v.setSpacing(8)
        t = QLabel("游戏与参数"); t.setStyleSheet("font-weight:700;font-size:14px;")
        s = QLabel("修改即时生效并自动保存"); s.setStyleSheet("color:#8A9099;font-size:11px;")
        v.addWidget(t); v.addWidget(s); v.addSpacing(2)
        v.addWidget(self._field("游戏本体（拖入即换版本）"))
        self.drop = DropZone(self)                               # 一键换版本：拖入 exe/快捷方式/文件夹 → 自动校验/适配/写配置
        self.drop.dropped.connect(self._apply_game)
        self.drop.entered.connect(self._drop_hot)
        v.addWidget(self.drop)
        row = QHBoxLayout(); row.setSpacing(8)
        self.exe_edit = QLineEdit(cfg["exe_path"]); self.exe_edit.setCursorPosition(0)
        self.exe_edit.setToolTip("当前游戏本体路径（也可手填后回车，自动走同一套校验管线）")
        self.exe_edit.editingFinished.connect(self._apply_from_field)
        br = QPushButton("浏览"); br.setProperty("pill", "soft"); br.clicked.connect(self._browse)
        row.addWidget(self.exe_edit, 1); row.addWidget(br); v.addLayout(row)
        grid = QGridLayout(); grid.setHorizontalSpacing(10); grid.setVerticalSpacing(8)
        for i, (txt, key, lo, hi, step, dec) in enumerate((
                ("点击间隔(秒)", "click_interval", .2, 60, .1, 1), ("匹配相似度", "match_confidence", .1, .99, .05, 2),
                ("倒计时(小时)", "room_hours", .1, 48, .5, 1))):
            grid.addWidget(self._field(txt), i, 0); grid.addWidget(self._spin(key, lo, hi, step, dec), i, 1)
        TIP_OFF = "招募点击坐标偏移：在识别到的招募图标中心上额外偏移，正X向右、正Y向下；调整后立即生效（无需重启）"
        i = grid.rowCount()                        # 招募点击偏移：手动微调挂机阶段每秒点击位置（±300px，整数）
        for k, txt in (("recruit_dx", "招募偏移 X(px)"), ("recruit_dy", "招募偏移 Y(px)")):
            grid.addWidget(self._field(txt), i, 0); grid.addWidget(self._spin(k, -300, 300, 1, 0, TIP_OFF), i, 1); i += 1
        TIP_SIZE = ("游戏窗口尺寸（像素）：「挂机窗口」=窗口出现后立即缩放并排列所用的尺寸（流程阶段同用）；"
                    "「流程窗口」尺寸保留兼容。点[应用窗口尺寸]可对运行中窗口立即重排")
        self.size_spins = {}                       # 窗口尺寸工具：流程窗/挂机窗 宽×高（即时保存，重启自动加载）
        for txt, kw, kh, lw, hw, lh, hh in (("流程窗口", "win_w", "win_h", 800, 2560, 600, 2160),
                                            ("挂机窗口", "afk_w", "afk_h", 400, 1280, 200, 1080)):
            cell = QWidget(); hb = QHBoxLayout(cell); hb.setContentsMargins(0, 0, 0, 0); hb.setSpacing(4)
            self.size_spins[kw] = self._spin(kw, lw, hw, 10, 0, TIP_SIZE)
            self.size_spins[kh] = self._spin(kh, lh, hh, 10, 0, TIP_SIZE)
            hb.addWidget(self.size_spins[kw]); hb.addWidget(QLabel("×")); hb.addWidget(self.size_spins[kh])
            grid.addWidget(self._field(txt), i, 0); grid.addWidget(cell, i, 1); i += 1
        v.addLayout(grid)
        hint = QLabel("提示：游戏窗口一出现即按「挂机窗口」尺寸缩放并立即排列（右下角起、从右到左、从下到上，按出现顺序）；"
                      "流程阶段同用该尺寸。修改尺寸后建议重采招募模板")
        hint.setStyleSheet("color:#B08A5A;font-size:11px;"); hint.setWordWrap(True); v.addWidget(hint)
        grid2 = QGridLayout(); grid2.setHorizontalSpacing(10); grid2.setVerticalSpacing(6)
        for i, (key, txt) in enumerate((("tile_auto", "自动平铺"), ("tile_half", "缩小一半"), ("auto_restart", "闪退自动重启"),
                                        ("auto_flow", "自动流程"), ("auto_recruit", "自动招募"),
                                        ("auto_pause_input", "用户操作自动暂停"))):
            c = QCheckBox(txt); c.setChecked(bool(cfg.get(key)))
            if key == "auto_pause_input":
                c.setToolTip("开启后：检测到真实鼠标/键盘操作（非本程序模拟）立即暂停全部自动化并释放光标，"
                             "按暂停快捷键恢复；关闭则只受暂停快捷键控制")
            c.toggled.connect(lambda val, k=key: self._on_opt(k, val))
            grid2.addWidget(c, i // 2, i % 2)
        v.addLayout(grid2)
        v.addSpacing(4)
        hkr = QHBoxLayout(); hkr.setSpacing(8)         # 暂停快捷键：捕获修改 + 一键恢复默认（冲突检测后仍可保存）
        hkr.addWidget(self._field("暂停快捷键"))
        self.hk_btn = QPushButton(hotkey.current_disp()); self.hk_btn.setProperty("pill", "soft")
        self.hk_btn.setToolTip("点击后按下新组合完成修改（F1-F24/字母/数字 + Ctrl/Alt/Shift/Win，Esc 取消）")
        self.hk_btn.clicked.connect(self._hk_capture)
        b_rs = QPushButton("恢复默认"); b_rs.setProperty("pill", "soft"); b_rs.setToolTip("一键恢复默认快捷键 F9")
        b_rs.clicked.connect(self._hk_reset)
        hkr.addWidget(self.hk_btn, 1); hkr.addWidget(b_rs)
        v.addLayout(hkr)
        return f

    # ---------- 右侧：快捷操作 ----------
    def _quick_card(self):
        f = QFrame(); f.setObjectName("card")
        v = QVBoxLayout(f); v.setContentsMargins(18, 14, 18, 16); v.setSpacing(10)
        t = QLabel("快捷操作"); t.setStyleSheet("font-weight:700;font-size:14px;")
        self.quick_sub = QLabel("常用动作一键执行 · %s 全局急停 · %s 暂停/唤醒" %
                                (str(cfg.get("stop_hotkey", "f8")).upper(), hotkey.current_disp()))
        self.quick_sub.setStyleSheet("color:#8A9099;font-size:11px;")
        v.addWidget(t); v.addWidget(self.quick_sub); v.addSpacing(2)
        for txt, fn, stl in (("刷新沙盒列表", self.recount, "ghost"), ("应用窗口尺寸", self.apply_sizes, "ghost"),
                             ("坐标配置", self.open_coord, "ghost"), ("招募识别", self.open_rfind, "ghost"),
                             ("窗口同步", self.open_winsync, "ghost"), ("平铺挂机窗口", self.do_tile, "ghost"),
                             ("模板采集器", self.open_capture, "ghost")):
            b = QPushButton(txt); b.setProperty("pill", stl); b.setMinimumHeight(30); b.clicked.connect(fn); v.addWidget(b)
        return f

    # ---------- 一键换版本管线（拖入即完成，无弹窗零步骤）----------
    def _repolish(self, w): w.style().unpolish(w); w.style().polish(w)

    def _drop_hot(self, on):                   # 拖拽悬停高亮反馈
        self.drop.setProperty("hot", bool(on)); self._repolish(self.drop)

    def _resolve_game(self, raw):              # 拖入项→游戏EXE：快捷方式解目标；文件夹自动找 Polaris.exe；漏后缀自动补全
        p = os.path.abspath(str(raw or "").strip().strip('"'))
        if p.lower().endswith(".lnk"): p = os.path.abspath(lnk_target(p))
        if os.path.isfile(p): return p
        if not p.lower().endswith(".exe") and os.path.isfile(p + ".exe"): return p + ".exe"
        if os.path.isdir(p):
            cands = [os.path.join(p, "Polaris.exe"), os.path.join(p, "miniworldLauncher", "Polaris.exe")]
            try: cands += [os.path.join(p, d, "Polaris.exe") for d in os.listdir(p) if os.path.isdir(os.path.join(p, d))]
            except OSError: pass
            for c in cands:
                if os.path.isfile(c): return c
        return ""

    def _is_game_exe(self, p):                 # 识别与校验：PE结构 + 文件名/同目录特征，拖错文件绝不改配置
        try:
            with open(p, "rb") as f: h = f.read(64)
            if h[:2] != b"MZ" or len(h) < 64: return False
            off = int.from_bytes(h[0x3C:0x40], "little")
            with open(p, "rb") as f: f.seek(off); sig = f.read(4)
            if sig != b"PE\0\0": return False
        except OSError: return False
        return os.path.basename(p).lower() == "polaris.exe" or os.path.exists(os.path.join(os.path.dirname(p), "PolarisBase.dll"))

    def _apply_game(self, paths):              # 极简换版本：定位→校验→版本识别→路径匹配→写配置→界面反馈
        if isinstance(paths, str): paths = [paths]
        for raw in paths or []:
            p = self._resolve_game(raw)
            if not p: log("换版本", f"未识别到游戏程序（支持 Polaris.exe / 快捷方式 / 含游戏的文件夹）：{raw}"); continue
            if not self._is_game_exe(p): log("换版本", f"文件校验未通过（非迷你世界游戏本体）：{p}"); continue
            ver = ".".join(map(str, core._ver(p) or [])) or "未知"
            old_p, old_v = str(cfg.get("exe_path") or ""), str(cfg.get("game_version") or "未知")
            same = os.path.normcase(p) == os.path.normcase(old_p)
            if same and ver == old_v: log("换版本", f"当前已是该版本（{ver}），无需切换"); return True
            cfg["exe_path"], cfg["game_version"] = p, ver
            self.exe_edit.setText(p); self.exe_edit.setCursorPosition(0); self.save_cfg(); self._update_game_label()
            log("换版本", (f"已识别游戏版本：{ver}（路径一致，仅补录版本信息）" if old_v == "未知" else f"检测到同路径新版本：{old_v} → {ver}") if same
                          else (f"游戏路径已切换（版本 {ver}）" if ver == old_v else f"游戏版本切换完成：{old_v} → {ver}"))
            log("换版本", f"路径已自动匹配并写入配置：{p}")
            if not os.path.exists(os.path.join(os.path.dirname(p), "PolarisBase.dll")):
                log("换版本", "提醒：该目录未发现 PolarisBase.dll，若启动失败请把新版文件夹整体拖入")
            if any(b["on"] for b in st.values()): log("换版本", "正在运行的沙盒将在下次启动时使用新版本")
            return True
        return False

    def _apply_from_field(self):               # 手填路径：同一条管线；校验失败自动回退原值（不弹窗）
        t = self.exe_edit.text().strip()
        if os.path.normcase(t) == os.path.normcase(str(cfg.get("exe_path") or "")): return
        if not self._apply_game([t]):
            self.exe_edit.setText(cfg.get("exe_path") or ""); self.exe_edit.setCursorPosition(0)

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "选择游戏本体", cfg.get("exe_path") or PROJ, "程序 (*.exe *.lnk)")
        if p: self._apply_game([p])

    def _update_game_label(self):              # 拖拽区状态：当前版本 + 零学习提示
        p = str(cfg.get("exe_path") or ""); ver = str(cfg.get("game_version") or "")
        if not ver and p and os.path.exists(p): ver = ".".join(map(str, core._ver(p) or [])) or "未知"
        self.drop.setText("拖入游戏本体文件，自动完成版本切换\n当前版本 %s · %s（已校验）" % (ver or "未设置", os.path.basename(p) or "未选择"))

    def _sync_game_meta(self):                 # 启动时同步版本元信息（界面/日志展示用）
        p = str(cfg.get("exe_path") or "")
        if p and os.path.exists(p):
            v = ".".join(map(str, core._ver(p) or [])) or "未知"
            if str(cfg.get("game_version") or "") != v: cfg["game_version"] = v; self.save_cfg()
        self._update_game_label()

    # ---------- 运行日志 ----------
    def _log_card(self):
        f = QFrame(); f.setObjectName("card")
        v = QVBoxLayout(f); v.setContentsMargins(18, 12, 18, 14); v.setSpacing(6)
        h = QHBoxLayout(); h.setSpacing(8)
        t = QLabel("运行日志"); t.setStyleSheet("font-weight:700;font-size:14px;")
        s = QLabel("记录启动/重启/识别/环境事件"); s.setStyleSheet("color:#8A9099;font-size:11px;")
        h.addWidget(t); h.addWidget(s); h.addStretch(1); v.addLayout(h)
        self.log_view = QPlainTextEdit(); self.log_view.setObjectName("log"); self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(112)
        v.addWidget(self.log_view)
        return f

    # ---------- 交互逻辑（与原版一致）----------
    def _on_opt(self, key, val):               # 设置区开关：写配置 + 立即生效（用户接管开关需同步到快捷键模块）
        cfg[key] = val; self.save_cfg()
        if key == "auto_pause_input":
            try:
                hotkey.set_takeover(enabled=bool(val), busy=lambda: any(b["on"] for b in st.values()))
                log("面板", "用户操作自动暂停：%s（检测到真实鼠标/键盘操作即暂停，按 %s 恢复）"
                    % ("已开启" if val else "已关闭", hotkey.current_disp().upper()))
            except Exception as e:
                log("面板", "用户接管开关同步异常（已捕获）：%r" % e)

    # ---------- 全局快捷键（hotkey 模块：暂停键 暂停/唤醒 + F8 急停，共用单一监听，后台/最小化均生效）----------
    def _hotkey(self):
        try:                                   # 快捷键初始化整体兜底：任何异常都不得中断面板启动（历史上此处曾因异常导致启动即退出）
            hotkey.load(cfg.get("pause_hotkey"))   # 启动自动加载配置（无效自动回退默认 F9）

            def stop_all():                        # 急停回调（保留原行为：按下立即停全部沙盒）
                try:
                    log("面板", "快捷键 %s 急停触发" % str(cfg.get("stop_hotkey", "f8")).upper())
                    [self.stop_box(b) for b in list(st)]
                except Exception as e:
                    log("面板", "急停执行异常（已捕获）：%r" % e)

            ok = hotkey.start(persist=lambda c: (cfg.__setitem__("pause_hotkey", c), self.save_cfg()),
                              state_cb=self.hk_sig.emit, log=log,
                              stop_combo=cfg.get("stop_hotkey", "f8"), stop_cb=stop_all)
            hotkey.set_takeover(enabled=bool(cfg.get("auto_pause_input", True)),
                                busy=lambda: any(b["on"] for b in st.values()))   # 接管检测：仅自动化在跑时判定
            self._hk_refresh_btn()
            log("面板", "快捷键已就绪：%s 暂停/唤醒 · %s 全局急停（系统级热键 + 钩子兜底双通道，面板失焦/最小化/光标不在面板均生效）"
                % (hotkey.current_disp(), str(cfg.get("stop_hotkey", "f8")).upper()) if ok else
                "快捷键启动异常（系统级热键与钩子均不可用），界面配置仍可保存")
            log("面板", "用户操作自动暂停：%s；退出面板时会自动注销系统热键（不残留占用）"
                % ("已开启" if cfg.get("auto_pause_input", True) else "已关闭"))
            self._hk_render()
        except Exception as e:
            log("面板", "快捷键模块初始化异常（已捕获，界面配置仍可用）：%r" % e)

    def _hk_apply(self, paused=None):          # 监听线程 emit → UI线程槽：药丸状态实时刷新（无延迟）
        try:
            self._hk_render()
        except Exception as e:                 # 槽内异常兜底（如窗口正在销毁）：绝不让 F9 通知链成为崩溃点
            try: log("面板", "快捷键状态刷新异常（已捕获）：%r" % e)
            except Exception: pass

    def _hk_render(self):                      # 状态反馈：光标控制中 / 已暂停（用户接管）/ 已暂停等待快捷键唤醒
        try:
            p = hotkey.paused()
            if p:
                txt = "● 用户已接管 · 按 %s 恢复" % hotkey.current_disp().upper() if hotkey.paused_reason() == "user" \
                      else "● 已暂停等待快捷键唤醒"
            else:
                txt = "● 光标控制中"
            self.hk_pill.setText(txt)
            self.hk_pill.setStyleSheet("background:#FFFFFF;color:%s;border:1px solid #E8EAEF;border-radius:13px;"
                                       "padding:5px 14px;font-size:11px;font-weight:600;" % ("#E8833A" if p else "#2FB344"))
        except Exception:
            pass

    def _hk_refresh_btn(self):
        if hasattr(self, "hk_btn"):
            self.hk_btn.setText(hotkey.current_disp())
            self.quick_sub.setText("常用动作一键执行 · %s 全局急停 · %s 暂停/唤醒"
                                   % (str(cfg.get("stop_hotkey", "f8")).upper(), hotkey.current_disp()))

    def _end_capture(self):
        self._capturing = False
        QApplication.instance().removeEventFilter(self)
        try: hotkey.set_capture(False)          # 捕获结束：恢复系统级热键注册
        except Exception: pass

    def _hk_capture(self):                     # 键位捕获：下一次按键组合即新快捷键（Esc 取消）
        self._capturing = True
        self.hk_btn.setText("请按新快捷键…(Esc取消)")
        try: hotkey.set_capture(True)           # 捕获期间临时注销系统热键，否则组合被系统吞掉界面收不到
        except Exception: pass
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj, ev):            # 捕获期间的按键解析（Qt键值 → hotkey 组合串）
        if self._capturing and ev.type() == QEvent.KeyPress:
            k = ev.key()
            if k in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta): return True   # 修饰键本身不算
            if k == Qt.Key_Escape:
                self._end_capture(); self._hk_refresh_btn(); log("快捷键", "已取消修改"); return True
            combo = self._qt_combo(k, ev.modifiers())
            if not combo:
                log("快捷键", "该按键不支持：请用 F1-F24 / 字母 / 数字（可加 Ctrl/Alt/Shift/Win），或 Esc 取消")
                return True
            self._end_capture()
            self._hk_apply_new(combo)
            return True
        return super().eventFilter(obj, ev)

    @staticmethod
    def _qt_combo(k, m):                       # Qt键值+修饰符 → 组合串（如 ctrl+alt+f9）；不支持返回 None
        name = Panel._qt_key_name(k)
        if not name: return None
        mods = []
        if m & Qt.ControlModifier: mods.append("ctrl")
        if m & Qt.AltModifier: mods.append("alt")
        if m & Qt.ShiftModifier: mods.append("shift")
        if m & Qt.MetaModifier: mods.append("win")
        return "+".join(mods + [name])

    @staticmethod
    def _qt_key_name(k):
        if Qt.Key_F1 <= k <= Qt.Key_F24: return "f%d" % (k - Qt.Key_F1 + 1)
        if Qt.Key_A <= k <= Qt.Key_Z: return chr(k).lower()
        if Qt.Key_0 <= k <= Qt.Key_9: return chr(k)
        return {Qt.Key_Space: "space", Qt.Key_Tab: "tab", Qt.Key_Return: "enter", Qt.Key_Delete: "delete",
                Qt.Key_Insert: "insert", Qt.Key_Home: "home", Qt.Key_End: "end", Qt.Key_PageUp: "pageup",
                Qt.Key_PageDown: "pagedown", Qt.Key_Up: "up", Qt.Key_Down: "down", Qt.Key_Left: "left",
                Qt.Key_Right: "right"}.get(k)

    def _hk_apply_new(self, combo):            # 冲突检测（友好提示，不强制阻止）→ 保存 + 持久化 + 日志
        warns = hotkey.conflict_check(combo, cfg.get("stop_hotkey"))
        if warns:
            r = QMessageBox.warning(self, "快捷键冲突提示",
                                    "检测到以下冲突/风险（仍可继续保存）：\n\n· " + "\n· ".join(warns) +
                                    "\n\n是否仍要保存该快捷键？", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if r != QMessageBox.Yes:
                self._hk_refresh_btn(); log("快捷键", "已取消保存（保留 %s）" % hotkey.current_disp()); return
        ok, msg, _ = hotkey.set_combo(combo, check=False)
        self._hk_refresh_btn()
        log("快捷键", msg + ("（已保存到 config.json，重启自动加载，存在冲突项：" + "；".join(warns) + "）" if warns
                             else "，已保存到 config.json，重启自动加载") if ok else msg)

    def _hk_reset(self):                       # 一键恢复默认快捷键（配置错误时快速重置）
        try: self._end_capture()
        except Exception: pass
        ok, msg, _ = hotkey.reset_default()
        self._hk_refresh_btn()
        log("快捷键", msg if ok else msg)

    def open_capture(self):                    # 打开模板采集器（v0.2）
        self.cap_win = capture.CaptureWin(cfg["match_confidence"]); self.cap_win.show()

    def open_coord(self):                      # 打开坐标配置（独立窗口，配置持久化，不影响主流程）
        self.coord_win = coordcfg.CoordCfgWin(); self.coord_win.show()

    def open_rfind(self):                      # 打开招募识别（独立工具窗口：截图→识别→标记→一键点击）
        self.rfind_win = recruitfind.FindWin(); self.rfind_win.show()

    def open_winsync(self):                    # 打开窗口同步（独立工具窗口：勾选目标窗口→同步键鼠到多窗口，后台生效）
        try:
            self.sync_win = winsync.SyncWin(); self.sync_win.show()
        except Exception as e:
            log("窗口同步", "打开失败（已捕获）：%r" % e)

    def recount(self):                         # 重新枚举，同步 SandMan 增删的沙盒（枚举异常不中断界面刷新）
        try:
            for b in boxes():
                if b not in st: self._add_box(b); log("面板", f"新增沙盒:{b}")
            for b in [x for x in st if x not in boxes()]: log("面板", f"沙盒已移除:{b}")
            self.bx_sub.setText("共 %d 个沙盒 · 逐行启动/停止，状态与倒计时实时刷新" % len(st))
        except Exception as e:
            self._rec_err = getattr(self, "_rec_err", 0) + 1
            if self._rec_err <= 3: log("面板", "沙盒枚举异常（已捕获，继续运行）：%r" % e)

    def start_box(self, box):
        if box not in st: log("面板", "启动已忽略：沙盒 %s 不在当前列表（已被移除）" % box); return
        self.save_cfg()                                          # 启动前先校正并落盘EXE路径（无效路径会被沙盒弹"启动程序失败"，禁止带着无效路径启动）
        if not os.path.exists(cfg.get("exe_path") or ""):
            log("面板", f"启动已取消：游戏EXE路径无效（{cfg.get('exe_path') or '空'}），请点[浏览]重新选择 Polaris.exe"); return
        b = st[box]; b.update(on=True, deadline=time.time() + cfg["room_hours"] * 3600)
        if not b.get("th"): b["th"] = True; threading.Thread(target=worker, args=(box,), daemon=True).start()
        log(box, "启动指令已下达")

    def stop_box(self, box):
        if box not in st: return
        try:
            st[box]["on"] = False; core.kill(box); st[box].update(state="已停止", stage="-", hw=None); log(box, "手动停止")
        except Exception as e:                                   # 停止异常也必须把状态置为已停止，避免界面卡在"运行中"
            st[box].update(on=False, state="已停止", stage="-", hw=None); log(box, "停止异常（已捕获，状态已复位）：%r" % e)

    def refresh_tile(self):                    # 排列最高优先级：登记运行中窗口并按出现顺序槽位对齐（右下角起/右到左/下到上）
        for box, b in st.items():
            if b["on"] and b.get("hw"): flow.reg_hw(box, b["hw"])
        try: flow.arrange(lambda: cfg)
        except Exception: pass

    def do_tile(self): self.refresh_tile()

    def apply_sizes(self):                     # 窗口尺寸工具：立即把全部运行窗口按槽位对齐到预设尺寸并排列
        for box, b in st.items():
            if b["on"] and b.get("hw"): flow.reg_hw(box, b["hw"])
        try: flow.arrange(lambda: cfg, log)
        except Exception as e: log("窗口", "应用窗口尺寸失败：%r" % e)

    def _stage_text(self, b):                  # 阶段显示 = 真实阶段 + 编排状态 + 暂停提示（修复"面板进度与实际操作对不上"）
        try:
            txt = str(b.get("stage") or "-")
            if b.get("on"):
                if hotkey.paused():
                    txt = ("用户接管暂停 · " if hotkey.paused_reason() == "user" else "暂停待命 · ") + txt
                elif b.get("stage") == "挂机中": txt = txt + " · " + orch.status_short()
            return txt
        except Exception:
            return str(b.get("stage") or "-")

    def refresh(self):                         # 状态灯/阶段/倒计时/统计卡/日志 实时刷新（QTimer槽：整体兜底，数据异常不中断界面）
        try:
            self._tick += 1
            if self._tick % 10 == 0: self.recount()
            if self._tick % 4 == 0 and cfg["tile_auto"]: self.refresh_tile()   # 每2秒自动平铺一次
            while not logq.empty(): self.log_view.appendPlainText(logq.get())
            run = sum(1 for b in st.values() if b["on"])
            self.num_run.setText(f"{run}/{len(st)}")
            for box, b in st.items():
                color = {"运行中": "#2FB344", "启动中": "#F5A623", "重启中": "#E14C4C"}.get(b["state"], "#9AA1AC")
                paused_now = b["on"] and hotkey.paused()                       # 暂停态如实展示，避免"看起来在跑其实已停手"
                st_txt = b["state"] + ("·已暂停" if paused_now else "")
                b["st"].setText("● " + st_txt); b["st"].setStyleSheet(f"color:{'#E8833A' if paused_now else color};font-weight:600;")
                b["sg"].setText(self._stage_text(b))
                left = int(b["deadline"] - time.time()) if b["on"] and b["deadline"] else -1
                b["cd"].setText("--:--:--" if not b["on"] or left < 0 else f"{left//3600:02d}:{left%3600//60:02d}:{left%60:02d}")
                b["cn"].setText(f"重启{b['restarts']}次")
            self._hk_render()                          # 状态药丸兜底同步（主通道为快捷键信号，零延迟）
        except Exception as e:                     # 刷新异常只记录（限频3次）并继续：绝不因单次数据异常让界面停止刷新
            self._ref_err = getattr(self, "_ref_err", 0) + 1
            if self._ref_err <= 3: log("面板", "界面刷新异常（已捕获，继续运行）：%r" % e)

    def save_cfg(self):                            # 持久化配置；游戏路径只经换版本管线变更（防手滑写坏配置）
        try:
            json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            return True
        except Exception as e:                     # 磁盘满/被占用/无权限：配置在本次运行内仍生效，不抛异常打断调用方
            log("面板", "配置写入失败（本次运行内仍生效，下次启动重试）：%r" % e); return False

    def dragEnterEvent(self, e):               # 整窗拖入同样走换版本管线（拖拽区高亮联动）
        if e.mimeData().hasUrls(): e.acceptProposedAction(); self._drop_hot(True)
        else: e.ignore()

    def dragLeaveEvent(self, e): self._drop_hot(False)

    def dropEvent(self, e):
        self._drop_hot(False)
        self._apply_game([u.toLocalFile() for u in e.mimeData().urls()])
        e.acceptProposedAction()

    def closeEvent(self, e):                   # 退出：注销系统级热键 + 停止钩子监听（避免退出后仍占用系统快捷键）
        try: self.timer.stop()
        except Exception: pass
        try: hotkey.shutdown("面板关闭")
        except Exception as ex:
            try: log("面板", "快捷键释放异常（已忽略）：%r" % ex)
            except Exception: pass
        for name in ("sync_win", "cap_win", "coord_win", "rfind_win"):   # 子工具窗口一并关闭（其内部会停止各自的钩子）
            try:
                w = getattr(self, name, None)
                if w is not None: w.close()
            except Exception: pass
        super().closeEvent(e)


if __name__ == "__main__":
    def _crash_write(tag, t, v, tb):         # 崩溃留证：统一写数据目录/_crash.log（追加）
        try:
            with open(os.path.join(BASE, "_crash.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + tag + "".join(traceback.format_exception(t, v, tb)) + "\n")
        except OSError: pass

    def _hook(t, v, tb):                     # 主线程未捕获异常：写崩溃日志并弹窗提示（换电脑排查用）
        _crash_write("", t, v, tb)
        ctypes.windll.user32.MessageBoxW(0, f"{t.__name__}\n{v}\n详见数据目录下的 _crash.log", "面板启动失败", 0x10)

    def _thread_hook(args):                  # 线程内未捕获异常：只写崩溃日志（不弹窗不终止进程）
        # 说明：pythonw 无控制台，内建线程异常默认只打到 stderr 会"静默消失"；此处全部落盘便于排查
        nm = getattr(args.thread, "name", "?") if args.thread else "?"
        _crash_write("[线程 %s] " % nm, args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = _hook
    try: threading.excepthook = _thread_hook
    except Exception: pass
    _sm = os.path.join(core.sbie_home(), "SandMan.exe")                   # 拉起与服务同版本的沙盒管理界面（已开则单例复用）
    if os.path.exists(_sm): subprocess.Popen([_sm], creationflags=0x08000000)
    app = QApplication(sys.argv)
    app.aboutToQuit.connect(lambda: hotkey.shutdown("应用退出"))            # 兜底释放：任何退出路径都不残留热键
    _frozen_ext_setup()                                                     # 打包版：只引导 Sandboxie-Plus 与游戏本体
    w = Panel(); w.show(); sys.exit(app.exec())