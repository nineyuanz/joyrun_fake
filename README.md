# 悦跑圈跑步记录生成 / 上传工具

[![CI](https://github.com/nineyuanz/joyrun_fake/actions/workflows/ci.yml/badge.svg)](https://github.com/nineyuanz/joyrun_fake/actions/workflows/ci.yml)
![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)

以**你自己的历史真实记录**为模板（无历史则用合成操场轨迹），生成统计特征一致的新跑步
记录，走悦跑圈 5.47 官方 App 同款协议 `POST /po.aspx` 直接入库。全程 PC 端，
**免 root、免改 APK**。

> 已在 Android 真机（悦跑圈 5.47.14）实测：连续上传 2 条，`ret=0 发布成功`、
> `fraud=0`（未被风控），App「运动记录」正常显示，并触发「5 公里最快时间」个人纪录。

## 特性

- **协议复刻**：MD5 签名、`ypcookie` 会话、`/po.aspx` 全字段映射，兼容 5.47 客户端。
- **模板继承**：从历史记录继承轨迹形状、配速、步频、海拔、心率特征；无历史时用合成操场。
- **运动生理建模**：AR(1) GPS 漂移、心脏漂移、起步爬升、后程掉速，噪声时间相关而非白噪声。
- **物理校验**：速度/加速度/转弯半径/瞬移/折角/距离自洽，不通过拦截上传。
- **地理校验**：基于 OSM 查穿楼、穿水、离网、覆盖率和整体偏离，支持缓存与断网回退。
- **精确定位**：`--lat/--lon` 就地画轨迹，`--gcj` 纠偏，`--snap` 吸附真实跑道，`--track-gpx` 贴合路线。
- **会话管理**：换号登录自动备份/回滚旧会话，`--cache` 多账号并存。
- **离线测试**：`pytest` 不触网、不需要账号。

## 快速开始

```bash
git clone https://github.com/nineyuanz/joyrun_fake.git
cd joyrun_fake
pip install -e .

# 1) 登录（或直接写 joyrun_login.json）
joyrun login --phone 13800000000 --code 1234

# 2) 导出历史记录做模板
joyrun export --out joyrun_ref.json

# 3) 生成 + 上传（先 --dry 看报告，确认后加 --upload）
joyrun fake --ref joyrun_ref.json --fid 100000001 \
    --distance 5.2 --pace 5.8 --start "2026-11-08 07:12" \
    --loops 13 --shift 0.0021,0.0035 --dry
```

没有历史记录：

```bash
joyrun fake --synthetic --distance 5.0 --pace 5.5 \
    --start "2026-11-07 07:30" --lat 39.9855 --lon 116.3066 --upload
```

也可用 `python -m joyrun_fake <同样的参数>` 代替 `joyrun`。

## 命令

`joyrun` 主命令的子命令：

| 子命令 | 作用 |
|---|---|
| `login` | 短信验证码登录，缓存 uid/sid |
| `loginpwd` | 账号密码登录 |
| `export` | 导出全部历史记录做模板 |
| `fake` | 以模板生成一条新记录，可选上传 |
| `check` | 校验已有 payload / 记录的可跑性（`--geo` 加地理校验） |
| `tracks` | 列出附近 OSM 真实跑道/场地 |

独立命令：

| 命令 | 作用 |
|---|---|
| `joyrun-relogin` | 换号登录：备份/回滚旧会话 + 登录后自检 |
| `joyrun-analyze` | 把一条轨迹拆成逐段物理量做诊断 |

完整参数与定位、GPX、吸附用法见 [docs/usage.md](docs/usage.md)。

## 校验

生成后自动执行两道校验，任一失败都会拦截上传（`--force` 可强传）：

- **物理**：`track_check.py` 判断人能不能跑出这条线。
- **地理**：`geo_check.py` 判断这条路在地上存不存在（穿楼/穿水/离网）。

```bash
joyrun check fake_payload.json --geo
joyrun-analyze fake_payload.json      # 逐段物理量诊断
```

原理、阈值与历史 bug 复盘见 [docs/validation.md](docs/validation.md)。

## 环境变量

设备指纹与盐值都可通过环境变量覆盖，仓库不内置任何真机标识：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `JOYRUN_SALT_V1` | 内置 | 旧 V1 盐（5.47 已不用） |
| `JOYRUN_SALT_V2` | 内置 | `_sign` 头使用的 V2 盐 |
| `JOYRUN_MODELTYPE` | `M2012K11AC` | `Build.MODEL` |
| `JOYRUN_SYSVERSION` | `14` | `Build.VERSION.RELEASE` |
| `JOYRUN_APPVERSION` | `5.47.14` | 客户端版本 |
| `JOYRUN_IMEI` | 自动生成 | App 持久化设备 ID（非真 IMEI），见 [使用手册](docs/usage.md#设备指纹建议) |
| `JOYRUN_DEVICE_FILE` | `.joyrun_device` | 设备 ID 落盘位置（首次运行自动生成，长期稳定） |
| `JOYRUN_CHANNEL` | `xiaomi` | 安装渠道 |
| `JOYRUN_LOGIN_CACHE` | `joyrun_login.json` | 会话缓存路径 |

## 项目结构

```
src/joyrun_fake/
├── cli.py          协议 / 签名 / 登录 / 轨迹生成 / 上传 CLI（joyrun）
├── relogin.py      换号登录：备份 / 回滚 / 自检（joyrun-relogin）
├── track_check.py  物理可跑性校验；track_series() 是逐段物理量的唯一实现
├── geo_check.py    地理可行性校验 + find_tracks + 操场拟合 fit_stadium
├── geo_math.py     共用几何：haversine、方位角、线段相交、点在多边形内
└── analyze.py      逐段物理量诊断（joyrun-analyze），不做物理计算
docs/               协议、使用、校验、排查、术语表
tests/              离线测试
```

## 文档

- [协议说明](docs/protocol.md)：接口、签名、设备头、`/po.aspx` 字段格式。
- [使用手册](docs/usage.md)：定位、GPX、吸附、全部参数。
- [拟真度与校验](docs/validation.md)：生理建模、物理/地理校验原理与阈值。
- [故障排查](docs/troubleshooting.md)：返回码、校验失败、调试手段。
- [术语表](docs/GLOSSARY.md)：领域词汇。
- [贡献指南](CONTRIBUTING.md) / [行为准则](.github/CODE_OF_CONDUCT.md) /
  [安全策略](.github/SECURITY.md) / [变更日志](CHANGELOG.md)

## 参考与致谢

- 旧版协议/接口：[yihong0618/running_page](https://github.com/yihong0618/running_page)
  的 `run_page/joyrun_sync.py`。
- 上传记录构造：[k9cdt/PKURunningHelper](https://github.com/k9cdt/PKURunningHelper)
  的 `Joyrun/`。
- 5.47 新协议：对 `co.runner.app` 5.47.14 反编译 + `libsign.so` 逆向 + 真机验证。

## 免责声明

本项目仅用于协议研究、运动数据建模与地理校验算法的学习交流。使用者应自行确保
对账号与数据拥有处置权，并遵守悦跑圈服务条款及所在地法律法规。作者不对使用本工具
产生的任何后果承担责任。

## 许可证

[MIT](LICENSE)
