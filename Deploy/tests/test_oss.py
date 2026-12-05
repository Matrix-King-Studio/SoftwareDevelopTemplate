import tempfile
import unittest
from pathlib import Path
from unittest import mock

from Deploy.lib.common import DeployError
from Deploy.lib.targets._object_storage import ObjectNotFound
from Deploy.lib.targets.oss import ALGORITHM, PLUGIN, OssClient
from Deploy.tests.helpers import ObjectServer, make_config

TIMESTAMP = "20261204T083015Z"
HOST = "apptemplate-prod.oss-cn-hangzhou.aliyuncs.com"
CREDENTIAL = "Credential=LTAIexampleKeyId/20261204/cn-hangzhou/oss/aliyun_v4_request"
PUT_HEADERS = {
    "Host": HOST,
    "x-oss-date": TIMESTAMP,
    "x-oss-content-sha256": "UNSIGNED-PAYLOAD",
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-cache, max-age=0, must-revalidate",
    "Content-Length": "5",
    "Content-MD5": "XUFAKrxLKna5cZ2REBfFkg==",
}


def client(token=""):
    return OssClient("apptemplate-prod", "cn-hangzhou", "LTAIexampleKeyId", "exampleSecret", token)


class OssSignatureTest(unittest.TestCase):
    """Vectors computed with alibabacloud-oss-v2 1.4.2 (SignerV4) for the same requests."""

    def expected(self, signature):
        return f"{ALGORITHM} {CREDENTIAL},Signature={signature}"

    def test_put(self):
        self.assertEqual(
            client()._authorization("PUT", "index.html", PUT_HEADERS, TIMESTAMP),
            self.expected("cf5ebb783363ba6cfa066469f20a1d05a0299edbf5db3f4892d0ffae3b7be56a"),
        )

    def test_put_with_sts_token(self):
        headers = {**PUT_HEADERS, "x-oss-security-token": "sts-token"}
        self.assertEqual(
            client("sts-token")._authorization("PUT", "index.html", headers, TIMESTAMP),
            self.expected("b0712cec8282e90e4357a4c923a684233217446021f29fb3aa5160bb02be2637"),
        )

    def test_get_with_unicode_key(self):
        headers = {
            "Host": HOST,
            "x-oss-date": TIMESTAMP,
            "x-oss-content-sha256": "UNSIGNED-PAYLOAD",
        }
        self.assertEqual(
            client()._authorization("GET", "releases/r-1/资产 a.js", headers, TIMESTAMP),
            self.expected("9d9d40e356ff3542ffd53a19b40fcececf3c5c3a3d7f4ff3586af89707710907"),
        )


class OssClientTest(unittest.TestCase):
    def test_round_trip_against_loopback_server(self):
        server = ObjectServer()
        self.addCleanup(server.close)
        oss = OssClient("apptemplate-prod", "cn-hangzhou", "id", "secret", endpoint=server.endpoint)
        oss.put("releases/r1/config.json", b"{}", "application/json", "no-store")
        _, path, headers = server.requests[-1]
        self.assertEqual(path, "/releases/r1/config.json")
        self.assertTrue(headers["authorization"].startswith(ALGORITHM + " Credential=id/"))
        self.assertEqual(headers["x-oss-content-sha256"], "UNSIGNED-PAYLOAD")
        self.assertEqual(oss.get("releases/r1/config.json"), b"{}")
        oss.delete("releases/r1/config.json")
        with self.assertRaises(ObjectNotFound):
            oss.get("releases/r1/config.json")

    def test_internal_endpoint(self):
        internal = OssClient("apptemplate-prod", "cn-hangzhou", "id", "secret", internal=True)
        self.assertEqual(internal._host, "apptemplate-prod.oss-cn-hangzhou-internal.aliyuncs.com")

    def test_invalid_names_are_rejected(self):
        with self.assertRaises(DeployError):
            OssClient("Bad_Bucket", "cn-hangzhou", "id", "secret")
        with self.assertRaises(DeployError):
            OssClient("apptemplate-prod", "oss-cn-hangzhou.aliyuncs.com", "id", "secret")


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
        self.assertEqual(paths[-1], ("PUT", "/index.html"))
        caches = {
            path: headers["cache-control"]
            for method, path, headers in server.requests
            if method == "PUT"
        }
        self.assertEqual(caches["/releases/r1/config.json"], "no-store")
        self.assertIn("immutable", caches["/releases/r1/assets/index-AbCdEf12.js"])
        self.assertNotIn("/index.html", server.objects)

    def test_target_validation(self):
        with self.assertRaisesRegex(DeployError, "CDN_API_PROXY"):
            make_config(FRONTEND_TARGET="oss")
        config = make_config(
            FRONTEND_TARGET="oss", API_BASE_URL="https://api.example.com", OSS_INTERNAL="TRUE"
        )
        self.assertEqual(config["OSS_INTERNAL"], "true")
        with self.assertRaisesRegex(DeployError, "OSS_BUCKET"):
            config.preflight("frontend", remote=False)


if __name__ == "__main__":
    unittest.main()
