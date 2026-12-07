import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

from Deploy.lib import wizard
from Deploy.lib.common import ROOT, read_env
from Deploy.lib.config import load_config
from Deploy.lib.registry import MINIPROGRAM
from Deploy.lib.release import tree_checksum
from Deploy.lib.remote import RemoteDeployer
from Deploy.tests.helpers import FakeRunner, TemporaryDirectoryMixin, make_config

BT = {
    "FRONTEND_TARGET": "static",
    "NGINX_PROVIDER": "bt",
    "NGINX_SITE_FILE": "/www/server/panel/vhost/rewrite/test.example.com.conf",
    "NGINX_TEST_COMMAND": "/www/server/nginx/sbin/nginx -t",
    "NGINX_RELOAD_COMMAND": "/www/server/nginx/sbin/nginx -s reload",
}


class StaticSiteTest(unittest.TestCase):
    def test_same_origin_site_proxies_api_and_serves_backend_files(self):
        content = make_config(**BT).target.nginx_site(make_config(**BT))
        self.assertIn("location ^~ /api/ {\n    proxy_pass http://127.0.0.1:18080/;", content)
        self.assertIn("root /srv/apptemplate/test/frontend;", content)
        self.assertIn("location ^~ /releases/", content)
        self.assertIn("alias /srv/apptemplate/test/shared/media/;", content)
        self.assertIn("try_files $uri $uri/ /index.html;", content)

    def test_independent_api_domain_omits_the_api_proxy(self):
        config = make_config(**BT, API_BASE_URL="https://api.example.com")
        self.assertNotIn("/api/", config.target.nginx_site(config))

    def test_one_panel_paths_are_mapped_into_the_container(self):
        www = "/opt/1panel/apps/openresty/openresty/www"
        config = make_config(
            FRONTEND_TARGET="static",
            NGINX_PROVIDER="1panel",
            NGINX_SITE_FILE=f"{www}/sites/test.example.com/rewrite/test.example.com.conf",
            NGINX_TEST_COMMAND="docker exec openresty nginx -t",
            NGINX_RELOAD_COMMAND="docker exec openresty nginx -s reload",
            NGINX_PATH_MAP=f"{www}=/www",
            DEPLOY_ROOT=f"{www}/apptemplate/test",
            FRONTEND_ROOT=f"{www}/sites/test.example.com/index",
        )
        content = config.target.nginx_site(config)
        self.assertIn("root /www/sites/test.example.com/index;", content)
        self.assertIn("alias /www/apptemplate/test/shared/static/;", content)
        self.assertNotIn(www, content.split("\n", 2)[2])


class StaticReleaseTest(TemporaryDirectoryMixin, unittest.TestCase):
    """Publish into a real FRONTEND_ROOT and write the panel include via the release flow."""

    def test_publish_rollback_keeps_versioned_files_and_restores_entry(self):
        rewrite = self.tmp / "vhost/rewrite"
        rewrite.mkdir(parents=True)
        site = rewrite / "test.example.com.conf"
        site.write_text("")
        public = self.tmp / "wwwroot"
        public.mkdir()
        (public / "index.html").write_text("panel placeholder")
        bundle = self.tmp / "bundle"
        (bundle / "Deploy").mkdir(parents=True)
        (bundle / "frontend/assets").mkdir(parents=True)
        (bundle / "frontend/assets/index-AbCdEf12.js").write_text("1")
        releases = []

        def deploy(version, html, action="update"):
            (bundle / "frontend/index.html").write_text(html)
            config = make_config(
                **{**BT, "NGINX_SITE_FILE": str(site)},
                DEPLOY_ROOT=str(self.tmp / "deploy"),
                FRONTEND_ROOT=str(public),
                HEALTH_TIMEOUT="1",
            )
            deployer = RemoteDeployer(config, bundle, runner=FakeRunner())
            if action == "update":
                releases.append(f"{version}-20261204T000000-0000000{len(releases)}")
            served = releases[-1] if action == "update" else releases[0]

            def fetch(url, *, headers=None):
                if url.endswith("/config.json"):
                    body = {"releaseId": served, "appVersion": served[:2], "apiBaseUrl": "/api"}
                    return json.dumps(body).encode(), {"Cache-Control": "no-store"}
                if url.endswith("/health/"):
                    return b'{"status": "ok"}', {}
                if url.endswith(".js"):
                    asset = public / urlsplit(url).path.lstrip("/")
                    return asset.read_bytes(), {"Content-Type": "application/javascript"}
                return (public / "index.html").read_bytes(), {}

            deployer.fetch = fetch
            metadata = {
                "releaseId": releases[-1],
                "appVersion": version,
                "frontendArtifactSha256": tree_checksum(bundle / "frontend"),
            }
            return deployer.execute(action, "frontend", metadata=metadata)

        deploy("v1", '<html><head></head><body><script src="./assets/index-AbCdEf12.js">')
        first = releases[0]
        entry = (public / "index.html").read_text()
        self.assertIn(f'content="{first}"', entry)
        self.assertIn(f'src="/releases/{first}/assets/index-AbCdEf12.js"', entry)
        self.assertTrue((public / f"releases/{first}/config.json").is_file())
        self.assertIn("location ^~ /releases/", site.read_text())
        self.assertEqual(
            (self.tmp / f"deploy/releases/{first}/previous-entry.html").read_text(),
            "panel placeholder",
        )
        deploy("v2", "<html><head></head><body>v2</body></html>")
        self.assertIn(releases[1], (public / "index.html").read_text())
        deploy("v1", "", action="rollback")
        self.assertIn(f'content="{first}"', (public / "index.html").read_text())
        self.assertTrue((public / f"releases/{releases[1]}").is_dir())


