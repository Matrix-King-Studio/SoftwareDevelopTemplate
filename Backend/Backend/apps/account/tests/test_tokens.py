from unittest.mock import patch

from django.test import override_settings

from account.models import User
from account.tests.base import AccountApiTestCase
from tests.helpers import assert_envelope, assert_http_envelope


class TokenTests(AccountApiTestCase):
    def test_refresh_token(self):
        """refresh token 可续签新 access。"""
        refresh = self._register(username="frank").json()["data"]["refresh_token"]
        resp = self.client.post(self.refresh_url, {"refresh_token": refresh}, format="json")
        body = assert_envelope(self, resp, 200)
        self.assertIn("access_token", body["data"])

    def test_logout_invalidates_token(self):
        """即使时钟未前进，登出也立即撤销旧的两类令牌。"""
        tokens = self._register(username="grace").json()["data"]
        user = User.objects.get(pk=tokens["user"]["id"])
        bearer = f"Bearer {tokens['access_token']}"
        with patch("Backend.common.access.token_service.now", return_value=user.updated_time):
            response = self.client.post(self.logout_url, HTTP_AUTHORIZATION=bearer)
        assert_http_envelope(self, response, 200)

        response = self.client.get(self.user_url, HTTP_AUTHORIZATION=bearer)
        assert_http_envelope(self, response, 401)
        response = self.client.post(
            self.refresh_url, {"refresh_token": tokens["refresh_token"]}, format="json"
        )
        assert_http_envelope(self, response, 401)

    @override_settings(JWT_ACCESS_TOKEN_TTL_MINUTES=-1, JWT_REFRESH_TOKEN_TTL_DAYS=-1)
    def test_expired_tokens_are_rejected(self):
        tokens = self._register().json()["data"]

        response = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"
        )
        body = assert_http_envelope(self, response, 401)
        self.assertEqual(body["message"], "access_token 已过期")

        response = self.client.post(
            self.refresh_url, {"refresh_token": tokens["refresh_token"]}, format="json"
        )
        assert_http_envelope(self, response, 401)

    def test_deleted_account_cannot_use_existing_tokens(self):
        tokens = self._register(username="deleted").json()["data"]
        User.objects.filter(pk=tokens["user"]["id"]).update(is_delete=True)

        response = self.client.get(
            self.user_url, HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"
        )
        assert_http_envelope(self, response, 401)

        response = self.client.post(
            self.refresh_url, {"refresh_token": tokens["refresh_token"]}, format="json"
        )
        assert_http_envelope(self, response, 401)
