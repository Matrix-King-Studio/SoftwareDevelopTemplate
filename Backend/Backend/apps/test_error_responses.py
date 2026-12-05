"""
统一错误响应契约测试。

错误响应必须是 ``{"code", "message", "data": {"detail"}, "requestId"}``:
message 与 data.detail 都是字符串,不出现 DRF 默认的 ``{"字段": ["错误"]}`` 结构。
"""

from django.db import OperationalError
from django.test import Client, override_settings
from django.urls import include, path
from django_redis.exceptions import ConnectionInterrupted
from rest_framework import serializers
from rest_framework.exceptions import Throttled
from rest_framework.permissions import AllowAny
from rest_framework.test import APITestCase

from Backend.utils.drf.api import StandardAPIView
from Backend.utils.drf.envelope import flatten_errors


class _ItemSerializer(serializers.Serializer):
    name = serializers.CharField()


class _OrderSerializer(serializers.Serializer):
    items = _ItemSerializer(many=True)
    tags = serializers.ListField(child=serializers.IntegerField())


class _NestedValidationView(StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        _OrderSerializer(data=request.data).is_valid(raise_exception=True)
        return self.success()


_EXCEPTIONS = {
    "runtime": lambda: RuntimeError("boom-secret"),
    "database": lambda: OperationalError("db-secret"),
    "cache": lambda: ConnectionInterrupted(connection=None),
    "throttled": lambda: Throttled(wait=30),
}


class _RaiseView(StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, kind):
        raise _EXCEPTIONS[kind]()


def _django_view_error(request):
    raise RuntimeError("django-secret")


urlpatterns = [
    path("auth/", include("account.urls")),
    path("nested/", _NestedValidationView.as_view()),
    path("raise/<str:kind>/", _RaiseView.as_view()),
    path("django-error/", _django_view_error),
]
handler404 = "Backend.utils.drf.exception_handler.page_not_found"
handler500 = "Backend.utils.drf.exception_handler.server_error"


class FlattenErrorsTests(APITestCase):
    def test_nested_list_and_non_field_errors_become_path_prefixed_strings(self):
        detail = {
            "non_field_errors": ["两次输入的密码不一致"],
            "items": [{}, {"name": ["该字段是必填项。"]}],
            "tags": {0: ["请填写合法的整数值。"]},
        }
        self.assertEqual(
            flatten_errors(detail),
            [
                "两次输入的密码不一致",
                "items[1].name: 该字段是必填项。",
                "tags[0]: 请填写合法的整数值。",
            ],
        )


@override_settings(ROOT_URLCONF=__name__)
class ErrorResponseTests(APITestCase):
    def assertErrorEnvelope(self, response, code):
        body = response.json()
        self.assertEqual(set(body), {"code", "message", "data", "requestId"})
        self.assertEqual(body["code"], code)
        self.assertEqual(response.status_code, code)
        self.assertIsInstance(body["message"], str)
        self.assertEqual(set(body["data"]), {"detail"})
        self.assertIsInstance(body["data"]["detail"], str)
        self.assertTrue(body["requestId"])
        self.assertEqual(body["requestId"], response["X-Request-Id"])
        return body

    def test_validation_error_message_is_first_error_and_detail_lists_all(self):
        response = self.client.post("/auth/registration/", {}, format="json")
        body = self.assertErrorEnvelope(response, 400)
        self.assertEqual(body["message"], "username: 该字段是必填项。")
        self.assertEqual(
            body["data"]["detail"],
            "username: 该字段是必填项。; password1: 该字段是必填项。; password2: 该字段是必填项。",
        )

    def test_nested_validation_error_has_no_raw_drf_structure(self):
        response = self.client.post(
            "/nested/", {"items": [{"name": "ok"}, {}], "tags": ["x"]}, format="json"
        )
        body = self.assertErrorEnvelope(response, 400)
        self.assertEqual(
            body["data"]["detail"],
            "items[1].name: 该字段是必填项。; tags[0]: 请填写合法的整数值。",
        )
        self.assertNotIn("ErrorDetail", response.content.decode())

    def test_business_error_detail_defaults_to_message(self):
        response = self.client.post(
            "/auth/login/", {"username": "nobody", "password": "x"}, format="json"
        )
        body = self.assertErrorEnvelope(response, 400)
        self.assertEqual(body["message"], "用户名或密码错误")
        self.assertEqual(body["data"]["detail"], "用户名或密码错误")

    def test_missing_credentials_return_401_envelope(self):
        body = self.assertErrorEnvelope(self.client.get("/auth/user/"), 401)
        self.assertEqual(body["message"], "身份认证信息未提供。")

    def test_throttled_keeps_retry_after_header(self):
        response = self.client.get("/raise/throttled/")
        body = self.assertErrorEnvelope(response, 429)
        self.assertEqual(response["Retry-After"], "30")
        self.assertIn("30", body["message"])

    def test_unhandled_exception_hides_internals_when_debug_is_off(self):
        with self.assertLogs("Backend.utils.drf.exception_handler", "ERROR") as logs:
            response = self.client.get("/raise/runtime/")
        body = self.assertErrorEnvelope(response, 500)
        self.assertEqual(body["message"], "服务器内部错误")
        self.assertEqual(body["data"]["detail"], "服务器内部错误")
        self.assertNotIn("boom-secret", response.content.decode())
        self.assertEqual(len(logs.records), 1)
        self.assertIsNotNone(logs.records[0].exc_info)

    @override_settings(DEBUG=True)
    def test_unhandled_exception_detail_shows_exception_when_debug_is_on(self):
        with self.assertLogs("Backend.utils.drf.exception_handler", "ERROR"):
            response = self.client.get("/raise/runtime/")
        body = self.assertErrorEnvelope(response, 500)
        self.assertEqual(body["data"]["detail"], "RuntimeError: boom-secret")

    def test_database_and_cache_outages_return_503(self):
        for kind, message in (
            ("database", "数据库服务暂不可用,请稍后重试"),
            ("cache", "缓存服务暂不可用,请稍后重试"),
        ):
            with self.subTest(kind=kind), self.assertLogs("Backend.utils.drf.exception_handler"):
                body = self.assertErrorEnvelope(self.client.get(f"/raise/{kind}/"), 503)
                self.assertEqual(body["message"], message)

    def test_unknown_route_returns_json_404(self):
        body = self.assertErrorEnvelope(self.client.get("/no-such-route/"), 404)
        self.assertEqual(body["message"], "接口不存在")
        self.assertEqual(body["data"]["detail"], "GET /no-such-route/ 没有匹配的接口")

    def test_non_drf_view_exception_returns_json_500(self):
        client = Client(raise_request_exception=False)
        with self.assertLogs("django.request", "ERROR"):
            response = client.get("/django-error/")
        self.assertErrorEnvelope(response, 500)
        self.assertNotIn("django-secret", response.content.decode())
