from unittest.mock import patch

from django.db import IntegrityError

from account.models import User
from account.tests.base import TEST_PASSWORD, AccountApiTestCase
from Backend.framework.api.error_codes import ErrorCode
from tests.helpers import assert_envelope, assert_http_envelope


class RegistrationTests(AccountApiTestCase):
    def test_register_success(self):
        """注册成功返回令牌对与用户信息。"""
        resp = self._register()
        body = assert_envelope(self, resp, 200)
        self.assertIn("access_token", body["data"])
        self.assertIn("refresh_token", body["data"])
        user = User.objects.get(username="alice")
        self.assertEqual(
            body["data"]["user"],
            {"id": user.pk, "username": "alice", "email": "", "roles": ["user"]},
        )

    def test_register_password_mismatch(self):
        """两次密码不一致返回 400。"""
        resp = self.client.post(
            self.register_url,
            {
                "username": "bob",
                "password1": TEST_PASSWORD,
                "password2": "different",
            },
            format="json",
        )
        body = assert_http_envelope(self, resp, 400)
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_PASSWORD_MISMATCH.value)
        self.assertEqual(body["error"]["fieldErrors"], {"password2": ["两次输入的密码不一致"]})

    def test_register_rejects_invalid_username(self):
        """非法用户名(空格/HTML 标签等)应被模型同源校验规则拒绝。"""
        for username in ("bad name", "user<script>", "name/slash"):
            with self.subTest(username=username):
                resp = self._register(username=username)
                assert_http_envelope(self, resp, 400)

    def test_register_concurrent_duplicate_returns_400(self):
        """并发注册触发唯一索引冲突时返回 400 而非 500。"""
        with patch.object(User.objects, "create_user", side_effect=IntegrityError("duplicate")):
            resp = self._register(username="race_user")
        body = assert_http_envelope(self, resp, 400)
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_USERNAME_TAKEN.value)
        self.assertEqual(body["error"]["fieldErrors"], {"username": ["该用户名已被注册"]})
        self.assertIn("该用户名已被注册", body["message"])

    def test_duplicate_username_is_specific_unless_other_fields_also_fail(self):
        self._register(username="duplicate_user")
        response = self._register(username="duplicate_user")
        body = assert_http_envelope(self, response, 400)
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_USERNAME_TAKEN.value)

        response = self.client.post(
            self.register_url,
            {
                "username": "duplicate_user",
                "email": "invalid-email",
                "password1": TEST_PASSWORD,
                "password2": TEST_PASSWORD,
            },
            format="json",
        )
        body = assert_http_envelope(self, response, 400)
        self.assertEqual(body["error"]["code"], ErrorCode.VALIDATION_ERROR.value)
        self.assertEqual(set(body["error"]["fieldErrors"]), {"email", "username"})
