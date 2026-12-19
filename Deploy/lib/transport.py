"""SSH access to the deployment server; credentials only travel through standard input."""

import json
import posixpath
import re
import shlex
import shutil
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .common import ROOT, DeployError, local_path, redact, run


def require_tools(*names):
    missing = [name for name in names if not shutil.which(name)]
    if missing:
        raise DeployError("Missing local tools: " + ", ".join(missing))


def ssh_options(config, *, scp=False, control_path=None):
    arguments = [
        "-F",
        "none",
        "-P" if scp else "-p",
        config["SSH_PORT"],
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={local_path(config['SSH_KNOWN_HOSTS_FILE'])}",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ConnectionAttempts=1",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
    ]
    if config["SSH_KEY_FILE"]:
        arguments += ["-i", str(local_path(config["SSH_KEY_FILE"])), "-o", "IdentitiesOnly=yes"]
    if control_path:
        arguments += [
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPath={control_path}",
            "-o",
            "ControlPersist=yes",
        ]
    return arguments


def establish_ssh_master(command, *, secrets=(), attempts=5):
    """Retry only transient transport closes before reusing one SSH connection."""
    transient_markers = (
        "connection closed by",
        "connection reset by",
        "connection timed out",
    )
    permanent_markers = (
        "permission denied",
        "host key verification failed",
        "remote host identification has changed",
        "no matching",
    )
    for attempt in range(1, attempts + 1):
        completed = run(command + ["true"], secrets=secrets, check=False)
        if completed.returncode == 0:
            return
        diagnostic = completed.stderr or completed.stdout
        lowered = diagnostic.lower()
        transient = (
            completed.returncode == 255
            and any(marker in lowered for marker in transient_markers)
            and not any(marker in lowered for marker in permanent_markers)
        )
        if attempt == attempts or not transient:
            raise DeployError(
                f"Unable to establish SSH master connection after {attempt} attempt(s): "
                f"{redact(diagnostic, secrets)}"
            )
        delay = min(2 ** (attempt - 1), 8)
        print(
            f"SSH connection temporarily unavailable, retrying in {delay}s "
            f"({attempt + 1}/{attempts})...",
            flush=True,
        )
        time.sleep(delay)


@contextmanager
def ssh_connection(config, *, secrets=()):
    """Verify SSH reachability and keep a multiplexed master open until exit."""
    require_tools("ssh")
    target = f"{config['REMOTE_USER']}@{config['REMOTE_HOST']}"
    with tempfile.TemporaryDirectory(prefix="apptemplate-ssh-") as connection_dir:
        control_path = str(Path(connection_dir) / "control")
        command = ["ssh", *ssh_options(config, control_path=control_path), target]
        try:
            establish_ssh_master(command, secrets=secrets)
            yield control_path
        finally:
            run(
                ["ssh", *ssh_options(config, control_path=control_path), "-O", "exit", target],
                secrets=secrets,
                check=False,
            )


def ssh(config, remote_command, *, input_text=None, secrets=(), check=True, control_path=None):
    require_tools("ssh")
    target = f"{config['REMOTE_USER']}@{config['REMOTE_HOST']}"
    return run(
        ["ssh", *ssh_options(config, control_path=control_path), target, remote_command],
        input_text=input_text,
        secrets=secrets,
        check=check,
    )


