"""阿里云 OSS frontend target backed by the official ``alibabacloud-oss-v2`` SDK (V4 signer)."""

import base64
import hashlib
import re

from ..common import DeployError
from ..validate import validate_bool
from ._object_storage import (
    ObjectNotFound,
    ObjectStorageTarget,
    loopback_endpoint,
    match,
    validate_header,
)

BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\Z")
REGION = re.compile(r"[a-z0-9-]+\Z")
ACCESS_KEY_ID = re.compile(r"[A-Za-z0-9._-]+\Z")


def _import_oss_sdk():
    try:
        import alibabacloud_oss_v2 as oss
    except ImportError as exc:
        raise DeployError(
            "OSS target requires alibabacloud-oss-v2: run `pip install -r Deploy/requirements.txt` "
            "or `uv run --with-requirements Deploy/requirements.txt ...`"
        ) from exc
    return oss


class OssClient:
    """Thin adapter over ``alibabacloud_oss_v2.Client`` preserving strict validation & redaction."""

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
        max_retries=5,
    ):
        if not isinstance(bucket, str) or not BUCKET.fullmatch(bucket):
            raise DeployError("Invalid OSS bucket")
        if not isinstance(region, str) or not REGION.fullmatch(region):
            raise DeployError("Invalid OSS region, expected a region ID such as cn-hangzhou")
        if not isinstance(access_key_id, str) or not ACCESS_KEY_ID.fullmatch(access_key_id):
            raise DeployError("Invalid OSS AccessKey ID")
        if not isinstance(access_key_secret, str) or not access_key_secret:
            raise DeployError("Missing OSS AccessKey secret")
        if not isinstance(max_retries, int) or max_retries < 1:
            raise DeployError("OSS retry count must be a positive integer")
        validate_header(security_token)
        self.bucket = bucket
        self.region = region
        self.timeout = float(timeout)
        self._max_retries = max_retries
        self._internal = bool(internal)
        self._access_key_id = access_key_id
        self._access_key_secret = access_key_secret
        self._security_token = security_token or None
        suffix = "-internal" if self._internal else ""
        self._host = f"{bucket}.oss-{region}{suffix}.aliyuncs.com"
        self._endpoint = loopback_endpoint(endpoint) if endpoint is not None else None
        self._client = None

    def _sdk_client(self):
        if self._client is not None:
            return self._client
        oss = _import_oss_sdk()
        creds = oss.credentials.StaticCredentialsProvider(
            self._access_key_id,
            self._access_key_secret,
            self._security_token,
        )
        cfg = oss.config.load_default()
        cfg.credentials_provider = creds
        cfg.region = self.region
        cfg.signature_version = "v4"
        cfg.connect_timeout = self.timeout
        cfg.readwrite_timeout = self.timeout
        cfg.retry_max_attempts = self._max_retries
        if self._endpoint is not None:
            cfg.endpoint = self._endpoint
            cfg.use_cname = True
        elif self._internal:
            cfg.use_internal_endpoint = True
        self._client = oss.Client(cfg)
        return self._client

    @staticmethod
    def _validate_key(key):
        if not isinstance(key, str) or not key or key.startswith("/"):
            raise DeployError("OSS object key must be a nonempty relative path")
        return key

    @staticmethod
    def _service_status(error):
        inner = error.unwrap() if hasattr(error, "unwrap") else getattr(error, "_error", error)
        return getattr(inner, "status_code", None)

    def put(self, key, data, content_type="application/octet-stream", cache_control="no-cache"):
        if not isinstance(data, bytes):
            raise DeployError("OSS upload data must be bytes")
        clean_key = self._validate_key(key)
        validate_header(content_type)
        validate_header(cache_control)
        oss = _import_oss_sdk()
        content_md5 = base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode(
            "ascii"
        )
        try:
            self._sdk_client().put_object(
                oss.PutObjectRequest(
                    bucket=self.bucket,
                    key=clean_key,
                    body=data,
                    content_type=content_type,
                    cache_control=cache_control,
                    content_md5=content_md5,
                )
            )
        except oss.exceptions.BaseError as error:
            status = self._service_status(error)
            if status:
                raise DeployError(f"OSS PUT request failed (HTTP {status})") from None
            raise DeployError("OSS PUT request failed (network or protocol error)") from None
        except (OSError, ValueError):
            raise DeployError("OSS PUT request failed (network or protocol error)") from None

    def copy(
        self,
        key,
        source_key,
        content_type="application/octet-stream",
        cache_control="no-cache",
    ):
        clean_key = self._validate_key(key)
        clean_source = self._validate_key(source_key)
        validate_header(content_type)
        validate_header(cache_control)
        oss = _import_oss_sdk()
        try:
            self._sdk_client().copy_object(
                oss.CopyObjectRequest(
                    bucket=self.bucket,
                    key=clean_key,
                    source_bucket=self.bucket,
                    source_key=clean_source,
                    metadata_directive="REPLACE",
                    content_type=content_type,
                    cache_control=cache_control,
                )
            )
        except oss.exceptions.BaseError as error:
            status = self._service_status(error)
            if status:
                raise DeployError(f"OSS COPY request failed (HTTP {status})") from None
            raise DeployError("OSS COPY request failed (network or protocol error)") from None
        except (OSError, ValueError):
            raise DeployError("OSS COPY request failed (network or protocol error)") from None

    def get(self, key):
        clean_key = self._validate_key(key)
        oss = _import_oss_sdk()
        try:
            result = self._sdk_client().get_object(
                oss.GetObjectRequest(bucket=self.bucket, key=clean_key)
            )
            with result.body as stream:
                return stream.read()
        except oss.exceptions.BaseError as error:
            status = self._service_status(error)
            if status == 404:
                raise ObjectNotFound("OSS object does not exist (HTTP 404)") from None
            if status:
                raise DeployError(f"OSS GET request failed (HTTP {status})") from None
            raise DeployError("OSS GET request failed (network or protocol error)") from None
        except (OSError, ValueError):
            raise DeployError("OSS GET request failed (network or protocol error)") from None

    def delete(self, key):
        clean_key = self._validate_key(key)
        oss = _import_oss_sdk()
        try:
            self._sdk_client().delete_object(
                oss.DeleteObjectRequest(bucket=self.bucket, key=clean_key)
            )
        except oss.exceptions.BaseError as error:
            status = self._service_status(error)
            if status == 404:
                return
            if status:
                raise DeployError(f"OSS DELETE request failed (HTTP {status})") from None
            raise DeployError("OSS DELETE request failed (network or protocol error)") from None
        except (OSError, ValueError):
            raise DeployError("OSS DELETE request failed (network or protocol error)") from None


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
            validate=lambda value: match(BUCKET.pattern.removesuffix(r"\Z"), value, "Bucket 名称"),
        )
        values["OSS_REGION"] = wizard.text(
            "OSS 地域 ID（例如 cn-hangzhou，不要带 oss- 前缀或域名）",
            values.get("OSS_REGION") or "cn-hangzhou",
            validate=lambda value: match(REGION.pattern.removesuffix(r"\Z"), value, "地域 ID"),
        )
        values["OSS_INTERNAL"] = (
            "true"
            if wizard.yes_no(
                "构建/发布环境与 OSS 在同一阿里云地域并走内网端点？",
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
