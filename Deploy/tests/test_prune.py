import json
import unittest

from Deploy.lib.prune import apply_prune, plan_prune, strip_blocks
from Deploy.lib.registry import MINIPROGRAM, SERVICES, TARGETS, plugins
from Deploy.tests.helpers import TemporaryDirectoryMixin


class StripBlocksTest(unittest.TestCase):
    def test_removes_blocks_and_marked_lines_of_removed_modules_only(self):
        text = (
            "keep\n"
            "<!-- deploy-module:a:begin -->\nremove a\n<!-- deploy-module:a:end -->\n"
            "<!-- deploy-module:b:begin -->\nkeep b\n<!-- deploy-module:b:end -->\n"
            "| row a | x <!-- deploy-module:a:line --> |\n"
            "tail\n"
        )
        self.assertEqual(
            strip_blocks(text, {"a"}),
            "keep\n<!-- deploy-module:b:begin -->\nkeep b\n<!-- deploy-module:b:end -->\ntail\n",
        )


class PrunePlanTest(TemporaryDirectoryMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        for plugin in plugins():
            for file in plugin.files:
                path = self.tmp / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("module file\n")
        for shared in ("_filesystem.py", "_object_storage.py"):
            (self.tmp / "Deploy/lib/targets" / shared).write_text("shared\n")
        (self.tmp / "Frontend").mkdir(exist_ok=True)
        scripts = {name: "run" for plugin in plugins() for name in plugin.package_scripts}
        (self.tmp / "Frontend/package.json").write_text(
            json.dumps({"scripts": {"build": "vite build", **scripts}})
        )
        (self.tmp / "Deploy/README.md").write_text(
            "".join(
                f"<!-- deploy-module:{plugin.module}:begin -->\n{plugin.module}\n"
                f"<!-- deploy-module:{plugin.module}:end -->\n"
                for plugin in plugins()
            )
        )

    def test_unused_modes_are_removed_and_used_ones_kept(self):
        used = next(iter(TARGETS.values()))
        configs = {"test": {"FRONTEND_TARGET": used.name}, "prod": {"FRONTEND_TARGET": used.name}}
        plan = plan_prune(configs, root=self.tmp)
        self.assertNotIn(used.module, plan.modules)
        apply_prune(plan)
        for file in used.files:
            self.assertTrue((self.tmp / file).is_file(), file)
        removed = [plugin for plugin in plugins() if plugin.module != used.module]
        for plugin in removed:
            for file in plugin.files:
                self.assertFalse((self.tmp / file).exists(), file)
        readme = (self.tmp / "Deploy/README.md").read_text()
        self.assertIn(used.module, readme)
        for plugin in removed:
            self.assertNotIn(f"\n{plugin.module}\n", readme)
        package = json.loads((self.tmp / "Frontend/package.json").read_text())
        for plugin in removed:
            for name in plugin.package_scripts:
                self.assertNotIn(name, package["scripts"])
        self.assertIn("build", package["scripts"])

    def test_docker_services_and_miniprogram_in_use_are_kept(self):
        values = {"FRONTEND_TARGET": next(iter(TARGETS))}
        for service in SERVICES.values():
            values[service.mode_key] = "docker"
        if MINIPROGRAM:
            values["MP_ENABLED"] = "true"
        plan = plan_prune({"test": values}, root=self.tmp)
        for service in SERVICES.values():
            self.assertNotIn(service.module, plan.modules)
        if MINIPROGRAM:
            self.assertNotIn(MINIPROGRAM.module, plan.modules)


if __name__ == "__main__":
    unittest.main()
