from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from account.models import User
from account.tests.base import TEST_PASSWORD
from tests.helpers import assert_http_envelope


class AdminLoginTests(TestCase):
    def test_builtin_admin_can_log_in_and_uses_separate_credentials(self):
        admin = get_user_model().objects.create_superuser("site-admin", password=TEST_PASSWORD)
        self.assertEqual(admin._meta.label, "auth.User")

        client = Client(enforce_csrf_checks=True)
        login_url = reverse("admin:login")
        self.assertEqual(client.get(login_url).status_code, 200)
        response = client.post(
            login_url,
            {
                "username": admin.username,
                "password": TEST_PASSWORD,
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
                "next": reverse("admin:index"),
            },
        )

        self.assertRedirects(response, reverse("admin:index"))
        self.assertEqual(client.session[SESSION_KEY], str(admin.pk))
        self.assertEqual(client.get(reverse("admin:auth_user_changelist")).status_code, 200)
        assert_http_envelope(self, client.get("/auth/user/"), 401)

        response = client.post(
            "/auth/login/",
            {"username": admin.username, "password": TEST_PASSWORD},
            content_type="application/json",
        )
        assert_http_envelope(self, response, 400)

    def test_jwt_account_password_does_not_grant_admin_access(self):
        user = User.objects.create_user("business-account", password=TEST_PASSWORD)
        response = self.client.post(
            reverse("admin:login"), {"username": user.username, "password": TEST_PASSWORD}
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)
