"""Docker frontend: an Nginx image serves the release directory and proxies /api."""

import shutil
import tempfile
from pathlib import Path

from ..common import DeployError
from ..nginx import _PRIVATE_METRICS_ACL, block, header, proxy
from ..validate import validate_bind, validate_port, validate_repository
from ._filesystem import FilesystemTarget


class DockerTarget(FilesystemTarget):
    name = "docker"
    module = "frontend-docker"
    title = "Docker（前端镜像自带 Nginx）"
    files = (
        "Deploy/lib/targets/docker.py",
        "Deploy/compose.frontend.yml",
        "Deploy/nginx/default.conf.template",
        "Frontend/Dockerfile",
        "Frontend/Dockerfile.dockerignore",
        "Frontend/tests/nginx.test.mjs",
        "Deploy/tests/test_docker_frontend.py",
    )
    package_scripts = ("test:nginx",)
    defaults = {
        "FRONTEND_PORT": "8080",
        "FRONTEND_BIND_ADDRESS": "127.0.0.1",
        "FRONTEND_IMAGE_REPOSITORY": (
            "registry.cn-hangzhou.aliyuncs.com/your-org/apptemplate-frontend"
        ),
    }
    builds_image = True
    serves_nginx_site = True

    def configure(self, config, explicit):
        if "API_UPSTREAM" not in explicit:
            config.values["API_UPSTREAM"] = "127.0.0.1:9" if config.api_absolute else "backend:8000"
        if config.environment == "test" and "FRONTEND_PORT" not in explicit:
            config.values["FRONTEND_PORT"] = "18081"

    def validate(self, config):
        if config["FRONTEND_TARGET"] != self.name:
            return
        config.values["FRONTEND_PORT"] = validate_port(config["FRONTEND_PORT"], "FRONTEND_PORT")
        validate_bind(config["FRONTEND_BIND_ADDRESS"], "FRONTEND_BIND_ADDRESS")
        validate_repository(config["FRONTEND_IMAGE_REPOSITORY"], "FRONTEND_IMAGE_REPOSITORY")

    def preflight(self, config, component):
        if config.nginx_managed and not config["FRONTEND_URL"]:
            raise DeployError("Set FRONTEND_URL to the panel domain that proxies the container")

    def origin(self, config):
        return config["FRONTEND_URL"] or f"http://127.0.0.1:{config['FRONTEND_PORT']}"

    def compose_files(self):
        return ("compose.frontend.yml",)

    def apply(self, deployer, state):
        deployer.ensure_image(state, "frontend")
        deployer.compose(state, ["up", "-d", "--no-deps", "frontend"])

    def withdraw(self, deployer, attempted, previous):
        if previous.get("frontend", {}).get("config", {}).get("FRONTEND_TARGET") != self.name:
            deployer.compose(attempted, ["stop", "frontend"])

    def after_backend(self, deployer, state):
        # The container resolves the backend through Docker DNS; reload after recreation.
        deployer.compose(state, ["exec", "-T", "frontend", "nginx", "-s", "reload"], check=False)

    def image_context(self, root, artifact, contexts):
        context = Path(
            contexts.enter_context(tempfile.TemporaryDirectory(prefix="apptemplate-frontend-"))
        )
        (context / "Frontend").mkdir()
        (context / "Deploy/nginx").mkdir(parents=True)
        shutil.copytree(artifact, context / "Frontend/dist")
        shutil.copy2(root / "Frontend/Dockerfile", context / "Frontend/Dockerfile")
        shutil.copy2(
            root / "Deploy/nginx/default.conf.template",
            context / "Deploy/nginx/default.conf.template",
        )
        return context

    def nginx_site(self, config):
        upstream = f"127.0.0.1:{config['FRONTEND_PORT']}"
        lines = header(config, f"Docker 前端 {config['FRONTEND_URL']} → {upstream}")
        # 面板入口层先阻断公网访问 /metrics（容器内看到的 $remote_addr 为 Docker 网桥 IP，会落入内网白名单）
        lines += block("= /metrics", [*_PRIVATE_METRICS_ACL, *proxy(upstream, api=True)])
        lines += block("^~ /metrics/", [*_PRIVATE_METRICS_ACL, *proxy(upstream, api=True)])
        # ^~ keeps panel regex locations (static file expiry rules) from serving these paths.
        for selector in ("^~ /releases/", "^~ /static/", "^~ /media/"):
            lines += block(selector, proxy(upstream))
        if not config.api_absolute:
            lines += block("= /api/metrics", [*_PRIVATE_METRICS_ACL, *proxy(upstream, api=True)])
            lines += block("^~ /api/metrics/", [*_PRIVATE_METRICS_ACL, *proxy(upstream, api=True)])
            lines += block("^~ /api/", proxy(upstream, api=True))
            lines += block(f"^~ {config.admin_path}/", proxy(upstream))
        lines += block("/", proxy(upstream))
        return "\n".join(lines).rstrip() + "\n"

    def ask(self, wizard, values, probe):
        port = "18081" if wizard.environment == "test" else "8080"
        managed = values["NGINX_PROVIDER"] != "none"
        values["FRONTEND_PORT"] = wizard.text(
            "前端容器映射到服务器的端口",
            values.get("FRONTEND_PORT") or (port if managed else "80"),
            validate=lambda value: validate_port(value, "端口"),
        )
        # Behind a panel the container only needs loopback; without one it is the public entry.
        values["FRONTEND_BIND_ADDRESS"] = "127.0.0.1" if managed else "0.0.0.0"  # nosec B104
        values["FRONTEND_IMAGE_REPOSITORY"] = wizard.text(
            "前端镜像仓库路径",
            values.get("FRONTEND_IMAGE_REPOSITORY") or self.defaults["FRONTEND_IMAGE_REPOSITORY"],
            validate=lambda value: validate_repository(value, "镜像仓库"),
        )
        values["FRONTEND_ROOT"] = f"{values['DEPLOY_ROOT']}/frontend"
        wizard.site_file(values, "NGINX_SITE_FILE", values["FRONTEND_URL"], probe)

    def checklist(self, values):
        host = values["FRONTEND_URL"].split("://", 1)[-1]
        if values.get("NGINX_PROVIDER", "none") == "none":
            return [
                f"前端容器直接监听 {values['FRONTEND_BIND_ADDRESS']}:{values['FRONTEND_PORT']}；"
                "如需 HTTPS，请在入口网关或负载均衡上配置证书"
            ]
        return [
            f"在面板创建站点 {host} 并申请 SSL 证书；伪静态由 Deploy 接管，"
            f"会把请求转发到 127.0.0.1:{values['FRONTEND_PORT']}，不要另配反向代理"
        ]


PLUGIN = DockerTarget()
