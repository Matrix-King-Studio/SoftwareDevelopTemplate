"""
后端企业级底座能力单元测试:
- 软删除与审计模型基类(BaseModel / SoftDeleteQuerySet)
- 分布式锁(distributed_lock)
- 接口幂等性保护(IdempotencyMixin)
- 文件上传魔数安全校验(validate_uploaded_file / build_safe_upload_path)
"""

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import path
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.test import APITestCase

from account.models import User
from Backend.common.api.error_codes import ErrorCode
from Backend.common.api.views import StandardAPIView
from Backend.common.concurrency import IdempotencyMixin, LockAcquireError, distributed_lock
from Backend.common.storage import build_safe_upload_path, detect_magic_type, validate_uploaded_file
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


class _RequiredIdempotencyView(IdempotencyMixin, StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    idempotency_required = True

    def post(self, request):
        return self.success({"ok": True})


urlpatterns = [
    path("orders/", _IdempotentCreateView.as_view()),
    path("strict-orders/", _RequiredIdempotencyView.as_view()),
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
        self.assertEqual(body["errorCode"], ErrorCode.IDEMPOTENCY_KEY_REUSED.value)

    def test_server_error_releases_lock_so_client_can_retry(self):
        with self.assertLogs("Backend.common.api.exception_handler", "ERROR"):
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
        assert_http_envelope(self, missing, 400)

        invalid = self.client.post(
            "/orders/", {}, format="json", HTTP_IDEMPOTENCY_KEY="bad key with spaces"
        )
        assert_http_envelope(self, invalid, 400)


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
        with self.assertRaises(ValidationError):
            validate_uploaded_file(spoofed)

        html = SimpleUploadedFile("page.html", b"<html></html>")
        with self.assertRaises(ValidationError):
            validate_uploaded_file(html)

        oversize = SimpleUploadedFile("big.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 2048)
        with self.assertRaises(ValidationError):
            validate_uploaded_file(oversize, max_size_bytes=128)

    def test_build_safe_upload_path_prevents_traversal(self):
        path_value = build_safe_upload_path("avatars", "PNG")
        self.assertRegex(path_value, r"^avatars/\d{4}/\d{2}/[0-9a-f]{32}\.png$")
        with self.assertRaises(ValueError):
            build_safe_upload_path("../etc", "png")
