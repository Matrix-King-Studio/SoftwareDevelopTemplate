"""阿里云 OSS frontend target with a small client using the V4 header signature.

Reference: https://help.aliyun.com/zh/oss/developer-reference/recommend-to-use-signature-version-4
Requests are signed with UNSIGNED-PAYLOAD; uploads carry Content-MD5 for integrity.
"""

import base64
import hashlib
import hmac
import re
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener

from ..common import DeployError
from ..validate import validate_bool
from ._object_storage import (
    NoRedirect,
    ObjectNotFound,
    ObjectStorageTarget,
    loopback_endpoint,
    match,
    validate_header,
)

ALGORITHM = "OSS4-HMAC-SHA256"
BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\Z")
REGION = re.compile(r"[a-z0-9-]+\Z")
ACCESS_KEY_ID = re.compile(r"[A-Za-z0-9._-]+\Z")


class OssClient:
    def __init__(
        self,
        bucket,
        region,
        access_key_id,
        access_key_secret,
        security_token="",
        *,
        internal=False,
        timeout=60,
        endpoint=None,
    ):
        if not isinstance(bucket, str) or not BUCKET.fullmatch(bucket):
            raise DeployError("Invalid OSS bucket")
        if not isinstance(region, str) or not REGION.fullmatch(region):
            raise DeployError("Invalid OSS region, expected a region ID such as cn-hangzhou")
        if not isinstance(access_key_id, str) or not ACCESS_KEY_ID.fullmatch(access_key_id):
            raise DeployError("Invalid OSS AccessKey ID")
        if not isinstance(access_key_secret, str) or not access_key_secret:
            raise DeployError("Missing OSS AccessKey secret")
        validate_header(security_token)
        self.bucket = bucket
        self.region = region
        self.timeout = timeout
        self._access_key_id = access_key_id
        self._access_key_secret = access_key_secret
        self._security_token = security_token
        suffix = "-internal" if internal else ""
        self._endpoint = f"https://{bucket}.oss-{region}{suffix}.aliyuncs.com"
        if endpoint is not None:
            self._endpoint = loopback_endpoint(endpoint)
        self._host = urlsplit(self._endpoint).netloc
        self._opener = build_opener(NoRedirect())

    def _authorization(self, method, key, headers, timestamp):
        date = timestamp[:8]
        scope = f"{date}/{self.region}/oss/aliyun_v4_request"
        signed = sorted(
            (name.lower(), value)
            for name, value in headers.items()
            if name.lower().startswith("x-oss-") or name.lower() in ("content-type", "content-md5")
        )
        canonical_request = "\n".join(
            [
                method,
                quote(f"/{self.bucket}/{key}", safe="/"),
                "",
                "".join(f"{name}:{value}\n" for name, value in signed),
                "",
                "UNSIGNED-PAYLOAD",
            ]
        )
        string_to_sign = "\n".join(
            [
                ALGORITHM,
                timestamp,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signing_key = ("aliyun_v4" + self._access_key_secret).encode("utf-8")
        for part in (date, self.region, "oss", "aliyun_v4_request"):
            signing_key = hmac.new(signing_key, part.encode("utf-8"), hashlib.sha256).digest()
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return f"{ALGORITHM} Credential={self._access_key_id}/{scope},Signature={signature}"

    def _request(self, method, key, *, data=None, headers=None, timestamp=None):
        if not isinstance(key, str) or not key or key.startswith("/"):
            raise DeployError("OSS object key must be a nonempty relative path")
        timestamp = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        request_headers = {
            "Host": self._host,
            "x-oss-date": timestamp,
            "x-oss-content-sha256": "UNSIGNED-PAYLOAD",
            **(headers or {}),
        }
        if self._security_token:
            request_headers["x-oss-security-token"] = self._security_token
        for value in request_headers.values():
            validate_header(value)
        request_headers["Authorization"] = self._authorization(
            method, key, request_headers, timestamp
        )
        try:
            request = Request(
                self._endpoint + quote(f"/{key}", safe="/-_.~"),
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
                    raise ObjectNotFound("OSS object does not exist (HTTP 404)") from None
            # Cloud error bodies and URLs can echo signatures or temporary credentials.
            raise DeployError(f"OSS {method} request failed (HTTP {status})") from None
        except (URLError, OSError, HTTPException, ValueError, UnicodeError):
            raise DeployError(f"OSS {method} request failed (network or protocol error)") from None

    def put(self, key, data, content_type="application/octet-stream", cache_control="no-cache"):
        if not isinstance(data, bytes):
            raise DeployError("OSS upload data must be bytes")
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


class OssTarget(ObjectStorageTarget):
    name = "oss"
    module = "frontend-oss"
    title = "对象存储：阿里云 OSS"
    files = ("Deploy/lib/targets/oss.py", "Deploy/tests/test_oss.py")
    defaults = {
        **ObjectStorageTarget.defaults,
        "OSS_BUCKET": "",
        "OSS_REGION": "",
        "OSS_INTERNAL": "false",
    }
    secrets = ("OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET", "OSS_SECURITY_TOKEN")
    required = ("OSS_BUCKET", "OSS_REGION", "OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET")

    def validate(self, config):
        super().validate(config)
        if config["FRONTEND_TARGET"] == self.name:
            config.values["OSS_INTERNAL"] = validate_bool(config["OSS_INTERNAL"], "OSS_INTERNAL")

    def bucket(self, config):
        return (config["OSS_BUCKET"], config["OSS_REGION"])

    def client(self, config):
        return OssClient(
            config["OSS_BUCKET"],
            config["OSS_REGION"],
            config["OSS_ACCESS_KEY_ID"],
            config["OSS_ACCESS_KEY_SECRET"],
            config["OSS_SECURITY_TOKEN"],
            internal=config["OSS_INTERNAL"] == "true",
        )

    def ask(self, wizard, values, probe):
        values["OSS_BUCKET"] = wizard.text(
            "OSS Bucket 名称",
            values.get("OSS_BUCKET", ""),
            validate=lambda value: match(BUCKET.pattern, value, "Bucket 名称"),
        )
        values["OSS_REGION"] = wizard.text(
            "OSS 地域 ID（例如 cn-hangzhou）",
            values.get("OSS_REGION") or "cn-hangzhou",
            validate=lambda value: match(REGION.pattern, value, "地域 ID"),
        )
        # Publishing runs on the server; an ECS in the same region can use the internal network.
        values["OSS_INTERNAL"] = (
            "true"
            if wizard.confirm(
                "服务器是同地域的阿里云 ECS，使用内网 Endpoint 上传？",
                values.get("OSS_INTERNAL") == "true",
            )
            else "false"
        )
        values["OSS_ACCESS_KEY_ID"] = wizard.secret(
            "OSS AccessKey ID", values.get("OSS_ACCESS_KEY_ID", "")
        )
        values["OSS_ACCESS_KEY_SECRET"] = wizard.secret(
            "OSS AccessKey Secret", values.get("OSS_ACCESS_KEY_SECRET", "")
        )
        self.ask_api(wizard, values)


PLUGIN = OssTarget()
