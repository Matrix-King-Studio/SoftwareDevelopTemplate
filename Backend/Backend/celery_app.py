"""
Celery 异步任务与定时任务应用入口。

工程特性:
- 统一从 Django settings 读取 ``CELERY_*`` 配置(Broker/Result 默认接入 Redis 且分库隔离)
- 透传全链路 ``request_id``:发布任务时从 contextvars 注入任务头,Worker 执行前压栈还原、
  执行后出栈清理(支持任务重试与嵌套调用不覆盖、不泄露 Token)
- 任务默认使用 JSON 序列化、UTC 时区与显式超时上限,杜绝 pickle 反序列化风险
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import suppress
from contextvars import Token
from typing import Any

from celery import Celery
from celery.signals import before_task_publish, task_postrun, task_prerun

from Backend.framework.logging.request_id import (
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
_TOKENS_LOCK = threading.Lock()
_TASK_TOKENS: dict[str, list[Token[str]]] = {}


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
        with _TOKENS_LOCK:
            _TASK_TOKENS.setdefault(task_id, []).append(token)


@task_postrun.connect
def _reset_request_id_on_postrun(task_id: str | None = None, **kwargs: Any) -> None:
    if not task_id:
        return
    token: Token[str] | None = None
    with _TOKENS_LOCK:
        stack = _TASK_TOKENS.get(task_id)
        if stack:
            token = stack.pop()
            if not stack:
                _TASK_TOKENS.pop(task_id, None)
    if token is not None:
        with suppress(ValueError):
            reset_request_id(token)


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
