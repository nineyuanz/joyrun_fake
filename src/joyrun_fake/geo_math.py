#!/usr/bin/env python3
"""
geo_math.py — 共用的球面/平面几何
==================================
之前 haversine_m、bearing_rad、方向谓词在 joyrun.py / track_check.py /
geo_check.py / analyze_track.py 里各有一份，且已经开始走样（诊断脚本那份
位移残差算成了恒等式）。统一到这里，只此一份。

坐标约定：
  - 经纬度用 (lat, lon) 度
  - 平面米坐标用 (x=东, y=北)，由 xy() 按给定纬度做等距投影
"""
import math

M_PER_DEG_LAT = 111320.0


def m_per_deg_lon(lat):
    return M_PER_DEG_LAT * math.cos(math.radians(lat))


def haversine_m(a, b):
    """两点 (lat,lon) 球面距离（米）"""
    R = 6371000.0
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def bearing_rad(a, b):
    """a → b 的方位角（弧度，正北为 0，顺时针）"""
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dl = lon2 - lon1
    y = math.sin(dl) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dl)
    return math.atan2(y, x)


def angle_diff(a, b):
    """两个方位角的最小差（弧度，[-π, π]）"""
    return (b - a + math.pi) % (2 * math.pi) - math.pi


def xy(pts, lat0):
    """经纬度 → 平面米坐标 (x东, y北)。几公里内误差 <0.1%。"""
    k = m_per_deg_lon(lat0)
    return [(p[1] * k, p[0] * M_PER_DEG_LAT) for p in pts]


def orient(p, q, r):
    """三点方向：1 逆时针 / -1 顺时针 / 0 共线"""
    v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)


def on_segment(p, a, b):
    """p 是否落在线段 ab 的包围盒内（配合 orient==0 判共线点）"""
    return (min(a[0], b[0]) - 1e-12 <= p[0] <= max(a[0], b[0]) + 1e-12 and
            min(a[1], b[1]) - 1e-12 <= p[1] <= max(a[1], b[1]) + 1e-12)


def seg_cross(a, b, c, d):
    """两线段**严格相交**。

    注意：端点相触、共线重叠都**不算**相交。这是刻意的——建筑外墙常常
    紧贴人行道，GPS 噪声会让轨迹贴着墙走，按"接触即穿楼"判会大量误报。
    需要"点是否在楼内"由 point_in_poly 单独负责。
    """
    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return o1 != o2 and o3 != o4


def seg_intersection(a, b, c, d):
    """两线段交点（平面）；平行/退化返回 None"""
    d1 = (b[0] - a[0], b[1] - a[1])
    d2 = (d[0] - c[0], d[1] - c[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) < 1e-18:
        return None
    t = ((c[0] - a[0]) * d2[1] - (c[1] - a[1]) * d2[0]) / den
    return (a[0] + d1[0] * t, a[1] + d1[1] * t)


def seg_dist(p, a, b):
    """点到线段的距离（平面米）"""
    px, py = p
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def point_in_poly(p, poly):
    """射线法；poly 为 [(x,y), ...]（不必首尾闭合）"""
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                inside = not inside
    return inside


def percentiles(x, ps):
    """一次排序取多个分位，避免反复 sorted"""
    if not x:
        return [0.0] * len(ps)
    s = sorted(x)
    n = len(s)
    return [s[min(n - 1, max(0, int(p * (n - 1))))] for p in ps]
