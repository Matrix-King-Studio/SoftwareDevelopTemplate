"""Shared publishing for object storage targets (腾讯云 COS、阿里云 OSS)."""

import hashlib
import ipaddress
import mimetypes
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler

from ..common import DeployError
from ..plugins import FrontendTarget
from ..validate import validate_bool

ENTRY_CACHE = "no-cache, max-age=0, must-revalidate"
HASHED_ASSET = re.compile(r"/[^/]+-[A-Za-z0-9_-]{8,}\.[^/]+$")
OBJECT_UPLOAD_WORKERS = 8


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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

    def _previous_files(self, deployer, config):
        if getattr(deployer, "restoring", False):
            return {}
        store = getattr(deployer, "store", None)
        current_fn = getattr(store, "current", None)
        current = current_fn() if callable(current_fn) else None
        if not isinstance(current, dict):
            return {}
        previous = current.get("frontend")
        if not isinstance(previous, dict):
            return {}
        prev_config = previous.get("config", {})
        if prev_config.get("FRONTEND_TARGET") != self.name:
            return {}
        try:
            prev_full = deployer.record_config(previous)
        except Exception:
            return {}
        if self.bucket(prev_full) != self.bucket(config):
            return {}
        files = previous.get("objectStorageFiles")
        return files if isinstance(files, dict) else {}

    def publish(self, deployer, record, artifact):
        config = deployer.record_config(record)
        client = self.client(config)
        release_id = record["releaseId"]
        previous_files = self._previous_files(deployer, config)
        previous_by_sha = {
            meta[0]: prev_key
            for prev_key, meta in previous_files.items()
            if isinstance(meta, list) and len(meta) == 3 and isinstance(meta[0], str)
        }

        current_files = {}
        tasks = []
        skipped = 0
        for file in sorted(artifact.rglob("*")):
            if not file.is_file():
                continue
            relative = file.relative_to(artifact).as_posix()
            cache = "no-store" if relative == "config.json" else "public, max-age=60"
            if HASHED_ASSET.search("/" + relative):
                cache = "public, max-age=31536000, immutable"
            content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            key = f"releases/{release_id}/{relative}"
            digest = file_sha256(file)
            fingerprint = [digest, content_type, cache]
            current_files[key] = fingerprint
            if previous_files.get(key) == fingerprint:
                skipped += 1
                continue
            source_key = previous_by_sha.get(digest)
            if source_key == key:
                source_key = None
            tasks.append((file, key, content_type, cache, source_key))

        def sync_object(task):
            file, key, content_type, cache, source_key = task
            if source_key and callable(getattr(client, "copy", None)):
                try:
                    client.copy(key, source_key, content_type, cache)
                    return "copied"
                except DeployError:
                    pass
            client.put(key, file.read_bytes(), content_type, cache)
            return "uploaded"

        if len(tasks) > 1:
            workers = min(OBJECT_UPLOAD_WORKERS, len(tasks))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                results = list(executor.map(sync_object, tasks))
        else:
            results = [sync_object(task) for task in tasks]

        copied = sum(item == "copied" for item in results)
        uploaded = sum(item == "uploaded" for item in results)
        print(
            f"{self.name.upper()} assets synced: {len(current_files)} total, "
            f"{skipped} skipped, {copied} copied, {uploaded} uploaded.",
            flush=True,
        )
        # Keep root entry replacement last, after its own immutable config/assets exist.
        client.put(
            "index.html",
            (artifact / "index.html").read_bytes(),
            "text/html; charset=utf-8",
            ENTRY_CACHE,
        )
        record["objectStorageFiles"] = current_files

    def ask_api(self, wizard, values):
        values["CDN_API_PROXY"] = "true" if values["API_BASE_URL"] == "/api" else "false"

    def checklist(self, values):
        host = values["FRONTEND_URL"].split("://", 1)[-1]
        return [
            f"为存储桶开启静态网站并绑定自定义域名 {host}（默认域名会强制下载 HTML，国内需备案）",
            "在 CDN 上把前端深层路由回源到 /index.html 并返回 200，"
            "保持 /releases/ 下缺失文件为 404，releases/*/config.json 不缓存",
        ]
