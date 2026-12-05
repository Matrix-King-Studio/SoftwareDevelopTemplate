"""
可观测性测试:
- 结构化 JSON 日志格式化器(JsonLogFormatter)与 build_logging_config(log_format="json")
- Prometheus /metrics/ 指标采集、直方图输出与环回/Token 访问控制
"""

import json
import logging
import sys
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APITestCase

from Backend.celery_app import ping_task
from Backend.common.logging.formatters import JsonLogFormatter
from Backend.common.logging.request_id import reset_request_id, set_request_id
from Backend.common.observability.alerting import (
    build_dingtalk_url,
    build_feishu_payload,
    send_error_alert,
)
from Backend.common.observability.metrics import record_http_request, reset_metrics
from Backend.settings.base import build_logging_config


class JsonLoggingTests(SimpleTestCase):
    def test_json_formatter_outputs_single_line_structured_json(self):
        formatter = JsonLogFormatter()
        token = set_request_id("rid-json-001")
        try:
            try:
                raise ValueError("sensitive_detail")
            except ValueError:
                exc_info = sys.exc_info()

            record = logging.LogRecord(
                name="request",
                level=logging.ERROR,
                pathname=__file__,
                lineno=42,
                msg="GET /demo/ 500 12ms",
                args=(),
                exc_info=exc_info,
            )
            record.request_id = "rid-json-001"
            record.http_method = "GET"
            record.http_path = "/demo/"
            record.http_status = 500
            record.duration_ms = 12.34
            record.user_id = 7
            record.client_ip = "203.0.113.10"

            rendered = formatter.format(record)
        finally:
            reset_request_id(token)

        self.assertEqual(len(rendered.splitlines()), 1)
        data = json.loads(rendered)
        self.assertEqual(data["level"], "ERROR")
        self.assertEqual(data["request_id"], "rid-json-001")
        self.assertEqual(data["http_method"], "GET")
        self.assertEqual(data["http_status"], 500)
        self.assertEqual(data["user_id"], 7)
        self.assertIn("ValueError: sensitive_detail", data["exception"])

    def test_build_logging_config_switches_formatters_for_json(self):
        config = build_logging_config(level="INFO", log_format="json")
        self.assertEqual(config["handlers"]["console"]["formatter"], "json")
        self.assertEqual(config["handlers"]["file"]["formatter"], "json")
        self.assertEqual(config["handlers"]["error_file"]["formatter"], "json")


@override_settings(APP_VERSION="v2.0.0", METRICS_TOKEN="")
class PrometheusMetricsTests(APITestCase):
    def setUp(self):
        super().setUp()
        reset_metrics()
        self.addCleanup(reset_metrics)

    def test_loopback_scrape_exposes_prometheus_metrics(self):
        record_http_request("GET", 200, 0.042)
        self.client.get("/auth/user/")  # 401

        response = self.client.get("/metrics/", REMOTE_ADDR="127.0.0.1")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/plain; version=0.0.4", response["Content-Type"])
        body = response.content.decode("utf-8")
        self.assertIn('app_info{version="v2.0.0"} 1', body)
        self.assertIn('http_requests_total{method="GET",status_class="2xx"} 1', body)
        self.assertIn('http_requests_total{method="GET",status_class="4xx"} 1', body)
        self.assertIn("http_request_duration_seconds_count 2", body)

    def test_forwarded_public_request_without_token_is_forbidden(self):
        response = self.client.get(
            "/metrics/",
            REMOTE_ADDR="127.0.0.1",
            HTTP_X_FORWARDED_FOR="198.51.100.8",
        )
        self.assertEqual(response.status_code, 403)

    @override_settings(METRICS_TOKEN="super-secret-scrape-token")
    def test_metrics_token_gates_access(self):
        self.assertEqual(self.client.get("/metrics/", REMOTE_ADDR="127.0.0.1").status_code, 403)
        self.assertEqual(
            self.client.get("/metrics/", HTTP_AUTHORIZATION="Bearer wrong-token").status_code,
            403,
        )
        ok = self.client.get(
            "/metrics/",
            HTTP_X_FORWARDED_FOR="198.51.100.8",
            HTTP_AUTHORIZATION="Bearer super-secret-scrape-token",
        )
        self.assertEqual(ok.status_code, 200)


class OpenApiSchemaTests(APITestCase):
    @override_settings(DEBUG=False, ENABLE_API_DOCS=False)
    def test_schema_endpoint_is_hidden_when_docs_disabled(self):
        response = self.client.get("/schema/")
        self.assertEqual(response.status_code, 404)

    @override_settings(ENABLE_API_DOCS=True)
    def test_schema_endpoint_returns_valid_openapi_document(self):
        response = self.client.get("/schema/", HTTP_ACCEPT="application/vnd.oai.openapi+json")
        self.assertEqual(response.status_code, 200)
        schema = response.json()
        self.assertTrue(schema["openapi"].startswith("3.0"))
        self.assertIn("/auth/login/", schema["paths"])
        self.assertIn("/auth/password/change/", schema["paths"])
        self.assertIn("/auth/password/reset/request/", schema["paths"])
        self.assertIn("/auth/sessions/", schema["paths"])
        self.assertIn("bearerAuth", schema["components"]["securitySchemes"])
        schemas = schema["components"]["schemas"]
        self.assertIn("AUTH_USERNAME_TAKEN", schemas["ApiErrorCode"]["enum"])
        self.assertIn("error", schemas["ErrorEnvelope"]["required"])
        responses = schema["paths"]["/auth/registration/"]["post"]["responses"]
        self.assertEqual(
            responses["400"]["content"]["application/json"]["schema"],
            {"$ref": "#/components/schemas/ErrorEnvelope"},
        )


class WebhookAlertingTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_dingtalk_and_feishu_signing_formats(self):
        signed_url = build_dingtalk_url(
            "https://oapi.dingtalk.com/robot/send?access_token=demo",
            secret="SECdemo",
            timestamp_ms=1700000000000,
        )
        self.assertIn("&timestamp=1700000000000&sign=", signed_url)

        feishu = build_feishu_payload(
            "告警标题", ["- 行1"], secret="feishu-secret", timestamp_sec=1700000000
        )
        self.assertEqual(feishu["timestamp"], "1700000000")
        self.assertTrue(feishu["sign"])

    @override_settings(
        ALERT_DINGTALK_WEBHOOK="https://oapi.dingtalk.com/robot/send?access_token=demo",
        ALERT_DINGTALK_SECRET="SECdemo",
        ALERT_FEISHU_WEBHOOK="https://open.feishu.cn/open-apis/bot/v2/hook/demo",
        ALERT_FEISHU_SECRET="feishu-secret",
        ALERT_COOLDOWN_SECONDS=60,
    )
    def test_alert_dispatches_to_both_channels_and_respects_cooldown(self):
        with patch("Backend.common.observability.alerting._post_json") as post_mock:
            first = send_error_alert(
                title="5xx 告警",
                context_summary="GET /boom/",
                error_type="RuntimeError",
                error_message="boom",
                request_id="rid-alert-1",
                status_code=500,
                sync=True,
            )
            second = send_error_alert(
                title="5xx 告警",
                context_summary="GET /boom/",
                error_type="RuntimeError",
                error_message="boom",
                request_id="rid-alert-2",
                status_code=500,
                sync=True,
            )
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(post_mock.call_count, 2)

    @override_settings(
        ALERT_DINGTALK_WEBHOOK="https://oapi.dingtalk.com/robot/send?access_token=demo",
        ALERT_COOLDOWN_SECONDS=60,
    )
    def test_alert_degrades_gracefully_when_cache_fails_and_redacts_secrets(self):
        from Backend.common.observability.alerting import (
            reset_local_alert_cooldown,
            sanitize_alert_message,
        )

        reset_local_alert_cooldown()
        redacted = sanitize_alert_message(
            "redis://:s3cr3t@10.0.0.1:6379 Bearer eyJhbGciOi token=abc"
        )
        self.assertNotIn("s3cr3t", redacted)
        self.assertNotIn("eyJhbGciOi", redacted)
        self.assertNotIn("=abc", redacted)

        with (
            patch(
                "Backend.common.observability.alerting.cache.add",
                side_effect=RuntimeError("redis down"),
            ),
            patch("Backend.common.observability.alerting._post_json") as post_mock,
        ):
            first = send_error_alert(
                title="Redis 故障",
                context_summary="GET /orders/1/",
                dedup_scope="GET:orders/<id>/:OrderView",
                error_type="RedisError",
                error_message="Connection refused",
                request_id="rid-redis-1",
                status_code=503,
                sync=True,
            )
            # 同一路由模板不同动态 ID 命中本地冷却,不风暴且不崩溃
            second = send_error_alert(
                title="Redis 故障",
                context_summary="GET /orders/2/",
                dedup_scope="GET:orders/<id>/:OrderView",
                error_type="RedisError",
                error_message="Connection refused",
                request_id="rid-redis-2",
                status_code=503,
                sync=True,
            )
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(post_mock.call_count, 1)

    def test_metrics_normalizes_unknown_http_methods_and_aggregates_multiproc(self):
        import json
        import tempfile
        from pathlib import Path

        from Backend.common.observability.metrics import (
            record_http_request,
            render_prometheus_metrics,
            reset_metrics,
        )

        with (
            tempfile.TemporaryDirectory() as tmp_dir,
            override_settings(METRICS_MULTIPROC_DIR=tmp_dir),
        ):
            reset_metrics()
            record_http_request("PROPFIND_ATTACK", 405, 0.01)
            # 模拟另一个 worker 进程写入的快照
            other = Path(tmp_dir) / "worker-999999.json"
            other.write_text(
                json.dumps(
                    {
                        "pid": 999999,
                        "ts": 9999999999.0,
                        "counts": [["GET", "2xx", 5]],
                        "buckets": {"0.01": 5},
                        "duration_count": 5,
                        "duration_sum": 0.05,
                        "in_progress": 0,
                    }
                ),
                encoding="utf-8",
            )
            rendered = render_prometheus_metrics()
        self.assertIn('http_requests_total{method="OTHER",status_class="4xx"} 1', rendered)
        self.assertNotIn("PROPFIND_ATTACK", rendered)
        self.assertIn('http_requests_total{method="GET",status_class="2xx"} 5', rendered)


class CeleryTaskTests(SimpleTestCase):
    def test_ping_task_runs_in_eager_mode_and_propagates_request_id(self):
        token = set_request_id("rid-celery-001")
        try:
            result = ping_task.delay("hello").get()
        finally:
            reset_request_id(token)
        self.assertEqual(result["reply"], "hello")
        self.assertEqual(result["requestId"], "rid-celery-001")
