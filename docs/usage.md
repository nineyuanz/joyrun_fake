# 使用手册

## 安装

```bash
git clone https://github.com/nineyuanz/joyrun_fake.git
cd joyrun_fake
pip install -e .
```

装完获得三个命令：`joyrun`（主 CLI）、`joyrun-relogin`（换号登录）、
`joyrun-analyze`（轨迹诊断）。不想装也可以用
`PYTHONPATH=src python -m joyrun_fake <同样的参数>` 代替 `joyrun`。

## 基本流程

```bash
# 1) 登录（三选一）
joyrun login --phone 13800000000 --code 1234
# 换号登录（自动备份旧会话，失败回滚）：
joyrun-relogin --phone 13900000000 --code 123456
# 或直接写 joyrun_login.json：{"uid": ..., "sid": "..."}

# 2) 导出历史记录做模板
joyrun export --out joyrun_ref.json

# 3) 生成并上传
joyrun fake --ref joyrun_ref.json --fid 100000001 \
    --distance 5.2 --pace 5.8 --start "2026-11-08 07:12" \
    --loops 13 --shift 0.0021,0.0035 --upload
```

没有历史记录时用合成操场轨迹：

```bash
joyrun fake --synthetic --distance 5.0 --pace 5.5 \
    --start "2026-11-07 07:30" --lat 39.9855 --lon 116.3066 --upload
```

先加 `--dry` 只生成 JSON，确认轨迹和校验报告后再 `--upload`。

## 换手机号登录

短信码只能从 App 拿：悦跑圈「我的 → 登录」点获取验证码，手机收到后 5 分钟内用。
本项目只有验码接口（`//user/login/phonecode`），没有发码接口。

```bash
joyrun-relogin --phone 13900000000 --code 123456
joyrun-relogin                 # 交互输入，验证码不回显到 shell 历史
joyrun-relogin --rollback      # 退回上一次备份的 uid/sid
```

`joyrun-relogin` 与 `joyrun login` 的差别：

| 项 | `joyrun login` | `joyrun-relogin` |
|---|---|---|
| 旧会话 | 直接覆盖 | 备份到 `joyrun_login.prev.json` |
| 登录失败 | 缓存已被覆盖 | 自动回滚备份 |
| 登录后自检 | 无 | 拉一次 `userRunList.aspx` 验证 sid 可用 |
| 多号并存 | 需改 `JOYRUN_LOGIN_CACHE` | `--cache joyrun_login_b.json` |

新号登录会把手机端挤下线（同一账号只保留最新 sid），App 里重新登录即可；
旧会话备份仍在，`--rollback` 可随时切回。

## 设备指纹建议

App 侧那个"imei"位（`APP_DEV_INFO` 第 5 段）是首次启动随机生成的 16 位 hex
持久化 ID，不是真 IMEI。工具**首次运行时自动生成并落盘** `.joyrun_device`
（权限 600，已被 gitignore），之后长期复用，优先级：

```
JOYRUN_IMEI 环境变量 > .joyrun_device 文件 > 首次运行新生成
```

一般什么都不用做。需要干预的场景：

- 想固定一个已知值：`JOYRUN_IMEI=16位hex`，或直接写 `.joyrun_device` 文件
- 换缓存目录跑多套身份：`JOYRUN_DEVICE_FILE=路径` 分开落盘

两个方向都危险：设备 ID 频繁变化（一台设备天天换身份），或多个账号共用同一 ID
（一台"设备"跑出 N 个人）。正确姿势是**一台设备一个随机值，长期不变**；
换账号不需要换设备 ID，真机上也正是这样。

## 常用参数

