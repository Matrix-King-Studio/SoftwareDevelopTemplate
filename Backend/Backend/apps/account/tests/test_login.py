from django.core import mail
from django.core.cache import cache
from django.test import override_settings

from account.models import User
from account.tests.base import TEST_PASSWORD, AccountApiTestCase
from Backend.common.access.password_reset import create_password_reset_token
from Backend.common.api.error_codes import ErrorCode
from tests.helpers import assert_envelope, assert_http_envelope


class LoginTests(AccountApiTestCase):
    change_password_url = "/auth/password/change/"

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def test_deleted_account_cannot_sign_in(self):
        user = User.objects.create_user("deleted", password=TEST_PASSWORD, is_delete=True)
        response = self.client.post(
            self.login_url,
            {"username": user.username, "password": TEST_PASSWORD},
            format="json",
        )
        body = assert_http_envelope(self, response, 403)
        self.assertEqual(body["message"], "账号已停用")

    def test_login_success(self):
        """正确用户名密码登录成功。"""
        self._register(username="carol")
        resp = self.client.post(
            self.login_url, {"username": "carol", "password": TEST_PASSWORD}, format="json"
        )
        body = assert_envelope(self, resp, 200)
        self.assertIn("access_token", body["data"])

    def test_login_wrong_password(self):
        """密码错误返回 400。"""
        self._register(username="dave")
        resp = self.client.post(
            self.login_url, {"username": "dave", "password": "wrong"}, format="json"
        )
        self.assertEqual(resp.status_code, 400)

    @override_settings(AUTH_LOGIN_MAX_FAILURES=3, AUTH_LOGIN_LOCKOUT_SECONDS=60)
    def test_account_locks_after_repeated_failures(self):
        """连续失败达到阈值后触发账号级 429 锁定，防分布式代理撞库。"""
        self._register(username="locktarget")
        for _ in range(3):
            resp = self.client.post(
                self.login_url, {"username": "locktarget", "password": "wrong"}, format="json"
            )
            assert_http_envelope(self, resp, 400)

        locked = self.client.post(
            self.login_url, {"username": "locktarget", "password": TEST_PASSWORD}, format="json"
        )
        body = assert_http_envelope(self, locked, 429)
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_ACCOUNT_LOCKED.value)

    def test_change_password_revokes_old_tokens_and_issues_new_pair(self):
        """修改密码后旧令牌立即失效，新令牌与新密码可正常使用。"""
        tokens = self._register(username="pwuser").json()["data"]
        old_bearer = f"Bearer {tokens['access_token']}"

        # 原密码错误
        bad_old = self.client.post(
            self.change_password_url,
            {
                "old_password": "wrong-password",
                "new_password1": "NewStrongPass#2026",
                "new_password2": "NewStrongPass#2026",
            },
            format="json",
            HTTP_AUTHORIZATION=old_bearer,
        )
        bad_body = assert_http_envelope(self, bad_old, 400)
        self.assertEqual(bad_body["error"]["code"], ErrorCode.AUTH_OLD_PASSWORD_INVALID.value)
        self.assertIn("old_password", bad_body["error"]["fieldErrors"])

        # 新旧密码一致被拒
        same_pw = self.client.post(
            self.change_password_url,
            {
                "old_password": TEST_PASSWORD,
                "new_password1": TEST_PASSWORD,
                "new_password2": TEST_PASSWORD,
            },
            format="json",
            HTTP_AUTHORIZATION=old_bearer,
        )
        same_body = assert_http_envelope(self, same_pw, 400)
        self.assertEqual(same_body["error"]["code"], ErrorCode.AUTH_PASSWORD_UNCHANGED.value)

        # 正常改密
        ok = self.client.post(
            self.change_password_url,
            {
                "old_password": TEST_PASSWORD,
                "new_password1": "NewStrongPass#2026",
                "new_password2": "NewStrongPass#2026",
            },
            format="json",
            HTTP_AUTHORIZATION=old_bearer,
        )
        ok_body = assert_http_envelope(self, ok, 200)
        new_access = ok_body["data"]["access_token"]

        # 旧令牌立即 401 失效，新令牌 200 生效
        assert_http_envelope(
            self, self.client.get(self.user_url, HTTP_AUTHORIZATION=old_bearer), 401
        )
        assert_http_envelope(
            self, self.client.get(self.user_url, HTTP_AUTHORIZATION=f"Bearer {new_access}"), 200
        )

        # 新密码可正常登录
        relogin = self.client.post(
            self.login_url,
            {"username": "pwuser", "password": "NewStrongPass#2026"},
            format="json",
        )
        assert_http_envelope(self, relogin, 200)

    def test_password_reset_request_and_confirm_lifecycle(self):
        """密码重置完整闭环:校验绑定邮箱防任意邮箱接管、一次性令牌确认重置、吊销旧会话、新密码可登录。"""
        tokens = self._register(username="resetuser").json()["data"]
        user = User.objects.get(pk=tokens["user"]["id"])

        # 未绑定邮箱的账号即使提交任意邮箱也不会发出重置令牌(堵死 ATO)
        unbound_req = self.client.post(
            "/auth/password/reset/request/",
            {"username": "resetuser", "email": "attacker@evil.com"},
            format="json",
        )
        assert_http_envelope(self, unbound_req, 200)
        self.assertEqual(len(mail.outbox), 0)

        # 绑定邮箱后,提交不匹配的攻击者邮箱依然不发信
        user.email = "resetuser@example.com"
        user.save(update_fields=["email"])
        wrong_email = self.client.post(
            "/auth/password/reset/request/",
            {"username": "resetuser", "email": "attacker@evil.com"},
            format="json",
        )
        assert_http_envelope(self, wrong_email, 200)
        self.assertEqual(len(mail.outbox), 0)

        # 不存在的账号也返回 200 防枚举且不发邮件
        ghost = self.client.post(
            "/auth/password/reset/request/",
            {"username": "nonexistent_user", "email": "ghost@example.com"},
            format="json",
        )
        assert_http_envelope(self, ghost, 200)
        self.assertEqual(len(mail.outbox), 0)

        # 邮箱与绑定值一致时才向账号绑定邮箱发送通知
        req = self.client.post(
            "/auth/password/reset/request/",
            {"username": "resetuser", "email": "ResetUser@Example.com"},
            format="json",
        )
        assert_http_envelope(self, req, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["resetuser@example.com"])
        self.assertIn("一次性重置令牌", mail.outbox[0].body)

        # 使用错误令牌被拒
        bad = self.client.post(
            "/auth/password/reset/confirm/",
            {
                "username": "resetuser",
                "reset_token": "invalid-reset-token",
                "new_password1": "ResetStrong#2026",
                "new_password2": "ResetStrong#2026",
            },
            format="json",
        )
        bad_body = assert_http_envelope(self, bad, 400)
        self.assertEqual(bad_body["error"]["code"], ErrorCode.AUTH_RESET_TOKEN_INVALID.value)

        # 重复申请会立即作废上一个未使用的重置令牌
        stale_token = create_password_reset_token(user.pk, token_version=user.token_version)
        reset_token = create_password_reset_token(user.pk, token_version=user.token_version)
        stale_resp = self.client.post(
            "/auth/password/reset/confirm/",
            {
                "username": "resetuser",
                "reset_token": stale_token,
                "new_password1": "ResetStrong#2026",
                "new_password2": "ResetStrong#2026",
            },
            format="json",
        )
        assert_http_envelope(self, stale_resp, 400)

        # 使用最新有效一次性令牌完成重置
        ok = self.client.post(
            "/auth/password/reset/confirm/",
            {
                "username": "resetuser",
                "reset_token": reset_token,
                "new_password1": "ResetStrong#2026",
                "new_password2": "ResetStrong#2026",
            },
            format="json",
        )
        assert_http_envelope(self, ok, 200)

        # 重置令牌不可重放
        replay = self.client.post(
            "/auth/password/reset/confirm/",
            {
                "username": "resetuser",
                "reset_token": reset_token,
                "new_password1": "AnotherPass#2026",
                "new_password2": "AnotherPass#2026",
            },
            format="json",
        )
        assert_http_envelope(self, replay, 400)

        # 旧令牌全部失效，新密码登录成功
        assert_http_envelope(
            self,
            self.client.get(self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"),
            401,
        )
        login_ok = self.client.post(
            self.login_url,
            {"username": "resetuser", "password": "ResetStrong#2026"},
            format="json",
        )
        assert_http_envelope(self, login_ok, 200)
