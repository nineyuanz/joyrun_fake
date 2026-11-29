#!/usr/bin/env python3
"""
track_check.py — 跑步轨迹「人类可跑性」校验
=============================================
输入一条 content 点列 + 每段时长，输出物理量并判定这条轨迹是否可能由人跑出来。

判定维度（都是跑者生理/物理硬约束，不是风格偏好）：
  1. 速度包络    每段速度落在人类跑步区间，且全程匀速性合理
  2. 纵向加速度  加速/减速不能超过肌肉极限（含急动度 jerk）
  3. 侧向加速度  v²/R 决定过弯能不能站住，人跑 ≤3 m/s² 量级
  4. 最小转弯半径 人跑步不会原地 180° 折返（<2m）
  5. 位置连续性  相邻采样点位移必须与速度自洽，突然跳几米 = GPS 瞬移/换道瞬移
  6. 曲率连续性  曲率不能跳变（真实路径有缓和段，且 GPS 噪声是连续漂移）
  7. 自交        参考项（绕圈跑压到上一圈路径是正常现象，不参与判定）
  8. 距离/时长自洽

用法：
    from track_check import check_track, check_payload
    rep = check_payload(payload)
    rep.ok / rep.metrics / rep.issues
"""
import json
import math

from .geo_math import angle_diff, bearing_rad, haversine_m, percentiles, seg_cross, seg_intersection


# ────────────────────────── 结果容器 ──────────────────────────
class Report:
    def __init__(self):
        self.ok = True
        self.metrics = {}
        self.issues = []          # [(level, code, msg)]  level: FAIL / WARN

    def fail(self, code, msg):
        self.ok = False
        self.issues.append(("FAIL", code, msg))

    def warn(self, code, msg):
        self.issues.append(("WARN", code, msg))

    def __str__(self):
        head = "PASS" if self.ok else "FAIL"
        lines = [f"[{head}] 轨迹人类可跑性校验"]
        m = self.metrics
        if m:
            lines.append(
                f"  点 {m['n']}  里程 {m['dist']:.0f}m  时长 {m['dur']:.0f}s  "
                f"均速 {m['v_mean']:.2f} m/s ({m['pace']:.2f} min/km)")
            lines.append(
                f"  速度 {m['v_min']:.2f}~{m['v_max']:.2f} m/s (p99 {m['v_p99']:.2f})  CV {m['v_cv']:.2f}")
            lines.append(
                f"  纵加速 p99 {m['acc_p99']:.2f} / max {m['acc_max']:.2f} m/s²   "
                f"急动度 p99 {m['jerk_p99']:.1f} m/s³")
            lines.append(
                f"  侧加速 p99 {m['lat_p99']:.2f} / max {m['lat_max']:.2f} m/s²   "
                f"最小转弯半径 {m['r_min']:.1f} m")
            lines.append(
                f"  位移残差 max {m['jump_max']:.2f} m (p99 {m['jump_p99']:.2f})   "
                f"曲率跳变 max {m['dk_max']:.4f} 1/m²   自交 {m['self_int']}")
        for lv, code, msg in self.issues:
            lines.append(f"  {lv} [{code}] {msg}")
        return "\n".join(lines)


