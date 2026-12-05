"""账户视图统一出口。"""

from account.views.auth import (
    ChangePasswordView,
    CurrentUserView,
    LoginView,
    LogoutView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    RefreshTokenView,
    RegisterView,
    SessionDetailView,
    SessionListView,
)

__all__ = [
    "RegisterView",
    "LoginView",
    "CurrentUserView",
    "LogoutView",
    "RefreshTokenView",
    "ChangePasswordView",
    "SessionListView",
    "SessionDetailView",
    "PasswordResetRequestView",
    "PasswordResetConfirmView",
]
