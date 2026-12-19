"""
统一错误响应契约测试。

错误响应带有统一的 error 对象。message 与 error.detail 都是字符串。
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, OperationalError
from django.test import Client, override_settings
from django.urls import include, path
from django_redis.exceptions import ConnectionInterrupted
from rest_framework import serializers
from rest_framework.exceptions import Throttled
from rest_framework.permissions import AllowAny
from rest_framework.test import APITestCase

from Backend.framework.api.envelope import extract_field_errors, flatten_errors
from Backend.framework.api.error_codes import ErrorCode
from Backend.framework.api.views import StandardAPIView
from tests.helpers import assert_http_envelope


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
    "integrity": lambda: IntegrityError("duplicate key"),
    "django_validation": lambda: DjangoValidationError({"email": ["邮箱格式错误"]}),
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
handler404 = "Backend.framework.api.exception_handler.page_not_found"
handler500 = "Backend.framework.api.exception_handler.server_error"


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
        self.assertEqual(
            extract_field_errors(detail),
            {
                "items[1].name": ["该字段是必填项。"],
                "tags[0]": ["请填写合法的整数值。"],
            },
        )


@override_settings(ROOT_URLCONF=__name__)
class ErrorResponseTests(APITestCase):
    def assertErrorEnvelope(self, response, code, *, error_code=None, expect_field_errors=False):
        body = assert_http_envelope(self, response, code)
        self.assertIsInstance(body["message"], str)
        expected_error_keys = {"code", "detail"}
        if expect_field_errors:
            expected_error_keys.add("fieldErrors")
        self.assertEqual(set(body["error"]), expected_error_keys)
        self.assertEqual(body["data"], {})
        self.assertTrue(body["requestId"])
        if error_code is not None:
            expected_code = error_code.value if isinstance(error_code, ErrorCode) else error_code
            self.assertEqual(body["error"]["code"], expected_code)
        return body

    def test_validation_error_message_is_first_error_and_detail_lists_all(self):
        response = self.client.post("/auth/registration/", {}, format="json")
        body = self.assertErrorEnvelope(
            response, 400, error_code=ErrorCode.VALIDATION_ERROR, expect_field_errors=True
        )
        self.assertEqual(body["message"], "username: 该字段是必填项。")
        self.assertEqual(
            body["error"]["detail"],
            "username: 该字段是必填项。; password1: 该字段是必填项。; password2: 该字段是必填项。",
        )
        self.assertEqual(
            body["error"]["fieldErrors"],
            {
                "username": ["该字段是必填项。"],
                "password1": ["该字段是必填项。"],
                "password2": ["该字段是必填项。"],
            },
        )

    def test_nested_validation_error_has_no_raw_drf_structure(self):
        response = self.client.post(
            "/nested/", {"items": [{"name": "ok"}, {}], "tags": ["x"]}, format="json"
        )
        body = self.assertErrorEnvelope(
            response, 400, error_code=ErrorCode.VALIDATION_ERROR, expect_field_errors=True
        )
        self.assertEqual(
            body["error"]["detail"],
            "items[1].name: 该字段是必填项。; tags[0]: 请填写合法的整数值。",
        )
        self.assertEqual(
            body["error"]["fieldErrors"],
            {
                "items[1].name": ["该字段是必填项。"],
                "tags[0]": ["请填写合法的整数值。"],
            },
        )
        self.assertNotIn("ErrorDetail", response.content.decode())

    def test_django_validation_and_integrity_errors_are_mapped(self):
        validation_resp = self.client.get("/raise/django_validation/")
        validation_body = self.assertErrorEnvelope(
            validation_resp, 400, error_code=ErrorCode.VALIDATION_ERROR, expect_field_errors=True
        )
        self.assertEqual(validation_body["error"]["fieldErrors"], {"email": ["邮箱格式错误"]})

        with self.assertLogs("Backend.framework.api.exception_handler", "WARNING"):
            conflict_resp = self.client.get("/raise/integrity/")
        conflict_body = self.assertErrorEnvelope(conflict_resp, 409, error_code=ErrorCode.CONFLICT)
        self.assertNotIn("duplicate key", conflict_resp.content.decode())
        self.assertEqual(conflict_body["message"], "数据冲突，请勿重复提交")

    def test_business_error_detail_defaults_to_message(self):
        response = self.client.post(
            "/auth/login/", {"username": "nobody", "password": "x"}, format="json"
        )
        body = self.assertErrorEnvelope(
            response, 400, error_code=ErrorCode.AUTH_INVALID_CREDENTIALS
        )
        self.assertEqual(body["message"], "用户名或密码错误")
        self.assertEqual(body["error"]["detail"], "用户名或密码错误")

    def test_malformed_json_has_parse_error_code(self):
        response = self.client.post("/auth/login/", data="{", content_type="application/json")
        self.assertErrorEnvelope(response, 400, error_code=ErrorCode.REQUEST_PARSE_ERROR)

    def test_missing_credentials_return_401_envelope(self):
        body = self.assertErrorEnvelope(
            self.client.get("/auth/user/"), 401, error_code=ErrorCode.AUTH_REQUIRED
        )
        self.assertEqual(body["message"], "身份认证信息未提供。")

    def test_throttled_keeps_retry_after_header(self):
        response = self.client.get("/raise/throttled/")
        body = self.assertErrorEnvelope(response, 429, error_code=ErrorCode.RATE_LIMITED)
        self.assertEqual(response["Retry-After"], "30")
        self.assertIn("30", body["message"])

    def test_unhandled_exception_hides_internals_when_debug_is_off(self):
        with self.assertLogs("Backend.framework.api.exception_handler", "ERROR") as logs:
            response = self.client.get("/raise/runtime/")
        body = self.assertErrorEnvelope(response, 500, error_code=ErrorCode.INTERNAL_ERROR)
        self.assertEqual(body["message"], "服务器内部错误")
        self.assertEqual(body["error"]["detail"], "服务器内部错误")
        self.assertNotIn("boom-secret", response.content.decode())
        self.assertEqual(len(logs.records), 1)
        self.assertIsNotNone(logs.records[0].exc_info)

    @override_settings(DEBUG=True)
    def test_unhandled_exception_detail_shows_exception_when_debug_is_on(self):
        with self.assertLogs("Backend.framework.api.exception_handler", "ERROR"):
            response = self.client.get("/raise/runtime/")
        body = self.assertErrorEnvelope(response, 500, error_code=ErrorCode.INTERNAL_ERROR)
        self.assertEqual(body["error"]["detail"], "RuntimeError: boom-secret")

    def test_database_and_cache_outages_return_503(self):
        for kind, expected_code, message in (
            ("database", ErrorCode.DATABASE_UNAVAILABLE, "数据库服务暂不可用,请稍后重试"),
            ("cache", ErrorCode.CACHE_UNAVAILABLE, "缓存服务暂不可用,请稍后重试"),
        ):
            with (
                self.subTest(kind=kind),
                self.assertLogs("Backend.framework.api.exception_handler"),
            ):
                body = self.assertErrorEnvelope(
                    self.client.get(f"/raise/{kind}/"), 503, error_code=expected_code
                )
                self.assertEqual(body["message"], message)

    def test_unknown_route_returns_json_404(self):
        body = self.assertErrorEnvelope(
            self.client.get("/no-such-route/"), 404, error_code=ErrorCode.NOT_FOUND
        )
        self.assertEqual(body["message"], "接口不存在")
        self.assertEqual(body["error"]["detail"], "GET /no-such-route/ 没有匹配的接口")

    def test_non_drf_view_exception_returns_json_500(self):
        client = Client(raise_request_exception=False)
        with self.assertLogs("django.request", "ERROR"):
            response = client.get("/django-error/")
        self.assertErrorEnvelope(response, 500, error_code=ErrorCode.INTERNAL_ERROR)
        self.assertNotIn("django-secret", response.content.decode())
