"""Static hosting: a panel static site serves FRONTEND_ROOT and proxies /api to the backend."""

from ..common import DeployError
from ..nginx import (
    SPA_SECURITY_HEADERS,
    _PRIVATE_METRICS_ACL,
    backend_assets,
    block,
    header,
    proxy,
)
from ._filesystem import FilesystemTarget

ENTRY_CACHE = 'add_header Cache-Control "no-cache, max-age=0, must-revalidate" always;'


class StaticTarget(FilesystemTarget):
    name = "static"
    module = "frontend-static"
    title = "静态托管（宝塔、1Panel 等面板的静态网站）"
    files = ("Deploy/lib/targets/static.py", "Deploy/tests/test_static.py")
    serves_nginx_site = True

    def configure(self, config, explicit):
        if "API_UPSTREAM" not in explicit:
            config.values["API_UPSTREAM"] = (
                "127.0.0.1:9" if config.api_absolute else f"127.0.0.1:{config['BACKEND_PORT']}"
            )

    def preflight(self, config, component):
        if not config["FRONTEND_URL"]:
            raise DeployError("Static hosting requires FRONTEND_URL for release verification")

    def nginx_site(self, config):
        root = config.nginx_path(config["FRONTEND_ROOT"])
        lines = header(config, f"静态前端 {config['FRONTEND_URL'] or config['FRONTEND_ROOT']}")
        lines += block("= /index.html", [f"root {root};", ENTRY_CACHE, *SPA_SECURITY_HEADERS])
        lines += [
            "location ^~ /releases/ {",
            f"    root {root};",
            '    add_header Cache-Control "public, max-age=60";',
            *(f"    {hdr}" for hdr in SPA_SECURITY_HEADERS),
            "    try_files $uri =404;",
            "",
            r"    location ~ ^/releases/[^/]+/config\.json$ {",
            '        add_header Cache-Control "no-store" always;',
            *(f"        {hdr}" for hdr in SPA_SECURITY_HEADERS),
            "        try_files $uri =404;",
            "    }",
            "",
            r'    location ~ "^/releases/[^/]+/assets/.+-[A-Za-z0-9_-]{8,}\.[^/]+$" {',
            '        add_header Cache-Control "public, max-age=31536000, immutable";',
            *(f"        {hdr}" for hdr in SPA_SECURITY_HEADERS),
            "        try_files $uri =404;",
            "    }",
            "}",
            "",
        ]
        if not config.api_absolute:
            lines += block("= /api", ["absolute_redirect off;", "return 308 /api/;"])
            lines += block(
                "= /api/metrics",
                [*_PRIVATE_METRICS_ACL, *proxy(config["API_UPSTREAM"], uri="/metrics/", api=True)],
            )
            lines += block(
                "^~ /api/metrics/",
                [*_PRIVATE_METRICS_ACL, *proxy(config["API_UPSTREAM"], uri="/metrics/", api=True)],
            )
            lines += block("^~ /api/", proxy(config["API_UPSTREAM"], uri="/", api=True))
            lines += block(f"^~ {config.admin_path}/", proxy(config["API_UPSTREAM"]))
        lines += backend_assets(config)
        lines += block("/", [f"root {root};", *SPA_SECURITY_HEADERS, "try_files $uri $uri/ /index.html;"])
        return "\n".join(lines).rstrip() + "\n"

    def ask(self, wizard, values, probe):
        previous = ""
        if wizard.existing.get("FRONTEND_TARGET") == self.name:
            previous = wizard.existing.get("FRONTEND_ROOT", "")
        default = (
            probe.site(values["FRONTEND_URL"]).get("root")
            or previous
            or wizard.provider_default(values, "site_root")
            or f"{values['DEPLOY_ROOT']}/frontend"
        )
        values["FRONTEND_ROOT"] = wizard.path("前端网站目录（面板中该站点的根目录）", default)
        wizard.site_file(values, "NGINX_SITE_FILE", values["FRONTEND_URL"], probe)

    def checklist(self, values):
        host = values["FRONTEND_URL"].split("://", 1)[-1]
        if values.get("NGINX_PROVIDER", "none") == "none":
            return [
                f"为 {host} 配置 Nginx：网站目录 {values['FRONTEND_ROOT']}，"
                f"内容见 deploy.sh plan 输出的“前端站点”配置"
            ]
        return [
            f"在面板创建静态站点 {host}，网站目录 {values['FRONTEND_ROOT']}，并申请 SSL 证书；"
            "伪静态由 Deploy 接管，不要另配反向代理"
        ]


PLUGIN = StaticTarget()