class WizardStaticTest(TemporaryDirectoryMixin, unittest.TestCase):
    def test_configure_environment_writes_consistent_files(self):
        key = self.tmp / "id_ed25519"
        key.write_text("private key\n")
        answers = [
            "203.0.113.10", "", "", str(key),  # server, user, port, key
            "1", "https://test.example.com", "1", "n",  # static, domain, same-origin API, no probe
            "1", "", "", "",  # 宝塔, test/reload commands, deploy root
            "", "",  # frontend root, rewrite file
            "", "", "", "", "y", "deployer",  # backend port, registry, repo, platform, account
            "1", "", "", "", "app",  # external MySQL
            "1", "", "", "",  # external Redis
        ]  # fmt: skip
        if MINIPROGRAM:
            answers.append("")
        secrets = ["registry-pass", "db-pass", "", ""]
        console = wizard.Console(
            reader=lambda prompt: answers.pop(0),
            secret_reader=lambda prompt: secrets.pop(0),
            writer=lambda text="": None,
        )
        with (
            mock.patch.object(wizard, "CONFIG_DIR", self.tmp),
            mock.patch.object(wizard, "setup_known_hosts", return_value="~/.ssh/known_hosts"),
        ):
            values, backend = wizard.configure_environment(console, "test")
            config_path, backend_path = wizard.write_environment("test", values, backend)
        self.assertEqual((answers, secrets), ([], []))
        config = load_config(ROOT, "test", config_path, environ={})
        self.assertEqual(config["FRONTEND_ROOT"], "/www/wwwroot/test.example.com")
        self.assertEqual(config["NGINX_SITE_FILE"], BT["NGINX_SITE_FILE"])
        self.assertEqual(config["NGINX_TEST_COMMAND"], BT["NGINX_TEST_COMMAND"])
        self.assertEqual(config["REGISTRY_PASSWORD"], "registry-pass")
        self.assertEqual(config_path.stat().st_mode & 0o777, 0o600)

        written = read_env(backend_path, strip_quotes=False)
        template = read_env(ROOT / "Backend/.env.test.example", strip_quotes=False)
        self.assertEqual(written["ALLOWED_HOSTS"], "test.example.com,127.0.0.1")
        self.assertEqual(written["CSRF_TRUSTED_ORIGINS"], "https://test.example.com")
        self.assertEqual(written["CORS_ALLOWED_ORIGINS"], "")
        self.assertEqual(written["MYSQL_HOST"], "host.docker.internal")
        self.assertEqual(written["MYSQL_PASSWORD"], "db-pass")
        self.assertEqual(written["REDIS_DB"], "1")
        self.assertEqual(written["REDIS_KEY_PREFIX"], "apptemplate-test")
        self.assertGreaterEqual(len(written["SECRET_KEY"]), 50)
        self.assertNotEqual(written["SECRET_KEY"], template.get("SECRET_KEY"))
        # Every template key is present, and unasked settings keep the template defaults.
        self.assertLessEqual(set(template), set(written))
        self.assertEqual(written["GUNICORN_WORKERS"], template["GUNICORN_WORKERS"])
        self.assertEqual(backend_path.stat().st_mode & 0o777, 0o600)


