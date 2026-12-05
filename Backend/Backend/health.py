import logging

from django.conf import settings
from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from django_redis import get_redis_connection

logger = logging.getLogger(__name__)


@require_GET
def liveness(request):
    """Lightweight liveness probe that never depends on external services."""
    response = JsonResponse({"status": "ok", "version": settings.APP_VERSION}, status=200)
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def health(request):
    """Report readiness without exposing connection details or credentials."""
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
    response = JsonResponse(
        {
            "status": "ok" if ready else "error",
            "version": settings.APP_VERSION,
            "checks": checks,
        },
        status=200 if ready else 503,
    )
    response["Cache-Control"] = "no-store"
    return response
