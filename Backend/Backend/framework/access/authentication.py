"""
自定义 Bearer Token 认证后端。

实现项目的 PyJWT Bearer 认证,替代 DRF 默认的 Session / Token 认证。

认证流程:
1. 从请求头 ``Authorization: Bearer <token>`` 提取 token
2. 通过 ``TokenService.parse_access_token_with_user()`` 解码并校验
   签名、过期时间、账号有效性与更新时间
3. 返回 ``(user, payload)`` 元组,DRF 自动注入到 ``request.user`` / ``request.auth``

约定:
- Bearer 关键字严格大小写匹配(RFC 7235)
- 请求头无 Authorization 时返回 None(跳过本认证,交由权限类决定是否拒绝)
- token 过期、无效、用户停用时抛出 AuthenticationFailed(返回 401)

启用方式:
    settings 中配置
    ``REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"] =
      ["Backend.framework.access.authentication.BearerTokenAuthentication"]``
"""

import jwt
from rest_framework import authentication
from rest_framework.exceptions import AuthenticationFailed

from Backend.framework.access.token_service import TokenService, UserDisabledTokenError
from Backend.framework.api.error_codes import ErrorCode


class BearerTokenAuthentication(authentication.BaseAuthentication):
    """校验 access token,并还原当前登录用户。

    DRF 认证后端约定:
    - 返回 ``(user, auth)`` 元组表示认证成功
    - 返回 ``None`` 表示跳过该认证后端(不拦截)
    - 抛出 ``AuthenticationFailed`` 表示认证失败(返回 401 并携带细分 error.code)
    """

    keyword = "Bearer"

    def authenticate(self, request):
        try:
            raw_header = authentication.get_authorization_header(request)
            if not raw_header:
                return None
            header = raw_header.decode("utf-8")
        except UnicodeError as exc:
            raise AuthenticationFailed(
                "Authorization 头格式错误", code=ErrorCode.AUTH_TOKEN_INVALID.value
            ) from exc
        parts = header.split(" ")
        if parts[0] != self.keyword:
            return None
        if len(parts) != 2 or not parts[1]:
            raise AuthenticationFailed(
                "Authorization 头格式错误", code=ErrorCode.AUTH_TOKEN_INVALID.value
            )

        token = parts[1]
        try:
            payload, user = TokenService.parse_access_token_with_user(token)
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationFailed(
                "access_token 已过期", code=ErrorCode.AUTH_TOKEN_EXPIRED.value
            ) from exc
        except UserDisabledTokenError as exc:
            raise AuthenticationFailed(
                "账号已停用", code=ErrorCode.AUTH_USER_DISABLED.value
            ) from exc
        except jwt.InvalidTokenError as exc:
            raise AuthenticationFailed(
                "access_token 无效", code=ErrorCode.AUTH_TOKEN_INVALID.value
            ) from exc

        return user, payload

    def authenticate_header(self, request):
        """返回 WWW-Authenticate 头,使未认证响应为 401 而非 403。"""
        return self.keyword
