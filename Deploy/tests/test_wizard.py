import json
import subprocess
import sys
import unittest
from unittest import mock

from Deploy.lib import wizard
from Deploy.lib.common import ROOT
from Deploy.lib.github import ci_config_text, secret_prefix
from Deploy.tests.helpers import TemporaryDirectoryMixin


def scripted(*answers):
    queue = list(answers)
    return wizard.Console(
        reader=lambda prompt: queue.pop(0),
        secret_reader=lambda prompt: queue.pop(0),
        writer=lambda text="": None,
    )


class KnownHostsTest(TemporaryDirectoryMixin, unittest.TestCase):
    def test_previously_verified_fingerprint_is_reused(self):
        key = self.tmp / "host_key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
        line = "[203.0.113.10]:2222 " + key.with_suffix(".pub").read_text().split(" #")[0]
        (self.tmp / "test.known_hosts").write_text(line)
        values = {"REMOTE_HOST": "203.0.113.10", "SSH_PORT": "2222"}
        with mock.patch.object(wizard, "CONFIG_DIR", self.tmp):
            result = wizard.setup_known_hosts(wizard.Wizard(scripted(""), "test"), values)
        self.assertEqual(result, "Deploy/config/test.known_hosts")


class WizardHelpersTest(unittest.TestCase):
    def test_choice_and_confirm_validate_input(self):
        helper = wizard.Wizard(scripted("9", "2", "maybe", "y"), "test")
        self.assertEqual(helper.choice("pick", [("a", "A"), ("b", "B")], "a"), "b")
        self.assertTrue(helper.confirm("sure?", False))

    def test_secret_keeps_existing_value_or_generates(self):
        helper = wizard.Wizard(scripted("", ""), "test")
        self.assertEqual(helper.secret("password", "kept"), "kept")
        self.assertEqual(helper.secret("password", generate=lambda: "generated"), "generated")

    def test_derive_backend_for_separate_api_domain(self):
        backend = {}
        values = {
            "FRONTEND_URL": "https://app.example.com",
            "API_BASE_URL": "https://api.example.com",
        }
        wizard.derive_backend(values, backend, "prod")
        self.assertEqual(backend["ALLOWED_HOSTS"], "app.example.com,api.example.com,127.0.0.1")
        self.assertEqual(backend["CORS_ALLOWED_ORIGINS"], "https://app.example.com")
        self.assertEqual(backend["CORS_ORIGIN_ALLOW_ALL"], "false")
        self.assertEqual(backend["REDIS_KEY_PREFIX"], "apptemplate-prod")


class GithubSecretsTest(TemporaryDirectoryMixin, unittest.TestCase):
    def test_ci_config_drops_local_paths(self):
        path = self.tmp / "prod.env"
        path.write_text(
            "# comment\nREMOTE_HOST=203.0.113.20\nSSH_KEY_FILE=~/.ssh/id_ed25519\n"
            "SSH_KNOWN_HOSTS_FILE=Deploy/config/prod.known_hosts\nREGISTRY_PASSWORD='x y'\n"
        )
        text = ci_config_text(path)
        self.assertIn("REMOTE_HOST=203.0.113.20", text)
        self.assertIn("REGISTRY_PASSWORD='x y'", text)
        self.assertNotIn("SSH_KEY_FILE", text)
        self.assertEqual(secret_prefix("prod"), "PROD")
        self.assertEqual(secret_prefix("pre-prod"), "PRE_PROD")


class ProbeTest(unittest.TestCase):
    def test_probe_runs_from_stdin_and_prints_json(self):
        source = (ROOT / "Deploy/lib/probe.py").read_text()
        output = subprocess.run(
            [sys.executable, "-I", "-", "example.com"],
            input=source,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        data = json.loads(output)
        self.assertIn("python", data)
        self.assertIsInstance(data["sites"], dict)


if __name__ == "__main__":
    unittest.main()
