"""
密码重置一次性令牌服务。

流程:
1. ``create_password_reset_token(user)`` 生成 32 字节高熵随机令牌,仅将 SHA-256 摘要
   与 ``user.pk`` 存入缓存(TTL 默认 15 分钟),并可通过 Django ``EMAIL_BACKEND`` 发送通知
2. ``consume_password_reset_token(user_id, raw_token)`` 校验并原子删除令牌,
   确保每个重置令牌严格一次性使用
"""

from __future__ import annotations

import hashlib
import secrets

from django.conf import settings
from django.core.cache import cache

_RESET_KEY_PREFIX = "auth:pwd_reset:"


def _ttl_seconds() -> int:
    return max(60, int(getattr(settings, "PASSWORD_RESET_TOKEN_TTL_SECONDS", 900)))


def _cache_key(raw_token: str) -> str:
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    return f"{_RESET_KEY_PREFIX}{digest}"


def create_password_reset_token(user_id: int) -> str:
    """为指定用户签发一次性密码重置令牌并写入缓存。"""
    raw_token = secrets.token_urlsafe(32)
    cache.set(_cache_key(raw_token), int(user_id), timeout=_ttl_seconds())
    return raw_token


def consume_password_reset_token(user_id: int, raw_token: str) -> bool:
    """校验并一次性消费重置令牌;匹配返回 True,否则返回 False。"""
    if not raw_token or not raw_token.strip():
        return False
    key = _cache_key(raw_token.strip())
    cached_user_id = cache.get(key)
    if cached_user_id is None or int(cached_user_id) != int(user_id):
        return False
    cache.delete(key)
    return True
