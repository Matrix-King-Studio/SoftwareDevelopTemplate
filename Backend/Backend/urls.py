"""
Backend 项目根路由。

挂载:
- ``admin/``：Django 管理后台
- ``auth/``：账户认证接口(登录/注册/当前用户/登出/刷新)
- ``health/``：就绪检查

前端经 Vite 代理(``/api`` → 后端,rewrite 去掉 ``/api``),
故前端 ``/api/auth/login/`` 实际命中后端 ``/auth/login/``。
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import Http404
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

from Backend.framework.observability.health import health, liveness
from Backend.framework.observability.metrics import metrics_view


def _api_docs_guard(view_func):
    """仅在 DEBUG=True 或显式启用 ENABLE_API_DOCS=True 时开放 OpenAPI 文档路由。"""

    def wrapped(request, *args, **kwargs):
        if not (settings.DEBUG or getattr(settings, "ENABLE_API_DOCS", False)):
            raise Http404
        return view_func(request, *args, **kwargs)

    return wrapped


_admin_path = str(getattr(settings, "ADMIN_URL_PATH", "admin/") or "admin/").strip("/") + "/"

urlpatterns = [
    path("health/", health, name="health"),
    path("health/live/", liveness, name="health-live"),
    path("metrics/", metrics_view, name="metrics"),
    path(_admin_path, admin.site.urls),
    path("auth/", include("account.urls")),
    path("schema/", _api_docs_guard(SpectacularAPIView.as_view()), name="api-schema"),
    path(
        "docs/",
        _api_docs_guard(SpectacularSwaggerView.as_view(url_name="api-schema")),
        name="api-docs",
    ),
    path(
        "redoc/",
        _api_docs_guard(SpectacularRedocView.as_view(url_name="api-schema")),
        name="api-redoc",
    ),
]

urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# DRF 之外的错误(未匹配路由、中间件异常等)同样附带统一的 error 对象。
# Django 仅在 DEBUG=False 时使用这些视图;DEBUG=True 时 404/500 仍显示调试页面。
handler400 = "Backend.framework.api.exception_handler.bad_request"
handler403 = "Backend.framework.api.exception_handler.permission_denied"
handler404 = "Backend.framework.api.exception_handler.page_not_found"
handler500 = "Backend.framework.api.exception_handler.server_error"
