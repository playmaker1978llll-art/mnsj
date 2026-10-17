# -*- coding: utf-8 -*-
"""诊断v23：点进入游戏后60秒连拍，判断是否掉线回登录。日志 _selftest.txt"""
import sys, time
sys.path.insert(0, r"E:\mnsj\panel")
import core, capture, match, flow

R = r"E:\mnsj\panel\_selftest.txt"


def w(line):
    with open(R, "a", encoding="utf-8") as f: f.write(line + "\n")


open(R, "w", encoding="utf-8").close()
w("=== 诊断v23 ===")
core.kill("New_Box"); time.sleep(4)
core.run("New_Box", r"E:\mnsj\miniworldLauncher\Polaris.exe")
hw = None
for _ in range(90):
    time.sleep(1)
    if (tw := core.top_window("New_Box")): hw = tw; break
flow.set_size(hw[0], 1620, 759)
time.sleep(16)
flow.click_abs(hw[0], *flow.win_abs(hw[0], 0.5, 0.69)) if hasattr(flow, "win_abs") else flow.click_rel(hw[0], 0.5, 0.69)
w("已点进入游戏")
for tag, sec in (("t0", 0), ("t5", 5), ("t15", 15), ("t30", 30), ("t60", 60)):
    if sec: time.sleep(sec - (0 if tag == "t0" else {5: 5, 15: 10, 30: 15, 60: 30}[tag]))
    img = capture.snap(hw[0], True)
    match.imwrite(rf"E:\mnsj\panel\templates\diag_{tag}.png", img)
    w(f"{tag}: std={img.std():.0f} at_login={flow.at_login(hw[0], 0.6)}")
core.kill("New_Box")