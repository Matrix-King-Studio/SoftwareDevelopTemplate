import os
import re
from pathlib import Path

from .common import DeployError, local_path, read_env
from .registry import SERVICES, TARGETS, plugins
from .validate import (
    split_command,
    validate_bind,
    validate_bool,
    validate_path,
    validate_port,
    validate_positive,
    validate_repository,
    validate_upstream,
    validate_url,
)

CORE_DEFAULTS = {
    "REMOTE_HOST": "",
    "REMOTE_USER": "root",
    "SSH_PORT": "22",
    "SSH_KEY_FILE": "",
    "SSH_KNOWN_HOSTS_FILE": "~/.ssh/known_hosts",
    "FRONTEND_TARGET": next(iter(TARGETS), ""),
    "FRONTEND_URL": "",
    "FRONTEND_BUILD_MODE": "",
    "API_BASE_URL": "/api",
    "API_UPSTREAM": "",
    "ADMIN_URL_PATH": "admin",
    "MYSQL_MODE": "external",
    "REDIS_MODE": "external",
    "REGISTRY": "registry.cn-hangzhou.aliyuncs.com",
    "BACKEND_IMAGE_REPOSITORY": "registry.cn-hangzhou.aliyuncs.com/your-org/apptemplate",
    "IMAGE_PLATFORM": "linux/amd64",
    "BACKEND_PORT": "8000",
    "BACKEND_BIND_ADDRESS": "127.0.0.1",
    "HEALTHCHECK_HOST": "127.0.0.1",
    "HEALTH_TIMEOUT": "90",
    "RETAIN_RELEASES": "5",
    "MIGRATION_ROLLBACK_SAFE": "false",
    "NGINX_PROVIDER": "none",
    "NGINX_SITE_FILE": "",
    "NGINX_API_SITE_FILE": "",
    "NGINX_TEST_COMMAND": "",
    "NGINX_RELOAD_COMMAND": "",
    "NGINX_PATH_MAP": "",
    "FRONTEND_DIST": "",
    "BACKEND_IMAGE": "",
    "FRONTEND_IMAGE": "",
    "APP_VERSION": "",
}
CORE_SECRETS = ("REGISTRY_USERNAME", "REGISTRY_PASSWORD")
CORE_LOCAL = ("SSH_KEY_FILE", "SSH_KNOWN_HOSTS_FILE", "FRONTEND_DIST")
DERIVED = ("DEPLOY_ROOT", "FRONTEND_ROOT", "BACKEND_ENV_FILE", "GUNICORN_ENV_NAME")
# Only credentials, local paths and pinned artifacts may come from the process environment.
RUNTIME_OVERRIDES = ("APP_VERSION", "BACKEND_IMAGE", "FRONTEND_IMAGE")
NGINX_PROVIDERS = ("bt", "1panel", "custom", "none")
PLATFORM = re.compile(r"linux/(amd64|arm64)(/v[0-9]+)?\Z")
ENVIRONMENT = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")


def default_values():
    values = dict(CORE_DEFAULTS)
    for plugin in plugins():
        values.update(plugin.defaults)
    return values


def secret_keys():
    keys = list(CORE_SECRETS)
    for plugin in plugins():
        keys.extend(plugin.secrets)
    return tuple(keys)


def local_keys():
    keys = list(CORE_LOCAL)
    for plugin in plugins():
        keys.extend(plugin.local_keys)
    return tuple(keys)


def allowed_keys():
    return set(default_values()) | set(secret_keys()) | set(local_keys()) | set(DERIVED)


def parse_path_map(value):
    if not value:
        return None
    if value.count("=") != 1:
        raise DeployError("NGINX_PATH_MAP must be HOST_DIRECTORY=NGINX_DIRECTORY")
    host, inner = value.split("=")
    return (
        validate_path(host, "NGINX_PATH_MAP host directory"),
        validate_path(inner, "NGINX_PATH_MAP Nginx directory"),
    )


