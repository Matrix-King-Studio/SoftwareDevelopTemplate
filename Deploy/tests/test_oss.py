import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from Deploy.lib.common import DeployError
from Deploy.lib.targets._object_storage import ObjectNotFound
from Deploy.lib.targets.oss import PLUGIN, OssClient
from Deploy.tests.helpers import ObjectServer, make_config

HAS_OSS_SDK = importlib.util.find_spec("alibabacloud_oss_v2") is not None


class OssValidationTest(unittest.TestCase):
    def test_internal_endpoint(self):
        internal = OssClient("apptemplate-prod", "cn-hangzhou", "id", "secret", internal=True)
        self.assertEqual(internal._host, "apptemplate-prod.oss-cn-hangzhou-internal.aliyuncs.com")

    def test_invalid_names_are_rejected(self):
        with self.assertRaises(DeployError):
            OssClient("Bad_Bucket", "cn-hangzhou", "id", "secret")
        with self.assertRaises(DeployError):
            OssClient("apptemplate-prod", "oss-cn-hangzhou.aliyuncs.com", "id", "secret")


@unittest.skipUnless(HAS_OSS_SDK, "alibabacloud-oss-v2 not installed")
class OssClientTest(unittest.TestCase):
    def test_round_trip_against_loopback_server(self):
        server = ObjectServer()
        self.addCleanup(server.close)
        oss = OssClient("apptemplate-prod", "cn-hangzhou", "id", "secret", endpoint=server.endpoint)
        oss.put("releases/r1/config.json", b"{}", "application/json", "no-store")
        _, path, headers = server.requests[-1]
        self.assertTrue(path.endswith("/releases/r1/config.json"))
        self.assertTrue(headers["authorization"].startswith("OSS4-HMAC-SHA256 Credential=id/"))
        self.assertEqual(oss.get("releases/r1/config.json"), b"{}")
        oss.delete("releases/r1/config.json")
        with self.assertRaises(ObjectNotFound):
            oss.get("releases/r1/config.json")


@unittest.skipUnless(HAS_OSS_SDK, "alibabacloud-oss-v2 not installed")
class OssTargetTest(unittest.TestCase):
    def test_publish_uploads_release_files_before_the_entry(self):
        server = ObjectServer()
        self.addCleanup(server.close)
        config = make_config(
            FRONTEND_TARGET="oss",
            API_BASE_URL="https://api.example.com",
            OSS_BUCKET="apptemplate-prod",
            OSS_REGION="cn-hangzhou",
            OSS_ACCESS_KEY_ID="id",
            OSS_ACCESS_KEY_SECRET="secret",
        )
        local = OssClient(
            "apptemplate-prod", "cn-hangzhou", "id", "secret", endpoint=server.endpoint
        )
        with tempfile.TemporaryDirectory() as folder:
            artifact = Path(folder)
            (artifact / "assets").mkdir()
            (artifact / "assets/index-AbCdEf12.js").write_text("js")
            (artifact / "config.json").write_text("{}")
            (artifact / "index.html").write_text("<html></html>")
            deployer = mock.Mock(record_config=lambda record: config)
            with mock.patch.object(PLUGIN, "client", return_value=local):
                self.assertIsNone(PLUGIN.read_entry(deployer, config))
                PLUGIN.publish(deployer, {"releaseId": "r1"}, artifact)
                self.assertEqual(PLUGIN.read_entry(deployer, config), b"<html></html>")
                PLUGIN.write_entry(deployer, config, None)
        paths = [(method, path) for method, path, _ in server.requests if method == "PUT"]
        self.assertEqual(paths[-1][0], "PUT")
        self.assertTrue(paths[-1][1].endswith("/index.html"))
        caches = {
            path: headers["cache-control"]
            for method, path, headers in server.requests
            if method == "PUT"
        }
        config_cache = next(
            val for path, val in caches.items() if path.endswith("/releases/r1/config.json")
        )
        self.assertEqual(config_cache, "no-store")

    def test_publish_copies_unchanged_assets_server_side_and_falls_back_when_source_missing(self):
        server = ObjectServer()
        self.addCleanup(server.close)
        config = make_config(
            FRONTEND_TARGET="oss",
            API_BASE_URL="https://api.example.com",
            OSS_BUCKET="apptemplate-prod",
            OSS_REGION="cn-hangzhou",
            OSS_ACCESS_KEY_ID="id",
            OSS_ACCESS_KEY_SECRET="secret",
        )
        local = OssClient(
            "apptemplate-prod", "cn-hangzhou", "id", "secret", endpoint=server.endpoint
        )
        self.assertEqual(local._max_retries, 5)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            art1 = root / "r1"
            (art1 / "assets").mkdir(parents=True)
            (art1 / "assets/hero-12345678.png").write_bytes(b"PNGDATA")
            (art1 / "assets/banner-87654321.png").write_bytes(b"BANNERDATA")
            (art1 / "config.json").write_text('{"releaseId":"r1"}')
            (art1 / "index.html").write_text("<html>r1</html>")

            art2 = root / "r2"
            (art2 / "assets").mkdir(parents=True)
            (art2 / "assets/hero-12345678.png").write_bytes(b"PNGDATA")
            (art2 / "assets/banner-87654321.png").write_bytes(b"BANNERDATA")
            (art2 / "config.json").write_text('{"releaseId":"r2"}')
            (art2 / "index.html").write_text("<html>r2</html>")

            current_state = {}
            store = mock.Mock(current=lambda: current_state)
            deployer = mock.Mock(
                restoring=False,
                store=store,
                record_config=lambda record: config,
            )
            record1 = {"releaseId": "r1", "config": config.public()}
            record2 = {"releaseId": "r2", "config": config.public()}
            with mock.patch.object(PLUGIN, "client", return_value=local):
                PLUGIN.publish(deployer, record1, art1)
                current_state["frontend"] = record1
                # Delete one old object on OSS to verify automatic PUT fallback.
                server.objects.pop("/apptemplate-prod/releases/r1/assets/banner-87654321.png", None)
                server.requests.clear()
                PLUGIN.publish(deployer, record2, art2)

        hero_puts = [
            headers
            for method, path, headers in server.requests
            if method == "PUT" and path.endswith("/releases/r2/assets/hero-12345678.png")
        ]
        self.assertEqual(len(hero_puts), 1)
        self.assertIn("x-oss-copy-source", hero_puts[0])
        self.assertEqual(
            server.objects["/apptemplate-prod/releases/r2/assets/hero-12345678.png"], b"PNGDATA"
        )
        self.assertEqual(
            server.objects["/apptemplate-prod/releases/r2/assets/banner-87654321.png"], b"BANNERDATA"
        )
        self.assertTrue(server.requests[-1][1].endswith("/index.html"))

    def test_same_origin_api_requires_a_cdn_proxy(self):
        with self.assertRaisesRegex(DeployError, "CDN_API_PROXY"):
            make_config(FRONTEND_TARGET="oss")
        config = make_config(FRONTEND_TARGET="oss", CDN_API_PROXY="true")
        self.assertEqual(config["API_UPSTREAM"], "127.0.0.1:9")


if __name__ == "__main__":
    unittest.main()
