"""离线冒烟测试：不触网、不需要账号，验证签名 / 解析 / 生成 / 校验。"""

import json
import math
import random
import time
from hashlib import md5

import pytest

from joyrun_fake import cli as J
from joyrun_fake import track_check


def _ref_record():
    """4km 操场跑模板（264 点，配速 5.5）。"""
    random.seed(42)
    n = 264
    cx, cy, r = 39.9855, 116.3066, 0.0018
    pts = [(cx + r * math.sin(2 * math.pi * i / n), cy + r * math.cos(2 * math.pi * i / n))
           for i in range(n)]
    content = "-".join(f"[{la * 1e6:.0f},{lo * 1e6:.0f}]" for la, lo in pts)
    stepcontent = [[random.randint(14, 16), round(random.uniform(4.8, 5.2), 2)] for _ in range(n)]
    altitude = [round(43.0 + 0.8 * math.sin(i / 10), 2) for i in range(n)]
    heartrate = [int(120 + 30 * math.sin(i / 40) + random.uniform(-2, 2)) for i in range(n)]
    return {
        "fid": 100000001, "starttime": 1700000000, "endtime": 1700001320,
        "meter": 4000, "second": 1320, "type": 1,
        "content": content, "stepcontent": json.dumps(stepcontent),
        "altitude": json.dumps(altitude), "heartrate": json.dumps(heartrate),
        "pause": [], "city": "北京", "province": "北京市", "wgs": 1,
    }


@pytest.fixture(scope="module")
def payload():
    start_ts = int(time.mktime(time.strptime("2026-11-08 07:12", "%Y-%m-%d %H:%M")))
    fr = J.FakeRun(_ref_record(), 5.2, 5.8, start_ts, loops=13, shift=(0.0021, 0.0035))
    return fr.build()


def test_sign_v1_matches_reference():
    params = {"fid": 100000001, "wgs": 1, "timestamp": 1700000000}
    uid, sid = 10000001, "abcdef123456"
    got = J.sign_params(params, uid, sid, J.SALT_V1)
    ps = "".join(k + str(v) for k, v in sorted(params.items()))
    ref = md5(f"{ps}{J.SALT_V1}{uid}{sid}".encode()).hexdigest().upper()
    assert got == ref


def test_sign_v2_empty_session():
    params = {"a": 1, "b": "x"}
    assert J.sign_params(params, 0, "", J.SALT_V2) == J.sign_params(params, "", "", J.SALT_V2)


def test_parse_content_formats():
    c_e6 = "[-34132812,-118126177]-[39855420,116306615]-[39855500,116306620]"
    pts = J.parse_content(c_e6)
    assert len(pts) == 3
    assert abs(pts[0][0] - (-34.132812)) < 1e-9

    c_float = "[39.985542,116.306615]-[39.985550,116.306620]"
    pts2 = J.parse_content(c_float)
    assert abs(pts2[0][0] - 39.985542) < 1e-6

    c_json = "[[39.985542,116.306615],[39.985550,116.306620]]"
    pts3 = J.parse_content(c_json)
    assert len(pts3) == 2 and abs(pts3[1][0] - 39.98555) < 1e-6


def test_payload_is_physically_consistent(payload):
    meter, sec = payload["meter"], payload["second"]
    cad_pts = json.loads(payload["stepcontent"])
    total_steps = sum(p[0] for p in cad_pts)
    hr = json.loads(payload["heartrate"])
    td = json.loads(payload["timeDistance"])
    n_pts = payload["content"].count("[")

    assert 5000 < meter < 5500
    assert abs(sec / 60 / (meter / 1000) - 5.8) < 0.3
    assert abs(td[-1] - meter) < 1
    assert payload["totalsteps"] == total_steps
    assert payload["lasttime"] - payload["starttime"] >= sec
    assert payload["dateline"] > payload["lasttime"]
    assert payload["nodetime"].count("[") == 5
    assert 60 < min(hr) and max(hr) < 210
    assert abs(meter / total_steps - 0.9) < 0.45
    assert n_pts == math.ceil(payload["second"] / 5)


def test_track_check_passes(payload):
    rep = track_check.check_payload(payload)
    assert rep.ok, rep.issues


def test_gpx_load_and_gcj_shift(tmp_path):
    gpx = tmp_path / "t.gpx"
    gpx.write_text(
        '<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1">'
        '<trk><trkseg><trkpt lat="39.9855" lon="116.3066"/>'
        '<trkpt lat="39.9865" lon="116.3076"/></trkseg></trk></gpx>',
        encoding="utf-8",
    )
    pts = J.load_track_gpx(str(gpx))
    assert len(pts) == 2 and abs(pts[0][0] - 39.9855) < 1e-9

    la, lo = J.gcj02_to_wgs84(39.9855, 116.3066)
    delta = abs(la - 39.9855) + abs(lo - 116.3066)
    assert 0.0005 < delta < 0.01


def test_payload_content_roundtrip(payload):
    n_pts = payload["content"].count("[")
    back = J.parse_content(payload["content"])
    assert len(back) == n_pts
