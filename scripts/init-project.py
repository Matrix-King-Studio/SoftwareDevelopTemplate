#!/usr/bin/env python3
"""
模板一键初始化脚手架：将仓库中的默认示例标识批量替换为新项目标识，并生成本地 .env.dev。

用法示例：
    # 先预览将修改的文件（不写入磁盘）
    python3 scripts/init-project.py --name AcmePlatform --slug acme-app --registry-namespace acme-org --dry-run

    # 正式初始化新项目并生成含随机强密钥的 Backend/.env.dev
    python3 scripts/init-project.py --name AcmePlatform --slug acme-app --registry-namespace acme-org --init-dev-env
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from pathlib import Path

SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
NAMESPACE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")

SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "dist",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".idea",
        ".codegraph",
    }
)
SKIP_FILES = frozenset(
    {
        "uv.lock",
        "package-lock.json",
        "init-project.py",
        # 加密签名测试向量文件包含固定输入与预期 HMAC 摘要，不应随项目名替换
        "test_cos.py",
        "test_oss.py",
    }
)
TEXT_EXTENSIONS = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".mjs",
        ".cjs",
        ".vue",
        ".json",
        ".yml",
        ".yaml",
        ".md",
        ".sh",
        ".ps1",
        ".toml",
        ".html",
        ".css",
        ".scss",
        ".template",
        ".example",
        ".env",
        ".txt",
        ".conf",
    }
)
TEXT_FILENAMES = frozenset(
    {
        "Dockerfile",
        "Dockerfile.celery",
        "Makefile",
        ".env",
        ".env.development",
        ".env.test",
        ".env.prod",
    }
)
ALLOW_HIDDEN_DIRS = frozenset({".github", ".githook"})


def validate_inputs(name: str, slug: str, registry_namespace: str | None) -> None:
    if not name.strip() or any(ch in name for ch in ("\n", "\r", '"', "'")):
        raise ValueError("项目显示名称无效")
    if not SLUG_PATTERN.fullmatch(slug):
        raise ValueError("slug 须以小写字母开头，仅含小写字母、数字、下划线或连字符（2~32位）")
    if registry_namespace is not None and not NAMESPACE_PATTERN.fullmatch(registry_namespace):
        raise ValueError("registry-namespace 格式无效（仅允许小写字母、数字和 ._-）")


def should_process(path: Path) -> bool:
    if path.name in SKIP_FILES:
        return False
    if path.name in TEXT_FILENAMES:
        return True
    if path.suffix in TEXT_EXTENSIONS:
        return True
    return path.name.startswith(".env.")


def iter_candidate_files(root: Path) -> list[Path]:
    resolved_root = root.resolve()
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        # 严格跳过符号链接，防止目录内恶意 symlink 越界覆写仓库外部文件
        if path.is_symlink():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if any(part.startswith(".") and part not in ALLOW_HIDDEN_DIRS for part in rel_parts[:-1]):
            continue
        if not path.is_file() or not should_process(path):
            continue
        try:
            path.resolve().relative_to(resolved_root)
        except ValueError:
            continue
        files.append(path)
    return files


def build_replacements(
    name: str,
    slug: str,
    registry_namespace: str | None,
    *,
    from_name: str = "AppTemplate",
    from_slug: str = "apptemplate",
    from_registry_namespace: str = "your-org",
) -> list[tuple[str, str]]:
    """构造替换映射：Nginx 变量($<slug>_)与大写常量自动将连字符转为下划线，确保语法合法。"""
    slug_ident = slug.replace("-", "_")
    from_ident = from_slug.replace("-", "_")
    replacements = [
        # Nginx 变量名不允许连字符 '-'（如 $acme-app_upstream 会导致 nginx -t 直接报错）
        (f"${from_ident}_", f"${slug_ident}_"),
        (from_ident.upper(), slug_ident.upper()),
        (from_name, name.strip()),
        (from_slug, slug),
    ]
    if registry_namespace:
        replacements.append((from_registry_namespace, registry_namespace))
    return replacements


def _single_pass_replace(text: str, replacements: list[tuple[str, str]]) -> str:
    """单次扫描替换，避免前序替换结果包含旧关键词时被后序规则二次篡改。"""
    mapping: dict[str, str] = {}
    for old, new in replacements:
        if old and old not in mapping:
            mapping[old] = new
    if not mapping:
        return text
    pattern = re.compile("|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True)))
    return pattern.sub(lambda match: mapping[match.group(0)], text)


def _write_private_file(path: Path, content: str) -> None:
    """以 0600 权限原子创建敏感本地环境文件，消除先写后 chmod 的权限竞争窗口。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(content)


