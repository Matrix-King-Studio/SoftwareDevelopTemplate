"""
统一业务错误码定义。

响应契约(方案 A):
- 成功响应保持 ``{"code", "message", "data", "requestId"}``
- 错误响应在保留 HTTP 对齐的 ``code`` 基础上,增加语义化字符串 ``errorCode``,
  供前端精确分流(例如仅在 ``AUTH_TOKEN_EXPIRED`` 时尝试静默刷新令牌)。
"""

from enum import Enum


class ErrorCode(str, Enum):
    """全局语义化业务错误码。"""

    # 通用客户端错误 (4xx)
    BAD_REQUEST = "BAD_REQUEST"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    CONFLICT = "CONFLICT"
    RATE_LIMITED = "RATE_LIMITED"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    FILE_VALIDATION_ERROR = "FILE_VALIDATION_ERROR"

    # 认证与会话错误 (401 / 403 / 429)
    AUTH_REQUIRED = "AUTH_REQUIRED"
    AUTH_TOKEN_EXPIRED = "AUTH_TOKEN_EXPIRED"
    AUTH_TOKEN_INVALID = "AUTH_TOKEN_INVALID"
    AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
    AUTH_USER_DISABLED = "AUTH_USER_DISABLED"
    AUTH_REFRESH_INVALID = "AUTH_REFRESH_INVALID"
    AUTH_ACCOUNT_LOCKED = "AUTH_ACCOUNT_LOCKED"

    # 服务端与依赖错误 (5xx)
    DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE"
    CACHE_UNAVAILABLE = "CACHE_UNAVAILABLE"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


_STATUS_DEFAULT_CODES: dict[int, ErrorCode] = {
    400: ErrorCode.BAD_REQUEST,
    401: ErrorCode.AUTH_REQUIRED,
    403: ErrorCode.PERMISSION_DENIED,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    429: ErrorCode.RATE_LIMITED,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}

_KNOWN_CODE_VALUES = frozenset(code.value for code in ErrorCode)


def default_error_code_for_status(status_code: int) -> str:
    """按 HTTP 状态码返回默认业务错误码。"""
    if status_code in _STATUS_DEFAULT_CODES:
        return _STATUS_DEFAULT_CODES[status_code].value
    if status_code >= 500:
        return ErrorCode.INTERNAL_ERROR.value
    return ErrorCode.BAD_REQUEST.value


def normalize_error_code(error_code: str | ErrorCode | None, status_code: int) -> str:
    """将错误码规范化为字符串,缺失时按状态码推导默认值。"""
    if isinstance(error_code, ErrorCode):
        return error_code.value
    if isinstance(error_code, str) and error_code.strip():
        return error_code.strip()
    return default_error_code_for_status(status_code)


def is_known_error_code(value: object) -> bool:
    """判断值是否为本模块定义的标准业务错误码。"""
    return isinstance(value, str) and value in _KNOWN_CODE_VALUES
