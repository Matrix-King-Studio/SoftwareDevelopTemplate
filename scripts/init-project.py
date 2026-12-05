#!/usr/bin/env python3
"""
模板一键初始化脚手架：将仓库中的默认示例标识批量替换为新项目标识，并生成本地 .env.dev。

用法示例：
    # 先预览将修改的文件（不写入磁盘）
    python3 scripts/init-project.py --name AcmePlatform --slug acme --registry-namespace acme-org --dry-run

    # 正式初始化新项目并生成含随机强密钥的 Backend/.env.dev
    python3 scripts/init-project.py --name AcmePlatform --slug acme --registry-namespace acme-org --init-dev-env
"""

from __future__ import annotations

import argparse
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
TEXT_FILENAMES = frozenset({"Dockerfile", "Makefile", ".env", ".env.development", ".env.test", ".env.prod"})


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


ALLOW_HIDDEN_DIRS = frozenset({".github", ".githook"})


def iter_candidate_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if any(part.startswith(".") and part not in ALLOW_HIDDEN_DIRS for part in rel_parts[:-1]):
            continue
        if path.is_file() and should_process(path):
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
    replacements = [
        (from_slug.upper().replace("-", "_"), slug.upper().replace("-", "_")),
        (from_name, name.strip()),
        (from_slug, slug),
    ]
    if registry_namespace:
        replacements.append((from_registry_namespace, registry_namespace))
    return replacements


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
        updated = original
        for old, new in replacements:
            updated = updated.replace(old, new)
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
            content = content.replace("SECRET_KEY=CHANGE_ME", f"SECRET_KEY={random_secret}", 1)
            content = content.replace("MYSQL_USER=CHANGE_ME", f"MYSQL_USER={slug}", 1)
            content = content.replace(
                "MYSQL_PASSWORD=CHANGE_ME", f"MYSQL_PASSWORD={slug}_dev_password", 1
            )
            target_env.write_text(content, encoding="utf-8")
            target_env.chmod(0o600)
            changed.append(target_env)

    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一键将软件开发模板初始化为新项目标识")
    parser.add_argument("--name", required=True, help="项目展示名称，例如 AcmePlatform")
    parser.add_argument("--slug", required=True, help="小写项目标识，例如 acme")
    parser.add_argument(
        "--registry-namespace",
        default=None,
        help="可选：替换默认镜像仓库命名空间（默认源为 your-org）",
    )
    parser.add_argument("--from-name", default="AppTemplate", help="待替换的源显示名称")
    parser.add_argument("--from-slug", default="apptemplate", help="待替换的源小写标识")
    parser.add_argument(
        "--from-registry-namespace",
        default="your-org",
        help="待替换的源镜像仓库命名空间",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅预览变更文件列表，不实际写入")
    parser.add_argument(
        "--init-dev-env",
        action="store_true",
        help="自动从 Backend/.env.dev.example 生成带随机强 SECRET_KEY 的 Backend/.env.dev",
    )
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="仓库根目录（默认自动定位）",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    try:
        changed = apply_project_init(
            root,
            name=args.name,
            slug=args.slug,
            registry_namespace=args.registry_namespace,
            from_name=args.from_name,
            from_slug=args.from_slug,
            from_registry_namespace=args.from_registry_namespace,
            dry_run=args.dry_run,
            init_dev_env=args.init_dev_env,
        )
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2

    action = "将更新" if args.dry_run else "已更新"
    print(f"{action} {len(changed)} 个文件:")
    for item in changed:
        print(f"  - {item.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
