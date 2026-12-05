#!/bin/sh
set -eu

root_dir="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)"
cd "$root_dir"

if [ ! -e .git ] || ! prefix="$(git rev-parse --show-prefix 2>/dev/null)" || [ -n "$prefix" ]; then
  printf '请在本项目的 Git 工作树中运行安装脚本。\n' >&2
  exit 1
fi

for name in pre-commit commit-msg pre-push checks.py run-python.sh; do
  if [ ! -f ".githook/$name" ]; then
    printf '缺少 Hook 文件 .githook/%s。\n' "$name" >&2
    exit 1
  fi
done
if [ "${OS:-}" != Windows_NT ]; then
  chmod u+x .githook/pre-commit .githook/commit-msg .githook/pre-push
fi

# 已启用 extensions.worktreeConfig 的仓库将配置写入当前工作树。
git config --worktree --replace-all core.hooksPath .githook
printf '已配置 Git hooks（core.hooksPath=.githook）。\n'

if [ "$(git config --get core.hooksPath)" != .githook ]; then
  printf '当前 Git 命令有更高优先级的 hooksPath，请确认它会转发到仓库 Hook。\n' >&2
fi

if [ "${1:-}" = --bootstrap ]; then
  printf '\n按需安装各模块依赖。\n  Frontend 目录运行 npm ci\n  Backend 目录运行 uv sync\n'
fi
