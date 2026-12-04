import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from .common import DeployError, read_env

SECRETS = (
    "REGISTRY_USERNAME",
    "REGISTRY_PASSWORD",
    "COS_SECRET_ID",
    "COS_SECRET_KEY",
    "COS_SECURITY_TOKEN",
)
DEFAULTS = {
    "FRONTEND_TARGET": "static",
    "API_BASE_URL": "/api",
    "MYSQL_MODE": "external",
    "REDIS_MODE": "external",
    "REMOTE_HOST": "",
    "REMOTE_USER": "root",
    "SSH_PORT": "22",
    "SSH_KEY_FILE": "",
    "SSH_KNOWN_HOSTS_FILE": "~/.ssh/known_hosts",
    "REGISTRY": "registry.cn-hangzhou.aliyuncs.com",
    "BACKEND_IMAGE_REPOSITORY": "registry.cn-hangzhou.aliyuncs.com/matrix-studio/langcoglab",
    "FRONTEND_IMAGE_REPOSITORY": "registry.cn-hangzhou.aliyuncs.com/matrix-studio/langcoglab-frontend",
    "IMAGE_PLATFORM": "linux/amd64",
    "BACKEND_PORT": "8000",
    "FRONTEND_PORT": "8080",
    "FRONTEND_URL": "",
    "COS_BUCKET": "",
    "COS_REGION": "",
    "COS_FRONTEND_URL": "",
    "COS_PREFIX": "",
    "RETAIN_RELEASES": "5",
    "HEALTH_TIMEOUT": "90",
    "HEALTHCHECK_HOST": "127.0.0.1",
    "API_UPSTREAM": "backend:8000",
    "MYSQL_IMAGE": "mysql:8.4",
    "REDIS_IMAGE": "redis:7.4-alpine",
    "COS_API_GATEWAY": "false",
    "MIGRATION_ROLLBACK_SAFE": "false",
    "FRONTEND_DIST": "",
    "BACKEND_IMAGE": "",
    "FRONTEND_IMAGE": "",
    "APP_VERSION": "",
}
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}\Z")


def validate_id(value, name="identifier"):
    if not IDENTIFIER.fullmatch(value) or value in (".", ".."):
        raise DeployError(f"Invalid {name}")
    return value


def validate_url(value, name, *, api=False):
    if api and value == "/api":
        return value
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or any(character.isspace() for character in value)
        or "\\" in value
    ):
        raise DeployError(f"Invalid {name}: expected an HTTP(S) URL without credentials/query")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise DeployError(f"Invalid {name} port") from exc
    return value.rstrip("/")


def validate_path(value, name):
    path = Path(value)
    if (
        not path.is_absolute()
        or ".." in path.parts
        or str(path) in ("/", "/etc", "/usr", "/var")
        or ":" in value
        or any(ord(character) < 32 for character in value)
    ):
        raise DeployError(f"Invalid {name}: expected a dedicated absolute directory")
    return str(path)


