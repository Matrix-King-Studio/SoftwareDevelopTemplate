import copy
import fcntl
import hashlib
import html
import json
import re
import shutil
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

from .common import DeployError, atomic_write, write_json
from .validate import validate_id


def tree_checksum(directory):
    """Hash names and contents, independent of timestamps and file ownership."""
    directory = Path(directory)
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise DeployError("Release artifacts cannot contain symbolic links")
        if path.is_file():
            file_digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    file_digest.update(block)
            digest.update(path.relative_to(directory).as_posix().encode() + b"\x00")
            digest.update(file_digest.digest())
    return digest.hexdigest()


def prepare_frontend(source, destination, release_id, app_version, api_base_url):
    """Bind HTML, public configuration and every entry asset to an immutable release."""
    validate_id(release_id, "release ID")
    source, destination = Path(source), Path(destination)
    if not (source / "index.html").is_file():
        raise DeployError("Frontend artifact must contain index.html")
    for path in source.rglob("*"):
        if path.is_symlink():
            raise DeployError("Frontend artifact cannot contain symbolic links")
    shutil.copytree(source, destination)
    entry = (destination / "index.html").read_text()
    prefix = f"/releases/{release_id}/"

    def replace_asset(match):
        attribute, quote, value = match.groups()
        if value.startswith(("http:", "https:", "//", "data:", "#")):
            return match.group(0)
        relative = value.removeprefix("./").lstrip("/")
        if relative.startswith("src/") or ".." in Path(relative).parts:
            raise DeployError("Publish compiled frontend artifacts, not development source")
        return f"{attribute}={quote}{prefix}{relative}{quote}"

    entry = re.sub(r"""(src|href)=(['"])(.*?)\2""", replace_asset, entry)
    metadata = (
        f'<meta name="apptemplate-release" content="{html.escape(release_id)}">\n'
        f'<meta name="apptemplate-config" content="{prefix}config.json">\n'
    )
    if "</head>" not in entry:
        raise DeployError("Frontend index.html must contain a head element")
    entry = entry.replace("</head>", metadata + "</head>", 1)
    atomic_write(destination / "index.html", entry, 0o644)
    write_json(
        destination / "config.json",
        {"apiBaseUrl": api_base_url, "releaseId": release_id, "appVersion": app_version},
        0o644,
    )
    for path in destination.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
    destination.chmod(0o755)


class ReleaseStore:
    """A private, per-environment state store. Only successful states become current."""

    def __init__(self, root):
        self.root = Path(root)

    @contextmanager
    def lock(self, name="lock", *, shared=False, wait=False):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        if not wait:
            mode |= fcntl.LOCK_NB
        with (self.root / name).open("a") as stream:
            try:
                fcntl.flock(stream, mode)
            except BlockingIOError as exc:
                raise DeployError("Another local/CI release holds this environment lock") from exc
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    @contextmanager
    def component_lock(self, component):
        # Coordinate with combined releases and older controllers using the environment lock.
        with self.lock(shared=True, wait=True), self.lock(f"{component}.lock", wait=True):
            yield

    def current(self):
        path = self.root / "current.json"
        return json.loads(path.read_text()) if path.exists() else None

    def get(self, release_id):
        validate_id(release_id, "release ID")
        path = self.root / "history" / f"{release_id}.json"
        if not path.is_file():
            raise DeployError("The requested successful release is not retained")
        state = json.loads(path.read_text())
        if state.get("schema") != 1 or state.get("releaseId") != release_id:
            raise DeployError("Invalid release state")
        return state

    def previous(self, component="all"):
        current = self.current()
        if not current or not current.get("previousId"):
            raise DeployError("There is no previous successful release")
        previous_id = current["previousId"]
        visited = set()
        while previous_id and previous_id not in visited:
            visited.add(previous_id)
            previous = self.get(previous_id)
            if component == "all" or (
                previous.get(component)
                and previous[component].get("artifactId")
                != current.get(component, {}).get("artifactId")
            ):
                return previous
            previous_id = previous.get("previousId")
        raise DeployError(f"There is no different retained {component} release")

    def compose_state(self, release_id, previous, components):
        validate_id(release_id, "release ID")
        state = copy.deepcopy(previous or {})
        state.update(
            schema=1,
            releaseId=release_id,
            previousId=previous["releaseId"] if previous else None,
            createdAt=datetime.now(timezone.utc).isoformat(),
        )
        state.update(copy.deepcopy(components))
        return state

    def commit(self, state):
        path = self.root / "history" / f"{validate_id(state['releaseId'])}.json"
        if path.exists():
            raise DeployError("Release ID already exists")
        write_json(path, state)
        try:
            write_json(self.root / "current.json", state)
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def record_success(self, release_id, components, retain):
        with self.lock("current.lock", wait=True):
            state = self.compose_state(release_id, self.current(), components)
            self.commit(state)
            # Cleanup must not invalidate an already committed release.
            with suppress(OSError):
                self.prune(retain)
            return state

    def record_failure(self, release_id, error, previous, recovery=None):
        write_json(
            self.root / "failed" / f"{validate_id(release_id)}.json",
            {"releaseId": release_id, "error": error, "previous": previous, "recovery": recovery},
        )

    def prune(self, retain):
        paths = sorted(
            (self.root / "history").glob("*.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for path in paths[int(retain) :]:
            path.unlink()
        # Immutable public assets/images are not deleted mechanically with metadata.
        # Retained states can refer to artifacts created by much older component updates.
