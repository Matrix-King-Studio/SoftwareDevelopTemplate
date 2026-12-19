"""
账号级登录 / 密码重置防爆破守卫。

IP 限流只能拦截单一来源爆破,无法防御分布式代理 IP 撞库。
本模块基于 Django Cache(生产为 Redis)按 ``scope + 规范化用户名`` 记录连续失败次数:
- 达到 ``AUTH_LOGIN_MAX_FAILURES``(默认 5 次)后锁定 ``AUTH_LOGIN_LOCKOUT_SECONDS``(默认 15 分钟)
- 每次失败均刷新滑动窗口 TTL,避免固定窗口边界被连续突发双倍尝试绕过
- 成功认证后立即清空失败计数
- Redis 瞬时抖动时记录告警并安全降级(不导致整站登录 503 崩溃)
"""

from __future__ import annotations

import hashlib
import logging
import unicodedata

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

_FAILURE_KEY_PREFIX = "auth:guard:failures:"
_LOCK_KEY_PREFIX = "auth:guard:locked:"


def _max_failures() -> int:
    return max(0, int(getattr(settings, "AUTH_LOGIN_MAX_FAILURES", 5)))


def _lockout_seconds() -> int:
    return max(1, int(getattr(settings, "AUTH_LOGIN_LOCKOUT_SECONDS", 900)))


def _subject_hash(username: str, scope: str = "login") -> str:
    """对 scope + NFKC/大小写归一化用户名做摘要作为缓存键。

    生产/测试 MySQL 默认排序规则(utf8mb4_0900_ai_ci)对用户名大小写不敏感,
    归一化可防止攻击者通过大小写排列组合绕过账号级防爆破锁定。
    """
    normalized = unicodedata.normalize("NFKC", username.strip()).casefold()
    raw = f"{scope}:{normalized}".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def is_account_locked(username: str, *, scope: str = "login") -> bool:
    """判断指定用户名在对应作用域下当前是否处于防爆破锁定状态。"""
    if _max_failures() <= 0 or not username:
        return False
    try:
        return bool(cache.get(f"{_LOCK_KEY_PREFIX}{_subject_hash(username, scope)}"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Account lock check degraded due to cache error: %s", type(exc).__name__)
        return False


def record_login_failure(username: str, *, scope: str = "login") -> bool:
    """记录一次失败尝试并刷新滑动窗口 TTL,返回此次失败是否触发锁定。"""
    limit = _max_failures()
    if limit <= 0 or not username:
        return False

    digest = _subject_hash(username, scope)
    failure_key = f"{_FAILURE_KEY_PREFIX}{digest}"
    lock_key = f"{_LOCK_KEY_PREFIX}{digest}"
    window = _lockout_seconds()

    try:
        if cache.add(failure_key, 1, timeout=window):
            attempts = 1
        else:
            try:
                attempts = int(cache.incr(failure_key))
            except ValueError:
                cache.set(failure_key, 1, timeout=window)
                attempts = 1
            else:
                # 刷新滑动窗口过期时间,防止在固定窗口边界连续双倍试探
                touch = getattr(cache, "touch", None)
                if callable(touch):
                    touch(failure_key, timeout=window)

        if attempts >= limit:
            cache.set(lock_key, "1", timeout=window)
            return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Account failure record degraded due to cache error: %s", type(exc).__name__)
    return False


def clear_login_failures(username: str, *, scope: str = "login") -> None:
    """认证成功或管理员解锁后清空失败计数与锁定状态。"""
    if not username:
        return
    digest = _subject_hash(username, scope)
    try:
        cache.delete(f"{_FAILURE_KEY_PREFIX}{digest}")
        cache.delete(f"{_LOCK_KEY_PREFIX}{digest}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Account failure cleanup degraded due to cache error: %s", type(exc).__name__
        )
