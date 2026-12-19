import argparse
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

from .common import ROOT, DeployError, local_path, parse_env, redact, run
from .config import load_config, secret_keys
from .nginx import render_api_site
from .registry import MINIPROGRAM
from .release import tree_checksum
from .remote import new_release_id, private_secrets, validate_backend_env
from .transport import copy_controller, require_tools, ssh, ssh_connection, transfer
from .validate import validate_id


def local_build(config, component, destination):
    environment = {key: value for key, value in os.environ.items() if key not in secret_keys()}
    version = config["APP_VERSION"] or run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    validate_id(version, "application version")
    release_id = new_release_id(version)
    metadata = {"releaseId": release_id, "appVersion": version}
    if component in ("all", "frontend"):
        source = local_path(config["FRONTEND_DIST"]) if config["FRONTEND_DIST"] else None
        if source is None:
            require_tools("npm")
            print("Building frontend static artifact...", flush=True)
            source = ROOT / "Frontend/dist"
            run(["npm", "ci"], cwd=ROOT / "Frontend", env=environment)
            run(
                ["npm", "run", "build", "--", "--mode", config["FRONTEND_BUILD_MODE"]],
                cwd=ROOT / "Frontend",
                env=environment,
            )
        if not (source / "index.html").is_file() or any(
            path.is_symlink() for path in source.rglob("*")
        ):
            raise DeployError("FRONTEND_DIST must be a compiled directory without symbolic links")
        shutil.copytree(source, destination / "frontend")
        metadata["frontendArtifactSha256"] = tree_checksum(destination / "frontend")

    builds = []
    if component in ("all", "backend"):
        builds.append(
            ("backend", "Backend/Dockerfile", "BACKEND_IMAGE_REPOSITORY", "BACKEND_IMAGE")
        )
    if component in ("all", "frontend") and config.target.builds_image:
        builds.append(
            ("frontend", "Frontend/Dockerfile", "FRONTEND_IMAGE_REPOSITORY", "FRONTEND_IMAGE")
        )
    needs_docker_build = any(not config[override] for _, _, _, override in builds)
    if needs_docker_build:
        require_tools("docker")
        run(["docker", "buildx", "version"])
    with (
        tempfile.TemporaryDirectory(prefix="apptemplate-build-auth-") as docker_config,
        ExitStack() as contexts,
    ):
        build_environment = dict(environment, DOCKER_CONFIG=docker_config)
        # A configured credential pair is isolated from the user's persistent Docker login.
        if needs_docker_build and config["REGISTRY_USERNAME"] and config["REGISTRY_PASSWORD"]:
            run(
                [
                    "docker",
                    "login",
                    config["REGISTRY"],
                    "--username",
                    config["REGISTRY_USERNAME"],
                    "--password-stdin",
                ],
                input_text=config["REGISTRY_PASSWORD"] + "\n",
                env=build_environment,
                secrets=config.credentials().values(),
            )
        elif needs_docker_build:
            default_config = (
                Path(os.environ.get("DOCKER_CONFIG", str(Path.home() / ".docker"))) / "config.json"
            )
            if default_config.is_file():
                shutil.copy2(default_config, Path(docker_config) / "config.json")
        for name, dockerfile, repository, override in builds:
            if config[override]:
                image = config[override]
            else:
                print(f"Building and pushing immutable {name} image...", flush=True)
                metadata_file = destination / f"{name}-build.json"
                tag = f"{config[repository]}:{release_id}"
                context = ROOT
                if name == "frontend":
                    context = config.target.image_context(ROOT, destination / "frontend", contexts)
                run(
                    [
                        "docker",
                        "buildx",
                        "build",
                        "--platform",
                        config["IMAGE_PLATFORM"],
                        "--file",
                        dockerfile,
                        "--tag",
                        tag,
                        "--push",
                        "--metadata-file",
                        metadata_file,
                        ".",
                    ],
                    cwd=context,
                    env=build_environment,
                    secrets=config.credentials().values(),
                )
                digest = json.loads(metadata_file.read_text()).get("containerimage.digest", "")
                image = f"{config[repository]}@{digest}"
                metadata_file.unlink()
            if not re.fullmatch(r"[a-zA-Z0-9./:_-]+@sha256:[a-f0-9]{64}", image):
                raise DeployError(f"{name} image is missing an immutable digest")
            metadata[f"{name}Image"] = image
    return metadata


