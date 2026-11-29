# 安全策略

## 凭证处理

本工具会在本地缓存登录会话（默认 `joyrun_login.json`，含 `uid` / `sid`）。
该文件已被 `.gitignore` 排除，请不要手动提交或粘贴到 issue 中。

- 通过 `JOYRUN_LOGIN_CACHE` 可改缓存路径。
- 共享屏幕、录屏、发日志前先脱敏 `uid` / `sid` / 手机号。
- 设备指纹通过 `JOYRUN_*` 环境变量覆盖，仓库内不含真机标识。

## 报告问题

如果你发现以下问题，请不要开公开 issue，改用 GitHub Security Advisory
（仓库页 → Security → Advisories → Report a vulnerability）私下报告：

- 凭证泄露或会话被意外写入日志/仓库。
- 依赖存在已知漏洞。
- 上传逻辑导致账号被风控、封禁或数据损坏的缺陷。

一般性 bug、协议变更、校验误报请走公开 issue。

## 支持范围

仅维护当前主线分支。历史版本、个人 fork 与二次修改版本不在支持范围内。
