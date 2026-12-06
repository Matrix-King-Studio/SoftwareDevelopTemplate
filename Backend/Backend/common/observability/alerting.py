"""
轻量级 5xx 异常告警推送(支持钉钉群机器人与飞书群机器人 Webhook)。

工程特性:
- 零第三方依赖(基于标准库 ``urllib.request`` + HMAC-SHA256 加签)
- 防告警风暴: 优先基于 Django Cache(Redis) 按路由模板去重静默(默认 60 秒);
  **当 Redis 宕机时自动降级为有界进程内冷却表**,绝不引发二次崩溃击穿 503 降级
- 有界后台线程池(``ThreadPoolExecutor``)异步发送,避免无界线程派生与阻塞主请求
- 发送前自动脱敏异常消息中的凭据/令牌/连接串,并校验钉钉/飞书返回体业务 ``errcode``
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)
_ALERT_DEDUP_PREFIX = "alert:dedup:"
_ALERT_EXECUTOR_LOCK = threading.Lock()
_ALERT_EXECUTOR: ThreadPoolExecutor | None = None
_LOCAL_COOLDOWN_LOCK = threading.Lock()
_LOCAL_COOLDOWN: dict[str, float] = {}
_LOCAL_COOLDOWN_MAX_ENTRIES = 1000


def _get_alert_executor() -> ThreadPoolExecutor:
    """惰性初始化有界告警线程池,避免在模块导入期创建线程导致 fork 后状态损坏。"""
    global _ALERT_EXECUTOR
    if _ALERT_EXECUTOR is None:
        with _ALERT_EXECUTOR_LOCK:
            if _ALERT_EXECUTOR is None:
                _ALERT_EXECUTOR = ThreadPoolExecutor(
                    max_workers=2, thread_name_prefix="alert-webhook"
                )
    return _ALERT_EXECUTOR


def _reset_after_fork() -> None:
    global _ALERT_EXECUTOR
    _ALERT_EXECUTOR = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)

_REDACT_PATTERNS = (
    # 连接串密码: scheme://user:password@host 或 redis://:password@host
    (re.compile(r"(://[^:/@\s]*:)[^@\s]+(@)"), r"\1***\2"),
    # Bearer / JWT 令牌
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*"), r"\1***"),
    # 常见敏感键值: password=xxx / token: xxx / secret="xxx"
    (
        re.compile(
            r"(?i)(\b(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)\b\s*[:=]\s*['\"]?)([^\s'\",;}{]+)"
        ),
        r"\1***",
    ),
)


def sanitize_alert_message(message: str, max_length: int = 300) -> str:
    """脱敏异常详情中的潜在密码、令牌与连接串,并截断长度。"""
    cleaned = message.replace("\r", " ").replace("\n", " ")
    for pattern, replacement in _REDACT_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned[:max_length]


def build_dingtalk_url(
    webhook_url: str, secret: str = "", *, timestamp_ms: int | None = None
) -> str:
    """生成钉钉机器人请求地址;配置了加签密钥时自动追加 ``timestamp`` 与 ``sign``。"""
    if not secret:
        return webhook_url
    ts = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    string_to_sign = f"{ts}\n{secret}".encode()
    digest = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sign = base64.b64encode(digest).decode("utf-8")

    parts = urlsplit(webhook_url)
    extra = urlencode({"timestamp": str(ts), "sign": sign})
    query = f"{parts.query}&{extra}" if parts.query else extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def build_dingtalk_payload(title: str, lines: list[str]) -> dict[str, Any]:
    return {
        "msgtype": "markdown",
        "markdown": {
            "title": title,
            "text": f"### {title}\n\n" + "\n".join(lines),
        },
    }


def build_feishu_payload(
    title: str, lines: list[str], *, secret: str = "", timestamp_sec: int | None = None
) -> dict[str, Any]:
    """生成飞书机器人消息体;配置了签名校验密钥时自动附加 ``timestamp`` 与 ``sign``。"""
    payload: dict[str, Any] = {
        "msg_type": "text",
        "content": {"text": f"{title}\n" + "\n".join(lines)},
    }
    if secret:
        ts = int(time.time()) if timestamp_sec is None else int(timestamp_sec)
        string_to_sign = f"{ts}\n{secret}".encode()
        digest = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
        payload["timestamp"] = str(ts)
        payload["sign"] = base64.b64encode(digest).decode("utf-8")
    return payload


def _post_json(url: str, payload: dict[str, Any], timeout: int) -> dict[str, Any] | None:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported webhook URL scheme: {parts.scheme!r}")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    # 仅向管理员显式配置的 HTTP(S) Webhook 地址发送告警
    with urlopen(req, timeout=timeout) as resp:  # nosec B310
        raw = resp.read(1024)
    if not raw:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _should_send_local(digest: str, cooldown: int) -> bool:
    """Redis 不可用时的进程内有界冷却表,防止告警风暴与二次异常。"""
    now = time.monotonic()
    with _LOCAL_COOLDOWN_LOCK:
        expires_at = _LOCAL_COOLDOWN.get(digest)
        if expires_at is not None and expires_at > now:
            return False
        if len(_LOCAL_COOLDOWN) >= _LOCAL_COOLDOWN_MAX_ENTRIES:
            expired = [key for key, exp in _LOCAL_COOLDOWN.items() if exp <= now]
            for key in expired:
                _LOCAL_COOLDOWN.pop(key, None)
            if len(_LOCAL_COOLDOWN) >= _LOCAL_COOLDOWN_MAX_ENTRIES:
                _LOCAL_COOLDOWN.pop(next(iter(_LOCAL_COOLDOWN)), None)
        _LOCAL_COOLDOWN[digest] = now + cooldown
        return True


def _should_send(dedup_key: str) -> bool:
    cooldown = max(0, int(getattr(settings, "ALERT_COOLDOWN_SECONDS", 60)))
    if cooldown <= 0 or not dedup_key:
        return True
    digest = hashlib.sha256(dedup_key.encode("utf-8")).hexdigest()[:32]
    try:
        return bool(cache.add(f"{_ALERT_DEDUP_PREFIX}{digest}", "1", timeout=cooldown))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Alert dedup cache unavailable (%s), falling back to local cooldown",
            type(exc).__name__,
        )
        return _should_send_local(digest, cooldown)


def reset_local_alert_cooldown() -> None:
    """清空进程内告警冷却状态(仅供单元测试使用)。"""
    with _LOCAL_COOLDOWN_LOCK:
        _LOCAL_COOLDOWN.clear()


def _dispatch_webhooks(title: str, lines: list[str]) -> int:
    timeout = max(1, int(getattr(settings, "ALERT_WEBHOOK_TIMEOUT_SECONDS", 3)))
    sent = 0

    dingtalk_url = str(getattr(settings, "ALERT_DINGTALK_WEBHOOK", "") or "").strip()
    dingtalk_secret = str(getattr(settings, "ALERT_DINGTALK_SECRET", "") or "").strip()
    if dingtalk_url:
        try:
            signed_url = build_dingtalk_url(dingtalk_url, dingtalk_secret)
            result = _post_json(signed_url, build_dingtalk_payload(title, lines), timeout)
            if isinstance(result, dict) and result.get("errcode", 0) not in (0, None):
                logger.warning(
                    "DingTalk webhook rejected message: errcode=%s", result.get("errcode")
                )
            else:
                sent += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("DingTalk alert delivery failed: %s", type(exc).__name__)

    feishu_url = str(getattr(settings, "ALERT_FEISHU_WEBHOOK", "") or "").strip()
    feishu_secret = str(getattr(settings, "ALERT_FEISHU_SECRET", "") or "").strip()
    if feishu_url:
        try:
            payload = build_feishu_payload(title, lines, secret=feishu_secret)
            result = _post_json(feishu_url, payload, timeout)
            code = (
                result.get("code", result.get("StatusCode", 0)) if isinstance(result, dict) else 0
            )
            if code not in (0, None):
                logger.warning("Feishu webhook rejected message: code=%s", code)
            else:
                sent += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("Feishu alert delivery failed: %s", type(exc).__name__)

    return sent


def send_error_alert(
    *,
    title: str,
    context_summary: str,
    error_type: str,
    error_message: str,
    request_id: str,
    status_code: int,
    dedup_scope: str | None = None,
    sync: bool = False,
) -> bool:
    """触发一次带防风暴去重的 5xx 告警推送。

    未配置钉钉/飞书 Webhook 或命中静默窗口时返回 False。
    """
    dingtalk_url = str(getattr(settings, "ALERT_DINGTALK_WEBHOOK", "") or "").strip()
    feishu_url = str(getattr(settings, "ALERT_FEISHU_WEBHOOK", "") or "").strip()
    if not dingtalk_url and not feishu_url:
        return False

    dedup_key = f"{status_code}:{error_type}:{dedup_scope or context_summary}"
    if not _should_send(dedup_key):
        return False

    env_name = getattr(settings, "ALERT_ENV_NAME", "dev")
    version = getattr(settings, "APP_VERSION", "dev")
    safe_message = sanitize_alert_message(error_message)
    lines = [
        f"- 环境: `{env_name}` | 版本: `{version}`",
        f"- 状态码: `{status_code}` | 请求: `{context_summary}`",
        f"- 异常: `{error_type}`: {safe_message}",
        f"- Request ID: `{request_id or '-'}`",
    ]
    full_title = f"[{env_name.upper()}] {title}"

    if sync:
        return _dispatch_webhooks(full_title, lines) > 0

    try:
        _get_alert_executor().submit(_dispatch_webhooks, full_title, lines)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to submit alert task: %s", type(exc).__name__)
        return False
    return True
