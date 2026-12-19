from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from account.models import User
from account.tests.base import TEST_PASSWORD, AccountApiTestCase
from Backend.framework.api.error_codes import ErrorCode
from tests.helpers import assert_envelope, assert_http_envelope


class TokenTests(AccountApiTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def test_refresh_token_rotates_and_blocks_replay(self):
        """refresh token 轮换:宽限期内合法并发重试幂等返回,超宽限重放立即吊销全部令牌。"""
        tokens = self._register(username="frank").json()["data"]
        first_refresh = tokens["refresh_token"]

        resp = self.client.post(self.refresh_url, {"refresh_token": first_refresh}, format="json")
        body = assert_envelope(self, resp, 200)
        self.assertIn("access_token", body["data"])
        self.assertIn("refresh_token", body["data"])
        second_refresh = body["data"]["refresh_token"]
        self.assertNotEqual(second_refresh, first_refresh)

        # 宽限期内(如多 Tab 或弱网并发重试)再次提交同一旧 refresh_token 幂等返回同一对新令牌
        grace_resp = self.client.post(
            self.refresh_url, {"refresh_token": first_refresh}, format="json"
        )
        grace_body = assert_envelope(self, grace_resp, 200)
        self.assertEqual(grace_body["data"]["access_token"], body["data"]["access_token"])
        self.assertEqual(grace_body["data"]["refresh_token"], second_refresh)

        # 新签发的 access_token 可正常访问
        ok_resp = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {body['data']['access_token']}"
        )
        assert_http_envelope(self, ok_resp, 200)

        # 超过宽限期后重放旧 refresh_token 立即失败,并触发该用户所有令牌失效
        with override_settings(JWT_REFRESH_GRACE_SECONDS=0):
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

    def test_cross_user_revoke_session_idor_is_blocked(self):
        """用户 B 尝试踢出用户 A 的会话 sid 必须返回 404 且绝不影响用户 A 正常使用。"""
        victim_tokens = self._register(username="victim_user").json()["data"]
        attacker_tokens = self._register(username="attacker_user").json()["data"]

        victim_sessions = self.client.get(
            "/auth/sessions/",
            HTTP_AUTHORIZATION=f"Bearer {victim_tokens['access_token']}",
        ).json()["data"]
        victim_sid = victim_sessions[0]["sid"]

        resp = self.client.delete(
            f"/auth/sessions/{victim_sid}/",
            HTTP_AUTHORIZATION=f"Bearer {attacker_tokens['access_token']}",
        )
        body = assert_http_envelope(self, resp, 404)
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_SESSION_NOT_FOUND.value)

        # 受害者令牌依然有效(未被跨用户写入吊销黑名单)
        still_ok = self.client.get(
            self.user_url,
            HTTP_AUTHORIZATION=f"Bearer {victim_tokens['access_token']}",
        )
        assert_http_envelope(self, still_ok, 200)

    @override_settings(JWT_USER_CACHE_TTL_SECONDS=60)
    def test_cached_user_save_does_not_overwrite_password_and_soft_delete_invalidates(self):
        """启用用户状态缓存时,缓存还原的用户对象保留密码字段延迟加载,不会覆写空密码。"""
        tokens = self._register(username="cached_safe").json()["data"]
        bearer = f"Bearer {tokens['access_token']}"
        assert_http_envelope(self, self.client.get(self.user_url, HTTP_AUTHORIZATION=bearer), 200)

        from Backend.framework.access.token_service import TokenService

        _, cached_user = TokenService.parse_access_token_with_user(tokens["access_token"])
        self.assertIn("password", cached_user.get_deferred_fields())
        cached_user.save()

        fresh = User.objects.get(pk=cached_user.pk)
        self.assertTrue(fresh.check_password(TEST_PASSWORD))

        # 软删除账号立即失效缓存,令牌随即不可用
        fresh.soft_delete()
        assert_http_envelope(self, self.client.get(self.user_url, HTTP_AUTHORIZATION=bearer), 401)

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

    def test_non_bearer_scheme_returns_none_and_falls_through_to_401(self):
        """非 Bearer 认证方案应返回 None 交由认证链继续处理,最终由权限类返回 AUTH_REQUIRED。"""
        response = self.client.get(self.user_url, HTTP_AUTHORIZATION="Basic dXNlcjpwYXNz")
        body = assert_http_envelope(self, response, 401)
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_REQUIRED.value)

    @override_settings(JWT_USER_CACHE_TTL_SECONDS=60)
    def test_concurrent_refresh_uses_lock_and_does_not_revoke_user(self):
        """同一 refresh_token 并发刷新时通过 jti 分布式锁串行化,后到达者命中宽限结果且不误踢全端。"""
        import threading
        import time
        from unittest.mock import patch

        from Backend.framework.access.token_service import TokenService

        tokens = self._register(username="concurrent_ref").json()["data"]
        refresh_token = tokens["refresh_token"]
        # 预热用户状态缓存,避免 SQLite 内存测试库在辅助线程查表触发 table locked
        self.client.get(self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}")

        original_issue = TokenService.issue_token_pair
        second_result: dict[str, object] = {}
        worker_started = threading.Event()
        worker_thread: threading.Thread | None = None

        def run_second_refresh():
            worker_started.set()
            second_result["tokens"] = TokenService.rotate_refresh_token(refresh_token)

        def slow_issue(*args, **kwargs):
            nonlocal worker_thread
            # 模拟第一个请求已占坑 used 但尚未写入 grace 缓存时,第二个并发刷新请求到达
            worker_thread = threading.Thread(target=run_second_refresh)
            worker_thread.start()
            worker_started.wait(timeout=2)
            time.sleep(0.08)
            return original_issue(*args, **kwargs)

        with patch.object(TokenService, "issue_token_pair", side_effect=slow_issue):
            r1 = TokenService.rotate_refresh_token(refresh_token)

        assert worker_thread is not None
        worker_thread.join(timeout=5)
        r2 = second_result.get("tokens")

        self.assertIsNotNone(r1)
        self.assertIsNotNone(r2)
        assert isinstance(r2, dict)
        self.assertEqual(r1["access_token"], r2["access_token"])
        self.assertEqual(r1["refresh_token"], r2["refresh_token"])
        # 账号未被误判重放吊销,新签发的 access_token 可正常访问
        ok = self.client.get(self.user_url, HTTP_AUTHORIZATION=f"Bearer {r1['access_token']}")
        assert_http_envelope(self, ok, 200)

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
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_TOKEN_EXPIRED.value)

        response = self.client.post(
            self.refresh_url, {"refresh_token": tokens["refresh_token"]}, format="json"
        )
        refresh_body = assert_http_envelope(self, response, 401)
        self.assertEqual(refresh_body["error"]["code"], ErrorCode.AUTH_REFRESH_INVALID.value)

    def test_deleted_account_cannot_use_existing_tokens(self):
        tokens = self._register(username="deleted").json()["data"]
        User.objects.filter(pk=tokens["user"]["id"]).update(is_delete=True)

        response = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"
        )
        body = assert_http_envelope(self, response, 401)
        self.assertEqual(body["error"]["code"], ErrorCode.AUTH_USER_DISABLED.value)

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

    def test_multi_device_sessions_list_and_single_device_revoke(self):
        """多设备登录互不干扰，支持查询在线设备列表、精准踢出单台设备及全端登出。"""
        self._register(username="multidev")
        dev1 = self.client.post(
            self.login_url,
            {"username": "multidev", "password": TEST_PASSWORD},
            format="json",
            HTTP_USER_AGENT="DesktopChrome/130",
        ).json()["data"]
        dev2 = self.client.post(
            self.login_url,
            {"username": "multidev", "password": TEST_PASSWORD},
            format="json",
            HTTP_USER_AGENT="MobileSafari/18",
        ).json()["data"]

        # 查询活跃会话，应至少包含两个独立设备且正确标记 is_current
        sessions_resp = self.client.get(
            "/auth/sessions/", HTTP_AUTHORIZATION=f"Bearer {dev1['access_token']}"
        )
        sessions = assert_http_envelope(self, sessions_resp, 200)["data"]
        self.assertGreaterEqual(len(sessions), 2)
        current_items = [item for item in sessions if item["is_current"]]
        other_items = [item for item in sessions if not item["is_current"]]
        self.assertEqual(len(current_items), 1)
        self.assertGreaterEqual(len(other_items), 1)

        # 踢出设备 2 后，设备 2 立即 401，但设备 1 依然 200 正常在线
        dev2_sid = next(item["sid"] for item in other_items if "MobileSafari" in item["device"])
        kick_resp = self.client.delete(
            f"/auth/sessions/{dev2_sid}/",
            HTTP_AUTHORIZATION=f"Bearer {dev1['access_token']}",
        )
        assert_http_envelope(self, kick_resp, 200)

        assert_http_envelope(
            self,
            self.client.get(self.user_url, HTTP_AUTHORIZATION=f"Bearer {dev2['access_token']}"),
            401,
        )
        assert_http_envelope(
            self,
            self.client.get(self.user_url, HTTP_AUTHORIZATION=f"Bearer {dev1['access_token']}"),
            200,
        )

        # 全端登出(all_devices=True)使当前剩余设备也全部失效
        logout_all = self.client.post(
            self.logout_url,
            {"all_devices": True},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {dev1['access_token']}",
        )
        assert_http_envelope(self, logout_all, 200)
        assert_http_envelope(
            self,
            self.client.get(self.user_url, HTTP_AUTHORIZATION=f"Bearer {dev1['access_token']}"),
            401,
        )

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
