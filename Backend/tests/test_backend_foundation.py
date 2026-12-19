"""
后端企业级底座能力单元测试:
- 软删除与审计模型基类(BaseModel / SoftDeleteQuerySet)
- 分布式锁(distributed_lock)
- 接口幂等性保护(IdempotencyMixin)
- 文件上传魔数安全校验(validate_uploaded_file / build_safe_upload_path)
"""

import io
import zipfile
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import path
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.test import APITestCase

from account.models import User
from Backend.framework.access.permissions import HasRolePermission, IsOwnerOrAdmin
from Backend.framework.access.token_service import TokenService
from Backend.framework.api.error_codes import ErrorCode
from Backend.framework.api.views import StandardAPIView
from Backend.framework.concurrency import (
    IdempotencyMixin,
    LockAcquireError,
    distributed_lock,
    extend_distributed_lock,
)
from Backend.framework.storage import (
    build_safe_upload_path,
    detect_magic_type,
    validate_uploaded_file,
)
from tests.helpers import assert_http_envelope


class _IdempotentCreateView(IdempotencyMixin, StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    call_count = 0

    def post(self, request):
        type(self).call_count += 1
        if request.data.get("boom"):
            raise RuntimeError("transient error")
        return self.success({"seq": type(self).call_count, "item": request.data.get("item")})


class _AuthIdempotentCreateView(IdempotencyMixin, StandardAPIView):
    permission_classes = [IsAuthenticated]
    call_count = 0

    def post(self, request):
        type(self).call_count += 1
        return self.success({"seq": type(self).call_count, "owner": request.user.username})


class _OwnerProtectedView(StandardAPIView):
    permission_classes = [IsOwnerOrAdmin]

    def get(self, request, pk):
        target = self.get_object_or_404(User, pk)
        return self.success({"username": target.username})


class _MisconfiguredRoleView(StandardAPIView):
    permission_classes = [HasRolePermission]

    def get(self, request):
        return self.success({"ok": True})


class _RequiredIdempotencyView(IdempotencyMixin, StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    idempotency_required = True

    def post(self, request):
        return self.success({"ok": True})


urlpatterns = [
    path("orders/", _IdempotentCreateView.as_view()),
    path("auth-orders/", _AuthIdempotentCreateView.as_view()),
    path("strict-orders/", _RequiredIdempotencyView.as_view()),
    path("users/<int:pk>/", _OwnerProtectedView.as_view()),
    path("role-misconfigured/", _MisconfiguredRoleView.as_view()),
]


class AuditSoftDeleteTests(APITestCase):
    def test_soft_delete_and_restore_record_audit_metadata(self):
        user = User.objects.create_user(username="audit_target", created_by=1)
        self.assertFalse(user.is_delete)
        self.assertIsNone(user.deleted_time)
        self.assertEqual(user.created_by, 1)

        user.soft_delete(operator_id=99)
        user.refresh_from_db()
        self.assertTrue(user.is_delete)
        self.assertIsNotNone(user.deleted_time)
        self.assertEqual(user.updated_by, 99)

        user.restore(operator_id=100)
        user.refresh_from_db()
        self.assertFalse(user.is_delete)
        self.assertIsNone(user.deleted_time)
        self.assertEqual(user.updated_by, 100)


class DistributedLockTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_lock_prevents_concurrent_entry_and_releases_on_exit(self):
        with distributed_lock("job:export:1", timeout=5) as token:
            self.assertTrue(token)
            with (
                self.assertRaises(LockAcquireError),
                distributed_lock("job:export:1", timeout=5, blocking_timeout=0),
            ):
                pass

        # 退出后锁已释放，可再次获取
        with distributed_lock("job:export:1", timeout=5) as second_token:
            self.assertNotEqual(token, second_token)

    def test_lock_does_not_release_other_holders_lock(self):
        with distributed_lock("job:export:2", timeout=5):
            # 模拟锁超时后已被其他实例重新持有
            cache.set("lock:job:export:2", "other-holder-token", timeout=10)
        self.assertEqual(cache.get("lock:job:export:2"), "other-holder-token")

    def test_lock_raw_redis_path_acquires_extends_and_releases_consistently(self):
        """验证 django-redis 路径下加锁、续期与 Lua 释放均使用一致的原生字符串,不会死锁。"""
        store: dict[str, str] = {}

        class _FakeRawRedis:
            def set(self, key, value, *, nx=False, px=None):
                if nx and key in store:
                    return False
                store[key] = value
                return True

            def eval(self, script, numkeys, key, token, *extra):
                if store.get(key) != token:
                    return 0
                if "del" in script:
                    store.pop(key, None)
                    return 1
                if "pexpire" in script:
                    return 1
                return 0

        import importlib

        fake_redis = _FakeRawRedis()
        lock_mod = importlib.import_module("Backend.framework.concurrency.distributed_lock")
        with patch.object(lock_mod, "_get_raw_redis", return_value=fake_redis):
            with distributed_lock("redis:job:1", timeout=5) as token:
                self.assertEqual(len(store), 1)
                self.assertTrue(extend_distributed_lock("redis:job:1", token, 15))
                self.assertFalse(extend_distributed_lock("redis:job:1", "wrong-token", 15))
            # 退出上下文后锁必须被 Lua 真正删除,不能残留死锁
            self.assertEqual(store, {})


@override_settings(ROOT_URLCONF=__name__)
class IdempotencyMixinTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        _IdempotentCreateView.call_count = 0

    def test_same_key_and_payload_replays_cached_response_without_reexecuting(self):
        first = self.client.post(
            "/orders/",
            {"item": "book"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="order-key-001",
        )
        body1 = assert_http_envelope(self, first, 200)
        self.assertEqual(body1["data"], {"seq": 1, "item": "book"})
        self.assertNotIn("X-Idempotent-Replayed", first)

        second = self.client.post(
            "/orders/",
            {"item": "book"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="order-key-001",
        )
        body2 = assert_http_envelope(self, second, 200)
        self.assertEqual(body2["data"], {"seq": 1, "item": "book"})
        self.assertEqual(second["X-Idempotent-Replayed"], "true")
        self.assertEqual(_IdempotentCreateView.call_count, 1)

    def test_same_key_with_different_payload_returns_409_reused(self):
        self.client.post(
            "/orders/",
            {"item": "book"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="order-key-002",
        )
        reused = self.client.post(
            "/orders/",
            {"item": "pen"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="order-key-002",
        )
        body = assert_http_envelope(self, reused, 409)
        self.assertEqual(body["error"]["code"], ErrorCode.IDEMPOTENCY_KEY_REUSED.value)

    def test_replay_converts_cached_error_to_current_envelope(self):
        request_body = {"item": "book"}
        idempotency_key = "cached-error"
        first = self.client.post(
            "/orders/", request_body, format="json", HTTP_IDEMPOTENCY_KEY=idempotency_key
        )
        cache_key = _IdempotentCreateView()._idempotency_cache_key(
            first.wsgi_request, idempotency_key
        )
        saved = cache.get(cache_key)
        cache.set(
            cache_key,
            {
                **saved,
                "status": 400,
                "data": {
                    "code": 400,
                    "message": "导入失败",
                    "requestId": first["X-Request-Id"],
                    "errorCode": ErrorCode.VALIDATION_ERROR.value,
                    "data": {"row": 3, "detail": "商品格式错误", "fieldErrors": {"item": ["无效"]}},
                },
            },
        )

        replay = self.client.post(
            "/orders/", request_body, format="json", HTTP_IDEMPOTENCY_KEY=idempotency_key
        )
        body = assert_http_envelope(self, replay, 400)
        self.assertEqual(body["data"], {"row": 3})
        self.assertEqual(
            body["error"],
            {
                "code": ErrorCode.VALIDATION_ERROR.value,
                "detail": "商品格式错误",
                "fieldErrors": {"item": ["无效"]},
            },
        )
        self.assertNotEqual(body["requestId"], first["X-Request-Id"])
        self.assertEqual(replay["X-Idempotent-Replayed"], "true")
        self.assertEqual(_IdempotentCreateView.call_count, 1)

    def test_server_error_releases_lock_so_client_can_retry(self):
        with self.assertLogs("Backend.framework.api.exception_handler", "ERROR"):
            failed = self.client.post(
                "/orders/",
                {"item": "book", "boom": True},
                format="json",
                HTTP_IDEMPOTENCY_KEY="order-key-003",
            )
        assert_http_envelope(self, failed, 500)

        retried = self.client.post(
            "/orders/",
            {"item": "book"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="order-key-003",
        )
        assert_http_envelope(self, retried, 200)

    def test_missing_or_invalid_key_is_rejected(self):
        missing = self.client.post("/strict-orders/", {}, format="json")
        missing_body = assert_http_envelope(self, missing, 400)
        self.assertEqual(missing_body["error"]["code"], ErrorCode.IDEMPOTENCY_KEY_REQUIRED.value)

        invalid = self.client.post(
            "/orders/", {}, format="json", HTTP_IDEMPOTENCY_KEY="bad key with spaces"
        )
        invalid_body = assert_http_envelope(self, invalid, 400)
        self.assertEqual(invalid_body["error"]["code"], ErrorCode.IDEMPOTENCY_KEY_INVALID.value)

    def test_authenticated_idempotency_is_isolated_per_user_and_never_caches_401(self):
        """JWT 认证视图按真实 user.pk 隔离幂等键,防止跨用户泄密与未认证 401 缓存投毒。"""
        _AuthIdempotentCreateView.call_count = 0
        user_a = User.objects.create_user(username="idem_a", password="StrongPassword#2026")
        user_b = User.objects.create_user(username="idem_b", password="StrongPassword#2026")
        token_a = TokenService.issue_token_pair(user_a)["access_token"]
        token_b = TokenService.issue_token_pair(user_b)["access_token"]

        # 未登录先发相同 key 返回 401 且绝不会污染后续正常用户
        unauth = self.client.post(
            "/auth-orders/", {"item": "x"}, format="json", HTTP_IDEMPOTENCY_KEY="shared-key"
        )
        assert_http_envelope(self, unauth, 401)

        resp_a = self.client.post(
            "/auth-orders/",
            {"item": "x"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {token_a}",
            HTTP_IDEMPOTENCY_KEY="shared-key",
        )
        body_a = assert_http_envelope(self, resp_a, 200)
        self.assertEqual(body_a["data"]["owner"], "idem_a")

        # 匿名用户再次用相同 key 依然返回 401,绝不重放用户 A 的响应
        unauth_after = self.client.post(
            "/auth-orders/", {"item": "x"}, format="json", HTTP_IDEMPOTENCY_KEY="shared-key"
        )
        assert_http_envelope(self, unauth_after, 401)

        # 用户 B 用相同 key 独立执行,不读取用户 A 缓存
        resp_b = self.client.post(
            "/auth-orders/",
            {"item": "x"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {token_b}",
            HTTP_IDEMPOTENCY_KEY="shared-key",
        )
        body_b = assert_http_envelope(self, resp_b, 200)
        self.assertEqual(body_b["data"]["owner"], "idem_b")
        self.assertEqual(_AuthIdempotentCreateView.call_count, 2)

    def test_standard_api_view_checks_object_permissions_and_role_permission_fails_closed(self):
        user_a = User.objects.create_user(username="owner_a", password="StrongPassword#2026")
        user_b = User.objects.create_user(username="owner_b", password="StrongPassword#2026")
        token_a = TokenService.issue_token_pair(user_a)["access_token"]

        # 访问自身资源放行,越权访问他人资源被 get_object_or_404 自动拦截为 403
        own = self.client.get(f"/users/{user_a.pk}/", HTTP_AUTHORIZATION=f"Bearer {token_a}")
        assert_http_envelope(self, own, 200)
        other = self.client.get(f"/users/{user_b.pk}/", HTTP_AUTHORIZATION=f"Bearer {token_a}")
        other_body = assert_http_envelope(self, other, 403)
        self.assertEqual(other_body["error"]["code"], ErrorCode.PERMISSION_OWNERSHIP_REQUIRED.value)

        # HasRolePermission 漏配 required_roles 时默认 Fail-closed 拒绝
        misconfigured = self.client.get(
            "/role-misconfigured/", HTTP_AUTHORIZATION=f"Bearer {token_a}"
        )
        role_body = assert_http_envelope(self, misconfigured, 403)
        self.assertEqual(role_body["error"]["code"], ErrorCode.PERMISSION_ROLE_REQUIRED.value)


class UploadSecurityTests(SimpleTestCase):
    def test_valid_png_and_webp_pass_magic_validation(self):
        png = SimpleUploadedFile("avatar.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        webp = SimpleUploadedFile("pic.webp", b"RIFF\x12\x00\x00\x00WEBP" + b"\x00" * 16)
        self.assertEqual(validate_uploaded_file(png), "png")
        self.assertEqual(validate_uploaded_file(webp), "webp")
        self.assertEqual(detect_magic_type(b"%PDF-1.7\n"), "pdf")
        # 校验后文件指针应还原到起始位置，方便后续保存读取
        self.assertEqual(png.tell(), 0)

    def test_spoofed_extension_or_disallowed_type_or_oversize_is_rejected(self):
        spoofed = SimpleUploadedFile("evil.png", b"<html><script>alert(1)</script></html>")
        with self.assertRaises(ValidationError) as invalid_content:
            validate_uploaded_file(spoofed)
        self.assertEqual(
            invalid_content.exception.get_codes(), [ErrorCode.FILE_VALIDATION_ERROR.value]
        )

        html = SimpleUploadedFile("page.html", b"<html></html>")
        with self.assertRaises(ValidationError) as invalid_type:
            validate_uploaded_file(html)
        self.assertEqual(
            invalid_type.exception.get_codes(), [ErrorCode.FILE_TYPE_NOT_ALLOWED.value]
        )

        oversize = SimpleUploadedFile("big.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 2048)
        with self.assertRaises(ValidationError) as exceeds_size:
            validate_uploaded_file(oversize, max_size_bytes=128)
        self.assertEqual(exceeds_size.exception.get_codes(), [ErrorCode.FILE_TOO_LARGE.value])

        # Fail-closed: 未注册魔数校验器的扩展名(如 svg)即使加入白名单也会被拒绝
        svg = SimpleUploadedFile("xss.svg", b"<svg onload=alert(1)></svg>")
        with self.assertRaises(ValidationError):
            validate_uploaded_file(svg, allowed_extensions={"svg"})

        # 图片尾部携带脚本多态载荷应被拒绝
        polyglot = SimpleUploadedFile(
            "poly.png", b"\x89PNG\r\n\x1a\n" + b"<script>alert(1)</script>"
        )
        with self.assertRaises(ValidationError):
            validate_uploaded_file(polyglot)

        # ZIP Slip 路径穿越应被拒绝
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../../evil.sh", "echo pwned")
        slip = SimpleUploadedFile("slip.zip", buf.getvalue())
        with self.assertRaises(ValidationError):
            validate_uploaded_file(slip, allowed_extensions={"zip"})

    def test_build_safe_upload_path_prevents_traversal(self):
        path_value = build_safe_upload_path("avatars", "PNG")
        self.assertRegex(path_value, r"^avatars/\d{4}/\d{2}/[0-9a-f]{32}\.png$")
        with self.assertRaises(ValueError):
            build_safe_upload_path("../etc", "png")
