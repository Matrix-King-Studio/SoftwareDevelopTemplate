"""运行仓库原生 Git hooks 的检查。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
COMPONENTS = ("Frontend", "Backend", "Deploy")
JS_EXTENSIONS = {".js", ".ts", ".vue"}
FORMAT_EXTENSIONS = JS_EXTENSIONS | {".json", ".css", ".scss", ".md"}
MESSAGE_HEADER = re.compile(
    r"(?:feat|fix|docs|style|refactor|perf|test|chore)\([A-Za-z0-9_-]+\): (\S.*)"
)
SCISSORS = " ------------------------ >8 ------------------------"


class HookError(Exception):
    """检查失败时向开发者显示可操作的提示。"""


def git(
    *args: str,
    env: dict[str, str] | None = None,
    input_data: bytes | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args], cwd=ROOT, env=env, input=input_data, capture_output=True, check=check
    )


def hook_enabled(hook: str) -> bool:
    settings = {"HOOKS_ENABLED": "1", "HOOKS_" + hook.upper().replace("-", "_"): "1"}
    for name in (".git-hooks.config", ".git-hooks.config.local"):
        path = ROOT / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().removeprefix("export ").partition("=")
            key = key.strip()
            if sep and key in settings:
                value = value.split(" #", 1)[0].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                settings[key] = value
    return all(
        os.environ.get(key, value).strip().lower() in {"1", "true", "yes", "on"}
        for key, value in settings.items()
    )


def snapshot_index(path: Path, tree: str | None = None) -> Path:
    checkout = path / "checkout"
    checkout.mkdir()
    env = os.environ.copy()
    if tree is not None:
        # 推送检查使用私有 index，提交检查直接读取 Git 传入的 index。
        env["GIT_INDEX_FILE"] = str(path / "index")
        git("read-tree", "--no-sparse-checkout", tree, env=env)
    # Windows 的 core.autocrlf 不应把暂存的 LF 转成 CRLF 再交给格式检查。
    git(
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.eol=lf",
        "checkout-index",
        "--all",
        "--ignore-skip-worktree-bits",
        f"--prefix={checkout.as_posix()}/",
        env=env,
    )
    return checkout


def run_check(args: list[str], cwd: Path, hint: str) -> None:
    # 子进程在快照运行，不能继承指向原仓库的 Git 环境。
    env = os.environ.copy()
    for name in git("rev-parse", "--local-env-vars").stdout.decode().splitlines():
        env.pop(name, None)
    env.pop("PYTHONPATH", None)
    if cwd.name == "Backend":
        env["UV_PROJECT_ENVIRONMENT"] = str(cwd / ".venv")
    try:
        subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise HookError(hint) from exc


def check_staged_frontend(checkout: Path, paths: list[Path]) -> None:
    dependencies = ROOT / "Frontend" / "node_modules"
    eslint = dependencies / "eslint/bin/eslint.js"
    prettier = dependencies / "prettier/bin/prettier.cjs"
    if not prettier.is_file():
        raise HookError("缺少前端开发依赖，请在 Frontend 运行 npm ci。")

    print("检查暂存的 Frontend 文件（ESLint、Prettier）", flush=True)
    # Node 从暂存配置所在目录向上查找依赖。把前端快照放在被忽略的依赖目录下，
    # 即可使用现有依赖，并让快照随本次检查清理。
    with TemporaryDirectory(prefix=".githook-", dir=dependencies) as directory:
        cwd = Path(directory) / "Frontend"
        shutil.move(checkout / "Frontend", cwd)
        lint_files = [path.as_posix() for path in paths if path.suffix in JS_EXTENSIONS]
        if lint_files:
            run_check(
                ["node", str(eslint), "--no-warn-ignored", "--", *lint_files],
                cwd,
                "Frontend ESLint 检查失败，请修复报告中的问题后重新暂存。",
            )
        run_check(
            ["node", str(prettier), "--check", "--", *(path.as_posix() for path in paths)],
            cwd,
            "Frontend Prettier 检查失败，请格式化报告中的文件后重新暂存。",
        )


def check_staged_backend(checkout: Path, paths: list[Path]) -> None:
    cwd = checkout / "Backend"
    relative_ruff = "Scripts/ruff.exe" if WINDOWS else "bin/ruff"
    local_ruff = ROOT / "Backend" / ".venv" / relative_ruff
    ruff = str(local_ruff) if os.access(local_ruff, os.X_OK) else shutil.which("ruff")
    if ruff is None:
        raise HookError("缺少 Ruff，请在 Backend 运行 uv sync 或将 Ruff 加入 PATH。")

    print("检查暂存的 Backend Python 文件（Ruff）", flush=True)
    files = ["--force-exclude", "--", *map(str, paths)]
    for args in (["check", "--no-fix"], ["format", "--check"]):
        run_check(
            [ruff, *args, *files], cwd, "Backend Ruff 检查失败，请修复报告中的问题后重新暂存。"
        )


def pre_commit() -> None:
    diff = git(
        "diff",
        "--cached",
        "--no-renames",
        "--name-only",
        "--diff-filter=AMT",
        "-z",
        "--",
        *COMPONENTS,
    )
    files = [Path(os.fsdecode(name)) for name in diff.stdout.split(b"\0") if name]
    frontend = [
        path for path in files if path.parts[0] == "Frontend" and path.suffix in FORMAT_EXTENSIONS
    ]
    backend = [
        path
        for path in files
        if path.parts[0] == "Backend"
        and path.suffix == ".py"
        and "migrations" not in path.parts[:-1]
    ]
    if not (frontend or backend):
        return

    with TemporaryDirectory(prefix="githook-commit-") as directory:
        checkout = snapshot_index(Path(directory))
        for paths, check_files in (
            (frontend, check_staged_frontend),
            (backend, check_staged_backend),
        ):
            regular_files = [
                Path(*path.parts[1:])
                for path in paths
                if (checkout / path).is_file() and not (checkout / path).is_symlink()
            ]
            if regular_files:
                check_files(checkout, regular_files)


def commit_msg(message_file: str) -> None:
    message = Path(message_file).read_text(encoding="utf-8")
    edited = os.environ.get("GIT_EDITOR") != ":"
    cleanup = git("config", "--get", "commit.cleanup", check=False).stdout.decode().strip()
    strip_comments = cleanup == "strip" or (edited and cleanup in {"", "default"})
    if edited:
        # git commit -v 在剪切线下附上 diff，Git 会在写入提交前移除它。
        comment = git("config", "--get", "core.commentString", check=False).stdout.strip()
        if not comment:
            comment = git("config", "--get", "core.commentChar", check=False).stdout.strip()
        prefixes = "#;@!$%^&|:" if comment == b"auto" else (comment.decode() or "#",)
        for prefix in prefixes:
            marker = "\n" + prefix + SCISSORS + "\n"
            message = message.split(marker, 1)[0]
    strip_args = ["--strip-comments"] if strip_comments else []
    clean = git("stripspace", *strip_args, input_data=message.encode()).stdout.decode()
    lines = clean.splitlines()
    match = MESSAGE_HEADER.fullmatch(lines[0]) if len(lines) == 1 else None
    if not match or re.search(r"(?:co-authored-by|signed-off-by):", lines[0], re.IGNORECASE):
        raise HookError("提交信息应为单行 type(scope): 中文主题，例如 fix(account): 修复注册校验。")
    if not any(
        unicodedata.name(char, "").startswith(
            ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")
        )
        for char in match[1]
    ):
        raise HookError("提交主题须包含中文汉字。")


def push_checks(remote: str) -> dict[str, set[str]]:
    checks: dict[str, set[str]] = {}
    for line in sys.stdin:
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 4:
            raise HookError("无法读取 Git 提供的推送引用。")
        _, local_oid, _, remote_oid = fields
        if not local_oid.strip("0"):
            continue  # 删除引用，无代码需要验证。

        local_tree = git("rev-parse", "--verify", f"{local_oid}^{{tree}}", check=False)
        if local_tree.returncode:
            if git("cat-file", "-t", f"{local_oid}^{{}}").stdout.strip() == b"blob":
                continue  # blob 标签没有工作树。
            raise HookError(f"无法读取待推送的代码树 {local_oid}。")
        tree = local_tree.stdout.decode().strip()

        base = remote_oid
        if not remote_oid.strip("0"):
            # 新引用优先与远端默认分支的共同祖先比较。
            merge_base = git("merge-base", local_oid, f"refs/remotes/{remote}/HEAD", check=False)
            base = merge_base.stdout.decode().strip()
        components = set(COMPONENTS)
        if base:
            diff = git(
                "diff",
                "--no-ext-diff",
                "--no-renames",
                "--name-only",
                "-z",
                base,
                tree,
                "--",
                *COMPONENTS,
                check=False,
            )
            if diff.returncode == 0:
                components = {
                    os.fsdecode(name.split(b"/", 1)[0]) for name in diff.stdout.split(b"\0") if name
                }
        if components:
            checks.setdefault(tree, set()).update(components)
    return checks


def _can_reuse_frontend_node_modules(frontend: Path) -> bool:
    """锁文件与当前工作区一致且本地已有 node_modules 时直接复用，避免每次 push 冷跑 npm ci。"""
    workspace_modules = ROOT / "Frontend" / "node_modules"
    workspace_lock = ROOT / "Frontend" / "package-lock.json"
    snapshot_lock = frontend / "package-lock.json"
    if not (workspace_modules.is_dir() and workspace_lock.is_file() and snapshot_lock.is_file()):
        return False
    return workspace_lock.read_bytes() == snapshot_lock.read_bytes()


def pre_push(remote: str, _location: str) -> None:
    npm = ["cmd.exe", "/d", "/c", "npm.cmd"] if WINDOWS else ["npm"]
    for tree, components in push_checks(remote).items():
        with TemporaryDirectory(prefix="githook-push-") as directory:
            checkout = snapshot_index(Path(directory), tree)
            frontend = checkout / "Frontend"
            if "Frontend" in components and frontend.is_dir():
                print(f"检查推送版本 {tree[:12]} 的 Frontend 构建和类型", flush=True)
                reused = False
                if _can_reuse_frontend_node_modules(frontend):
                    try:
                        os.symlink(
                            ROOT / "Frontend" / "node_modules",
                            frontend / "node_modules",
                            target_is_directory=True,
                        )
                        reused = True
                    except OSError:
                        reused = False
                if not reused:
                    run_check(
                        [*npm, "ci", "--prefer-offline", "--no-audit", "--no-fund"],
                        frontend,
                        "Frontend 依赖安装失败，请核对锁文件和 npm 输出。",
                    )
                run_check([*npm, "run", "build"], frontend, "Frontend 构建或类型检查失败。")
            backend = checkout / "Backend"
            if "Backend" in components and backend.is_dir():
                checks_path = Path("Backend/scripts/checks.py")
                runner = checkout / checks_path
                if not runner.is_file():
                    # 旧版本缺少此入口时，仍在待推送版本的后端目录运行检查。
                    runner = ROOT / checks_path
                print(f"检查推送版本 {tree[:12]} 的 Backend lint、类型、测试和覆盖率", flush=True)
                run_check(
                    ["uv", "run", "python", str(runner), "lint", "typecheck", "coverage"],
                    backend,
                    "Backend 检查失败，请确认已安装 uv 并核对检查输出。",
                )
            deploy = checkout / "Deploy"
            if "Deploy" in components and deploy.is_dir():
                print(f"检查推送版本 {tree[:12]} 的 Deploy 控制器测试", flush=True)
                run_check(
                    [sys.executable, "-m", "unittest", "discover", "-s", "Deploy/tests", "-t", "."],
                    checkout,
                    "Deploy 控制器测试失败，请核对部署脚本改动。",
                )


def main(hook: str, *args: str) -> int:
    handlers = {"pre-commit": pre_commit, "commit-msg": commit_msg, "pre-push": pre_push}
    try:
        if hook_enabled(hook):
            handlers[hook](*args)
    except subprocess.CalledProcessError as exc:
        print(
            f"[{hook}] Git 命令失败：{exc.stderr.decode(errors='replace').strip()}", file=sys.stderr
        )
        return 1
    except (HookError, OSError, UnicodeError) as exc:
        print(f"[{hook}] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