@unittest.skipUnless(
    os.environ.get("APPTEMPLATE_DOCKER_TESTS") == "1" and shutil.which("docker"),
    "set APPTEMPLATE_DOCKER_TESTS=1 to run the Nginx container test",
)
class StaticNginxContainerTest(TemporaryDirectoryMixin, unittest.TestCase):
    """Load the generated include into a 宝塔-like server block in a real Nginx."""

    IMAGE = os.environ.get("APPTEMPLATE_NGINX_IMAGE", "nginx:1.30.5-alpine")

    def test_routes_cache_headers_and_proxy(self):
        files = {
            "frontend/index.html": "<html><head></head><body>entry</body></html>",
            "frontend/releases/r1/config.json": '{"releaseId":"r1"}',
            "frontend/releases/r1/assets/index-AbCdEf12.js": "export default 1",
            "static/admin/base.css": "body{}",
            "media/a.png": "png",
        }
        for name, text in files.items():
            (self.tmp / name).parent.mkdir(parents=True, exist_ok=True)
            (self.tmp / name).write_text(text)
        config = make_config(**BT)
        (self.tmp / "site.conf").write_text(config.target.nginx_site(config))
        (self.tmp / "server.conf").write_text(
            "server {\n listen 80;\n root /www/wwwroot/site;\n"
            " include /etc/nginx/site.conf;\n"
            " location ~ .*\\.(gif|jpg|jpeg|png|bmp|swf)$ { expires 30d; }\n"
            " location ~ .*\\.(js|css)?$ { expires 12h; }\n}\n"
            'server {\n listen 18080;\n location / { return 200 "api:$request_uri"; }\n}\n'
        )
        mounts = {
            "server.conf": "/etc/nginx/conf.d/default.conf",
            "site.conf": "/etc/nginx/site.conf",
            "frontend": "/srv/apptemplate/test/frontend",
            "static": "/srv/apptemplate/test/shared/static",
            "media": "/srv/apptemplate/test/shared/media",
        }
        arguments = ["docker", "run", "-d", "-p", "127.0.0.1::80"]
        for source, target in mounts.items():
            arguments += ["-v", f"{self.tmp / source}:{target}:ro"]
        container = subprocess.run(
            [*arguments, self.IMAGE], capture_output=True, text=True, check=True
        ).stdout.strip()
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", container], capture_output=True)
        port = subprocess.run(
            ["docker", "port", container, "80/tcp"], capture_output=True, text=True, check=True
        ).stdout.split()[0]

        def get(path):
            for _ in range(50):
                try:
                    with urlopen(f"http://{port}{path}", timeout=5) as response:
                        return response.status, response.headers, response.read().decode()
                except HTTPError as error:
                    return error.code, error.headers, ""
                except OSError:
                    time.sleep(0.1)
            self.fail("Nginx did not start")

        for path in ("/", "/signup_login"):
            status, headers, body = get(path)
            self.assertEqual((status, "entry" in body), (200, True))
            self.assertIn("no-cache", headers["Cache-Control"])
        self.assertEqual(get("/releases/r1/config.json")[1]["Cache-Control"], "no-store")
        self.assertIn("immutable", get("/releases/r1/assets/index-AbCdEf12.js")[1]["Cache-Control"])
        self.assertEqual(get("/releases/missing/index-AbCdEf12.js")[0], 404)
        self.assertEqual(get("/api/health/?a=1")[2], "api:/health/?a=1")
        self.assertEqual(get("/admin/login/?next=/admin/")[2], "api:/admin/login/?next=/admin/")
        self.assertEqual(get("/static/admin/base.css")[2], "body{}")
        self.assertEqual(get("/media/a.png")[1]["Cache-Control"], "no-cache")


if __name__ == "__main__":
    unittest.main()
