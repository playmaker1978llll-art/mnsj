# -*- coding: utf-8 -*-
"""环境自动适配 v1.0：启动即检测 操作系统/硬件/依赖/资源 → 自动调整 config.json、资源路径与运行模式，全程无人值守。
产物：_env_report.txt + _env_report.json（环境检测报告）、_env_adapt.log（适配结果日志）。纯标准库实现：依赖损坏时依然能跑。"""
import ctypes, importlib.metadata as md, importlib.util, json, os, platform, re, shutil, subprocess, sys, tempfile, time
import paths

BASE = paths.DATA_DIR                                      # 可写数据根（配置/模板/日志；打包后=exe 同目录或 %APPDATA%\mnsj）
PROJ = paths.PROJ_DIR                                      # 项目根：任意盘符/任意目录名均可
MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"        # 依赖自动修复镜像（与 setup_env.bat 一致）
TPL_BASE = (1620, 759)                                     # 模板采集基准窗口（改动前需重采模板）
REQ = {                                                    # 模块名: (pip包名, 是否仅Windows)
    "PySide6": ("PySide6", False), "cv2": ("opencv-python", False), "mss": ("mss", False),
    "numpy": ("numpy", False), "win32gui": ("pywin32", True),
    "pyautogui": ("pyautogui", False), "pynput": ("pynput", False)}
MODE_TXT = {"full": "完整多开", "limited": "受限模式", "unsupported": "当前系统不支持"}

if sys.platform == "win32":                                # DPI感知：尺寸/坐标按物理像素统计（与 core.py 一致）
    try: ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try: ctypes.windll.user32.SetProcessDPIAware()
        except Exception: pass


def _now(): return time.strftime("%Y-%m-%d %H:%M:%S")
def _vtxt(v): return ".".join(map(str, v)) if v else "未知"
def _ver(p):                                               # 文件四段版本号（纯ctypes，不依赖pywin32）；失败返回None
    try:
        size = ctypes.windll.version.GetFileVersionInfoSizeW(p, None)
        if not size: return None
        buf = ctypes.create_string_buffer(size)
        if not ctypes.windll.version.GetFileVersionInfoW(p, 0, size, buf): return None
        ptr, ln = ctypes.c_void_p(), ctypes.c_uint()
        if not ctypes.windll.version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)): return None
        class FI(ctypes.Structure):
            _fields_ = [("sig", ctypes.c_ulong), ("sv", ctypes.c_ulong), ("ms", ctypes.c_ulong), ("ls", ctypes.c_ulong)]
        fi = ctypes.cast(ptr, ctypes.POINTER(FI)).contents
        return (fi.ms >> 16, fi.ms & 0xFFFF, fi.ls >> 16, fi.ls & 0xFFFF)
    except Exception:
        return None
def _sub(args, timeout=8):                                 # 静默子进程调用（非Windows自动去掉窗口标志）
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="ignore",
                          creationflags=0x08000000 if sys.platform == "win32" else 0)


def detect_os():                                           # 操作系统类型/版本/架构
    d = {"system": platform.system(), "release": platform.release(), "version": platform.version(),
         "arch": platform.machine(), "host": platform.node(), "win": sys.platform == "win32"}
    if d["win"]:
        try: build = int(d["version"].split(".")[-1])
        except ValueError: build = 0
        d["name"] = "%s (版本 %s, Build %d)" % ("Windows 11" if build >= 22000 else "Windows 10", d["version"], build)
    else:
        d["name"] = "%s %s" % (d["system"] or "未知", d["release"])
    return d


def _cpu_name():
    if sys.platform == "win32":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except Exception: return platform.processor() or "未知"
    if sys.platform == "darwin":
        try: return _sub(["sysctl", "-n", "machdep.cpu.brand_string"]).stdout.strip() or "未知"
        except Exception: return platform.processor() or "未知"
    try:
        for line in open("/proc/cpuinfo", encoding="utf-8", errors="ignore"):
            if line.lower().startswith("model name"): return line.split(":", 1)[1].strip()
    except Exception: pass
    return platform.processor() or "未知"


