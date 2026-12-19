"""平台业务用户(account.User)的 Django Admin 管理配置。"""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import admin, messages
from django.contrib.auth.password_validation import validate_password

from account.models import User
from Backend.framework.access.login_guard import clear_login_failures
from Backend.framework.access.token_service import TokenService


class PlatformUserAdminForm(forms.ModelForm):
    """支持后台安全设置新密码(自动哈希并吊销旧令牌),不直接暴露密文哈希。"""

    new_password = forms.CharField(
        label="重置密码(留空不修改)",
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="填写新密码将自动哈希保存并强制该用户全端重新登录。",
    )

    class Meta:
        model = User
        fields = ("username", "email", "role", "is_delete")

    def clean_new_password(self) -> str:
        raw = self.cleaned_data.get("new_password") or ""
        if raw:
            candidate = (
                self.instance
                if self.instance.pk
                else User(
                    username=self.cleaned_data.get("username", ""),
                    email=self.cleaned_data.get("email", ""),
                )
            )
            validate_password(raw, user=candidate)  # type: ignore[arg-type]
        return raw


@admin.register(User)
class PlatformUserAdmin(admin.ModelAdmin):
    form = PlatformUserAdminForm
    list_display = (
        "id",
        "username",
        "email",
        "role",
        "is_delete",
        "token_version",
        "created_time",
        "updated_time",
    )
    list_filter = ("role", "is_delete")
    search_fields = ("username", "email")
    readonly_fields = (
        "token_version",
        "created_time",
        "updated_time",
        "deleted_time",
        "created_by",
        "updated_by",
    )
    ordering = ("-id",)
    actions = ("disable_selected_users", "restore_selected_users", "unlock_selected_users")

    def save_model(self, request: Any, obj: User, form: Any, change: bool) -> None:
        new_password = (
            form.cleaned_data.get("new_password") if hasattr(form, "cleaned_data") else ""
        )
        if new_password:
            obj.set_password(new_password)
        elif not change and not obj.password:
            obj.set_password(None)

        super().save_model(request, obj, form, change)

        if new_password or obj.is_delete:
            TokenService.revoke_user_tokens(obj)
        else:
            TokenService.invalidate_user_cache(obj.pk)

    def delete_model(self, request: Any, obj: User) -> None:
        obj.soft_delete()
        TokenService.revoke_user_tokens(obj)

    def delete_queryset(self, request: Any, queryset: Any) -> None:
        for user in queryset:
            user.soft_delete()
            TokenService.revoke_user_tokens(user)

    @admin.action(description="停用所选用户(软删除并强制下线)")
    def disable_selected_users(self, request: Any, queryset: Any) -> None:
        count = 0
        for user in queryset:
            user.soft_delete()
            TokenService.revoke_user_tokens(user)
            count += 1
        self.message_user(request, f"已停用 {count} 个账号并吊销其全部会话。", messages.SUCCESS)

    @admin.action(description="恢复所选已停用用户")
    def restore_selected_users(self, request: Any, queryset: Any) -> None:
        count = 0
        for user in queryset:
            user.restore()
            count += 1
        self.message_user(request, f"已恢复 {count} 个账号。", messages.SUCCESS)

    @admin.action(description="解除所选用户的登录/重置密码防爆破锁定")
    def unlock_selected_users(self, request: Any, queryset: Any) -> None:
        count = 0
        for user in queryset:
            clear_login_failures(user.username, scope="login")
            clear_login_failures(user.username, scope="password_reset")
            count += 1
        self.message_user(request, f"已解除 {count} 个账号的防爆破锁定。", messages.SUCCESS)
