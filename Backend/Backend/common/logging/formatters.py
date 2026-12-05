"""
结构化 JSON 日志格式化器(零外部依赖)。

生产环境设置 ``DJANGO_LOG_FORMAT=json`` 后,所有日志以单行 JSON 输出,
可直接被 ELK / Loki / 阿里云 SLS / Datadog 解析检索与配置 5xx 告警。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from django.conf import settings

_STRUCTURED_REQUEST_FIELDS = (
    "http_method",
    "http_path",
    "http_status",
    "duration_ms",
    "user_id",
    "client_ip",
)


class JsonLogFormatter(logging.Formatter):
    """将 LogRecord 序列化为单行 UTF-8 JSON。"""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()
        payload: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "process": record.process,
            "location": f"{record.filename}:{record.lineno}",
            "version": getattr(settings, "APP_VERSION", "dev"),
            "message": record.getMessage(),
        }

        for field in _STRUCTURED_REQUEST_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)

        return json.dumps(payload, ensure_ascii=False, default=str)
