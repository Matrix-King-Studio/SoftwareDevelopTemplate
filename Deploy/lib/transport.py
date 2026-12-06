"""SSH access to the deployment server; credentials only travel through standard input."""

import json
import re
import shlex
import shutil
import tarfile

from .common import ROOT, DeployError, local_path, redact, run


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
        f"UserKnownHostsFile={local_path(config['SSH_KNOWN_HOSTS_FILE'])}",
        "-o",
        "ConnectTimeout=15",
    ]
    if config["SSH_KEY_FILE"]:
        arguments += ["-i", str(local_path(config["SSH_KEY_FILE"])), "-o", "IdentitiesOnly=yes"]
    return arguments


def ssh(config, remote_command, *, input_text=None, secrets=(), check=True):
    require_tools("ssh")
    target = f"{config['REMOTE_USER']}@{config['REMOTE_HOST']}"
    return run(
        ["ssh", *ssh_options(config), target, remote_command],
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


def transfer(config, action, arguments, packet, bundle, *, secrets=()):
    """Upload one compressed bundle and run the remote controller with a JSON packet."""
    require_tools("ssh", "scp")
    archive = bundle.with_name(f"{bundle.name}.tar.gz")
    with tarfile.open(archive, "w:gz", compresslevel=6) as stream:
        stream.add(bundle, arcname=bundle.name)
    secrets = [*config.credentials().values(), *secrets]
    remote_dir = ssh(config, "umask 077; mktemp -d /tmp/apptemplate-deploy.XXXXXXXX").stdout.strip()
    if not re.fullmatch(r"/tmp/apptemplate-deploy\.[a-zA-Z0-9]+", remote_dir):  # nosec B108
        raise DeployError("Remote temporary directory was not valid")
    try:
        host = config["REMOTE_HOST"]
        scp_target = f"{config['REMOTE_USER']}@{f'[{host}]' if ':' in host else host}"
        print(
            f"Uploading compressed deployment bundle ({archive.stat().st_size:,} bytes)...",
            flush=True,
        )
        run(
            [
                "scp",
                *ssh_options(config, scp=True),
                str(archive),
                f"{scp_target}:{remote_dir}/",
            ],
        )
        print("Deployment bundle uploaded.", flush=True)
        unpack = [
            "tar",
            "-xzf",
            f"{remote_dir}/{archive.name}",
            "--no-same-owner",
            "--no-same-permissions",
            "-C",
            remote_dir,
        ]
        remote_script = f"{remote_dir}/{bundle.name}/Deploy/scripts/remote.py"
        command = ["python3", remote_script, action, config.environment, *arguments]
        completed = ssh(
            config,
            f"{shlex.join(unpack)} && {shlex.join(command)}",
            input_text=json.dumps(packet),
            secrets=secrets,
        )
        output = redact(completed.stdout.strip(), secrets)
        if output:
            print(output)
        return output
    finally:
        # This path was created by this invocation and validated before any recursive cleanup.
        ssh(config, "rm -rf -- " + shlex.quote(remote_dir), check=False)


def run_python(config, source, arguments=()):
    """Run a standalone, read-only Python script on the server from standard input."""
    command = shlex.join(["python3", "-", *arguments])
    return ssh(config, command, input_text=source).stdout
