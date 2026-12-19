"""腾讯云 COS frontend target backed by the official ``cos-python-sdk-v5`` SDK."""

import re
import threading
from urllib.parse import urlsplit

from ..common import DeployError
from ._object_storage import (
    ObjectNotFound,
    ObjectStorageTarget,
    loopback_endpoint,
    match,
    validate_header,
)


def _import_cos_sdk():
    try:
        from qcloud_cos import CosConfig, CosS3Client
        from qcloud_cos.cos_exception import CosClientError, CosServiceError
    except ImportError as exc:
        raise DeployError(
            "COS target requires cos-python-sdk-v5: run `pip install -r Deploy/requirements.txt` "
            "or `uv run --with-requirements Deploy/requirements.txt ...`"
        ) from exc
    return CosConfig, CosS3Client, CosClientError, CosServiceError


class CosClient:
    """Thin adapter over ``qcloud_cos.CosS3Client`` preserving strict validation & error redaction."""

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
        max_retries=5,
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
        if not isinstance(max_retries, int) or max_retries < 1:
            raise DeployError("COS retry count must be a positive integer")

        self._bucket = bucket
        self._region = region
        self._endpoint = loopback_endpoint(endpoint) if endpoint is not None else None
        self._local = threading.local()
        self._max_retries = max_retries
        self._secret_id = secret_id
        self._secret_key = secret_key
        self._security_token = security_token or None

    def _sdk_client(self):
        client = getattr(self._local, "client", None)
        if client is not None:
            return client
        CosConfig, CosS3Client, _, _ = _import_cos_sdk()
        kwargs = {
            "Region": self._region,
            "SecretId": self._secret_id,
            "SecretKey": self._secret_key,
            "Token": self._security_token,
            "Scheme": "https",
            "Timeout": self.timeout,
            "AllowRedirects": False,
        }
        if self._endpoint is not None:
            parsed = urlsplit(self._endpoint)
            kwargs["Scheme"] = parsed.scheme
            kwargs["Domain"] = parsed.netloc
        client = CosS3Client(CosConfig(**kwargs), retry=self._max_retries)
        self._local.client = client
        return client

    def _validate_key(self, key):
        if not isinstance(key, str) or not key:
            raise DeployError("COS object key must be a nonempty string")
        return key.lstrip("/")

    def put(self, key, data, content_type="application/octet-stream", cache_control="no-cache"):
        if not isinstance(data, bytes):
            raise DeployError("COS upload data must be bytes")
        clean_key = self._validate_key(key)
        validate_header(content_type)
        validate_header(cache_control)
        _, _, CosClientError, CosServiceError = _import_cos_sdk()
        try:
            self._sdk_client().put_object(
                Bucket=self._bucket,
                Key=clean_key,
                Body=data,
                ContentType=content_type,
                CacheControl=cache_control,
                EnableMD5=True,
            )
        except CosServiceError as error:
            raise DeployError(f"COS PUT request failed (HTTP {error.get_status_code()})") from None
        except (CosClientError, OSError, ValueError):
            raise DeployError("COS PUT request failed (network or protocol error)") from None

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
        _, _, CosClientError, CosServiceError = _import_cos_sdk()
        copy_source = {"Bucket": self._bucket, "Key": clean_source, "Region": self._region}
        if self._endpoint is not None:
            copy_source["Endpoint"] = urlsplit(self._endpoint).netloc
        try:
            self._sdk_client().copy_object(
                Bucket=self._bucket,
                Key=clean_key,
                CopySource=copy_source,
                CopyStatus="Replaced",
                ContentType=content_type,
                CacheControl=cache_control,
            )
        except CosServiceError as error:
            raise DeployError(
                f"COS COPY request failed (HTTP {error.get_status_code()})"
            ) from None
        except (CosClientError, OSError, ValueError):
            raise DeployError("COS COPY request failed (network or protocol error)") from None

    def get(self, key):
        clean_key = self._validate_key(key)
        _, _, CosClientError, CosServiceError = _import_cos_sdk()
        try:
            response = self._sdk_client().get_object(Bucket=self._bucket, Key=clean_key)
            return response["Body"].get_raw_stream().read()
        except CosServiceError as error:
            status = error.get_status_code()
            if status == 404:
                raise ObjectNotFound("COS object does not exist (HTTP 404)") from None
            raise DeployError(f"COS GET request failed (HTTP {status})") from None
        except (CosClientError, OSError, ValueError):
            raise DeployError("COS GET request failed (network or protocol error)") from None

    def delete(self, key):
        clean_key = self._validate_key(key)
        _, _, CosClientError, CosServiceError = _import_cos_sdk()
        try:
            self._sdk_client().delete_object(Bucket=self._bucket, Key=clean_key)
        except CosServiceError as error:
            status = error.get_status_code()
            if status == 404:
                return
            raise DeployError(f"COS DELETE request failed (HTTP {status})") from None
        except (CosClientError, OSError, ValueError):
            raise DeployError("COS DELETE request failed (network or protocol error)") from None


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
