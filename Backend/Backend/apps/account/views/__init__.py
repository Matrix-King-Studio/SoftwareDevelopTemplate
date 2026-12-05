"""账户视图统一出口。"""

from account.views.auth import (
    ChangePasswordView,
    CurrentUserView,
    LoginView,
    LogoutView,
    RefreshTokenView,
    RegisterView,
)

__all__ = [
    "RegisterView",
    "LoginView",
    "CurrentUserView",
    "LogoutView",
    "RefreshTokenView",
    "ChangePasswordView",
]
