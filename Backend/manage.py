#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""

import os
import subprocess
import sys


def load_hook_config(base_dir):
    """读取 Django 的 Hook 安装开关。

    优先级: 进程环境变量 > .git-hooks.config.local > .git-hooks.config
    """
    loaded = {}
    for file_name in (".git-hooks.config.local", ".git-hooks.config"):
        config_path = os.path.join(base_dir, file_name)
        if not os.path.exists(config_path):
            continue

        with open(config_path, encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue

                if line.startswith("export "):
                    line = line[7:].strip()

                if "=" not in line:
                    continue

                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip()

                # 去除行内注释
                if " #" in value:
                    value = value.split(" #", 1)[0].strip()

                # 去除外层引号
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                    value = value[1:-1]

                if key != "HOOKS_AUTO_INSTALL" or key in os.environ or key in loaded:
                    continue

                loaded[key] = value

    return loaded


def is_truthy(value):
    """判断配置值是否表示启用状态。"""
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def ensure_git_hooks():
    """提示启用 .githook，或在 HOOKS_AUTO_INSTALL 开启时调用安装脚本。"""
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    git_dir = os.path.join(base_dir, ".git")

    # 支持 worktree: .git 可能是文件而非目录
    if not (os.path.isdir(git_dir) or os.path.isfile(git_dir)):
        return

    # 加载配置
    config = load_hook_config(base_dir)
    for key, value in config.items():
        os.environ.setdefault(key, value)

    # 读取项目配置，开发工具的命令级转发入口独立于仓库配置。
    try:
        for scope in ("--worktree", "--local"):
            result = subprocess.run(
                ["git", "config", scope, "--get", "core.hooksPath"],
                cwd=base_dir,
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                break
    except OSError:
        return

    if result.stdout.strip() == ".githook":
        return

    if os.name == "nt":
        installer = os.path.join(base_dir, "scripts", "install-git-hooks.ps1")
        shell = ["pwsh", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File"]
        install_hint = r"在仓库根目录的 PowerShell 7 运行 .\scripts\install-git-hooks.ps1"
    else:
        installer = os.path.join(base_dir, "scripts", "install-git-hooks.sh")
        shell = ["sh"]
        install_hint = "在仓库根目录运行 bash scripts/install-git-hooks.sh"
    if not os.path.exists(installer):
        return

    auto = is_truthy(os.environ.get("HOOKS_AUTO_INSTALL", "0"))
    if not auto:
        print(f"ℹ️  如需启用仓库 Git hooks，请{install_hint}。")
        return

    print("🛠️  [自动配置] 正在安装仓库级 Git hooks...")
    try:
        subprocess.run([*shell, installer], cwd=base_dir, check=True)
        print("✅ Git hooks 安装成功!")
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"⚠️  Git hooks 自动安装失败。请{install_hint}。{exc}")


def main():
    """Run administrative tasks."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "Backend.settings.dev")

    # 执行 Django 命令前,先检测仓库级 Git hooks 是否启用(默认仅提示)。
    ensure_git_hooks()

    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
