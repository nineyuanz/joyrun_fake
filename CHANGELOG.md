# 变更日志

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与
[语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Removed

- `requirements.txt` / `requirements-dev.txt`：依赖唯一来源为 `pyproject.toml`
  （使用 `pip install -e .`，开发用 `pip install -e ".[dev]"`）。
- `joyrun_login.example.json`：格式已在 `docs/protocol.md` 说明，登录命令会自动生成该文件。
- 包内残留的脚本时代代码：`FakeRun._build_track`（从未被调用，且是「圈间瞬移」
  bug 的旧实现）、`geo_math.on_segment`、`track_check` 的 `_parse_content` /
  `_parse_durations` 兼容别名，以及各模块尾部的 `__main__` 入口
  （统一走 `joyrun` / `python -m joyrun_fake`）。

## [0.2.0] - 2026-11-29

### Changed

- **项目结构重构为 `src/joyrun_fake` 包布局**，根目录只留 README / CHANGELOG /
  CONTRIBUTING / LICENSE。模块更名：`joyrun.py` → `cli.py`，
  `analyze_track.py` → `analyze.py`；`GLOSSARY.md` 移入 `docs/`，
  `SECURITY.md`、`CODE_OF_CONDUCT.md` 移入 `.github/`。
- **CLI 入口改为三个安装命令**：`joyrun`（原 `python joyrun.py`）、
  `joyrun-relogin`（原 `python relogin.py`）、`joyrun-analyze`
  （原 `python analyze_track.py`）；`python -m joyrun_fake` 等价可用。
  安装方式从「装依赖后直接跑脚本」改为 `pip install -e .`。
- **`stepcontent` 第二值改为「该段米数」**。实测 22 条真机记录 `Σ第二值 / meter`
  落在 0.89~0.99，`Σ第二值 / second` 在 2.3~3.1 乱跳，单位只能是米
  （`[14, 13.86]` = 14 步走 13.86m = 168spm；按秒算 60spm 跑不出来）。
  旧版按秒发送，字段分布与真机不一致。
- payload 新增内部字段 `durations`（每段秒数，不上传），物理校验改用它；
  校验真实 runrecord 时按「Σ第二值 ≈ second 判秒，否则按米均分」自动识别，
  并对相邻重复坐标去重，避免稀疏采样造成的假 `SPEED_MIN` / `R_MIN`。

### Added

- `joyrun-relogin`：换手机号登录，旧会话自动备份（`joyrun_login.prev.json`）、
  登录失败自动回滚、登录后拉 `userRunList.aspx` 自检，支持 `--cache` 多号并存。
- 设备 ID 自动落盘：首次运行生成 16 位 hex 写入 `.joyrun_device`（权限 600），
  优先级 `JOYRUN_IMEI` > 设备文件 > 新生成，可用 `JOYRUN_DEVICE_FILE` 改路径。
- `tests/test_relogin.py`：relogin 纯函数（脱敏、备份路径）单测。

### Fixed

- 登录请求缺 `APPVERSION / MODELTYPE / SYSVERSION / APP_DEV_INFO` 头，
  `//user/login/phonecode` 直接返回 `ret=102`。设备/版本头现在与登录态解耦，
  未登录也发送。

### Docs

- 全部文档命令改为 `joyrun` CLI 风格；README 加 CI 徽章与真实仓库地址。
- `validation.md`：补段时长来源（`durations` 与单位自动识别），
  「真 bug 复盘」新增第 4 例（stepcontent 单位误判）。
- `usage.md`：设备指纹一节改为自动落盘机制说明。
- `protocol.md`：「获取 uid/sid」补三条协议结论——无发码接口（40+ 路径探测
  未命中）、登录用空会话签名、未注册号验码即注册。
- `GLOSSARY.md`：新增「会话管理」术语组（会话缓存、备份/回滚、多账号、
  设备指纹持久化）。

## [0.1.0] - 2026-11-10

### Added

- 悦跑圈 5.47.14 协议复刻：MD5 签名、`ypcookie` 会话、`/po.aspx` 上传。
- 短信码 / 账号密码登录，会话缓存。
- 历史记录导出与模板继承；无历史时合成 400m 操场轨迹。
- 运动生理建模：AR(1) GPS 漂移、心脏漂移、起步爬升、后程掉速。
- `track_check.py` 物理可跑性校验（速度/加速度/转弯/瞬移/折角/距离自洽）。
- `geo_check.py` 地理可行性校验（穿楼/穿水/离网/覆盖/偏离）+ OSM 缓存。
- 精确定位、GCJ02 纠偏、GPX 轨迹、OSM 跑道吸附与操场拟合。
- 离线测试、GitHub Actions CI、开源文档与贡献指南。

