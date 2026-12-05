"""Write deployment secrets for GitHub Actions through the gh CLI; values go through stdin."""

import re
import shutil
from pathlib import Path

from .common import ROOT, DeployError, local_path, run
from .config import local_keys
from .registry import MINIPROGRAM
from .transport import ssh

CONFIG_DIR = ROOT / "Deploy/config"


def secret_prefix(environment):
    return re.sub(r"[^A-Z0-9]", "_", environment.upper())


def gh_ready():
    if not shutil.which("gh"):
        return False, "未安装 GitHub CLI（gh）"
    if run(["gh", "auth", "status"], cwd=ROOT, check=False).returncode:
        return False, "gh 未登录，请先运行 gh auth login"
    return True, ""


def repository():
    name = run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"], cwd=ROOT
    ).stdout.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise DeployError("无法确定当前 GitHub 仓库")
    return name


def ci_config_text(path):
    """The deployment config without local-only paths; Actions provides its own key files."""
    skip = set(local_keys())
    lines = []
    for line in Path(path).read_text().splitlines():
        stripped = line.strip()
        key = stripped.split("=", 1)[0].strip() if "=" in stripped else ""
        if not stripped.startswith("#") and key in skip:
            continue
        lines.append(line)
    return "\n".join(lines).rstrip() + "\n"


def known_hosts_text(config):
    host, port = config["REMOTE_HOST"], config["SSH_PORT"]
    target = host if port == "22" else f"[{host}]:{port}"
    path = local_path(config["SSH_KNOWN_HOSTS_FILE"])
    result = run(["ssh-keygen", "-F", target, "-f", str(path)], check=False)
    entries = [line for line in result.stdout.splitlines() if line and not line.startswith("#")]
    if not entries:
        raise DeployError(f"{path} 中没有 {target} 的主机指纹，请先运行 deploy.sh init 核对指纹")
    return "\n".join(entries) + "\n"


def ci_deploy_key(config, wizard):
    """Create a dedicated, passphrase-free key for Actions and authorize it on the server."""
    key = CONFIG_DIR / f"{config.environment}.deploy_key"
    public = key.with_name(key.name + ".pub")
    if not key.is_file():
        comment = f"apptemplate-{config.environment}-github-actions"
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(key)])
    target = f"{config['REMOTE_USER']}@{config['REMOTE_HOST']}"
    if not wizard.confirm(
        f"把 CI 专用公钥 {public.name} 加入 {target} 的 ~/.ssh/authorized_keys？", True
    ):
        raise DeployError("未安装 CI 公钥")
    script = (
        "umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && key=$(cat) && "
        '{ grep -qxF "$key" ~/.ssh/authorized_keys || '
        'printf "%s\\n" "$key" >> ~/.ssh/authorized_keys; }'
    )
    ssh(config, script, input_text=public.read_text())
    # Confirm that the new key alone can log in before storing it for Actions.
    ssh(dict(config.values, SSH_KEY_FILE=str(key)), "true")
    return key.read_text()


def run_secrets(config, console, config_path=None):
    from .wizard import Wizard

    ready, reason = gh_ready()
    if not ready:
        raise DeployError(reason)
    wizard = Wizard(console, config.environment)
    environment = config.environment
    prefix = secret_prefix(environment)
    path = Path(config_path) if config_path else CONFIG_DIR / f"{environment}.env"
    values = {f"{prefix}_DEPLOY_CONFIG": ci_config_text(path)}
    current = config["SSH_KEY_FILE"]
    mode = wizard.choice(
        f"{environment}：GitHub Actions 登录服务器使用的 SSH 私钥：",
        [
            ("dedicated", "生成 CI 专用密钥并加入服务器 authorized_keys（推荐）"),
            ("current", f"使用当前私钥 {current or '（未设置）'}（必须没有口令）"),
        ],
        "dedicated",
    )
    if mode == "dedicated":
        values[f"{prefix}_SSH_PRIVATE_KEY"] = ci_deploy_key(config, wizard)
    elif current and local_path(current).is_file():
        values[f"{prefix}_SSH_PRIVATE_KEY"] = local_path(current).read_text()
    else:
        raise DeployError("SSH_KEY_FILE 未设置或文件不存在")
    values[f"{prefix}_SSH_KNOWN_HOSTS"] = known_hosts_text(config)
    backend = CONFIG_DIR / f"{environment}.backend.env"
    if backend.is_file() and wizard.confirm(
        "同时保存 backend.env，由 Actions 在每次发布后端前同步到服务器？"
        "（选否则 Actions 只使用服务器上已有的 backend.env）",
        False,
    ):
        values[f"{prefix}_BACKEND_ENV"] = backend.read_text()
    if MINIPROGRAM and config["MP_ENABLED"] == "true":
        key = config["MP_PRIVATE_KEY_FILE"]
        if key and local_path(key).is_file():
            values[f"{prefix}_MP_PRIVATE_KEY"] = local_path(key).read_text()
        else:
            console.say(f"  未找到小程序上传密钥，跳过 {prefix}_MP_PRIVATE_KEY")
    repo = repository()
    console.say(f"将写入仓库 {repo} 的 Secrets：")
    for name in values:
        console.say(f"  - {name}")
    if not wizard.confirm("确认写入？同名 Secret 会被覆盖", False):
        console.say("  已取消。")
        return 0
    for name, value in values.items():
        run(
            ["gh", "secret", "set", name, "--repo", repo],
            cwd=ROOT,
            input_text=value,
            secrets=[value],
        )
    console.say("  已写入。")
    return 0
