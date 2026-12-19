"""并发控制与幂等性工具(分布式锁、Idempotency-Key)。"""

from typing import TYPE_CHECKING

from Backend.framework.concurrency.distributed_lock import (
    LockAcquireError,
    distributed_lock,
    extend_distributed_lock,
)

if TYPE_CHECKING:
    from Backend.framework.concurrency.idempotency import IdempotencyMixin


def __getattr__(name: str):
    # 延迟导入 IdempotencyMixin,避免底层仅使用 distributed_lock 时拉起 DRF 视图层触发循环导入
    if name == "IdempotencyMixin":
        from Backend.framework.concurrency.idempotency import IdempotencyMixin

        return IdempotencyMixin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "LockAcquireError",
    "distributed_lock",
    "extend_distributed_lock",
    "IdempotencyMixin",
]
