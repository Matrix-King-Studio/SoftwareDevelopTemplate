import copy
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from .common import DeployError, atomic_write, parse_env, read_env, redact, run, write_json
from .config import Config
from .nginx import NginxManager, render_sites
from .registry import SERVICES, TARGETS
from .release import ReleaseStore, prepare_frontend, tree_checksum
from .validate import url_origin, validate_id

SECRET_WORDS = ("PASSWORD", "SECRET", "TOKEN", "KEY", "WEBHOOK", "BROKER", "RESULT_BACKEND")
COMPONENTS = ("backend", "frontend")
JAVASCRIPT_TYPES = frozenset(
    {"text/javascript", "application/javascript", "application/x-javascript"}
)
STYLESHEET_TYPES = frozenset({"text/css"})


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script" and attributes.get("src"):
            self.references.append((attributes["src"], JAVASCRIPT_TYPES))
        elif tag == "link" and attributes.get("href"):
            rel = (attributes.get("rel") or "").lower().split()
            if "stylesheet" in rel:
                self.references.append((attributes["href"], STYLESHEET_TYPES))
            elif "modulepreload" in rel:
                self.references.append((attributes["href"], JAVASCRIPT_TYPES))


def new_release_id(version="restore"):
    prefix = re.sub(r"[^a-zA-Z0-9_-]", "-", version)[:16]
    return f"{prefix}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"


def private_secrets(values):
    return [value for key, value in values.items() if any(word in key for word in SECRET_WORDS)]


def validate_backend_env(text):
    if not isinstance(text, str) or "\x00" in text or len(text.encode()) > 65536:
        raise DeployError("backend.env must be a text file smaller than 64 KiB")
    parse_env(text, strip_quotes=False)
    return text


