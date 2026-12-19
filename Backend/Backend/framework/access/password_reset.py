"""
密码重置一次性令牌服务。

安全要点:
1. ``create_password_reset_token(user_id, token_version=...)`` 生成 32 字节高熵随机令牌,
   仅将 SHA-256 摘要与 ``user_id`` / ``token_version`` 存入缓存(TTL 默认 15 分钟)
2. 维护单用户活跃令牌索引:重复申请时立即作废旧令牌,同时只允许存在 1 个未消费重置码
3. ``consume_password_reset_token(user_id, raw_token, token_version=...)`` 在 Redis 下使用
   Lua 原子 **先验归属(``user_id`` + ``token_version``)再 DEL**,在内存缓存下使用进程锁保护:
   - 彻底消除并发重放双花(TOCTOU)
   - 用户输错用户名时不会误销毁合法令牌
   - 校验 ``token_version`` 确保用户主动改密或已重置密码后历史重置令牌自动失效
"""

from __future__ import annotations

import hashlib
import secrets
import threading

from django.conf import settings
from django.core.cache import cache

_RESET_KEY_PREFIX = "auth:pwd_reset:"
_ACTIVE_KEY_PREFIX = "auth:pwd_reset:active:"
_LOCAL_LOCK = threading.Lock()
_LUA_CONSUME_IF_MATCH = """
local val = redis.call("get", KEYS[1])
if not val then
    return 0
end
if val == ARGV[1] or val == ARGV[2] then
    redis.call("del", KEYS[1])
    return 1
end
return 0
"""


def _ttl_seconds() -> int:
    return max(60, int(getattr(settings, "PASSWORD_RESET_TOKEN_TTL_SECONDS", 900)))


def _token_digest(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _cache_key(digest: str) -> str:
    return f"{_RESET_KEY_PREFIX}{digest}"


def _active_key(user_id: int) -> str:
    return f"{_ACTIVE_KEY_PREFIX}{int(user_id)}"


def _encode_owner(user_id: int, token_version: int | None) -> str:
    ver = "*" if token_version is None else str(int(token_version))
    return f"{int(user_id)}:{ver}"


def _get_raw_redis():
    client = getattr(cache, "client", None)
    get_client = getattr(client, "get_client", None)
    if callable(get_client):
        try:
            return get_client(write=True)
        except Exception:
            return None
    return None


def invalidate_password_reset_tokens(user_id: int) -> None:
    """作废指定用户当前尚未消费的活跃重置令牌。"""
    active_key = _active_key(user_id)
    previous_digest = cache.get(active_key)
    cache.delete(active_key)
    if isinstance(previous_digest, str) and previous_digest:
        token_key = _cache_key(previous_digest)
        raw_redis = _get_raw_redis()
        if raw_redis is not None:
            raw_redis.delete(cache.make_key(token_key))
        else:
            cache.delete(token_key)


def create_password_reset_token(user_id: int, *, token_version: int | None = None) -> str:
    """为指定用户签发一次性密码重置令牌并作废该用户此前未使用的重置令牌。"""
    invalidate_password_reset_tokens(user_id)

    raw_token = secrets.token_urlsafe(32)
    digest = _token_digest(raw_token)
    ttl = _ttl_seconds()
    payload = _encode_owner(user_id, token_version)

    token_key = _cache_key(digest)
    raw_redis = _get_raw_redis()
    if raw_redis is not None:
        raw_redis.set(cache.make_key(token_key), payload, ex=ttl)
    else:
        cache.set(token_key, payload, timeout=ttl)

    cache.set(_active_key(user_id), digest, timeout=ttl)
    return raw_token


def _atomic_consume_if_match(token_key: str, user_id: int, token_version: int | None) -> bool:
    expected_exact = _encode_owner(user_id, token_version)
    expected_wildcard = _encode_owner(user_id, None)

    raw_redis = _get_raw_redis()
    if raw_redis is not None:
        matched = raw_redis.eval(
            _LUA_CONSUME_IF_MATCH, 1, cache.make_key(token_key), expected_exact, expected_wildcard
        )
        return bool(matched)

    with _LOCAL_LOCK:
        cached = cache.get(token_key)
        if not isinstance(cached, str):
            return False
        if cached not in (expected_exact, expected_wildcard) and not (
            token_version is None and cached.startswith(f"{int(user_id)}:")
        ):
            return False
        cache.delete(token_key)
        return True


def consume_password_reset_token(
    user_id: int,
    raw_token: str,
    *,
    token_version: int | None = None,
) -> bool:
    """原子校验归属并一次性消费重置令牌;不匹配时保留原令牌不误删。"""
    if not raw_token or not raw_token.strip():
        return False
    digest = _token_digest(raw_token.strip())
    token_key = _cache_key(digest)
    if not _atomic_consume_if_match(token_key, user_id, token_version):
        return False

    # 清理活跃索引
    if cache.get(_active_key(user_id)) == digest:
        cache.delete(_active_key(user_id))
    return True