def plan(config, component):
    summary = {
        "environment": config.environment,
        "component": component,
        "frontendTarget": config["FRONTEND_TARGET"],
        "frontendUrl": config.target.origin(config),
        "apiBaseUrl": config["API_BASE_URL"],
        "backendPort": config["BACKEND_PORT"],
        "mysqlMode": config["MYSQL_MODE"],
        "redisMode": config["REDIS_MODE"],
        "deployRoot": config["DEPLOY_ROOT"],
        "frontendRoot": config["FRONTEND_ROOT"],
        "nginxProvider": config["NGINX_PROVIDER"],
        "nginxSiteFile": config["NGINX_SITE_FILE"],
        "nginxApiSiteFile": config["NGINX_API_SITE_FILE"],
        "platform": config["IMAGE_PLATFORM"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sites = []
    if config.target.serves_nginx_site:
        content = config.target.nginx_site(config)
        if content:
            sites.append((config["NGINX_SITE_FILE"] or "前端站点（手动配置）", content))
    if config.api_absolute:
        sites.append(
            (config["NGINX_API_SITE_FILE"] or "API 站点（手动配置）", render_api_site(config))
        )
    for name, content in sites:
        print(f"\n===== Nginx: {name} =====\n{content}", end="")


def read_backend_env(path):
    file = local_path(path)
    if not file.is_file():
        raise DeployError(f"backend.env does not exist: {file}")
    return validate_backend_env(file.read_text())


def check_remote_backend_env(config, *, control_path=None):
    path = shlex.quote(config["BACKEND_ENV_FILE"])
    secrets = config.credentials().values()
    completed = ssh(
        config,
        f"test -f {path} && test -r {path}",
        secrets=secrets,
        check=False,
        control_path=control_path,
    )
    if completed.returncode == 1:
        raise DeployError(
            "The server's backend.env is missing or unreadable. "
            "Run deploy.sh sync-env or supply --backend-env before building."
        )
    if completed.returncode != 0:
        diagnostic = redact((completed.stderr or completed.stdout).strip(), secrets)
        raise DeployError(
            f"Unable to check the server's backend.env over SSH "
            f"(exit {completed.returncode}): {diagnostic}"
        )


def remote_action(config, action, component, version=None, backend_env=None, metadata=None):
    arguments = ["--component", component]
    if version:
        arguments += ["--version", version]
    packet = {
        "config": config.public(),
        "credentials": config.credentials(),
        "metadata": metadata,
        "backendEnv": backend_env,
    }
    extra = private_secrets(parse_env(backend_env, strip_quotes=False)) if backend_env else ()
    all_secrets = [*config.credentials().values(), *extra]
    build = action == "update" and not version
    with (
        ssh_connection(config, secrets=all_secrets) as control_path,
        tempfile.TemporaryDirectory(prefix="apptemplate-upload-") as folder,
    ):
        if build and component in ("all", "backend") and backend_env is None:
            check_remote_backend_env(config, control_path=control_path)
        bundle = Path(folder) / "bundle"
        bundle.mkdir()
        copy_controller(bundle)
        if build:
            packet["metadata"] = local_build(config, component, bundle)
        return transfer(
            config,
            action,
            arguments,
            packet,
            bundle,
            secrets=extra,
            control_path=control_path,
        )


def environment_parser(subparsers, name, help_text, *, component=True, version=False):
    parser = subparsers.add_parser(name, help=help_text, description=help_text)
    parser.add_argument("environment", help="环境名称，例如 test 或 prod")
    parser.add_argument("--config", help="部署配置文件，默认 Deploy/config/<环境>.env")
    if component:
        parser.add_argument("--component", choices=("all", "frontend", "backend"), default="all")
    if version:
        parser.add_argument("--version", help="保留的成功发布 ID；复用原制品，不重新构建")
    return parser


def build_parser():
    parser = argparse.ArgumentParser(prog="deploy.sh", description="AppTemplate 部署控制器")
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("init", help="交互式配置测试和生产环境")
    environment_parser(subparsers, "plan", "只读查看部署配置和生成的 Nginx 配置")
    update = environment_parser(subparsers, "update", "构建并发布当前代码", version=True)
    update.add_argument("--backend-env", help="发布前用此文件替换服务器 backend.env")
    environment_parser(subparsers, "rollback", "回到上一条或指定的成功发布", version=True)
    environment_parser(subparsers, "check", "检查已记录的当前版本")
    preflight = environment_parser(
        subparsers, "preflight-backend", "构建镜像前检查后端运行配置", component=False
    )
    preflight.add_argument("--backend-env", help="待同步的 backend.env 文件")
    sync = environment_parser(
        subparsers, "sync-env", "上传 backend.env 到服务器（下次发布后端时生效）", component=False
    )
    sync.add_argument("--backend-env", help="默认 Deploy/config/<环境>.backend.env")
    environment_parser(subparsers, "secrets", "把部署配置写入 GitHub Secrets", component=False)
    prune = subparsers.add_parser("prune", help="删除测试和生产环境都没有使用的部署方式")
    prune.add_argument("--yes", action="store_true", help="不再确认，直接删除")
    if MINIPROGRAM:
        miniprogram = environment_parser(
            subparsers, "miniprogram", "构建并上传微信小程序（开发版本）", component=False
        )
        miniprogram.add_argument("--version", required=True, help="小程序版本号，例如 1.2.3")
        miniprogram.add_argument("--desc", help="版本备注，默认使用当前提交信息")
    return parser


def main(argv=None):
    arguments = build_parser().parse_args(argv)
    config = None
    try:
        if arguments.action == "init":
            from .wizard import run_wizard

            return run_wizard()
        if arguments.action == "prune":
            from .prune import run_prune

            return run_prune(assume_yes=arguments.yes)
        if arguments.config and not Path(arguments.config).is_file():
            raise DeployError("The requested local deployment config does not exist")
        config = load_config(ROOT, arguments.environment, arguments.config)
        if arguments.action == "plan":
            plan(config, arguments.component)
            return 0
        if arguments.action == "secrets":
            from .github import run_secrets
            from .wizard import Console

            return run_secrets(config, Console(), config_path=arguments.config)
        if arguments.action == "miniprogram":
            MINIPROGRAM.release(config, arguments.version, arguments.desc)
            return 0
        if arguments.action == "sync-env":
            config.preflight("backend")
            path = arguments.backend_env or f"Deploy/config/{config.environment}.backend.env"
            remote_action(config, "sync-env", "backend", backend_env=read_backend_env(path))
            return 0
        if arguments.action == "preflight-backend":
            config.preflight("backend")
            if arguments.backend_env:
                read_backend_env(arguments.backend_env)
            else:
                check_remote_backend_env(config)
            return 0
        version = getattr(arguments, "version", None)
        if version:
            validate_id(version, "release ID")
        backend_env = None
        if getattr(arguments, "backend_env", None):
            backend_env = read_backend_env(arguments.backend_env)
        # Public health checks and historical operations need no local build runtimes.
        config.preflight(
            arguments.component if arguments.action == "update" and not version else "backend"
        )
        remote_action(config, arguments.action, arguments.component, version, backend_env)
        return 0
    except (DeployError, OSError, ValueError) as exc:
        credentials = config.credentials().values() if config else ()
        print(redact(str(exc), credentials), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已取消", file=sys.stderr)
        return 130
