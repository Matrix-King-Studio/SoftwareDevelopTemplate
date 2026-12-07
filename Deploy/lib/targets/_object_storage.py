"""Shared publishing for object storage targets (腾讯云 COS、阿里云 OSS)."""

import ipaddress
import mimetypes
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler

from ..common import DeployError
from ..plugins import FrontendTarget
from ..validate import validate_bool

ENTRY_CACHE = "no-cache, max-age=0, must-revalidate"
HASHED_ASSET = re.compile(r"/[^/]+-[A-Za-z0-9_-]{8,}\.[^/]+$")


class ObjectNotFound(DeployError):
    """The requested object does not exist (HTTP 404)."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Authorization must never be forwarded to another origin or object.
        return None


def loopback_endpoint(endpoint):
    """Dependency-free tests may use a local HTTP server; configuration cannot select it."""
    try:
        parsed = urlsplit(endpoint)
        loopback = (
            parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback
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
        raise DeployError("Object storage test endpoint must be a loopback HTTP origin with a port")
    return endpoint.rstrip("/")


def validate_header(value):
    if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise DeployError("Invalid object storage request header")
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        raise DeployError("Invalid object storage request header") from None


def match(pattern, value, label):
    if not re.fullmatch(pattern, value):
        raise DeployError(f"{label}格式不正确")
    return value


class ObjectStorageTarget(FrontendTarget):
    defaults = {"CDN_API_PROXY": "false"}
    required = ()
    retain_initial_entry = True

    def client(self, config):
        raise NotImplementedError

    def bucket(self, config):
        raise NotImplementedError

    def configure(self, config, explicit):
        if "API_UPSTREAM" not in explicit:
            config.values["API_UPSTREAM"] = "127.0.0.1:9"

    def validate(self, config):
        if config["FRONTEND_TARGET"] != self.name:
            return
        config.values["CDN_API_PROXY"] = validate_bool(config["CDN_API_PROXY"], "CDN_API_PROXY")
        # Bucket websites cannot proxy /api; only an existing CDN/gateway rule can.
        if not config.api_absolute and config["CDN_API_PROXY"] != "true":
            raise DeployError(
                f"{self.name.upper()} hosting needs an independent API_BASE_URL, "
                "or a CDN rule forwarding /api to the backend (CDN_API_PROXY=true)"
            )

    def preflight(self, config, component):
        if not config["FRONTEND_URL"]:
            raise DeployError("Set FRONTEND_URL to the custom domain of the bucket website/CDN")
        for key in self.required:
            if not config[key]:
                raise DeployError(f"Set {key} for {self.name.upper()} publishing")
        self.client(config)

    def location(self, config):
        return (self.name, *self.bucket(config))

    def read_entry(self, deployer, config):
        try:
            return self.client(config).get("index.html")
        except ObjectNotFound:
            return None

    def write_entry(self, deployer, config, content):
        client = self.client(config)
        if content is None:
            client.delete("index.html")
        else:
            client.put("index.html", content, "text/html; charset=utf-8", ENTRY_CACHE)

    def publish(self, deployer, record, artifact):
        client = self.client(deployer.record_config(record))
        release_id = record["releaseId"]
        for file in sorted(artifact.rglob("*")):
            if not file.is_file():
                continue
            relative = file.relative_to(artifact).as_posix()
            cache = "no-store" if relative == "config.json" else "public, max-age=60"
            if HASHED_ASSET.search("/" + relative):
                cache = "public, max-age=31536000, immutable"
            client.put(
                f"releases/{release_id}/{relative}",
                file.read_bytes(),
                mimetypes.guess_type(file.name)[0] or "application/octet-stream",
                cache,
            )
        # Keep root entry replacement last, after its own immutable config/assets exist.
        client.put(
            "index.html",
            (artifact / "index.html").read_bytes(),
            "text/html; charset=utf-8",
            ENTRY_CACHE,
        )

    def ask_api(self, wizard, values):
        values["CDN_API_PROXY"] = "true" if values["API_BASE_URL"] == "/api" else "false"

    def checklist(self, values):
        host = values["FRONTEND_URL"].split("://", 1)[-1]
        return [
            f"为存储桶开启静态网站并绑定自定义域名 {host}（默认域名会强制下载 HTML，国内需备案）",
            "在 CDN 上把前端深层路由回源到 /index.html 并返回 200，"
            "保持 /releases/ 下缺失文件为 404，releases/*/config.json 不缓存",
        ]
