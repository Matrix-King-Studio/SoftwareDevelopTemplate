"""Small COS XML client using the documented HMAC-SHA1 authorization protocol.

Reference: https://cloud.tencent.com/document/product/436/7778
The signature uses the raw Unicode pathname; only the HTTP URL is percent encoded.
"""

import base64
import hashlib
import hmac
import ipaddress
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .common import DeployError


class ObjectNotFound(DeployError):
    """The requested COS object does not exist (HTTP 404)."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Authorization must never be forwarded to another origin or object.
        return None


class CosClient:
    def __init__(
        self,
        bucket,
        region,
        secret_id,
        secret_key,
        security_token="",
        timeout=60,
        *,
        endpoint=None,
    ):
        if not isinstance(bucket, str) or not re.fullmatch(r"[a-z0-9-]+-[0-9]+", bucket):
            raise DeployError("Invalid COS bucket")
        if not isinstance(region, str) or not re.fullmatch(r"[a-z0-9-]+", region):
            raise DeployError("Invalid COS region")
        if not isinstance(secret_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", secret_id):
            raise DeployError("Invalid COS secret ID")
        if not isinstance(secret_key, str) or not secret_key:
            raise DeployError("Missing COS secret key")
        self._validate_header(security_token)
        try:
            self.timeout = float(timeout)
            if not 0 < self.timeout < float("inf"):
                raise ValueError
        except (TypeError, ValueError):
            raise DeployError("COS timeout must be a positive finite number") from None
        self._secret_id = secret_id
        self._secret_key = secret_key
        self._security_token = security_token
        self._endpoint = f"https://{bucket}.cos.{region}.myqcloud.com"
        if endpoint is not None:
            # Dependency-free integration tests can use a local HTTP server. This is
            # deliberately unavailable through deployment configuration.
            try:
                parsed = urlsplit(endpoint)
                loopback = (
                    parsed.hostname == "localhost"
                    or ipaddress.ip_address(parsed.hostname).is_loopback
                )
                valid = (
                    loopback
                    and parsed.scheme == "http"
                    and parsed.port is not None
                    and not parsed.username
                    and not parsed.password
                    and parsed.path in ("", "/")
                    and not parsed.query
                    and not parsed.fragment
                )
            except (TypeError, ValueError):
                valid = False
            if not valid:
                raise DeployError("COS test endpoint must be a loopback HTTP origin with a port")
            self._endpoint = endpoint.rstrip("/")
        self._host = urlsplit(self._endpoint).netloc
        self._opener = build_opener(_NoRedirect())

    @staticmethod
    def _validate_header(value):
        if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise DeployError("Invalid COS request header")
        try:
            value.encode("latin-1")
        except UnicodeEncodeError:
            raise DeployError("Invalid COS request header") from None

    def _authorization(self, method, pathname, headers):
        encoded = {
            quote(key, safe="-_.~").lower(): quote(value, safe="-_.~")
            for key, value in headers.items()
        }
        header_list = ";".join(sorted(encoded))
        http_headers = "&".join(f"{key}={encoded[key]}" for key in sorted(encoded))
        http_string = f"{method.lower()}\n{pathname}\n\n{http_headers}\n"
        now = int(time.time())
        key_time = f"{now - 60};{now + 600}"
        sign_key = hmac.new(
            self._secret_key.encode("utf-8"), key_time.encode("ascii"), hashlib.sha1
        ).hexdigest()
        string_to_sign = (
            f"sha1\n{key_time}\n{hashlib.sha1(http_string.encode('utf-8')).hexdigest()}\n"
        )
        # COS specifies the hex string itself as the second HMAC key, not digest bytes.
        signature = hmac.new(
            sign_key.encode("ascii"), string_to_sign.encode("utf-8"), hashlib.sha1
        ).hexdigest()
        return (
            f"q-sign-algorithm=sha1&q-ak={self._secret_id}&q-sign-time={key_time}"
            f"&q-key-time={key_time}&q-header-list={header_list}"
            f"&q-url-param-list=&q-signature={signature}"
        )

    def _request(self, method, key, *, data=None, headers=None):
        if not isinstance(key, str) or not key:
            raise DeployError("COS object key must be a nonempty string")
        pathname = key if key.startswith("/") else f"/{key}"
        request_headers = {"Host": self._host, **(headers or {})}
        if self._security_token:
            request_headers["x-cos-security-token"] = self._security_token
        for value in request_headers.values():
            self._validate_header(value)
        request_headers["Authorization"] = self._authorization(method, pathname, request_headers)
        try:
            request = Request(
                self._endpoint + quote(pathname, safe="/-_.~"),
                data=data,
                headers=request_headers,
                method=method,
            )
            with self._opener.open(request, timeout=self.timeout) as response:
                return response.read()
        except HTTPError as error:
            status = error.code
            error.close()
            if status == 404:
                if method == "DELETE":
                    return b""
                if method == "GET":
                    raise ObjectNotFound("COS object does not exist (HTTP 404)") from None
            # Do not include URLs, authentication headers, reasons, or cloud error
            # bodies; these can echo signatures and temporary credentials.
            raise DeployError(f"COS {method} request failed (HTTP {status})") from None
        except (URLError, OSError, HTTPException, ValueError, UnicodeError):
            raise DeployError(f"COS {method} request failed (network or protocol error)") from None

    def put(
        self,
        key,
        data,
        content_type="application/octet-stream",
        cache_control="no-cache",
    ):
        if not isinstance(data, bytes):
            raise DeployError("COS upload data must be bytes")
        self._request(
            "PUT",
            key,
            data=data,
            headers={
                "Content-Type": content_type,
                "Cache-Control": cache_control,
                "Content-Length": str(len(data)),
                "Content-MD5": base64.b64encode(
                    hashlib.md5(data, usedforsecurity=False).digest()
                ).decode("ascii"),
            },
        )

    def get(self, key):
        return self._request("GET", key)

    def delete(self, key):
        self._request("DELETE", key)
