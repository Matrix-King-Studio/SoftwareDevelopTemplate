"""Interactive setup for the test and prod deployment configuration (deploy.sh init)."""

import getpass
import json
import re
import secrets
import shutil
import tempfile
from pathlib import Path

from .common import (
    ROOT,
    DeployError,
    atomic_write,
    env_value,
    local_path,
    read_env,
    render_env,
    run,
)
from .config import CORE_DEFAULTS, CORE_LOCAL, CORE_SECRETS, DERIVED, load_config
from .nginx import PROVIDERS
from .registry import MINIPROGRAM, SERVICES, TARGETS
from .transport import run_python
from .validate import url_host, url_origin, validate_path, validate_port, validate_url

CONFIG_DIR = ROOT / "Deploy/config"
TITLES = {"test": "测试环境", "prod": "生产环境"}
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*\Z")
USER = re.compile(r"[a-zA-Z_][a-zA-Z0-9_-]*\Z")
DEFAULT_REPOSITORY = CORE_DEFAULTS["BACKEND_IMAGE_REPOSITORY"]
SECTIONS = (
    (
        "服务器与 SSH",
        (
            "REMOTE_HOST",
            "REMOTE_USER",
            "SSH_PORT",
            "SSH_KEY_FILE",
            "SSH_KNOWN_HOSTS_FILE",
            "DEPLOY_ROOT",
        ),
    ),
    (
        "域名与 Nginx：面板负责域名和证书，Deploy 接管站点的伪静态引入文件",
        (
            "FRONTEND_URL",
            "API_BASE_URL",
            "NGINX_PROVIDER",
            "NGINX_SITE_FILE",
            "NGINX_API_SITE_FILE",
            "NGINX_TEST_COMMAND",
            "NGINX_RELOAD_COMMAND",
            "NGINX_PATH_MAP",
        ),
    ),
    (
        "前端",
        (
            "FRONTEND_TARGET",
            "FRONTEND_ROOT",
            "FRONTEND_PORT",
            "FRONTEND_BIND_ADDRESS",
            "FRONTEND_IMAGE_REPOSITORY",
            "CDN_API_PROXY",
            "COS_BUCKET",
            "COS_REGION",
            "COS_SECRET_ID",
            "COS_SECRET_KEY",
            "OSS_BUCKET",
            "OSS_REGION",
            "OSS_INTERNAL",
            "OSS_ACCESS_KEY_ID",
            "OSS_ACCESS_KEY_SECRET",
        ),
    ),
    (
        "后端与镜像",
        (
            "BACKEND_PORT",
            "BACKEND_BIND_ADDRESS",
            "REGISTRY",
            "BACKEND_IMAGE_REPOSITORY",
            "IMAGE_PLATFORM",
            "REGISTRY_USERNAME",
            "REGISTRY_PASSWORD",
        ),
    ),
    (
        "MySQL 与 Redis：连接信息在 backend.env",
        ("MYSQL_MODE", "MYSQL_IMAGE", "REDIS_MODE", "REDIS_IMAGE"),
    ),
    (
        "微信小程序：推送 mp-<环境>-v<版本号> 标签时上传",
        (
            "MP_ENABLED",
            "MP_PROJECT_DIR",
            "MP_APPID",
            "MP_ROBOT",
            "MP_API_BASE_URL",
            "MP_BUILD_MODE",
            "MP_PRIVATE_KEY_FILE",
        ),
    ),
    ("发布", ("RETAIN_RELEASES", "HEALTH_TIMEOUT", "MIGRATION_ROLLBACK_SAFE")),
)


class Console:
    def __init__(self, reader=input, secret_reader=getpass.getpass, writer=print):
        self.reader = reader
        self.secret_reader = secret_reader
        self.writer = writer

    def say(self, text=""):
        self.writer(text)

    def ask(self, label, default=""):
        suffix = f" [{default}]" if default else ""
        return self.reader(f"{label}{suffix}: ").strip() or default

    def ask_secret(self, label):
        return self.secret_reader(f"{label}: ").strip()


class Probe:
    """Read-only facts about the server; empty when the user skips detection."""

    def __init__(self, data=None):
        self.data = data or {}

    def site(self, url):
        return self.data.get("sites", {}).get(url_host(url), {}) if url else {}

    def provider(self):
        if self.data.get("bt"):
            return "bt"
        return "1panel" if self.data.get("onepanel") else None

    def openresty(self):
        return (self.data.get("onepanel") or [{}])[0]


