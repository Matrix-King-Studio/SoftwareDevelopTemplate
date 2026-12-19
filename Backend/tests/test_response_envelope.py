"""
统一结构兜底测试。

DRF 通用视图、直接返回 ``Response(data)`` 的视图、手动构造的错误响应也必须输出
``{"code", "message", "data", "requestId"}``;同时覆盖 ``error_response`` 的参数兼容
与 ``StandardAPIView.get_object_or_404``。
"""

from django.test import SimpleTestCase, override_settings
from django.urls import path
from rest_framework import generics
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.test import APITestCase
from rest_framework.views import APIView

from account.models import User
from account.serializers import UserInfoSerializer
from Backend.framework.api.views import StandardAPIView, error_response
from tests.helpers import assert_http_envelope


class _UserListView(generics.ListAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    queryset = User.objects.order_by("id")
    serializer_class = UserInfoSerializer


class _UserRetrieveView(generics.RetrieveAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    queryset = User.objects.all()
    serializer_class = UserInfoSerializer


class _RawResponseView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"x": 1})

    def post(self, request):
        return Response({"detail": "库存不足"}, status=400)

    def delete(self, request):
        return Response(status=204)


class _UserLookupView(StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, pk):
        user = self.get_object_or_404(User, pk, label="用户")
        return self.success({"id": user.pk})


urlpatterns = [
    path("users/", _UserListView.as_view()),
    path("users/<int:pk>/", _UserRetrieveView.as_view()),
    path("raw/", _RawResponseView.as_view()),
    path("lookup/<str:pk>/", _UserLookupView.as_view()),
]


@override_settings(ROOT_URLCONF=__name__)
class EnvelopeRendererTests(APITestCase):
    def setUp(self):
        self.alice = User.objects.create_user(username="alice")
        self.bob = User.objects.create_user(username="bob")

    def assertEnvelope(self, response, code, message, data, *, error=None):
        body = assert_http_envelope(self, response, code)
        self.assertEqual((body["message"], body["data"], body.get("error")), (message, data, error))

    def test_generic_list_view_uses_standard_pagination(self):
        response = self.client.get("/users/", {"page_size": 1})
        expected = {
            "count": 2,
            "page": 1,
            "page_size": 1,
            "results": [dict(UserInfoSerializer(self.alice).data)],
        }
        self.assertEnvelope(response, 200, "success", expected)

    def test_generic_detail_view_is_wrapped(self):
        response = self.client.get(f"/users/{self.bob.pk}/")
        self.assertEnvelope(response, 200, "success", dict(UserInfoSerializer(self.bob).data))

    def test_generic_detail_not_found_uses_error_envelope(self):
        response = self.client.get("/users/999999/")
        self.assertEnvelope(
            response, 404, "未找到。", {}, error={"code": "NOT_FOUND", "detail": "未找到。"}
        )

    def test_plain_response_is_wrapped(self):
        self.assertEnvelope(self.client.get("/raw/"), 200, "success", {"x": 1})

    def test_manual_error_response_is_wrapped_as_error(self):
        response = self.client.post("/raw/")
        self.assertEnvelope(
            response, 400, "库存不足", {}, error={"code": "BAD_REQUEST", "detail": "库存不足"}
        )

    def test_no_content_response_keeps_empty_body(self):
        response = self.client.delete("/raw/")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")

    def test_get_object_or_404(self):
        self.assertEnvelope(
            self.client.get(f"/lookup/{self.alice.pk}/"), 200, "success", {"id": self.alice.pk}
        )
        for missing in ("999999", "abc"):
            with self.subTest(pk=missing):
                response = self.client.get(f"/lookup/{missing}/")
                self.assertEnvelope(
                    response,
                    404,
                    "用户不存在",
                    {},
                    error={"code": "NOT_FOUND", "detail": "用户不存在"},
                )


class ErrorResponseSignatureTests(SimpleTestCase):
    def test_third_positional_argument_is_still_data(self):
        response = error_response("导入失败", 400, {"row": 3})
        self.assertEqual(response.data["data"], {"row": 3})
        self.assertEqual(response.data["error"], {"code": "BAD_REQUEST", "detail": "导入失败"})

    def test_detail_can_be_passed_by_position_or_keyword(self):
        positional = error_response("导入失败", 400, None, "第 3 行手机号格式错误")
        keyword = error_response("导入失败", detail="第 3 行手机号格式错误")
        for response in (positional, keyword):
            self.assertEqual(response.data["error"]["detail"], "第 3 行手机号格式错误")

    def test_unregistered_error_code_uses_status_default(self):
        response = error_response("导入失败", status_code=409, error_code="UNREGISTERED")
        self.assertEqual(response.data["error"]["code"], "CONFLICT")
