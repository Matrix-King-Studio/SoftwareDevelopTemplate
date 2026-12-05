"""Shared setup for account API tests."""

from rest_framework.test import APITestCase

# 满足 AUTH_PASSWORD_VALIDATORS(至少 8 位、不常见、非纯数字、与用户名不相似)的测试密码
TEST_PASSWORD = "Tpl-Verify-2026!"


class AccountApiTestCase(APITestCase):
    def setUp(self):
        self.register_url = "/auth/registration/"
        self.login_url = "/auth/login/"
        self.user_url = "/auth/user/"
        self.logout_url = "/auth/logout/"
        self.refresh_url = "/auth/token/refresh/"

    def _register(self, username="alice", password=TEST_PASSWORD):
        return self.client.post(
            self.register_url,
            {
                "username": username,
                "password1": password,
                "password2": password,
            },
            format="json",
        )
