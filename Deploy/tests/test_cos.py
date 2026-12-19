import importlib.util
import unittest
from unittest import mock

from Deploy.lib.common import DeployError
from Deploy.lib.release import tree_checksum
from Deploy.lib.remote import RemoteDeployer
from Deploy.lib.targets._object_storage import ObjectNotFound
from Deploy.lib.targets.cos import CosClient
from Deploy.tests.helpers import FakeRunner, ObjectServer, TemporaryDirectoryMixin, make_config

HAS_COS_SDK = importlib.util.find_spec("qcloud_cos") is not None
SECRET_ID = "AKIDexample"


@unittest.skipUnless(HAS_COS_SDK, "cos-python-sdk-v5 not installed")
class CosClientTest(unittest.TestCase):
    def setUp(self):
        self.server = ObjectServer()
        self.addCleanup(self.server.close)
        self.client = CosClient(
            "apptemplate-1250000000",
            "ap-shanghai",
            SECRET_ID,
            "secretExample",
            "temporary-token",
            endpoint=self.server.endpoint,
        )

    def test_put_get_delete_round_trip(self):
        self.client.put("releases/r1/资产.js", b"data", "text/javascript", "no-store")
        _, path, headers = self.server.requests[-1]
        self.assertEqual(path, "/releases/r1/%E8%B5%84%E4%BA%A7.js")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-cos-security-token"], "temporary-token")
        self.assertIn("content-md5", headers)
        self.assertTrue(headers["authorization"].startswith("q-sign-algorithm=sha1&"))
        self.assertEqual(self.client.get("releases/r1/资产.js"), b"data")
        self.client.delete("releases/r1/资产.js")
        with self.assertRaises(ObjectNotFound):
            self.client.get("releases/r1/资产.js")
        self.client.delete("missing")

    def test_server_side_copy_and_retry_configuration(self):
        self.assertEqual(self.client._max_retries, 5)
        self.client.put("releases/r1/hero-12345678.png", b"PNGDATA", "image/png", "public, max-age=31536000, immutable")
        self.client.copy(
            "releases/r2/hero-12345678.png",
            "releases/r1/hero-12345678.png",
            "image/png",
            "public, max-age=31536000, immutable",
        )
        _, path, headers = self.server.requests[-1]
        self.assertEqual(path, "/releases/r2/hero-12345678.png")
        self.assertIn("x-cos-copy-source", headers)
        self.assertEqual(self.client.get("releases/r2/hero-12345678.png"), b"PNGDATA")


class CosValidationTest(unittest.TestCase):
    def test_configuration_cannot_point_at_other_hosts(self):
        with self.assertRaises(DeployError):
            CosClient("b-1", "ap-shanghai", "id", "key", endpoint="http://example.com:80")


class CosTargetTest(TemporaryDirectoryMixin, unittest.TestCase):
    def test_same_origin_api_requires_a_cdn_proxy(self):
        with self.assertRaisesRegex(DeployError, "CDN_API_PROXY"):
            make_config(FRONTEND_TARGET="cos")
        config = make_config(FRONTEND_TARGET="cos", CDN_API_PROXY="true")
        self.assertEqual(config["API_UPSTREAM"], "127.0.0.1:9")

    def test_preflight_requires_bucket_and_credentials(self):
        config = make_config(FRONTEND_TARGET="cos", API_BASE_URL="https://api.example.com")
        with self.assertRaisesRegex(DeployError, "COS_BUCKET"):
            config.preflight("frontend", remote=False)
        self.assertNotIn("COS_SECRET_KEY", config.public())

    def test_first_cos_release_keeps_entry_after_a_cdn_failure(self):
        bundle = self.tmp / "bundle"
        (bundle / "Deploy").mkdir(parents=True)
        (bundle / "frontend").mkdir()
        (bundle / "frontend/index.html").write_text("<html><head></head></html>")
        metadata = {
            "releaseId": "fixture-release",
            "appVersion": "v1",
            "frontendArtifactSha256": tree_checksum(bundle / "frontend"),
        }
        for existing in (False, True):
            with self.subTest(existing=existing):
                config = make_config(
                    FRONTEND_TARGET="cos",
                    DEPLOY_ROOT=str(self.tmp / f"cos-{existing}"),
                    API_BASE_URL="https://api.example.com",
                    COS_BUCKET="apptemplate-1250000000",
                    COS_REGION="ap-shanghai",
                    COS_SECRET_ID=SECRET_ID,
                    COS_SECRET_KEY="secretExample",
                )
                client = mock.Mock()
                if existing:
                    client.get.return_value = b"previous entry"
                else:
                    client.get.side_effect = ObjectNotFound("no previous entry")
                deployer = RemoteDeployer(config, bundle, runner=FakeRunner())
                deployer.fetch = mock.Mock(side_effect=DeployError("CDN returned HTTP 403"))
                deployer.retry = lambda probe, timeout: probe()

                with (
                    mock.patch.object(config.target, "client", return_value=client),
                    self.assertRaisesRegex(DeployError, "CDN returned HTTP 403"),
                ):
                    deployer.execute("update", "frontend", metadata=metadata)

                entry = client.put.call_args.args
                self.assertEqual(entry[0], "index.html")
                if existing:
                    self.assertEqual(entry[1], b"previous entry")
                else:
                    self.assertIn(b'content="fixture-release"', entry[1])
                client.delete.assert_not_called()
                self.assertIsNone(deployer.store.current())


if __name__ == "__main__":
    unittest.main()