class Wizard:
    """Prompt helpers for one environment; target and service modules use them too."""

    def __init__(self, console, environment, existing=None):
        self.console = console
        self.environment = environment
        self.existing = existing or {}
        self.context = {}

    def note(self, text):
        self.console.say(f"  {text}")

    def text(self, label, default="", *, validate=None, required=True):
        while True:
            value = self.console.ask(label, default)
            if not value:
                if not required:
                    return ""
                self.note("此项必填。")
                continue
            try:
                result = validate(value) if validate else value
                return value if result is None else result
            except DeployError as exc:
                self.note(str(exc))

    def secret(self, label, existing="", *, generate=None, required=True):
        hint = "（回车保留已有值）" if existing else ""
        while True:
            value = self.console.ask_secret(f"{label}{hint}")
            if value:
                return value
            if existing:
                return existing
            if generate:
                self.note("已自动生成。")
                return generate()
            if not required:
                return ""
            self.note("此项必填。")

    def choice(self, label, options, default=None):
        self.console.say(label)
        for index, (_, title) in enumerate(options, 1):
            self.console.say(f"  {index}) {title}")
        default_index = next(
            (str(index) for index, (value, _) in enumerate(options, 1) if value == default), "1"
        )
        while True:
            answer = self.console.ask("  请输入编号", default_index)
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                return options[int(answer) - 1][0]
            self.note("请输入列表中的编号。")

    def confirm(self, label, default=False):
        hint = "Y/n" if default else "y/N"
        while True:
            answer = self.console.ask(f"{label} ({hint})").lower()
            if not answer:
                return default
            if answer in ("y", "yes", "是"):
                return True
            if answer in ("n", "no", "否"):
                return False
            self.note("请输入 y 或 n。")

    def path(self, label, default):
        return self.text(label, default, validate=lambda value: validate_path(value, "路径"))

    def provider_default(self, values, key, site=None):
        template = PROVIDERS.get(values.get("NGINX_PROVIDER", "none"), {}).get(key, "")
        if not template:
            return ""
        return template.format(
            site=site or url_host(values.get("FRONTEND_URL", "")),
            www=self.context.get("www", PROVIDERS["1panel"]["www"]),
            container=self.context.get("container", "1Panel-openresty"),
        )

    def site_file(self, values, key, url, probe):
        """Ask for the panel include file that Deploy owns for the site of ``url``."""
        if values.get("NGINX_PROVIDER", "none") == "none":
            values.pop(key, None)
            return
        site = url_host(url)
        detected = probe.site(url).get("include")
        default = (
            detected or self.existing.get(key) or self.provider_default(values, "site_file", site)
        )

        def validate(value):
            path = validate_path(value, "引入文件")
            if not path.endswith(".conf"):
                raise DeployError("引入文件必须以 .conf 结尾")
            return path

        values[key] = self.text(
            f"Deploy 接管的 {site} 伪静态（rewrite）文件", default, validate=validate
        )
        if not detected and probe.data:
            self.note(f"服务器上暂未找到 {site} 的站点配置，请先在面板中创建该站点。")


def check_host(value):
    if not HOST.fullmatch(value):
        raise DeployError("请输入 IP 或域名，不含协议和路径")
    return value


def check_user(value):
    if not USER.fullmatch(value):
        raise DeployError("用户名只能包含字母、数字、下划线和连字符")
    return value


def check_url(value):
    url = validate_url(value, "地址")
    if url_origin(url) != url:
        raise DeployError("请输入站点根地址，例如 https://app.example.com")
    return url


def check_api(value):
    url = validate_url(value, "API 地址")
    if url.startswith("http://"):
        raise DeployError("API 域名请使用 https://")
    return url


def known_host_entries(path, target):
    if not Path(path).is_file():
        return []
    result = run(["ssh-keygen", "-F", target, "-f", str(path)], check=False)
    return [line for line in result.stdout.splitlines() if line and not line.startswith("#")]


def fingerprints(entries):
    with tempfile.NamedTemporaryFile("w", suffix=".known_hosts") as stream:
        stream.write("\n".join(entries) + "\n")
        stream.flush()
        result = run(["ssh-keygen", "-lf", stream.name], check=False)
    return [line for line in result.stdout.splitlines() if line]


