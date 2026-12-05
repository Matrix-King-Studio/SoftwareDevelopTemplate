"""
账户认证接口单元测试(回归 + 冒烟测试)。

运行方式::

    python manage.py test account.tests --settings=Backend.settings.unittest

本测试使用内存 SQLite(见 settings/unittest.py),不连接任何 MySQL / Redis,
验证认证五链路可用,并固定统一响应结构。

要点:
- 继承 DRF ``APITestCase``,用 ``self.client`` 发起请求;
- 所有响应断言统一结构 ``{code, message, data, requestId}``;
- 每个测试方法独立、互不依赖,数据库在每个用例后自动回滚。
"""
