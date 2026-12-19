"""drf-spectacular OpenAPI 扩展:将自定义 BearerTokenAuthentication 映射为标准 JWT Bearer 方案。"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class BearerTokenAuthenticationScheme(OpenApiAuthenticationExtension):
    """告诉 drf-spectacular 本项目的 BearerTokenAuthentication 对应 HTTP Bearer JWT。"""

    target_class = "Backend.framework.access.authentication.BearerTokenAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
        }
