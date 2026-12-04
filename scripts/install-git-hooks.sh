#!/usr/bin/env sh
#
# 仓库级 Git hooks 安装器。
#
# 作用:把 Git 的 hooksPath 指向仓库根的 .husky/,并为其中的 hook 脚本补上可执行权限。
# 与 husky 解耦:不依赖 npm / node,Backend 开发者(无前端环境)也能直接运行本脚本启用钩子。
#
# 用法:
#   sh scripts/install-git-hooks.sh
#
# 说明:
#   Frontend 安装依赖时 `npm run prepare` 会调用 `husky install`,效果等价(同样设置 core.hooksPath=.husky)。
#   两条路径任选其一即可;本脚本是不经过 npm 的等价入口。

set -eu

# 解析仓库根目录(本脚本位于 scripts/ 下,上一级即仓库根)。
ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"

cd "$ROOT_DIR"

# 必须在 git 工作区内。
git rev-parse --is-inside-work-tree >/dev/null 2>&1

# 查找所有 hook 文件
HOOK_FILES="$(find .husky -maxdepth 1 -type f ! -name '.gitignore' -print)"
if [ -z "$HOOK_FILES" ]; then
  printf '✗ 未找到仓库 Git hooks 文件: %s/.husky\n' "$ROOT_DIR" >&2
  exit 1
fi

# 为每个 hook 文件设置可执行权限并检查依赖
printf '%s\n' "$HOOK_FILES" | while IFS= read -r hook_file; do
  [ -n "$hook_file" ] || continue
  chmod +x "$hook_file"

  case "$hook_file" in
    .husky/*)
      # 检查是否引用了不存在的 Husky runtime
      if grep -Fq '/_/husky.sh' "$hook_file" && [ ! -f "$ROOT_DIR/.husky/_/husky.sh" ]; then
        printf '✗ Hook 引用了不存在的 Husky runtime: %s\n' "$hook_file" >&2
        printf '  请移除该引用，或先执行 Husky install 生成 %s/.husky/_/husky.sh\n' "$ROOT_DIR" >&2
        exit 1
      fi
      ;;
  esac
done

# 配置 Git 使用 .husky 作为 hooks 目录
git config core.hooksPath .husky

printf 'Git hooks 已安装到 %s/.husky\n' "$ROOT_DIR"