def setup_known_hosts(wizard, values):
    """Pin the server host key in Deploy/config/<env>.known_hosts after the user verifies it."""
    host, port = values["REMOTE_HOST"], values["SSH_PORT"]
    target = host if port == "22" else f"[{host}]:{port}"
    path = CONFIG_DIR / f"{wizard.environment}.known_hosts"
    relative = f"Deploy/config/{wizard.environment}.known_hosts"
    for source, prompt in (
        (path, "继续使用上次核对过的服务器指纹？"),
        (Path.home() / ".ssh/known_hosts", "使用 ~/.ssh/known_hosts 中已信任的记录？"),
    ):
        entries = known_host_entries(source, target)
        if entries:
            wizard.console.say(f"已有 {target} 的主机指纹：")
            for line in fingerprints(entries):
                wizard.note(line)
            if wizard.confirm(prompt, True):
                if source != path:
                    atomic_write(path, "\n".join(entries) + "\n")
                return relative
    result = run(["ssh-keyscan", "-T", "10", "-p", port, host], check=False)
    entries = [line for line in result.stdout.splitlines() if line and not line.startswith("#")]
    if not entries:
        wizard.note("无法读取服务器主机密钥（ssh-keyscan 失败），请检查地址、端口和安全组。")
        if wizard.confirm("暂时跳过（之后需手动把指纹加入 known_hosts）？", False):
            return "~/.ssh/known_hosts"
        raise DeployError("服务器主机密钥未核对")
    wizard.console.say(f"服务器 {target} 返回的主机指纹：")
    for line in fingerprints(entries):
        wizard.note(line)
    wizard.note(
        "请在云控制台的远程终端运行 ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub 核对。"
    )
    if not wizard.confirm("指纹与服务器一致？", False):
        raise DeployError("服务器主机指纹未确认，已停止")
    atomic_write(path, "\n".join(entries) + "\n")
    return relative


def default_ssh_key():
    for name in ("id_ed25519", "id_ecdsa", "id_rsa"):
        if (Path.home() / ".ssh" / name).is_file():
            return f"~/.ssh/{name}"
    return ""


def check_key_file(value):
    if not local_path(value).is_file():
        raise DeployError(f"文件不存在：{value}")
    return value


def ssh_values(values):
    return {
        key: values.get(key, "")
        for key in (
            "REMOTE_HOST",
            "REMOTE_USER",
            "SSH_PORT",
            "SSH_KEY_FILE",
            "SSH_KNOWN_HOSTS_FILE",
        )
    }


def version_tuple(text):
    return tuple(int(part) for part in re.findall(r"\d+", text or "")[:3])


def run_probe(wizard, values):
    domains = [
        url_host(url)
        for url in (values.get("FRONTEND_URL"), values.get("API_BASE_URL"))
        if url and url != "/api"
    ]
    source = (ROOT / "Deploy/lib/probe.py").read_text()
    try:
        data = json.loads(run_python(ssh_values(values), source, domains))
    except (DeployError, ValueError) as exc:
        wizard.note(f"检测失败：{exc}")
        return Probe()
    say = wizard.note
    wizard.console.say("服务器检测结果：")
    compose = data.get("compose")
    say(f"登录用户 {data.get('user')}，Python {data.get('python')}")
    if not data.get("docker"):
        say("未检测到可用的 Docker（或当前用户无权访问 Docker），请先安装 Docker 与 Compose 插件。")
    elif version_tuple(compose) < (2, 30):
        say(
            f"Docker {data['docker']}，Compose {compose or '未安装'}："
            "需要 Compose 2.30 或更新版本。"
        )
    else:
        say(f"Docker {data['docker']}，Compose {compose}")
    if data.get("bt"):
        say("检测到宝塔面板")
    for item in data.get("onepanel", []):
        say(f"检测到 1Panel OpenResty 容器 {item['container']}，网站目录 {item.get('www')}")
    for domain in domains:
        site = data.get("sites", {}).get(domain)
        if site:
            say(f"站点 {domain}：{site['config']}，伪静态文件 {site.get('include') or '未找到'}")
        else:
            say(f"站点 {domain}：未找到，部署前请在面板中创建并申请证书")
    return Probe(data)


