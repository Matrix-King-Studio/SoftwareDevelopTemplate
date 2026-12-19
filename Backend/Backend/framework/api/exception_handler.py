"""
DRF 全局异常处理器与 Django 级 JSON 错误视图。

所有错误响应统一为::

    {
        "code": <HTTP 状态码>,
        "message": "<一句话错误提示>",
        "data": {},
        "requestId": "<本次请求唯一 ID>",
        "error": {"code": "<业务错误码>", "detail": "<详细错误信息>", "fieldErrors": {...}}
    }

- ``error.code``: 机器可读的稳定业务错误码,供前端精确分流(例如仅在
  ``AUTH_TOKEN_EXPIRED`` 时静默刷新令牌)
- ``message``: 可直接展示给用户。校验错误取第一条,如 ``username: 该字段是必填项。``
- ``error.detail``: 完整错误描述字符串。校验错误为全部错误以 ``; `` 连接
- ``error.fieldErrors``: 仅在存在字段级校验错误时附带,供前端表单按字段高亮回显
- 非 DRF 异常(500/503): DEBUG 环境 detail 为 ``异常类型: 异常信息``;
  DEBUG=False 时 detail 与 message 相同,不暴露内部信息,排查凭 requestId 检索日志
"""

import logging
from collections.abc import Iterable, Iterator

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError, InterfaceError, OperationalError
from django.http import Http404, JsonResponse
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import RedisError
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    MethodNotAllowed,
    NotAuthenticated,
    NotFound,
    ParseError,
    PermissionDenied,
    Throttled,
    ValidationError,
)
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.views import set_rollback

from Backend.framework.api.envelope import build_error_envelope, build_error_payload
from Backend.framework.api.error_codes import (
    ErrorCode,
    default_error_code_for_status,
    is_known_error_code,
)
from Backend.framework.api.views import error_response
from Backend.framework.logging.request_id import get_request_id
from Backend.framework.observability.alerting import send_error_alert

logger = logging.getLogger(__name__)

# django-redis 把 Redis 连接/超时错误包装为 ConnectionInterrupted(不是 RedisError 子类)
_CACHE_ERRORS = (RedisError, ConnectionInterrupted)


def _describe_context(context):
    """提取 ``POST /auth/login/ view=LoginView`` 形式的请求摘要,用于异常日志。"""
    request = context.get("request")
    view = context.get("view")
    method = getattr(request, "method", "-")
    path = getattr(request, "path", "-")
    view_name = type(view).__name__ if view is not None else "-"
    return f"{method} {path} view={view_name}"


def _dedup_scope(context):
    """基于路由模板而非动态 Path 生成告警去重作用域,避免 /orders/1 与 /orders/2 穿透冷却。"""
    request = context.get("request")
    view = context.get("view")
    method = getattr(request, "method", "-")
    resolver_match = getattr(request, "resolver_match", None)
    route = getattr(resolver_match, "route", None) or getattr(request, "path", "-")
    view_name = type(view).__name__ if view is not None else "-"
    return f"{method}:{route}:{view_name}"


def _iter_validation_codes(codes: object) -> Iterator[str]:
    children: Iterable[object]
    if isinstance(codes, dict):
        children = codes.values()
    elif isinstance(codes, list):
        children = codes
    else:
        if isinstance(codes, str):
            yield codes
        return
    for child in children:
        yield from _iter_validation_codes(child)


def _resolve_drf_error_code(exc: Exception, status_code: int) -> str:
    """为 DRF 异常映射稳定的业务错误码。"""
    if isinstance(exc, ValidationError):
        validation_codes = set(_iter_validation_codes(exc.get_codes()))
        if len(validation_codes) == 1:
            validation_code = next(iter(validation_codes))
            if is_known_error_code(validation_code):
                return str(validation_code)
        return ErrorCode.VALIDATION_ERROR.value
    if isinstance(exc, APIException):
        codes = exc.get_codes()
        if is_known_error_code(codes):
            return str(codes)
    if isinstance(exc, ParseError):
        return ErrorCode.REQUEST_PARSE_ERROR.value
    if isinstance(exc, NotAuthenticated):
        return ErrorCode.AUTH_REQUIRED.value
    if isinstance(exc, AuthenticationFailed):
        return ErrorCode.AUTH_TOKEN_INVALID.value
    if isinstance(exc, PermissionDenied):
        return ErrorCode.PERMISSION_DENIED.value
    if isinstance(exc, NotFound):
        return ErrorCode.NOT_FOUND.value
    if isinstance(exc, MethodNotAllowed):
        return ErrorCode.METHOD_NOT_ALLOWED.value
    if isinstance(exc, Throttled):
        return ErrorCode.RATE_LIMITED.value
    return default_error_code_for_status(status_code)


