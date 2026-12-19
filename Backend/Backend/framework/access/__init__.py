"""认证、令牌与权限公共模块。"""

# 显式导入 OpenAPI 认证扩展,确保 drf-spectacular 自动发现 BearerTokenAuthentication。
from Backend.framework.access import schema as _schema  # noqa: F401
