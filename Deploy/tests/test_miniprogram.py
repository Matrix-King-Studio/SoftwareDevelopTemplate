import json
import subprocess
import unittest
from unittest import mock

from Deploy.lib import miniprogram
from Deploy.lib.common import DeployError
from Deploy.lib.registry import TARGETS
from Deploy.tests.helpers import TemporaryDirectoryMixin, make_config

FIRST_TARGET = next(iter(TARGETS))
ENABLED = {
    "FRONTEND_TARGET": FIRST_TARGET,
    "MP_ENABLED": "true",
    "MP_APPID": "wx0123456789abcdef",
    "MP_API_BASE_URL": "https://api.example.com",
}


class MiniProgramConfigTest(unittest.TestCase):
    def test_environment_defaults(self):
        test = make_config("test", **ENABLED)
        self.assertEqual((test["MP_ROBOT"], test["MP_BUILD_MODE"]), ("2", "test"))
        prod = make_config("prod", **ENABLED)
        self.assertEqual((prod["MP_ROBOT"], prod["MP_BUILD_MODE"]), ("1", "production"))

    def test_disabled_settings_are_not_validated(self):
        make_config(FRONTEND_TARGET=FIRST_TARGET, MP_APPID="not-checked")

    def test_invalid_settings(self):
        for override in (
            {"MP_APPID": "wx123"},
            {"MP_ROBOT": "31"},
            {"MP_API_BASE_URL": "http://api.example.com"},
            {"MP_PROJECT_DIR": "../outside"},
        ):
            with self.subTest(override=override), self.assertRaises(DeployError):
                make_config(**{**ENABLED, **override})


class MiniProgramReleaseTest(TemporaryDirectoryMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.project = self.tmp / "MiniProgram"
        self.project.mkdir()
        (self.project / "package.json").write_text(
            json.dumps({"scripts": {"build:mp-weixin": "uni build -p mp-weixin"}})
        )
        (self.project / "package-lock.json").write_text("{}")
        self.key = self.tmp / "private.key"
        self.key.write_text("key")
        self.calls = []

    def fake_run(self, args, *, cwd=None, env=None, **kwargs):
        args = [str(arg) for arg in args]
        self.calls.append((args, env))
        if args[:3] == ["npm", "run", "build:mp-weixin"]:
            dist = self.project / "dist/build/mp-weixin"
            dist.mkdir(parents=True)
            (dist / "project.config.json").write_text(json.dumps({"appid": "wxold"}))
        stdout = "abc1234 feat(mp): 首页" if args[0] == "git" else ""
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    def release(self, version="1.2.0", **values):
        config = make_config("test", **ENABLED, MP_PRIVATE_KEY_FILE=str(self.key), **values)
        with (
            mock.patch.object(miniprogram, "ROOT", self.tmp),
            mock.patch.object(miniprogram, "run", self.fake_run),
            mock.patch.object(miniprogram, "require_tools"),
        ):
            miniprogram.PLUGIN.release(config, version)

    def test_builds_with_injected_api_and_uploads_with_robot(self):
        self.release()
        install, build, _, upload = (args for args, _ in self.calls)
        self.assertEqual(install[:2], ["npm", "ci"])
        self.assertEqual(build, ["npm", "run", "build:mp-weixin", "--", "--mode", "test"])
        build_env = self.calls[1][1]
        self.assertEqual(build_env["VITE_API_BASE_URL"], "https://api.example.com")
        self.assertEqual(build_env["VITE_APP_ENV"], "test")
        self.assertEqual(upload[:4], ["npx", "--yes", miniprogram.MINIPROGRAM_CI, "upload"])
        options = dict(zip(upload[4::2], upload[5::2]))
        self.assertEqual(options["--appid"], "wx0123456789abcdef")
        self.assertEqual(options["--uv"], "1.2.0")
        self.assertEqual(options["-r"], "2")
        self.assertEqual(options["--pkp"], str(self.key))
        self.assertEqual(options["--ud"], "test 1.2.0 abc1234 feat(mp): 首页")
        self.assertIn("--use-project-config", upload)
        config = json.loads((self.project / "dist/build/mp-weixin/project.config.json").read_text())
        self.assertEqual(config["appid"], "wx0123456789abcdef")

    def test_rejects_invalid_version_and_disabled_environment(self):
        with self.assertRaisesRegex(DeployError, "version"):
            self.release("v1")
        config = make_config("test", FRONTEND_TARGET=FIRST_TARGET)
        with self.assertRaisesRegex(DeployError, "disabled"):
            miniprogram.PLUGIN.release(config, "1.0.0")


if __name__ == "__main__":
    unittest.main()