# ────────────────────────── 逐段物理量 ──────────────────────────
def track_series(pts, dts):
    """把点列 + 时长拆成逐段物理量。check_track 与诊断脚本共用这一份，
    避免出现第二套实现（旧 analyze_track 的位移残差就退化成了恒等式）。"""
    n = min(len(pts), len(dts) + 1)
    pts = pts[:n]
    dts = [float(d) for d in dts[:n - 1]]

    seg = [haversine_m(pts[i], pts[i + 1]) for i in range(n - 1)]
    v_raw = [seg[i] / max(dts[i], 1e-6) for i in range(len(seg))]
    v = []
    for i in range(len(seg)):
        lo, hi = max(0, i - 1), min(len(seg), i + 2)
        v.append(sum(seg[lo:hi]) / max(sum(dts[lo:hi]), 1e-6))

    # 转向率 / 曲率：两点（2 段）窗口
    # dθ 是"相邻两条弦方向之差"，对应一段弧的转角，分母必须是**一段**的时间/长度。
    # 早期用 4 段窗口却除以 4 段时间，侧向加速度被系统性低估 4 倍。
    omega, curv, v_turn = [], [], []
    for i in range(1, n - 1):
        dth = angle_diff(bearing_rad(pts[i - 1], pts[i]), bearing_rad(pts[i], pts[i + 1]))
        dt = 0.5 * (dts[i - 1] + dts[i])
        ds = 0.5 * (seg[i - 1] + seg[i])
        omega.append(dth / max(dt, 1e-6))
        curv.append(dth / max(ds, 1e-6))
        v_turn.append((seg[i - 1] + seg[i]) / max(dts[i - 1] + dts[i], 1e-6))

    acc = [(v[i + 1] - v[i]) / max(dts[i + 1], 1e-6) for i in range(len(v) - 1)]
    jerk = [(acc[i + 1] - acc[i]) / max(dts[i + 1], 1e-6) for i in range(len(acc) - 1)]

    # 位移残差：用相邻段速度外推该段应有位移，偏离过大 = 瞬移
    jump = []
    for i in range(1, len(seg) - 1):
        expect = 0.5 * (seg[i - 1] * dts[i] / dts[i - 1] + seg[i + 1] * dts[i] / dts[i + 1])
        jump.append(abs(seg[i] - expect))

    lat = [v_turn[i] * abs(omega[i]) for i in range(len(omega))]
    dk = [abs(curv[i + 1] - curv[i]) for i in range(len(curv) - 1)]

    # 3 点中值滤波后的曲率：去掉单点 GPS 毛刺，同时保留真实的急弯
    med_curv = []
    for i in range(len(curv)):
        lo, hi = max(0, i - 1), min(len(curv), i + 2)
        med_curv.append(sorted(abs(c) for c in curv[lo:hi])[(hi - lo) // 2])

    return {"n": n, "pts": pts, "dts": dts, "seg": seg, "v_raw": v_raw, "v": v,
            "omega": omega, "curv": curv, "v_turn": v_turn, "acc": acc,
            "jerk": jerk, "jump": jump, "lat": lat, "dk": dk,
            "med_curv": med_curv}


# ────────────────────────── 主校验 ──────────────────────────
def check_track(pts, dts, meter=None, second=None, sampleinterval=5.0,
                expect_loop=None, approx_dts=False):
    """pts: [(lat,lon)]；dts: 每段时长（len 比 pts 少 1）。
    返回 Report。expect_loop=None 时自动判断（首末点近 → 绕圈）。
    approx_dts=True 表示 dts 是按采样间隔均分出来的近似值（真机 stepcontent
    只有距离没有时长），此时不做时长一致性判定。"""
    rep = Report()
    n = min(len(pts), len(dts) + 1)
    pts = pts[:n]
    dts = [float(d) for d in dts[:n - 1]]
    if n < 8:
        rep.fail("TOO_SHORT", f"点数 {n} 太少，无法判定")
        return rep

    S = track_series(pts, dts)
    seg, v, v_raw = S["seg"], S["v"], S["v_raw"]
    lat, acc, jerk = S["lat"], S["acc"], S["jerk"]
    jump, dk = S["jump"], S["dk"]

    dist = sum(seg)
    dur = sum(dts)
    if meter and abs(dist - meter) / max(meter, 1) > 0.05:
        rep.fail("DIST_MISMATCH",
                 f"点列实际长度 {dist:.0f}m 与上报 meter {meter}m 偏差 >5%（App 会按 content 重算距离）")
    if second and not approx_dts and abs(dur - second) / max(second, 1) > 0.03:
        rep.fail("TIME_MISMATCH", f"分段时长合计 {dur:.0f}s 与 second {second}s 偏差 >3%")

    # 最小转弯半径：中值滤波后的最大曲率（不用 p99，p99 会把唯一一个急弯丢掉）
    r_min = 1.0 / max(max(S["med_curv"], default=0.0), 1e-6)

    # —— 自交（排除起点 40m 邻域：绕圈每圈都会经过起点线）——
    self_int = 0
    home = pts[0]
    guard = max(2, int(30.0 / max(1e-6, dist / max(n, 1))))
    step = 2 if n < 600 else 4
    for i in range(0, n - 1, step):
        for j in range(i + guard + 2, n - 1, step):
            a, b, c, d = pts[i], pts[i + 1], pts[j], pts[j + 1]
            if not seg_cross(a, b, c, d):
                continue
            x = seg_intersection(a, b, c, d)
            if x and haversine_m(home, x) < 40.0:
                continue
            self_int += 1

    # —— 汇总 ——
    v_mean = dist / max(dur, 1e-6)
    p = percentiles(v_raw, [0.99])
    pa = percentiles([abs(a) for a in acc], [0.99])
    pj = percentiles([abs(a) for a in jerk], [0.99])
    pl = percentiles(lat, [0.99])
    pjump = percentiles(jump, [0.99])
    rep.metrics = {
        "n": n, "dist": dist, "dur": dur, "v_mean": v_mean,
        "pace": dur / 60.0 / max(dist / 1000.0, 1e-6),
        "v_min": min(v_raw), "v_max": max(v_raw), "v_p99": p[0],
        "v_cv": (math.sqrt(sum((x - v_mean) ** 2 for x in v) / max(1, len(v) - 1))
                 / max(v_mean, 1e-6)) if len(v) > 1 else 0.0,
        "acc_p99": pa[0],
        "acc_max": max((abs(a) for a in acc), default=0.0),
        "jerk_p99": pj[0],
        "lat_p99": pl[0], "lat_max": max(lat, default=0.0),
        "r_min": r_min,
        "jump_max": max(jump, default=0.0), "jump_p99": pjump[0],
        "dk_max": max(dk, default=0.0), "self_int": self_int,
        "closed": haversine_m(pts[0], pts[-1]),
    }
    m = rep.metrics

    # ── 判定阈值（跑步，非骑行/非步行）──
    if m["v_max"] > 7.0:
        rep.fail("SPEED_MAX", f"单段速度 {m['v_max']:.2f} m/s（>{7.0}，折合 {1000/m['v_max']/60:.2f} min/km）人类跑不出来")
    elif m["v_max"] > 6.0:
        rep.warn("SPEED_MAX", f"单段速度 {m['v_max']:.2f} m/s 偏高（可能只是 GPS 噪声）")
    if m["v_min"] < 0.8:
        rep.fail("SPEED_MIN", f"单段速度 {m['v_min']:.2f} m/s 过低（无暂停却几乎站住）")
    if m["v_cv"] > 0.35:
        rep.fail("SPEED_CV", f"速度变异系数 {m['v_cv']:.2f} 过大，忽快忽慢不连续")

    if m["acc_max"] > 4.0:
        rep.fail("ACC_MAX", f"纵向加速度峰值 {m['acc_max']:.2f} m/s² 超过人类极限")
    if m["acc_p99"] > 2.5:
        rep.warn("ACC_P99", f"纵向加速度 p99 {m['acc_p99']:.2f} m/s² 偏大")
    if m["jerk_p99"] > 12.0:
        rep.fail("JERK", f"急动度 p99 {m['jerk_p99']:.1f} m/s³，加速度变化过于突兀")

    if m["lat_max"] > 5.0:
        rep.fail("LAT_MAX", f"侧向加速度峰值 {m['lat_max']:.2f} m/s²，人过这个弯会滑出去")
    elif m["lat_max"] > 3.0:
        rep.warn("LAT_MAX", f"侧向加速度峰值 {m['lat_max']:.2f} m/s² 偏大")
    if m["r_min"] < 2.0:
        rep.fail("R_MIN", f"最小转弯半径 {m['r_min']:.1f} m，人跑不出这种折角")

    if m["jump_max"] > 8.0:
        rep.fail("TELEPORT", f"相邻点位移残差 {m['jump_max']:.1f} m，轨迹出现瞬移（换道/换圈跳变）")
    elif m["jump_max"] > 5.0:
        rep.warn("JUMP", f"位移残差 {m['jump_max']:.1f} m 偏大")

    if m["dk_max"] > 0.06:
        rep.fail("CURV_JUMP", f"曲率单步跳变 {m['dk_max']:.3f} 1/m²，路径有折角")

    if m["self_int"] > 400:
        rep.warn("SELF_INT", f"自交 {m['self_int']} 处偏多，检查是否圈层错位")

    if expect_loop is None:
        expect_loop = m["closed"] < 60.0
    if expect_loop and m["closed"] > 60.0:
        rep.warn("NOT_CLOSED", f"首末点相距 {m['closed']:.0f}m，与绕圈轨迹不符")

    return rep


def drop_dup_points(pts, dts=None):
    """去掉相邻重复坐标，并把该段时长并入下一段。

    真机 content 里常有连续同点（GPS 静止/弱信号），留着会让"单段速度 0.05m/s"
    和"转弯半径 0.8m"这类假 FAIL 冒出来——那不是记录有问题，是重复点让曲率
    估算炸了。总时长不变。
    """
    if not pts:
        return pts, (dts or [])
    out_p, out_d = [pts[0]], []
    pend = 0.0
    for i in range(1, len(pts)):
        seg_d = float(dts[i - 1]) if dts and i - 1 < len(dts) else 0.0
        if pts[i] == out_p[-1]:
            pend += seg_d
            continue
        out_p.append(pts[i])
        out_d.append(seg_d + pend)
        pend = 0.0
    if pend and out_d:
        out_d[-1] += pend
    return out_p, out_d


def check_payload(payload, **kw):
    """直接校验 joyrun FakeRun.build() 产出的 payload 或服务端 runrecord。"""
    durs = parse_seconds(payload.get("durations"))
    approx = False
    if not durs:
        durs, approx = parse_durations_ex(payload.get("stepcontent", ""),
                                          payload.get("second"))
    pts, durs = drop_dup_points(parse_content(payload.get("content", "")), durs)
    kw.setdefault("approx_dts", approx)
    return check_track(pts, durs,
                       meter=payload.get("meter"), second=payload.get("second"), **kw)


# ────────────────────────── 解析 ──────────────────────────
def parse_content(s):
    """服务端 content 三种形态都吃：
       '[-34132812,-118126177]-[...]'（e6 整数，'-' 分隔）
       '[[-34.13,-118.12],[...]]'（JSON 数组，浮点）
    """
    if not s:
        return []
    s = s.strip()
    if s.startswith("[") and s.endswith("]") and "]-[" not in s:
        pairs = json.loads(s)
        out = []
        for p in pairs:
            la, lo = float(p[0]), float(p[1])
            out.append((la / 1e6, lo / 1e6) if abs(la) > 90 else (la, lo))
        return out
    s = s.replace("]-[", "],[")
    s = s[1:] if s.startswith("[") else s
    s = s[:-1] if s.endswith("]") else s
    out = []
    for chunk in s.split("],"):
        chunk = chunk.strip().strip("[]").strip()
        if not chunk:
            continue
        a, b = chunk.split(",")[:2]
        la, lo = float(a), float(b)
        out.append((la / 1e6, lo / 1e6) if abs(la) > 90 else (la, lo))
    return out


def parse_seconds(s):
    """durations 字段：'[5.05,4.98,...]' → 每段秒数（新版工具内部字段，不上传）"""
    if not s:
        return []
    try:
        arr = json.loads(s) if isinstance(s, str) else s
    except Exception:
        return []
    out = []
    for x in arr:
        try:
            out.append(float(x))
        except (TypeError, ValueError):
            return []
    return out


def parse_durations_ex(s, total_second=None):
    """stepcontent → (每段秒数, 是否均分近似)。

    第二值有两种语义，靠总量区分：
      - 5.47 真机 / 新版工具：[步数, 该段米数]，Σ第二值 ≈ meter（0.89~0.99×）
      - 旧版工具 payload：[步数, 该段秒数]，Σ第二值 ≈ second
    给了 total_second 且 Σ 明显不等于它 → 按米处理，用采样段均分总时长
    （真机 5s 采样，second/段数 ≈ 5s）。均分是近似，调用方应跳过时长判定。
    """
    if not s:
        return [], False
    try:
        arr = json.loads(s) if isinstance(s, str) else s
    except Exception:
        return [], False
    if not arr:
        return [], False
    vals = [float(p[1]) for p in arr]
    if total_second:
        total = float(total_second)
        if abs(sum(vals) - total) <= max(1.0, total * 0.2):
            return vals, False
        return [total / len(vals)] * len(vals), True
    return vals, False


def parse_durations(s, total_second=None):
    return parse_durations_ex(s, total_second)[0]


# 兼容旧调用方
_parse_content = parse_content
_parse_durations = parse_durations


if __name__ == "__main__":
    import sys
    for path in sys.argv[1:]:
        for enc in ("utf-8", "gbk"):
            try:
                with open(path, encoding=enc) as f:
                    rec = json.load(f)
                break
            except UnicodeDecodeError:
                continue
        print(f"\n### {path}")
        print(check_payload(rec))
