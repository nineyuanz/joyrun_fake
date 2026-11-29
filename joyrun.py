#!/usr/bin/env python3
"""
joyrun.py — 悦跑圈跑步记录生成 / 上传工具
=========================================
原理：悦跑圈 App 跑步结束后通过 POST /po.aspx 把 runrecord 上传到服务端，
     请求用 MD5 签名鉴权（无额外设备绑定强校验）。本脚本完整复刻该协议：
     1) 用短信码登录或现成 uid/sid 取得会话
     2) 拉取你自己的历史真实记录作为"模板"（轨迹形状 / 配速 / 步频 / 海拔特征）
     3) 以模板生成一条新的、统计特征一致的"跑步记录"
     4) 签名后上传，记录即出现在 App 的历史列表中

用法（示例见 README.md）:
    python joyrun.py login  --phone 13800000000 --code 1234
    python joyrun.py export --out ref.json
    python joyrun.py fake   --ref ref.json --fid 100000001 --distance 5.2 \
        --pace 5.8 --start "2026-11-08 07:12" --loops 13 --shift 0.0021,0.0035 \
        --upload
"""
import argparse
import json
import math
import os
import random
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from hashlib import md5
from urllib.parse import quote

import requests

from geo_math import M_PER_DEG_LAT, bearing_rad, haversine_m, m_per_deg_lon

try:                                   # 轨迹可跑性校验（同目录模块）
    from track_check import check_payload as track_check_payload
except Exception:                      # 单独拷走 joyrun.py 时不致命
    track_check_payload = None

try:                                   # 地理可行性校验（需要联网查 OSM）
    from geo_check import check_payload as geo_check_payload
except Exception:
    geo_check_payload = None

BASE_URL = "https://api.thejoyrun.com"
VERSION = "0.1.0"

# 盐值可通过环境变量覆盖，便于协议版本变化时无需改代码。
SALT_V1 = os.environ.get(
    "JOYRUN_SALT_V1", "1fd6e28fd158406995f77727b35bf20a"
)  # 旧 V1（body signature），5.47 已不再使用
SALT_V2 = os.environ.get(
    "JOYRUN_SALT_V2", "e89f31136b43ba02fd4586bbfab3f580"
)  # 新 V2（_sign header）= native getSecret() 返回值，逆向确认

# ── 设备指纹：默认值取自公开测试环境，登录后抓一次包即可校准 ─────────────
#    全部支持环境变量覆盖，避免把真机标识写进仓库。

def _device_id() -> str:
    """App 侧 64bit hex 设备 ID（APP_DEV_INFO 里那个"imei"位）。

    Android 10+ 普通应用拿不到真 IMEI，App 自己生成一个 16 位 hex 持久化。
    全 0 是显眼占位，所以这里首次运行随机生成并落盘固定：同一账号的设备
    指纹必须稳定，每次变反而像换机。
    优先级：JOYRUN_IMEI 环境变量 > 设备文件 > 新生成。
    """
    env = os.environ.get("JOYRUN_IMEI", "").strip()
    if env:
        return env
    path = os.environ.get("JOYRUN_DEVICE_FILE", ".joyrun_device")
    try:
        with open(path, encoding="utf-8") as f:
            cached = f.read().strip().lower()
        if len(cached) == 16 and all(c in "0123456789abcdef" for c in cached):
            return cached
    except OSError:
        pass
    fresh = uuid.uuid4().hex[:16]
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(fresh)
        os.chmod(path, 0o600)
    except OSError:
        pass  # 只读目录下退化为进程内随机，不影响请求
    return fresh


DEVICE = {
    "MODELTYPE": os.environ.get("JOYRUN_MODELTYPE", "M2012K11AC"),
    "SYSVERSION": os.environ.get("JOYRUN_SYSVERSION", "14"),
    "APPVERSION": os.environ.get("JOYRUN_APPVERSION", "5.47.14"),
    "MODELIMEI": _device_id(),  # 64bit hex 持久化 ID（非真 IMEI）
    "CHANNEL": os.environ.get("JOYRUN_CHANNEL", "xiaomi"),
}

LOGIN_CACHE = os.environ.get("JOYRUN_LOGIN_CACHE", "joyrun_login.json")


def md5_upper(s) -> str:
    return md5(str(s).encode("utf-8")).hexdigest().upper()


def sign_params(params: dict, uid, sid, salt: str) -> str:
    """params 按 key 排序 → ''.join(k+str(v)) → md5(salt + uid + sid) 大写"""
    if not uid:
        uid = sid = ""
    ps = "".join("".join((k, str(v))) for k, v in sorted(params.items()))
    return md5_upper(f"{ps}{salt}{uid}{sid}")


# ────────────────────────── GCJ02 → WGS84 纠偏 ──────────────────────────
def _transform_lat(x, y):
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x, y):
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def gcj02_to_wgs84(lat, lon):
    """迭代反解，精度 <1m。悦跑圈上传 WGS84；高德/腾讯拾取坐标是 GCJ02 必须纠偏。"""
    if not (73.66 < lon < 135.05 and 3.86 < lat < 53.55):  # 境外无偏移
        return lat, lon
    a = 6378245.0
    ee = 0.00669342162296594323
    wlat, wlon = lat, lon
    for _ in range(3):
        dlat = _transform_lat(wlon - 105.0, wlat - 35.0)
        dlon = _transform_lon(wlon - 105.0, wlat - 35.0)
        radlat = wlat / 180.0 * math.pi
        magic = math.sin(radlat)
        magic = 1 - ee * magic * magic
        sqrtmagic = math.sqrt(magic)
        dlat = (dlat * 180.0) / ((a * (1 - ee)) / (magic * sqrtmagic) * math.pi)
        dlon = (dlon * 180.0) / (a / sqrtmagic * math.cos(radlat) * math.pi)
        wlat, wlon = lat - dlat, lon - dlon
    return wlat, wlon


def _resample(pts, step=2.0):
    """按弧长等距重采样（闭合轨迹自动闭环）。"""
    if len(pts) < 8:
        return list(pts)
    closed = haversine_m(pts[0], pts[-1]) < 30.0
    loop = list(pts) + ([pts[0]] if closed else [])
    seg = [haversine_m(loop[i], loop[i + 1]) for i in range(len(loop) - 1)]
    total = sum(seg)
    if total < step * 4:
        return list(pts)
    cum = [0.0]
    for s in seg:
        cum.append(cum[-1] + s)
    import bisect
    n = max(8, int(round(total / step)))
    out = []
    for k in range(n):
        s = total * k / n
        j = min(len(seg) - 1, max(0, bisect.bisect_right(cum, s) - 1))
        f = (s - cum[j]) / seg[j] if seg[j] > 1e-9 else 0.0
        out.append((loop[j][0] + (loop[j + 1][0] - loop[j][0]) * f,
                    loop[j][1] + (loop[j + 1][1] - loop[j][1]) * f))
    return out


