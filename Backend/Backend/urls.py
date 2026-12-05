"""
Backend 项目根路由。

挂载:
- ``admin/``：Django Admin 后台(SimpleUI 美化)
- ``auth/``：账户认证接口(登录/注册/当前用户/登出/刷新)
- ``health/``：就绪检查

前端经 Vite 代理(``/api`` → 后端,rewrite 去掉 ``/api``),
故前端 ``/api/auth/login/`` 实际命中后端 ``/auth/login/``。
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from Backend.health import health

urlpatterns = [
    path("health/", health, name="health"),
    path("admin/", admin.site.urls),
    path("auth/", include("account.urls")),
]

urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# DRF 之外的错误(未匹配路由、中间件异常等)同样返回 {code, message, data, requestId}。
# Django 仅在 DEBUG=False 时使用这些视图;DEBUG=True 时 404/500 仍显示调试页面。
handler400 = "Backend.utils.drf.exception_handler.bad_request"
handler403 = "Backend.utils.drf.exception_handler.permission_denied"
handler404 = "Backend.utils.drf.exception_handler.page_not_found"
handler500 = "Backend.utils.drf.exception_handler.server_error"
