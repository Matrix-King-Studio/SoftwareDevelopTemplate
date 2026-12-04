"""Shared publishing for targets that serve the frontend from a server directory."""

import shutil
from pathlib import Path

from ..common import DeployError, atomic_write
from ..plugins import FrontendTarget
from ..release import tree_checksum


class FilesystemTarget(FrontendTarget):
    def location(self, config):
        return ("filesystem", config["FRONTEND_ROOT"])

    def read_entry(self, deployer, config):
        entry = Path(config["FRONTEND_ROOT"]) / "index.html"
        return entry.read_bytes() if entry.is_file() else None

    def write_entry(self, deployer, config, content):
        entry = Path(config["FRONTEND_ROOT"]) / "index.html"
        if content is None:
            entry.unlink(missing_ok=True)
        else:
            atomic_write(entry, content, 0o644)

    def publish(self, deployer, record, artifact):
        public_root = Path(record["config"]["FRONTEND_ROOT"])
        public_root.mkdir(parents=True, exist_ok=True, mode=0o755)
        destination = public_root / "releases" / record["releaseId"]
        if destination.is_symlink():
            raise DeployError("Published release directory cannot be a symbolic link")
        if destination.exists():
            tree_checksum(destination)  # Refuse any symlinks before repairing public files.
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        shutil.copytree(artifact, destination, dirs_exist_ok=True)
        if tree_checksum(destination) != record["artifactSha256"]:
            raise DeployError("Published frontend directory contains unexpected files")
        # The root entry is replaced last, after its versioned assets and config exist.
        atomic_write(public_root / "index.html", (artifact / "index.html").read_bytes(), 0o644)
