#!/usr/bin/env python3
"""
geo_check.py — 轨迹「地理可行性」校验（基于 OpenStreetMap）
=============================================================
物理校验只能证明"这条线人跑得动"，证明不了"这条线在地上存在"。
本模块回答后者：

  1. 穿楼     轨迹段与 building 多边形相交，或点落在建筑内部（含 relation 围合建筑）
  2. 穿水     轨迹段跨过 river/canal/stream/water（过桥/隧道不算）
  3. 离网     轨迹点离最近的可跑路面超过阈值（foot=no / motorroad 不算可跑）
  4. 覆盖     全程有多少比例的点压在可跑路面上

数据源：Overpass API，逐镜像重试 + 本地缓存 + 断网回退缓存。
"""
import json
import math
import os
import time

import requests

from .geo_math import (
    M_PER_DEG_LAT,
    haversine_m,
    m_per_deg_lon,
    point_in_poly,
    seg_cross,
    seg_dist,
    seg_intersection,
    xy,
)

OVERPASS = [
    "https://overpass.openstreetmap.fr/api/interpreter",   # 全球数据，实测最稳
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.osm.ch/api/interpreter",             # 仅瑞士数据，兜底
]
UA = {"User-Agent": "joyrun-track-geocheck/1.0"}
CACHE_DIR = ".osm_cache"

# 可跑路面：跑步 App 的轨迹本来就该压在这些上面。
# 不含 trunk（城市快速路无路肩），primary/secondary 保留但受 foot=no 过滤。
RUNNABLE_HIGHWAY = {
    "footway", "path", "track", "pedestrian", "living_street", "steps",
    "residential", "service", "unclassified", "cycleway", "tertiary",
    "secondary", "primary", "bridleway", "corridor", "elevator",
    "crossing", "platform", "raceway",
}


def _is_runnable(tags):
    """这条路能不能跑。OSM 里 primary 上标了 foot=no 就是不能跑的人行道缺失路段，
    之前直接按 highway 类型判定，滨河大道（foot=no, motorroad=yes）能拿 100% 覆盖。"""
    if tags.get("foot") in ("no", "private"):
        return False
    if tags.get("motorroad") == "yes":
        return False
    if tags.get("access") in ("no", "private"):
        return False
    if tags.get("highway") in RUNNABLE_HIGHWAY:
        return True
    if tags.get("leisure") in ("track", "pitch", "playground"):
        return True
    return False


# ────────────────────────── Overpass ──────────────────────────
def _overpass(q, timeout=60, tries=2):
    """查询 Overpass，逐镜像重试。失败时把所有镜像的错误都报出来，
    而不是只报最后一个（之前的坑：前四个超时、最后一个是 ProxyError，
    结果错误信息指向了最不相关的那个）。"""
    errs = []
    for attempt in range(tries):
        for url in OVERPASS:
            try:
                r = requests.post(url, data={"data": q}, headers=UA, timeout=timeout)
                if r.status_code == 200:
                    return r.json(), url
                errs.append(f"{url.split('//')[1].split('/')[0]} HTTP {r.status_code}")
                if r.status_code in (429, 504):
                    time.sleep(3)
            except Exception as e:
                errs.append(f"{url.split('//')[1].split('/')[0]} {type(e).__name__}")
        if attempt + 1 < tries:
            time.sleep(2)
    raise RuntimeError("Overpass 全部不可用：" + "; ".join(errs[-5:]))


def _cache_path(prefix, lat, lon, radius):
    """半径按 250m 分桶，避免 1200/1500 各存一份。"""
    bucket = max(250, int(round(radius / 250.0)) * 250)
    return os.path.join(CACHE_DIR, f"{prefix}{lat:.4f}_{lon:.4f}_{bucket}.json")


