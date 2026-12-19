"""
请求日志中间件。

``RequestLogMiddleware`` 放在 MIDDLEWARE 首位,职责:
1. 请求入口确定 requestId:复用格式合规的前端 ``X-Trace-Id``,否则生成新值,
   写入 contextvars 供统一响应、全局异常处理和日志过滤器读取
2. 响应头写入 ``X-Request-Id``,贯通前后端排查链路
3. 每个请求输出一行摘要:方法、路径、状态码、耗时、用户、IP
4. 4xx/5xx 额外输出错误详情、Query 参数和脱敏后的请求体摘要
5. 请求结束还原 requestId,避免线程复用时串号

日志级别:5xx → ERROR,4xx → WARNING,其余 → INFO(受 REQUEST_LOG_SUCCESS_MIN_DURATION_MS 过滤)。
异常堆栈由 DRF 全局异常处理器或 Django ``django.request`` 记录,本中间件不重复记录。
"""

import json
import logging
import time

from django.conf import settings
from django.http import QueryDict

from Backend.framework.logging.request_id import (
    normalize_request_id,
    reset_request_id,
    set_request_id,
)
from Backend.framework.observability.metrics import record_http_request, track_in_progress

request_logger = logging.getLogger("request")

SKIP_LOG_PREFIXES = ("/static/", "/media/")
# /metrics/ 仅跳过 2xx 正常采集日志,401/403 等异常探测仍保留审计日志
QUIET_SUCCESS_PREFIXES = ("/metrics/",)
# 只预读不超过该大小的 JSON/表单请求体;multipart 等请求只记录类型和大小,不读入内存
MAX_CAPTURE_BYTES = 64 * 1024
# 日志中请求体、错误详情的最大长度(字符)
MAX_LOG_TEXT_LENGTH = 1024

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CAPTURE_CONTENT_TYPES = frozenset({"application/json", "application/x-www-form-urlencoded"})

# 字段名(不区分大小写)包含任一片段即脱敏,同时作用于请求体和 Query 参数
_SENSITIVE_KEYWORDS = (
    "password",
    "passwd",
    "pwd",
    "token",
    "secret",
    "authorization",
    "cookie",
    "credential",
    "api_key",
    "apikey",
    "private_key",
    "sid",
    "session",
    "jwt",
    "otp",
    "phone",
    "mobile",
    "id_card",
)
_MASK = "***"


def _is_sensitive(key):
    lowered = str(key).lower()
    return any(keyword in lowered for keyword in _SENSITIVE_KEYWORDS)


