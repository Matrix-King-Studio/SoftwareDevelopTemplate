"""Backend Django 项目包入口:加载 Celery 应用以确保 @shared_task 绑定到同一实例。"""

from Backend.celery_app import celery_app

__all__ = ("celery_app",)