def _ram():                                                # (总内存GB, 可用GB)；检测不到返回 (0,0)
    try:
        if sys.platform == "win32":
            class M(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in
                            ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
            m = M(); m.dwLength = ctypes.sizeof(M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 2**30, m.ullAvailPhys / 2**30
        if sys.platform == "darwin":
            b = float(_sub(["sysctl", "-n", "hw.memsize"]).stdout.strip()); return b / 2**30, 0.0
        b = next(int(l.split()[1]) * 1024 for l in open("/proc/meminfo", encoding="utf-8") if l.startswith("MemTotal"))
        return b / 2**30, 0.0
    except Exception: return 0.0, 0.0


def _gpu():                                                # 优先 nvidia-smi，其次 Windows 注册表枚举显示适配器
    out = []
    try:
        r = _sub(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], timeout=6)
        if r.returncode == 0: out += [l.strip() for l in r.stdout.splitlines() if l.strip()]
    except Exception: pass
    if not out and sys.platform == "win32":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}")
            try:
                i = 0
                while True:
                    try: sub = winreg.EnumKey(k, i); i += 1
                    except OSError: break
                    try: out.append(winreg.QueryValueEx(winreg.OpenKey(k, sub), "DriverDesc")[0])
                    except OSError: continue
            finally: winreg.CloseKey(k)
        except Exception: pass
    return out


