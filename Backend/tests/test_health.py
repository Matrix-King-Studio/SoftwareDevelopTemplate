from unittest.mock import patch

from django.db import OperationalError
from django.test import SimpleTestCase, override_settings
from redis.exceptions import ConnectionError as RedisConnectionError


@override_settings(APP_VERSION="release-123", ALLOWED_HOSTS=["testserver"])
class HealthTests(SimpleTestCase):
    def setUp(self):
        self.database_patch = patch("Backend.framework.observability.health.connection")
        self.database = self.database_patch.start()
        self.addCleanup(self.database_patch.stop)
        self.database.is_usable.return_value = True
        self.redis_patch = patch("Backend.framework.observability.health.get_redis_connection")
        self.redis = self.redis_patch.start().return_value
        self.addCleanup(self.redis_patch.stop)
        self.redis.ping.return_value = True

    def test_ready_reports_application_version_and_checks(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": "ok",
                "version": "release-123",
                "checks": {"database": "ok", "redis": "ok"},
            },
        )
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.database.ensure_connection.assert_called_once()
        self.database.is_usable.assert_called_once()
        self.redis.ping.assert_called_once()

    def test_database_failure_returns_unavailable_without_exception_details(self):
        self.database.ensure_connection.side_effect = OperationalError("private-password")
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"], {"database": "error", "redis": "ok"})
        self.assertNotContains(response, "private-password", status_code=503)
        self.redis.ping.assert_called_once()

    def test_broken_database_connection_is_unavailable(self):
        self.database.is_usable.return_value = False
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"]["database"], "error")

    def test_redis_failure_returns_unavailable_without_exception_details(self):
        self.redis.ping.side_effect = RedisConnectionError("private-redis-password")
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"], {"database": "ok", "redis": "error"})
        self.assertNotContains(response, "private-redis-password", status_code=503)

    def test_unsuccessful_redis_ping_is_unavailable(self):
        self.redis.ping.return_value = False
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"]["redis"], "error")

    def test_both_dependencies_unavailable(self):
        self.database.ensure_connection.side_effect = OperationalError("unavailable")
        self.redis.ping.side_effect = RedisConnectionError("unavailable")
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"], {"database": "error", "redis": "error"})

    def test_post_is_rejected_without_checking_dependencies(self):
        response = self.client.post("/health/")
        self.assertEqual(response.status_code, 405)
        self.database.ensure_connection.assert_not_called()
        self.redis.ping.assert_not_called()

    def test_liveness_reports_ok_without_checking_dependencies(self):
        response = self.client.get("/health/live/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "version": "release-123"})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.database.ensure_connection.assert_not_called()
        self.redis.ping.assert_not_called()
