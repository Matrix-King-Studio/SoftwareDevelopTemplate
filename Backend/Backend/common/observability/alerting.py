"""
钉钉 / 飞书机器人 Webhook 告警推送模块(零第三方依赖)。

特性:
- 支持同时或单独配置钉钉(``ALERT_DINGTALK_WEBHOOK``)与飞书(``ALERT_FEISHU_WEBHOOK``)
- 支持官方 HMAC-SHA256 签名校验(``ALERT_DINGTALK_SECRET`` / ``ALERT_FEISHU_SECRET``)
- 内置基于缓存的防告警风暴去重窗口(``ALERT_COOLDOWN_SECONDS``,默认 60 秒)
- 默认后台守护线程异步发送,短超时(默认 3 秒),发送异常仅记录日志绝不拖垮主请求
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from typing import Any
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)
_ALERT_DEDUP_PREFIX = "alert:cooldown:"


def build_dingtalk_url(webhook: str, secret: str = "", timestamp_ms: int | None = None) -> str:
    """为钉钉 Webhook 附加可选的 timestamp + HMAC-SHA256 sign 参数。"""
    if not secret:
        return webhook
    ts = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    string_to_sign = f"{ts}\n{secret}".encode()
    digest = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sign = quote_plus(base64.b64encode(digest).decode("utf-8"))
    separator = "&" if "?" in webhook else "?"
    return f"{webhook}{separator}timestamp={ts}&sign={sign}"


def build_dingtalk_payload(title: str, lines: list[str]) -> dict[str, Any]:
    """构建钉钉 Markdown 告警载荷。"""
    body = "\n\n".join([f"### {title}", *lines])
    return {
        "msgtype": "markdown",
        "markdown": {
            "title": title,
            "text": body,
        },
    }


def build_feishu_payload(
    title: str,
    lines: list[str],
    *,
    secret: str = "",
    timestamp_sec: int | None = None,
) -> dict[str, Any]:
    """构建飞书富文本/文本告警载荷,配置 secret 时自动附带官方签名字段。"""
    payload: dict[str, Any] = {
        "msg_type": "text",
        "content": {
            "text": "\n".join([title, *lines]),
        },
    }
    if secret:
        ts = str(int(time.time()) if timestamp_sec is None else int(timestamp_sec))
        key = f"{ts}\n{secret}".encode()
        sign = base64.b64encode(hmac.new(key, b"", digestmod=hashlib.sha256).digest()).decode(
            "utf-8"
        )
        payload["timestamp"] = ts
        payload["sign"] = sign
    return payload


def _post_json(url: str, payload: dict[str, Any], timeout: int) -> None:
    if not url.startswith(("https://", "http://")):
        raise ValueError("Webhook URL 必须以 http:// 或 https:// 开头")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    # 仅向管理员显式配置的 HTTP(S) Webhook 地址发送告警
    with urlopen(req, timeout=timeout) as resp:  # nosec B310
        resp.read(256)


def _should_send(dedup_key: str) -> bool:
    cooldown = max(0, int(getattr(settings, "ALERT_COOLDOWN_SECONDS", 60)))
    if cooldown <= 0 or not dedup_key:
        return True
    digest = hashlib.sha256(dedup_key.encode("utf-8")).hexdigest()[:32]
    return bool(cache.add(f"{_ALERT_DEDUP_PREFIX}{digest}", "1", timeout=cooldown))


def _dispatch_webhooks(title: str, lines: list[str]) -> int:
    timeout = max(1, int(getattr(settings, "ALERT_WEBHOOK_TIMEOUT_SECONDS", 3)))
    sent = 0

    dingtalk_url = str(getattr(settings, "ALERT_DINGTALK_WEBHOOK", "") or "").strip()
    dingtalk_secret = str(getattr(settings, "ALERT_DINGTALK_SECRET", "") or "").strip()
    if dingtalk_url:
        try:
            signed_url = build_dingtalk_url(dingtalk_url, dingtalk_secret)
            _post_json(signed_url, build_dingtalk_payload(title, lines), timeout)
            sent += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("DingTalk alert delivery failed: %s", type(exc).__name__)

    feishu_url = str(getattr(settings, "ALERT_FEISHU_WEBHOOK", "") or "").strip()
    feishu_secret = str(getattr(settings, "ALERT_FEISHU_SECRET", "") or "").strip()
    if feishu_url:
        try:
            payload = build_feishu_payload(title, lines, secret=feishu_secret)
            _post_json(feishu_url, payload, timeout)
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
    sync: bool = False,
) -> bool:
    """触发一次带防风暴去重的 5xx 告警推送。

    未配置钉钉/飞书 Webhook 或命中静默窗口时返回 False。
    """
    dingtalk_url = str(getattr(settings, "ALERT_DINGTALK_WEBHOOK", "") or "").strip()
    feishu_url = str(getattr(settings, "ALERT_FEISHU_WEBHOOK", "") or "").strip()
    if not dingtalk_url and not feishu_url:
        return False

    dedup_key = f"{status_code}:{error_type}:{context_summary}"
    if not _should_send(dedup_key):
        return False

    env_name = getattr(settings, "ALERT_ENV_NAME", "dev")
    version = getattr(settings, "APP_VERSION", "dev")
    lines = [
        f"- 环境: `{env_name}` | 版本: `{version}`",
        f"- 状态码: `{status_code}` | 请求: `{context_summary}`",
        f"- 异常: `{error_type}`: {error_message[:300]}",
        f"- Request ID: `{request_id or '-'}`",
    ]
    full_title = f"[{env_name.upper()}] {title}"

    if sync:
        return _dispatch_webhooks(full_title, lines) > 0

    thread = threading.Thread(
        target=_dispatch_webhooks,
        args=(full_title, lines),
        daemon=True,
    )
    thread.start()
    return True
