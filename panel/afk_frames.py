# -*- coding: utf-8 -*-
"""招募模板采集：全流程跑到挂机后每5秒抓6帧，日志 _selftest.txt"""
import sys, time, json, threading
sys.path.insert(0, r"E:\mnsj\panel")
import core, flow, capture, match

CFG = r"E:\mnsj\panel\config.json"
R = r"E:\mnsj\panel\_selftest.txt"
open(R, "w", encoding="utf-8").close()


def w(line):
    with open(R, "a", encoding="utf-8") as f: f.write(line + "\n")


w("=== 招募模板采集 ===")
cfg0 = json.load(open(CFG, encoding="utf-8"))
cfg = dict(cfg0); cfg["room_hours"] = 0.5
json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
core.kill("New_Box"); time.sleep(4)
b = {"on": True, "state": "已停止", "stage": "-", "deadline": 0, "restarts": 0, "hw": None}


def lg(box, msg): w(time.strftime("%H:%M:%S") + f" [{box}] {msg}")


def cget():
    try: return json.load(open(CFG, encoding="utf-8"))
    except Exception: return cfg


threading.Thread(target=flow.box_worker, args=("New_Box", b, cget, lg), daemon=True).start()
t0 = time.time()
while time.time() - t0 < 700:
    time.sleep(30)
    w(f"--- state={b['state']} stage={b['stage']}")
    if b["stage"] == "挂机中" and time.time() - t0 > 240:
        for i in range(6):                          # 挂机开始后抓6帧
            time.sleep(5)
            tw = core.top_window("New_Box")
            if tw:
                img = capture.snap(tw[0], True)
                match.imwrite(rf"E:\mnsj\panel\templates\frame_{i}.png", img)
                w(f"frame_{i} saved {img.shape} rect={core.win_rect(tw[0])}")
        break
b["on"] = False
core.kill("New_Box")
json.dump(cfg0, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
w("finished, cfg restored")