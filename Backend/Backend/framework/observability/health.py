import logging
import threading
import time
from typing import Any

from django.conf import settings
from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from django_redis import get_redis_connection

logger = logging.getLogger(__name__)

_HEALTH_CACHE_LOCK = threading.Lock()
_HEALTH_CACHE_STATE: dict[str, Any] = {"expires_at": 0.0, "payload": None, "status": 503}


def reset_health_cache() -> None:
    """清空就绪探针结果缓存(仅供单元测试使用)。"""
    with _HEALTH_CACHE_LOCK:
        _HEALTH_CACHE_STATE["expires_at"] = 0.0
        _HEALTH_CACHE_STATE["payload"] = None
        _HEALTH_CACHE_STATE["status"] = 503


@require_GET
def liveness(request):
    """Lightweight liveness probe that never depends on external services."""
    response = JsonResponse({"status": "ok", "version": settings.APP_VERSION}, status=200)
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def health(request):
    """Report readiness without exposing connection details or credentials.

    默认缓存 3 秒(可通过 ``HEALTH_CACHE_TTL_SECONDS`` 配置),防止外部高频刷就绪探针打满工作线程。
    """
    cache_ttl = max(0, int(getattr(settings, "HEALTH_CACHE_TTL_SECONDS", 3)))
    now = time.monotonic()
    if cache_ttl > 0:
        with _HEALTH_CACHE_LOCK:
            expires_at = float(_HEALTH_CACHE_STATE.get("expires_at") or 0.0)
            cached_payload = _HEALTH_CACHE_STATE.get("payload")
            cached_status = int(_HEALTH_CACHE_STATE.get("status") or 503)
            if isinstance(cached_payload, dict) and now < expires_at:
                response = JsonResponse(cached_payload, status=cached_status)
                response["Cache-Control"] = "no-store"
                return response

    checks = {"database": "error", "redis": "error"}
    try:
        connection.ensure_connection()
        if connection.is_usable():
            checks["database"] = "ok"
    except Exception as exc:
        logger.warning("Readiness database check failed: %s", type(exc).__name__)

    try:
        if get_redis_connection("default").ping():
            checks["redis"] = "ok"
    except Exception as exc:
        logger.warning("Readiness redis check failed: %s", type(exc).__name__)

    ready = all(value == "ok" for value in checks.values())
    payload = {
        "status": "ok" if ready else "error",
        "version": settings.APP_VERSION,
        "checks": checks,
    }
    status_code = 200 if ready else 503
    if cache_ttl > 0:
        with _HEALTH_CACHE_LOCK:
            _HEALTH_CACHE_STATE["expires_at"] = time.monotonic() + cache_ttl
            _HEALTH_CACHE_STATE["payload"] = payload
            _HEALTH_CACHE_STATE["status"] = status_code

    response = JsonResponse(payload, status=status_code)
    response["Cache-Control"] = "no-store"
    return response