def _wrap_drf_response(exc, response, context):
    """把 DRF 默认错误响应改写为统一结构,保留其状态码与响应头(Retry-After 等)。"""
    # 403→401 修正:仅针对认证失败,不影响真正的权限拒绝
    if response.status_code == status.HTTP_403_FORBIDDEN and isinstance(
        exc, AuthenticationFailed | NotAuthenticated
    ):
        response.status_code = status.HTTP_401_UNAUTHORIZED

    is_validation = isinstance(exc, ValidationError)
    error_code = _resolve_drf_error_code(exc, response.status_code)
    response.data = build_error_envelope(
        response.status_code,
        response.data,
        unwrap_detail=not is_validation,
        error_code=error_code,
        include_field_errors=is_validation,
    )
    if response.status_code >= 500:
        context_summary = _describe_context(context)
        logger.error("%s | %s: %s", context_summary, type(exc).__name__, exc, exc_info=exc)
        send_error_alert(
            title="后端 5xx 服务端异常告警",
            context_summary=context_summary,
            dedup_scope=_dedup_scope(context),
            error_type=type(exc).__name__,
            error_message=str(exc),
            request_id=get_request_id(),
            status_code=response.status_code,
        )
    return response


def _classify(exc):
    """为 DRF 不处理的异常确定状态码、业务错误码与提示。"""
    if isinstance(exc, OperationalError | InterfaceError):
        return (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            ErrorCode.DATABASE_UNAVAILABLE,
            "数据库服务暂不可用,请稍后重试",
        )
    if isinstance(exc, DatabaseError):
        return status.HTTP_500_INTERNAL_SERVER_ERROR, ErrorCode.INTERNAL_ERROR, "数据库操作失败"
    if isinstance(exc, _CACHE_ERRORS):
        return (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            ErrorCode.CACHE_UNAVAILABLE,
            "缓存服务暂不可用,请稍后重试",
        )
    return status.HTTP_500_INTERNAL_SERVER_ERROR, ErrorCode.INTERNAL_ERROR, "服务器内部错误"


def custom_exception_handler(exc, context):
    """DRF 全局异常处理器:保证所有错误响应为统一结构。

    处理顺序:
    1. DRF 已知异常(校验、认证、权限、404、限流等):沿用 DRF 状态码,改写响应体
    2. 其他异常:按类型映射 409/500/503,记录错误日志,回滚请求事务
    """
    if isinstance(exc, Http404):
        # Django 的 Http404(如 DRF 通用视图的 get_object_or_404)带英文提示
        # "No User matches the given query.",会暴露模型名;统一换成 DRF 的中文"未找到。"
        exc = NotFound()
    elif isinstance(exc, DjangoValidationError):
        # 业务层直接调用 model.full_clean() 等抛出的 Django 原生校验异常统一转为 DRF 400
        validation_detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
        exc = ValidationError(validation_detail)
    response = drf_exception_handler(exc, context)
    if response is not None:
        return _wrap_drf_response(exc, response, context)

    if isinstance(exc, IntegrityError):
        logger.warning("%s | IntegrityError: %s", _describe_context(context), exc)
        set_rollback()
        detail = f"{type(exc).__name__}: {exc}" if settings.DEBUG else None
        return error_response(
            "数据冲突，请勿重复提交",
            status.HTTP_409_CONFLICT,
            detail=detail,
            error_code=ErrorCode.CONFLICT,
        )

    status_code, error_code, message = _classify(exc)
    context_summary = _describe_context(context)
    logger.error("%s | %s: %s", context_summary, type(exc).__name__, exc, exc_info=exc)
    send_error_alert(
        title="后端 5xx 服务端异常告警",
        context_summary=context_summary,
        dedup_scope=_dedup_scope(context),
        error_type=type(exc).__name__,
        error_message=str(exc),
        request_id=get_request_id(),
        status_code=status_code,
    )
    # 异常不再向上抛出,需与 DRF 默认处理一致地标记 ATOMIC_REQUESTS 事务回滚
    set_rollback()
    detail = f"{type(exc).__name__}: {exc}" if settings.DEBUG else None
    return error_response(message, status_code, detail=detail, error_code=error_code)


# ═══════════════════════════════════════════════════════════════════════════════
# Django 级错误视图:DRF 之外的错误(未匹配路由、中间件异常等)也返回统一 JSON
# ═══════════════════════════════════════════════════════════════════════════════


def _json_error(status_code, message, detail=None, *, error_code: ErrorCode | None = None):
    payload = build_error_payload(status_code, message, detail=detail, error_code=error_code)
    return JsonResponse(payload, status=status_code, json_dumps_params={"ensure_ascii": False})


def bad_request(request, exception):
    return _json_error(status.HTTP_400_BAD_REQUEST, "请求无效", error_code=ErrorCode.BAD_REQUEST)


def permission_denied(request, exception):
    return _json_error(
        status.HTTP_403_FORBIDDEN,
        "您没有执行该操作的权限",
        error_code=ErrorCode.PERMISSION_DENIED,
    )


def page_not_found(request, exception):
    return _json_error(
        status.HTTP_404_NOT_FOUND,
        "接口不存在",
        detail=f"{request.method} {request.path} 没有匹配的接口",
        error_code=ErrorCode.NOT_FOUND,
    )


def server_error(request):
    method = getattr(request, "method", "-")
    path = getattr(request, "path", "-")
    resolver_match = getattr(request, "resolver_match", None)
    route = getattr(resolver_match, "route", None) or path
    send_error_alert(
        title="后端 500 未捕获异常告警",
        context_summary=f"{method} {path} view=handler500",
        dedup_scope=f"{method}:{route}:handler500",
        error_type="UnhandledServerError",
        error_message="Django handler500 triggered",
        request_id=get_request_id(),
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
    return _json_error(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "服务器内部错误",
        error_code=ErrorCode.INTERNAL_ERROR,
    )
