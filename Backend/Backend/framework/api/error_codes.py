"""统一定义响应 ``error.code`` 的业务错误码及其 OpenAPI 说明。"""

from enum import Enum


class ErrorCode(str, Enum):
    """全局语义化业务错误码。"""

    description: str

    def __new__(cls, value: str, description: str):
        member = str.__new__(cls, value)
        member._value_ = value
        member.description = description
        return member

    BAD_REQUEST = "BAD_REQUEST", "请求无效"
    REQUEST_PARSE_ERROR = "REQUEST_PARSE_ERROR", "请求体无法解析"
    VALIDATION_ERROR = "VALIDATION_ERROR", "参数校验失败或存在多种校验原因"
    PERMISSION_DENIED = "PERMISSION_DENIED", "当前身份无权执行该操作"
    PERMISSION_ROLE_REQUIRED = "PERMISSION_ROLE_REQUIRED", "缺少操作所需的角色"
    PERMISSION_OWNERSHIP_REQUIRED = "PERMISSION_OWNERSHIP_REQUIRED", "无权操作该数据对象"
    NOT_FOUND = "NOT_FOUND", "接口或资源不存在"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED", "接口不接受当前 HTTP 方法"
    NOT_ACCEPTABLE = "NOT_ACCEPTABLE", "接口不能返回 Accept 所要求的格式"
    CONFLICT = "CONFLICT", "数据冲突"
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE", "接口不接受该请求体格式"
    RATE_LIMITED = "RATE_LIMITED", "请求超出频率限制"

    IDEMPOTENCY_KEY_REQUIRED = "IDEMPOTENCY_KEY_REQUIRED", "缺少幂等键"
    IDEMPOTENCY_KEY_INVALID = "IDEMPOTENCY_KEY_INVALID", "幂等键格式无效"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT", "同一幂等请求正在处理"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED", "幂等键已被不同请求参数使用"

    FILE_REQUIRED = "FILE_REQUIRED", "缺少上传文件"
    FILE_EMPTY = "FILE_EMPTY", "上传文件内容为空"
    FILE_TOO_LARGE = "FILE_TOO_LARGE", "上传文件超过大小限制"
    FILE_TYPE_NOT_ALLOWED = "FILE_TYPE_NOT_ALLOWED", "上传文件类型不在允许范围内"
    FILE_VALIDATION_ERROR = "FILE_VALIDATION_ERROR", "文件名、内容或内部结构未通过校验"

    AUTH_REQUIRED = "AUTH_REQUIRED", "未提供认证凭据"
    AUTH_TOKEN_EXPIRED = "AUTH_TOKEN_EXPIRED", "访问令牌已过期，可尝试刷新"
    AUTH_TOKEN_INVALID = "AUTH_TOKEN_INVALID", "访问令牌无效或已吊销"
    AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS", "用户名或密码错误"
    AUTH_USER_DISABLED = "AUTH_USER_DISABLED", "账号已停用"
    AUTH_REFRESH_INVALID = "AUTH_REFRESH_INVALID", "刷新令牌无效、过期或已吊销"
    AUTH_ACCOUNT_LOCKED = "AUTH_ACCOUNT_LOCKED", "登录失败过多，账号暂时锁定"
    AUTH_USERNAME_TAKEN = "AUTH_USERNAME_TAKEN", "注册用户名已被占用"
    AUTH_PASSWORD_MISMATCH = "AUTH_PASSWORD_MISMATCH", "两次输入的密码不一致"
    AUTH_PASSWORD_POLICY_VIOLATION = "AUTH_PASSWORD_POLICY_VIOLATION", "密码未通过密码规则校验"
    AUTH_OLD_PASSWORD_INVALID = "AUTH_OLD_PASSWORD_INVALID", "修改密码时原密码不正确"
    AUTH_PASSWORD_UNCHANGED = "AUTH_PASSWORD_UNCHANGED", "新密码与原密码相同"
    AUTH_RESET_TOKEN_INVALID = "AUTH_RESET_TOKEN_INVALID", "重置令牌无效或已过期"
    AUTH_RESET_LOCKED = "AUTH_RESET_LOCKED", "重置密码失败过多，暂时限制确认"
    AUTH_SESSION_NOT_FOUND = "AUTH_SESSION_NOT_FOUND", "指定设备会话不存在或已失效"

    DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE", "数据库暂不可用"
    CACHE_UNAVAILABLE = "CACHE_UNAVAILABLE", "缓存服务暂不可用"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE", "服务暂不可用"
    INTERNAL_ERROR = "INTERNAL_ERROR", "服务器内部异常"


_STATUS_DEFAULT_CODES: dict[int, ErrorCode] = {
    400: ErrorCode.BAD_REQUEST,
    401: ErrorCode.AUTH_REQUIRED,
    403: ErrorCode.PERMISSION_DENIED,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    406: ErrorCode.NOT_ACCEPTABLE,
    409: ErrorCode.CONFLICT,
    415: ErrorCode.UNSUPPORTED_MEDIA_TYPE,
    429: ErrorCode.RATE_LIMITED,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}

_KNOWN_CODE_VALUES = frozenset(code.value for code in ErrorCode)
ERROR_CODE_CHOICES = [(code.value, code.description) for code in ErrorCode]


def default_error_code_for_status(status_code: int) -> str:
    """按 HTTP 状态码返回默认业务错误码。"""
    if status_code in _STATUS_DEFAULT_CODES:
        return _STATUS_DEFAULT_CODES[status_code].value
    if status_code >= 500:
        return ErrorCode.INTERNAL_ERROR.value
    return ErrorCode.BAD_REQUEST.value


def normalize_error_code(error_code: str | ErrorCode | None, status_code: int) -> str:
    """返回已登记的错误码,缺失或未登记时使用状态码对应的默认值。"""
    if isinstance(error_code, ErrorCode):
        return error_code.value
    if isinstance(error_code, str) and is_known_error_code(error_code.strip()):
        return error_code.strip()
    return default_error_code_for_status(status_code)


def is_known_error_code(value: object) -> bool:
    """判断值是否为本模块定义的标准业务错误码。"""
    return isinstance(value, str) and value in _KNOWN_CODE_VALUES
