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

    def test_same_origin_api_requires_a_cdn_proxy(self):
        with self.assertRaisesRegex(DeployError, "CDN_API_PROXY"):
            make_config(FRONTEND_TARGET="oss")
        config = make_config(FRONTEND_TARGET="oss", CDN_API_PROXY="true")
        self.assertEqual(config["API_UPSTREAM"], "127.0.0.1:9")


if __name__ == "__main__":
    unittest.main()
