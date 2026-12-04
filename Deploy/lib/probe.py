"""Read-only server inspection used by ``deploy.sh init``.

The wizard sends this file over SSH and runs ``python3 - DOMAIN...``. It only reads
versions, panel directories and site configuration files, and prints one JSON object.
"""

import json
import platform
import re
import subprocess
import sys
from pathlib import Path

BT_CONFIG_DIR = "/www/server/panel/vhost/nginx"
BT_NGINX = "/www/server/nginx/sbin/nginx"
SERVER_NAME = re.compile(r"^\s*server_name\s+([^;]+);", re.M)
INCLUDE = re.compile(r"^\s*include\s+([^;\s]+);", re.M)
ROOT = re.compile(r"^\s*root\s+([^;\s]+);", re.M)


def run(arguments):
    try:
        completed = subprocess.run(
            arguments,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return completed.returncode, completed.stdout.strip()


def docker_versions():
    code, docker = run(["docker", "version", "--format", "{{.Server.Version}}"])
    compose_code, compose = run(["docker", "compose", "version", "--short"])
    return (docker if code == 0 else None), (compose.lstrip("v") if compose_code == 0 else None)


def openresty_containers():
    code, names = run(["docker", "ps", "--format", "{{.Names}}"])
    containers = []
    for name in names.splitlines() if code == 0 else ():
        if "openresty" not in name.lower():
            continue
        code, output = run(["docker", "inspect", "--format", "{{json .Mounts}}", name])
        try:
            mounts = json.loads(output) if code == 0 else []
        except ValueError:
            mounts = []
        mapping = {
            item["Destination"]: item["Source"]
            for item in mounts
            if item.get("Destination") and item.get("Source")
        }
        conf = next(
            (source for target, source in mapping.items() if target.endswith("/conf.d")), None
        )
        containers.append(
            {"name": name, "www": mapping.get("/www"), "conf": conf, "mounts": mapping}
        )
    return containers


def host_path(path, mounts):
    """Translate a container path to the host path using the longest matching mount."""
    best = None
    for target, source in mounts.items():
        prefix = target.rstrip("/")
        if (path == prefix or path.startswith(prefix + "/")) and (
            best is None or len(prefix) > len(best[0])
        ):
            best = (prefix, source.rstrip("/"))
    return best[1] + path[len(best[0]) :] if best else None


def scan_sites(directory, domains, provider, mounts=None):
    sites = {}
    try:
        files = sorted(Path(directory).glob("*.conf"))
    except OSError:
        return sites
    for file in files:
        try:
            text = file.read_text(errors="replace")
        except OSError:
            continue
        names = set()
        for match in SERVER_NAME.finditer(text):
            names.update(match.group(1).split())
        for domain in domains:
            if domain not in names or domain in sites:
                continue
            include = next((item for item in INCLUDE.findall(text) if "rewrite" in item), None)
            root = next(iter(ROOT.findall(text)), None)
            if mounts is not None:
                include = host_path(include, mounts) if include else None
                root = host_path(root, mounts) if root else None
            sites[domain] = {
                "provider": provider,
                "config": str(file),
                "include": include,
                "root": root,
            }
    return sites


def main(domains):
    docker, compose = docker_versions()
    code, user = run(["id", "-un"])
    result = {
        "user": user if code == 0 else None,
        "python": platform.python_version(),
        "docker": docker,
        "compose": compose,
        "bt": Path(BT_NGINX).exists() and Path(BT_CONFIG_DIR).is_dir(),
        "onepanel": [],
        "sites": {},
    }
    if result["bt"]:
        result["sites"].update(scan_sites(BT_CONFIG_DIR, domains, "bt"))
    for container in openresty_containers() if docker else ():
        result["onepanel"].append(
            {"container": container["name"], "www": container["www"], "conf": container["conf"]}
        )
        if container["conf"]:
            found = scan_sites(container["conf"], domains, "1panel", container["mounts"])
            for domain, site in found.items():
                site["container"] = container["name"]
                result["sites"].setdefault(domain, site)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main([item for item in sys.argv[1:] if re.fullmatch(r"[A-Za-z0-9.-]+", item)])