def copy_controller(destination):
    """Copy only controller code and Compose templates; Deploy/config never leaves this host."""
    deployment = destination / "Deploy"
    deployment.mkdir()
    for name in ("lib", "scripts", "nginx"):
        source = ROOT / "Deploy" / name
        if source.is_dir():
            shutil.copytree(
                source,
                deployment / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
    for source in (ROOT / "Deploy").glob("compose*.yml"):
        shutil.copy2(source, deployment / source.name)


def upload_cache_key(action, arguments):
    if action != "update" or "--version" in arguments:
        return "controller"
    if "--component" in arguments:
        index = arguments.index("--component")
        if index + 1 < len(arguments):
            return arguments[index + 1]
    return "all"


def transfer(config, action, arguments, packet, bundle, *, secrets=(), control_path=None):
    """Upload the bundle with incremental compressed rsync and run the remote controller."""
    require_tools("ssh", "rsync")
    secrets = [*config.credentials().values(), *secrets]
    target = f"{config['REMOTE_USER']}@{config['REMOTE_HOST']}"
    remote_tmp_root = posixpath.dirname(config["DEPLOY_ROOT"])
    remote_tmp_template = posixpath.join(remote_tmp_root, ".apptemplate-deploy.XXXXXXXX")
    remote_cache_root = posixpath.join(config["DEPLOY_ROOT"], ".upload-cache")
    remote_cache_dir = posixpath.join(remote_cache_root, upload_cache_key(action, arguments))

    with ExitStack() as contexts:
        if control_path is None:
            control_path = contexts.enter_context(ssh_connection(config, secrets=secrets))
        command = ["ssh", *ssh_options(config, control_path=control_path), target]
        establish_ssh_master(command, secrets=secrets)
        remote_dir = run(
            command
            + [
                "umask 077; mkdir -p -- "
                + shlex.quote(remote_tmp_root)
                + " "
                + shlex.quote(remote_cache_dir)
                + " && d=$(mktemp -d -- "
                + shlex.quote(remote_tmp_template)
                + ") && mkdir -p -- \"$d\"/"
                + shlex.quote(bundle.name)
                + " && printf '%s\\n' \"$d\""
            ],
            secrets=secrets,
        ).stdout.strip()
        expected_remote_dir = (
            re.escape(remote_tmp_root) + r"/\.apptemplate-deploy\.[a-zA-Z0-9]+"
        )
        if not re.fullmatch(expected_remote_dir, remote_dir):
            raise DeployError("Remote temporary directory was not valid")

        upload_succeeded = False
        try:
            host = config["REMOTE_HOST"]
            upload_host = f"[{host}]" if ":" in host else host
            upload_target = f"{config['REMOTE_USER']}@{upload_host}:{remote_dir}/{bundle.name}/"
            remote_shell = " ".join(
                "'" + argument.replace("'", "''") + "'" for argument in command[:-1]
            )
            print("Uploading deployment bundle via incremental rsync...", flush=True)
            run(
                [
                    "rsync",
                    "--recursive",
                    "--perms",
                    "--checksum",
                    "--compress",
                    "--timeout=120",
                    "--stats",
                    "-s",
                    f"--link-dest={remote_cache_dir}",
                    "--rsh",
                    remote_shell,
                    "--",
                    f"{bundle}/",
                    upload_target,
                ],
                secrets=secrets,
            )
            upload_succeeded = True
            print("Deployment bundle uploaded.", flush=True)

            remote_script = f"{remote_dir}/{bundle.name}/Deploy/scripts/remote.py"
            remote_args = ["python3", remote_script, action, config.environment, *arguments]
            completed = run(
                command + [shlex.join(remote_args)],
                input_text=json.dumps(packet),
                secrets=secrets,
            )
            output = redact(completed.stdout.strip(), secrets)
            if output:
                print(output)
            return output
        finally:
            # This path was created by this invocation and validated before any recursive cleanup.
            if upload_succeeded:
                remote_bundle = posixpath.join(remote_dir, bundle.name)
                q_cache_root = shlex.quote(remote_cache_root)
                q_cache_dir = shlex.quote(remote_cache_dir)
                q_remote_bundle = shlex.quote(remote_bundle)
                q_remote_dir = shlex.quote(remote_dir)
                cleanup_script = (
                    f"if [ -d {q_remote_bundle} ]; then "
                    f"umask 077; mkdir -p -- {q_cache_root} && "
                    f"old={q_cache_dir}.old.$$; "
                    f'rm -rf -- "$old"; '
                    f"if [ -e {q_cache_dir} ]; then mv -- {q_cache_dir} \"$old\"; fi; "
                    f"if mv -- {q_remote_bundle} {q_cache_dir}; then "
                    f'rm -rf -- "$old"; '
                    f'elif [ -e "$old" ]; then '
                    f'mv -- "$old" {q_cache_dir}; fi; '
                    f"fi; "
                    f"rm -rf -- {q_remote_dir}"
                )
            else:
                cleanup_script = "rm -rf -- " + shlex.quote(remote_dir)
            run(command + [cleanup_script], secrets=secrets, check=False)


def run_python(config, source, arguments=()):
    """Run a standalone, read-only Python script on the server from standard input."""
    command = shlex.join(["python3", "-", *arguments])
    return ssh(config, command, input_text=source).stdout
