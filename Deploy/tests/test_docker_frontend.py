import unittest

from Deploy.lib.common import DeployError
from Deploy.tests.helpers import make_config

PANEL = {
    "FRONTEND_TARGET": "docker",
    "NGINX_PROVIDER": "bt",
    "NGINX_SITE_FILE": "/www/server/panel/vhost/rewrite/test.example.com.conf",
    "NGINX_TEST_COMMAND": "/www/server/nginx/sbin/nginx -t",
    "NGINX_RELOAD_COMMAND": "/www/server/nginx/sbin/nginx -s reload",
}


class DockerFrontendTest(unittest.TestCase):
    def test_defaults_use_compose_network_and_test_port(self):
        config = make_config(**PANEL)
        self.assertEqual(config["FRONTEND_PORT"], "18081")
        self.assertEqual(config["API_UPSTREAM"], "backend:8000")
        self.assertEqual(config["FRONTEND_BIND_ADDRESS"], "127.0.0.1")
        self.assertEqual(make_config("prod", **PANEL)["FRONTEND_PORT"], "8080")

    def test_panel_site_forwards_every_path_to_the_container(self):
        config = make_config(**PANEL)
        content = config.target.nginx_site(config)
        for selector in ("^~ /releases/", "^~ /static/", "^~ /media/", "^~ /api/", "/"):
            self.assertIn(
                f"location {selector} {{\n    proxy_pass http://127.0.0.1:18081;", content
            )
        for metrics_selector in ("= /metrics", "^~ /metrics/", "= /api/metrics", "^~ /api/metrics/"):
            self.assertIn(f"location {metrics_selector} {{\n    allow 127.0.0.1;", content)

    def test_independent_api_domain_skips_api_proxy(self):
        config = make_config(**PANEL, API_BASE_URL="https://api.example.com")
        self.assertEqual(config["API_UPSTREAM"], "127.0.0.1:9")
        self.assertNotIn("/api/", config.target.nginx_site(config))

    def test_origin_falls_back_to_the_container_port(self):
        config = make_config(FRONTEND_TARGET="docker", FRONTEND_URL="", FRONTEND_PORT="8081")
        self.assertEqual(config.target.origin(config), "http://127.0.0.1:8081")

    def test_invalid_bind_address_is_rejected(self):
        with self.assertRaises(DeployError):
            make_config(FRONTEND_TARGET="docker", FRONTEND_BIND_ADDRESS="localhost")


if __name__ == "__main__":
    unittest.main()