def ask_nginx(wizard, values, probe):
    options = [(key, PROVIDERS[key]["title"]) for key in ("bt", "1panel", "custom", "none")]
    default = wizard.existing.get("NGINX_PROVIDER") or probe.provider() or "bt"
    provider = values["NGINX_PROVIDER"] = wizard.choice("服务器上的 Nginx：", options, default)
    for key in ("NGINX_TEST_COMMAND", "NGINX_RELOAD_COMMAND", "NGINX_PATH_MAP"):
        values.pop(key, None)
    if provider == "none":
        wizard.note("Deploy 不修改服务器 Nginx；deploy.sh plan 会输出需要手动配置的内容。")
        return
    if provider == "1panel":
        detected = probe.openresty()
        wizard.context["container"] = wizard.text(
            "OpenResty 容器名称", detected.get("container") or "1Panel-openresty"
        )
        www = detected.get("www") or wizard.context.get("www") or PROVIDERS["1panel"]["www"]
        wizard.context["www"] = wizard.path(
            "OpenResty 网站目录在服务器上的路径（容器内 /www）", www
        )
        values["NGINX_PATH_MAP"] = f"{wizard.context['www']}=/www"
    commands = {
        "NGINX_TEST_COMMAND": ("Nginx 配置检查命令", "test", "nginx -t"),
        "NGINX_RELOAD_COMMAND": ("Nginx 重载命令", "reload", "nginx -s reload"),
    }
    for key, (label, field, fallback) in commands.items():
        default = (
            (wizard.existing.get(key) if provider == wizard.existing.get("NGINX_PROVIDER") else "")
            or wizard.provider_default(values, field)
            or fallback
        )
        values[key] = wizard.text(label, default)
    if provider == "custom":
        mapping = wizard.text(
            "Nginx 在容器中运行时填写 宿主机目录=容器内目录（否则直接回车）",
            wizard.existing.get("NGINX_PATH_MAP", ""),
            required=False,
        )
        if mapping:
            values["NGINX_PATH_MAP"] = mapping


def ask_external_mysql(wizard, backend):
    host = wizard.text(
        "MySQL 地址（同一台服务器上的 MySQL 填 host.docker.internal）",
        backend.get("MYSQL_HOST") or "host.docker.internal",
        validate=check_host,
    )
    if host in ("127.0.0.1", "localhost") and wizard.confirm(
        "容器里的 127.0.0.1 指向容器自身，改用 host.docker.internal 访问宿主机？", True
    ):
        host = "host.docker.internal"
    backend["MYSQL_HOST"] = host
    backend["MYSQL_PORT"] = wizard.text(
        "MySQL 端口",
        backend.get("MYSQL_PORT") or "3306",
        validate=lambda v: validate_port(v, "端口"),
    )
    backend["MYSQL_NAME"] = wizard.text(
        "数据库名", backend.get("MYSQL_NAME") or f"apptemplate_{wizard.environment}"
    )
    backend["MYSQL_USER"] = wizard.text("数据库账号", backend.get("MYSQL_USER", ""))
    backend["MYSQL_PASSWORD"] = wizard.secret("数据库密码", backend.get("MYSQL_PASSWORD", ""))
    backend["MYSQL_ROOT_PASSWORD"] = ""


def ask_external_redis(wizard, backend):
    host = wizard.text(
        "Redis 地址（同一台服务器上的 Redis 填 host.docker.internal）",
        backend.get("REDIS_HOST") or "host.docker.internal",
        validate=check_host,
    )
    if host in ("127.0.0.1", "localhost") and wizard.confirm(
        "容器里的 127.0.0.1 指向容器自身，改用 host.docker.internal 访问宿主机？", True
    ):
        host = "host.docker.internal"
    backend["REDIS_HOST"] = host
    backend["REDIS_PORT"] = wizard.text(
        "Redis 端口",
        backend.get("REDIS_PORT") or "6379",
        validate=lambda v: validate_port(v, "端口"),
    )
    default_db = "1" if wizard.environment == "test" else "0"
    backend["REDIS_DB"] = wizard.text("Redis DB 编号", backend.get("REDIS_DB") or default_db)
    backend["REDIS_PASSWORD"] = wizard.secret(
        "Redis 密码（无密码直接回车）", backend.get("REDIS_PASSWORD", ""), required=False
    )


