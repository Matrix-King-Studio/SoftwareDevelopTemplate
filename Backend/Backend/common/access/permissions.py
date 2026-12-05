"""
通用权限类。

本项目提供两类常用权限:

``IsActiveUser`` 要求已认证且账号处于启用状态。

视图通过 ``permission_classes`` 引用即可,例如::

    class MyView(StandardAPIView):
        permission_classes = [IsActiveUser]

DRF 自带的 ``IsAuthenticated`` / ``AllowAny`` 可按需直接使用。
企业项目如需更细粒度的"角色→模块"映射权限,可在此文件按需扩展。
"""

from rest_framework.permissions import BasePermission


class IsActiveUser(BasePermission):
    """要求已认证且账号处于启用状态。"""

    message = "账号未登录或已停用"

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        return not user.is_delete
