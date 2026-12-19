"""
基于 ``Idempotency-Key`` 请求头的写接口幂等保护 Mixin。

安全与正确性保障:
1. **在 DRF ``initial()``(认证、权限、限流)之后执行幂等检查**,确保:
   - 使用真实认证后的 ``request.user.pk`` 隔离缓存命名空间,彻底避免 JWT 场景下全站共享 ``anon``
   - 未认证/无权限/被限流的请求无法探测、触发或污染任何用户的幂等缓存
2. 仅缓存可稳定重放的业务响应(绝不缓存 ``401``/``403``/``429``/``>=500`` 及超大响应或流式响应)
3. 校验 ``QUERY_STRING + 请求体`` SHA-256 指纹,防止同一 Key 被不同参数误复用(返回 409)
4. pending 锁附带唯一 ``owner`` 标识,异常释放时校验所有权防止超时旧请求误删新请求结果
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from uuid import uuid4

from django.core.cache import cache
from rest_framework import status
from rest_framework.response import Response

from Backend.framework.api.envelope import Envelope, build_error_payload
from Backend.framework.api.error_codes import ErrorCode
from Backend.framework.api.views import error_response
from Backend.framework.logging.middleware import _get_client_ip
from Backend.framework.logging.request_id import get_request_id

_KEY_PREFIX = "idempotency:"
_VALID_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_UNCACHEABLE_STATUSES = frozenset({401, 403, 429})


class IdempotencyMixin:
    """为 DRF 写视图提供基于 ``Idempotency-Key`` 的幂等重放保护。"""

    idempotency_header = "HTTP_IDEMPOTENCY_KEY"
    idempotency_methods = ("POST", "PUT", "PATCH")
    idempotency_ttl_seconds = 24 * 60 * 60
    idempotency_lock_seconds = 60
    idempotency_max_cached_bytes = 256 * 1024
    idempotency_required = False

    def _idempotency_cache_key(self, request: Any, raw_key: str) -> str:
        user = getattr(request, "user", None)
        if user and getattr(user, "is_authenticated", False):
            principal = f"u:{user.pk}"
        else:
            # 匿名接口按客户端 IP 隔离命名空间,避免全站匿名请求共享同一 Key 导致跨用户碰撞
            principal = f"anon:{_get_client_ip(request)}"
        scope = hashlib.sha256(
            f"{principal}:{request.method}:{request.path}:{raw_key}".encode()
        ).hexdigest()
        return f"{_KEY_PREFIX}{scope}"

    @staticmethod
    def _request_fingerprint(request: Any) -> str:
        raw_body = getattr(request, "body", b"")
        if not isinstance(raw_body, bytes):
            raw_body = str(raw_body).encode("utf-8")
        query_string = str(request.META.get("QUERY_STRING", "")).encode("utf-8")
        hasher = hashlib.sha256()
        hasher.update(query_string)
        hasher.update(b"\x00")
        hasher.update(raw_body)
        return hasher.hexdigest()

    @staticmethod
    def _release_owned_pending(cache_key: str, owner: str) -> None:
        existing = cache.get(cache_key)
        if isinstance(existing, dict) and existing.get("owner") == owner:
            cache.delete(cache_key)

    def _can_cache_response(self, response: Any) -> bool:
        status_code = getattr(response, "status_code", 500)
        if status_code >= 500 or status_code in _UNCACHEABLE_STATUSES:
            return False
        if not hasattr(response, "data"):
            return False
        try:
            serialized = json.dumps(response.data, ensure_ascii=False, default=str).encode("utf-8")
        except (TypeError, ValueError):
            return False
        return len(serialized) <= self.idempotency_max_cached_bytes

    @staticmethod
    def _replay_response(record: dict[str, Any]) -> Response:
        """沿用缓存的业务结果,并为重放响应生成当前请求的信封。"""
        cached_data = record["data"]
        status_code = record["status"]
        if isinstance(cached_data, dict) and "requestId" in cached_data:
            if status_code >= 400 and "error" not in cached_data and "errorCode" in cached_data:
                legacy_data = dict(cached_data["data"])
                detail = legacy_data.pop("detail", None)
                field_errors = legacy_data.pop("fieldErrors", None)
                cached_data = build_error_payload(
                    status_code,
                    cached_data["message"],
                    legacy_data,
                    detail=detail,
                    error_code=cached_data["errorCode"],
                    field_errors=field_errors,
                )
            else:
                cached_data = Envelope(cached_data, requestId=get_request_id())
        response = Response(cached_data, status=status_code)
        response["X-Idempotent-Replayed"] = "true"
        return response

    def dispatch(self, request: Any, *args: Any, **kwargs: Any) -> Any:
        if request.method not in self.idempotency_methods:
            return super().dispatch(request, *args, **kwargs)  # type: ignore[misc]

        raw_key = request.META.get(self.idempotency_header, "").strip()
        if not raw_key and not self.idempotency_required:
            return super().dispatch(request, *args, **kwargs)  # type: ignore[misc]

        # 遵循 DRF APIView.dispatch 生命周期: 先 initialize_request + initial(认证/权限/限流),
        # 拿到真实认证用户后再做幂等检查与缓存重放。
        self.args = args
        self.kwargs = kwargs
        drf_request = self.initialize_request(request, *args, **kwargs)  # type: ignore[attr-defined]
        self.request = drf_request
        self.headers = self.default_response_headers  # type: ignore[attr-defined]

        cache_key: str | None = None
        owner: str | None = None
        fingerprint = ""
        acquired = False

        try:
            self.initial(drf_request, *args, **kwargs)  # type: ignore[attr-defined]

            if not raw_key:
                response: Any = error_response(
                    "缺少 Idempotency-Key 请求头",
                    status_code=status.HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.IDEMPOTENCY_KEY_REQUIRED,
                )
            elif not _VALID_KEY.fullmatch(raw_key):
                response = error_response(
                    "Idempotency-Key 格式无效(仅允许 1~128 位字母、数字及 ._-)",
                    status_code=status.HTTP_400_BAD_REQUEST,
                    error_code=ErrorCode.IDEMPOTENCY_KEY_INVALID,
                )
            else:
                fingerprint = self._request_fingerprint(request)
                cache_key = self._idempotency_cache_key(drf_request, raw_key)
                owner = uuid4().hex
                pending_record = {"state": "pending", "fingerprint": fingerprint, "owner": owner}

                if not cache.add(cache_key, pending_record, timeout=self.idempotency_lock_seconds):
                    existing = cache.get(cache_key)
                    if isinstance(existing, dict):
                        if existing.get("fingerprint") != fingerprint:
                            response = error_response(
                                "该 Idempotency-Key 已被其他请求参数使用",
                                status_code=status.HTTP_409_CONFLICT,
                                error_code=ErrorCode.IDEMPOTENCY_KEY_REUSED,
                            )
                        elif existing.get("state") == "done":
                            response = self._replay_response(existing)
                        else:
                            response = error_response(
                                "相同请求正在处理中，请勿重复提交",
                                status_code=status.HTTP_409_CONFLICT,
                                error_code=ErrorCode.IDEMPOTENCY_CONFLICT,
                            )
                    else:
                        response = error_response(
                            "相同请求正在处理中，请勿重复提交",
                            status_code=status.HTTP_409_CONFLICT,
                            error_code=ErrorCode.IDEMPOTENCY_CONFLICT,
                        )
                else:
                    acquired = True
                    method_name = drf_request.method.lower()
                    handler: Any = (
                        getattr(
                            self,
                            method_name,
                            self.http_method_not_allowed,  # type: ignore[attr-defined]
                        )
                        if method_name in self.http_method_names  # type: ignore[attr-defined]
                        else self.http_method_not_allowed  # type: ignore[attr-defined]
                    )
                    response = handler(drf_request, *args, **kwargs)
        except Exception as exc:
            response = self.handle_exception(exc)  # type: ignore[attr-defined]

        if acquired and cache_key and owner:
            if self._can_cache_response(response):
                # 仅当 pending 锁仍归当前 owner 持有时写入完成态,防止锁超时后旧请求覆盖新请求结果
                existing = cache.get(cache_key)
                if isinstance(existing, dict) and existing.get("owner") == owner:
                    cache.set(
                        cache_key,
                        {
                            "state": "done",
                            "fingerprint": fingerprint,
                            "status": response.status_code,
                            "data": response.data,
                        },
                        timeout=self.idempotency_ttl_seconds,
                    )
            else:
                self._release_owned_pending(cache_key, owner)

        self.response = self.finalize_response(  # type: ignore[attr-defined]
            drf_request, response, *args, **kwargs
        )
        return self.response
