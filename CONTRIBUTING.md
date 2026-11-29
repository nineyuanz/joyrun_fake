# 贡献指南

感谢参与。提交前请先读一遍本文件，能让 review 快很多。

## 环境

- Python 3.9+
- 依赖：`pip install -r requirements-dev.txt`
- 可选：`pip install -e .` 安装 `joyrun` 命令

## 开发流程

```bash
git checkout -b feat/your-topic

# 改代码
pytest                 # 离线测试，不触网
ruff check .           # 静态检查
ruff format --check .  # 格式检查（可选）

git commit -m "feat: ..."
```

提交信息使用 Conventional Commits：`feat:`、`fix:`、`docs:`、`refactor:`、`test:`、`chore:`。

## 代码约定

- 保持现有风格：中文注释、模块级 docstring、CLI 用 `argparse` 子命令。
- 物理量计算只允许有一个实现。逐段物理量统一走 `track_check.track_series()`，
  诊断脚本只负责展示，不得复制一份公式。
- 新增校验维度时，同时给出阈值来源（生理/物理依据）和误报边界。
- 不引入重型依赖。网络请求只允许 `requests`；几何计算用标准库。
- 改动协议字段时，同步更新 `docs/protocol.md`。

## 隐私与凭证

- **绝不提交** `joyrun_login.json`、`uid`、`sid`、真机 IMEI、手机号、抓包原文。
- 设备指纹与盐值通过 `JOYRUN_*` 环境变量覆盖，不要写死真机值。
- 测试数据使用合成坐标与假账号。

## 测试

- 所有测试必须离线可跑，不依赖账号、OSM 或真实接口。
- 修 bug 时先补一个能复现的测试，再修。
- 网络相关逻辑用 stub 或纯函数拆分，不要在测试里发请求。

## 提交 PR

1. 一个 PR 只做一件事。
2. 说明动机、改动点、验证方式；UI/轨迹相关改动附截图或校验报告。
3. 确保 `pytest` 与 `ruff check .` 通过。
4. 不要 force-push 已 review 的分支，除非事先沟通。

## Issue

Bug 报告请附：复现命令（凭证打码）、校验报告原文、Python 版本、操作系统、
服务端返回的 `ret` / `msg`。
