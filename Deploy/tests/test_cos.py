import unittest
from unittest import mock

from Deploy.lib.common import DeployError
from Deploy.lib.targets._object_storage import ObjectNotFound
from Deploy.lib.targets.cos import CosClient
from Deploy.tests.helpers import ObjectServer, make_config

SECRET_ID = "AKIDexample"
HEADERS = {
    "Host": "apptemplate-1250000000.cos.ap-shanghai.myqcloud.com",
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-cache, max-age=0, must-revalidate",
    "Content-Length": "5",
    "Content-MD5": "XUFAKrxLKna5cZ2REBfFkg==",
}


class CosSignatureTest(unittest.TestCase):
    def test_matches_official_sdk_vector(self):
        # Vector computed with cos-python-sdk-v5 1.9.46 (CosS3Auth, expire=600) at the same time.
        client = CosClient("apptemplate-1250000000", "ap-shanghai", SECRET_ID, "secretExample")
        with mock.patch("Deploy.lib.targets.cos.time.time", return_value=1764837015):
            authorization = client._authorization("PUT", "/index.html", HEADERS)
        self.assertEqual(
            authorization,
            f"q-sign-algorithm=sha1&q-ak={SECRET_ID}&q-sign-time=1764836955;1764837615"
            "&q-key-time=1764836955;1764837615"
            "&q-header-list=cache-control;content-length;content-md5;content-type;host"
            "&q-url-param-list=&q-signature=f2b2d11ca2f26699672c4b5f4758d96734cabe39",
        )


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
        method, path, headers = self.server.requests[-1]
        self.assertEqual(path, "/releases/r1/%E8%B5%84%E4%BA%A7.js")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-cos-security-token"], "temporary-token")
        self.assertIn("content-md5", headers)
        self.assertEqual(self.client.get("releases/r1/资产.js"), b"data")
        self.client.delete("releases/r1/资产.js")
        with self.assertRaises(ObjectNotFound):
            self.client.get("releases/r1/资产.js")
        self.client.delete("missing")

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
