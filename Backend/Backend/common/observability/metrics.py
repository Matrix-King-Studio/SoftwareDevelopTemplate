"""
基于官方 ``prometheus_client`` 的线程安全 + 多进程(mmap) Prometheus 指标采集与暴露视图。

工程与安全要点:
- 使用官方 ``prometheus_client`` 替代自研文件快照聚合:
  - 消除每次请求多次同步写 JSON 文件的磁盘 I/O 放大
  - 多 Worker 场景下通过 ``PROMETHEUS_MULTIPROC_DIR``(由 ``gunicorn_config.py`` 自动配置并挂接
    ``child_exit -> multiprocess.mark_process_dead``)使用 mmap 聚合,杜绝 Worker 回收触发
    Counter Reset 假尖峰
- 低基数与防高基数 OOM: HTTP method 严格限定标准白名单,非法/自定义方法一律归并到 ``OTHER``
- 安全边界: 配置了 ``METRICS_TOKEN`` 时需携带 ``Authorization: Bearer <METRICS_TOKEN>``;
  未配置时仅允许直连环回地址(``127.0.0.1`` / ``::1``)访问
"""

from __future__ import annotations

import hmac
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.http import require_GET
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)

_DURATION_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1", "localhost"})
_ALLOWED_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


class _MetricsHolder:
    """封装单进程 CollectorRegistry 及其指标对象,便于单元测试安全重置。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._init_metrics()

    def _init_metrics(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        self.app_info = Gauge(
            "app_info",
            "Application build/release metadata.",
            labelnames=("version",),
            registry=self.registry,
            multiprocess_mode="liveall",
        )
        self.in_progress = Gauge(
            "http_requests_in_progress",
            "Current number of HTTP requests being processed.",
            registry=self.registry,
            multiprocess_mode="livesum",
        )
        self.requests_total = Counter(
            "http_requests",
            "Total HTTP requests processed by method and status class.",
            labelnames=("method", "status_class"),
            registry=self.registry,
        )
        self.duration_seconds = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency histogram in seconds.",
            buckets=_DURATION_BUCKETS,
            registry=self.registry,
        )

    def reset(self) -> None:
        with self._lock:
            self._init_metrics()


_METRICS = _MetricsHolder()


def _multiproc_dir() -> str | None:
    raw = str(
        os.getenv("PROMETHEUS_MULTIPROC_DIR", "")
        or getattr(settings, "METRICS_MULTIPROC_DIR", "")
        or os.getenv("METRICS_MULTIPROC_DIR", "")
    ).strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_dir():
        return None
    return str(path)


def reset_metrics() -> None:
    """清空当前进程内指标(仅供单元测试使用)。"""
    _METRICS.reset()


@contextmanager
def track_in_progress() -> Iterator[None]:
    """统计并发处理中的请求数。"""
    _METRICS.in_progress.inc()
    try:
        yield
    finally:
        _METRICS.in_progress.dec()


def record_http_request(method: str, status_code: int, duration_seconds: float) -> None:
    """记录一次 HTTP 请求的计数与耗时分布。"""
    upper = str(method or "").upper()
    normalized_method = upper if upper in _ALLOWED_HTTP_METHODS else "OTHER"
    status_class = f"{int(status_code) // 100}xx"
    safe_duration = max(0.0, float(duration_seconds))
    _METRICS.requests_total.labels(method=normalized_method, status_class=status_class).inc()
    _METRICS.duration_seconds.observe(safe_duration)


def render_prometheus_metrics() -> str:
    """生成标准 Prometheus 文本格式指标输出;多 Worker 模式下自动通过 mmap 聚合。"""
    app_version = str(getattr(settings, "APP_VERSION", "dev") or "dev")
    _METRICS.app_info.labels(version=app_version).set(1)

    mp_dir = _multiproc_dir()
    if mp_dir is not None:
        mp_registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(mp_registry, path=mp_dir)
        return generate_latest(mp_registry).decode("utf-8")

    return generate_latest(_METRICS.registry).decode("utf-8")


def _is_metrics_authorized(request) -> bool:
    configured_token = str(getattr(settings, "METRICS_TOKEN", "") or "").strip()
    if configured_token:
        header = str(request.META.get("HTTP_AUTHORIZATION", "")).strip()
        prefix = "Bearer "
        if not header.startswith(prefix):
            return False
        provided = header[len(prefix) :].strip()
        return hmac.compare_digest(provided, configured_token)

    # 未配置令牌时仅允许直连环回地址采集(若经过外层代理带 X-Forwarded-For 则拒绝)
    if request.META.get("HTTP_X_FORWARDED_FOR"):
        return False
    remote_addr = str(request.META.get("REMOTE_ADDR", "")).strip()
    return remote_addr in _LOOPBACK_ADDRS


@require_GET
def metrics_view(request):
    """暴露 Prometheus 格式指标,默认仅允许本机环回或携带 METRICS_TOKEN 访问。"""
    if not _is_metrics_authorized(request):
        return HttpResponse("Forbidden", status=403, content_type="text/plain; charset=utf-8")
    response = HttpResponse(render_prometheus_metrics(), content_type=CONTENT_TYPE_LATEST)
    response["Cache-Control"] = "no-store"
    return response
