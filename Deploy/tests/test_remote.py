import json
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

from Deploy.lib import cli, registry
from Deploy.lib.common import DeployError
from Deploy.lib.plugins import FrontendTarget
from Deploy.lib.release import tree_checksum
from Deploy.lib.remote import RemoteDeployer
from Deploy.tests.helpers import FakeRunner, TemporaryDirectoryMixin, make_config

DIGEST = "registry.example.com/app@sha256:" + "a" * 64


class FakeTarget(FrontendTarget):
    """Keeps the published entry in memory and renders a one-line panel include."""

    name = "fake"
    module = "frontend-fake"
    serves_nginx_site = True

    def __init__(self):
        self.entry = None

    def configure(self, config, explicit):
        if "API_UPSTREAM" not in explicit:
            config.values["API_UPSTREAM"] = f"127.0.0.1:{config['BACKEND_PORT']}"

    def location(self, config):
        return ("fake", config["FRONTEND_ROOT"])

    def read_entry(self, deployer, config):
        return self.entry

    def write_entry(self, deployer, config, content):
        self.entry = content

    def publish(self, deployer, record, artifact):
        self.entry = (artifact / "index.html").read_bytes()

    def nginx_site(self, config):
        return f"# site for {config['FRONTEND_URL']}\n"


class RemoteFlowTest(TemporaryDirectoryMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.target = FakeTarget()
        registry.TARGETS["fake"] = self.target
        self.addCleanup(registry.TARGETS.pop, "fake")
        self.site = self.tmp / "panel" / "site.conf"
        self.site.parent.mkdir()
        self.site.write_text("# panel default\n")
        self.root = self.tmp / "deploy"
        self.root.mkdir()
        self.env_file = self.root / "backend.env"
        self.env_file.write_text("SECRET_KEY=old\n")
        self.bundle = self.tmp / "bundle"
        (self.bundle / "Deploy").mkdir(parents=True)
        (self.bundle / "frontend").mkdir()
        (self.bundle / "frontend/index.html").write_text("<html><head></head><body></body></html>")
        self.healthy = True
        self.release_id = ""

    def deployer(self, runner, backend_env=None, **values):
        config = make_config(
            FRONTEND_TARGET="fake",
            DEPLOY_ROOT=str(self.root),
            NGINX_PROVIDER="custom",
            NGINX_SITE_FILE=str(self.site),
            NGINX_TEST_COMMAND="nginx -t",
            NGINX_RELOAD_COMMAND="nginx -s reload",
            HEALTH_TIMEOUT="1",
            **values,
        )
        deployer = RemoteDeployer(config, self.bundle, runner=runner, backend_env=backend_env)
        deployer.fetch = self.fetch
        return deployer

    def metadata(self, version="v1"):
        self.release_id = f"{version}-20261204T000000-{version * 4}"[:40]
        return {
            "releaseId": self.release_id,
            "appVersion": version,
            "frontendArtifactSha256": tree_checksum(self.bundle / "frontend"),
            "backendImage": DIGEST,
        }

    def fetch(self, url, *, headers=None):
        if not self.healthy:
            raise DeployError("Health request failed: unhealthy")
        version = self.release_id.split("-", 1)[0]
        if url.endswith("/health/"):
            return json.dumps({"status": "ok", "version": version}).encode(), {}
        if url.endswith("/config.json"):
            body = {"releaseId": self.release_id, "appVersion": version, "apiBaseUrl": "/api"}
            return json.dumps(body).encode(), {"Cache-Control": "no-store"}
        return f'<meta name="apptemplate-release" content="{self.release_id}">'.encode(), {}

    def current(self):
        return json.loads((self.root / ".deploy-state/current.json").read_text())

    def test_frontend_release_writes_nginx_include_and_commits(self):
        runner = FakeRunner()
        self.deployer(runner).execute("update", "frontend", metadata=self.metadata())
        self.assertEqual(self.site.read_text(), "# site for https://test.example.com\n")
        self.assertEqual(runner.commands("nginx"), [["nginx", "-t"], ["nginx", "-s", "reload"]])
        self.assertEqual(self.current()["releaseId"], self.release_id)
        self.assertIn(b"apptemplate-release", self.target.entry)

    def test_failed_verification_restores_include_and_previous_entry(self):
        self.target.entry = b"entry before managed releases"
        self.healthy = False
        with self.assertRaisesRegex(DeployError, "Release failed"):
            self.deployer(FakeRunner()).execute("update", "frontend", metadata=self.metadata())
        self.assertEqual(self.site.read_text(), "# panel default\n")
        self.assertEqual(self.target.entry, b"entry before managed releases")
        self.assertFalse((self.root / ".deploy-state/current.json").exists())

    def test_frontend_health_rejects_html_for_scripts_and_styles(self):
        deployer = self.deployer(FakeRunner())
        metadata = self.metadata()
        record = {
            "releaseId": self.release_id,
            "version": metadata["appVersion"],
            "config": deployer.config.public(),
        }
        deployer.retry = lambda probe, timeout: probe()
        for tag, filename in (
            ('<script type="module" src="/assets/app.js"></script>', "app.js"),
            ('<link rel="modulepreload" href="/assets/chunk.js">', "chunk.js"),
            ('<link rel="stylesheet" href="/assets/app.css">', "app.css"),
        ):
            with self.subTest(filename=filename):
                entry = f'<meta name="apptemplate-release" content="{self.release_id}">{tag}'

                def fetch(url, *, headers=None):
                    if url.endswith(("/", "/signup_login", f"/assets/{filename}")):
                        return entry.encode(), {"Content-Type": "text/html; charset=utf-8"}
                    return self.fetch(url, headers=headers)

                deployer.fetch = fetch
                with self.assertRaisesRegex(DeployError, r"Frontend entry asset .*text/html"):
                    deployer.verify_frontend(record)

    def test_concurrent_component_releases_keep_both_successful_versions(self):
        original = self.deployer(FakeRunner())
        original.execute("update", "all", metadata=self.metadata("v1"))
        backend_metadata = self.metadata("v2")
        frontend_metadata = self.metadata("v3")
        backend = self.deployer(FakeRunner())
        frontend = self.deployer(FakeRunner())
        backend_switched = Event()
        finish_backend = Event()
        apply_backend = backend.apply_backend
        backend_health = b'{"status":"ok","version":"v2"}'

        def backend_fetch(url, *, headers=None):
            self.assertTrue(url.endswith("/health/"), url)
            return backend_health, {}

        def frontend_fetch(url, *, headers=None):
            if url.endswith("/health/"):
                return backend_health, {}
            return self.fetch(url, headers=headers)

        def switch_backend(state):
            apply_backend(state)
            backend_switched.set()
            self.assertTrue(finish_backend.wait(10))

        backend.fetch = Mock(side_effect=backend_fetch)
        frontend.fetch = frontend_fetch
        backend.apply_backend = switch_backend
        frontend.retry = lambda probe, timeout: probe()
        with ThreadPoolExecutor(max_workers=2) as executor:
            pending_backend = executor.submit(
                backend.execute, "update", "backend", metadata=backend_metadata
            )
            try:
                self.assertTrue(backend_switched.wait(5))
                pending_frontend = executor.submit(
                    frontend.execute, "update", "frontend", metadata=frontend_metadata
                )
                frontend_release = pending_frontend.result(timeout=5)
            finally:
                finish_backend.set()
            current = pending_backend.result(timeout=5)

        self.assertEqual(current["previousId"], frontend_release["releaseId"])
        self.assertEqual(current["frontend"]["version"], "v3")
        self.assertEqual(current["backend"]["version"], "v2")
        self.assertEqual(current, self.current())
        backend.fetch.assert_any_call(
            "https://test.example.com/api/health/",
            headers={"Origin": "https://test.example.com"},
        )

    def test_component_lock_excludes_same_component_and_legacy_releases(self):
        store = self.deployer(FakeRunner()).store
        with store.component_lock("frontend"):
            for name in ("lock", "frontend.lock"):
                with self.subTest(name=name), self.assertRaises(DeployError), store.lock(name):
                    self.fail("An occupied lock was acquired")
            with store.lock("backend.lock"), store.lock("current.lock"):
                self.assertIsNone(store.current())

    def test_rollback_renders_the_include_of_the_previous_release(self):
        self.deployer(FakeRunner()).execute("update", "frontend", metadata=self.metadata("v1"))
        first = self.release_id
        (self.bundle / "frontend/index.html").write_text("<html><head></head><body>2</body></html>")
        self.deployer(FakeRunner(), FRONTEND_URL="https://new.example.com").execute(
            "update", "frontend", metadata=self.metadata("v2")
        )
        self.assertEqual(self.site.read_text(), "# site for https://new.example.com\n")
        self.release_id = first
        self.deployer(FakeRunner(), FRONTEND_URL="https://new.example.com").execute(
            "rollback", "frontend"
        )
        self.assertEqual(self.site.read_text(), "# site for https://test.example.com\n")
        self.assertEqual(self.current()["frontend"]["releaseId"], first)

    def test_backend_env_is_replaced_on_success(self):
        runner = FakeRunner()
        self.deployer(runner, backend_env="SECRET_KEY=new\n").execute(
            "update", "backend", metadata=self.metadata()
        )
        self.assertEqual(self.env_file.read_text(), "SECRET_KEY=new\n")
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)
        self.assertTrue(runner.commands("backend-init check-migrations"))
        self.assertTrue(runner.commands("up -d --no-deps backend"))

    def test_first_backend_can_migrate_after_frontend_only_release(self):
        self.deployer(FakeRunner()).execute("update", "frontend", metadata=self.metadata("v1"))
        runner = FakeRunner(failures={"backend-init check-migrations": 1})
        state = self.deployer(runner).execute("update", "backend", metadata=self.metadata("v2"))

        self.assertTrue(runner.commands("backend-init migrate"))
        self.assertTrue(state["backend"]["migrationsApplied"])
        self.assertEqual(state["frontend"]["version"], "v1")

    def test_backend_env_is_restored_when_the_release_fails(self):
        self.healthy = False
        with self.assertRaisesRegex(DeployError, "Release failed"):
            self.deployer(FakeRunner(), backend_env="SECRET_KEY=new\n").execute(
                "update", "backend", metadata=self.metadata()
            )
        self.assertEqual(self.env_file.read_text(), "SECRET_KEY=old\n")

    def test_sync_env_keeps_a_backup(self):
        result = self.deployer(FakeRunner(), backend_env="SECRET_KEY=synced\n").sync_env()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.env_file.read_text(), "SECRET_KEY=synced\n")
        backup = self.root / ".deploy-state/backend.env.previous"
        self.assertEqual(backup.read_text(), "SECRET_KEY=old\n")

    def test_invalid_backend_env_is_rejected(self):
        with self.assertRaises(DeployError):
            self.deployer(FakeRunner(), backend_env="not an assignment\n")

    def test_multi_hop_rollback_blocks_intermediate_unsafe_migration(self):
        """V1 -> V2(不可逆迁移) -> V3(无迁移热修)，跨版本回滚至 V1 必须被阻止。"""
        deployer = self.deployer(FakeRunner())
        v1 = {
            "schema": 1,
            "releaseId": "rel-v1",
            "previousId": None,
            "backend": {"artifactId": "art-1", "migrationsApplied": False, "rollbackSafe": True},
        }
        v2 = {
            "schema": 1,
            "releaseId": "rel-v2",
            "previousId": "rel-v1",
            "backend": {"artifactId": "art-2", "migrationsApplied": True, "rollbackSafe": False},
        }
        v3 = {
            "schema": 1,
            "releaseId": "rel-v3",
            "previousId": "rel-v2",
            "backend": {"artifactId": "art-3", "migrationsApplied": False, "rollbackSafe": True},
        }
        for state in (v1, v2, v3):
            deployer.store.commit(state)

        with self.assertRaisesRegex(DeployError, "Database compatibility"):
            deployer._ensure_rollback_migrations_safe(v3, v1)

    def test_redact_masks_url_encoded_secrets(self):
        from Deploy.lib.common import redact

        raw_pwd = "p@ss:w/rd#1"
        output = redact(f"redis://:p%40ss%3Aw%2Frd%231@redis:6379 and {raw_pwd}", [raw_pwd])
        self.assertNotIn("p%40ss", output)
        self.assertNotIn(raw_pwd, output)

    def test_cross_origin_frontend_verify_allows_bearer_cors_without_credentials(self):
        """纯 Bearer JWT 架构(CORS_ALLOW_CREDENTIALS=false)跨域发布验证不得因缺少 credentials 头而回滚。"""
        deployer = self.deployer(FakeRunner(), API_BASE_URL="https://api.example.com")
        release_id = "v1-20261206T000000-1234567890"

        def cross_origin_fetch(url, *, headers=None):
            if url.endswith("/health/"):
                return json.dumps({"status": "ok", "version": "v1"}).encode(), {
                    "Access-Control-Allow-Origin": "https://test.example.com",
                }
            if url.endswith("/config.json"):
                return (
                    json.dumps(
                        {
                            "releaseId": release_id,
                            "appVersion": "v1",
                            "apiBaseUrl": "https://api.example.com",
                        }
                    ).encode(),
                    {"Cache-Control": "no-store"},
                )
            return f'<meta name="apptemplate-release" content="{release_id}">'.encode(), {}

        deployer.fetch = cross_origin_fetch
        deployer.verify_frontend(
            {
                "releaseId": release_id,
                "version": "v1",
                "config": dict(deployer.config.values),
            }
        )

    def test_docker_services_isolate_credentials_from_backend_env(self):
        """MySQL 与 Redis 容器使用独立 0600 凭据文件，不暴露 SECRET_KEY 与 JWT_SECRET_KEY。"""
        from Deploy.lib.services.mysql import PLUGIN as MYSQL
        from Deploy.lib.services.redis import PLUGIN as REDIS

        deployer = self.deployer(FakeRunner())
        private = {
            "SECRET_KEY": "top-secret-django-key",
            "JWT_SECRET_KEY": "top-secret-jwt-key",
            "MYSQL_NAME": "app_prod",
            "MYSQL_USER": "app_user",
            "MYSQL_PASSWORD": "db_password",
            "MYSQL_ROOT_PASSWORD": "root_password",
            "REDIS_PASSWORD": "redis_password",
        }
        MYSQL.prepare(deployer, deployer.config, private)
        REDIS.prepare(deployer, deployer.config, private)

        mysql_env = (self.root / "mysql.env").read_text()
        redis_env = (self.root / "redis.env").read_text()
        self.assertIn("MYSQL_PASSWORD=db_password", mysql_env)
        self.assertNotIn("SECRET_KEY", mysql_env)
        self.assertNotIn("JWT_SECRET_KEY", mysql_env)
        self.assertEqual(redis_env, "REDIS_PASSWORD=redis_password\n")
        self.assertEqual((self.root / "mysql.env").stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / "redis.env").stat().st_mode & 0o777, 0o600)

    def test_init_project_dev_env_matches_compose_dev_credentials(self):
        """scripts/init-project.py --init-dev-env 生成的 MySQL 账号密码与 compose.dev.yml 保持一致。"""
        import importlib.util

        spec = importlib.util.spec_from_file_location("init_project", "scripts/init-project.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        sandbox = self.tmp / "init-sandbox"
        (sandbox / "Backend").mkdir(parents=True)
        (sandbox / "compose.dev.yml").write_text(
            "MYSQL_DATABASE: ${DEV_MYSQL_NAME:-apptemplate_dev}\n"
            "MYSQL_USER: ${DEV_MYSQL_USER:-apptemplate}\n"
            "MYSQL_PASSWORD: ${DEV_MYSQL_PASSWORD:-apptemplate_dev_password}\n",
            encoding="utf-8",
        )
        (sandbox / "Backend" / ".env.dev.example").write_text(
            "SECRET_KEY=CHANGE_ME\nMYSQL_NAME=apptemplate_dev\n"
            "MYSQL_USER=CHANGE_ME\nMYSQL_PASSWORD=CHANGE_ME\n",
            encoding="utf-8",
        )
        module.apply_project_init(sandbox, name="AcmeApp", slug="acme-app", init_dev_env=True)
        compose_text = (sandbox / "compose.dev.yml").read_text(encoding="utf-8")
        dev_env_text = (sandbox / "Backend" / ".env.dev").read_text(encoding="utf-8")
        self.assertIn("MYSQL_USER: ${DEV_MYSQL_USER:-acme-app}", compose_text)
        self.assertIn("MYSQL_PASSWORD: ${DEV_MYSQL_PASSWORD:-acme-app_dev_password}", compose_text)
        self.assertIn("MYSQL_USER=acme-app", dev_env_text)
        self.assertIn("MYSQL_PASSWORD=acme-app_dev_password", dev_env_text)


class BackendPreflightTest(unittest.TestCase):
    def test_missing_server_backend_env_stops_before_build_and_transfer(self):
        config = make_config()
        result = subprocess.CompletedProcess([], 1, "", "")
        with (
            patch.object(cli, "ssh", return_value=result) as ssh,
            patch.object(cli, "local_build") as build,
            patch.object(cli, "transfer") as transfer,
            self.assertRaisesRegex(DeployError, "backend.env is missing or unreadable"),
        ):
            cli.remote_action(config, "update", "backend")

        path = config["BACKEND_ENV_FILE"]
        self.assertEqual(ssh.call_args.args, (config, f"test -f {path} && test -r {path}"))
        build.assert_not_called()
        transfer.assert_not_called()

    def test_supplied_backend_env_can_initialize_a_server_without_the_file(self):
        config = make_config()
        backend_env = "SECRET_KEY=fixture\n"
        with (
            patch.object(cli, "check_remote_backend_env") as check_remote,
            patch.object(cli, "local_build", return_value={"appVersion": "test-version"}),
            patch.object(cli, "transfer") as transfer,
        ):
            cli.remote_action(config, "update", "backend", backend_env=backend_env)

        check_remote.assert_not_called()
        self.assertEqual(transfer.call_args.args[3]["backendEnv"], backend_env)


if __name__ == "__main__":
    unittest.main()