def ask_service(wizard, values, backend, name, ask_external):
    key = f"{name.upper()}_MODE"
    options = [("external", "外部服务：通过 IP 或域名连接已有的服务")]
    if name in SERVICES:
        options.append(("docker", SERVICES[name].title))
    default = values.get(key) if values.get(key) in dict(options) else "external"
    mode = values[key] = wizard.choice(
        f"{'MySQL' if name == 'mysql' else 'Redis'}：", options, default
    )
    if mode == "docker":
        SERVICES[name].ask(wizard, values, backend)
    else:
        ask_external(wizard, backend)


def derive_backend(values, backend, environment):
    """Fill hosts, origins and cache isolation from the chosen domains."""
    frontend = values.get("FRONTEND_URL", "")
    api = values.get("API_BASE_URL", "/api")
    hosts, origins = [], []
    for url in (frontend, api if api != "/api" else ""):
        if url:
            hosts.append(url_host(url))
            origins.append(url_origin(url))
    if values.get("MP_ENABLED") == "true" and values.get("MP_API_BASE_URL"):
        hosts.append(url_host(values["MP_API_BASE_URL"]))
    hosts.append("127.0.0.1")
    backend["ALLOWED_HOSTS"] = ",".join(dict.fromkeys(host for host in hosts if host))
    backend["HEALTHCHECK_HOST"] = "127.0.0.1"
    backend["CSRF_TRUSTED_ORIGINS"] = ",".join(dict.fromkeys(origins))
    backend["CORS_ORIGIN_ALLOW_ALL"] = "false"
    backend["CORS_ALLOW_CREDENTIALS"] = "false"
    separate = api != "/api" and frontend and url_origin(api) != url_origin(frontend)
    backend["CORS_ALLOWED_ORIGINS"] = url_origin(frontend) if separate else ""
    backend["REDIS_KEY_PREFIX"] = f"apptemplate-{environment}"
    # 拓扑推导反向代理层数：面板 Nginx -> Docker 前端容器 Nginx -> Gunicorn 为 2 层，其余反代场景为 1 层
    has_panel_nginx = values.get("NGINX_PROVIDER", "none") != "none"
    is_docker_frontend = values.get("FRONTEND_TARGET") == "docker"
    backend["DRF_NUM_PROXIES"] = "2" if (has_panel_nginx and is_docker_frontend and not separate) else "1"
    # 确保 JWT_SECRET_KEY 与 SECRET_KEY 保持独立强随机密钥
    if not backend.get("JWT_SECRET_KEY") or backend.get("JWT_SECRET_KEY") == backend.get("SECRET_KEY"):
        backend["JWT_SECRET_KEY"] = secrets.token_urlsafe(50)


