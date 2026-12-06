import importlib.util
import unittest

from Deploy.lib.common import DeployError
from Deploy.lib.targets._object_storage import ObjectNotFound
from Deploy.lib.targets.cos import CosClient
from Deploy.tests.helpers import ObjectServer, make_config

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


class CosValidationTest(unittest.TestCase):
    def test_configuration_cannot_point_at_other_hosts(self):
        with self.assertRaises(DeployError):
            CosClient("b-1", "ap-shanghai", "id", "key", endpoint="http://example.com:80")


class CosTargetTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
