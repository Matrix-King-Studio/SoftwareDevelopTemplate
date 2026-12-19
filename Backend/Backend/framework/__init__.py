"""Backend 业务框架层。

- ``access`` 提供 JWT 令牌服务、Bearer 认证后端和通用权限类。
- ``api`` 统一 DRF 响应、视图基类、分页和异常处理。
- ``concurrency`` 提供幂等控制和 Redis 分布式锁。
- ``logging`` 管理请求 ID 并记录请求日志。
- ``models`` 提供审计与软删除模型基类、查询集和管理器。
- ``observability`` 提供存活与就绪检查、Prometheus 指标和错误告警。
- ``storage`` 校验上传文件。

本包只提供业务应用共用的基础设施，不包含具体业务领域逻辑。
"""
