"""Assertions shared by backend tests."""

from typing import Any
from unittest import TestCase

_ENVELOPE_FIELDS = ("code", "message", "data", "requestId")
_ERROR_ENVELOPE_FIELDS = (*_ENVELOPE_FIELDS, "error")


def assert_envelope(test_case: TestCase, response: Any, expected_code: int = 200) -> dict[str, Any]:
    """Check the standard response fields and return the decoded body."""
    body: dict[str, Any] = response.json()
    for field in _ENVELOPE_FIELDS:
        test_case.assertIn(field, body)
    test_case.assertEqual(body["code"], expected_code)
    if expected_code >= 400:
        test_case.assertIn("error", body)
        error = body["error"]
        test_case.assertIsInstance(error, dict)
        test_case.assertIsInstance(error["code"], str)
        test_case.assertTrue(error["code"])
        test_case.assertIsInstance(error["detail"], str)
    return body


def assert_http_envelope(test_case: TestCase, response: Any, expected_code: int) -> dict[str, Any]:
    """Check the exact envelope, HTTP status, and request ID header."""
    body = assert_envelope(test_case, response, expected_code)
    expected_fields = _ERROR_ENVELOPE_FIELDS if expected_code >= 400 else _ENVELOPE_FIELDS
    test_case.assertEqual(set(body), set(expected_fields))
    test_case.assertEqual(response.status_code, expected_code)
    test_case.assertEqual(body["requestId"], response["X-Request-Id"])
    return body