def apply_project_init(
    root: Path,
    *,
    name: str,
    slug: str,
    registry_namespace: str | None = None,
    from_name: str = "AppTemplate",
    from_slug: str = "apptemplate",
    from_registry_namespace: str = "your-org",
    dry_run: bool = False,
    init_dev_env: bool = False,
) -> list[Path]:
    validate_inputs(name, slug, registry_namespace)
    replacements = build_replacements(
        name,
        slug,
        registry_namespace,
        from_name=from_name,
        from_slug=from_slug,
        from_registry_namespace=from_registry_namespace,
    )
    changed: list[Path] = []

    for path in iter_candidate_files(root):
        try:
            original = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        updated = _single_pass_replace(original, replacements)
        if updated != original:
            changed.append(path)
            if not dry_run:
                path.write_text(updated, encoding="utf-8")

    if init_dev_env and not dry_run:
        example_env = root / "Backend" / ".env.dev.example"
        target_env = root / "Backend" / ".env.dev"
        if example_env.is_file() and not target_env.exists():
            content = example_env.read_text(encoding="utf-8")
            random_secret = secrets.token_urlsafe(48)
            random_jwt_secret = secrets.token_urlsafe(48)
            content = content.replace("SECRET_KEY=CHANGE_ME", f"SECRET_KEY={random_secret}", 1)
            if "JWT_SECRET_KEY=CHANGE_ME" in content:
                content = content.replace(
                    "JWT_SECRET_KEY=CHANGE_ME", f"JWT_SECRET_KEY={random_jwt_secret}", 1
                )
            else:
                content += f"\nJWT_SECRET_KEY={random_jwt_secret}\n"
            # 与 compose.dev.yml 替换后的默认开发凭据保持严格一致（slug 与 {slug}_dev_password）
            content = content.replace("MYSQL_USER=CHANGE_ME", f"MYSQL_USER={slug}", 1)
            content = content.replace(
                "MYSQL_PASSWORD=CHANGE_ME",
                f"MYSQL_PASSWORD={slug}_dev_password",
                1,
            )
            _write_private_file(target_env, content)
            changed.append(target_env)

    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="将 AppTemplate 模板一键初始化为新业务项目")
    parser.add_argument("--name", required=True, help="新项目显示名称（如 AcmePlatform）")
    parser.add_argument("--slug", required=True, help="新项目小写标识（如 acme 或 acme-app）")
    parser.add_argument(
        "--registry-namespace",
        default=None,
        help="容器镜像仓库命名空间（替换默认的 your-org，例如 acme-org）",
    )
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="目标仓库根目录（默认当前仓库根）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅预览受影响文件，不写入磁盘",
    )
    parser.add_argument(
        "--init-dev-env",
        action="store_true",
        help="同时基于 Backend/.env.dev.example 生成带随机强密钥的 Backend/.env.dev",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    try:
        changed = apply_project_init(
            root,
            name=args.name,
            slug=args.slug,
            registry_namespace=args.registry_namespace,
            dry_run=args.dry_run,
            init_dev_env=args.init_dev_env,
        )
    except ValueError as exc:
        print(f"[init-project] 参数错误: {exc}", file=sys.stderr)
        return 2

    action = "将更新" if args.dry_run else "已更新"
    print(f"[init-project] {action} {len(changed)} 个文件：")
    for path in changed:
        try:
            display = path.relative_to(root)
        except ValueError:
            display = path
        print(f"  - {display}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