def _monitors():                                           # [{primary,x,y,w,h}] 工作区(不含任务栏)，拿不到返回 []
    ms = []
    if sys.platform == "win32":
        try:
            from ctypes import wintypes
            u = ctypes.windll.user32

            class MI(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
            def cb(m, dc, r, _):
                info = MI(); info.cbSize = ctypes.sizeof(MI)
                u.GetMonitorInfoW(m, ctypes.byref(info))
                ms.append({"primary": bool(info.dwFlags & 1), "x": info.rcWork.left, "y": info.rcWork.top,
                           "w": info.rcWork.right - info.rcWork.left, "h": info.rcWork.bottom - info.rcWork.top})
                return True
            u.EnumDisplayMonitors(None, None, cb, 0)
        except Exception: pass
    if not ms:                                             # 其它系统兜底：tkinter 主屏像素
        try:
            import tkinter
            r = tkinter.Tk(); r.withdraw()
            ms = [{"primary": True, "x": 0, "y": 0, "w": r.winfo_screenwidth(), "h": r.winfo_screenheight()}]
            r.destroy()
        except Exception: pass
    return ms


def detect_hw():
    total, free = _ram(); cores = os.cpu_count() or 1
    try: du = shutil.disk_usage(PROJ)
    except OSError: du = None
    return {"cpu_name": _cpu_name(), "cpu_threads": cores, "ram_total_gb": round(total, 1), "ram_free_gb": round(free, 1),
            "gpu": _gpu(), "monitors": _monitors(),
            "disk_free_gb": round(du.free / 2**30, 1) if du else 0.0, "disk_total_gb": round(du.total / 2**30, 1) if du else 0.0}


def detect_py():
    return {"ver": platform.python_version(), "exe": sys.executable, "venv": sys.prefix != sys.base_prefix,
            "bits": 64 if sys.maxsize > 2**32 else 32}


def detect_deps():                                         # 依赖项及版本检测（含 requirements.txt 版本比对）
    pins = {}
    try:
        for line in open(os.path.join(BASE, "requirements.txt"), encoding="utf-8"):
            line = line.split("#")[0].split(";")[0].strip()
            if "==" in line:
                n, v = line.split("=="); pins[n.strip().lower()] = v.strip()
    except Exception: pass
    out = []
    for mod, (dist, winonly) in REQ.items():
        it = {"模块": mod, "包": dist, "要求": pins.get(dist.lower()), "版本": None, "状态": "缺失"}
        if getattr(sys, "frozen", False):                     # 打包版：依赖已随 exe 内置，frozen 下 find_spec/元数据探测不可靠
            it["状态"] = "OK(已内置)"
        elif winonly and sys.platform != "win32": it["状态"] = "跳过(非Windows)"
        else:
            try: find_ok = importlib.util.find_spec(mod) is not None
            except Exception: find_ok = False
            try: it["版本"] = md.version(dist)
            except Exception: pass
            if find_ok or it["版本"]:
                it["状态"] = "OK" if (not it["要求"] or it["版本"] == it["要求"]) else "OK(版本差异)"
        out.append(it)
    return out


def _box_names():                                          # 沙盒名（与 core.boxes_ini 同规则，避免依赖 win32）
    res = ("GlobalSettings", "UserSettings", "Template"); out = set()
    for p in (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Sandboxie.ini"),
              os.path.join(PROJ, "Sandboxie-Plus", "Sandboxie.ini")):
        if not os.path.exists(p): continue
        raw = open(p, "rb").read()
        txt = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", errors="ignore")
        out |= {b for b in re.findall(r"^\[([^\]]+)\]", txt, re.M) if not b.startswith(res)}
    return sorted(out)


def _svc_running():                                        # SbieSvc 是否运行：True/False/None(无法判定)
    try:
        r = _sub(["sc", "query", "SbieSvc"])
        if "RUNNING" in r.stdout.upper(): return True
        if r.stdout.strip(): return False
    except Exception: pass
    try: return "sbiesvc" in _sub(["tasklist", "/fi", "IMAGENAME eq SbieSvc.exe", "/nh"]).stdout.lower()
    except Exception: return None


def _svc_dir():
    if sys.platform != "win32": return ""
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\SbieSvc")
        return winreg.QueryValueEx(k, "ImagePath")[0].strip('"').rsplit("\\", 1)[0]
    except Exception: return ""


# ---------- 冻结运行（单文件 exe）：只关心两个外部依赖 ----------
def find_sbie(cfg):                                        # 沙盒目录（外部依赖1）：配置记忆 → 项目内便携版 → 系统安装目录
    for c in (cfg.get("sandboxie_dir"), os.path.join(PROJ, "Sandboxie-Plus"), _svc_dir()):
        if c and os.path.exists(os.path.join(str(c), "Start.exe")): return str(c)
    return ""


def find_game(cfg):                                        # 游戏本体（外部依赖2）：配置记忆 → 项目根/上级目录的 miniworldLauncher
    p = str(cfg.get("exe_path") or "").strip()
    if p and os.path.exists(p): return p
    for root in paths.PROJ_CANDIDATES:
        q = os.path.join(root, "miniworldLauncher", "Polaris.exe")
        if os.path.exists(q): return q
    return ""


def frozen_missing(cfg):                                   # 冻结版外部依赖缺失项（面板启动引导据此弹窗）
    return {"sandboxie": not find_sbie(cfg), "game": not find_game(cfg)}


def _frozen_ensure(cfg, cfg_path, logf, rpt):
    """冻结运行入口：跳过 Python/venv/依赖检测（依赖已随 exe 内置，探测它们既慢又不可靠），
    只检测 Sandboxie-Plus 与 miniworldLauncher 两个外部依赖，并补齐运行参数默认值。
    缺失项不在控制台报错，而是交给面板弹窗引导用户选择路径并写入 config.json 记住。"""
    t0 = time.time()
    acts, warns = [], []
    sbie, game = find_sbie(cfg), find_game(cfg)
    if sbie and str(cfg.get("sandboxie_dir") or "") != sbie:
        acts.append({"类别": "[路径适配] 沙盒目录", "变更": sbie, "说明": "已自动定位 Sandboxie-Plus（外部依赖，未打进 exe）"})
        cfg["sandboxie_dir"] = sbie
    if not sbie:
        warns.append("未找到 Sandboxie-Plus（Start.exe）：把 Sandboxie-Plus 目录放在 exe 同级，或启动后按引导选择路径")
    if game and str(cfg.get("exe_path") or "") != game:
        acts.append({"类别": "[路径适配] 游戏EXE", "变更": game, "说明": "已自动定位迷你世界游戏本体"})
        cfg["exe_path"] = game
    if not game:
        warns.append("未找到游戏本体（Polaris.exe）：把 miniworldLauncher 目录放在 exe 同级，或启动后按引导选择路径")
    svc = _svc_running()                                   # 服务未运行只是提醒，不阻断启动
    if svc is False:
        warns.append("SbieSvc 服务未运行：请先运行 Sandboxie-Plus\\SandMan.exe 完成安装/启动服务")
    for k, v in (("win_w", TPL_BASE[0]), ("win_h", TPL_BASE[1]), ("afk_w", 700), ("afk_h", 400),
                 ("start_timeout", 90), ("click_interval", 1.0), ("max_boxes", 3), ("perf_tier", "standard")):
        if not cfg.get(k): cfg[k] = v                     # 打包版不做硬件/尺寸探测：用模板基准尺寸兜底
    cfg["run_mode"] = "full" if (sbie and game) else "limited"
    try: json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    except OSError:
        acts.append({"类别": "[配置写回]", "变更": "config.json 写入失败", "说明": "请确认 exe 目录可写（否则会自动改用 %APPDATA%\\mnsj）"})
    dur = time.time() - t0
    L = ["=" * 64, "迷你世界沙盒多开面板 · 环境检测报告（打包版 exe）", "生成时间: %s    耗时: %.2fs" % (_now(), dur), "=" * 64,
         "[一] 运行方式 : 单文件 exe（内置 Python/依赖，无需安装环境）",
         "[二] 外部依赖 :",
         "     Sandboxie-Plus : %s" % (sbie or "未找到（多开不可用）"),
         "     SbieSvc 服务   : %s" % ("运行中" if svc else ("未运行" if svc is False else "无法判定")),
         "     游戏本体       : %s" % (game or "未找到（请在面板选择 Polaris.exe）"),
         "[三] 数据目录 : %s" % paths.DATA_DIR,
         "[四] 运行模式 : %s" % MODE_TXT.get(cfg["run_mode"], cfg["run_mode"])]
    L += ["     [提醒] " + w for w in warns]
    L += ["     %s %s —— %s" % (a["类别"], a["变更"], a["说明"]) for a in acts]
    rpt = _out(rpt, "\n".join(L) + "\n")
    _log_append(logf, ["", "=" * 64, "[%s] 打包版启动检测（只检查外部依赖，耗时%.2fs）" % (_now(), dur)]
                + ["%s %s —— %s" % (a["类别"], a["变更"], a["说明"]) for a in acts]
                + ["[提醒] " + w for w in warns])
    summ = "就绪：运行模式=%s | Sandboxie=%s | 游戏=%s" % (MODE_TXT.get(cfg["run_mode"], cfg["run_mode"]),
                                                       "已找到" if sbie else "缺失", "已找到" if game else "缺失")
    slog = [summ] + ["[提醒] " + w for w in warns[:3]] + ["数据目录：%s" % paths.DATA_DIR]
    return {"win": sys.platform == "win32", "run_mode": cfg["run_mode"], "perf_tier": cfg["perf_tier"],
            "max_boxes": cfg["max_boxes"], "report": rpt, "report_json": "", "log": logf,
            "actions": acts, "warnings": warns, "summary": summ, "startup_log": slog,
            "ext": {"sbie": sbie, "game": game, "svc": svc}}


def detect_app(cfg):                                       # 应用资源检测：游戏EXE/沙盒/版本/模板/流程
    exe = str(cfg.get("exe_path") or "").strip()
    game = exe if exe and os.path.exists(exe) else ""
    local = os.path.join(PROJ, "miniworldLauncher", "Polaris.exe")
    if not game and os.path.exists(local): game = local
    svc = _svc_dir()                                       # 已安装的服务/驱动目录（真正执行启动的是它的服务）
    loc = os.path.join(PROJ, "Sandboxie-Plus")
    svc_ver, loc_ver = _ver(os.path.join(svc, "SbieSvc.exe")), _ver(os.path.join(loc, "Start.exe"))
    sbie = ""
    for c in (cfg.get("sandboxie_dir"), loc, svc):
        if c and os.path.exists(os.path.join(str(c), "Start.exe")): sbie = str(c); break
    run = ""                                               # 实际运行目录：取与服务/驱动同版本的 Start.exe（与 core.py 同规则）
    for d in (svc, loc):
        if d and os.path.exists(os.path.join(d, "Start.exe")) and svc_ver and _ver(os.path.join(d, "Start.exe")) == svc_ver: run = d; break
    if not run: run = sbie or svc or loc
    tdp = os.path.join(BASE, "templates")
    have = {f[:-4] for f in os.listdir(tdp) if f.endswith(".png") and not f.startswith("_")} if os.path.isdir(tdp) else set()
    need = set()
    try:
        for s in json.load(open(os.path.join(BASE, "flow.json"), encoding="utf-8")):
            need |= {s[k] for k in ("tpl", "until_gone_tpl", "until_appear_tpl") if s.get(k)}
    except Exception: pass
    ig = set(cfg.get("ignore_boxes") or [])
    return {"game": game, "sbie": sbie, "svc": _svc_running(), "boxes": [b for b in _box_names() if b not in ig],
            "svc_dir": svc, "svc_ver": svc_ver, "loc_ver": loc_ver, "run_dir": run,
            "tpl_n": len(have), "tpl_missing": sorted(need - have), "flow_ok": os.path.exists(os.path.join(BASE, "flow.json"))}


def _fit(w, h, maxw, maxh):                                # 等比缩放到不超限（只缩不放），返回 (w,h,系数)
    s = min(1.0, maxw / w, maxh / h)
    return int(w * s), int(h * s), round(s, 3)


def adapt_cfg(cfg, D):                                     # 核心适配：路径/尺寸/超时/并行数/运行模式
    acts, warns = [], []
    app, hw, osx = D["app"], D["hw"], D["os"]
    old = str(cfg.get("exe_path") or "")
    if not old or not os.path.exists(old):
        if app["game"]:
            cfg["exe_path"] = app["game"]
            acts.append({"类别": "[路径适配] 游戏EXE", "变更": "%s → %s" % (old or "(空)", app["game"]), "说明": "旧路径无效，自动定位到项目内游戏本体"})
        else:
            acts.append({"类别": "[路径适配] 游戏EXE", "变更": "%s（无效）" % (old or "(空)"), "说明": "未找到 Polaris.exe，请在面板中浏览选择"})
    else:
        acts.append({"类别": "[路径适配] 游戏EXE", "变更": old, "说明": "有效，保持不变"})
    if app["sbie"]:
        if str(cfg.get("sandboxie_dir") or "") != app["sbie"]:
            acts.append({"类别": "[路径适配] 沙盒目录", "变更": "%s → %s" % (cfg.get("sandboxie_dir") or "(未设置)", app["sbie"]), "说明": "自动定位 Sandboxie-Plus"})
        cfg["sandboxie_dir"] = app["sbie"]
    else:
        acts.append({"类别": "[路径适配] 沙盒目录", "变更": "未找到", "说明": "请将 Sandboxie-Plus 文件夹放入项目根目录"})
    if app.get("svc_ver") and app.get("loc_ver") and app["svc_ver"] != app["loc_ver"]:   # 版本错配会让沙盒启动必弹 SBIE2337
        acts.append({"类别": "[版本适配] Sandboxie", "变更": "运行目录 → %s" % app["run_dir"],
                     "说明": "项目内便携版 %s 与系统服务/驱动 %s 版本不一致，改用系统安装版启动（否则点启动必弹 SBIE2337 启动程序失败）" % (_vtxt(app["loc_ver"]), _vtxt(app["svc_ver"]))})
        warns.append("Sandboxie 版本不一致：便携版 %s / 系统服务 %s，已自动改用系统安装版运行沙盒" % (_vtxt(app["loc_ver"]), _vtxt(app["svc_ver"])))
    elif app.get("svc_ver"):
        acts.append({"类别": "[版本适配] Sandboxie", "变更": "Start.exe 与服务版本一致（%s）" % _vtxt(app["svc_ver"]), "说明": app.get("run_dir") or ""})
    if hw["monitors"]:                                     # 流程窗尺寸：模板基准等比适配主屏工作区（模板匹配支持0.7~1.2倍）
        pm = next((m for m in hw["monitors"] if m["primary"]), hw["monitors"][0])
        w, h, s = _fit(TPL_BASE[0], TPL_BASE[1], int(pm["w"] * 0.98), int(pm["h"] * 0.98))
        if (w, h) != (cfg.get("win_w"), cfg.get("win_h")):
            cfg["win_w"], cfg["win_h"] = w, h
            acts.append({"类别": "[规格适配] 流程窗口", "变更": "%dx%d → %dx%d" % (TPL_BASE[0], TPL_BASE[1], w, h), "说明": "按主屏工作区 %dx%d 缩放(系数%s)" % (pm["w"], pm["h"], s)})
        else:
            acts.append({"类别": "[规格适配] 流程窗口", "变更": "%dx%d" % (w, h), "说明": "主屏工作区 %dx%d 足够，保持模板基准尺寸" % (pm["w"], pm["h"])})
        ws = next((m for m in hw["monitors"] if not m["primary"]), pm)   # 挂机窗尺寸：优先副屏，保证至少2窗并排可见
        aw, ah = int(cfg.get("afk_w") or 1000), int(cfg.get("afk_h") or 600)
        nw, nh, s2 = _fit(aw, ah, int(ws["w"] * 0.98), int(ws["h"] * 0.98))
        if nw * 2 > ws["w"]: nw, nh, s2 = _fit(aw, ah, max(480, ws["w"] // 2 - 20), int(ws["h"] * 0.98))
        if (nw, nh) != (aw, ah):
            cfg["afk_w"], cfg["afk_h"] = nw, nh
            acts.append({"类别": "[规格适配] 挂机窗口", "变更": "%dx%d → %dx%d" % (aw, ah, nw, nh), "说明": "按目标屏工作区 %dx%d 缩放(系数%s)" % (ws["w"], ws["h"], s2)})
        else:
            cfg["afk_w"], cfg["afk_h"] = aw, ah
            acts.append({"类别": "[规格适配] 挂机窗口", "变更": "%dx%d" % (aw, ah), "说明": "目标屏 %dx%d 可容纳，保持不变" % (ws["w"], ws["h"])})
        if len(hw["monitors"]) < 2:
            warns.append("单屏环境：挂机窗口将排在主屏右侧，可能与面板重叠；建议外接副屏，或减少同时沙盒数")
    else:
        warns.append("显示器信息检测失败，已跳过窗口尺寸适配")
    tier = "high" if (hw["ram_total_gb"] >= 16 and hw["cpu_threads"] >= 8) else ("standard" if (hw["ram_total_gb"] >= 8 and hw["cpu_threads"] >= 4) else "low")
    cfg["perf_tier"] = tier
    boxes = 0 if not osx["win"] else max(1, min(int(max(0.0, hw["ram_total_gb"] - 8) // 2), max(1, hw["cpu_threads"] // 4)))
    cfg["max_boxes"] = boxes
    if not isinstance(cfg.get("start_timeout"), (int, float)) or cfg.get("start_timeout", 0) < 30:
        cfg["start_timeout"] = {"high": 60, "standard": 90, "low": 120}[tier]
        acts.append({"类别": "[参数适配] 启动超时", "变更": "%ds" % cfg["start_timeout"], "说明": "按性能档 %s 设定" % tier})
    if not isinstance(cfg.get("click_interval"), (int, float)):
        cfg["click_interval"] = {"high": 0.8, "standard": 1.0, "low": 1.5}[tier]
    cfg["stop_hotkey"] = cfg.get("stop_hotkey") or "f8"
    cfg["ignore_boxes"] = cfg.get("ignore_boxes") or ["DefaultBox"]
    acts.append({"类别": "[参数适配] 并行能力", "变更": "性能档=%s 建议最大沙盒=%d" % (tier, boxes), "说明": "内存%.1fGB/线程%d：每沙盒约2GB、每4线程1实例" % (hw["ram_total_gb"], hw["cpu_threads"])})
    if 0 < hw["disk_free_gb"] < 10: warns.append("磁盘可用空间仅 %.1fGB（建议≥10GB，沙盒数据会持续增长）" % hw["disk_free_gb"])
    if hw["ram_total_gb"] >= 8 and 0 < hw["ram_free_gb"] < 4:
        warns.append("当前可用内存仅 %.1f GB（总 %.1f GB，后台占用较高）：多开前建议先释放内存，否则容易卡顿/闪退" % (hw["ram_free_gb"], hw["ram_total_gb"]))
    if app["tpl_missing"]: warns.append("流程模板缺失 %d 张：%s（对应步骤会自动跳过）" % (len(app["tpl_missing"]), "、".join(app["tpl_missing"])))
    if not osx["win"]:
        mode = "unsupported"
    else:
        mode = "full"; miss = [d["包"] for d in D["deps"] if d["状态"] == "缺失"]
        if not app["sbie"]: mode = "limited"; warns.append("未找到 Sandboxie-Plus：沙盒启动/停止不可用")
        if not app["game"]: mode = "limited"
        if miss: mode = "limited"; warns.append("依赖缺失：%s（沙盒功能不可用，请联网后运行 setup_env.bat）" % "、".join(miss))
        if app["svc"] is False: mode = "limited"; warns.append("SbieSvc 服务未运行：请先运行 Sandboxie-Plus\\SandMan.exe 完成安装/启动服务")
        elif app["svc"] is None: warns.append("SbieSvc 服务状态无法判定（不影响面板启动）")
    cfg["run_mode"] = mode
    return acts, warns


def _out(path, text):                                      # 写产物：panel目录不可写时自动落临时目录
    try:
        with open(path, "w", encoding="utf-8") as f: f.write(text)
        return path
    except OSError:
        alt = os.path.join(tempfile.gettempdir(), os.path.basename(path))
        with open(alt, "w", encoding="utf-8") as f: f.write(text)
        return alt


def _log_append(path, lines):                              # 适配日志：追加式，超200KB自动保留尾部
    try:
        if os.path.exists(path) and os.path.getsize(path) > 200_000:
            with open(path, encoding="utf-8", errors="ignore") as f: tail = f.read()[-100_000:]
            with open(path, "w", encoding="utf-8") as f: f.write(tail)
        with open(path, "a", encoding="utf-8") as f: f.writelines(l + "\n" for l in lines)
    except OSError: pass


def _repair(missing, acts, warns):                         # 缺依赖自动补装（无人值守，仅缺失时才触发联网）
    if getattr(sys, "frozen", False):                      # 打包版绝不允许调用 pip：sys.executable 就是 exe 自身，会自我反复拉起
        warns.append("打包版检测到依赖探测缺失（已内置，忽略）：%s" % "、".join(d["模块"] for d in missing))
        return
    pkgs = ["%s==%s" % (d["包"], d["要求"]) if d.get("要求") else d["包"] for d in missing]
    try:
        r = _sub([sys.executable, "-m", "pip", "install", *pkgs, "-i", MIRROR, "--disable-pip-version-check"], timeout=600)
        ok = r.returncode == 0
    except Exception:
        ok = False
    acts.append({"类别": "[依赖修复]", "变更": "自动安装 " + " ".join(pkgs), "说明": "成功" if ok else "失败（将进入受限模式，请联网后运行 setup_env.bat）"})
    if not ok: warns.append("依赖自动修复失败：%s" % "、".join(pkgs))


def _report(D, cfg, acts, warns, dur, rpt):                # 环境检测报告（纯文本）
    hw, app = D["hw"], D["app"]
    L = ["=" * 64,
         "迷你世界沙盒多开面板 · 环境检测报告",
         "生成时间: %s    适配耗时: %.2fs    主机: %s" % (_now(), dur, D["os"]["host"]),
         "=" * 64,
         "[一] 操作系统 : %s   架构: %s   Windows环境: %s" % (D["os"]["name"], D["os"]["arch"], "是" if D["os"]["win"] else "否"),
         "[二] 硬件配置 :",
         "     CPU   : %s（%d 逻辑线程）" % (hw["cpu_name"], hw["cpu_threads"]),
         "     内存   : 共 %.1f GB / 可用 %.1f GB" % (hw["ram_total_gb"], hw["ram_free_gb"]),
         "     显卡   : %s" % ("、".join(hw["gpu"]) or "未检测到"),
         "     磁盘   : 项目盘 可用 %.1f GB / 共 %.1f GB" % (hw["disk_free_gb"], hw["disk_total_gb"]),
         "     显示器 : %d 台  %s" % (len(hw["monitors"]), "；".join(("主屏" if m["primary"] else "副屏") + " %dx%d @(%d,%d)" % (m["w"], m["h"], m["x"], m["y"]) for m in hw["monitors"]) or "未知"),
         "[三] 运行时   : Python %s（%d位, %s, venv=%s）" % (D["py"]["ver"], D["py"]["bits"], D["py"]["exe"], "是" if D["py"]["venv"] else "否"),
         "[四] 依赖项检测 :"]
    for d in D["deps"]:
        L.append("     %-9s %-26s %-12s %s" % (d["模块"], (d["包"] + " " + (d["版本"] or "")).strip(), d["状态"], ("要求" + d["要求"]) if d["要求"] else ""))
    L += ["[五] 应用资源 :",
          "     游戏EXE  : %s" % (app["game"] or "未找到（可在面板中浏览选择）"),
          "     Sandboxie: 运行=%s（Start.exe %s / 服务 %s）  服务SbieSvc: %s  可用沙盒: %d 个" % (
              app.get("run_dir") or "未找到", _vtxt(_ver(os.path.join(app.get("run_dir") or "", "Start.exe"))), _vtxt(app.get("svc_ver")),
              "运行中" if app["svc"] else ("未检测到" if app["svc"] is False else "无法判定"), len(app["boxes"])),
          "     流程模板 : %d 张，缺失: %s" % (app["tpl_n"], "、".join(app["tpl_missing"]) or "无"),
          "[六] 适配结论 : 运行模式=%s  性能档=%s  建议最大同时沙盒=%d" % (MODE_TXT.get(cfg["run_mode"], cfg["run_mode"]), cfg["perf_tier"], cfg["max_boxes"])]
    L += ["     [提醒] " + w for w in warns]
    L.append("[七] 适配动作明细 :")
    L += ["     %s %s —— %s" % (a["类别"], a["变更"], a["说明"]) for a in acts]
    L += ["=" * 64, "说明：本报告每次启动面板时自动刷新；同类JSON见 _env_report.json，适配过程见 _env_adapt.log。"]
    return _out(rpt, "\n".join(L) + "\n")


def ensure(cfg_path=None):                                 # 入口：检测→适配→回写config→报告/日志；任何异常都不阻断面板
    t0 = time.time(); cfg_path = cfg_path or os.path.join(BASE, "config.json")
    logf = os.path.join(BASE, "_env_adapt.log"); rpt = os.path.join(BASE, "_env_report.txt"); rptj = os.path.join(BASE, "_env_report.json")
    try:
        try: cfg = json.load(open(cfg_path, encoding="utf-8"))
        except Exception: cfg = {}
        if not isinstance(cfg, dict): cfg = {}
        if getattr(sys, "frozen", False):                 # 打包版：跳过 Python/venv/依赖检测，只查两个外部依赖
            return _frozen_ensure(cfg, cfg_path, logf, rpt)
        D = {"os": detect_os(), "hw": detect_hw(), "py": detect_py(), "deps": detect_deps()}
        acts, warns = [], []
        missing = [d for d in D["deps"] if d["状态"] == "缺失"]
        if missing: _repair(missing, acts, warns); D["deps"] = detect_deps()
        D["app"] = detect_app(cfg)
        a2, w2 = adapt_cfg(cfg, D); acts += a2; warns += w2
        try: json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except OSError: acts.append({"类别": "[配置写回]", "变更": "config.json 写入失败", "说明": "配置将在本次运行内生效，下次启动重试"})
        dur = time.time() - t0
        rpt = _report(D, cfg, acts, warns, dur, rpt)
        try: _out(rptj, json.dumps({"generated": _now(), "duration_s": round(dur, 3), "detect": D, "adapted_cfg": cfg, "actions": acts, "warnings": warns}, ensure_ascii=False, indent=2))
        except Exception: pass
        _log_append(logf, ["", "=" * 64, "[%s] 环境适配会话（%s，耗时%.2fs）" % (_now(), D["os"]["name"], dur)]
                    + ["%s %s —— %s" % (a["类别"], a["变更"], a["说明"]) for a in acts]
                    + ["[提醒] " + w for w in warns]
                    + ["[结论] 运行模式=%s 性能档=%s 建议最大沙盒=%d；报告=%s" % (cfg["run_mode"], cfg["perf_tier"], cfg["max_boxes"], rpt)])
        summ = "适配完成：运行模式=%s | 性能档=%s | 建议最大沙盒=%d | 耗时%.2fs" % (MODE_TXT.get(cfg["run_mode"], cfg["run_mode"]), cfg["perf_tier"], cfg["max_boxes"], dur)
        slog = [summ] + ["%s %s" % (a["类别"], a["变更"]) for a in acts if a["类别"] != "[依赖修复]"][:5] + ["[提醒] " + w for w in warns[:2]] + ["检测报告 %s | 适配日志 %s（数据目录）" % (os.path.basename(rpt), os.path.basename(logf))]
        return {"win": D["os"]["win"], "run_mode": cfg["run_mode"], "perf_tier": cfg["perf_tier"], "max_boxes": cfg["max_boxes"],
                "report": rpt, "report_json": rptj, "log": logf, "actions": acts, "warnings": warns, "summary": summ, "startup_log": slog}
    except Exception as e:                                 # 兜底：适配层自身异常绝不影响面板启动
        _log_append(logf, ["[%s] [适配异常] %r（已忽略，面板继续启动）" % (_now(), e)])
        win = sys.platform == "win32"
        return {"win": win, "run_mode": "full" if win else "unsupported", "perf_tier": "standard", "max_boxes": 1,
                "report": rpt, "report_json": rptj, "log": logf, "actions": [], "warnings": ["适配层异常：%r" % e],
                "summary": "环境适配异常（已降级启动）", "startup_log": ["[适配异常] %r（已降级，面板继续启动）" % e]}


def _dialog(title, msg, icon=0x10):                        # 提示框：Windows用原生，其它系统用tkinter/控制台
    if sys.platform == "win32":
        try: ctypes.windll.user32.MessageBoxW(0, msg, title, icon); return
        except Exception: pass
    try:
        import tkinter, tkinter.messagebox as mb
        r = tkinter.Tk(); r.withdraw(); mb.showerror(title, msg); r.destroy()
    except Exception: print("%s\n%s" % (title, msg), file=sys.stderr)


def abort_unsupported(R):                                  # 非Windows：优雅退出（报告/日志已生成）
    _log_append(R.get("log") or os.path.join(BASE, "_env_adapt.log"), ["[%s] [运行模式] 当前系统非Windows，沙盒多开不可用，已生成检测报告并退出" % _now()])
    _dialog("环境不支持", "当前系统为 %s。沙盒多开依赖 Windows 版 Sandboxie，无法在此系统运行。\n\n已完成环境检测：\n%s\n%s" % (platform.system(), R.get("report"), R.get("log")), 0x40)


def abort_deps(R, err):                                    # 依赖异常：提示+崩溃日志（不静默闪退）
    try:
        with open(os.path.join(BASE, "_crash.log"), "a", encoding="utf-8") as f:
            f.write("%s 依赖导入失败: %r\n" % (_now(), err))
    except OSError: pass
    tip = ("这是打包版 exe 的内部组件缺失（正常发布不会出现）：请重新下载完整 mnsj.exe，"
           "或把 exe 放在非中文/非压缩包内的普通目录再试。\n详见数据目录下的 _crash.log") \
          if getattr(sys, "frozen", False) else \
          ("已尝试自动修复未成功。请联网后运行 setup_env.bat 重建环境。\n详见数据目录下的 _env_adapt.log")
    _dialog("面板启动失败", "依赖导入失败：%r\n\n%s" % (err, tip))


if __name__ == "__main__":
    e = ensure()
    print(e["summary"])
    print("环境检测报告:", e["report"], "\n适配结果日志:", e["log"])