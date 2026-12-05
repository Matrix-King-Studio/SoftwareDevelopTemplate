from account.tests.base import AccountApiTestCase
from tests.helpers import assert_envelope


class CurrentUserTests(AccountApiTestCase):
    def test_current_user_with_token(self):
        """带 access token 可获取当前用户。"""
        access = self._register(username="erin").json()["data"]["access_token"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        resp = self.client.get(self.user_url)
        body = assert_envelope(self, resp, 200)
        self.assertEqual(body["data"]["username"], "erin")

    def test_current_user_without_token(self):
        """未带 token 访问返回 401。"""
        resp = self.client.get(self.user_url)
        self.assertEqual(resp.status_code, 401)
