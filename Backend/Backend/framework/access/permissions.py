"""
通用权限类。

提供三类开箱即用的权限抽象:
- ``IsActiveUser``: 要求已认证且账号未被停用/逻辑删除
- ``HasRolePermission``: 基于角色的 RBAC 权限基类,视图声明 ``required_roles = ("admin", ...)``
  (默认读取用户 ``role`` / ``roles`` 属性,业务侧也可按需覆写 ``get_user_roles``)
- ``IsOwnerOrAdmin``: 对象级数据权限基类,防止越权访问他人资源(IDOR);
  视图声明 ``owner_field = "user_id"`` 或直接比对对象主键
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from rest_framework.permissions import BasePermission

from Backend.framework.api.error_codes import ErrorCode

logger = logging.getLogger(__name__)


class IsActiveUser(BasePermission):
    """要求已认证且账号处于启用状态。"""

    message = "账号未登录或已停用"

    def has_permission(self, request, view):
        user = request.user
        if not user or not getattr(user, "is_authenticated", False):
            return False
        return not getattr(user, "is_delete", False)


class HasRolePermission(IsActiveUser):
    """通用 RBAC 角色权限校验。

    视图配置示例::

        class AuditReportView(StandardAPIView):
            permission_classes = [HasRolePermission]
            required_roles = ("admin", "auditor")
    """

    message = "您没有访问该资源所需的角色权限"
    code = ErrorCode.PERMISSION_ROLE_REQUIRED.value

    def get_user_roles(self, user) -> set[str]:
        """提取用户的角色集合,兼容 ``user.roles``(可迭代)、``user.role``(字符串) 与 ``is_staff``。"""
        roles: set[str] = set()
        raw_roles = getattr(user, "roles", None)
        if isinstance(raw_roles, Iterable) and not isinstance(raw_roles, str | bytes):
            roles.update(str(item) for item in raw_roles if item)
        single_role = getattr(user, "role", None)
        if isinstance(single_role, str) and single_role:
            roles.add(single_role)
        if getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
            roles.add("admin")
        return roles

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        required = getattr(view, "required_roles", None)
        if not required:
            # Fail-closed: 挂载了 HasRolePermission 却未声明 required_roles 一律拒绝,防止配置遗漏裸奔
            logger.warning(
                "HasRolePermission denied access on %s: required_roles is not configured",
                type(view).__name__,
            )
            return False
        user_roles = self.get_user_roles(request.user)
        return bool(user_roles.intersection(set(required)))


class IsOwnerOrAdmin(IsActiveUser):
    """对象级防越权(IDOR)权限:只允许资源所有者或管理员访问。

    视图可通过 ``owner_field`` 指定归属字段(默认 ``"user_id"``),支持直接比对模型外键 ID、
    用户实例,或用户自身对象。
    """

    message = "您没有操作该数据对象的权限"
    code = ErrorCode.PERMISSION_OWNERSHIP_REQUIRED.value
    admin_roles = frozenset({"admin"})

    def is_admin(self, user) -> bool:
        if getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
            return True
        role = getattr(user, "role", None)
        if isinstance(role, str) and role in self.admin_roles:
            return True
        roles = getattr(user, "roles", None)
        if isinstance(roles, Iterable) and not isinstance(roles, str | bytes):
            return bool(set(roles).intersection(self.admin_roles))
        return False

    def has_object_permission(self, request, view, obj):
        if not self.has_permission(request, view):
            return False
        if self.is_admin(request.user):
            return True

        owner_field = getattr(view, "owner_field", "user_id")
        owner = getattr(obj, owner_field, None)
        if owner is None and hasattr(obj, "pk") and type(obj) is type(request.user):
            return bool(obj.pk == request.user.pk)
        if owner is not None and hasattr(owner, "pk"):
            return bool(owner.pk == request.user.pk)
        return bool(owner is not None and owner == request.user.pk)
