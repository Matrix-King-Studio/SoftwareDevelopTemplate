#!/bin/sh
# 启用仓库自带的 Git hooks。用法为 sh scripts/install-git-hooks.sh。

set -eu

ROOT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)"
cd "$ROOT_DIR"

if [ "$(git rev-parse --show-toplevel 2>/dev/null)" != "$ROOT_DIR" ]; then
  printf '请在项目的 Git 工作树中运行安装脚本。\n' >&2
  exit 1
fi

for file in checks.py pre-commit commit-msg pre-push; do
  if [ ! -f ".githook/$file" ]; then
    printf '缺少 Hook 文件 %s。\n' ".githook/$file" >&2
    exit 1
  fi
done
chmod +x .githook/pre-commit .githook/commit-msg .githook/pre-push

# 默认写入仓库配置。启用 extensions.worktreeConfig 时写入当前工作树的配置。
git config --worktree --replace-all core.hooksPath .githook
printf '已配置 Git hooks（core.hooksPath=.githook）。\n'

if [ "$(git config --get core.hooksPath)" != .githook ]; then
  printf '当前 Git 命令有更高优先级的 hooksPath，请确认它会转发到仓库 Hook。\n' >&2
fi
