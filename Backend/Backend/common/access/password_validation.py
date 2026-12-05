"""
密码规则补充。

Django 5.2 的 ``MinimumLengthValidator`` 改用了新的英文原文,而 zh_Hans 翻译仍是旧原文,
导致"密码太短"的提示以英文返回。这里只替换提示文案,校验逻辑沿用 Django。
"""

from django.contrib.auth.password_validation import (
    MinimumLengthValidator as DjangoMinimumLengthValidator,
)


class MinimumLengthValidator(DjangoMinimumLengthValidator):
    """密码最小长度校验(默认 8 位),提示为中文。"""

    def get_error_message(self):
        return f"密码太短,至少需要 {self.min_length} 个字符。"

    def get_help_text(self):
        return f"密码至少需要 {self.min_length} 个字符。"
