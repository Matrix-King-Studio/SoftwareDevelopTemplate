"""
零外部依赖的线程安全 Prometheus 指标采集与暴露视图。

指标遵循低基数原则(按 HTTP method 与 status_class=2xx/3xx/4xx/5xx 分组,
不把动态 path 参数放入 label,防止 Prometheus 内存膨胀):
- ``http_requests_total{method,status_class}``: 请求总量计数器
- ``http_request_duration_seconds``: 延迟分布直方图(支持计算 P50/P95/P99)
- ``http_requests_in_progress``: 当前并发处理中的请求数
- ``app_info{version}``: 当前发布版本元信息

安全边界:
- 配置了 ``METRICS_TOKEN`` 时,需携带 ``Authorization: Bearer <METRICS_TOKEN>`` 才允许拉取;
- 未配置 ``METRICS_TOKEN`` 时,仅允许环回地址(``127.0.0.1`` / ``::1``)访问,防止向公网暴露指标。
"""

from __future__ import annotations

import hmac
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.http import require_GET

_DURATION_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1", "localhost"})


class _MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._request_counts: Counter[tuple[str, str]] = Counter()
        self._duration_buckets: Counter[float] = Counter()
        self._duration_count = 0
        self._duration_sum = 0.0
        self._in_progress = 0

    def reset(self) -> None:
        with self._lock:
            self._request_counts.clear()
            self._duration_buckets.clear()
            self._duration_count = 0
            self._duration_sum = 0.0
            self._in_progress = 0

    def inc_in_progress(self) -> None:
        with self._lock:
            self._in_progress += 1

    def dec_in_progress(self) -> None:
        with self._lock:
            self._in_progress = max(0, self._in_progress - 1)

    def observe(self, method: str, status_code: int, duration_seconds: float) -> None:
        normalized_method = method.upper()
        status_class = f"{status_code // 100}xx"
        safe_duration = max(0.0, float(duration_seconds))
        with self._lock:
            self._request_counts[(normalized_method, status_class)] += 1
            self._duration_count += 1
            self._duration_sum += safe_duration
            for bound in _DURATION_BUCKETS:
                if safe_duration <= bound:
                    self._duration_buckets[bound] += 1

    def render(self, app_version: str) -> str:
        safe_version = app_version.replace("\\", "\\\\").replace('"', '\\"')
        with self._lock:
            counts = sorted(self._request_counts.items())
            buckets = dict(self._duration_buckets)
            duration_count = self._duration_count
            duration_sum = self._duration_sum
            in_progress = self._in_progress

        lines = [
            "# HELP app_info Application build/release metadata.",
            "# TYPE app_info gauge",
            f'app_info{{version="{safe_version}"}} 1',
            "# HELP http_requests_in_progress Current number of HTTP requests being processed.",
            "# TYPE http_requests_in_progress gauge",
            f"http_requests_in_progress {in_progress}",
            "# HELP http_requests_total Total HTTP requests processed by method and status class.",
            "# TYPE http_requests_total counter",
        ]
        for (method, status_class), value in counts:
            lines.append(
                f'http_requests_total{{method="{method}",status_class="{status_class}"}} {value}'
            )

        lines.extend(
            [
                "# HELP http_request_duration_seconds HTTP request latency histogram in seconds.",
                "# TYPE http_request_duration_seconds histogram",
            ]
        )
        for bound in _DURATION_BUCKETS:
            lines.append(
                f'http_request_duration_seconds_bucket{{le="{bound}"}} {buckets.get(bound, 0)}'
            )
        lines.append(f'http_request_duration_seconds_bucket{{le="+Inf"}} {duration_count}')
        lines.append(f"http_request_duration_seconds_sum {duration_sum:.6f}")
        lines.append(f"http_request_duration_seconds_count {duration_count}")
        return "\n".join(lines) + "\n"


_REGISTRY = _MetricsRegistry()


def reset_metrics() -> None:
    """清空当前进程内指标(仅供单元测试使用)。"""
    _REGISTRY.reset()


@contextmanager
def track_in_progress() -> Iterator[None]:
    """统计并发处理中的请求数。"""
    _REGISTRY.inc_in_progress()
    try:
        yield
    finally:
        _REGISTRY.dec_in_progress()


def record_http_request(method: str, status_code: int, duration_seconds: float) -> None:
    """记录一次 HTTP 请求的计数与耗时分布。"""
    _REGISTRY.observe(method, status_code, duration_seconds)


def render_prometheus_metrics() -> str:
    """生成 Prometheus 0.0.4 文本格式指标输出。"""
    return _REGISTRY.render(getattr(settings, "APP_VERSION", "dev"))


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
    response = HttpResponse(render_prometheus_metrics(), content_type=_PROMETHEUS_CONTENT_TYPE)
    response["Cache-Control"] = "no-store"
    return response
