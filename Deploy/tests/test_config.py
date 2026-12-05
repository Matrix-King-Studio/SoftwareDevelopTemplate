import unittest

from Deploy.lib.common import DeployError, parse_env, render_env
from Deploy.lib.config import load_config
from Deploy.lib.registry import TARGETS
from Deploy.tests.helpers import TemporaryDirectoryMixin, make_config

FIRST_TARGET = next(iter(TARGETS))


class EnvFileTest(unittest.TestCase):
    def test_render_round_trip_keeps_literal_values(self):
        values = {"A": "plain", "B": "  padded ", "C": "'quoted'", "D": 'a"b$c#d', "E": ""}
        text = render_env([("section", list(values.items()))], header=("header",))
        self.assertEqual(parse_env(text), values)

    def test_raw_values_are_not_quoted(self):
        text = render_env([("", [("PASSWORD", "it's$#raw")])], raw=True)
        self.assertIn("PASSWORD=it's$#raw\n", text)
        self.assertEqual(parse_env(text, strip_quotes=False)["PASSWORD"], "it's$#raw")
        with self.assertRaises(DeployError):
            render_env([("", [("PASSWORD", " space")])], raw=True)

    def test_line_breaks_are_rejected(self):
        with self.assertRaises(DeployError):
            render_env([("", [("KEY", "a\nb")])])


class ConfigTest(TemporaryDirectoryMixin, unittest.TestCase):
    def test_environment_defaults(self):
        test = make_config("test", FRONTEND_TARGET=FIRST_TARGET)
        self.assertEqual(test["BACKEND_PORT"], "18080")
        self.assertEqual(test["DEPLOY_ROOT"], "/srv/apptemplate/test")
        self.assertEqual(test["FRONTEND_BUILD_MODE"], "test")
        self.assertEqual(test["BACKEND_BIND_ADDRESS"], "127.0.0.1")
        prod = make_config("prod", FRONTEND_TARGET=FIRST_TARGET)
        self.assertEqual(prod["BACKEND_PORT"], "8000")
        self.assertEqual(prod["COMPOSE_PROJECT_NAME"], "apptemplate-prod")

    def test_unknown_target_lists_installed_targets(self):
        with self.assertRaisesRegex(DeployError, FIRST_TARGET):
            make_config(FRONTEND_TARGET="ftp")

    def test_managed_nginx_requires_commands(self):
        with self.assertRaisesRegex(DeployError, "NGINX_TEST_COMMAND"):
            make_config(FRONTEND_TARGET=FIRST_TARGET, NGINX_PROVIDER="bt")
        with self.assertRaisesRegex(DeployError, "NGINX_PROVIDER"):
            make_config(FRONTEND_TARGET=FIRST_TARGET, NGINX_SITE_FILE="/etc/site.conf")

    def test_paths_cannot_inject_nginx_syntax(self):
        with self.assertRaises(DeployError):
            make_config(FRONTEND_TARGET=FIRST_TARGET, DEPLOY_ROOT="/srv/app;evil")
        with self.assertRaises(DeployError):
            make_config(FRONTEND_TARGET=FIRST_TARGET, DEPLOY_ROOT="/srv/my app")

    def test_path_map_translates_only_visible_directories(self):
        config = make_config(
            FRONTEND_TARGET=FIRST_TARGET,
            NGINX_PROVIDER="custom",
            NGINX_TEST_COMMAND="nginx -t",
            NGINX_RELOAD_COMMAND="nginx -s reload",
            NGINX_PATH_MAP="/opt/panel/www=/www",
        )
        self.assertEqual(config.nginx_path("/opt/panel/www/sites/a"), "/www/sites/a")
        self.assertEqual(config.nginx_path("/opt/panel/www"), "/www")
        with self.assertRaisesRegex(DeployError, "visible"):
            config.nginx_path("/opt/panel/wwwroot")

    def test_load_config_rejects_unknown_keys_and_limits_environment_overrides(self):
        path = self.tmp / "test.env"
        path.write_text(f"FRONTEND_TARGET={FIRST_TARGET}\nREMOTE_HOST=203.0.113.10\n")
        config = load_config(
            self.tmp,
            "test",
            path,
            environ={"REMOTE_HOST": "198.51.100.1", "REGISTRY_PASSWORD": "from-env"},
        )
        self.assertEqual(config["REMOTE_HOST"], "203.0.113.10")
        self.assertEqual(config["REGISTRY_PASSWORD"], "from-env")
        self.assertNotIn("REGISTRY_PASSWORD", config.public())
        path.write_text("UNKNOWN_KEY=1\n")
        with self.assertRaisesRegex(DeployError, "UNKNOWN_KEY"):
            load_config(self.tmp, "test", path, environ={})

    def test_https_frontend_rejects_plain_http_api(self):
        config = make_config(
            FRONTEND_TARGET=FIRST_TARGET, API_BASE_URL="http://api.example.com", CDN_API_PROXY=""
        )
        with self.assertRaisesRegex(DeployError, "HTTPS"):
            config.preflight("frontend", remote=False)


if __name__ == "__main__":
    unittest.main()
