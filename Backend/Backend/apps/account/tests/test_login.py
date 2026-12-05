from account.models import User
from account.tests.base import TEST_PASSWORD, AccountApiTestCase
from tests.helpers import assert_envelope, assert_http_envelope


class LoginTests(AccountApiTestCase):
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