def configure_environment(console, environment):
    existing = read_env(CONFIG_DIR / f"{environment}.env")
    answers = read_env(CONFIG_DIR / f"{environment}.backend.env", strip_quotes=False)
    wizard = Wizard(console, environment, existing)
    values = dict(existing)
    backend = dict(answers)
    console.say()
    console.say(f"==== {TITLES.get(environment, environment)}（{environment}）====")

    console.say("[1/7] 服务器")
    values["REMOTE_HOST"] = wizard.text(
        "服务器地址（公网 IP 或域名）", values.get("REMOTE_HOST", ""), validate=check_host
    )
    values["REMOTE_USER"] = wizard.text(
        "SSH 用户", values.get("REMOTE_USER") or "root", validate=check_user
    )
    values["SSH_PORT"] = wizard.text(
        "SSH 端口", values.get("SSH_PORT") or "22", validate=lambda v: validate_port(v, "端口")
    )
    values["SSH_KEY_FILE"] = wizard.text(
        "SSH 私钥文件", values.get("SSH_KEY_FILE") or default_ssh_key(), validate=check_key_file
    )
    values["SSH_KNOWN_HOSTS_FILE"] = setup_known_hosts(wizard, values)

    console.say("[2/7] 前端与域名")
    options = [(name, target.title) for name, target in TARGETS.items()]
    current = values.get("FRONTEND_TARGET") if values.get("FRONTEND_TARGET") in TARGETS else None
    values["FRONTEND_TARGET"] = wizard.choice("前端部署方式：", options, current)
    target = TARGETS[values["FRONTEND_TARGET"]]
    values["FRONTEND_URL"] = wizard.text(
        "前端访问地址（例如 https://app.example.com）",
        values.get("FRONTEND_URL", ""),
        validate=check_url,
    )
    storage = not target.serves_nginx_site
    same = "同域 /api（CDN 已把 /api 转发到后端）" if storage else "同域 /api（Nginx 转发到后端）"
    api_default = (
        "same" if values.get("API_BASE_URL", "/api" if not storage else "") == "/api" else "domain"
    )
    mode = wizard.choice(
        "浏览器访问 API 的方式：", [("same", same), ("domain", "独立 API 域名")], api_default
    )
    if mode == "same":
        values["API_BASE_URL"] = "/api"
    else:
        previous = values.get("API_BASE_URL", "")
        values["API_BASE_URL"] = wizard.text(
            "API 地址（例如 https://api.example.com）",
            previous if previous != "/api" else "",
            validate=check_api,
        )

    probe = Probe()
    if wizard.confirm("现在通过 SSH 只读检测服务器（Docker、面板和站点配置）？", True):
        probe = run_probe(wizard, values)

    console.say("[3/7] 域名与 Nginx")
    ask_nginx(wizard, values, probe)
    if values["NGINX_PROVIDER"] == "1panel":
        root_default = f"{wizard.context['www']}/apptemplate/{environment}"
    else:
        root_default = f"/srv/apptemplate/{environment}"
    values["DEPLOY_ROOT"] = wizard.path(
        "服务器部署目录（保存 backend.env、发布记录、static 与 media）",
        existing.get("DEPLOY_ROOT") or root_default,
    )
    if values["NGINX_PROVIDER"] == "1panel":
        wizard.note("1Panel 的 OpenResty 只能读取网站目录，static/media 需要放在该目录下。")
    for key in ("NGINX_SITE_FILE", "NGINX_API_SITE_FILE"):
        values.pop(key, None)
    target.ask(wizard, values, probe)
    if values["API_BASE_URL"] != "/api" and values["NGINX_PROVIDER"] != "none":
        api_host = url_host(values["API_BASE_URL"])
        if wizard.confirm(f"API 域名 {api_host} 也由本服务器的面板 Nginx 代理？", True):
            wizard.site_file(values, "NGINX_API_SITE_FILE", values["API_BASE_URL"], probe)

    console.say("[4/7] 后端与镜像")
    values["BACKEND_PORT"] = wizard.text(
        "后端容器映射到服务器的端口（只监听 127.0.0.1，由 Nginx 转发）",
        values.get("BACKEND_PORT") or ("18080" if environment == "test" else "8000"),
        validate=lambda v: validate_port(v, "端口"),
    )
    values["REGISTRY"] = wizard.text(
        "镜像仓库地址", values.get("REGISTRY") or CORE_DEFAULTS["REGISTRY"]
    )
    values["BACKEND_IMAGE_REPOSITORY"] = wizard.text(
        "后端镜像仓库路径", values.get("BACKEND_IMAGE_REPOSITORY") or DEFAULT_REPOSITORY
    )
    values["IMAGE_PLATFORM"] = wizard.choice(
        "服务器 CPU 架构：",
        [("linux/amd64", "x86_64（linux/amd64）"), ("linux/arm64", "ARM64（linux/arm64）")],
        values.get("IMAGE_PLATFORM") or "linux/amd64",
    )
    if wizard.confirm(
        "填写镜像仓库账号？（GitHub Actions 必须填写；本机可改用 docker login）", True
    ):
        values["REGISTRY_USERNAME"] = wizard.text("仓库用户名", values.get("REGISTRY_USERNAME", ""))
        values["REGISTRY_PASSWORD"] = wizard.secret("仓库密码", values.get("REGISTRY_PASSWORD", ""))
    else:
        values.pop("REGISTRY_USERNAME", None)
        values.pop("REGISTRY_PASSWORD", None)

    console.say("[5/7] MySQL 与 Redis")
    ask_service(wizard, values, backend, "mysql", ask_external_mysql)
    ask_service(wizard, values, backend, "redis", ask_external_redis)

    console.say("[6/7] Django")
    backend["SECRET_KEY"] = wizard.secret(
        "Django SECRET_KEY（回车自动生成）",
        backend.get("SECRET_KEY", ""),
        generate=lambda: secrets.token_urlsafe(50),
    )

    console.say("[7/7] 微信小程序")
    if MINIPROGRAM:
        MINIPROGRAM.ask(wizard, values, backend)
    else:
        wizard.note("小程序模块已删除，跳过。")
    derive_backend(values, backend, environment)
    return relevant(values), backend


