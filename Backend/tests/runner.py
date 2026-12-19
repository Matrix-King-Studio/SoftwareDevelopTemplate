"""自定义 Django 测试发现运行器。

避免直接执行 ``python manage.py test``(不传目录参数)时,unittest 自动发现把环境配置模块
``Backend/settings/test.py`` 当作测试模块导入从而触发部署密钥校验异常。
"""

from django.test.runner import DiscoverRunner

DEFAULT_TEST_LABELS = ("Backend/apps", "tests")


class AppDiscoverRunner(DiscoverRunner):
    def build_suite(self, test_labels=None, **kwargs):
        effective_labels = test_labels or DEFAULT_TEST_LABELS
        return super().build_suite(effective_labels, **kwargs)