def _sanitize(data):
    """递归脱敏敏感字段,返回新对象,不修改原数据。"""
    if isinstance(data, dict):
        return {k: _MASK if _is_sensitive(k) else _sanitize(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_sanitize(item) for item in data]
    return data


def _truncate(text):
    if len(text) > MAX_LOG_TEXT_LENGTH:
        return text[:MAX_LOG_TEXT_LENGTH] + "...(truncated)"
    return text


def _sanitize_log_token(value: str) -> str:
    """移除换行与控制字符,防止伪造多行日志注入(CRLF injection)。"""
    return str(value).replace("\r", "").replace("\n", "").strip()


def _get_client_ip(request):
    """提取客户端真实 IP,与 DRF BaseThrottle.get_ident() / NUM_PROXIES 严格一致。

    - ``NUM_PROXIES <= 0``: 无受信任反向代理,直接返回 ``REMOTE_ADDR``
    - ``NUM_PROXIES == N``: 仅从 ``X-Forwarded-For`` 右侧取倒数第 N 个地址,
      不再无条件回退未校验的 ``X-Real-IP``,防止与 DRF 限流口径不一致或客户端伪造
    """
    meta = request.META
    num_proxies = getattr(settings, "REST_FRAMEWORK", {}).get("NUM_PROXIES") or 0
    if num_proxies > 0:
        forwarded = meta.get("HTTP_X_FORWARDED_FOR")
        if forwarded:
            ips = [item.strip() for item in forwarded.split(",") if item.strip()]
            if ips:
                index = max(0, len(ips) - num_proxies)
                return _sanitize_log_token(ips[index])
    return _sanitize_log_token(meta.get("REMOTE_ADDR", "-")) or "-"


def _get_user_id(request):
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        return user.pk
    return "anonymous"


def _capture_body(request):
    """在视图读取请求体之前缓存小体积 JSON/表单请求体,供错误日志使用。

    Django 读取 ``request.body`` 后会缓存原始字节,DRF 解析时复用该缓存,
    因此预读不影响视图。视图读取后请求流已消费,事后无法再取到请求体。

    Returns
    -------
    bytes | str | None
        原始字节;不预读的请求返回 ``"<类型, 大小>"`` 占位;无请求体返回 None。
    """
    if request.method not in _BODY_METHODS:
        return None
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return None
    if length <= 0:
        return None

    content_type = request.content_type
    if content_type not in _CAPTURE_CONTENT_TYPES or length > MAX_CAPTURE_BYTES:
        return f"<{content_type or 'unknown'}, {length} bytes>"
    try:
        return request.body
    except Exception:  # noqa: BLE001 - 读取失败只影响日志,交给视图按原流程报错
        return "<unreadable>"


def _format_body(raw_body, content_type):
    """解析并脱敏请求体;无法解析时不输出原文,避免未脱敏内容进入日志。"""
    if raw_body is None or isinstance(raw_body, str):
        return raw_body
    try:
        text = raw_body.decode("utf-8")
        data = json.loads(text) if content_type == "application/json" else QueryDict(text).dict()
    except ValueError:  # 含 UnicodeDecodeError、JSONDecodeError
        return f"<invalid {content_type}, {len(raw_body)} bytes>"
    return _truncate(json.dumps(_sanitize(data), ensure_ascii=False, default=str))


def _error_detail(response):
    """从统一响应体读取 ``error.detail``(缺失时取 message);非 DRF 响应返回 None。"""
    payload = getattr(response, "data", None)
    if not isinstance(payload, dict):
        return None
    inner = payload.get("error")
    if isinstance(inner, dict) and isinstance(inner.get("detail"), str):
        return _truncate(inner["detail"])
    message = payload.get("message")
    return _truncate(message) if isinstance(message, str) else None


class RequestLogMiddleware:
    """管理 requestId 的生成、注入与还原,并为每个请求输出一行摘要日志。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(SKIP_LOG_PREFIXES):
            return self.get_response(request)

        request_id = normalize_request_id(request.META.get("HTTP_X_TRACE_ID"))
        token = set_request_id(request_id)
        start = time.monotonic()
        try:
            raw_body = _capture_body(request)
            with track_in_progress():
                response = self.get_response(request)
            elapsed_seconds = time.monotonic() - start
            duration_ms = elapsed_seconds * 1000
            is_quiet_prefix = request.path.startswith(QUIET_SUCCESS_PREFIXES)
            if not is_quiet_prefix:
                record_http_request(request.method, response.status_code, elapsed_seconds)
            response["X-Request-Id"] = request_id
            if not is_quiet_prefix or response.status_code >= 400:
                self._log_request(request, response, duration_ms, raw_body)
            return response
        finally:
            reset_request_id(token)

    @staticmethod
    def _log_request(request, response, duration_ms, raw_body):
        """按状态码选择级别输出单行摘要;requestId 由 RequestIDFilter 注入日志前缀。"""
        status_code = response.status_code
        user_id = _get_user_id(request)
        client_ip = _get_client_ip(request)
        safe_path = _sanitize_log_token(request.path)[:256]
        extra = {
            "http_method": request.method,
            "http_path": safe_path,
            "http_status": status_code,
            "duration_ms": round(duration_ms, 2),
            "user_id": user_id,
            "client_ip": client_ip,
        }
        parts = [
            f"{request.method} {safe_path} {status_code} {duration_ms:.0f}ms",
            f"user={user_id}",
            f"ip={client_ip}",
        ]

        if status_code >= 400:
            detail = _error_detail(response)
            if detail:
                single_line_detail = detail.replace("\r", r"\r").replace("\n", r"\n")
                parts.append(f"error={single_line_detail}")
            query = request.GET.dict()
            if query:
                parts.append(f"query={json.dumps(_sanitize(query), ensure_ascii=False)}")
            body = _format_body(raw_body, request.content_type)
            if body:
                parts.append(f"body={body}")
            level = logging.ERROR if status_code >= 500 else logging.WARNING
            request_logger.log(level, " ".join(parts), extra=extra)
        elif duration_ms >= settings.REQUEST_LOG_SUCCESS_MIN_DURATION_MS:
            request_logger.info(" ".join(parts), extra=extra)

        # 本中间件已记录该响应:标记后 Django 不再为 4xx/5xx 额外输出 "Bad Request: /path"
        # 之类的重复日志。视图异常的堆栈在此之前已由 django.request 记录,不受影响。
        response._has_been_logged = True
