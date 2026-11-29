# 协议说明（悦跑圈 5.47.14）

本文件记录上传接口、签名算法、设备头与字段格式。所有结论来自对 `co.runner.app`
5.47.14 的反编译、`libsign.so` 逆向与真机抓包验证。

## 接口一览

| 项 | 值 |
|---|---|
| 接口基址 | `https://api.thejoyrun.com` |
| 上传 | `POST /po.aspx`（表单） |
| 签名 | 只有 `_sign` 请求头（V1 body signature 已废弃） |
| `_sign` 算法 | `MD5(参数串 + SECRET + uid + sid)` 转大写 |
| 参数串 | POST 全部 form 字段 + `timestamp`，按 key 字典序排列，`"".join(k + str(v))` |
| SECRET（V2 盐） | `e89f31136b43ba02fd4586bbfab3f580`（`libsign.so::getSecret()`） |
| 会话 Cookie | 请求头 `ypcookie: uid=<uid>&sid=<sid>`（uid 在前） |
| 登录 | `GET //user/login/phonecode`（手机号 + 短信码）/ `//user/login/normal` |
| 记录列表 | `POST /userRunList.aspx {year: 0}` |
| 记录详情 | `POST /Run/GetInfo.aspx {fid, wgs: 1}` |
| 坐标系 | WGS84（`wgs=1`）；高德/腾讯坐标是 GCJ02，需纠偏 |

签名实现见 `joyrun_fake/cli.py::sign_params`：

```python
def sign_params(params, uid, sid, salt):
    if not uid:
        uid = sid = ""
    ps = "".join("".join((k, str(v))) for k, v in sorted(params.items()))
    return md5_upper(f"{ps}{salt}{uid}{sid}")
```

## 必带版本头

缺了会返回 `ret=102 版本过旧`：

```
APPVERSION:      5.47.14
MODELTYPE:       M2012K11AC        # Build.MODEL
SYSVERSION:      14                # Build.VERSION.RELEASE
Accept-Language: zh_CN
APP_DEV_INFO:    Android#<appversion>#<modeltype>#<sysversion>#<imei>#<uid>#<channel>
```

其中 `<imei>` 实际是 App 首次启动随机生成的 64bit hex 持久化 ID（不是真 IMEI），
`<channel>` 是安装渠道（如 `xiaomi`）。这两项用示例值即可通过，登录后抓包可校准。
本仓库不内置真机标识，全部通过环境变量覆盖（见 README「环境变量」）。

> **登录请求同样要带这套头。** 未登录时 `uid/sid` 为空、签名按空会话计算，但
> `APPVERSION / MODELTYPE / SYSVERSION / APP_DEV_INFO` 一个都不能少，否则
> `//user/login/phonecode` 直接回 `ret=102`，验码根本走不到。
> 验码错误返回 `ret=41006 msg=验证码错误`（码错 / 过期 / 已用过）。

## `/po.aspx` 上传字段（5.47）

```
wgs=1  runid  type=1  meter  second  content  nodetime  pausetime
stepcontent  stepremark  province  city  memo  lasttime  starttime
private=0  altitude  nomoment=1  sampleinterval  totalsteps
heartrate  heartratesource=1  timeDistance
```

字段格式：

- `content`：**e6 整数** `[39985536,116308431]-[...]`（lat/lon × 1e6 取整）。
  **不能发浮点**：发浮点会导致 App 轨迹消失、距离≈0、步幅曲线全错，这是最常见的坑。
- `stepcontent`：`[[步数, 该段米数], ...]`，每采样段。**第二值是距离，不是秒。**
  实测 22 条真机记录 `Σ第二值 / meter` 落在 0.89~0.99，而 `Σ第二值 / second`
  在 2.3~3.1 之间乱跳，单位只能按米解释：`[14, 13.86]` = 该段 14 步走 13.86m，
  配速 6.0 时对应步频 168spm；按秒算就是 60spm，人跑不出来。
  段时长不要从这里取，按 `sampleinterval`（5s，偶发 10s）推。
- `timeDistance`：`[累计米, ...]`，末值 = `meter`（服务端会重算，可不精确）。
- `nodetime`：每公里节点 `[米, 秒, lat, lon, 点数]`，坐标同样用 e6 整数。
- `heartrate`：`[bpm, ...]`；`altitude`：`[米, ...]`。两者都是 JSON 数组字符串化后上传。
- `altitude` / `heartrate` 整条省略时，App 详情页不显示对应卡片。

> 服务端会按 `content` 重算 `timeDistance` / `nodetime`，所以关键是把 `content`
> 的 e6 坐标和 `meter` 对齐。本工具 `FakeRun._walk` 按累积里程沿轨迹行走，
> 保证 content 的 haversine 总长 ≈ `meter`，配速/步幅才自洽。

## 获取 uid / sid

设备已 root 时，登录后 App 把登录响应原文写在 `files/mmkv/run_log`：

```bash
adb shell su -c "strings /data/data/co.runner.app/files/mmkv/run_log | grep -o '\"sid\":\"[^\"]*\"'"
adb shell su -c "strings /data/data/co.runner.app/files/mmkv/run_log | grep -o '\"uid\":\"[^\"]*\"'"
```

写入 `joyrun_login.json`（`joyrun login` / `joyrun-relogin` 登录成功后会自动生成）：

```json
{"uid": 12345678, "sid": "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"}
```

其它方式：

```bash
joyrun login --phone 手机号 --code 短信码
```

新登录会把手机端挤下线，跑完重登 App 即可。

协议侧的三个结论：

- **没有发码接口**。探测了 `//user/login/sendcode`、`//user/login/sendPhoneCode`
  等 40+ 候选路径，全部未命中；短信只能由 App 端「我的 → 登录」触发，
  本项目只做验码（`//user/login/phonecode`）。
- **登录请求用空会话签名**：uid/sid 以空串参与 `_sign`，与 App 首次登录一致；
  设备/版本头照常携带（缺了直接 `ret=102`）。
- **未注册的手机号验码登录即完成注册**，返回同样的 uid/sid 结构。

## 风险控制字段

上传响应里的 `fraud` 字段表示服务端风控判定：

- `fraud=0`：正常入库。
- `fraud=1`：被判「记录重复，不计入统计」。同场地同距离连传最容易触发，
  换距离、换场地或隔天再传即可。

App 还会自动识别场地（如「福田体育公园 全长 0.4 公里」）。轨迹与真实跑道不符时
该识别会失败，这本身也是一种服务端校验。
