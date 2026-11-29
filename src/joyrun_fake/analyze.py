#!/usr/bin/env python3
"""
joyrun_fake.analyze — 诊断：把一条轨迹拆成逐段物理量
==================================================
计算全部来自 track_check.track_series()，本文件**不做任何物理计算**。

（早期版本自己算了一份，位移残差写成 `abs(seg - spd*dt)` 而 `spd=seg/dt`，
是个恒等式，永远得 0 —— 诊断脚本比被测代码更不可信。现在只负责展示。）

用法：
    joyrun-analyze                     # 生成一条 5.2km 样例
    joyrun-analyze 3.0 6.0             # 距离 km / 配速
    joyrun-analyze fake_payload.json   # 分析已有 payload
"""
import argparse
import json

from . import cli, track_check


def _load(path):
    for enc in ("utf-8", "gbk"):
        try:
            with open(path, encoding=enc) as f:
                return json.load(f)
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"[!] {path} 编码无法识别")


def main():
    ap = argparse.ArgumentParser(
        description="把一条轨迹拆成逐段物理量做诊断（不做物理计算）")
    ap.add_argument("payload", nargs="?", help="待分析的 payload json；不给则生成样例")
    ap.add_argument("pace", nargs="?", type=float, help="样例配速 min/km（默认 5.7）")
    a = ap.parse_args()

    if a.payload:
        if a.payload.endswith(".json"):
            payload = _load(a.payload)
            label = a.payload
        else:
            dist, pace = float(a.payload), (a.pace if a.pace is not None else 5.7)
            payload = None
    else:
        dist, pace = 5.2, (a.pace if a.pace is not None else 5.7)
        payload = None

    if payload is None:
        ref = cli.synthetic_ref(22.52897, 114.03204, pace=pace,
                                city="深圳市", province="广东省",
                                jitter=False, rotate_deg=90)
        payload = cli.FakeRun(ref, dist, pace, 1762560000, sampleinterval=5).build()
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
