"""joyrun_fake — 悦跑圈跑步记录生成 / 上传工具。

协议复刻 + 轨迹生成 + 物理/地理双校验。CLI 入口：

    joyrun          生成 / 上传 / 校验 / 导出（cli.main）
    joyrun-relogin  换号登录（relogin.main）
    joyrun-analyze  逐段物理量诊断（analyze.main）

等价于 ``python -m joyrun_fake <同样的参数>``。
"""

__version__ = "0.2.0"