def needs_clean(pts, step=2.0, ratio=2.0, turn_deg=50.0):
    """模板是否需要清洗。

    注意：重采样会把跳步摊平成等距，单看步长比是查不出来的（踩过这个坑），
    必须看**转角**——5m 的横向瞬移在 2m 采样下表现为 60°+ 的方向突变，
    而 36.5m 半径的弯道每 2m 只转 3.1°，两者差一个数量级。
    """
    rs = _resample(pts, step)
    if len(rs) < 8:
        return False
    seg = [haversine_m(rs[i], rs[i + 1]) for i in range(len(rs) - 1)]
    med = sorted(seg)[len(seg) // 2]
    if med > 1e-6 and max(seg) / med > ratio:
        return True
    for i in range(1, len(seg)):
        b1 = bearing_rad(rs[i - 1], rs[i])
        b2 = bearing_rad(rs[i], rs[i + 1])
        d = abs((b2 - b1 + math.pi) % (2 * math.pi) - math.pi)
        if math.degrees(d) > turn_deg:
            return True
    return False


def clean_track(pts, step=2.0, win=7, passes=3):
    """重采样 + 宽窗移动平均，压掉模板里的 GPS 跳点和折角。

    模板若是旧版工具生成的记录（带圈间瞬移），不清洗就会把 5m 的横向跳变
    和 0.47 1/m² 的曲率折角原样带进新轨迹 —— 新记录照样不是人能跑的。
    跳变是**持续整圈的刚性位移**（阶跃，不是单点毛刺），窄窗平滑去不掉，
    必须用宽窗：重采样到 2m 后取 ±14m 窗口做 3 次均值。
    36.5m 半径的弯道经此仍保留 30m 以上半径（实测），不影响操场识别。
    """
    out = _resample(pts, step)
    m = len(out)
    if m < 8:
        return out
    closed = haversine_m(out[0], out[-1]) < 30.0
    for _ in range(passes):
        new = []
        for i in range(m):
            if closed:
                idx = [(i + k) % m for k in range(-win, win + 1)]
            else:
                idx = [min(max(i + k, 0), m - 1) for k in range(-win, win + 1)]
            la = sum(out[j][0] for j in idx) / len(idx)
            lo = sum(out[j][1] for j in idx) / len(idx)
            new.append((la, lo))
        out = new
    return out


# ────────────────────────── API 客户端 ──────────────────────────
class JoyrunClient:
    def __init__(self, uid=0, sid=""):
        self.uid = int(uid or 0)
        self.sid = str(sid or "")
        self.session = requests.Session()
        self.session.headers.update({
            "Accept-Language": "en_US",
            "User-Agent": "okhttp/3.10.0",
            "Host": "api.thejoyrun.com",
            "Connection": "Keep-Alive",
        })
        # 版本/设备头与登录态无关：未登录也必须带，否则 /user/login/phonecode
        # 直接返回 ret=102「App 版本过旧」，短信码登录根本走不到验码那一步。
        self._apply_device()
        if self.uid and self.sid:
            self._apply_login()

    def _apply_device(self):
        self.session.headers.update({
            "MODELTYPE": DEVICE["MODELTYPE"],
            "SYSVERSION": DEVICE["SYSVERSION"],
            "APPVERSION": DEVICE["APPVERSION"],
            "Accept-Language": "zh_CN",
        })
        self.session.headers["APP_DEV_INFO"] = (
            f"Android#{DEVICE['APPVERSION']}#{DEVICE['MODELTYPE']}#"
            f"{DEVICE['SYSVERSION']}#{DEVICE['MODELIMEI']}#{self.uid}#{DEVICE['CHANNEL']}"
        )

    def _apply_login(self):
        # 5.47 新协议：ypcookie 顺序改为 uid=..&sid=..，并带 URL-encoded Cookie
        cookie = f"uid={self.uid}&sid={self.sid}"
        self.session.headers["ypcookie"] = cookie
        self.session.cookies.clear()
        self.session.cookies.set("ypcookie", quote(cookie).lower())
        self._apply_device()

    # —— 请求模板：5.47 只发 V2 header `_sign`，body 里只放业务参数+timestamp ——
    def _request(self, method, path, params=None):
        params = dict(params or {})
        ts = int(time.time())
        payload = {**params, "timestamp": ts}
        sign2 = sign_params(payload, self.uid, self.sid, SALT_V2)
        url = f"{BASE_URL}{path}"
        headers = {"_sign": sign2}
        if method == "GET":
            r = self.session.get(url, params=payload, headers=headers, timeout=20)
        else:
            r = self.session.post(url, data=payload, headers=headers, timeout=20)
        r.raise_for_status()
        data = r.json()
        if data.get("ret") != "0":
            raise RuntimeError(f"API {path} ret={data.get('ret')} msg={data.get('msg')} "
                               f"body={json.dumps(data, ensure_ascii=False)[:400]}")
        return data

    # —— 登录 ——
    def login_sms(self, phone, code):
        params = {"phoneNumber": phone, "identifyingCode": code}
        data = self._request("GET", "//user/login/phonecode", params)
        self.sid = data["data"]["sid"]
        self.uid = int(data["data"]["user"]["uid"])
        self._apply_login()
        with open(LOGIN_CACHE, "w", encoding="utf-8") as f:
            json.dump({"uid": self.uid, "sid": self.sid}, f)
        print(f"[+] 登录成功 uid={self.uid} sid={self.sid}（已缓存到 {LOGIN_CACHE}）")
        return self.uid, self.sid

    def login_password(self, username, password):
        params = {"username": username, "pwd": md5_upper(password)}
        data = self._request("GET", "//user/login/normal", params)
        self.sid = data["data"]["sid"]
        self.uid = int(data["data"]["user"]["uid"])
        self._apply_login()
        with open(LOGIN_CACHE, "w", encoding="utf-8") as f:
            json.dump({"uid": self.uid, "sid": self.sid}, f)
        print(f"[+] 登录成功 uid={self.uid} sid={self.sid}（已缓存）")
        return self.uid, self.sid

    # —— 数据导出（做模板用）——
    def list_records(self):
        data = self._request("POST", "/userRunList.aspx", {"year": 0})
        return data["datas"]  # [{fid, ...}]

    def get_record(self, fid):
        data = self._request("POST", "/Run/GetInfo.aspx", {"fid": fid, "wgs": 1})
        return data["runrecord"]

    def export_all(self, out_path):
        recs = self.list_records()
        print(f"[+] 共 {len(recs)} 条记录")
        out = []
        for i, item in enumerate(recs):
            fid = item["fid"]
            try:
                rec = self.get_record(fid)
                out.append(rec)
                m = rec.get("meter", 0)
                s = rec.get("second", 1)
                print(f"    [{i+1}/{len(recs)}] fid={fid} {m/1000:.2f}km 配速{s/60/m*1000:.2f}min/km")
                time.sleep(0.8)  # 温柔一点
            except Exception as e:
                print(f"    [!] fid={fid} 拉取失败: {e}")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        print(f"[+] 已保存 {len(out)} 条到 {out_path}")

    # —— 上传：把 FakeRun 生成的记录映射成 5.47 po.aspx 字段 ——
    def upload_record(self, p, province=None, city=None):
        po = {
            "wgs": 1,
            "runid": p["runid"],
            "type": 1,
            "meter": p["meter"],
            "second": p["second"],
            "content": p["content"],
            "nodetime": p.get("nodetime", ""),
            "pausetime": "",
            "stepcontent": p["stepcontent"],
            "stepremark": "",
            "province": province or p.get("province") or "北京市",
            "city": city or p.get("city") or "北京",
            "memo": "",
            "lasttime": p["lasttime"],
            "starttime": p["starttime"],
            "private": 0,
            "nomoment": 1,
            "sampleinterval": p.get("sampleinterval", 5),
            "totalsteps": p.get("totalsteps", 0),
            "timeDistance": p.get("timeDistance", ""),
        }
        # 海拔 / 心率 可选：为空则整条不提交（App 不显示对应卡片）
        if p.get("altitude"):
            po["altitude"] = p["altitude"]
        hr = p.get("heartrate", "")
        if hr and hr != "[]":
            po["heartrate"] = hr
            po["heartratesource"] = "1"
        return self._request("POST", "/po.aspx", po)


# ────────────────────────── 模板解析 ──────────────────────────
def parse_content(content_str):
    """服务端 content: '[-34132812,-118126177]-[...]' (e6 整数) → [(lat,lon) 浮点]
    负坐标存在，不能按 '-' 切分；统一替换 ']-[' 后整体解析。"""
    if not content_str:
        return []
    s = content_str.strip()
    if s.startswith("[") and s.endswith("]") and "]-[" not in s:
        pairs = json.loads(s)  # 已经是 json 数组（我们自己上传的格式回读）
        return [(float(p[0]) / 1000000.0, float(p[1]) / 1000000.0)
                if abs(p[0]) > 90 else (float(p[0]), float(p[1])) for p in pairs]
    s = s.replace("]-[", "],[")
    if s.startswith("[") :
        s = s[1:]
    if s.endswith("]"):
        s = s[:-1]
    pts = []
    for chunk in s.split("],"):
        chunk = chunk.strip().strip("[]").strip()
        if not chunk:
            continue
        a, b = chunk.split(",")[:2]
        v = (float(a), float(b))
        pts.append((v[0] / 1000000.0, v[1] / 1000000.0) if abs(v[0]) > 90 else v)
    return pts


def parse_list_field(v):
    """runrecord 里的 heartrate/altitude 是 json 数组字符串"""
    if not v or v == "[]":
        return []
    if isinstance(v, list):
        return v
    return json.loads(v)


# ────────────────────────── 伪造记录生成器 ──────────────────────────
class FakeRun:
    """
    以真实记录为模板生成新记录。
    - 轨迹：模板点列循环拼接（loops 圈），整体平移 (dlat,dlon)，点级 ±2.5m 抖动，
      每圈起始错位，速度曲线驱动点距 —— 拒绝完美几何图形。
    - 配速：基础 pace × (1 + 慢正弦漂移 ±4%) × (1 + 点级噪声 ±8%)
    - 步频：模板步频 ±6 步/分漂移，步长自动校验 (0.75~1.35m)
    - 海拔：模板序列循环 + ±0.3m 噪声
    - 心率：可选模板映射到新时长
    """
    def __init__(self, ref_record, distance_km, pace_min_km, start_ts,
                 loops=None, shift=(0.0, 0.0), stride_freq=None, sampleinterval=5,
                 with_heartrate=True, with_altitude=True, clean_ref=None):
        self.ref = ref_record
        self.distance_km = distance_km
        self.pace = pace_min_km                # min/km
        self.start_ts = int(start_ts)
        self.sampleinterval = sampleinterval
        self.shift = shift
        self.with_heartrate = with_heartrate
        self.with_altitude = with_altitude

        # —— 模板特征 ——
        # 脏模板（旧版生成、带圈间瞬移）先清洗；clean_ref=False 强制不清洗
        _raw = parse_content(ref_record.get("content", ""))
        do_clean = needs_clean(_raw) if clean_ref is None else clean_ref
        self.ref_points = clean_track(_raw) if do_clean else _raw
        ref_pace = ref_record["second"] / 60.0 / (ref_record["meter"] / 1000.0)
        self.base_cadence = stride_freq or self._infer_cadence(ref_record, ref_pace)
        self.ref_altitude = parse_list_field(ref_record.get("altitude"))
        self.ref_heartrate = parse_list_field(ref_record.get("heartrate"))

        n_loops = loops or max(1, round(distance_km / max(0.3, ref_record["meter"] / 1000.0)))
        self.loops = n_loops

    # —— 步频推断：悦跑圈部分老记录无步频，按配速给个生理合理值 ——
    def _infer_cadence(self, rec, ref_pace):
        sc = rec.get("stepcontent")
        if sc and sc != "":
            try:
                steps = json.loads(sc) if isinstance(sc, str) else sc
                total_steps = sum(int(p[0]) for p in steps)
                total_t = sum(float(p[1]) for p in steps)
                if total_t > 0:
                    return total_steps / total_t * 60.0
            except Exception:
                pass
        # 配速→步频经验: 5:00→178, 6:00→170, 7:00→162
        return max(155.0, min(185.0, 190.0 - (ref_pace - 5.0) * 8.0))

    def _build_track(self, n_loops):
        src = self.ref_points
        if len(src) < 8:
            raise RuntimeError("模板记录没有可用的轨迹点（可能是跑步机/室内记录）")
        # 每圈点数按"模板一圈时长/采样间隔"对齐
        pts_per_loop = max(len(src), 1)
        out = []
        for lp in range(n_loops):
            # 每圈整体错位一点，避免圈圈完全重合
            off = random.uniform(-0.00004, 0.00004)
            for i in range(pts_per_loop):
                idx = (i + lp * 3) % len(src)          # 起始错位
                la, lo = src[idx]
                la += self.shift[0] + off + random.uniform(-2.5e-5, 2.5e-5)
                lo += self.shift[1] + off + random.uniform(-2.5e-5, 2.5e-5)
                out.append((la, lo))
        return out

    def _ar1(self, n, sigma, rho=0.88):
        """一阶自回归噪声 AR(1)。真实 GPS/配速/心率误差是**时间相关**的平滑漂移，
        逐点独立白噪声是合成数据最容易被识别的特征（频谱是平的，真实信号是低频主导）。"""
        out = []
        v = random.gauss(0.0, sigma)
        step = sigma * math.sqrt(max(1e-9, 1.0 - rho * rho))
        for _ in range(n):
            v = rho * v + random.gauss(0.0, step)
            out.append(v)
        return out

    def _walk(self, step_dists):
        """沿模板闭合轨迹按累积里程行走，保证相邻点实际间距 = step_dists。

        横向偏移必须是**沿弧长的连续函数**：
        旧实现给每一圈随机一个固定横向偏移，圈/圈交界处位置瞬间跳 2~5m，
        等于跑者一帧之内横移三米 —— 物理上不可能，也是"轨迹一眼假"的主因
        （实测位移残差 7~34m、非起点自交 77~157 处）。
        现在改成低频正弦叠加的走线摆动 + 连续自回归漂移，全程无跳变。
        """
        src = self.ref_points
        if len(src) < 4:
            raise RuntimeError("模板记录没有可用的轨迹点（可能是室内/跑步机记录），请加 --synthetic")
        loop = list(src) + [src[0]]
        seg = [haversine_m(loop[i], loop[i + 1]) for i in range(len(loop) - 1)]
        total = sum(seg)
        if total <= 1.0:
            raise RuntimeError("模板轨迹点数过密或退化，改用 --synthetic")
        cum = [0.0]
        for s in seg:
            cum.append(cum[-1] + s)
        import bisect

        def at(s):
            s %= total
            j = bisect.bisect_right(cum, s) - 1
            j = max(0, min(j, len(seg) - 1))
            f = (s - cum[j]) / seg[j] if seg[j] > 1e-9 else 0.0
            return (loop[j][0] + (loop[j + 1][0] - loop[j][0]) * f,
                    loop[j][1] + (loop[j + 1][1] - loop[j][1]) * f)

        n = len(step_dists)
        lat0 = sum(p[0] for p in src) / len(src)
        m_lat = M_PER_DEG_LAT
        m_lon = m_per_deg_lon(lat0)

        # —— 走线摆动：2 个低频正弦叠加（跑道上真实跑者会自然左右游走 1~2m）——
        # 周期 120~700m，即几十秒到几分钟一次缓慢漂移，永不跳变
        wl = [random.uniform(120, 280), random.uniform(320, 720)]
        wa = [random.uniform(0.45, 1.10), random.uniform(0.70, 1.70)]
        wp = [random.uniform(0, 2 * math.pi), random.uniform(0, 2 * math.pi)]

        # —— 真实 GPS 误差三件套（全部自回归，非白噪声）——
        # 1) 慢漂移：楼体/树冠多径让整条轨迹缓慢偏移，一跑下来能偏几米
        drift_la = self._ar1(n, 4.5e-6, 0.995)
        drift_lo = self._ar1(n, 4.5e-6, 0.995)
        # 2) 短程相关抖动：相邻点误差高度相关（rho≈0.92，消费级 GPS 经卡尔曼滤波后的表现）
        jit_la = self._ar1(n, 1.1e-6, 0.92)
        jit_lo = self._ar1(n, 1.1e-6, 0.92)
        # 3) 起步卫星未收敛：前 30~60s 误差偏大，逐步收小
        warm_n = max(4, min(n, int(random.uniform(35, 60) / self.sampleinterval)))

        out = []
        acc = 0.0
        start = random.uniform(0, total)          # 随机起点，每次轨迹不完全重合
        for i, d in enumerate(step_dists):
            # 注意：先按**当前**累积里程取点，再把本段距离累加进去。
            # 顺序反了会让第 i 段走成 d[i+1]，把 10s 的弱信号段错配给 5s 的采样，
            # 速度凭空翻倍（实测 6.9 m/s）。
            s = start + acc
            la, lo = at(s)
            # 该点处切向 → 左法向（米制单位向量），用于施加横向走线
            la2, lo2 = at(s + 1.0)
            dy = (la2 - la) * m_lat
            dx = (lo2 - lo) * m_lon
            ln = math.hypot(dx, dy)
            if ln > 1e-9:
                nx, ny = -dy / ln, dx / ln
            else:
                nx, ny = 0.0, 0.0
            off = sum(wa[k] * math.sin(2 * math.pi * acc / wl[k] + wp[k]) for k in range(2))
            la += ny * off / m_lat
            lo += nx * off / m_lon
            # 起步阶段误差放大（GPS 冷启动），之后收敛
            w = (1.0 + 2.2 * (1.0 - i / warm_n)) if i < warm_n else 1.0
            la += self.shift[0] + (drift_la[i] + jit_la[i]) * w
            lo += self.shift[1] + (drift_lo[i] + jit_lo[i]) * w
            out.append((la, lo))
            acc += d
        return out

    def _pace_factor_series(self, n):
        """配速系数 = 速度倍数（>1 更快）。
        热身慢 → 稳定小起伏 → 末段提速；噪声用 AR(1)（真人配速是连续漂移，
        不会逐点跳变）；长距离叠加后程掉速（真实跑者多为 positive split）。"""
        noise = self._ar1(n, 0.010, 0.95)
        out = []
        for i in range(n):
            x = i / max(n - 1, 1)
            if x < 0.12:          # 起步热身：慢 → 正常
                base = 0.90 + (x / 0.12) * 0.10
            elif x < 0.80:        # 稳定段：小起伏
                base = 1.0 + 0.022 * math.sin((x - 0.12) * 9.0)
            else:                 # 末段提速
                base = 1.0 + ((x - 0.80) / 0.20) * 0.06
            # 长距离（≥8km）后 1/4 掉速，符合真人耐力衰减
            if self.distance_km >= 8.0 and x > 0.75:
                base -= (x - 0.75) / 0.25 * random.uniform(0.015, 0.032)
            out.append(base + noise[i])
        return out

    def build(self):
        # second 是全局时钟：先定 second，点数、配速基准全部由它派生，保证自洽
        sec_total = int(round(self.distance_km * self.pace * 60
                              * (1 + random.uniform(-0.005, 0.005))))
        target_m = self.distance_km * 1000.0
        base_speed = target_m / sec_total             # m/s

        # —— 采样间隔：正常 5s；GPS 弱信号时偶发 10s（真实 App 就是这样）——
        n_est = max(2, math.ceil(sec_total / self.sampleinterval))
        durs = [self.sampleinterval + random.uniform(-0.15, 0.15) for _ in range(n_est)]
        for i in range(len(durs)):
            if random.random() < 0.03:                # ~3% 的段信号弱 → 间隔翻倍
                durs[i] *= 2.0
        _sc = sec_total / sum(durs)
        durs = [d * _sc for d in durs]
        n_points = len(durs)

        # —— 速度曲线（自回归噪声，非逐点白噪声）——
        pace_factors = self._pace_factor_series(n_points)
        speeds = [base_speed * pf for pf in pace_factors]
        # 距离 = 速度 × 时长（物理自洽）；再归一化保证总里程精确
        step_dists = [speeds[i] * durs[i] for i in range(n_points)]
        _k = target_m / max(1e-9, sum(step_dists))
        step_dists = [d * _k for d in step_dists]
        track = self._walk(step_dists)

        altitude, content, stepcontent, timeDistance = [], [], [], []
        durations = []
        nodetime = []
        cur_meter = 0.0
        next_node_km = 1.0
        cadence_now = self.base_cadence

        alt_src = self.ref_altitude or [43.0]
        hr_src = self.ref_heartrate or []

        # —— 传感器/生理噪声：全部自回归，保证曲线连续（真实信号不会逐点跳变）——
        cad_noise = self._ar1(n_points, 2.4, 0.90)     # 步频：缓慢起伏
        alt_noise = self._ar1(n_points, 0.09, 0.95)    # 气压高度计：慢漂移

        for i in range(n_points):
            pf = pace_factors[i]
            d_m = step_dists[i]
            cur_meter += d_m

            # —— 轨迹（e6 整数格式，悦跑圈标准：lat*1e6）——
            la, lo = track[i]
            content.append(f"[{int(round(la * 1000000))},{int(round(lo * 1000000))}]")

            # —— 海拔：模板序列平滑重采样 + 自回归噪声（气压计是慢漂移，不是白噪声）——
            if len(alt_src) > 1:
                x = i / max(n_points - 1, 1) * (len(alt_src) - 1)
                lo_i = int(x)
                hi_i = min(lo_i + 1, len(alt_src) - 1)
                frac = x - lo_i
                a = alt_src[lo_i] * (1 - frac) + alt_src[hi_i] * frac + alt_noise[i]
            else:
                a = alt_src[0] + alt_noise[i]
            altitude.append(round(a, 2))

            # —— 步频：热身偏低 → 稳定起伏 → 后程疲劳微降；自回归噪声；与配速正相关 ——
            if i % 3 == 0:  # 每 15s 更新一次（真人步频变化是连续的，不会每点跳）
                xx = i / max(n_points - 1, 1)
                warm = -7.0 * (1 - xx / 0.10) if xx < 0.10 else 0.0   # 热身偏低
                wave = 4.5 * math.sin(xx * 7.0)                        # 长周期起伏
                fatigue = -2.5 * max(0.0, (xx - 0.80) / 0.20)          # 后程疲劳掉步频
                cadence_now = (self.base_cadence + warm + wave + fatigue
                               + cad_noise[i] + (pf - 1.0) * 10.0)
                cadence_now = max(155.0, min(182.0, cadence_now))
            t_i = durs[i]
            steps_i = max(6, int(round(cadence_now / 60.0 * t_i)))
            # 真机 stepcontent 第二值是「该段米数」，不是秒：
            # 22 条真实记录的 Σ第二值 ≈ meter（0.89~0.99×），与 second 无关
            # （Σ/second 在 2.3~3.1 之间乱跳）。段时长另存 durations 供本地校验。
            stepcontent.append([steps_i, round(d_m, 2)])
            durations.append(round(t_i, 2))

            timeDistance.append(int(round(cur_meter)))

            # —— 每公里节点（坐标 e6 整数）——
            if cur_meter >= next_node_km * 1000:
                node_second = int(self.pace * 60 * next_node_km * (1 + random.uniform(-0.01, 0.01)))
                nodetime.append(json.dumps([
                    int(next_node_km * 1000), node_second,
                    int(round(la * 1000000)), int(round(lo * 1000000)),
                    len([d for d in timeDistance if d <= next_node_km * 1000]),
                ], separators=(",", ":")))
                next_node_km += 1.0

        totalsteps = sum(p[0] for p in stepcontent)
        meter = timeDistance[-1]
        second = sec_total
        lasttime = self.start_ts + second
        dateline = lasttime + random.randint(12, 19)   # 结束→上传 12~19s 自然延迟

        # —— 心率（可选）：取模板均值水平，形状按生理模型重建 ——
        # 心脏漂移必须是**单调上升**；直接重采样模板会继承模板自身的低频起伏，
        # 导致漂移方向随机（实测会出现 -15bpm 的反向漂移，一眼假）。
        heartrate = []
        if self.with_heartrate and len(hr_src) > 4:
            hr_base = sum(hr_src) / float(len(hr_src))
            hr_noise = self._ar1(n_points, 0.8, 0.90)     # 短程抖动
            hr_wob = self._ar1(n_points, 2.0, 0.985)      # 中段低频自然波动
            drift_total = random.uniform(5.0, 11.0)       # 恒定配速下心率缓慢上漂
            warm_n = max(2, int(random.uniform(90, 150) / self.sampleinterval))
            for i in range(n_points):
                x = i / max(n_points - 1, 1)
                hr = hr_base + hr_wob[i]
                hr += drift_total * x                     # 心脏漂移（单调）
                hr += (pace_factors[i] - 1.0) * 15.0      # 配速快则心率高
                if i < warm_n:                            # 起步心率从低爬升
                    hr -= 9.0 * (1.0 - i / warm_n)
                hr += hr_noise[i]
                heartrate.append(int(round(max(70.0, min(200.0, hr)))))

        payload = {
            "altitude": (json.dumps(altitude, separators=(",", ":")) if self.with_altitude else ""),
            "private": 0,
            "dateline": dateline,
            "city": self.ref.get("city", "") or "北京",
            "starttime": self.start_ts,
            "type": 1,  # 跑步
            "content": "-".join(content),
            "second": second,
            "stepcontent": json.dumps(stepcontent, separators=(",", ":")),
            "durations": json.dumps(durations, separators=(",", ":")),
            "province": self.ref.get("province", "") or "北京市",
            "stepremark": "",
            "runid": uuid.uuid4().hex,
            "sampleinterval": self.sampleinterval,
            "wgs": 1,
            "nomoment": 1,
            "meter": meter,
            "heartrate": json.dumps(heartrate, separators=(",", ":")) if heartrate else "[]",
            "totalsteps": totalsteps,
            "nodetime": "-".join(nodetime) if nodetime else "",
            "lasttime": lasttime,
            "pausetime": "",
            "timeDistance": json.dumps(timeDistance, separators=(",", ":")),
        }
        return payload

    @staticmethod
    def sanity_check(payload):
        """上传前自检：所有字段统计自洽性"""
        warn = []
        meter = payload["meter"]
        second = payload["second"]
        pace = second / 60 / (meter / 1000)
        if not (2.5 <= pace <= 12):
            warn.append(f"配速 {pace:.2f} min/km 超出人类范围")
        if meter / second > 6.0:   # >21.6 km/h
            warn.append("瞬时速度过高（>21.6km/h）")
        totalsteps = payload["totalsteps"]
        step_len = meter / max(totalsteps, 1)
        if not (0.6 <= step_len <= 1.6):
            warn.append(f"平均步长 {step_len:.2f}m 异常")
        td = json.loads(payload["timeDistance"])
        if td[-1] != meter:
            warn.append("timeDistance 末值与 meter 不一致")
        content_n = payload["content"].count("[")
        expect_n = math.ceil(second / payload["sampleinterval"])
        if abs(content_n - expect_n) > 2:
            warn.append(f"轨迹点数 {content_n} 与时长推算 {expect_n} 偏差大")
        if payload["starttime"] >= payload["lasttime"]:
            warn.append("时间区间错误")
        hr = json.loads(payload["heartrate"])
        if hr and (max(hr) > 210 or min(hr) < 60):
            warn.append(f"心率范围异常 [{min(hr)},{max(hr)}]")
        return warn


# ────────────────────────── GPX 轨迹读取 ──────────────────────────
def load_track_gpx(path, gcj=False):
    tree = ET.parse(path)
    pts = []
    for trkpt in tree.iter("{http://www.topografix.com/GPX/1/1}trkpt"):
        la, lo = float(trkpt.get("lat")), float(trkpt.get("lon"))
        if gcj:
            la, lo = gcj02_to_wgs84(la, lo)
        pts.append((la, lo))
    if not pts:
        raise RuntimeError(f"{path} 中没有 <trkpt>")
    return pts


# ────────────────────────── 合成模板（无历史数据时用） ──────────────────────────
def _stadium_xy(R, L):
    """标准操场（400m 田径跑道）形状：两直道 + 两半圆弯道。
    返回 (perimeter, f)；f(s) 给弧长 s 返回局部平面坐标 (x东, y北, 单位米)。"""
    P = 2 * L + 2 * math.pi * R
    half = L / 2.0

    def f(s):
        s %= P
        if s < L:                                   # 底边直道：左→右
            return (-half + s, -R)
        s -= L
        if s < math.pi * R:                         # 右侧半圆
            ang = -math.pi / 2 + s / R
            return (half + R * math.cos(ang), R * math.sin(ang))
        s -= math.pi * R
        if s < L:                                   # 顶边直道：右→左
            return (half - s, R)
        s -= L
        ang = math.pi / 2 + s / R                    # 左侧半圆
        return (-half + R * math.cos(ang), R * math.sin(ang))

    return P, f


def synthetic_ref(lat=39.9855, lon=116.3066, n=240, pace=6.0,
                  city="北京", province="北京市", radius_m=None, jitter=True, rotate_deg=0.0):
    """生成一条标准操场（400m 田径跑道：两直道+两半圆）的合成模板记录（不触网）。
    radius_m: 弯道半径（米），默认 36.5 → 标准 400m 跑道（直道 84.39m）。
    rotate_deg: 跑道整体旋转角度（顺时针、度）。0=直道东西向；90=直道南北向。
    jitter=False: 精确定位——圆心就用 (lat, lon)，不随机平移/缩放。"""
    R = 36.5 if radius_m is None else float(radius_m)   # 弯道半径
    L = 84.39                                            # 每段直道长（标准跑道）
    lat0, lon0 = lat, lon
    if jitter:
        sc = random.uniform(0.9, 1.1)
        R *= sc
        L *= sc
        lat0 += random.uniform(-0.0002, 0.0002)
        lon0 += random.uniform(-0.0004, 0.0004)
        jn = 2.5e-6
    else:
        jn = 1.0e-6
    P, f = _stadium_xy(R, L)
    rad = math.radians(rotate_deg)
    cos_r, sin_r = math.cos(rad), math.sin(rad)
    mph = M_PER_DEG_LAT
    mplon = m_per_deg_lon(lat0)
    pts = []
    for i in range(n):
        s = P * i / n
        x, y = f(s)
        xr = x * cos_r - y * sin_r                 # 旋转
        yr = x * sin_r + y * cos_r
        la = lat0 + yr / mph + random.uniform(-jn, jn)
        lo = lon0 + xr / mplon + random.uniform(-jn, jn)
        pts.append((la, lo))
    content = "-".join(f"[{la:.6f},{lo:.6f}]" for la, lo in pts)
    # 与真机一致：stepcontent = [步数, 该段米数]；段时长放 durations（不上传）
    seg_m = 4000.0 / n
    seg_s = (4000.0 / 1000.0 * pace * 60) / n
    stepcontent = [[max(6, int(round(165.0 / 60.0 * seg_s + random.uniform(-1.5, 1.5)))),
                    round(seg_m * random.uniform(0.96, 1.04), 2)] for _ in range(n)]
    durations = [round(seg_s, 2) for _ in range(n)]
    # 海拔：操场近平地，只做微小起伏（累计爬升≈0，与真实操场一致）
    altitude = [round(43.0 + random.uniform(-0.15, 0.15), 2) for _ in range(n)]
    heartrate = [int(125 + 22 * math.sin(i / 35.0) + random.uniform(-2, 2)) for i in range(n)]
    return {
        "fid": 0, "starttime": 1700000000, "endtime": 1700001320,
        "meter": 4000, "second": int(4000 / 1000.0 * pace * 60), "type": 1,
        "content": content, "stepcontent": json.dumps(stepcontent),
        "durations": json.dumps(durations),
        "altitude": json.dumps(altitude), "heartrate": json.dumps(heartrate),
        "pause": [], "city": city, "province": province, "wgs": 1,
    }


# ────────────────────────── CLI ──────────────────────────
def main():
    ap = argparse.ArgumentParser(description="悦跑圈跑步记录生成 / 上传工具")
    ap.add_argument("--version", action="version", version=f"joyrun-fake {VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("login", help="短信验证码登录，缓存 uid/sid")
    p.add_argument("--phone", required=True)
    p.add_argument("--code", required=True)

    p = sub.add_parser("loginpwd", help="账号密码登录（悦跑圈账号）")
    p.add_argument("--username", required=True)
    p.add_argument("--password", required=True)

    p = sub.add_parser("export", help="导出全部历史记录做模板")
    p.add_argument("--uid")
    p.add_argument("--sid")
    p.add_argument("--out", default="joyrun_ref.json")

    p = sub.add_parser("fake", help="以模板记录生成一条新记录")
    p.add_argument("--uid")
    p.add_argument("--sid")
    p.add_argument("--ref", default="joyrun_ref.json", help="export 导出的模板文件")
    p.add_argument("--fid", type=int, help="用哪条历史记录做模板（默认选最近一条户外跑）")
    p.add_argument("--synthetic", action="store_true",
                   help="无历史数据时用合成操场轨迹模板（配合 --lat/--lon 指定起点）")
    p.add_argument("--lat", type=float, default=None, help="精确圆心纬度（WGS84）；给了就精确定位")
    p.add_argument("--lon", type=float, default=None, help="精确圆心经度（WGS84）")
    p.add_argument("--radius-m", type=float, default=None,
                   help="合成操场弯道半径（米），默认 36.5（标准 400m 跑道）")
    p.add_argument("--rotate-deg", type=float, default=0.0,
                   help="跑道旋转角度（度）：0=直道东西向，90=直道南北向")
    p.add_argument("--city", default="北京")
    p.add_argument("--province", default="北京市")
    p.add_argument("--track-gpx", help="可选：自定义轨迹 GPX（覆盖模板轨迹）")
    p.add_argument("--gcj", action="store_true", help="GPX 坐标是高德/腾讯拾取(GCJ02)时纠偏")
    p.add_argument("--distance", type=float, required=True, help="距离 km")
    p.add_argument("--pace", type=float, required=True, help="配速 min/km，如 5.8")
    p.add_argument("--start", required=True, help="开始时间 '2026-11-08 07:12'（本地）")
    p.add_argument("--loops", type=int, help="轨迹重复圈数（默认按距离自动）")
    p.add_argument("--shift", default="0,0", help="轨迹整体平移 dlat,dlon（度），同城换场地用")
    p.add_argument("--cadence", type=float, help="指定步频（默认从模板推断）")
    p.add_argument("--no-hr", action="store_true", help="不生成/不提交心率")
    p.add_argument("--no-alt", action="store_true", help="不生成/不提交海拔")
    p.add_argument("--sampleinterval", type=int, default=5)
    p.add_argument("--dry", action="store_true", help="只生成 json 不上传")
    p.add_argument("--force", action="store_true",
                   help="校验不通过也强制上传（默认拦截）")
    p.add_argument("--snap", action="store_true",
                   help="把 --lat/--lon 吸附到最近的 OSM 真实跑道中心")
    p.add_argument("--snap-radius", type=float, default=1500,
                   help="吸附搜索半径（米），默认 1500")
    p.add_argument("--no-geo", dest="geo", action="store_false", default=True,
                   help="跳过地理可行性校验（穿楼/穿水/离网）")
    p.add_argument("--out", default="fake_payload.json")
    p.add_argument("--upload", action="store_true")

    pc = sub.add_parser("check", help="校验已有 payload / 记录的人类可跑性")
    pc.add_argument("files", nargs="+", help="fake_payload.json 或 export 导出的记录文件")
    pc.add_argument("--geo", action="store_true", help="同时做地理可行性校验（联网查 OSM）")

    pt = sub.add_parser("tracks", help="列出附近 OSM 真实跑道/场地")
    pt.add_argument("--lat", type=float, required=True)
    pt.add_argument("--lon", type=float, required=True)
    pt.add_argument("--radius", type=float, default=2000)

    # --shift 允许负值：argparse 会把 "-0.003,0.005" 当成选项，这里先粘成 --shift=...
    _argv = sys.argv[1:]
    for _i, _a in enumerate(_argv):
        if _a == "--shift" and _i + 1 < len(_argv):
            _argv[_i] = "--shift=" + _argv[_i + 1]
            del _argv[_i + 1]
            break
    args = ap.parse_args(_argv)

    if args.cmd == "login":
        c = JoyrunClient()
        c.login_sms(args.phone, args.code)
        return
    if args.cmd == "loginpwd":
        c = JoyrunClient()
        c.login_password(args.username, args.password)
        return

    if args.cmd == "tracks":
        from geo_check import find_tracks
        try:
            ts = find_tracks(args.lat, args.lon, radius_m=args.radius)
        except Exception as e:
            sys.exit(f"[!] 查询失败：{e}")
        if not ts:
            print("[!] 附近没有找到跑道/场地")
        for t in ts:
            nm = f"  {t['name']}" if t.get("name") else ""
            print(f"{t['dist_m']:6.0f}m  {t['lat']:.6f},{t['lon']:.6f}  "
                  f"拟合周长{t['lap_m']:.0f}m 半径{t['R_fit']:.1f}m → 用{t['radius_m']:.1f}m  "
                  f"朝向{t['rotate_deg']:.0f}°  rms{t['fit_rms']:.1f}  {t['note']}{nm}")
        return

    if args.cmd == "check":
        if track_check_payload is None:
            sys.exit("[!] 需要同目录的 track_check.py")
        bad = total = 0
        for path in args.files:
            for enc in ("utf-8", "gbk"):
                try:
                    with open(path, encoding=enc) as f:
                        data = json.load(f)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                print(f"[!] {path} 编码无法识别，跳过")
                continue
            recs = data if isinstance(data, list) else [data]
            for i, rec in enumerate(recs):
                total += 1
                tag = f" [{i}] fid={rec.get('fid')}" if len(recs) > 1 else ""
                print(f"\n### {path}{tag}")
                rep = track_check_payload(rec)
                print(rep)
                bad += 0 if rep.ok else 1
                if args.geo and geo_check_payload is not None:
                    try:
                        gre = geo_check_payload(rec)
                        print(gre)
                        bad += 0 if gre.ok else 1
                    except Exception as e:
                        print(f"[i] 地理校验不可用（{type(e).__name__}），跳过")
        if total:
            print(f"\n[{'!' if bad else '+'}] {total - bad}/{total} 条通过")
        return

    uid = args.uid or _cache("uid")
    sid = args.sid or _cache("sid")
    if args.cmd == "export":
        if not uid or not sid:
            sys.exit("[!] 缺少 uid/sid：先 login，或 --uid/--sid 传入（手机抓包任意请求可取）")
        JoyrunClient(uid, sid).export_all(args.out)
        return

    if args.cmd == "fake":
        use_syn = args.synthetic or not os.path.exists(args.ref)
        exact = args.lat is not None and args.lon is not None

        # —— 吸附到 OSM 真实场地：避免把操场画在街区/楼顶 ——
        if args.snap and exact:
            try:
                from geo_check import find_tracks
                cands = find_tracks(args.lat, args.lon, radius_m=args.snap_radius)
                if cands:
                    # 优先"跑道本体"，避免把 400m 跑道铺到足球场/外框上
                    tracks = [c for c in cands if c.get("is_track")]
                    t = (tracks or cands)[0]
                    print(f"[*] 吸附到 OSM 场地：{t['lat']:.6f},{t['lon']:.6f} "
                          f"(距原坐标 {t['dist_m']:.0f}m，拟合周长 {t['lap_m']:.0f}m，"
                          f"半径 {t['radius_m']:.1f}m，朝向 {t['rotate_deg']:.0f}°，"
                          f"{t['note']}，候选 {len(cands)} 个)" + ("  ← 跑道本体" if t.get("is_track") else ""))
                    args.lat, args.lon = t["lat"], t["lon"]
                    if args.rotate_deg == 0.0:
                        args.rotate_deg = t["rotate_deg"]
                    if args.radius_m is None:
                        args.radius_m = t["radius_m"]
                    exact = True
                else:
                    print("[!] 附近没找到 OSM 场地，保持原坐标")
            except Exception as e:
                print(f"[!] 吸附失败（{e}），保持原坐标")

        def mk_syn():
            if exact:
                la, lo = args.lat, args.lon
                if args.gcj:  # 高德/腾讯地图拾取的是 GCJ02，转 WGS84
                    la, lo = gcj02_to_wgs84(la, lo)
                    print(f"[*] GCJ02→WGS84 纠偏: ({args.lat},{args.lon}) → ({la:.6f},{lo:.6f})")
                r = synthetic_ref(la, lo, pace=args.pace, city=args.city,
                                  province=args.province, radius_m=args.radius_m,
                                  jitter=False, rotate_deg=args.rotate_deg)
                print(f"[*] 模板: 合成操场·精确定位 圆心=({la:.6f},{lo:.6f}) "
                      f"半长轴={args.radius_m or 90:.0f}m")
            else:
                r = synthetic_ref(pace=args.pace, city=args.city, province=args.province,
                                  radius_m=args.radius_m, jitter=True, rotate_deg=args.rotate_deg)
                print("[*] 模板: 合成操场·默认位置（未给 --lat/--lon，随机北京）")
            return r

        if use_syn:
            if not args.synthetic:
                print(f"[i] 未找到模板 {args.ref}，自动使用合成操场轨迹")
            rec = mk_syn()
        else:
            with open(args.ref, encoding="utf-8") as f:
                refs = json.load(f)
            if not refs:
                print("[i] 模板为空，使用合成操场轨迹")
                rec = mk_syn()
            elif args.fid:
                rec = next(r for r in refs if int(r["fid"]) == args.fid)
                print(f"[*] 模板: fid={rec.get('fid')} {rec['meter']/1000:.2f}km")
            else:
                rec = sorted(refs, key=lambda r: int(r.get("starttime", 0)))[-1]
                print(f"[*] 模板: fid={rec.get('fid')} {rec['meter']/1000:.2f}km "
                      f"配速 {rec['second']/60/(rec['meter']/1000):.2f}min/km")

        start_ts = int(time.mktime(time.strptime(args.start, "%Y-%m-%d %H:%M")))
        dlat, dlon = (float(x) for x in args.shift.split(","))

        # 自定义 GPX 轨迹：直接替换 ref_points（_walk 以它为行走基准）
        if args.track_gpx:
            rec = dict(rec)
            rec["content"] = "-".join(
                f"[{la:.6f},{lo:.6f}]" for la, lo in load_track_gpx(args.track_gpx, gcj=args.gcj))
            print(f"[*] 使用自定义轨迹 GPX（{rec['content'].count('[')} 点）")

        fr = FakeRun(rec, args.distance, args.pace, start_ts,
                     loops=args.loops, shift=(dlat, dlon),
                     stride_freq=args.cadence, sampleinterval=args.sampleinterval,
                     with_heartrate=not args.no_hr, with_altitude=not args.no_alt,
                     clean_ref=bool(args.track_gpx) or (not use_syn))

        payload = fr.build()

        warns = FakeRun.sanity_check(payload)
        if warns:
            print("[!] 自检警告:")
            for w in warns:
                print(f"    - {w}")
        else:
            print("[+] 自检通过")

        # —— 轨迹「人类可跑性」校验：速度/加速度/转弯半径/瞬移/折角 ——
        track_ok = True
        if track_check_payload is not None:
            rep = track_check_payload(payload)
            print(rep)
            track_ok = rep.ok
        else:
            print("[i] 未找到 track_check.py，跳过轨迹校验")

        # —— 地理可行性：轨迹是否落在真实可跑路面上（穿楼/穿水/凭空直线）——
        # 默认在生成后就跑（不只是 upload），因为用户是在地图上看轨迹的，
        # 必须在 --dry 阶段就能看到穿楼/离网报告并迭代。--no-geo 关闭。
        geo_ok = True
        if args.geo:
            if geo_check_payload is None:
                print("[i] 未找到 geo_check.py，跳过地理校验")
            else:
                try:
                    gre = geo_check_payload(payload)
                    print(gre)
                    geo_ok = gre.ok
                except Exception as e:
                    print(f"[i] 地理校验不可用（{type(e).__name__}: {e}），跳过")

        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        m, s = payload["meter"], payload["second"]
        print(f"[+] 生成完毕: {m/1000:.2f}km / {s//60}min{s%60:02d}s / "
              f"配速 {s/60/(m/1000):.2f} / {payload['totalsteps']}步 / "
              f"{len(json.loads(payload['heartrate']))}个心率点")
        print(f"    payload → {args.out}")

        if args.upload:
            if not track_ok and not args.force:
                sys.exit("[!] 轨迹未通过人类可跑性校验，已拦截上传（确认要传加 --force）")
            if not geo_ok and not args.force:
                sys.exit("[!] 轨迹未通过地理可行性校验（穿楼/穿水/离网），已拦截上传"
                         "（确认要传加 --force）")
            if not uid or not sid:
                sys.exit("[!] 上传需要 uid/sid：先 login 或 --uid/--sid")
            resp = JoyrunClient(uid, sid).upload_record(
                payload, province=args.province, city=args.city)
            if resp.get("ret") == "0":
                print(f"[+] 上传成功 fid={resp.get('fid')} fraud={resp.get('fraud')} "
                      f"msg={resp.get('msg')}")
                print("[*] 打开悦跑圈 → 我 → 运动记录 验证新记录已出现")
            else:
                print(f"[!] 上传返回异常: {json.dumps(resp, ensure_ascii=False)[:300]}")
        elif not args.dry:
            print("[*] 未上传。确认无误后加 --upload 重跑。")


def _cache(key):
    try:
        with open(LOGIN_CACHE, encoding="utf-8") as f:
            return json.load(f).get(key)
    except FileNotFoundError:
        return None


if __name__ == "__main__":
    main()
