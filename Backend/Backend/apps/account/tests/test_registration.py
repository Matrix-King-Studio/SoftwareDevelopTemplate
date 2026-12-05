from account.models import User
from account.tests.base import TEST_PASSWORD, AccountApiTestCase
from tests.helpers import assert_envelope


class RegistrationTests(AccountApiTestCase):
    def test_register_success(self):
        """注册成功返回令牌对与用户信息。"""
        resp = self._register()
        body = assert_envelope(self, resp, 200)
        self.assertIn("access_token", body["data"])
        self.assertIn("refresh_token", body["data"])
        user = User.objects.get(username="alice")
        self.assertEqual(body["data"]["user"], {"id": user.pk, "username": "alice"})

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
        self.assertEqual(resp.status_code, 400)
