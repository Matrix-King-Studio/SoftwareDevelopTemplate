from django.conf import settings
from django.db import connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from django_redis import get_redis_connection


@require_GET
def health(request):
    """Report readiness without exposing connection details or credentials."""
    checks = {"database": "error", "redis": "error"}
    try:
        connection.ensure_connection()
        if connection.is_usable():
            checks["database"] = "ok"
    except Exception:
        pass

    try:
        if get_redis_connection("default").ping():
            checks["redis"] = "ok"
    except Exception:
        pass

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
