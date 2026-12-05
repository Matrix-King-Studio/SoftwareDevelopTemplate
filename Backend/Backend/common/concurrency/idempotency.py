"""
写接口幂等性保护 Mixin(基于 ``Idempotency-Key`` 请求头)。

适用于下单、支付、发券、创建资源等不可重复执行的写接口:
1. 客户端传入 ``Idempotency-Key`` 请求头(1~128 字符的字母/数字/``._-``)
2. 按 ``(用户/匿名 + 方法 + 路径 + key)`` 隔离缓存并计算请求体 SHA-256 指纹
3. 语义保障:
   - 相同 key 仍在处理中 -> 返回 ``409 IDEMPOTENCY_CONFLICT``
   - 相同 key + 相同请求体已完成 -> 直接重放缓存响应并附加 ``X-Idempotent-Replayed: true``
   - 相同 key + 不同请求体 -> 返回 ``409 IDEMPOTENCY_KEY_REUSED``(防误用)
   - 视图处理发生 5xx 异常 -> 自动释放占位锁,允许客户端安全重试

使用示例::

    class CreateOrderView(IdempotencyMixin, StandardAPIView):
        idempotency_required = True  # 可选:是否强制要求传 Idempotency-Key

        def post(self, request):
            ...
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from django.core.cache import cache
from rest_framework import status
from rest_framework.response import Response

from Backend.common.api.envelope import Envelope
from Backend.common.api.error_codes import ErrorCode
from Backend.common.api.views import error_response
from Backend.common.logging.request_id import get_request_id

_VALID_KEY = re.compile(r"[A-Za-z0-9._-]{1,128}")
_KEY_PREFIX = "idempotency:"


class IdempotencyMixin:
    """为 DRF 写视图提供基于 ``Idempotency-Key`` 的幂等重放保护。"""

    idempotency_header = "HTTP_IDEMPOTENCY_KEY"
    idempotency_methods = ("POST", "PUT", "PATCH")
    idempotency_ttl_seconds = 24 * 60 * 60
    idempotency_lock_seconds = 60
    idempotency_required = False

    def _idempotency_cache_key(self, request: Any, raw_key: str) -> str:
        user = getattr(request, "user", None)
        principal = f"u:{user.pk}" if user and getattr(user, "is_authenticated", False) else "anon"
        scope = hashlib.sha256(
            f"{principal}:{request.method}:{request.path}:{raw_key}".encode()
        ).hexdigest()
        return f"{_KEY_PREFIX}{scope}"

    @staticmethod
    def _request_fingerprint(request: Any) -> str:
        raw_body = getattr(request, "body", b"")
        if not isinstance(raw_body, bytes):
            raw_body = str(raw_body).encode("utf-8")
        return hashlib.sha256(raw_body).hexdigest()

    def dispatch(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        if request.method not in self.idempotency_methods:
            return super().dispatch(request, *args, **kwargs)  # type: ignore[misc]

        raw_key = request.META.get(self.idempotency_header, "").strip()
        if not raw_key:
            if self.idempotency_required:
                response = error_response(
                    "缺少 Idempotency-Key 请求头",
                    status_code=status.HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.BAD_REQUEST,
                )
                return self._finalize_early_response(request, response)
            return super().dispatch(request, *args, **kwargs)  # type: ignore[misc]

        if not _VALID_KEY.fullmatch(raw_key):
            response = error_response(
                "Idempotency-Key 格式无效(仅允许 1~128 位字母、数字及 ._-)",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.VALIDATION_ERROR,
            )
            return self._finalize_early_response(request, response)

        # 提前读取请求体指纹(Django 会缓存 request.body,不影响后续 DRF 解析)
        fingerprint = self._request_fingerprint(request)
        cache_key = self._idempotency_cache_key(request, raw_key)
        pending_record = {"state": "pending", "fingerprint": fingerprint}

        if not cache.add(cache_key, pending_record, timeout=self.idempotency_lock_seconds):
            existing = cache.get(cache_key)
            if isinstance(existing, dict):
                if existing.get("fingerprint") != fingerprint:
                    response = error_response(
                        "该 Idempotency-Key 已被其他请求参数使用",
                        status_code=status.HTTP_409_CONFLICT,
                        error_code=ErrorCode.IDEMPOTENCY_KEY_REUSED,
                    )
                    return self._finalize_early_response(request, response)
                if existing.get("state") == "done":
                    cached_data = existing["data"]
                    if isinstance(cached_data, dict) and "requestId" in cached_data:
                        cached_data = Envelope(cached_data)
                        cached_data["requestId"] = get_request_id()
                    replay = Response(cached_data, status=existing["status"])
                    replay["X-Idempotent-Replayed"] = "true"
                    return self._finalize_early_response(request, replay)
            response = error_response(
                "相同请求正在处理中，请勿重复提交",
                status_code=status.HTTP_409_CONFLICT,
                error_code=ErrorCode.IDEMPOTENCY_CONFLICT,
            )
            return self._finalize_early_response(request, response)

        try:
            response = super().dispatch(request, *args, **kwargs)  # type: ignore[misc]
        except Exception:
            cache.delete(cache_key)
            raise

        status_code = getattr(response, "status_code", 500)
        if status_code >= 500:
            cache.delete(cache_key)
        else:
            cache.set(
                cache_key,
                {
                    "state": "done",
                    "fingerprint": fingerprint,
                    "status": status_code,
                    "data": getattr(response, "data", {}),
                },
                timeout=self.idempotency_ttl_seconds,
            )
        return response

    def _finalize_early_response(self, request: Any, response: Response) -> Any:
        """使在 super().dispatch 之前短路返回的 DRF Response 经过标准渲染流程。"""
        drf_request = self.initialize_request(request)  # type: ignore[attr-defined]
        self.headers = self.default_response_headers  # type: ignore[attr-defined]
        return self.finalize_response(drf_request, response)  # type: ignore[attr-defined]
