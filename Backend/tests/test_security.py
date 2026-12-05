"""
安全相关测试:CSRF 中间件只拦截普通 Django 表单视图、部署密钥检查、
注册密码规则、公开接口限流,以及数据库连接配置。
"""

from unittest.mock import patch

from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.test import Client, SimpleTestCase, override_settings
from django.urls import include, path
from rest_framework.test import APIClient, APITestCase
from rest_framework.throttling import ScopedRateThrottle

from Backend.settings.base import (
    _INSECURE_DEV_SECRET_KEY,
    build_mysql_config,
    ensure_deploy_secrets,
    ensure_deploy_security,
)

CONFIGURED_KEY = "unit-test-signing-key-" + "a1b2c3d4" * 6


def _plain_form_view(request):
    return HttpResponse("ok")


urlpatterns = [
    path("auth/", include("account.urls")),
    path("form/", _plain_form_view),
]


@override_settings(ROOT_URLCONF=__name__)
class CsrfTests(APITestCase):
    def test_plain_django_post_view_requires_csrf_token(self):
        response = Client(enforce_csrf_checks=True).post("/form/")
        self.assertEqual(response.status_code, 403)

    def test_api_views_are_exempt_from_csrf(self):
        response = APIClient(enforce_csrf_checks=True).post(
            "/auth/login/", {"username": "nobody", "password": "x"}, format="json"
        )
        self.assertEqual(response.status_code, 400)


class DeploySecretTests(SimpleTestCase):
    def test_missing_placeholder_short_or_dev_secret_keys_are_rejected(self):
        cases = (
            ("", CONFIGURED_KEY),
            ("CHANGE_ME", CONFIGURED_KEY),
            ("short-secret-key", CONFIGURED_KEY),
            (_INSECURE_DEV_SECRET_KEY, CONFIGURED_KEY),
            ("django-insecure-generated-by-startproject", CONFIGURED_KEY),
            (CONFIGURED_KEY, _INSECURE_DEV_SECRET_KEY),
            (CONFIGURED_KEY, "CHANGE_ME"),
            ("a" * 40, CONFIGURED_KEY),
        )
        for index, (secret_key, jwt_secret_key) in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(ImproperlyConfigured):
                ensure_deploy_secrets(secret_key, jwt_secret_key)

    def test_configured_secret_keys_pass_and_prod_requires_distinct_keys(self):
        ensure_deploy_secrets(CONFIGURED_KEY, CONFIGURED_KEY)
        with self.assertRaises(ImproperlyConfigured):
            ensure_deploy_secrets(CONFIGURED_KEY, CONFIGURED_KEY, require_distinct=True)
        ensure_deploy_secrets(CONFIGURED_KEY, CONFIGURED_KEY + "-jwt", require_distinct=True)

    def test_prod_security_gate_rejects_wildcard_cors_and_placeholders(self):
        with self.assertRaises(ImproperlyConfigured):
            ensure_deploy_security(cors_allow_all_origins=True, cors_allow_credentials=True)
        with self.assertRaises(ImproperlyConfigured):
            ensure_deploy_security(cors_allow_all_origins=True, cors_allow_credentials=False)
        with self.assertRaises(ImproperlyConfigured):
            ensure_deploy_security(
                cors_allow_all_origins=False,
                cors_allow_credentials=True,
                required_values={"MYSQL_PASSWORD": "CHANGE_ME"},
            )
        ensure_deploy_security(
            cors_allow_all_origins=False,
            cors_allow_credentials=True,
            required_values={"MYSQL_HOST": "mysql", "REDIS_HOST": "redis"},
        )


class MysqlConfigTests(SimpleTestCase):
    def test_persistent_connections_are_health_checked(self):
        config = build_mysql_config(
            name="db", host="mysql", port="3306", user="u", password="p", conn_max_age=60
        )["default"]
        self.assertEqual(config["CONN_MAX_AGE"], 60)
        self.assertTrue(config["CONN_HEALTH_CHECKS"])
        self.assertEqual(
            config["OPTIONS"],
            {
                "connect_timeout": 5,
                "read_timeout": 30,
                "write_timeout": 30,
                "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
            },
        )


class PasswordRuleTests(APITestCase):
    def register(self, username, password):
        return self.client.post(
            "/auth/registration/",
            {"username": username, "password1": password, "password2": password},
            format="json",
        ).json()

    def test_common_numeric_password_reports_every_rule(self):
        body = self.register("lisi", "12345678")
        self.assertEqual(body["code"], 400)
        self.assertEqual(body["message"], "password1: 这个密码太常见了。")
        self.assertEqual(
            body["error"]["detail"], "password1: 这个密码太常见了。; password1: 密码只包含数字。"
        )
        self.assertEqual(body["error"]["code"], "AUTH_PASSWORD_POLICY_VIOLATION")

    def test_short_password_message_is_chinese(self):
        body = self.register("lisi", "Ab3$xy")
        self.assertEqual(body["message"], "password1: 密码太短,至少需要 8 个字符。")

    def test_password_similar_to_username_is_rejected(self):
        body = self.register("zhangsan2026", "zhangsan2026")
        self.assertEqual(body["message"], "password1: 密码跟 用户名 太相似了。")


class ThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_public_auth_endpoints_are_throttled(self):
        endpoints = (
            ("login", "/auth/login/"),
            ("register", "/auth/registration/"),
            ("token_refresh", "/auth/token/refresh/"),
        )
        for scope, url in endpoints:
            with (
                self.subTest(scope=scope),
                patch.dict(ScopedRateThrottle.THROTTLE_RATES, {scope: "2/min"}),
            ):
                for _ in range(2):
                    self.assertNotEqual(self.client.post(url, {}, format="json").status_code, 429)
                response = self.client.post(url, {}, format="json")
                self.assertEqual(response.status_code, 429)
                self.assertIn("Retry-After", response)
                body = response.json()
                self.assertTrue(body["message"].startswith("请求已被限流"))

    def test_spoofed_leftmost_x_forwarded_for_cannot_bypass_throttle(self):
        """存在反向代理(NUM_PROXIES=1)时,伪造 X-Forwarded-For 左端 IP 无法绕过限流。"""
        with patch.dict(ScopedRateThrottle.THROTTLE_RATES, {"login": "2/min"}):
            for idx in range(2):
                resp = self.client.post(
                    "/auth/login/",
                    {},
                    format="json",
                    HTTP_X_FORWARDED_FOR=f"10.0.0.{idx}, 203.0.113.5",
                )
                self.assertNotEqual(resp.status_code, 429)
            blocked = self.client.post(
                "/auth/login/",
                {},
                format="json",
                HTTP_X_FORWARDED_FOR="10.0.0.99, 203.0.113.5",
            )
            self.assertEqual(blocked.status_code, 429)
