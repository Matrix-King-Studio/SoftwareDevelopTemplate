"""
基于 Django Cache / Redis 的轻量分布式互斥锁。

特点:
- 每次加锁生成唯一 ``token`` 写入缓存,释放时严格比对 ``token`` 一致性,
  避免任务超时锁过期后误删其他实例刚获取的新锁
- 若底层缓存为真实 Redis(django-redis),释放使用 Lua 脚本保证「比对+删除」原子性;
  单元测试(LocMemCache)下自动平滑降级为进程内原子释放
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from django.core.cache import cache

_LOCK_PREFIX = "lock:"
_LUA_RELEASE = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


class LockAcquireError(RuntimeError):
    """在指定等待时间内未能获取分布式锁。"""


def _release_lock(lock_key: str, token: str) -> None:
    """仅当锁仍归当前 token 持有时释放锁。"""
    client = getattr(cache, "client", None)
    get_client = getattr(client, "get_client", None)
    if callable(get_client):
        try:
            raw_redis = get_client(write=True)
            full_key = cache.make_key(lock_key)
            raw_redis.eval(_LUA_RELEASE, 1, full_key, token)
            return
        except Exception:
            # 回退到标准 Django cache 接口
            pass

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
    """获取指定名称的分布式锁,退出上下文时自动安全释放。

    Parameters
    ----------
    name : str
        锁的业务标识(例如 ``"order:pay:10086"``)
    timeout : int
        锁自动过期秒数,防止持有者崩溃导致死锁
    blocking_timeout : float
        等待获取锁的最大秒数;0 表示非阻塞,抢不到立即抛 ``LockAcquireError``
    retry_interval : float
        轮询重试间隔(秒)
    """
    if not name or not name.strip():
        raise ValueError("锁名称不能为空")
    if timeout <= 0:
        raise ValueError("锁超时时间必须大于 0")

    lock_key = f"{_LOCK_PREFIX}{name.strip()}"
    token = uuid4().hex
    deadline = time.monotonic() + max(0.0, blocking_timeout)

    acquired = cache.add(lock_key, token, timeout=timeout)
    while not acquired and time.monotonic() < deadline:
        time.sleep(min(retry_interval, max(0.0, deadline - time.monotonic())))
        acquired = cache.add(lock_key, token, timeout=timeout)

    if not acquired:
        raise LockAcquireError(f"无法获取分布式锁: {name}")

    try:
        yield token
    finally:
        _release_lock(lock_key, token)
