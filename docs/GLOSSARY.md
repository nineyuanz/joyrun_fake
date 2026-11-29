# 术语表

本仓库的领域词汇。写 issue、测试名、提交信息时优先使用这里的说法。

## 会话与协议

- **uid / sid**：悦跑圈账号 ID 与登录会话 ID。`sid` 会因手机端重新登录而失效。
- **ypcookie**：会话请求头，格式 `uid=<uid>&sid=<sid>`，uid 在前。
- **`_sign`**：5.47 上传请求的唯一签名头，算法见 `joyrun_fake.cli.sign_params`。
- **SALT_V1 / SALT_V2**：旧 body 签名盐与 5.47 `_sign` 盐。V2 由 `libsign.so`
  的 `getSecret()` 返回。
- **APP_DEV_INFO**：设备指纹头，`Android#版本#机型#系统#设备ID#uid#渠道`。
- **payload**：一条待上传的跑步记录（`/po.aspx` 的 form 字段集合）。

## 会话管理

- **会话缓存**：`joyrun_login.json`（`JOYRUN_LOGIN_CACHE` 可改路径），
  内容 `{"uid": ..., "sid": "..."}`，已登录即免再验码。
- **备份（.prev.json）**：`joyrun-relogin` 换号前把旧缓存复制为
  `joyrun_login.prev.json`，`--rollback` 可还原。
- **relogin**：换手机号登录命令：备份 → 验码登录 → 拉记录自检 → 失败自动回滚。
- **多账号**：`joyrun-relogin --cache` 各存各的缓存文件，使用时切
  `JOYRUN_LOGIN_CACHE`。
- **设备指纹持久化**：首次运行自动生成 16 位 hex 落盘 `.joyrun_device`，
  `JOYRUN_IMEI` 可覆盖；频繁换 ID 或多号共用同一 ID 都是风控信号。

## 记录字段

- **fid**：服务端记录 ID。模板记录用它指定，上传成功后服务端返回新的 `fid`。
- **content**：轨迹点串，e6 整数格式 `[lat,lon]-[lat,lon]`。必须是整数。
- **stepcontent**：每采样段的 `[步数, 该段米数]`。第二值是距离不是秒——真机
  `Σ第二值 ≈ meter`（0.89~0.99×），与 `second` 无关。段时长由 `sampleinterval`
  推得，本地校验用 payload 内部的 `durations` 字段（不上传）。
- **timeDistance**：累计距离数组，末值等于 `meter`；服务端会按 `content` 重算。
- **nodetime**：每公里节点 `[米, 秒, lat, lon, 点数]`。
- **meter / second**：总距离（米）与总时长（秒）。
- **fraud**：服务端风控标记。`0` 正常，`1` 判重复、不计入统计。

## 生成与校验

- **模板（ref）**：用于继承轨迹形状、配速、步频、海拔、心率特征的历史记录。
- **合成操场（synthetic）**：无历史记录时生成的 400m 跑道轨迹模板。
- **圈间换道（lane shift）**：多圈轨迹的横向偏移。必须沿弧长连续变化，否则会瞬移。
- **人类可跑性**：轨迹是否满足跑步的生理/物理约束（速度、加速度、转弯半径等）。
- **地理可行性**：轨迹是否落在真实可跑路面上（不穿楼、不穿水、不离网）。
- **瞬移（teleport）**：相邻采样点位移与速度不自洽，表现为位置跳变。
- **折角（curvature jump）**：曲率单步突变，通常是轨迹采样过稀或含异常点。
- **snap**：把给定坐标吸附到最近的 OSM 跑道/场地中心，并继承朝向与半径。
- **操场拟合（fit_stadium）**：用「两直道 + 两半圆」模型拟合 OSM 多边形，
  解出中心、朝向、直道半长 `a`、弯道半径 `R`。
- **is_track**：拟合判定该多边形本身就是跑道（而非场地外框）。
- **lap_m / R_fit / rms**：拟合周长、拟合半径、拟合残差。

## 坐标系

- **WGS84**：上传使用的坐标系（`wgs=1`）。
- **GCJ02**：高德/腾讯地图拾取的坐标，需 `--gcj` 纠偏到 WGS84。
