import unittest

from Deploy.lib.common import DeployError
from Deploy.lib.nginx import NginxManager, SiteFile, render_api_site
from Deploy.lib.registry import TARGETS
from Deploy.tests.helpers import FakeRunner, TemporaryDirectoryMixin, make_config

FIRST_TARGET = next(iter(TARGETS))
MANAGED = {
    "FRONTEND_TARGET": FIRST_TARGET,
    "NGINX_PROVIDER": "custom",
    "NGINX_TEST_COMMAND": "nginx -t",
    "NGINX_RELOAD_COMMAND": "nginx -s reload",
}


class ApiSiteTest(unittest.TestCase):
    def test_root_api_domain_proxies_everything_and_serves_backend_files(self):
        content = render_api_site(make_config(**MANAGED, API_BASE_URL="https://api.example.com"))
        self.assertIn("location / {\n    proxy_pass http://127.0.0.1:18080;", content)
        self.assertIn("location = /metrics {\n    allow 127.0.0.1;", content)
        self.assertIn("location ^~ /metrics/ {\n    allow 127.0.0.1;", content)
        self.assertIn("alias /srv/apptemplate/test/shared/static/;", content)
        self.assertIn("alias /srv/apptemplate/test/shared/media/;", content)
        self.assertIn("location ^~ /static/", content)

    def test_api_path_prefix_is_stripped(self):
        content = render_api_site(
            make_config(**MANAGED, API_BASE_URL="https://api.example.com/v1", BACKEND_PORT="9000")
        )
        self.assertIn("location = /v1 {\n    absolute_redirect off;\n    return 308 /v1/;", content)
        self.assertIn("location = /v1/metrics {\n    allow 127.0.0.1;", content)
        self.assertIn("location ^~ /v1/metrics/ {\n    allow 127.0.0.1;", content)
        self.assertIn("location ^~ /v1/ {\n    proxy_pass http://127.0.0.1:9000/;", content)
        self.assertIn("location ^~ /admin/ {\n    proxy_pass http://127.0.0.1:9000;", content)

    def test_custom_admin_url_path_is_synced_to_nginx(self):
        content = render_api_site(
            make_config(
                **MANAGED,
                API_BASE_URL="https://api.example.com/v1",
                ADMIN_URL_PATH="ops-portal",
                BACKEND_PORT="9000",
            )
        )
        self.assertIn("location ^~ /ops-portal/ {\n    proxy_pass http://127.0.0.1:9000;", content)
        self.assertNotIn("location ^~ /admin/", content)

    def test_unsafe_api_path_is_rejected(self):
        with self.assertRaises(DeployError):
            render_api_site(make_config(**MANAGED, API_BASE_URL="https://api.example.com/a;b"))


class NginxManagerTest(TemporaryDirectoryMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.site = self.tmp / "rewrite" / "site.conf"
        self.site.parent.mkdir()
        self.site.write_text("# panel default\n")
        self.config = make_config(**MANAGED)

    def test_apply_writes_tests_and_reloads_only_on_change(self):
        runner = FakeRunner()
        manager = NginxManager(self.config, runner, [])
        self.assertTrue(manager.apply([SiteFile("site", str(self.site), "# managed\n")]))
        self.assertEqual(self.site.read_text(), "# managed\n")
        self.assertEqual(runner.calls, [["nginx", "-t"], ["nginx", "-s", "reload"]])
        self.assertFalse(manager.apply([SiteFile("site", str(self.site), "# managed\n")]))
        self.assertEqual(len(runner.calls), 2)

    def test_broken_test_command_reports_the_original_failure(self):
        manager = NginxManager(self.config, FakeRunner({"nginx -t": 2}), [])
        with self.assertRaises(DeployError) as raised:
            manager.apply([SiteFile("site", str(self.site), "x\n")])
        self.assertIn("Nginx test failed", str(raised.exception))
        self.assertIn("still fails after restoring", str(raised.exception))
        self.assertEqual(self.site.read_text(), "# panel default\n")

    def test_failed_test_restores_previous_file(self):
        runner = FakeRunner({"nginx -t": 1})
        manager = NginxManager(self.config, runner, [])
        with self.assertRaisesRegex(DeployError, "restored"):
            manager.apply([SiteFile("site", str(self.site), "broken\n")])
        self.assertEqual(self.site.read_text(), "# panel default\n")
        self.assertEqual(runner.calls[-1], ["nginx", "-s", "reload"])

    def test_restore_removes_files_that_did_not_exist(self):
        created = self.tmp / "rewrite" / "api.conf"
        manager = NginxManager(self.config, FakeRunner(), [])
        manager.apply([SiteFile("api", str(created), "# api\n")])
        manager.restore()
        self.assertFalse(created.exists())

    def test_missing_panel_site_directory_is_reported(self):
        manager = NginxManager(self.config, FakeRunner(), [])
        with self.assertRaisesRegex(DeployError, "Create the site"):
            manager.apply([SiteFile("site", str(self.tmp / "absent" / "site.conf"), "x\n")])

    def test_unmanaged_provider_never_touches_files(self):
        config = make_config(FRONTEND_TARGET=FIRST_TARGET)
        runner = FakeRunner()
        self.assertFalse(
            NginxManager(config, runner, []).apply([SiteFile("s", str(self.site), "x")])
        )
        self.assertEqual(self.site.read_text(), "# panel default\n")
        self.assertEqual(runner.calls, [])

    def test_arbitrary_shell_nginx_command_is_rejected_by_whitelist(self):
        evil_config = make_config(
            FRONTEND_TARGET=FIRST_TARGET,
            NGINX_PROVIDER="custom",
            NGINX_TEST_COMMAND="/bin/sh -c 'id'",
            NGINX_RELOAD_COMMAND="nginx -s reload",
        )
        manager = NginxManager(evil_config, FakeRunner(), [])
        with self.assertRaisesRegex(DeployError, "whitelist"):
            manager.apply([SiteFile("site", str(self.site), "# changed\n")])


if __name__ == "__main__":
    unittest.main()
