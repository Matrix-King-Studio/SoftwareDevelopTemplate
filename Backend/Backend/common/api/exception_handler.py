"""
DRF 全局异常处理器与 Django 级 JSON 错误视图。

所有错误响应统一为::

    {
        "code": <HTTP 状态码>,
        "message": "<一句话错误提示>",
        "data": {"detail": "<详细错误信息>"},
        "requestId": "<本次请求唯一 ID>"
    }

- ``message``:可直接展示给用户。校验错误取第一条,如 ``username: 该字段是必填项。``
- ``data.detail``:完整错误描述字符串。校验错误为全部错误以 ``; `` 连接,
  嵌套字段用 ``items[0].name`` 标注路径,不再返回 DRF 默认的 ``{"字段": ["错误"]}`` 结构
- 非 DRF 异常(500/503):DEBUG 环境 detail 为 ``异常类型: 异常信息``;
  DEBUG=False 时 detail 与 message 相同,不暴露内部信息,排查凭 requestId 检索日志

状态码:
- DRF 已知异常沿用其状态码;认证失败的 403 修正为 401
- 数据库连接类异常(OperationalError/InterfaceError)、Redis 异常 → 503
- 其他数据库异常、未知异常 → 500

启用方式:
- DRF:``REST_FRAMEWORK["EXCEPTION_HANDLER"]`` 指向 ``custom_exception_handler``
- Django:根 urls.py 的 ``handler400/403/404/500`` 指向本模块同名视图(DEBUG=False 时生效)
"""

import logging

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError, InterfaceError, OperationalError
from django.http import Http404, JsonResponse
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import RedisError
from rest_framework import status
from rest_framework.exceptions import (
    AuthenticationFailed,
    NotAuthenticated,
    NotFound,
    ValidationError,
)
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.views import set_rollback

from Backend.common.api.envelope import build_error_data, build_error_envelope, build_payload
from Backend.common.api.views import error_response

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


def _wrap_drf_response(exc, response, context):
    """把 DRF 默认错误响应改写为统一结构,保留其状态码与响应头(Retry-After 等)。"""
    # 403→401 修正:仅针对认证失败,不影响真正的权限拒绝
    if response.status_code == status.HTTP_403_FORBIDDEN and isinstance(
        exc, AuthenticationFailed | NotAuthenticated
    ):
        response.status_code = status.HTTP_401_UNAUTHORIZED

    response.data = build_error_envelope(
        response.status_code, response.data, unwrap_detail=not isinstance(exc, ValidationError)
    )
    if response.status_code >= 500:
        logger.error(
            "%s | %s: %s", _describe_context(context), type(exc).__name__, exc, exc_info=exc
        )
    return response


def _classify(exc):
    """为 DRF 不处理的异常确定状态码与提示。"""
    if isinstance(exc, OperationalError | InterfaceError):
        return status.HTTP_503_SERVICE_UNAVAILABLE, "数据库服务暂不可用,请稍后重试"
    if isinstance(exc, DatabaseError):
        return status.HTTP_500_INTERNAL_SERVER_ERROR, "数据库操作失败"
    if isinstance(exc, _CACHE_ERRORS):
        return status.HTTP_503_SERVICE_UNAVAILABLE, "缓存服务暂不可用,请稍后重试"
    return status.HTTP_500_INTERNAL_SERVER_ERROR, "服务器内部错误"


def custom_exception_handler(exc, context):
    """DRF 全局异常处理器:保证所有错误响应为统一结构。

    处理顺序:
    1. DRF 已知异常(校验、认证、权限、404、限流等):沿用 DRF 状态码,改写响应体
    2. 其他异常:按类型映射 500/503,记录一次带堆栈的错误日志,回滚请求事务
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
        return error_response("数据冲突，请勿重复提交", status.HTTP_409_CONFLICT, detail=detail)

    status_code, message = _classify(exc)
    logger.error("%s | %s: %s", _describe_context(context), type(exc).__name__, exc, exc_info=exc)
    # 异常不再向上抛出,需与 DRF 默认处理一致地标记 ATOMIC_REQUESTS 事务回滚
    set_rollback()
    detail = f"{type(exc).__name__}: {exc}" if settings.DEBUG else None
    return error_response(message, status_code, detail=detail)


# ═══════════════════════════════════════════════════════════════════════════════
# Django 级错误视图:DRF 之外的错误(未匹配路由、中间件异常等)也返回统一 JSON
# ═══════════════════════════════════════════════════════════════════════════════


def _json_error(status_code, message, detail=None):
    payload = build_payload(status_code, message, build_error_data(message, detail))
    return JsonResponse(payload, status=status_code, json_dumps_params={"ensure_ascii": False})


def bad_request(request, exception):
    return _json_error(status.HTTP_400_BAD_REQUEST, "请求无效")


def permission_denied(request, exception):
    return _json_error(status.HTTP_403_FORBIDDEN, "您没有执行该操作的权限")


def page_not_found(request, exception):
    return _json_error(
        status.HTTP_404_NOT_FOUND,
        "接口不存在",
        detail=f"{request.method} {request.path} 没有匹配的接口",
    )


def server_error(request):
    return _json_error(status.HTTP_500_INTERNAL_SERVER_ERROR, "服务器内部错误")
