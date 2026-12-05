"""腾讯云 COS frontend target with a small XML API client.

The client uses the documented HMAC-SHA1 authorization protocol:
https://cloud.tencent.com/document/product/436/7778
The signature uses the raw Unicode pathname; only the HTTP URL is percent encoded.
"""

import base64
import hashlib
import hmac
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener

from ..common import DeployError
from ._object_storage import (
    NoRedirect,
    ObjectNotFound,
    ObjectStorageTarget,
    loopback_endpoint,
    match,
    validate_header,
)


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
        validate_header(security_token)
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
            self._endpoint = loopback_endpoint(endpoint)
        self._host = urlsplit(self._endpoint).netloc
        self._opener = build_opener(NoRedirect())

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
            # 腾讯云 COS q-signature 规范固定要求 SHA-1 摘要，不可更换算法
            f"sha1\n{key_time}\n{hashlib.sha1(http_string.encode('utf-8'), usedforsecurity=False).hexdigest()}\n"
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
            validate_header(value)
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

    def put(self, key, data, content_type="application/octet-stream", cache_control="no-cache"):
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


class CosTarget(ObjectStorageTarget):
    name = "cos"
    module = "frontend-cos"
    title = "对象存储：腾讯云 COS"
    files = ("Deploy/lib/targets/cos.py", "Deploy/tests/test_cos.py")
    defaults = {**ObjectStorageTarget.defaults, "COS_BUCKET": "", "COS_REGION": ""}
    secrets = ("COS_SECRET_ID", "COS_SECRET_KEY", "COS_SECURITY_TOKEN")
    required = ("COS_BUCKET", "COS_REGION", "COS_SECRET_ID", "COS_SECRET_KEY")

    def bucket(self, config):
        return (config["COS_BUCKET"], config["COS_REGION"])

    def client(self, config):
        return CosClient(
            config["COS_BUCKET"],
            config["COS_REGION"],
            config["COS_SECRET_ID"],
            config["COS_SECRET_KEY"],
            config["COS_SECURITY_TOKEN"],
        )

    def ask(self, wizard, values, probe):
        values["COS_BUCKET"] = wizard.text(
            "COS 存储桶名称（含 APPID，例如 apptemplate-prod-1250000000）",
            values.get("COS_BUCKET", ""),
            validate=lambda value: match(r"[a-z0-9-]+-[0-9]+", value, "存储桶名称"),
        )
        values["COS_REGION"] = wizard.text(
            "COS 地域（例如 ap-shanghai）",
            values.get("COS_REGION") or "ap-shanghai",
            validate=lambda value: match(r"[a-z0-9-]+", value, "地域"),
        )
        values["COS_SECRET_ID"] = wizard.secret("COS SecretId", values.get("COS_SECRET_ID", ""))
        values["COS_SECRET_KEY"] = wizard.secret("COS SecretKey", values.get("COS_SECRET_KEY", ""))
        self.ask_api(wizard, values)


PLUGIN = CosTarget()