| 参数 | 说明 |
|---|---|
| `--synthetic` | 无历史数据时使用合成操场轨迹 |
| `--lat/--lon` | 精确圆心（WGS84）；不给则随机北京 |
| `--radius-m` | 弯道半径（米），标准 400m 跑道 = 36.5 |
| `--rotate-deg` | 跑道朝向：0 = 直道东西向，90 = 南北向 |
| `--city/--province` | 记录省市，建议与坐标一致 |
| `--track-gpx 路线.gpx` | 用自定义轨迹替换模板 |
| `--gcj` | GPX/坐标是 GCJ02 时自动纠偏到 WGS84 |
| `--shift dlat,dlon` | 模板整体平移（0.001° ≈ 111m），同城换场地用 |
| `--loops` | 轨迹重复圈数，默认按距离自动 |
| `--cadence` | 指定步频（默认从模板推断） |
| `--no-hr` | 不提交心率（App 不显示心率卡片） |
| `--no-alt` | 不提交海拔（累计爬升 0） |
| `--snap` | 把坐标吸附到最近的 OSM 真实跑道 |
| `--no-geo` | 跳过地理可行性校验 |
| `--force` | 校验不通过也强制上传 |

## 改定位 / 换城市

`--lat/--lon` 是精确圆心，轨迹就地画在指定位置，不再随机偏移。

```bash
# 高德/腾讯地图拾取的是 GCJ02，加 --gcj 自动转 WGS84
joyrun fake --synthetic --distance 3.0 --pace 6.0 \
    --start "2026-11-08 07:00" \
    --lat 22.5388 --lon 114.0602 --gcj \
    --radius-m 80 --city 深圳市 --province 广东省 \
    --no-alt --no-hr --upload
```

坐标获取：任意地图 App 长按目标点复制；或 Google Maps / OpenStreetMap 右键。

### 示例：福田体育公园（深圳，400m 标准跑道）

跑道中心 WGS84 ≈ `22.52897, 114.03204`，直道南北向：

```bash
joyrun fake --synthetic --distance 5.2 --pace 5.7 \
    --start "2026-11-08 06:30" \
    --lat 22.52897 --lon 114.03204 --radius-m 36.5 --rotate-deg 90 \
    --city 深圳市 --province 广东省 --no-alt --no-hr --upload
```

> 换到别处操场：先在卫星图量出跑道中心经纬度，再按直道朝向给 `--rotate-deg`。

## 贴合真实路线（GPX）

公园绕圈、街道跑用 GPX 最准：

```bash
joyrun fake --distance 5.0 --pace 5.5 --start "2026-11-08 07:00" \
    --track-gpx 我的路线.gpx --gcj --upload
```

GPX 可从高德、两步路、Strava 导出。`--gcj` 表示 GPX 是 GCJ02 坐标需要纠偏。

## 吸附到真实场地

`--shift` 平移 200m 就可能把路线搬到楼顶上。要换场地，优先吸附：

```bash
# 列出附近的 OSM 跑道/场地
joyrun tracks --lat 22.52897 --lon 114.03204 --radius 1200

# 生成时自动吸附
joyrun fake --synthetic --snap --lat 22.5285 --lon 114.0318 \
    --distance 5.2 --pace 5.7 --start "2026-11-08 06:30" \
    --city 深圳市 --province 广东省 --upload
```

`tracks` 用操场模型（两直道 + 两半圆，即线段与圆的 Minkowski 和）做 ICP 拟合，
同时解出中心、朝向、直道半长 `a`、弯道半径 `R`：

```
   23m  22.528760,114.032024  拟合周长481m 半径51.8m → 用36.5m  朝向87°  rms3.2  场地外框
 2062m  22.520149,114.049702  拟合周长236m 半径20.8m → 用20.8m  朝向91°  rms0.5  跑道本体
```

判定规则：

- 拟合周长 ≤ 420m：多边形本身就是跑道，直接用拟合半径。
- 420m < 周长 ≤ 520m：是场地外框（跑道 + 看台/缓冲带），按标准 400m 跑道取 36.5m。
- 其它：形状异常，按拟合值处理。

`rms` 是拟合残差，> 3 说明该多边形不是规则操场，仅供参考。

## 校验已有记录

```bash
joyrun check fake_payload.json          # 物理可跑性
joyrun check fake_payload.json --geo    # 物理 + 地理
joyrun check joyrun_ref.json            # 逐条校验导出的历史记录
```
