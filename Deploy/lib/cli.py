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

from .common import DeployError, redact, run
from .config import SECRETS, load_config, validate_id
from .release import tree_checksum
from .remote import new_release_id

ROOT = Path(__file__).resolve().parents[2]


def require_tools(*names):
    missing = [name for name in names if not shutil.which(name)]
    if missing:
        raise DeployError("Missing local tools: " + ", ".join(missing))


def ssh_options(config, *, scp=False):
    arguments = [
        "-P" if scp else "-p",
        config["SSH_PORT"],
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={Path(config['SSH_KNOWN_HOSTS_FILE']).expanduser()}",
        "-o",
        "ConnectTimeout=15",
    ]
    if config["SSH_KEY_FILE"]:
        arguments += ["-i", str(Path(config["SSH_KEY_FILE"]).expanduser())]
    return arguments


def local_build(config, component, destination):
    environment = {key: value for key, value in os.environ.items() if key not in SECRETS}
    version = config["APP_VERSION"] or run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    validate_id(version, "application version")
    release_id = new_release_id(version)
    metadata = {"releaseId": release_id, "appVersion": version}
    if component in ("all", "frontend"):
        source = (
            Path(config["FRONTEND_DIST"]) if config["FRONTEND_DIST"] else ROOT / "Frontend/dist"
        )
        if not source.is_absolute():
            source = ROOT / source
        if not config["FRONTEND_DIST"]:
            require_tools("npm")
            print("Building frontend static artifact...", flush=True)
            run(["npm", "ci"], cwd=ROOT / "Frontend", env=environment)
            run(["npm", "run", "build"], cwd=ROOT / "Frontend", env=environment)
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
    if component in ("all", "frontend") and config["FRONTEND_TARGET"] == "docker":
        builds.append(
            ("frontend", "Frontend/Dockerfile", "FRONTEND_IMAGE_REPOSITORY", "FRONTEND_IMAGE")
        )
    if builds:
        require_tools("docker")
        run(["docker", "buildx", "version"])
    with (
        tempfile.TemporaryDirectory(prefix="langcoglab-build-auth-") as docker_config,
        ExitStack() as contexts,
    ):
        build_environment = dict(environment, DOCKER_CONFIG=docker_config)
        # A configured credential pair is isolated from the user's persistent Docker login.
        if builds and config["REGISTRY_USERNAME"] and config["REGISTRY_PASSWORD"]:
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
        elif builds:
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
                    context = Path(
                        contexts.enter_context(
                            tempfile.TemporaryDirectory(prefix="langcoglab-frontend-context-")
                        )
                    )
                    (context / "Frontend").mkdir()
                    (context / "Deploy/nginx").mkdir(parents=True)
                    shutil.copytree(destination / "frontend", context / "Frontend/dist")
                    shutil.copy2(ROOT / dockerfile, context / dockerfile)
                    shutil.copy2(
                        ROOT / "Deploy/nginx/default.conf.template",
                        context / "Deploy/nginx/default.conf.template",
                    )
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


def copy_controller(destination):
    deployment = destination / "Deploy"
    deployment.mkdir()
    for name in ("lib", "scripts", "nginx"):
        source = ROOT / "Deploy" / name
        shutil.copytree(
            source,
            deployment / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    for source in (ROOT / "Deploy").glob("compose*.yml"):
        shutil.copy2(source, deployment / source.name)


def transfer(config, action, component, version, metadata, bundle):
    require_tools("ssh", "scp")
    target = f"{config['REMOTE_USER']}@{config['REMOTE_HOST']}"
    command = ["ssh", *ssh_options(config), target]
    remote_dir = run(
        command + ["umask 077; mktemp -d /tmp/langcoglab-deploy.XXXXXXXX"]
    ).stdout.strip()
    if not re.fullmatch(r"/tmp/langcoglab-deploy\.[a-zA-Z0-9]+", remote_dir):
        raise DeployError("Remote temporary directory was not valid")
    try:
        host = config["REMOTE_HOST"]
        scp_target = f"{config['REMOTE_USER']}@{f'[{host}]' if ':' in host else host}"
        run(
            [
                "scp",
                *ssh_options(config, scp=True),
                "-r",
                str(bundle),
                f"{scp_target}:{remote_dir}/",
            ],
        )
        remote_script = f"{remote_dir}/{bundle.name}/Deploy/scripts/remote.py"
        arguments = ["python3", remote_script, action, config.environment, "--component", component]
        if version:
            arguments += ["--version", version]
        packet = {
            "config": config.public(),
            "credentials": config.credentials(),
            "metadata": metadata,
        }
        completed = run(
            command + [shlex.join(arguments)],
            input_text=json.dumps(packet),
            secrets=config.credentials().values(),
        )
        print(redact(completed.stdout.strip(), config.credentials().values()))
    finally:
        # This path was created by this invocation and validated before any recursive cleanup.
        run(command + ["rm -rf -- " + shlex.quote(remote_dir)], check=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Shared local/CI application release controller")
    parser.add_argument("action", choices=("update", "rollback", "check", "plan"))
    parser.add_argument("environment")
    parser.add_argument("--component", choices=("all", "frontend", "backend"), default="all")
    parser.add_argument("--version", help="Retained successful release ID; uses original artifacts")
    parser.add_argument(
        "--config", help="Local ignored env file; environment variables override it"
    )
    arguments = parser.parse_args(argv)
    config = None
    try:
        if arguments.config and not Path(arguments.config).is_file():
            raise DeployError("The requested local deployment config does not exist")
        config = load_config(ROOT, arguments.environment, arguments.config)
        if arguments.version:
            validate_id(arguments.version, "release ID")
        if arguments.action == "plan":
            print(
                json.dumps(
                    {
                        "environment": config.environment,
                        "component": arguments.component,
                        "frontendTarget": config["FRONTEND_TARGET"],
                        "apiBaseUrl": config["API_BASE_URL"],
                        "mysqlMode": config["MYSQL_MODE"],
                        "redisMode": config["REDIS_MODE"],
                        "deployRoot": config["DEPLOY_ROOT"],
                        "frontendRoot": config["FRONTEND_ROOT"],
                        "platform": config["IMAGE_PLATFORM"],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        # Public health checks and historical operations need no local build runtimes.
        config.preflight(
            arguments.component
            if arguments.action == "update" and not arguments.version
            else "backend"
        )
        require_tools("ssh", "scp")
        with tempfile.TemporaryDirectory(prefix="langcoglab-upload-") as folder:
            bundle = Path(folder) / "bundle"
            bundle.mkdir()
            copy_controller(bundle)
            metadata = None
            if arguments.action == "update" and not arguments.version:
                metadata = local_build(config, arguments.component, bundle)
            transfer(
                config, arguments.action, arguments.component, arguments.version, metadata, bundle
            )
        return 0
    except (DeployError, OSError, ValueError) as exc:
        credentials = config.credentials().values() if config else ()
        print(redact(str(exc), credentials), file=sys.stderr)
        return 1