def relevant(values):
    """Keep core keys and the keys of the modules this environment uses."""
    keys = set(CORE_DEFAULTS) | set(CORE_SECRETS) | set(CORE_LOCAL) | set(DERIVED)
    target = TARGETS[values["FRONTEND_TARGET"]]
    keys |= set(target.defaults) | set(target.secrets)
    for service in SERVICES.values():
        if values.get(service.mode_key) == "docker":
            keys |= set(service.defaults)
    if MINIPROGRAM:
        keys.add("MP_ENABLED")
        if values.get("MP_ENABLED") == "true":
            keys |= set(MINIPROGRAM.defaults) | set(MINIPROGRAM.local_keys)
    return {key: value for key, value in values.items() if key in keys and value}


def render_deploy_config(environment, values):
    sections, written = [], set()
    for comment, keys in SECTIONS:
        items = [(key, values[key]) for key in keys if key in values]
        written.update(key for key, _ in items)
        sections.append((comment, items))
    sections.append(("其他", [(key, value) for key, value in values.items() if key not in written]))
    header = (
        f"AppTemplate {TITLES.get(environment, environment)}部署配置，由 deploy.sh init 生成。",
        "包含凭据：不要提交 Git；GitHub Actions 通过 Secrets 使用同一份内容。",
        "值按字面读取，不执行变量展开；可手动修改后运行 deploy.sh plan 检查。",
    )
    return render_env(sections, header=header)


def render_backend_env(environment, backend):
    """Use Backend/.env.<env>.example as the layout so new backend settings keep their notes."""
    gunicorn = "test" if environment == "test" else "prod"
    template = ROOT / f"Backend/.env.{gunicorn}.example"
    lines = [
        "# 后端运行配置，由 deploy.sh init 生成；服务器路径 DEPLOY_ROOT/backend.env，权限 600。",
        "# Compose raw 格式：值按字面读取，不加引号，不写行内注释。",
    ]
    written = set()
    body = template.read_text().splitlines() if template.is_file() else []
    # The template's leading comment describes local .env files; replace it with the header above.
    while body and body[0].lstrip().startswith("#"):
        body.pop(0)
    for raw in body:
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in backend:
                lines.append(f"{key}={env_value(backend[key], raw=True)}")
                written.add(key)
            continue
        lines.append(raw)
    extra = [key for key in backend if key not in written]
    if extra:
        lines += ["", "# 向导补充的配置"]
        lines += [f"{key}={env_value(backend[key], raw=True)}" for key in extra]
    return "\n".join(lines).rstrip() + "\n"


def template_defaults(environment):
    gunicorn = "test" if environment == "test" else "prod"
    template = ROOT / f"Backend/.env.{gunicorn}.example"
    return read_env(template, strip_quotes=False) if template.is_file() else {}


def write_environment(environment, values, backend):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config_path = CONFIG_DIR / f"{environment}.env"
    backend_path = CONFIG_DIR / f"{environment}.backend.env"
    asked = set(backend)
    # Template values only fill keys the wizard does not ask; placeholders never survive.
    merged = {
        **{key: value for key, value in template_defaults(environment).items() if key not in asked},
        **backend,
    }
    atomic_write(config_path, render_deploy_config(environment, values), 0o600)
    atomic_write(backend_path, render_backend_env(environment, merged), 0o600)
    return config_path, backend_path


def checklist(environment, values):
    items = []
    hosts = (
        [url_host(values["FRONTEND_URL"])]
        if TARGETS[values["FRONTEND_TARGET"]].serves_nginx_site
        else []
    )
    if values.get("NGINX_API_SITE_FILE"):
        hosts.append(url_host(values["API_BASE_URL"]))
    if hosts:
        items.append(f"DNS：把 {'、'.join(hosts)} 解析到 {values['REMOTE_HOST']}")
    items += TARGETS[values["FRONTEND_TARGET"]].checklist(values)
    if values.get("NGINX_API_SITE_FILE"):
        api_host = url_host(values["API_BASE_URL"])
        items.append(f"在面板创建站点 {api_host} 并申请 SSL 证书；伪静态由 Deploy 接管")
    elif values.get("API_BASE_URL", "/api") != "/api":
        items.append(
            f"API 域名 {values['API_BASE_URL']} 需要自行转发到服务器 "
            f"127.0.0.1:{values['BACKEND_PORT']}"
        )
    external = [
        label
        for key, label in (("MYSQL_MODE", "MySQL"), ("REDIS_MODE", "Redis"))
        if values.get(key) != "docker"
    ]
    if external:
        items.append(
            f"{'、'.join(external)} 需允许后端容器连接：同机服务要监听 Docker 网桥地址、"
            "账号允许来自 172.16.0.0/12，并放行防火墙；其他主机上的服务要允许本服务器 IP"
        )
    if MINIPROGRAM and values.get("MP_ENABLED") == "true":
        items += MINIPROGRAM.checklist(values, environment)
    return items