class Config:
    def __init__(self, environment, values):
        self.environment = validate_id(environment, "environment")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", environment):
            raise DeployError(
                "Environment must use lowercase letters, digits, underscores or hyphens"
            )
        self.values = {**DEFAULTS, **{k: v for k, v in values.items() if v}}
        self.values.setdefault("DEPLOY_ROOT", f"/srv/langcoglab/{environment}")
        self.values.setdefault("FRONTEND_ROOT", f"{self.values['DEPLOY_ROOT']}/frontend")
        self.values.setdefault("BACKEND_ENV_FILE", f"{self.values['DEPLOY_ROOT']}/backend.env")
        self.values.setdefault("GUNICORN_ENV_NAME", "test" if environment == "test" else "prod")
        self.values["COMPOSE_PROJECT_NAME"] = f"langcoglab-{environment.lower()}"
        if environment == "test" and not values.get("BACKEND_PORT"):
            self.values["BACKEND_PORT"] = "18080"
        if self["FRONTEND_TARGET"] not in ("static", "cos", "docker"):
            raise DeployError("FRONTEND_TARGET must be static, cos or docker")
        for key in ("MYSQL_MODE", "REDIS_MODE"):
            if self[key] not in ("external", "docker"):
                raise DeployError(f"{key} must be external or docker")
        self.values["API_BASE_URL"] = validate_url(self["API_BASE_URL"], "API_BASE_URL", api=True)
        if not values.get("API_UPSTREAM"):
            if self["API_BASE_URL"] != "/api":
                self.values["API_UPSTREAM"] = "127.0.0.1:9"
            elif self["FRONTEND_TARGET"] == "static":
                self.values["API_UPSTREAM"] = f"127.0.0.1:{self['BACKEND_PORT']}"
        if not re.fullmatch(r"[a-zA-Z0-9._-]+:[0-9]{1,5}", self["API_UPSTREAM"]):
            raise DeployError("API_UPSTREAM must be host:port without scheme or path")
        if not 0 < int(self["API_UPSTREAM"].rsplit(":", 1)[1]) < 65536:
            raise DeployError("Invalid API_UPSTREAM port")
        for key in ("DEPLOY_ROOT", "FRONTEND_ROOT", "BACKEND_ENV_FILE"):
            self.values[key] = validate_path(self[key], key)
        for key in ("SSH_PORT", "BACKEND_PORT", "FRONTEND_PORT"):
            try:
                valid = 0 < int(self[key]) < 65536
            except ValueError:
                valid = False
            if not valid:
                raise DeployError(f"{key} must be a valid port")
        for key in ("RETAIN_RELEASES", "HEALTH_TIMEOUT"):
            if not self[key].isdigit() or int(self[key]) < 1:
                raise DeployError(f"{key} must be a positive integer")
        for key in ("FRONTEND_URL", "COS_FRONTEND_URL"):
            if self[key]:
                self.values[key] = validate_url(self[key], key)
        if self["GUNICORN_ENV_NAME"] not in ("test", "prod"):
            raise DeployError("GUNICORN_ENV_NAME must be test or prod")
        for key in ("MIGRATION_ROLLBACK_SAFE", "COS_API_GATEWAY"):
            if self[key].lower() not in ("true", "false"):
                raise DeployError(f"{key} must be true or false")
            self.values[key] = self[key].lower()
        # COS static hosting cannot implement /api without an existing gateway.
        if self["FRONTEND_TARGET"] == "cos":
            if self["API_BASE_URL"] == "/api" and self["COS_API_GATEWAY"] != "true":
                raise DeployError("COS requires an independent API_BASE_URL")
            if self["COS_PREFIX"]:
                raise DeployError(
                    "COS_PREFIX is reserved; this release layout requires a site-root bucket"
                )
        for key in ("REGISTRY", "BACKEND_IMAGE_REPOSITORY", "FRONTEND_IMAGE_REPOSITORY"):
            if not re.fullmatch(r"[a-zA-Z0-9./:_-]+", self[key]) or self[key].startswith("-"):
                raise DeployError(f"Invalid {key}")
        if not re.fullmatch(r"linux/(amd64|arm64)(/v[0-9]+)?", self["IMAGE_PLATFORM"]):
            raise DeployError("IMAGE_PLATFORM must be linux/amd64 or linux/arm64")

    def __getitem__(self, key):
        return self.values.get(key, "")

    def public(self):
        return {
            k: v
            for k, v in self.values.items()
            if k not in SECRETS
            and k not in ("SSH_KEY_FILE", "SSH_KNOWN_HOSTS_FILE", "FRONTEND_DIST")
        }

    def credentials(self):
        return {key: self[key] for key in SECRETS}

    def preflight(self, component, *, remote=True):
        if remote:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", self["REMOTE_HOST"]):
                raise DeployError("Set REMOTE_HOST to a hostname or IP address")
            if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]*", self["REMOTE_USER"]):
                raise DeployError("Invalid REMOTE_USER")
            for key in ("SSH_KNOWN_HOSTS_FILE", "SSH_KEY_FILE"):
                if self[key] and not Path(self[key]).expanduser().is_file():
                    raise DeployError(f"{key} does not exist")
        if component in ("frontend", "all"):
            frontend_url = (
                self["COS_FRONTEND_URL"]
                if self["FRONTEND_TARGET"] == "cos"
                else self["FRONTEND_URL"]
            )
            if frontend_url.startswith("https://") and self["API_BASE_URL"].startswith("http://"):
                raise DeployError("HTTPS frontend requires an HTTPS API URL or same-origin /api")
            if self["FRONTEND_TARGET"] == "static" and not self["FRONTEND_URL"]:
                raise DeployError("Static hosting requires FRONTEND_URL for release verification")
            if self["FRONTEND_TARGET"] == "cos":
                for key in (
                    "COS_BUCKET",
                    "COS_REGION",
                    "COS_FRONTEND_URL",
                    "COS_SECRET_ID",
                    "COS_SECRET_KEY",
                ):
                    if not self[key]:
                        raise DeployError(f"Set {key} for COS publishing")
                if not re.fullmatch(r"[a-z0-9-]+-[0-9]+", self["COS_BUCKET"]):
                    raise DeployError("Invalid COS_BUCKET")
                if not re.fullmatch(r"[a-z0-9-]+", self["COS_REGION"]):
                    raise DeployError("Invalid COS_REGION")


def load_config(root, environment, path=None, environ=None):
    allowed = (
        set(DEFAULTS)
        | set(SECRETS)
        | {"DEPLOY_ROOT", "FRONTEND_ROOT", "BACKEND_ENV_FILE", "GUNICORN_ENV_NAME"}
    )
    config_path = Path(path) if path else Path(root) / "Deploy/config" / f"{environment}.env"
    values = read_env(config_path)
    unknown = set(values) - allowed
    if unknown:
        raise DeployError(f"Unknown deployment keys: {', '.join(sorted(unknown))}")
    source = os.environ if environ is None else environ
    values.update({key: source[key] for key in allowed if source.get(key)})
    return Config(environment, values)
