import copy
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from .common import DeployError, atomic_write, read_env, redact, run, write_json
from .config import Config, validate_id
from .cos import CosClient, ObjectNotFound
from .release import ReleaseStore, prepare_frontend, tree_checksum


def new_release_id(version="restore"):
    prefix = re.sub(r"[^a-zA-Z0-9_-]", "-", version)[:16]
    return f"{prefix}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"


class RemoteDeployer:
    def __init__(self, config, bundle, *, runner=run):
        self.config = config
        self.root = Path(config["DEPLOY_ROOT"])
        self.bundle = Path(bundle)
        self.store = ReleaseStore(self.root / ".deploy-state")
        self.runner = runner
        self.secret_values = list(config.credentials().values())
        private = read_env(config["BACKEND_ENV_FILE"], strip_quotes=False)
        self.secret_values.extend(
            value
            for key, value in private.items()
            if any(word in key for word in ("PASSWORD", "SECRET", "TOKEN", "KEY"))
        )
        self.docker_config = None
        self.restoring = False

    def execute(self, action, component, version=None, metadata=None):
        with self.store.lock():
            previous = self.store.current()
            if action == "check":
                if not previous:
                    raise DeployError("No successful release is recorded")
                self.verify(previous, component)
                return previous
            if action == "rollback" or version:
                target = self.store.get(version) if version else self.store.previous(component)
                selected = {
                    name: copy.deepcopy(target[name])
                    for name in ("backend", "frontend")
                    if component in ("all", name) and name in target
                }
                required = ("backend", "frontend") if component == "all" else (component,)
                if any(name not in selected for name in required):
                    raise DeployError(
                        "The selected release does not contain the requested components"
                    )
                release_id = new_release_id()
                candidate = self.store.compose_state(release_id, previous, selected)
                if previous and "backend" in selected:
                    backend = previous.get("backend", {})
                    if backend.get("migrationsApplied") and not backend.get("rollbackSafe"):
                        raise DeployError(
                            "Database compatibility must be reviewed before this rollback"
                        )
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
            self.restoring = not initialize
            self.static_changed = False
            changed = []
            authentication = tempfile.TemporaryDirectory(prefix="langcoglab-docker-")
            self.docker_config = authentication.name
            try:
                self.preflight(candidate, component)
                needs_docker = component in ("all", "backend") or any(
                    item.get("frontend", {}).get("config", {}).get("FRONTEND_TARGET") == "docker"
                    for item in (candidate, previous or {})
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
                self.verify(candidate, component)
                self.store.commit(candidate)
                # A completed release stays successful when metadata cleanup is unavailable.
                with suppress(OSError):
                    self.store.prune(self.config["RETAIN_RELEASES"])
                return candidate
            except Exception as failure:
                if self.static_changed and "backend" not in changed:
                    changed.append("backend")
                recovery = "No previous application version; retain staged artifacts for diagnosis"
                try:
                    if not changed:
                        recovery = "Current application was not changed"
                    else:
                        # Try every affected component even if another component cannot recover.
                        self.restoring = True
                        failures = []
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
                            if previous
                            else "No previous application version; new applications withdrawn, "
                            "preexisting entry/static files restored; database changes retained"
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
            if self.config["FRONTEND_TARGET"] == "docker":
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
            config = Config(
                self.config.environment, {**record["config"], **self.config.credentials()}
            )
            config.preflight(name, remote=False)
            if name == "backend" and not Path(config["BACKEND_ENV_FILE"]).is_file():
                raise DeployError(
                    "Create the private backend.env on the server before updating backend"
                )
        for directory in ("logs", "media", "static"):
            (self.root / "shared" / directory).mkdir(parents=True, exist_ok=True)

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
            for key in ("FRONTEND_ROOT", "FRONTEND_PORT", "API_UPSTREAM"):
                config[key] = frontend["config"][key]
        config.update(
            BACKEND_IMAGE=backend.get(
                "image", self.config["BACKEND_IMAGE"] or "langcoglab-unmanaged:unused"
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
        for service in ("mysql", "redis"):
            if config[f"{service.upper()}_MODE"] == "docker":
                command += ["-f", str(deployment / f"compose.{service}.yml")]
        if frontend and frontend["config"]["FRONTEND_TARGET"] == "docker":
            # Prefer the frontend release's template when only that component changes.
            front_deploy = self.root / "releases" / frontend["artifactId"] / "Deploy"
            command += ["-f", str(front_deploy / "compose.frontend.yml")]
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
        if config["REDIS_MODE"] == "docker":
            password = private.get("REDIS_PASSWORD", "")
            if any(character in password for character in ("\n", "\r", "\x00")):
                raise DeployError("Redis password contains an unsupported control character")
            escaped = password.replace("\\", "\\\\").replace('"', '\\"')
            redis_config = "bind 0.0.0.0\nprotected-mode yes\ndir /data\nappendonly yes\n"
            if password:
                redis_config += f'requirepass "{escaped}"\n'
            atomic_write(self.root / "redis.conf", redis_config)
        services = [
            name for name in ("mysql", "redis") if config[f"{name.upper()}_MODE"] == "docker"
        ]
        if services:
            self.compose(
                state, ["up", "-d", "--wait", "--wait-timeout", config["HEALTH_TIMEOUT"], *services]
            )
        status = self.compose(
            state, ["run", "--rm", "--no-deps", "backend-init", "check-migrations"], check=False
        )
        if status.returncode:
            if previous and config["MIGRATION_ROLLBACK_SAFE"] != "true":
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

    def restore_static(self, state, snapshot):
        # Execute inside the application image so container-owned static files can be
        # restored by non-root SSH users too. This never mounts the media/database paths.
        code = (
            "from pathlib import Path; import shutil; "
            "target=Path('/app/Backend/static'); target.mkdir(parents=True,exist_ok=True); "
            "[(shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()) "
            "for p in target.iterdir()]; "
            "shutil.copytree('/restore/static', target, dirs_exist_ok=True)"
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
        if state.get("frontend", {}).get("config", {}).get("FRONTEND_TARGET") == "docker":
            self.compose(state, ["exec", "-T", "frontend", "nginx", "-s", "reload"], check=False)

    def cos(self, config):
        credentials = self.config.credentials()
        return CosClient(
            config["COS_BUCKET"],
            config["COS_REGION"],
            credentials["COS_SECRET_ID"],
            credentials["COS_SECRET_KEY"],
            credentials["COS_SECURITY_TOKEN"],
        )

    @staticmethod
    def frontend_location(record):
        config = record.get("config", {})
        if config.get("FRONTEND_TARGET") == "cos":
            return ("cos", config.get("COS_BUCKET"), config.get("COS_REGION"))
        return ("filesystem", config.get("FRONTEND_ROOT"))

    def backup_frontend_entry(self, state, previous):
        record = state["frontend"]
        if previous.get("frontend") and (
            self.frontend_location(record) == self.frontend_location(previous["frontend"])
        ):
            return
        config = record["config"]
        if config["FRONTEND_TARGET"] == "cos":
            try:
                content = self.cos(config).get("index.html")
            except ObjectNotFound:
                content = None
        else:
            entry = Path(config["FRONTEND_ROOT"]) / "index.html"
            content = entry.read_bytes() if entry.is_file() else None
        record["entryBackupId"] = state["releaseId"]
        record["entryPreviouslyPresent"] = content is not None
        if content is not None:
            atomic_write(
                self.root / "releases" / state["releaseId"] / "previous-entry.html", content
            )

    def restore_frontend_entry(self, record):
        config = record["config"]
        content = None
        if record.get("entryPreviouslyPresent"):
            backup = (
                self.root
                / "releases"
                / validate_id(record["entryBackupId"])
                / "previous-entry.html"
            )
            content = backup.read_bytes()
        if config["FRONTEND_TARGET"] == "cos":
            client = self.cos(config)
            if content is None:
                client.delete("index.html")
            else:
                client.put(
                    "index.html",
                    content,
                    "text/html; charset=utf-8",
                    "no-cache, max-age=0, must-revalidate",
                )
        else:
            entry = Path(config["FRONTEND_ROOT"]) / "index.html"
            if content is None:
                entry.unlink(missing_ok=True)
            else:
                atomic_write(entry, content, 0o644)

    def publish_frontend(self, record):
        config = record["config"]
        artifact = self.root / "releases" / record["artifactId"] / "frontend"
        if not artifact.is_dir():
            raise DeployError("Frontend artifact is missing")
        if tree_checksum(artifact) != record.get("artifactSha256"):
            raise DeployError("Retained frontend artifact checksum does not match")
        release_id = record["releaseId"]
        if config["FRONTEND_TARGET"] == "cos":
            import mimetypes

            client = self.cos(config)
            for file in sorted(artifact.rglob("*")):
                if not file.is_file():
                    continue
                relative = file.relative_to(artifact).as_posix()
                cache = "no-store" if relative == "config.json" else "public, max-age=60"
                if re.search(r"/[^/]+-[A-Za-z0-9_-]{8,}\.[^/]+$", "/" + relative):
                    cache = "public, max-age=31536000, immutable"
                client.put(
                    f"releases/{release_id}/{relative}",
                    file.read_bytes(),
                    mimetypes.guess_type(file.name)[0] or "application/octet-stream",
                    cache,
                )
            # Keep root entry replacement last, after its own immutable config/assets exist.
            client.put(
                "index.html",
                (artifact / "index.html").read_bytes(),
                "text/html; charset=utf-8",
                "no-cache, max-age=0, must-revalidate",
            )
        else:
            public_root = Path(config["FRONTEND_ROOT"])
            public_root.mkdir(parents=True, exist_ok=True, mode=0o755)
            destination = public_root / "releases" / release_id
            if destination.is_symlink():
                raise DeployError("Published release directory cannot be a symbolic link")
            if destination.exists():
                tree_checksum(destination)  # Refuse any symlinks before repairing public files.
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
            shutil.copytree(artifact, destination, dirs_exist_ok=True)
            if tree_checksum(destination) != record["artifactSha256"]:
                raise DeployError("Published frontend directory contains unexpected files")
            atomic_write(public_root / "index.html", (artifact / "index.html").read_bytes(), 0o644)

    def apply_frontend(self, state):
        if state["frontend"]["config"]["FRONTEND_TARGET"] == "docker":
            self.ensure_image(state, "frontend")
            self.compose(state, ["up", "-d", "--no-deps", "frontend"])
        # A previous Docker frontend may be kept as a fallback when moving to static/COS.
        # Target switching does not delete its artifacts, containers or host web configuration.

    def withdraw_missing(self, attempted, previous, component):
        for name in ("backend", "frontend"):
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
                config = frontend["config"]
                old_frontend = previous.get("frontend", {})
                if not old_frontend or self.frontend_location(frontend) != self.frontend_location(
                    old_frontend
                ):
                    self.restore_frontend_entry(frontend)
                if (
                    config["FRONTEND_TARGET"] == "docker"
                    and old_frontend.get("config", {}).get("FRONTEND_TARGET") != "docker"
                ):
                    self.compose(attempted, ["stop", "frontend"])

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
            raise DeployError(f"Health request failed: {code}") from exc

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

    def verify_backend(self, record):
        config = record["config"]

        def probe():
            body, _ = self.fetch(
                f"http://127.0.0.1:{config['BACKEND_PORT']}/health/",
                headers={"Host": config["HEALTHCHECK_HOST"]},
            )
            value = self.json_object(body)
            if value.get("status") != "ok" or value.get("version") != record["version"]:
                raise DeployError("Backend readiness/version does not match the requested release")

        self.retry(probe, config["HEALTH_TIMEOUT"])

    def verify_frontend(self, record):
        config = record["config"]
        origin = (
            config["COS_FRONTEND_URL"]
            if config["FRONTEND_TARGET"] == "cos"
            else config["FRONTEND_URL"]
        )
        if not origin:
            origin = f"http://127.0.0.1:{config['FRONTEND_PORT']}"
        release_id = record["releaseId"]

        def probe():
            for path in ("/", "/signup_login"):
                body, _ = self.fetch(origin.rstrip("/") + path)
                if f'content="{release_id}"'.encode() not in body:
                    raise DeployError(
                        "Frontend entry/deep route does not serve the requested release"
                    )
            body, headers = self.fetch(origin.rstrip("/") + f"/releases/{release_id}/config.json")
            public = self.json_object(body)
            if (
                public.get("releaseId") != release_id
                or public.get("appVersion") != record["version"]
                or public.get("apiBaseUrl") != config["API_BASE_URL"]
            ):
                raise DeployError("Frontend public config/version does not match its entry")
            if "no-store" not in headers.get("Cache-Control", ""):
                raise DeployError("Frontend config must use Cache-Control: no-store")
            api = config["API_BASE_URL"]
            same_origin = api == "/api"
            api_origin = origin.rstrip("/") + api if same_origin else api
            parsed = urlsplit(origin)
            browser_origin = f"{parsed.scheme}://{parsed.netloc}"
            body, headers = self.fetch(
                api_origin.rstrip("/") + "/health/", headers={"Origin": browser_origin}
            )
            api_health = self.json_object(body)
            if api_health.get("status") != "ok":
                raise DeployError("Frontend API is not ready")
            expected = getattr(self, "required_backend_version", None)
            if expected and api_health.get("version") != expected:
                raise DeployError("Frontend API points to a different backend version")
            if not same_origin and (
                headers.get("Access-Control-Allow-Origin") != browser_origin
                or headers.get("Access-Control-Allow-Credentials") != "true"
            ):
                raise DeployError(
                    "Backend CORS does not allow the frontend origin with credentials"
                )

        self.retry(probe, config["HEALTH_TIMEOUT"])

    def verify(self, state, component, allow_missing=False):
        self.required_backend_version = state.get("backend", {}).get("version")
        if component == "backend" and state.get("frontend"):
            self.verify_frontend(state["frontend"])
        for name, function in (
            ("backend", self.verify_backend),
            ("frontend", self.verify_frontend),
        ):
            if component not in ("all", name):
                continue
            if name in state:
                function(state[name])
            elif not allow_missing:
                raise DeployError(f"No managed {name} release is recorded")
