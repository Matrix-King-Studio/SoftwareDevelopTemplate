"""
公共模型基类。

提供两层抽象:
- ``BaseModel``: 统一审计时间/操作人与逻辑删除标记、``soft_delete()``/``restore()`` 方法,
  适用于需要保留全部记录视图的模型(如 ``account.User`` 需识别已停用账号与唯一约束)。
- ``SoftDeleteModel``: 继承 ``BaseModel``,默认 ``objects`` 自动过滤 ``is_delete=False`` 防止
  业务查询漏写条件导致已删除数据泄露,同时提供 ``all_objects`` 供后台/审计查询全量记录。
"""

from __future__ import annotations

from typing import Any

from django.db import models
from django.utils import timezone


class SoftDeleteQuerySet(models.QuerySet[Any]):
    """支持链式软删除/恢复的查询集。"""

    def active(self) -> SoftDeleteQuerySet:
        return self.filter(is_delete=False)

    def deleted(self) -> SoftDeleteQuerySet:
        return self.filter(is_delete=True)

    def soft_delete(self, *, operator_id: int | None = None) -> int:
        now_dt = timezone.now()
        updates: dict[str, object] = {
            "is_delete": True,
            "deleted_time": now_dt,
            "updated_time": now_dt,
        }
        if operator_id is not None:
            updates["updated_by"] = operator_id
        return self.update(**updates)

    def delete(self) -> tuple[int, dict[str, int]]:
        """覆写批量删除为逻辑删除,避免误调 QuerySet.delete() 绕过软删除与审计。"""
        count = self.soft_delete()
        return count, {self.model._meta.label: count}

    def hard_delete(self) -> tuple[int, dict[str, int]]:
        """显式执行物理删除(仅供数据清理任务或测试使用)。"""
        return super().delete()

    def restore(self, *, operator_id: int | None = None) -> int:
        updates: dict[str, object] = {
            "is_delete": False,
            "deleted_time": None,
            "updated_time": timezone.now(),
        }
        if operator_id is not None:
            updates["updated_by"] = operator_id
        return self.update(**updates)


class SoftDeleteManager(models.Manager[Any]):
    """默认只返回未逻辑删除记录的管理器,防止业务查询泄露已删数据。"""

    def get_queryset(self) -> SoftDeleteQuerySet:
        return SoftDeleteQuerySet(self.model, using=self._db).filter(is_delete=False)

    def soft_delete(self, *, operator_id: int | None = None) -> int:
        return self.get_queryset().soft_delete(operator_id=operator_id)


class AllObjectsManager(models.Manager[Any]):
    """包含已逻辑删除记录的全量管理器(提供 soft_delete/restore/hard_delete)。"""

    def get_queryset(self) -> SoftDeleteQuerySet:
        return SoftDeleteQuerySet(self.model, using=self._db)


class BaseModel(models.Model):
    """基础审计模型。"""

    created_time = models.DateTimeField(verbose_name="创建时间", auto_now_add=True)
    updated_time = models.DateTimeField(verbose_name="更新时间", auto_now=True)
    deleted_time = models.DateTimeField(verbose_name="删除时间", null=True, blank=True)
    created_by = models.PositiveBigIntegerField(verbose_name="创建人ID", null=True, blank=True)
    updated_by = models.PositiveBigIntegerField(verbose_name="更新人ID", null=True, blank=True)
    is_delete = models.BooleanField(verbose_name="是否删除", default=False, db_index=True)

    class Meta:
        abstract = True

    def soft_delete(self, *, operator_id: int | None = None) -> None:
        """执行逻辑删除并记录删除时间与操作人。"""
        now_dt = timezone.now()
        self.is_delete = True
        self.deleted_time = now_dt
        update_fields = ["is_delete", "deleted_time", "updated_time"]
        if operator_id is not None:
            self.updated_by = operator_id
            update_fields.append("updated_by")
        self.save(update_fields=update_fields)

    def restore(self, *, operator_id: int | None = None) -> None:
        """恢复已逻辑删除的记录。"""
        self.is_delete = False
        self.deleted_time = None
        update_fields = ["is_delete", "deleted_time", "updated_time"]
        if operator_id is not None:
            self.updated_by = operator_id
            update_fields.append("updated_by")
        self.save(update_fields=update_fields)


class SoftDeleteModel(BaseModel):
    """普通业务表推荐继承基类:默认 objects 自动过滤已逻辑删除记录,delete() 执行软删除。"""

    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    class Meta:
        abstract = True
        # 外键反向/正向关联查询使用全量管理器,避免历史记录引用已软删父表时抛 DoesNotExist
        base_manager_name = "all_objects"

    def delete(self, using: Any = None, keep_parents: bool = False) -> tuple[int, dict[str, int]]:
        """覆写实例删除为逻辑删除,防止 DRF DestroyModelMixin / Admin 误物理删库。"""
        self.soft_delete()
        return 1, {self._meta.label: 1}

    def hard_delete(
        self, using: Any = None, keep_parents: bool = False
    ) -> tuple[int, dict[str, int]]:
        """显式执行物理删除。"""
        return super().delete(using=using, keep_parents=keep_parents)