class RemoteDeployer:
    def __init__(self, config, bundle, *, runner=run, backend_env=None):
        self.config = config
        self.root = Path(config["DEPLOY_ROOT"])
        self.bundle = Path(bundle)
        self.store = ReleaseStore(self.root / ".deploy-state")
        self.runner = runner
        self.backend_env = None if backend_env is None else validate_backend_env(backend_env)
        self.secret_values = list(config.credentials().values())
        self.secret_values.extend(
            private_secrets(read_env(config["BACKEND_ENV_FILE"], strip_quotes=False))
        )
        if self.backend_env is not None:
            self.secret_values.extend(
                private_secrets(parse_env(self.backend_env, strip_quotes=False))
            )
        self.nginx = NginxManager(config, runner, self.secret_values)
        self.docker_config = None
        self.restoring = False
        self.static_changed = False
        self.env_backup = None

    def record_config(self, record):
        return Config(self.config.environment, {**record["config"], **self.config.credentials()})

    @staticmethod
    def target_of(record):
        name = record["config"].get("FRONTEND_TARGET")
        if name not in TARGETS:
            raise DeployError(f"Frontend target {name!r} is not installed in this controller")
        return TARGETS[name]

    def location_of(self, record):
        if not record or record["config"].get("FRONTEND_TARGET") not in TARGETS:
            return None
        return self.target_of(record).location(self.record_config(record))

    def execute(self, action, component, version=None, metadata=None):
        components = COMPONENTS if component == "all" else (component,)
        reuse_release = action == "rollback" or bool(version)
        deployment_lock = (
            self.store.lock(wait=True)
            if component == "all" or reuse_release
            else self.store.component_lock(component)
        )
        with deployment_lock:
            previous = self.store.current()
            if action == "check":
                if not previous:
                    raise DeployError("No successful release is recorded")
                self.verify(previous, component)
                return previous
            if reuse_release:
                target = self.store.get(version) if version else self.store.previous(component)
                selected = {
                    name: copy.deepcopy(target[name]) for name in components if name in target
                }
                if any(name not in selected for name in components):
                    raise DeployError(
                        "The selected release does not contain the requested components"
                    )
                release_id = new_release_id()
                candidate = self.store.compose_state(release_id, previous, selected)
                if previous and "backend" in selected:
                    self._ensure_rollback_migrations_safe(previous, target)
                initialize = False
            else:
                metadata = metadata or {}
                release_id = validate_id(metadata.get("releaseId", ""), "release ID")
                candidate = self.stage(previous, component, metadata)
                initialize = component in ("all", "backend")

            # This snapshot precedes initialization, image/container changes and entry replacement.
            write_json(
                self.store.root / "pending" / f"{release_id}.json",
                {
                    "previous": previous,
                    "candidate": candidate,
                    "action": action,
                    "component": component,
                },
            )
            self.restoring = reuse_release
            self.static_changed = False
            changed = []
            authentication = tempfile.TemporaryDirectory(prefix="apptemplate-docker-")
            self.docker_config = authentication.name
            try:
                self.preflight(candidate, component)
                if self.backend_env is not None and component in ("all", "backend"):
                    self.replace_backend_env()
                needs_docker = component in ("all", "backend") or any(
                    self.uses_image(item.get("frontend")) for item in (candidate, previous or {})
                )
                if needs_docker and not self.restoring:
                    self.login()
                if "backend" in candidate and component in ("all", "backend"):
                    self.prepare_backend(candidate, initialize, previous)
                    changed.append("backend")
                    self.apply_backend(candidate)
                if "frontend" in candidate and component in ("all", "frontend"):
                    self.backup_frontend_entry(candidate, previous or {})
                    changed.append("frontend")
                    self.publish_frontend(candidate["frontend"])
                    self.apply_frontend(candidate)
                self.apply_nginx(candidate, component)
                self.verify(candidate, component)
                committed = self.store.record_success(
                    release_id,
                    {name: candidate[name] for name in components},
                    self.config["RETAIN_RELEASES"],
                )
                self.nginx.backups = {}
                self.env_backup = None
                return committed
            except Exception as failure:
                if self.static_changed and "backend" not in changed:
                    changed.append("backend")
                recovery = "No previous application version; retain staged artifacts for diagnosis"
                try:
                    self.restoring = True
                    failures = []
                    # Panel files and the private env return first, so restored apps use them.
                    for label, function in (
                        ("nginx restore", self.restore_nginx),
                        ("backend.env restore", self.restore_backend_env),
                    ):
                        try:
                            function()
                        except Exception as exc:
                            failures.append(f"{label}: {redact(str(exc), self.secret_values)}")
                    if not changed and not failures:
                        recovery = "Current application was not changed"
                    else:
                        # Try every affected component even if another component cannot recover.
                        for name in changed:
                            try:
                                self.restore(previous or {}, candidate, name)
                            except Exception as exc:
                                failures.append(
                                    f"{name} restore: {redact(str(exc), self.secret_values)}"
                                )
                        for name in changed if previous else ():
                            try:
                                self.verify(previous, name, allow_missing=True)
                            except Exception as exc:
                                failures.append(
                                    f"{name} verify: {redact(str(exc), self.secret_values)}"
                                )
                        recovery = (
                            "Recovery failed: " + "; ".join(failures)
                            if failures
                            else "Previous application state restored and verified"
                            if any(name in (previous or {}) for name in changed)
                            else "Initial release recovery completed. Staged artifacts and "
                            "database changes were retained."
                        )
                except Exception as recovery_failure:
                    recovery = "Recovery failed: " + redact(
                        str(recovery_failure), self.secret_values
                    )
                message = redact(str(failure), self.secret_values)
                self.store.record_failure(release_id, message, previous, recovery)
                raise DeployError(f"Release failed: {message}\n{recovery}") from failure
            finally:
                authentication.cleanup()
                self.docker_config = None
                self.restoring = False
                self.static_changed = False

    def sync_env(self):
        """Replace the server's private backend.env; the next backend release applies it."""
        if self.backend_env is None:
            raise DeployError("No backend.env content was provided")
        with self.store.component_lock("backend"):
            path = Path(self.config["BACKEND_ENV_FILE"])
            if path.is_file():
                atomic_write(self.store.root / "backend.env.previous", path.read_bytes())
            atomic_write(path, self.backend_env.encode(), 0o600)
        return {"status": "ok", "backendEnvFile": str(path)}

    def replace_backend_env(self):
        path = Path(self.config["BACKEND_ENV_FILE"])
        current = path.read_bytes() if path.is_file() else None
        desired = self.backend_env.encode()
        if current == desired:
            return
        self.env_backup = (current,)
        atomic_write(path, desired, 0o600)

    def restore_backend_env(self):
        if self.env_backup is None:
            return
        (content,), self.env_backup = self.env_backup, None
        path = Path(self.config["BACKEND_ENV_FILE"])
        if content is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write(path, content, 0o600)

    def stage(self, previous, component, metadata):
        release_id = validate_id(metadata["releaseId"], "release ID")
        destination = self.root / "releases" / release_id
        if destination.exists():
            raise DeployError("Release artifact directory already exists")
        destination.mkdir(parents=True, mode=0o700)
        shutil.copytree(self.bundle / "Deploy", destination / "Deploy")
        updates = {}
        if component in ("backend", "all"):
            image = metadata.get("backendImage", "")
            self.validate_image(image)
            updates["backend"] = {
                "artifactId": release_id,
                "image": image,
                "version": metadata["appVersion"],
                "config": self.config.public(),
                "migrationsApplied": False,
                "rollbackSafe": True,
            }
        if component in ("frontend", "all"):
            image = metadata.get("frontendImage", "")
            if self.config.target.builds_image:
                self.validate_image(image)
            if tree_checksum(self.bundle / "frontend") != metadata.get("frontendArtifactSha256"):
                raise DeployError("Uploaded frontend artifact checksum does not match its build")
            prepare_frontend(
                self.bundle / "frontend",
                destination / "frontend",
                release_id,
                metadata["appVersion"],
                self.config["API_BASE_URL"],
            )
            updates["frontend"] = {
                "artifactId": release_id,
                "releaseId": release_id,
                "image": image,
                "version": metadata["appVersion"],
                "artifactSha256": tree_checksum(destination / "frontend"),
                "config": self.config.public(),
            }
        return self.store.compose_state(release_id, previous, updates)

    @staticmethod
    def validate_image(image):
        if not re.fullmatch(r"[a-zA-Z0-9./:_-]+@sha256:[a-f0-9]{64}", image):
            raise DeployError("Application image must use an immutable sha256 digest")

    def uses_image(self, record):
        return bool(
            record
            and record["config"].get("FRONTEND_TARGET") in TARGETS
            and self.target_of(record).builds_image
        )

    def preflight(self, state, component):
        for name in ("backend", "frontend"):
            if component not in ("all", name) or name not in state:
                continue
            record = state[name]
            artifact = self.root / "releases" / validate_id(record["artifactId"])
            if not artifact.is_dir():
                raise DeployError(f"Retained {name} artifact is missing")
            if name == "frontend" and (
                tree_checksum(artifact / "frontend") != record.get("artifactSha256")
            ):
                raise DeployError("Retained frontend artifact checksum does not match")
            if name == "backend" and record.get("staticArtifactId"):
                snapshot = self.root / "releases" / record["staticArtifactId"] / "backend-static"
                if not snapshot.is_dir() or tree_checksum(snapshot) != record.get("staticSha256"):
                    raise DeployError("Retained backend static snapshot checksum does not match")
            config = self.record_config(record)
            config.preflight(name, remote=False)
            if (
                name == "backend"
                and self.backend_env is None
                and not Path(config["BACKEND_ENV_FILE"]).is_file()
            ):
                raise DeployError(
                    "Create the private backend.env on the server (deploy.sh sync-env) "
                    "before updating backend"
                )
        for directory in ("logs", "media", "static"):
            shared_dir = self.root / "shared" / directory
            shared_dir.mkdir(parents=True, exist_ok=True)
            # 当远端以 root 执行部署时，将挂载目录归属切至容器非 root app 用户(1000:1000)，确保日志/上传/静态收集可写
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                os.chown(shared_dir, 1000, 1000)

    def login(self):
        credentials = self.config.credentials()
        if credentials["REGISTRY_USERNAME"] and credentials["REGISTRY_PASSWORD"]:
            environment = dict(os.environ, DOCKER_CONFIG=self.docker_config)
            self.runner(
                [
                    "docker",
                    "login",
                    self.config["REGISTRY"],
                    "--username",
                    credentials["REGISTRY_USERNAME"],
                    "--password-stdin",
                ],
                input_text=credentials["REGISTRY_PASSWORD"] + "\n",
                env=environment,
                secrets=self.secret_values,
            )
        else:
            source = (
                Path(os.environ.get("DOCKER_CONFIG", str(Path.home() / ".docker"))) / "config.json"
            )
            if source.is_file():
                shutil.copy2(source, Path(self.docker_config) / "config.json")

    def ensure_image(self, state, component):
        image = state[component]["image"]
        if self.restoring:
            environment = dict(os.environ)
            if self.docker_config:
                environment["DOCKER_CONFIG"] = self.docker_config
            result = self.runner(
                ["docker", "image", "inspect", image],
                env=environment,
                secrets=self.secret_values,
                check=False,
            )
            if result.returncode == 0:
                return
            self.login()
        self.compose(state, ["pull", component])

    def compose(self, state, args, *, check=True):
        backend = state.get("backend", {})
        frontend = state.get("frontend", {})
        record = backend or frontend
        config = {**self.config.public(), **backend.get("config", {})}
        if frontend:
            for key in ("FRONTEND_ROOT", "FRONTEND_PORT", "FRONTEND_BIND_ADDRESS", "API_UPSTREAM"):
                if key in frontend["config"]:
                    config[key] = frontend["config"][key]
        config.update(
            BACKEND_IMAGE=backend.get(
                "image", self.config["BACKEND_IMAGE"] or "apptemplate-unmanaged:unused"
            ),
            APP_VERSION=backend.get("version", "unmanaged"),
            FRONTEND_IMAGE=frontend.get("image", ""),
        )
        if not backend and not Path(config["BACKEND_ENV_FILE"]).exists():
            empty = self.store.root / "unmanaged-backend.env"
            atomic_write(empty, "")
            config["BACKEND_ENV_FILE"] = str(empty)
        deployment = self.root / "releases" / record["artifactId"] / "Deploy"
        command = [
            "docker",
            "compose",
            "--project-name",
            config["COMPOSE_PROJECT_NAME"],
            "-f",
            str(deployment / "compose.yml"),
        ]
        for service in SERVICES.values():
            if config.get(service.mode_key) == "docker":
                command += ["-f", str(deployment / service.compose_file)]
        if frontend and frontend["config"].get("FRONTEND_TARGET") in TARGETS:
            # Prefer the frontend release's template when only that component changes.
            front_deploy = self.root / "releases" / frontend["artifactId"] / "Deploy"
            for name in self.target_of(frontend).compose_files():
                command += ["-f", str(front_deploy / name)]
        environment = dict(os.environ, **{key: str(value) for key, value in config.items()})
        if self.docker_config:
            environment["DOCKER_CONFIG"] = self.docker_config
        return self.runner(command + args, env=environment, secrets=self.secret_values, check=check)

    def prepare_backend(self, state, initialize, previous):
        config = state["backend"]["config"]
        self.ensure_image(state, "backend")
        if not initialize:
            return
        private = read_env(config["BACKEND_ENV_FILE"], strip_quotes=False)
        services = []
        for service in SERVICES.values():
            if config.get(service.mode_key) == "docker":
                service.prepare(self, self.record_config(state["backend"]), private)
                services.append(service.name)
        if services:
            self.compose(
                state, ["up", "-d", "--wait", "--wait-timeout", config["HEALTH_TIMEOUT"], *services]
            )
        status = self.compose(
            state, ["run", "--rm", "--no-deps", "backend-init", "check-migrations"], check=False
        )
        if status.returncode:
            if (previous or {}).get("backend") and config["MIGRATION_ROLLBACK_SAFE"] != "true":
                raise DeployError(
                    "Migration check failed. Confirm database readiness and migrate compatibility; "
                    "set MIGRATION_ROLLBACK_SAFE=true only for backward-compatible changes"
                )
            state["backend"]["migrationsApplied"] = True
            state["backend"]["rollbackSafe"] = config["MIGRATION_ROLLBACK_SAFE"] == "true"
            self.compose(state, ["run", "--rm", "--no-deps", "backend-init", "migrate"])
        artifact = self.root / "releases" / state["backend"]["artifactId"]
        before = artifact / "static-before-init"
        shutil.copytree(self.root / "shared/static", before)
        self.static_changed = True
        try:
            self.compose(state, ["run", "--rm", "--no-deps", "backend-init", "collectstatic"])
            snapshot = artifact / "backend-static"
            shutil.copytree(self.root / "shared/static", snapshot)
        except Exception:
            self.restore_static(state, before)
            self.static_changed = False
            raise
        state["backend"]["staticArtifactId"] = state["backend"]["artifactId"]
        state["backend"]["staticSha256"] = tree_checksum(snapshot)

    def _ensure_rollback_migrations_safe(self, current, target):
        """遍历 current 回退至 target 之间的全部中间发布版本，任意一版含不可逆迁移即阻止回滚。"""
        target_id = target.get("releaseId")
        target_artifact = target.get("backend", {}).get("artifactId")
        cursor = current
        visited = set()
        while cursor and cursor.get("releaseId") not in visited:
            release_id = cursor.get("releaseId")
            if release_id == target_id or (
                target_artifact and cursor.get("backend", {}).get("artifactId") == target_artifact
            ):
                break
            visited.add(release_id)
            backend = cursor.get("backend", {})
            if backend.get("migrationsApplied") and not backend.get("rollbackSafe"):
                raise DeployError("Database compatibility must be reviewed before this rollback")
            prev_id = cursor.get("previousId")
            if not prev_id:
                break
            try:
                cursor = self.store.get(prev_id)
            except DeployError:
                break

    def restore_static(self, state, snapshot):
        # 先将目标版本静态文件覆盖写入，再清理目标快照中不存在的多余旧文件，避免先清空目录导致 404 瞬断窗口。
        code = (
            "from pathlib import Path; import shutil; "
            "src=Path('/restore/static'); target=Path('/app/Backend/static'); "
            "target.mkdir(parents=True,exist_ok=True); "
            "shutil.copytree(src, target, dirs_exist_ok=True); "
            "expected={p.relative_to(src) for p in src.rglob('*')}; "
            "[(shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()) "
            "for p in sorted(target.rglob('*'), key=lambda x: len(x.parts), reverse=True) "
            "if p.exists() and p.relative_to(target) not in expected]"
        )
        self.compose(
            state,
            [
                "run",
                "--rm",
                "--no-deps",
                "--volume",
                f"{snapshot}:/restore/static:ro",
                "--entrypoint",
                "python",
                "backend-init",
                "-c",
                code,
            ],
        )

    def apply_backend(self, state):
        if self.restoring:
            self.ensure_image(state, "backend")
        backend = state["backend"]
        if backend.get("staticArtifactId"):
            snapshot = self.root / "releases" / backend["staticArtifactId"] / "backend-static"
            if not snapshot.is_dir():
                raise DeployError("Retained backend static snapshot is missing")
            if tree_checksum(snapshot) != backend.get("staticSha256"):
                raise DeployError("Retained backend static snapshot checksum does not match")
            self.restore_static(state, snapshot)
        self.compose(state, ["up", "-d", "--no-deps", "backend"])
        self.verify_backend(state["backend"])
        if state.get("frontend", {}).get("config", {}).get("FRONTEND_TARGET") in TARGETS:
            self.target_of(state["frontend"]).after_backend(self, state)

    def backup_frontend_entry(self, state, previous):
        record = state["frontend"]
        location = self.location_of(record)
        if previous.get("frontend") and location == self.location_of(previous["frontend"]):
            return
        content = self.target_of(record).read_entry(self, self.record_config(record))
        record["entryBackupId"] = state["releaseId"]
        record["entryPreviouslyPresent"] = content is not None
        if content is not None:
            atomic_write(
                self.root / "releases" / state["releaseId"] / "previous-entry.html", content
            )

    def restore_frontend_entry(self, record):
        content = None
        if record.get("entryPreviouslyPresent"):
            backup = (
                self.root
                / "releases"
                / validate_id(record["entryBackupId"])
                / "previous-entry.html"
            )
            content = backup.read_bytes()
        self.target_of(record).write_entry(self, self.record_config(record), content)

    def publish_frontend(self, record):
        artifact = self.root / "releases" / record["artifactId"] / "frontend"
        if not artifact.is_dir():
            raise DeployError("Frontend artifact is missing")
        if tree_checksum(artifact) != record.get("artifactSha256"):
            raise DeployError("Retained frontend artifact checksum does not match")
        self.target_of(record).publish(self, record, artifact)

    def apply_frontend(self, state):
        # Switching targets keeps the previous target's files, containers and panel sites.
        self.target_of(state["frontend"]).apply(self, state)

    def apply_nginx(self, state, component):
        frontend = backend = None
        if component in ("all", "frontend") and state.get("frontend"):
            frontend = self.record_config(state["frontend"])
        if component in ("all", "backend") and state.get("backend"):
            backend = self.record_config(state["backend"])
        sites = render_sites(frontend, backend)
        if sites:
            with self.store.lock("nginx.lock", wait=True):
                self.nginx.apply(sites)

    def restore_nginx(self):
        if self.nginx.backups:
            with self.store.lock("nginx.lock", wait=True):
                self.nginx.restore()

    def withdraw_missing(self, attempted, previous, component):
        for name in COMPONENTS:
            if component not in ("all", name) or name not in attempted:
                continue
            if name == "backend":
                if name in previous:
                    continue
                self.compose(attempted, ["stop", "backend"])
                snapshot = (
                    self.root / "releases" / attempted[name]["artifactId"] / "static-before-init"
                )
                if snapshot.is_dir():
                    self.restore_static(attempted, snapshot)
            else:
                frontend = attempted[name]
                old_frontend = previous.get("frontend", {})
                target = self.target_of(frontend)
                retain_entry = (
                    target.retain_initial_entry
                    and not old_frontend
                    and not frontend.get("entryPreviouslyPresent")
                )
                # Keep the first object storage entry available while CDN/DNS is being set up.
                if not retain_entry and self.location_of(frontend) != self.location_of(old_frontend):
                    self.restore_frontend_entry(frontend)
                target.withdraw(self, attempted, previous)

    def restore(self, previous, attempted, component):
        if component in ("all", "backend") and previous.get("backend"):
            self.apply_backend(previous)
        if component in ("all", "frontend") and previous.get("frontend"):
            self.publish_frontend(previous["frontend"])
            self.apply_frontend(previous)
        self.withdraw_missing(attempted, previous, component)

    def fetch(self, url, *, headers=None):
        try:
            request = Request(url, headers={"Cache-Control": "no-cache", **(headers or {})})
            fetch = urlopen
            if urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1"):
                fetch = build_opener(ProxyHandler({})).open
            with fetch(request, timeout=5) as response:
                return response.read(), response.headers
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            code = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            raise DeployError(f"Health request failed: {url} {code}") from exc

    def retry(self, function, timeout):
        deadline = time.monotonic() + int(timeout)
        while True:
            try:
                return function()
            except DeployError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(2)

    @staticmethod
    def json_object(body):
        try:
            value = json.loads(body)
        except (ValueError, UnicodeError) as exc:
            raise DeployError("Health/config response must contain a JSON object") from exc
        if not isinstance(value, dict):
            raise DeployError("Health/config response must contain a JSON object")
        return value

    def verify_backend(self, record, *, public=False):
        config = record["config"]

        def probe(url, headers=None):
            def check():
                body, _ = self.fetch(url, headers=headers)
                value = self.json_object(body)
                if value.get("status") != "ok" or value.get("version") != record["version"]:
                    raise DeployError(
                        "Backend readiness/version does not match the requested release"
                    )

            return check

        self.retry(
            probe(
                f"http://127.0.0.1:{config['BACKEND_PORT']}/health/",
                {"Host": config["HEALTHCHECK_HOST"]},
            ),
            config["HEALTH_TIMEOUT"],
        )
        # A panel-managed API domain must reach the same backend through its public URL.
        # apply_backend runs before Nginx is updated, so only verify() requests this check.
        if (
            public
            and config.get("NGINX_PROVIDER", "none") != "none"
            and config.get("NGINX_API_SITE_FILE")
            and config["API_BASE_URL"] != "/api"
        ):
            self.retry(
                probe(config["API_BASE_URL"].rstrip("/") + "/health/"), config["HEALTH_TIMEOUT"]
            )

    def verify_entry_assets(self, entry_url, entry):
        assets = EntryAssets()
        assets.feed(entry.decode("utf-8", errors="replace"))
        site_origin = url_origin(entry_url)
        checked = set()
        for reference, media_types in assets.references:
            asset_url = urljoin(entry_url, reference)
            if url_origin(asset_url) != site_origin or (asset_url, media_types) in checked:
                continue
            body, headers = self.fetch(asset_url)
            content_type = headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            asset_path = urlsplit(asset_url).path
            if content_type not in media_types:
                raise DeployError(
                    f"Frontend entry asset {asset_path} returned unexpected "
                    f"Content-Type {content_type or '(missing)'}"
                )
            if not body:
                raise DeployError(f"Frontend entry asset {asset_path} is empty")
            checked.add((asset_url, media_types))

    def verify_frontend(self, record, *, backend_version=None):
        config = record["config"]
        origin = self.target_of(record).origin(self.record_config(record)).rstrip("/")
        release_id = record["releaseId"]

        def probe():
            for path in ("/", "/signup_login"):
                body, _ = self.fetch(origin + path)
                if f'content="{release_id}"'.encode() not in body:
                    raise DeployError(
                        "Frontend entry/deep route does not serve the requested release"
                    )
                if path == "/":
                    self.verify_entry_assets(origin + path, body)
            body, headers = self.fetch(origin + f"/releases/{release_id}/config.json")
            public = self.json_object(body)
            if (
                public.get("releaseId") != release_id
                or public.get("appVersion") != record["version"]
                or public.get("apiBaseUrl") != config["API_BASE_URL"]
            ):
                raise DeployError("Frontend public config/version does not match its entry")
            if "no-store" not in headers.get("Cache-Control", ""):
                raise DeployError("Frontend config must use Cache-Control: no-store")
            self.verify_frontend_api(config, origin, backend_version)

        self.retry(probe, config["HEALTH_TIMEOUT"])

    def verify_frontend_api(self, config, origin, backend_version):
        api = config["API_BASE_URL"]
        same_origin = api == "/api"
        api_origin = origin.rstrip("/") + api if same_origin else api
        browser_origin = url_origin(origin)
        body, headers = self.fetch(
            api_origin.rstrip("/") + "/health/", headers={"Origin": browser_origin}
        )
        api_health = self.json_object(body)
        if api_health.get("status") != "ok":
            raise DeployError("Frontend API is not ready")
        if backend_version and api_health.get("version") != backend_version:
            raise DeployError("Frontend API points to a different backend version")
        if not same_origin and headers.get("Access-Control-Allow-Origin") != browser_origin:
            raise DeployError("Backend CORS does not allow the frontend origin")

    def verify(self, state, component, allow_missing=False):
        backend_version = state.get("backend", {}).get("version")
        frontend = state.get("frontend")
        if component == "backend" and backend_version and frontend:
            # An overlapping frontend release may already be serving a new entry.
            config = frontend["config"]
            origin = self.target_of(frontend).origin(self.record_config(frontend))
            self.retry(
                lambda: self.verify_frontend_api(config, origin, backend_version),
                config["HEALTH_TIMEOUT"],
            )
        for name, function in (
            ("backend", lambda record: self.verify_backend(record, public=True)),
            (
                "frontend",
                lambda record: self.verify_frontend(
                    record, backend_version=backend_version if component == "all" else None
                ),
            ),
        ):
            if component not in ("all", name):
                continue
            if name in state:
                function(state[name])
            elif not allow_missing:
                raise DeployError(f"No managed {name} release is recorded")
