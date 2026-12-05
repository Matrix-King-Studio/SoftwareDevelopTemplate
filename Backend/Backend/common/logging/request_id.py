"""
请求 ID(requestId)管理。

基于 ``contextvars`` 在"单次请求"范围内保存 request_id。ContextVar 在同步线程
(Gunicorn sync/gthread)和异步(ASGI)场景下都按请求隔离,使不持有 request 对象的代码
(统一响应构建、全局异常处理、日志过滤器)也能取到当前请求的 requestId。

写入时机:
    ``RequestLogMiddleware`` 在请求进入时调用 ``normalize_request_id()`` 与
    ``set_request_id()``:前端注入的 ``X-Trace-Id`` 格式合规则复用,否则生成新的 uuid;
    请求结束时用返回的 token 调用 ``reset_request_id()`` 还原,避免线程复用时串号。

读取时机:
    统一响应构建、全局异常处理器和 ``RequestIDFilter`` 通过 ``get_request_id()`` 读取。
"""

import logging
import re
from contextvars import ContextVar, Token
from uuid import uuid4

# 允许复用的外部 Trace ID:字母、数字和 ._-,最长 64 字符。
# 前端 generateTraceId() 生成 "<毫秒时间戳>-<随机串>",符合该规则。
# 超长或含空格、控制字符等的值直接丢弃并重新生成,防止日志注入和日志膨胀。
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

_request_id: ContextVar[str] = ContextVar("request_id", default="")


def generate_request_id() -> str:
    """生成新的 request_id(无连字符的 uuid4 十六进制串)。"""
    return uuid4().hex


def normalize_request_id(raw: str | None) -> str:
    """校验外部传入的 Trace ID:合规则原样复用,否则生成新的 request_id。"""
    if raw and _VALID_REQUEST_ID.fullmatch(raw):
        return raw
    return generate_request_id()


def set_request_id(request_id: str) -> Token[str]:
    """写入当前上下文的 request_id,返回用于还原的 token。"""
    return _request_id.set(request_id)


def reset_request_id(token: Token[str]) -> None:
    """用 ``set_request_id()`` 返回的 token 还原上下文,请求结束时调用。"""
    _request_id.reset(token)


def get_request_id(default: str = "") -> str:
    """读取当前上下文的 request_id,未设置时返回 default。"""
    return _request_id.get() or default


class RequestIDFilter(logging.Filter):
    """日志过滤器:为每条日志记录注入 ``request_id`` 字段。

    挂载到 LOGGING 的 handler 后,请求内产生的所有日志(请求摘要、异常堆栈、
    业务代码的 logger 调用)都带上当前请求的 requestId,与响应体 ``requestId``、
    响应头 ``X-Request-Id`` 一致,一个 requestId 即可串起前端报错与后端日志。

    不在请求上下文中的日志(启动日志、管理命令、定时任务)``request_id`` 为 ``"-"``。
    """

    def filter(self, record):
        record.request_id = get_request_id(default="-")
        return True
