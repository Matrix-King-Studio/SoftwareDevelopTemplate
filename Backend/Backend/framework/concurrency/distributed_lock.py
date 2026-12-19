"""
基于 Redis 原子操作与唯一持有者令牌的分布式锁。

设计要点:
- 每次加锁生成随机 ``token``,释放与续期均校验归属,防止任务超时后误删其他实例持有的锁
- 在 ``django-redis`` 后端下,加锁/续期/释放全部通过原生 Redis 客户端读写纯字符串 ``token``,
  彻底规避 ``PickleSerializer`` 等序列化器导致 Lua ``ARGV[1]`` 字节比对永远失败的死锁隐患
- 在本地内存缓存(单元测试 ``LocMemCache``)下自动回退并通过进程内互斥锁保证原子释放
- 等待自旋加入随机抖动(Jitter),避免高并发释放锁瞬间引发惊群效应
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from django.core.cache import cache

_LOCK_PREFIX = "lock:"
_LOCAL_FALLBACK_GUARD = threading.Lock()
_LUA_RELEASE = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""
_LUA_EXTEND = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("pexpire", KEYS[1], ARGV[2])
else
    return 0
end
"""


class LockAcquireError(RuntimeError):
    """在指定等待时间内未能获取分布式锁。"""


def _get_raw_redis():
    client = getattr(cache, "client", None)
    get_client = getattr(client, "get_client", None)
    if callable(get_client):
        try:
            return get_client(write=True)
        except Exception:
            return None
    return None


def _acquire_lock(lock_key: str, token: str, timeout: int) -> bool:
    raw_redis = _get_raw_redis()
    if raw_redis is not None:
        full_key = cache.make_key(lock_key)
        return bool(raw_redis.set(full_key, token, nx=True, px=int(timeout * 1000)))

    with _LOCAL_FALLBACK_GUARD:
        return bool(cache.add(lock_key, token, timeout=timeout))


def extend_distributed_lock(name: str, token: str, timeout: int) -> bool:
    """为当前仍归 ``token`` 持有的分布式锁续期(长任务场景可周期调用)。"""
    if not name or not name.strip() or not token or timeout <= 0:
        return False
    lock_key = f"{_LOCK_PREFIX}{name.strip()}"
    raw_redis = _get_raw_redis()
    if raw_redis is not None:
        full_key = cache.make_key(lock_key)
        return bool(raw_redis.eval(_LUA_EXTEND, 1, full_key, token, int(timeout * 1000)))

    with _LOCAL_FALLBACK_GUARD:
        if cache.get(lock_key) == token:
            cache.set(lock_key, token, timeout=timeout)
            return True
        return False


def _release_lock(lock_key: str, token: str) -> None:
    """仅当锁仍归当前 token 持有时原子释放锁。"""
    raw_redis = _get_raw_redis()
    if raw_redis is not None:
        full_key = cache.make_key(lock_key)
        raw_redis.eval(_LUA_RELEASE, 1, full_key, token)
        return

    with _LOCAL_FALLBACK_GUARD:
        if cache.get(lock_key) == token:
            cache.delete(lock_key)


@contextmanager
def distributed_lock(
    name: str,
    *,
    timeout: int = 10,
    blocking_timeout: float = 0.0,
    retry_interval: float = 0.05,
) -> Iterator[str]:
    """获取指定名称的分布式锁,退出上下文时自动安全释放。"""
    if not name or not name.strip():
        raise ValueError("锁名称不能为空")
    if timeout <= 0:
        raise ValueError("锁超时时间必须大于 0")

    lock_key = f"{_LOCK_PREFIX}{name.strip()}"
    token = uuid4().hex
    deadline = time.monotonic() + max(0.0, blocking_timeout)

    acquired = _acquire_lock(lock_key, token, timeout)
    while not acquired and time.monotonic() < deadline:
        remaining = max(0.0, deadline - time.monotonic())
        jittered = retry_interval * random.uniform(0.5, 1.0)  # nosec B311 - 非加密退避抖动
        time.sleep(min(jittered, remaining))
        acquired = _acquire_lock(lock_key, token, timeout)

    if not acquired:
        raise LockAcquireError(f"无法获取分布式锁: {name}")

    try:
        yield token
    finally:
        _release_lock(lock_key, token)
