"""Remove deployment modes that no configured environment uses (deploy.sh prune).

A mode is removed by deleting the files its module lists, the documentation blocks
between ``deploy-module:<name>:begin`` and ``deploy-module:<name>:end`` markers, and
single lines marked with ``deploy-module:<name>:line`` (used for table rows).
"""

import json
import re
from dataclasses import dataclass, field

from .common import ROOT, read_env
from .registry import MINIPROGRAM, SERVICES, TARGETS, plugins

MARKER = re.compile(r"deploy-module:([a-z0-9-]+):(begin|end|line)")
DOCUMENTS = (
    "README.md",
    "Deploy/README.md",
    "Backend/README.md",
    "Frontend/README.md",
    ".github/workflows/CI.yml",
    ".github/workflows/Deploy.yml",
)
# Shared code and documentation stay while any target of the group remains.
GROUPS = {
    "frontend-filesystem": (("static", "docker"), "Deploy/lib/targets/_filesystem.py"),
    "frontend-object-storage": (("cos", "oss"), "Deploy/lib/targets/_object_storage.py"),
}
STANDARD_ENVIRONMENTS = ("test", "prod")


@dataclass
class PrunePlan:
    root: object = ROOT
    modules: list = field(default_factory=list)
    files: list = field(default_factory=list)
    documents: dict = field(default_factory=dict)
    scripts: list = field(default_factory=list)


def environment_configs(root=ROOT):
    configs = {}
    for path in sorted((root / "Deploy/config").glob("*.env")):
        if not path.name.endswith(".backend.env"):
            configs[path.stem] = read_env(path)
    return configs


def used_modules(configs):
    used = set()
    first_target = next(iter(TARGETS), "")
    for values in configs.values():
        target = TARGETS.get(values.get("FRONTEND_TARGET") or first_target)
        if target:
            used.add(target.module)
        for service in SERVICES.values():
            if values.get(service.mode_key) == "docker":
                used.add(service.module)
        if MINIPROGRAM and values.get("MP_ENABLED") == "true":
            used.add(MINIPROGRAM.module)
    return used


def strip_blocks(text, modules):
    """Drop marked blocks of removed modules; markers of kept modules stay for later runs."""
    output, skipping = [], None
    for line in text.splitlines(keepends=True):
        match = MARKER.search(line)
        if skipping:
            if match and match.group(1) == skipping and match.group(2) == "end":
                skipping = None
            continue
        if match and match.group(1) in modules and match.group(2) in ("begin", "line"):
            # "line" marks a single line, e.g. a table row that cannot be wrapped in a block.
            skipping = match.group(1) if match.group(2) == "begin" else None
            continue
        output.append(line)
    return "".join(output)


def plan_prune(configs, root=ROOT):
    used = used_modules(configs)
    removed = [plugin for plugin in plugins() if plugin.module not in used]
    plan = PrunePlan(root=root, modules=[plugin.module for plugin in removed])
    names = {plugin.name for plugin in removed}
    files = [file for plugin in removed for file in plugin.files]
    blocks = set(plan.modules)
    for group, (users, shared) in GROUPS.items():
        if all(name in names or name not in TARGETS for name in users):
            files.append(shared)
            blocks.add(group)
    plan.files = [file for file in dict.fromkeys(files) if (root / file).exists()]
    for document in DOCUMENTS:
        path = root / document
        if path.is_file():
            text = path.read_text()
            stripped = strip_blocks(text, blocks)
            if stripped != text:
                plan.documents[document] = stripped
    package = root / "Frontend/package.json"
    if package.is_file():
        scripts = json.loads(package.read_text()).get("scripts", {})
        plan.scripts = [
            name for plugin in removed for name in plugin.package_scripts if name in scripts
        ]
    return plan


def apply_prune(plan):
    root = plan.root
    for document, text in plan.documents.items():
        (root / document).write_text(text)
    if plan.scripts:
        package = root / "Frontend/package.json"
        data = json.loads(package.read_text())
        for name in plan.scripts:
            data["scripts"].pop(name, None)
        package.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    for file in plan.files:
        path = root / file
        path.unlink()
        # Remove directories that only existed for the deleted module.
        parent = path.parent
        while parent != root and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent


def print_plan(console, plan, configs):
    names = "、".join(sorted(configs)) or "无"
    console.say(f"按已配置环境（{names}）统计，以下部署方式没有被使用：")
    for module in plan.modules:
        console.say(f"  - {module}")
    for file in plan.files:
        console.say(f"    删除 {file}")
    for document in plan.documents:
        console.say(f"    精简 {document}")
    for script in plan.scripts:
        console.say(f"    移除 Frontend/package.json 脚本 {script}")


def run_prune(*, assume_yes=False, console=None):
    from .wizard import Console, Wizard

    console = console or Console()
    configs = environment_configs()
    if not configs:
        console.say("Deploy/config/ 中还没有环境配置，请先运行 deploy.sh init。")
        return 1
    plan = plan_prune(configs)
    if not (plan.files or plan.documents or plan.scripts):
        console.say("没有可删除的部署方式。")
        return 0
    print_plan(console, plan, configs)
    wizard = Wizard(console, "")
    missing = [name for name in STANDARD_ENVIRONMENTS if name not in configs]
    if missing and not assume_yes:
        console.say(f"注意：{'、'.join(missing)} 环境尚未配置，删除后它们只能使用剩下的方式。")
    if assume_yes or wizard.confirm("确认删除？（可用 git 恢复）", False):
        apply_prune(plan)
        console.say("已删除。")
    return 0
