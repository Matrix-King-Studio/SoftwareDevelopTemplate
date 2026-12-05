"""
Celery 异步任务与定时任务应用入口。

工程特性:
- 统一从 Django settings 读取 ``CELERY_*`` 配置(Broker/Result 默认接入 Redis)
- 透传全链路 ``request_id``:发布任务时从 contextvars 注入任务头,Worker 执行前还原、
  执行后清理,确保 API 请求与异步任务的日志用同一个 ``[rid:...]`` 串联
- 任务默认使用 JSON 序列化、UTC 时区与显式超时上限,杜绝 pickle 反序列化风险
"""

from __future__ import annotations

import logging
import os
from contextvars import Token
from typing import Any

from celery import Celery
from celery.signals import before_task_publish, task_postrun, task_prerun

from Backend.common.logging.request_id import (
    generate_request_id,
    get_request_id,
    normalize_request_id,
    reset_request_id,
    set_request_id,
)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "Backend.settings.dev")

celery_app = Celery("Backend")
celery_app.config_from_object("django.conf:settings", namespace="CELERY")
celery_app.autodiscover_tasks()

logger = logging.getLogger(__name__)
_REQUEST_ID_HEADER = "x_request_id"
_TASK_TOKENS: dict[str, Token[str]] = {}


@before_task_publish.connect
def _inject_request_id_on_publish(headers: dict[str, Any] | None = None, **kwargs: Any) -> None:
    if headers is None:
        return
    if _REQUEST_ID_HEADER not in headers:
        headers[_REQUEST_ID_HEADER] = get_request_id() or generate_request_id()


@task_prerun.connect
def _bind_request_id_on_prerun(task_id: str | None = None, task: Any = None, **kwargs: Any) -> None:
    raw = getattr(getattr(task, "request", None), _REQUEST_ID_HEADER, None)
    if not raw:
        headers = getattr(getattr(task, "request", None), "headers", None)
        if isinstance(headers, dict):
            raw = headers.get(_REQUEST_ID_HEADER)
    if not raw:
        # eager 模式下未经过 broker 发布，直接复用当前请求上下文已有的 request_id
        raw = get_request_id() or None
    request_id = normalize_request_id(raw if isinstance(raw, str) else None)
    token = set_request_id(request_id)
    if task_id:
        _TASK_TOKENS[task_id] = token


@task_postrun.connect
def _reset_request_id_on_postrun(task_id: str | None = None, **kwargs: Any) -> None:
    if task_id and task_id in _TASK_TOKENS:
        reset_request_id(_TASK_TOKENS.pop(task_id))


@celery_app.task(
    bind=True,
    name="Backend.ping",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def ping_task(self: Any, payload: str = "pong") -> dict[str, str]:
    """基础连通性示范任务,用于验证异步 Worker 与 request_id 透传链路。"""
    rid = get_request_id()
    logger.info("Celery ping_task executed payload=%s", payload)
    return {"reply": payload, "requestId": rid}
