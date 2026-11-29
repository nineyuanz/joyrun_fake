"""joyrun_fake.relogin 纯函数单测：手机号/会话脱敏与备份路径推导。"""

from joyrun_fake import relogin


def test_mask_short_untouched():
    assert relogin.mask("abcd1234") == "abcd1234"


def test_mask_long_masked():
    assert relogin.mask("0123456789abcde", 4) == "0123…bcde"


def test_backup_of_json():
    assert relogin.backup_of("joyrun_login.json") == "joyrun_login.prev.json"


def test_backup_of_no_ext():
    assert relogin.backup_of("sessions/b") == "sessions/b.prev.json"
