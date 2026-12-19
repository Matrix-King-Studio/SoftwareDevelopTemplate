"""Backend 业务框架层。

子包说明:
- ``api``：DRF 统一响应、视图基类、分页、全局异常处理
- ``access``：JWT 令牌服务、Bearer 认证后端、通用权限类
- ``concurrency``：幂等控制与 Redis 分布式锁
- ``logging``：请求 ID(requestId)管理与请求日志中间件
- ``observability``：Prometheus 指标与错误告警
- ``storage``：文件上传安全校验

本包只提供业务应用共用的基础设施，不包含具体业务领域逻辑。
"""
