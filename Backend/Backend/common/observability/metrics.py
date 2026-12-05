"""
零外部依赖的线程安全 + 多进程聚合 Prometheus 指标采集与暴露视图。

安全与工程要点:
- 低基数与防高基数 OOM: HTTP method 严格限定标准白名单,非法/自定义方法一律归并到 ``OTHER``
- 多 Worker 聚合: 当配置 ``METRICS_MULTIPROC_DIR``(或在 Gunicorn 多进程下自动指向共享临时目录)时,
  每个 worker 原子写入独立 ``worker-<pid>.json`` 快照,``/metrics/`` 拉取时跨进程汇总全部活跃 worker
  指标并自动清理已退出进程快照,消除单进程内存字典在多 Worker 下的统计失真与 Counter Reset 假象
- 安全边界: 配置了 ``METRICS_TOKEN`` 时需携带 ``Authorization: Bearer <METRICS_TOKEN>``;
  未配置时仅允许直连环回地址(``127.0.0.1`` / ``::1``)访问
"""

from __future__ import annotations

import hmac
import json
import os
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.http import require_GET

_DURATION_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1", "localhost"})
_ALLOWED_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_SNAPSHOT_STALE_SECONDS = 300


def _multiproc_dir() -> Path | None:
    raw = str(
        getattr(settings, "METRICS_MULTIPROC_DIR", "") or os.getenv("METRICS_MULTIPROC_DIR", "")
    ).strip()
    if not raw:
        return None
    path = Path(raw)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return path


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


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
        self._flush_snapshot()

    def inc_in_progress(self) -> None:
        with self._lock:
            self._in_progress += 1
        self._flush_snapshot()

    def dec_in_progress(self) -> None:
        with self._lock:
            self._in_progress = max(0, self._in_progress - 1)
        self._flush_snapshot()

    def observe(self, method: str, status_code: int, duration_seconds: float) -> None:
        upper = str(method or "").upper()
        normalized_method = upper if upper in _ALLOWED_HTTP_METHODS else "OTHER"
        status_class = f"{int(status_code) // 100}xx"
        safe_duration = max(0.0, float(duration_seconds))
        with self._lock:
            self._request_counts[(normalized_method, status_class)] += 1
            self._duration_count += 1
            self._duration_sum += safe_duration
            for bound in _DURATION_BUCKETS:
                if safe_duration <= bound:
                    self._duration_buckets[bound] += 1
        self._flush_snapshot()

    def _snapshot_dict(self) -> dict[str, object]:
        with self._lock:
            return {
                "pid": os.getpid(),
                "ts": time.time(),
                "counts": [
                    [method, status_class, value]
                    for (method, status_class), value in self._request_counts.items()
                ],
                "buckets": {
                    str(bound): self._duration_buckets.get(bound, 0) for bound in _DURATION_BUCKETS
                },
                "duration_count": self._duration_count,
                "duration_sum": self._duration_sum,
                "in_progress": self._in_progress,
            }

    def _flush_snapshot(self) -> None:
        mp_dir = _multiproc_dir()
        if mp_dir is None:
            return
        pid = os.getpid()
        target = mp_dir / f"worker-{pid}.json"
        tmp = mp_dir / f".worker-{pid}.{threading.get_ident()}.tmp"
        try:
            tmp.write_text(json.dumps(self._snapshot_dict()), encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)

    def _aggregate_multiproc(
        self, mp_dir: Path
    ) -> tuple[Counter[tuple[str, str]], Counter[float], int, float, int]:
        self._flush_snapshot()
        counts: Counter[tuple[str, str]] = Counter()
        buckets: Counter[float] = Counter()
        duration_count = 0
        duration_sum = 0.0
        in_progress = 0
        now = time.time()

        for file_path in mp_dir.glob("worker-*.json"):
            try:
                data = json.loads(file_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            pid = int(data.get("pid", 0))
            ts = float(data.get("ts", 0))
            if (
                pid != os.getpid()
                and (not _pid_is_alive(pid))
                and (now - ts > _SNAPSHOT_STALE_SECONDS)
            ):
                with suppress(OSError):
                    file_path.unlink(missing_ok=True)
                continue
            for item in data.get("counts", []):
                if isinstance(item, list) and len(item) == 3:
                    counts[(str(item[0]), str(item[1]))] += int(item[2])
            raw_buckets = data.get("buckets", {})
            if isinstance(raw_buckets, dict):
                for bound in _DURATION_BUCKETS:
                    buckets[bound] += int(raw_buckets.get(str(bound), 0))
            duration_count += int(data.get("duration_count", 0))
            duration_sum += float(data.get("duration_sum", 0.0))
            # 仅统计仍在运行中的 worker 的 in_progress
            if pid == os.getpid() or _pid_is_alive(pid):
                in_progress += int(data.get("in_progress", 0))

        return counts, buckets, duration_count, duration_sum, in_progress

    def render(self, app_version: str) -> str:
        safe_version = app_version.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")
        mp_dir = _multiproc_dir()
        if mp_dir is not None:
            agg_counts, buckets, duration_count, duration_sum, in_progress = (
                self._aggregate_multiproc(mp_dir)
            )
            counts = sorted(agg_counts.items())
        else:
            with self._lock:
                counts = sorted(self._request_counts.items())
                buckets = Counter(self._duration_buckets)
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
