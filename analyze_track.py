#!/usr/bin/env python3
"""
analyze_track.py — 诊断：把一条轨迹拆成逐段物理量
==================================================
计算全部来自 track_check.track_series()，本文件**不做任何物理计算**。

（早期版本自己算了一份，位移残差写成 `abs(seg - spd*dt)` 而 `spd=seg/dt`，
是个恒等式，永远得 0 —— 诊断脚本比被测代码更不可信。现在只负责展示。）

用法：
    python analyze_track.py                     # 生成一条 5.2km 样例
    python analyze_track.py 3.0 6.0             # 距离 km / 配速
    python analyze_track.py fake_payload.json   # 分析已有 payload
"""
import json
import sys

import joyrun
import track_check


def _load(path):
    for enc in ("utf-8", "gbk"):
        try:
            with open(path, encoding=enc) as f:
                return json.load(f)
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"[!] {path} 编码无法识别")


def main():
    args = sys.argv[1:]
    if args and args[0].endswith(".json"):
        payload = _load(args[0])
        label = args[0]
    else:
        dist = float(args[0]) if args else 5.2
        pace = float(args[1]) if len(args) > 1 else 5.7
        ref = joyrun.synthetic_ref(22.52897, 114.03204, pace=pace,
                                   city="深圳市", province="广东省",
                                   jitter=False, rotate_deg=90)
        payload = joyrun.FakeRun(ref, dist, pace, 1762560000, sampleinterval=5).build()
        label = f"合成操场 {dist}km @{pace}"

    print(f"### {label}")
    print(track_check.check_payload(payload))

    durs = (track_check.parse_seconds(payload.get("durations"))
            or track_check.parse_durations(payload["stepcontent"], payload.get("second")))
    S = track_check.track_series(track_check.parse_content(payload["content"]), durs)
    print("\n  #    距离   时长    速度    曲率     侧加速   位移残差")
    order = sorted(range(len(S["seg"])), key=lambda i: -S["seg"][i])[:6]
    for i in order:
        c = S["curv"][i] if i < len(S["curv"]) else 0.0
        lat = S["lat"][i] if i < len(S["lat"]) else 0.0
        jmp = S["jump"][i] if i < len(S["jump"]) else 0.0
        print(f"{i:4d} {S['seg'][i]:7.1f} {S['dts'][i]:6.1f} {S['v_raw'][i]:7.2f} "
              f"{c:8.4f} {lat:8.2f} {jmp:8.2f}")


if __name__ == "__main__":
    main()
