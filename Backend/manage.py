#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import subprocess
import sys


def load_hook_config(base_dir):
    """读取仓库级 Hook 配置(.git-hooks.config.local 优先于 .git-hooks.config)。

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

                if key in os.environ or key in loaded:
                    continue

                loaded[key] = value

    return loaded


def is_truthy(value):
    """判断配置值是否表示启用状态。"""
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def ensure_git_hooks():
    """检测仓库级 Git hooks(.husky/)是否已启用,未启用时提示或自动安装。

    本项目通过 .husky/ 目录管理 pre-commit / commit-msg / pre-push / post-merge / pre-rebase。
    安装方式:
    - 通用:``sh scripts/install-git-hooks.sh``(不依赖 npm,纯 git config)
    - 初始化:``sh scripts/bootstrap.sh``(完整初始化流程)

    默认仅"提示",不擅自修改 git 配置;将 .git-hooks.config 中的 ``HOOKS_AUTO_INSTALL`` 设为 1,
    或设置同名环境变量为 1 时,才自动执行安装脚本。
    """
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    git_dir = os.path.join(base_dir, ".git")

    # 支持 worktree: .git 可能是文件而非目录
    if not (os.path.isdir(git_dir) or os.path.isfile(git_dir)):
        return

    # 加载配置
    config = load_hook_config(base_dir)
    for key, value in config.items():
        os.environ.setdefault(key, value)

    # 读取当前 hooksPath
    try:
        hooks_path = subprocess.run(
            ["git", "config", "--get", "core.hooksPath"],
            cwd=base_dir,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return

    if hooks_path == ".husky":
        return

    installer = os.path.join(base_dir, "scripts", "install-git-hooks.sh")
    if not os.path.exists(installer):
        return

    auto = is_truthy(os.environ.get("HOOKS_AUTO_INSTALL", "0"))
    if not auto:
        print(
            "ℹ️  未启用仓库级 Git hooks(.husky/)。"
            "如需启用,执行: sh scripts/install-git-hooks.sh"
        )
        return

    print("🛠️  [自动配置] 正在安装仓库级 Git hooks...")
    try:
        subprocess.run(["sh", installer], cwd=base_dir, check=True)
        print("✅ Git hooks 安装成功!")
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  Git hooks 自动安装失败,请手动执行 sh scripts/install-git-hooks.sh。错误: {exc}")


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
