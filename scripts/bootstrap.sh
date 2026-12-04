#!/usr/bin/env sh
# LangcogLab 仓库初始化脚本
# 首次 clone 后执行,完成 Git hooks 安装并提示后续依赖安装步骤

set -eu

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"

cd "$ROOT_DIR"

echo "=== LangcogLab 仓库初始化 ==="
echo ""
echo "[1/2] 安装仓库级 Git hooks..."
sh scripts/install-git-hooks.sh

HOOKS_PATH="$(git config --get core.hooksPath 2>/dev/null || true)"
if [ -n "$HOOKS_PATH" ]; then
  echo "当前 hooksPath: $HOOKS_PATH"
fi

echo ""
echo "[2/2] 初始化完成。后续请按需安装各模块依赖:"
echo "  - Frontend: cd Frontend && npm install"
echo "  - Backend:  cd Backend && python -m pip install -r requirements.txt"
echo ""
echo "如果 Git hooks 需要固定 Python 解释器,请在 .git-hooks.config.local 中设置 HOOKS_PYTHON。"