def post_actions(console, environments):
    from .cli import read_backend_env, remote_action
    from .github import gh_ready, run_secrets
    from .prune import apply_prune, environment_configs, plan_prune, print_plan

    wizard = Wizard(console, "")
    console.say()
    console.say("==== 后续操作（均可跳过，以后用对应命令单独执行）====")
    for environment in environments:
        config = load_config(ROOT, environment, CONFIG_DIR / f"{environment}.env")
        prompt = (
            f"把 {environment}.backend.env 上传到服务器 {config['REMOTE_HOST']}:"
            f"{config['BACKEND_ENV_FILE']}（覆盖已有文件，旧文件备份在 .deploy-state）？"
        )
        if wizard.confirm(prompt, False):
            try:
                config.preflight("backend")
                path = CONFIG_DIR / f"{environment}.backend.env"
                remote_action(config, "sync-env", "backend", backend_env=read_backend_env(path))
                console.say("  已上传。")
            except DeployError as exc:
                console.say(f"  上传失败：{exc}")
    ready, reason = gh_ready()
    if ready:
        for environment in environments:
            if wizard.confirm(
                f"把 {environment} 的部署配置写入 GitHub Secrets（供 Actions 自动部署）？", False
            ):
                try:
                    path = CONFIG_DIR / f"{environment}.env"
                    run_secrets(load_config(ROOT, environment, path), console, config_path=path)
                except DeployError as exc:
                    console.say(f"  写入失败：{exc}")
    else:
        console.say(f"跳过 GitHub Secrets：{reason}")
    configs = environment_configs()
    plan = plan_prune(configs)
    if plan.files or plan.documents:
        print_plan(console, plan, configs)
        if wizard.confirm("删除这些未使用的部署方式？（可用 git 恢复）", False):
            apply_prune(plan)
            console.say("  已删除。")


def run_wizard(console=None, *, actions=True):
    console = console or Console()
    console.say("AppTemplate 部署配置向导")
    console.say("后端固定使用 Docker；每个环境分别选择前端部署方式、Nginx 面板、MySQL 和 Redis。")
    console.say(
        "配置写入 Deploy/config/（已被 Git 忽略，权限 600），"
        "向导结束后可选择上传服务器或写入 GitHub Secrets。"
    )
    if not shutil.which("ssh-keygen") or not shutil.which("ssh"):
        raise DeployError("需要本机安装 OpenSSH 客户端（ssh、ssh-keygen、ssh-keyscan）")
    chooser = Wizard(console, "")
    selection = chooser.choice(
        "要配置的环境：",
        [("test prod", "测试环境和生产环境"), ("test", "仅测试环境"), ("prod", "仅生产环境")],
        "test prod",
    )
    environments = selection.split()
    results = {}
    for environment in environments:
        while True:
            values, backend = configure_environment(console, environment)
            config_path, backend_path = write_environment(environment, values, backend)
            try:
                load_config(ROOT, environment, config_path).preflight("all", remote=False)
                break
            except DeployError as exc:
                console.say(f"配置校验失败：{exc}")
                if not chooser.confirm("重新填写该环境？", True):
                    break
        results[environment] = values
        shown = [
            path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
            for path in (config_path, backend_path)
        ]
        console.say(f"已写入 {shown[0]} 和 {shown[1]}")
    if actions:
        post_actions(console, environments)
    console.say()
    console.say("==== 部署前检查清单 ====")
    for environment, values in results.items():
        console.say(f"{TITLES.get(environment, environment)}：")
        for item in checklist(environment, values):
            console.say(f"  - {item}")
    console.say()
    console.say("下一步：")
    for environment in environments:
        console.say(f"  bash Deploy/scripts/deploy.sh plan {environment}")
        console.say(f"  bash Deploy/scripts/deploy.sh update {environment}")
    return 0