class Config:
    def __init__(self, environment, values):
        if not isinstance(environment, str) or not ENVIRONMENT.fullmatch(environment):
            raise DeployError(
                "Environment must use lowercase letters, digits, underscores or hyphens"
            )
        self.environment = environment
        explicit = {key: value for key, value in values.items() if value}
        self.values = v = {**default_values(), **explicit}
        v.setdefault("DEPLOY_ROOT", f"/srv/apptemplate/{environment}")
        v.setdefault("FRONTEND_ROOT", f"{v['DEPLOY_ROOT']}/frontend")
        v.setdefault("BACKEND_ENV_FILE", f"{v['DEPLOY_ROOT']}/backend.env")
        v.setdefault("GUNICORN_ENV_NAME", "test" if environment == "test" else "prod")
        v["COMPOSE_PROJECT_NAME"] = f"apptemplate-{environment}"
        if environment == "test" and "BACKEND_PORT" not in explicit:
            v["BACKEND_PORT"] = "18080"
        if not v["FRONTEND_BUILD_MODE"]:
            v["FRONTEND_BUILD_MODE"] = v["GUNICORN_ENV_NAME"]
        if v["FRONTEND_TARGET"] not in TARGETS:
            raise DeployError(
                "FRONTEND_TARGET must be one of: " + ", ".join(TARGETS)
                if TARGETS
                else "No frontend target module is installed"
            )
        self.target = TARGETS[v["FRONTEND_TARGET"]]
        for name in ("mysql", "redis"):
            key = f"{name.upper()}_MODE"
            modes = ("external", "docker") if name in SERVICES else ("external",)
            if v[key] not in modes:
                raise DeployError(f"{key} must be {' or '.join(modes)}")
        v["API_BASE_URL"] = validate_url(v["API_BASE_URL"], "API_BASE_URL", api=True)
        self.target.configure(self, explicit)
        v["API_UPSTREAM"] = validate_upstream(v["API_UPSTREAM"] or "127.0.0.1:9", "API_UPSTREAM")
        for key in ("DEPLOY_ROOT", "FRONTEND_ROOT", "BACKEND_ENV_FILE"):
            v[key] = validate_path(v[key], key)
        for key in ("SSH_PORT", "BACKEND_PORT"):
            v[key] = validate_port(v[key], key)
        for key in ("RETAIN_RELEASES", "HEALTH_TIMEOUT"):
            validate_positive(v[key], key)
        if v["FRONTEND_URL"]:
            v["FRONTEND_URL"] = validate_url(v["FRONTEND_URL"], "FRONTEND_URL")
        if v["GUNICORN_ENV_NAME"] not in ("test", "prod"):
            raise DeployError("GUNICORN_ENV_NAME must be test or prod")
        v["MIGRATION_ROLLBACK_SAFE"] = validate_bool(
            v["MIGRATION_ROLLBACK_SAFE"], "MIGRATION_ROLLBACK_SAFE"
        )
        validate_bind(v["BACKEND_BIND_ADDRESS"], "BACKEND_BIND_ADDRESS")
        for key in ("REGISTRY", "BACKEND_IMAGE_REPOSITORY"):
            validate_repository(v[key], key)
        if not PLATFORM.fullmatch(v["IMAGE_PLATFORM"]):
            raise DeployError("IMAGE_PLATFORM must be linux/amd64 or linux/arm64")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", v["FRONTEND_BUILD_MODE"]):
            raise DeployError("Invalid FRONTEND_BUILD_MODE")
        self._validate_nginx()
        for plugin in plugins():
            plugin.validate(self)

    def _validate_nginx(self):
        v = self.values
        if v["NGINX_PROVIDER"] not in NGINX_PROVIDERS:
            raise DeployError("NGINX_PROVIDER must be one of: " + ", ".join(NGINX_PROVIDERS))
        for key in ("NGINX_SITE_FILE", "NGINX_API_SITE_FILE"):
            if v[key]:
                v[key] = validate_path(v[key], key)
                if not v[key].endswith(".conf"):
                    raise DeployError(f"{key} must end with .conf")
        if v["NGINX_PROVIDER"] == "none":
            if v["NGINX_SITE_FILE"] or v["NGINX_API_SITE_FILE"]:
                raise DeployError("Set NGINX_PROVIDER before configuring NGINX_*_SITE_FILE")
        else:
            for key in ("NGINX_TEST_COMMAND", "NGINX_RELOAD_COMMAND"):
                split_command(v[key], key)
        self.path_map = parse_path_map(v["NGINX_PATH_MAP"])

    def __getitem__(self, key):
        return self.values.get(key, "")

    @property
    def admin_path(self):
        raw = (self.values.get("ADMIN_URL_PATH") or "admin").strip("/")
        if not raw or not re.fullmatch(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*", raw):
            raise DeployError("ADMIN_URL_PATH may only contain letters, digits, ._-, and /")
        return f"/{raw}"

    @property
    def api_absolute(self):
        return self["API_BASE_URL"] != "/api"

    @property
    def nginx_managed(self):
        return self["NGINX_PROVIDER"] != "none"

    def nginx_path(self, host_path):
        """Translate a server path into the path seen by a containerized panel Nginx."""
        host_path = str(host_path)
        if not self.path_map:
            return host_path
        host, inner = self.path_map
        if host_path == host or host_path.startswith(host + "/"):
            return inner + host_path[len(host) :]
        raise DeployError(
            f"{host_path} is outside {host}, which is the only directory visible to the panel "
            "Nginx; move DEPLOY_ROOT/FRONTEND_ROOT there or adjust NGINX_PATH_MAP"
        )

    def public(self):
        hidden = set(secret_keys()) | set(local_keys())
        return {key: value for key, value in self.values.items() if key not in hidden}

    def credentials(self):
        return {key: self[key] for key in secret_keys()}

    def preflight(self, component, *, remote=True):
        if remote:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", self["REMOTE_HOST"]):
                raise DeployError("Set REMOTE_HOST to a hostname or IP address")
            if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]*", self["REMOTE_USER"]):
                raise DeployError("Invalid REMOTE_USER")
            for key in ("SSH_KNOWN_HOSTS_FILE", "SSH_KEY_FILE"):
                if self[key] and not local_path(self[key]).is_file():
                    raise DeployError(f"{key} does not exist")
        if component in ("frontend", "all"):
            origin = self.target.origin(self)
            if origin.startswith("https://") and self["API_BASE_URL"].startswith("http://"):
                raise DeployError("HTTPS frontend requires an HTTPS API URL or same-origin /api")
            if self.target.serves_nginx_site and self.nginx_managed and not self["NGINX_SITE_FILE"]:
                raise DeployError("Set NGINX_SITE_FILE for the panel site of FRONTEND_URL")
            self.target.preflight(self, component)


def load_config(root, environment, path=None, environ=None):
    allowed = allowed_keys()
    config_path = Path(path) if path else Path(root) / "Deploy/config" / f"{environment}.env"
    values = read_env(config_path)
    unknown = set(values) - allowed
    if unknown:
        raise DeployError(f"Unknown deployment keys: {', '.join(sorted(unknown))}")
    source = os.environ if environ is None else environ
    overridable = (*secret_keys(), *local_keys(), *RUNTIME_OVERRIDES)
    values.update({key: source[key] for key in overridable if source.get(key)})
    return Config(environment, values)
