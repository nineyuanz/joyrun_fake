# 故障排查

## 常见返回码

| 现象 | 处理 |
|---|---|
| `ret=102 版本过旧` | 补全 `APPVERSION / MODELTYPE / SYSVERSION / APP_DEV_INFO` 头；**登录请求也要带** |
| `ret=41006 验证码错误` | 码错 / 超 5 分钟 / 已用过，App 里重点一次获取验证码 |
| `ret=401` | sid 失效（手机重登会挤掉），重新读 `run_log` 或重新登录 |
| `ret` 非 0 且含 `sign` | SECRET 或参数序列化不一致，检查 `JOYRUN_SALT_V2` 与 form 字段 |
| 上传成功但 App 看不到 | 重开 App；已确认入库则下拉刷新记录页 |
| 轨迹画错位 | GPX 是 GCJ02 未纠偏 → 加 `--gcj` |
| `fraud=1` | 服务端判「记录重复」→ 换距离 / 换场地 / 隔天再传 |

## 校验失败

| 报告 | 含义与处理 |
|---|---|
| `FAIL [TELEPORT]` | 轨迹出现瞬移（模板跳点/换道不连续），换模板或修模板 |
| `FAIL [CURV_JUMP]` | 路径有折角，多为模板 GPX 采样过稀或含异常点 |
| `FAIL [SPEED_MAX]` | 点距与分段时长对不上，检查模板 / `--sampleinterval` |
| `FAIL [DIST_MISMATCH]` | 点列长度与 `meter` 差 > 5%，App 会按 content 重算，记录会变形 |
| `FAIL [SELF_INT]` | 仅提示：绕圈走线压到上一圈属正常，不影响判定 |
| `FAIL [THROUGH_BUILDING]` | 轨迹穿楼，用 `--snap` 吸附真实场地，别用 `--shift` 硬挪 |
| `FAIL [THROUGH_WATER]` | 轨迹跨水，同上 |
| `FAIL [OFF_NETWORK]` | 大片凭空直线，路线没有沿着可跑路面走 |
| `FAIL [OFF_MEDIAN]` | 中位偏离 > 25m，整条线不在路上（多为 `--shift` 挪过头） |
| `WARN [NO_OSM]` | 拿不到 OSM 数据（断网且无缓存），地理校验跳过，不阻塞上传 |

## 调试手段

```bash
# 只生成不上传，查看完整校验报告
python joyrun.py fake --synthetic --distance 5.0 --pace 5.5 \
    --start "2026-11-08 07:30" --lat 39.9855 --lon 116.3066 --dry

# 逐段物理量诊断
python analyze_track.py fake_payload.json

# 离线冒烟测试（不触网、不需要账号）
pytest
```

## 关于 frida

悦跑圈集成了字节 pangle 盾，检测到 frida / 调试环境会静默退出并可能拖垮系统。
本工具日常使用**完全不需要 frida**（仅在一次性提取 SECRET 时用过）。
正常生成与上传时，确保设备上没有 frida-server 在跑即可。

## 仍然失败

开 issue 时请附上：

- 完整命令（手机号、uid、sid 打码）
- 校验报告原文
- `python --version` 与操作系统
- 服务端返回的 `ret` / `msg`（如有）
