"""
账号级登录失败防爆破守卫。

IP 限流只能拦截单一来源爆破,无法防御分布式代理 IP 撞库。
本模块基于 Django Cache(生产为 Redis)按规范化用户名记录连续失败次数:
- 达到 ``AUTH_LOGIN_MAX_FAILURES``(默认 5 次)后锁定 ``AUTH_LOGIN_LOCKOUT_SECONDS``(默认 15 分钟)
- 登录成功后立即清空失败计数
- 设为 0 可在特殊压测/调试场景关闭锁定
"""

from __future__ import annotations

import hashlib

from django.conf import settings
from django.core.cache import cache

_FAILURE_KEY_PREFIX = "auth:login:failures:"
_LOCK_KEY_PREFIX = "auth:login:locked:"


def _max_failures() -> int:
    return max(0, int(getattr(settings, "AUTH_LOGIN_MAX_FAILURES", 5)))


def _lockout_seconds() -> int:
    return max(1, int(getattr(settings, "AUTH_LOGIN_LOCKOUT_SECONDS", 900)))


def _username_hash(username: str) -> str:
    """对用户名做摘要作为缓存键,避免特殊字符或大小写差异污染 Redis Key。"""
    normalized = username.strip().lower().encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()[:32]


def is_account_locked(username: str) -> bool:
    """判断指定用户名当前是否处于防爆破锁定状态。"""
    if _max_failures() <= 0 or not username:
        return False
    return bool(cache.get(f"{_LOCK_KEY_PREFIX}{_username_hash(username)}"))


def record_login_failure(username: str) -> bool:
    """记录一次登录失败,返回此次失败是否触发了账号锁定。"""
    limit = _max_failures()
    if limit <= 0 or not username:
        return False

    digest = _username_hash(username)
    failure_key = f"{_FAILURE_KEY_PREFIX}{digest}"
    lock_key = f"{_LOCK_KEY_PREFIX}{digest}"
    window = _lockout_seconds()

    if cache.add(failure_key, 1, timeout=window):
        attempts = 1
    else:
        try:
            attempts = int(cache.incr(failure_key))
        except ValueError:
            cache.set(failure_key, 1, timeout=window)
            attempts = 1

    if attempts >= limit:
        cache.set(lock_key, "1", timeout=window)
        return True
    return False


def clear_login_failures(username: str) -> None:
    """登录成功或管理员解锁后清空失败计数与锁定状态。"""
    if not username:
        return
    digest = _username_hash(username)
    cache.delete(f"{_FAILURE_KEY_PREFIX}{digest}")
    cache.delete(f"{_LOCK_KEY_PREFIX}{digest}")
