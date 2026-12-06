"""Panel Nginx include files owned by Deploy.

The panel (宝塔、1Panel 或其他面板) keeps the server block, domain and TLS certificate.
Deploy owns one include file per site, normally the panel's 伪静态 (rewrite) file. Every
release renders it from the deployment configuration, runs the configured test command and
reloads Nginx; a failed test or release restores the previous file.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from .common import DeployError, atomic_write, redact
from .validate import split_command, url_path

# Defaults offered by the setup wizard; deployments only read the resulting NGINX_* keys.
PROVIDERS = {
    "bt": {
        "title": "宝塔面板",
        "site_file": "/www/server/panel/vhost/rewrite/{site}.conf",
        "site_root": "/www/wwwroot/{site}",
        "test": "/www/server/nginx/sbin/nginx -t",
        "reload": "/www/server/nginx/sbin/nginx -s reload",
    },
    "1panel": {
        "title": "1Panel（OpenResty 容器）",
        "www": "/opt/1panel/apps/openresty/openresty/www",
        "site_file": "{www}/sites/{site}/rewrite/{site}.conf",
        "site_root": "{www}/sites/{site}/index",
        "test": "docker exec {container} nginx -t",
        "reload": "docker exec {container} nginx -s reload",
    },
    "custom": {"title": "其他面板或自建 Nginx（填写引入文件和命令）"},
    "none": {"title": "不由 Deploy 管理（deploy.sh plan 输出配置，手动粘贴）"},
}
API_PATH = re.compile(r"(/[A-Za-z0-9._~-]+)*\Z")
_ALLOWED_NGINX_BINARIES = frozenset(
    {"nginx", "openresty", "systemctl", "service", "bt", "docker", "sudo"}
)
_PRIVATE_METRICS_ACL = [
    "allow 127.0.0.1;",
    "allow ::1;",
    "allow 10.0.0.0/8;",
    "allow 172.16.0.0/12;",
    "allow 192.168.0.0/16;",
    "deny all;",
]
SPA_SECURITY_HEADERS = [
    'add_header X-Content-Type-Options "nosniff" always;',
    'add_header Referrer-Policy "strict-origin-when-cross-origin" always;',
    'add_header X-Frame-Options "SAMEORIGIN" always;',
    'add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;',
    (
        'add_header Content-Security-Policy "'
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' https: wss:; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
        '" always;'
    ),
]


def _validate_nginx_command(argv, key):
    if not argv:
        raise DeployError(f"{key} must not be empty")
    binary = Path(argv[0]).name
    if binary not in _ALLOWED_NGINX_BINARIES:
        raise DeployError(
            f"{key} executable {argv[0]!r} is not in the allowed Nginx control whitelist"
        )
    if binary == "sudo" and len(argv) >= 2:
        inner = Path(argv[1]).name
        if inner not in _ALLOWED_NGINX_BINARIES or inner == "sudo":
            raise DeployError(f"{key} sudo target {argv[1]!r} is not allowed")
    return argv


@dataclass
class SiteFile:
    label: str
    path: str
    content: str


def header(config, label):
    return [
        f"# 由 AppTemplate Deploy 生成：{config.environment} 环境，{label}。",
        f"# 每次发布按 Deploy/config/{config.environment}.env 重新生成，在面板中修改会被覆盖。",
        "",
    ]


def block(selector, lines):
    return [f"location {selector} {{", *(f"    {line}" if line else "" for line in lines), "}", ""]


def proxy(upstream, *, uri="", api=False):
    lines = [
        f"proxy_pass http://{upstream}{uri};",
        "proxy_http_version 1.1;",
        "proxy_set_header Host $host;",
        "proxy_set_header X-Real-IP $remote_addr;",
        "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
        "proxy_set_header X-Forwarded-Proto $scheme;",
        # 不再向普通 HTTP 请求透传客户端自定义 hop-by-hop Connection 头，保持上游 keep-alive 清洁
        "proxy_set_header Upgrade $http_upgrade;",
        'proxy_set_header Connection "";',
    ]
    if api:
        lines += [
            "proxy_buffering on;",
            "proxy_connect_timeout 10s;",
            "proxy_read_timeout 60s;",
            "proxy_send_timeout 60s;",
        ]
    return lines


def backend_assets(config):
    """Django collectstatic output and uploads; ^~ keeps panel regex locations from matching."""
    static = config.nginx_path(f"{config['DEPLOY_ROOT']}/shared/static")
    media = config.nginx_path(f"{config['DEPLOY_ROOT']}/shared/media")
    return [
        *block("^~ /static/", [f"alias {static}/;", 'add_header X-Content-Type-Options "nosniff" always;']),
        *block(
            "^~ /media/",
            [
                f"alias {media}/;",
                'add_header Cache-Control "no-cache" always;',
                'add_header X-Content-Type-Options "nosniff" always;',
                'add_header Content-Security-Policy "default-src \'none\'; sandbox" always;',
            ],
        ),
    ]


def render_api_site(config):
    path = url_path(config["API_BASE_URL"])
    if not API_PATH.fullmatch(path):
        raise DeployError("API_BASE_URL path may only contain letters, digits and ._~-")
    upstream = f"127.0.0.1:{config['BACKEND_PORT']}"
    lines = header(config, f"API 站点 {config['API_BASE_URL']}") + backend_assets(config)
    if path:
        lines += block(f"= {path}", ["absolute_redirect off;", f"return 308 {path}/;"])
        lines += block(
            f"= {path}/metrics",
            [*_PRIVATE_METRICS_ACL, *proxy(upstream, uri="/metrics/", api=True)],
        )
        lines += block(
            f"^~ {path}/metrics/",
            [*_PRIVATE_METRICS_ACL, *proxy(upstream, uri="/metrics/", api=True)],
        )
        lines += block(f"^~ {path}/", proxy(upstream, uri="/", api=True))
        if path != config.admin_path:
            lines += block(f"^~ {config.admin_path}/", proxy(upstream))
    else:
        lines += block(
            "= /metrics",
            [*_PRIVATE_METRICS_ACL, *proxy(upstream, uri="/metrics/", api=True)],
        )
        lines += block("^~ /metrics/", [*_PRIVATE_METRICS_ACL, *proxy(upstream, api=True)])
        lines += block("/", proxy(upstream, api=True))
    return "\n".join(lines).rstrip() + "\n"


def render_sites(frontend=None, backend=None):
    """Return the managed include files for the given frontend/backend Config objects."""
    files = []
    if frontend and frontend.nginx_managed and frontend.target.serves_nginx_site:
        content = frontend.target.nginx_site(frontend)
        if content and frontend["NGINX_SITE_FILE"]:
            files.append(
                SiteFile(
                    f"前端站点 {frontend['FRONTEND_URL']}", frontend["NGINX_SITE_FILE"], content
                )
            )
    if (
        backend
        and backend.nginx_managed
        and backend.api_absolute
        and backend["NGINX_API_SITE_FILE"]
    ):
        if backend["NGINX_API_SITE_FILE"] == backend["NGINX_SITE_FILE"]:
            raise DeployError("Use API_BASE_URL=/api when the API shares the frontend site")
        files.append(
            SiteFile(
                f"API 站点 {backend['API_BASE_URL']}",
                backend["NGINX_API_SITE_FILE"],
                render_api_site(backend),
            )
        )
    return files


class NginxManager:
    """Write managed include files, test and reload Nginx, and restore them on failure."""

    def __init__(self, config, runner, secrets):
        self.config = config
        self.runner = runner
        self.secrets = secrets
        self.backups = {}

    def command(self, key):
        argv = _validate_nginx_command(split_command(self.config[key], key), key)
        result = self.runner(argv, secrets=self.secrets, check=False)
        output = redact((result.stderr or result.stdout or "").strip(), self.secrets)
        return result.returncode, output[-2000:]

    def apply(self, files):
        if not self.config.nginx_managed:
            return False
        changed = False
        for item in files:
            path = Path(item.path)
            desired = item.content.encode()
            current = path.read_bytes() if path.is_file() else None
            if current == desired:
                continue
            if not path.parent.is_dir():
                raise DeployError(
                    f"The panel site directory for {item.label} is missing: {path.parent}. "
                    "Create the site (and its certificate) in the panel first"
                )
            self.backups.setdefault(str(path), current)
            atomic_write(path, desired, 0o644)
            changed = True
        if changed:
            code, output = self.command("NGINX_TEST_COMMAND")
            if code:
                message = f"Nginx test failed; managed include files restored:\n{output}"
                try:
                    self.restore()
                except DeployError as exc:
                    message += f"\n{exc}"
                raise DeployError(message)
            code, output = self.command("NGINX_RELOAD_COMMAND")
            if code:
                raise DeployError(f"Nginx reload failed:\n{output}")
        return changed

    def restore(self):
        if not self.backups:
            return
        backups, self.backups = self.backups, {}
        for path, content in backups.items():
            if content is None:
                Path(path).unlink(missing_ok=True)
            else:
                atomic_write(path, content, 0o644)
        code, output = self.command("NGINX_TEST_COMMAND")
        if code:
            raise DeployError(f"Nginx still fails after restoring managed files:\n{output}")
        code, output = self.command("NGINX_RELOAD_COMMAND")
        if code:
            raise DeployError(f"Nginx reload failed after restoring managed files:\n{output}")
