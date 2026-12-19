"""
请求日志与 requestId 链路测试。

覆盖:X-Trace-Id 复用与校验、requestId 上下文还原、错误请求日志内容与脱敏、
4xx/5xx 不重复记录、成功请求耗时阈值、日志过滤器与 LOGGING 结构。
"""

import logging
import os
import tempfile
from unittest.mock import patch

from concurrent_log_handler import ConcurrentRotatingFileHandler
from django.test import SimpleTestCase, override_settings
from django.urls import include, path
from rest_framework.permissions import AllowAny
from rest_framework.test import APITestCase

from Backend.framework.api.views import StandardAPIView
from Backend.framework.logging.request_id import (
    RequestIDFilter,
    get_request_id,
    reset_request_id,
    set_request_id,
)
from Backend.settings.base import build_logging_config

BODY_SECRET = "Plain-Secret-1"
QUERY_SECRET = "Query-Secret-1&page=2"


class _OkView(StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return self.success()


class _ServiceUnavailableView(StandardAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    detail = "upstream timeout"

    def get(self, request):
        return self.error("依赖服务不可用", status_code=503, detail=self.detail)


urlpatterns = [
    path("auth/", include("account.urls")),
    path("ok/", _OkView.as_view()),
    path("unavailable/", _ServiceUnavailableView.as_view()),
]


class RequestIdTests(APITestCase):
    def test_valid_trace_id_is_reused(self):
        response = self.client.get("/auth/user/", HTTP_X_TRACE_ID="1733300000000-abc123x")
        self.assertEqual(response["X-Request-Id"], "1733300000000-abc123x")
        self.assertEqual(response.json()["requestId"], "1733300000000-abc123x")

    def test_invalid_trace_id_is_replaced(self):
        for raw in ("x" * 65, "bad id", "id\twith-tab"):
            with self.subTest(raw=raw):
                response = self.client.get("/auth/user/", HTTP_X_TRACE_ID=raw)
                self.assertRegex(response["X-Request-Id"], r"^[0-9a-f]{32}$")
                self.assertEqual(response.json()["requestId"], response["X-Request-Id"])

    def test_request_id_is_reset_after_request(self):
        self.client.get("/auth/user/")
        self.assertEqual(get_request_id(), "")

    def test_filter_injects_current_request_id(self):
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "msg", None, None)
        token = set_request_id("rid-123")
        try:
            RequestIDFilter().filter(record)
        finally:
            reset_request_id(token)
        self.assertEqual(record.__dict__["request_id"], "rid-123")

        RequestIDFilter().filter(record)
        self.assertEqual(record.__dict__["request_id"], "-")


@override_settings(ROOT_URLCONF=__name__)
class RequestLogTests(APITestCase):
    def test_client_error_logs_detail_and_masked_body_on_one_line(self):
        with self.assertLogs("request", "WARNING") as logs:
            self.client.post(
                "/auth/registration/",
                {"username": "", "password1": BODY_SECRET, "password2": BODY_SECRET},
                format="json",
            )
        self.assertEqual(len(logs.records), 1)
        record = logs.records[0]
        message = record.getMessage()
        self.assertEqual(record.levelno, logging.WARNING)
        self.assertNotIn("\n", message)
        self.assertTrue(message.startswith("POST /auth/registration/ 400 "))
        self.assertIn("user=anonymous", message)
        self.assertIn("error=username: 该字段不能为空。", message)
        self.assertIn('"password1": "***"', message)
        self.assertNotIn(BODY_SECRET, message)

    def test_sensitive_query_params_are_masked(self):
        with self.assertLogs("request", "WARNING") as logs:
            self.client.get("/auth/user/", {"access_token": QUERY_SECRET, "page": "2"})
        message = logs.records[0].getMessage()
        self.assertIn('"access_token": "***"', message)
        self.assertIn('"page": "2"', message)
        self.assertNotIn(QUERY_SECRET, message)

    def test_multipart_body_is_not_read_into_log(self):
        with self.assertLogs("request", "WARNING") as logs:
            self.client.post("/auth/login/", {"username": ""}, format="multipart")
        self.assertRegex(logs.records[0].getMessage(), r"body=<multipart/form-data, \d+ bytes>")

    def test_server_error_logged_once_at_error_level(self):
        with self.assertLogs("request", "ERROR") as logs, self.assertNoLogs("django.request"):
            self.client.get("/unavailable/")
        self.assertEqual(len(logs.records), 1)
        message = logs.records[0].getMessage()
        self.assertTrue(message.startswith("GET /unavailable/ 503 "))
        self.assertIn("error=upstream timeout", message)

    def test_multiline_error_detail_stays_on_one_log_line(self):
        detail = "upstream timeout\r\nretry later\nlast line"
        with (
            patch.object(_ServiceUnavailableView, "detail", detail),
            self.assertLogs("request", "ERROR") as logs,
        ):
            response = self.client.get("/unavailable/")

        self.assertEqual(response.json()["error"]["detail"], detail)
        self.assertEqual(len(logs.records), 1)
        message = logs.records[0].getMessage()
        self.assertEqual(len(message.splitlines()), 1)
        self.assertIn(r"error=upstream timeout\r\nretry later\nlast line", message)

    def test_client_error_is_not_logged_again_by_django(self):
        with self.assertLogs("request", "WARNING"), self.assertNoLogs("django.request"):
            self.client.get("/auth/user/")

    def test_success_request_respects_duration_threshold(self):
        with (
            override_settings(REQUEST_LOG_SUCCESS_MIN_DURATION_MS=0),
            self.assertLogs("request", "INFO") as logs,
        ):
            self.client.get("/ok/")
        self.assertRegex(logs.records[0].getMessage(), r"^GET /ok/ 200 \d+ms ")

        with (
            override_settings(REQUEST_LOG_SUCCESS_MIN_DURATION_MS=60_000),
            self.assertNoLogs("request", "INFO"),
        ):
            self.client.get("/ok/")

    def test_client_ip_uses_rightmost_trusted_proxy_hop(self):
        with (
            override_settings(REQUEST_LOG_SUCCESS_MIN_DURATION_MS=0),
            self.assertLogs("request", "INFO") as logs,
        ):
            self.client.get(
                "/ok/",
                HTTP_X_FORWARDED_FOR="198.51.100.1, 203.0.113.9",
                HTTP_X_REAL_IP="198.51.100.2",
            )
        self.assertIn("ip=203.0.113.9", logs.records[0].getMessage())


class LoggingConfigTests(SimpleTestCase):
    def test_all_loggers_propagate_to_root_handlers(self):
        config = build_logging_config(level="info", request_level="warning")
        self.assertEqual(
            config["root"], {"handlers": ["console", "file", "error_file"], "level": "INFO"}
        )
        self.assertEqual(config["loggers"]["django"]["handlers"], [])
        self.assertNotIn("handlers", config["loggers"]["request"])
        self.assertEqual(config["loggers"]["request"]["level"], "WARNING")
        self.assertEqual(config["loggers"]["django.utils.autoreload"]["level"], "INFO")

    def test_log_files_use_multiprocess_safe_rotation(self):
        config = build_logging_config(level="INFO")
        for name, filename in (("file", "django.log"), ("error_file", "error.log")):
            spec = config["handlers"][name]
            self.assertEqual(spec["class"], "concurrent_log_handler.ConcurrentRotatingFileHandler")
            self.assertEqual(os.path.basename(spec["filename"]), filename)

        # 用配置里的参数实际创建 handler,确认参数被接受、能写入并按大小轮转
        spec = config["handlers"]["file"]
        kwargs = {
            k: v for k, v in spec.items() if k not in {"class", "level", "formatter", "filters"}
        }
        with tempfile.TemporaryDirectory() as tmp:
            kwargs.update(filename=os.path.join(tmp, "django.log"), maxBytes=200, backupCount=2)
            handler = ConcurrentRotatingFileHandler(**kwargs)
            try:
                for _ in range(10):
                    handler.emit(
                        logging.LogRecord("x", logging.INFO, __file__, 1, "x" * 60, (), None)
                    )
            finally:
                handler.close()
            files = sorted(name for name in os.listdir(tmp) if name.startswith("django.log"))
        self.assertEqual(files, ["django.log", "django.log.1", "django.log.2"])
