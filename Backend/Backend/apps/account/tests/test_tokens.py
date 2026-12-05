from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from account.models import User
from account.tests.base import AccountApiTestCase
from Backend.common.api.error_codes import ErrorCode
from tests.helpers import assert_envelope, assert_http_envelope


class TokenTests(AccountApiTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def test_refresh_token_rotates_and_blocks_replay(self):
        """refresh token 每次刷新轮换新令牌对；重放已消费的旧 refresh 会吊销全部令牌。"""
        tokens = self._register(username="frank").json()["data"]
        first_refresh = tokens["refresh_token"]

        resp = self.client.post(self.refresh_url, {"refresh_token": first_refresh}, format="json")
        body = assert_envelope(self, resp, 200)
        self.assertIn("access_token", body["data"])
        self.assertIn("refresh_token", body["data"])
        second_refresh = body["data"]["refresh_token"]
        self.assertNotEqual(second_refresh, first_refresh)

        # 新签发的 access_token 可正常访问
        ok_resp = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {body['data']['access_token']}"
        )
        assert_http_envelope(self, ok_resp, 200)

        # 重放旧 refresh_token 失败，并触发该用户所有令牌失效（包括新签发的令牌对）
        replay_resp = self.client.post(
            self.refresh_url, {"refresh_token": first_refresh}, format="json"
        )
        assert_http_envelope(self, replay_resp, 401)

        revoked_access = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {body['data']['access_token']}"
        )
        assert_http_envelope(self, revoked_access, 401)

        revoked_refresh = self.client.post(
            self.refresh_url, {"refresh_token": second_refresh}, format="json"
        )
        assert_http_envelope(self, revoked_refresh, 401)

    def test_updating_user_record_does_not_invalidate_tokens(self):
        """修改用户资料触发 updated_time 变化时，已签发令牌不应失效。"""
        tokens = self._register(username="helen").json()["data"]
        user = User.objects.get(pk=tokens["user"]["id"])
        user.save()

        response = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"
        )
        assert_http_envelope(self, response, 200)

    def test_logout_invalidates_token(self):
        """登出递增 token_version，立即撤销旧的两类令牌。"""
        tokens = self._register(username="grace").json()["data"]
        bearer = f"Bearer {tokens['access_token']}"
        response = self.client.post(self.logout_url, HTTP_AUTHORIZATION=bearer)
        assert_http_envelope(self, response, 200)

        response = self.client.get(self.user_url, HTTP_AUTHORIZATION=bearer)
        assert_http_envelope(self, response, 401)
        response = self.client.post(
            self.refresh_url, {"refresh_token": tokens["refresh_token"]}, format="json"
        )
        assert_http_envelope(self, response, 401)

    def test_non_utf8_authorization_header_returns_401(self):
        """非法非 UTF-8 Authorization 头返回 401，而非 500。"""
        for raw in ("Bearer \xff", "Bearer \udcff"):
            with self.subTest(raw=raw):
                response = self.client.get(self.user_url, HTTP_AUTHORIZATION=raw)
                assert_http_envelope(self, response, 401)

    @override_settings(JWT_ACCESS_TOKEN_TTL_MINUTES=-1, JWT_REFRESH_TOKEN_TTL_DAYS=-1)
    def test_expired_tokens_are_rejected(self):
        tokens = self._register().json()["data"]

        response = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"
        )
        body = assert_http_envelope(self, response, 401)
        self.assertEqual(body["message"], "access_token 已过期")
        self.assertEqual(body["errorCode"], ErrorCode.AUTH_TOKEN_EXPIRED.value)

        response = self.client.post(
            self.refresh_url, {"refresh_token": tokens["refresh_token"]}, format="json"
        )
        refresh_body = assert_http_envelope(self, response, 401)
        self.assertEqual(refresh_body["errorCode"], ErrorCode.AUTH_REFRESH_INVALID.value)

    def test_deleted_account_cannot_use_existing_tokens(self):
        tokens = self._register(username="deleted").json()["data"]
        User.objects.filter(pk=tokens["user"]["id"]).update(is_delete=True)

        response = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"
        )
        body = assert_http_envelope(self, response, 401)
        self.assertEqual(body["errorCode"], ErrorCode.AUTH_USER_DISABLED.value)

        response = self.client.post(
            self.refresh_url, {"refresh_token": tokens["refresh_token"]}, format="json"
        )
        assert_http_envelope(self, response, 401)

    def test_user_timestamps_are_timezone_aware(self):
        """USE_TZ=True 时模型时间字段应为带时区的 aware datetime。"""
        tokens = self._register(username="tz_user").json()["data"]
        user = User.objects.get(pk=tokens["user"]["id"])
        self.assertTrue(timezone.is_aware(user.created_time))
        self.assertTrue(timezone.is_aware(user.updated_time))

    @override_settings(JWT_USER_CACHE_TTL_SECONDS=60)
    def test_user_cache_is_invalidated_on_logout(self):
        """启用用户状态缓存时，登出仍会立即失效缓存并拒绝旧令牌。"""
        tokens = self._register(username="cached_user").json()["data"]
        bearer = f"Bearer {tokens['access_token']}"

        assert_http_envelope(self, self.client.get(self.user_url, HTTP_AUTHORIZATION=bearer), 200)
        assert_http_envelope(
            self, self.client.post(self.logout_url, HTTP_AUTHORIZATION=bearer), 200
        )
        assert_http_envelope(self, self.client.get(self.user_url, HTTP_AUTHORIZATION=bearer), 401)
