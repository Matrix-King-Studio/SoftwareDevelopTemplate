#!/usr/bin/env sh
# LangcogLab 仓库初始化脚本
# 首次 clone 后执行,完成 Git hooks 安装并提示后续依赖安装步骤

set -eu

ROOT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)"

cd "$ROOT_DIR"

echo "=== LangcogLab 仓库初始化 ==="
echo ""
echo "[1/2] 安装仓库级 Git hooks..."
sh scripts/install-git-hooks.sh

echo ""
echo "[2/2] 初始化完成。后续请按需安装各模块依赖:"
echo "  - Frontend: cd Frontend && npm ci"
echo "  - Backend:  cd Backend && uv sync"
echo ""
echo "运行 Hook 需 Python 3.10+。提交前端文件前请先安装 Frontend 开发依赖。"