def _cache_load(path):
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < 86400 * 7:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def _cache_fallback(prefix, lat, lon, radius):
    """网络挂了时，找同位置、半径够大的旧缓存顶着用。"""
    if not os.path.isdir(CACHE_DIR):
        return None
    for fn in os.listdir(CACHE_DIR):
        if not fn.startswith(f"{prefix}{lat:.3f}"):
            continue
        try:
            r = int(fn.rsplit("_", 1)[1].split(".")[0])
        except Exception:
            continue
        if r >= radius:
            got = _cache_load(os.path.join(CACHE_DIR, fn))
            if got:
                return got
    return None


def fetch_context(lat, lon, radius_m=260, use_cache=True):
    """拉取该区域的路网 / 建筑 / 水域。返回 dict(ways=[...])。

    ways 元素：{"tags": {...}, "geom": [(lat,lon),...], "outer": [...], "inner": [...]}
    relation 围合建筑（小区、商场）会带 outer/inner 多个环，geom 取 outer[0] 仅供 bbox 过滤。
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = _cache_path("", lat, lon, radius_m)
    if use_cache:
        got = _cache_load(path)
        if got:
            return got

    q = f"""[out:json][timeout:40];
(
  way["highway"](around:{int(radius_m)},{lat},{lon});
  way["leisure"~"^(track|pitch|park|playground)$"](around:{int(radius_m)},{lat},{lon});
  way["building"](around:{int(radius_m)},{lat},{lon});
  relation["building"](around:{int(radius_m)},{lat},{lon});
  way["natural"="water"](around:{int(radius_m)},{lat},{lon});
  way["waterway"~"^(river|canal|stream|drain)$"](around:{int(radius_m)},{lat},{lon});
);
out geom;"""

    try:
        data, url = _overpass(q)
    except Exception:
        if use_cache:
            got = _cache_fallback("", lat, lon, radius_m)
            if got:
                return got
        raise

    ways = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if el.get("type") == "way":
            geom = [(g["lat"], g["lon"]) for g in el.get("geometry", []) if g]
            if len(geom) < 2:
                continue
            ways.append({"tags": tags, "geom": geom, "outer": [geom], "inner": []})
        elif el.get("type") == "relation" and tags.get("building"):
            outer, inner = [], []
            for m in el.get("members", []):
                if m.get("type") != "way" or not m.get("geometry"):
                    continue
                g = [(p["lat"], p["lon"]) for p in m["geometry"] if p]
                if len(g) < 3:
                    continue
                (inner if m.get("role") == "inner" else outer).append(g)
            if outer:
                ways.append({"tags": tags, "geom": outer[0],
                             "outer": outer, "inner": inner})

    out = {"ways": ways, "center": [lat, lon], "radius": radius_m,
           "fetched": int(time.time()), "src": url}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


# ────────────────────────── 校验 ──────────────────────────
class GeoReport:
    def __init__(self):
        self.ok = True
        self.metrics = {}
        self.issues = []

    def fail(self, code, msg):
        self.ok = False
        self.issues.append(("FAIL", code, msg))

    def warn(self, code, msg):
        self.issues.append(("WARN", code, msg))

    def __str__(self):
        head = "PASS" if self.ok else "FAIL"
        lines = [f"[{head}] 轨迹地理可行性校验"]
        m = self.metrics
        if m:
            lines.append(
                f"  路面覆盖 {m['on_net_pct']:.1f}%   离网最大 {m['off_max']:.0f}m   "
                f"中位偏离 {m['off_med']:.1f}m")
            lines.append(
                f"  穿楼 {m['bld_hits']} 处   穿水 {m['water_hits']} 处   "
                f"桥/隧道放行 {m['bridge_pass']} 处")
            if m.get("bbox"):
                lines.append(f"  区域 {m['bbox']}  OSM ways {m['n_ways']}")
        for lv, code, msg in self.issues:
            lines.append(f"  {lv} [{code}] {msg}")
        return "\n".join(lines)


def check_route(pts, radius_m=None, off_net_m=18.0, max_bld=0, max_water=0,
                use_cache=True, ctx=None):
    """pts: [(lat,lon)] 轨迹点。返回 GeoReport。
    radius_m=None 时按轨迹包围盒自动取（长距离折返路线也能覆盖）。"""
    rep = GeoReport()
    if len(pts) < 2:
        rep.fail("EMPTY", "没有轨迹点")
        return rep

    lat0 = sum(p[0] for p in pts) / len(pts)
    lon0 = sum(p[1] for p in pts) / len(pts)
    if radius_m is None:
        far = max(haversine_m((lat0, lon0), p) for p in pts)
        radius_m = min(2500, max(260, far + 80))
    if ctx is None:
        try:
            ctx = fetch_context(lat0, lon0, radius_m, use_cache=use_cache)
        except Exception as e:
            rep.warn("NO_OSM", f"拿不到 OSM 数据：{e}")
            return rep

    lat_min = min(p[0] for p in pts)
    lat_max = max(p[0] for p in pts)
    lon_min = min(p[1] for p in pts)
    lon_max = max(p[1] for p in pts)
    pad = 0.0015

    def near(g):
        return any(lat_min - pad <= q[0] <= lat_max + pad and
                   lon_min - pad <= q[1] <= lon_max + pad for q in g)

    ways = [w for w in ctx["ways"] if near(w["geom"])]

    P = xy(pts, lat0)
    net_seg = []
    bld = []          # [{"outer": poly, "inner": [poly]}]
    water_seg = []
    bridge_seg = []
    for w in ways:
        t = w["tags"]
        if t.get("building"):
            bld.append({"outer": [xy(g, lat0) for g in w.get("outer", [w["geom"]])],
                        "inner": [xy(g, lat0) for g in w.get("inner", [])]})
            continue
        if t.get("natural") == "water" or t.get("waterway") in ("river", "canal", "stream", "drain"):
            g = xy(w["geom"], lat0)
            water_seg.append(g)
            continue
        if _is_runnable(t):
            g = xy(w["geom"], lat0)
            for i in range(len(g) - 1):
                net_seg.append((g[i], g[i + 1]))
            if t.get("bridge") in ("yes", "viaduct") or t.get("tunnel") in ("yes", "building_passage"):
                for i in range(len(g) - 1):
                    bridge_seg.append((g[i], g[i + 1]))

    # —— 离网距离 ——
    off = [min((seg_dist(p, a, b) for a, b in net_seg), default=9999.0) for p in P]
    on_net = sum(1 for d in off if d <= off_net_m)
    off_sorted = sorted(off)
    rep.metrics.update({
        "on_net_pct": 100.0 * on_net / len(P),
        "off_max": max(off),
        "off_med": off_sorted[len(off_sorted) // 2],
        "n_ways": len(ways),
        "bbox": f"{lat_min:.4f},{lon_min:.4f} ~ {lat_max:.4f},{lon_max:.4f}",
    })

    # —— 穿楼 ——
    bld_hits = 0
    for i in range(len(P) - 1):
        a, b = P[i], P[i + 1]
        hit = False
        for bd in bld:
            inner = bd["inner"]
            if inner and (any(point_in_poly(a, q) for q in inner) or
                          any(point_in_poly(b, q) for q in inner)):
                continue
            for poly in bd["outer"]:
                if point_in_poly(a, poly) or point_in_poly(b, poly):
                    hit = True
                    break
                if any(seg_cross(a, b, poly[j], poly[j + 1]) for j in range(len(poly) - 1)):
                    hit = True
                    break
            if hit:
                break
        bld_hits += 1 if hit else 0

    # —— 穿水（过桥/隧道放行）——
    water_hits = bridge_pass = 0
    for i in range(len(P) - 1):
        a, b = P[i], P[i + 1]
        for poly in water_seg:
            if not any(seg_cross(a, b, poly[j], poly[j + 1]) for j in range(len(poly) - 1)):
                continue
            x = None
            for j in range(len(poly) - 1):
                x = seg_intersection(a, b, poly[j], poly[j + 1])
                if x:
                    break
            if x and any(seg_dist(x, c, d) <= 8.0 for c, d in bridge_seg):
                bridge_pass += 1
            else:
                water_hits += 1
            break

    rep.metrics["bld_hits"] = bld_hits
    rep.metrics["water_hits"] = water_hits
    rep.metrics["bridge_pass"] = bridge_pass

    # —— 判定 ——
    if bld_hits > max_bld:
        rep.fail("THROUGH_BUILDING",
                 f"{bld_hits} 段轨迹直接从建筑物里穿过（图上就是穿楼）")
    if water_hits > max_water:
        rep.fail("THROUGH_WATER", f"{water_hits} 段轨迹跨过水面且不在桥上")
    pct = rep.metrics["on_net_pct"]
    if pct < 90:
        rep.fail("OFF_NETWORK",
                 f"只有 {pct:.0f}% 的点在可跑路面上，这段路线大半是凭空直线")
    elif pct < 97:
        rep.warn("OFF_NETWORK", f"路面覆盖 {pct:.0f}%，局部偏离路网")
    if rep.metrics["off_med"] > 25:
        rep.fail("OFF_MEDIAN",
                 f"中位偏离可跑路面 {rep.metrics['off_med']:.0f}m，整条线整体不在路上")
    if rep.metrics["off_max"] > 60:
        rep.warn("FAR_FROM_PATH", f"最远偏离可跑路面 {rep.metrics['off_max']:.0f}m")

    return rep


def check_geo(payload, **kw):
    from .track_check import parse_content
    return check_route(parse_content(payload.get("content", "")), **kw)


# 兼容旧调用方
check_payload = check_geo


# ────────────────────────── 找真实跑道 ──────────────────────────
def fit_stadium(pts_xy, iters=25):
    """把一个闭合多边形拟合到「操场形状」：两直道 + 两半圆（Minkowski 和）。

    模型：中心 c、朝向 θ、直道半长 a、弯道半径 R。
    点到边界的距离 = dist(p, 线段[-a,a]) - R，所以对固定 (c,θ,a) 有闭式最优 R。
    用 ICP 交替优化 (a,R) 与 (c,θ)，比"包围盒取一半"准得多——
    包围盒会被旋转和看台外扩撑大（实测把 36.5m 的跑道估成 58m）。

    返回 dict(center_xy, theta_deg, R, a, lap, rms)
    """
    n = len(pts_xy)
    cx = sum(p[0] for p in pts_xy) / n
    cy = sum(p[1] for p in pts_xy) / n
    best = (0.0, 0.0)
    for i in range(n - 1):
        d = math.hypot(pts_xy[i + 1][0] - pts_xy[i][0], pts_xy[i + 1][1] - pts_xy[i][1])
        if d > best[0]:
            best = (d, math.atan2(pts_xy[i + 1][1] - pts_xy[i][1], pts_xy[i + 1][0] - pts_xy[i][0]))
    theta = best[1]

    def evaluate(th, a):
        ca, sa = math.cos(th), math.sin(th)
        ds = []
        for x, y in pts_xy:
            dx, dy = x - cx, y - cy
            u = dx * ca + dy * sa
            v = -dx * sa + dy * ca
            ds.append(math.hypot(max(abs(u) - a, 0.0), v))
        R = sum(ds) / n
        rms = math.sqrt(sum((d - R) ** 2 for d in ds) / n)
        return R, rms

    for _ in range(iters):
        bestt = None
        for k in range(-6, 7):
            th = theta + math.radians(k * 1.5)
            for a in [x * 2.0 for x in range(0, 60)]:
                R, rms = evaluate(th, a)
                if bestt is None or rms < bestt[0]:
                    bestt = (rms, th, a, R)
        rms, theta, a, R = bestt
        for a2 in [a - 2.0 + 0.2 * i for i in range(21)]:
            if a2 < 0:
                continue
            R2, rms2 = evaluate(theta, a2)
            if rms2 < rms:
                rms, a, R = rms2, a2, R2

        ca, sa = math.cos(theta), math.sin(theta)
        mx = my = 0.0
        for x, y in pts_xy:
            dx, dy = x - cx, y - cy
            u = dx * ca + dy * sa
            v = -dx * sa + dy * ca
            if abs(u) <= a:
                qx, qy = u, (R if v >= 0 else -R)
            else:
                eu = a if u > 0 else -a
                du_, dv = u - eu, v
                L = math.hypot(du_, dv) or 1.0
                qx, qy = eu + R * du_ / L, R * dv / L
            mx += dx - (qx * ca - qy * sa)
            my += dy - (qx * sa + qy * ca)
        cx += mx / n * 0.5
        cy += my / n * 0.5

    R, rms = evaluate(theta, a)
    return {"center_xy": (cx, cy), "theta_deg": math.degrees(theta) % 180,
            "R": R, "a": a, "lap": 4 * a + 2 * math.pi * R, "rms": rms}


def find_tracks(lat, lon, radius_m=2000, min_len=150, max_len=600, limit=8):
    """搜索附近 OSM 里的真实跑道/场地，返回可直接喂给 synthetic_ref 的参数。"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = _cache_path("tracks_", lat, lon, radius_m)
    got = _cache_load(path)
    if got is not None:
        return got

    q = f"""[out:json][timeout:40];
(
  way["leisure"~"^(track|pitch|stadium)$"](around:{int(radius_m)},{lat},{lon});
  way["sport"~"running|athletics"](around:{int(radius_m)},{lat},{lon});
  way["highway"="track"](around:{int(radius_m)},{lat},{lon});
);
out geom;"""
    try:
        data, _ = _overpass(q)
    except Exception:
        got = _cache_fallback("tracks_", lat, lon, radius_m)
        if got is not None:
            return got
        raise

    out = []
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        geom = [(g["lat"], g["lon"]) for g in el.get("geometry", []) if g]
        if len(geom) < 8:
            continue
        per = sum(haversine_m(geom[i], geom[i + 1]) for i in range(len(geom) - 1))
        if not (min_len <= per <= max_len):
            continue
        lat0, lon0 = geom[0]
        k = m_per_deg_lon(lat0)
        P = [((p[1] - lon0) * k, (p[0] - lat0) * M_PER_DEG_LAT) for p in geom]
        fit = fit_stadium(P)
        cx, cy = fit["center_xy"]
        clat = lat0 + cy / M_PER_DEG_LAT
        clon = lon0 + cx / k

        # lap <= 420  → 多边形比 400m 跑道还小，它本身就是跑道，用拟合半径
        # 420~520     → 场地外框（跑道+看台/缓冲带），里面按标准 400m 跑道放
        # 其它        → 形状异常，按拟合值
        lap = fit["lap"]
        if lap <= 420:
            radius, note = fit["R"], "跑道本体"
        elif lap <= 520:
            radius, note = 36.5, "场地外框，内圈按标准400m跑道"
        else:
            radius, note = fit["R"], "形状异常，按拟合"
        out.append({
            "lat": clat, "lon": clon,
            "radius_m": round(radius, 1),
            "R_fit": round(fit["R"], 1),
            "lap_m": round(lap, 1),
            "note": note,
            "is_track": lap <= 420,
            "fit_rms": round(fit["rms"], 2),
            "rotate_deg": round(fit["theta_deg"], 1),
            "perimeter_m": round(per, 1),
            "dist_m": round(haversine_m((lat, lon), (clat, clon)), 0),
            "name": el.get("tags", {}).get("name", ""),
            "tags": el.get("tags", {}),
        })
    out.sort(key=lambda x: x["dist_m"])
    out = out[:limit]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


if __name__ == "__main__":
    import sys

    from .track_check import parse_content
    for path in sys.argv[1:]:
        for enc in ("utf-8", "gbk"):
            try:
                with open(path, encoding=enc) as f:
                    rec = json.load(f)
                break
            except UnicodeDecodeError:
                continue
        print(f"\n### {path}")
        print(check_route(parse_content(rec.get("content", ""))))
