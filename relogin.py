#!/usr/bin/env python3
"""relogin.py — 换一个新手机号登录，旧会话自动备份、失败自动回滚。

为什么单独一个脚本：`joyrun.py login` 只会覆盖 joyrun_login.json，
换号时旧会话（uid/sid）就没了；而新号登录会挤掉手机端，需要能退回旧号。

用法：
    python relogin.py --phone 13900000000 --code 123456
    python relogin.py                                   # 交互输入手机号 / 验证码
    python relogin.py --cache joyrun_login_b.json       # 多号并存，各存各的缓存
    python relogin.py --rollback                        # 手动退回上一次备份

短信码从哪来：在悦跑圈 App「我的 → 登录」里点获取验证码，
手机收到 4~6 位数字后 5 分钟内填进来（本项目没有发码接口，只有验码登录）。

流程：
    1) 备份现有缓存 → joyrun_login.prev.json
    2) GET //user/login/phonecode 验码换 uid/sid（未注册号会同时完成注册）
    3) 写入缓存（权限 600）
    4) POST /userRunList.aspx 自检会话，失败自动回滚备份
"""
import argparse
import json
import os
import shutil
import sys

from joyrun import LOGIN_CACHE, JoyrunClient


def mask(s, keep=4):
    s = str(s)
    return s if len(s) <= keep * 2 else f"{s[:keep]}…{s[-keep:]}"


def backup_of(cache):
    root, ext = os.path.splitext(cache)
    return f"{root}.prev{ext or '.json'}"


def save_cache(cache, uid, sid):
    tmp = f"{cache}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"uid": uid, "sid": sid}, f)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass  # Windows 上 chmod 只影响只读位，忽略
    os.replace(tmp, cache)


def login(phone, code):
    """验码登录，返回 (client, uid, sid)。不写缓存，由调用方决定落哪个文件。"""
    c = JoyrunClient()  # uid/sid 为空：_sign 用空会话算，和 App 首次登录一致
    data = c._request(
        "GET", "//user/login/phonecode",
        {"phoneNumber": phone, "identifyingCode": code},
    )
    d = data["data"]
    uid, sid = int(d["user"]["uid"]), str(d["sid"])
    c.uid, c.sid = uid, sid
    c._apply_login()
    return c, uid, sid


def main():
    ap = argparse.ArgumentParser(description="换新手机号登录（带备份与回滚）")
    ap.add_argument("--phone", help="新手机号，11 位，如 13900000000")
    ap.add_argument("--code", help="短信验证码")
    ap.add_argument("--cache", default=LOGIN_CACHE, help=f"会话缓存路径，默认 {LOGIN_CACHE}")
    ap.add_argument("--no-verify", action="store_true", help="登录后不拉记录自检")
    ap.add_argument("--rollback", action="store_true", help="把上一次备份还原回缓存")
    a = ap.parse_args()

    cache = a.cache
    bak = backup_of(cache)

    if a.rollback:
        if not os.path.exists(bak):
            sys.exit(f"[!] 没有备份：{bak}")
        shutil.copy2(bak, cache)
        with open(cache, encoding="utf-8") as f:
            old = json.load(f)
        print(f"[+] 已回滚 {cache} → uid={old.get('uid')} sid={mask(old.get('sid',''))}")
        return

    phone = (a.phone or input("新手机号: ")).strip()
    code = (a.code or input("短信验证码: ")).strip()
    if not phone.isdigit() or len(phone) != 11:
        sys.exit(f"[!] 手机号格式不对：{phone}")

    if os.path.exists(cache):
        shutil.copy2(cache, bak)
        with open(bak, encoding="utf-8") as f:
            old = json.load(f)
        print(f"[*] 旧会话已备份 → {bak}（uid={old.get('uid')}，回滚：python relogin.py --rollback）")
    else:
        print(f"[*] {cache} 不存在，本次是首次登录")

    try:
        c, uid, sid = login(phone, code)
    except Exception as e:  # noqa: BLE001 — 网络/ret!=0 统一给出可读提示
        msg = str(e)
        print(f"[!] 登录失败：{msg}")
        if "ret=4" in msg or "验证码" in msg:
            print("    验证码错误或已过期，重新在 App 里点一次获取验证码")
        elif "ret=102" in msg:
            print("    版本头被拒，检查 JOYRUN_APPVERSION / MODELTYPE / SYSVERSION")
        elif "sign" in msg.lower():
            print("    签名不一致，检查 JOYRUN_SALT_V2")
        sys.exit(1)

    save_cache(cache, uid, sid)
    print(f"[+] 新号登录成功 uid={uid} sid={mask(sid)}")
    print(f"[+] 已写入 {cache}")
    print(f"[*] 设备头：{c.session.headers.get('APP_DEV_INFO')}")
    print(f"[*] 会话头：{c.session.headers.get('ypcookie')}")
    print("[*] 手机端会被挤下线，App 里重新登录即可，两边 sid 互不影响")

    if a.no_verify:
        return
    try:
        recs = c.list_records()
        print(f"[+] 会话自检通过：账号内现有 {len(recs)} 条记录")
    except Exception as e:  # noqa: BLE001
        print(f"[!] 会话自检失败：{e}")
        if os.path.exists(bak):
            shutil.copy2(bak, cache)
            print(f"[*] 已回滚旧会话 {bak} → {cache}")
        sys.exit(1)


if __name__ == "__main__":
    main()
