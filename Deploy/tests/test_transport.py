import json
import shlex
import tarfile
import unittest
from types import SimpleNamespace
from unittest import mock

from Deploy.lib import transport
from Deploy.lib.common import DeployError
from Deploy.tests.helpers import TemporaryDirectoryMixin, make_config


class TransferTest(TemporaryDirectoryMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.config = make_config()
        self.bundle = self.tmp / "bundle"
        self.remote_dir = "/tmp/apptemplate-deploy.Abc123"
        self.packet = {"metadata": {"appVersion": "test-version"}}
        for relative, content in (
            ("Deploy/scripts/remote.py", b"print('released')"),
            ("frontend/index.html", b"<html></html>"),
        ):
            path = self.bundle / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def test_uploads_one_archive_and_extracts_before_starting_controller(self):
        with (
            mock.patch.object(transport, "require_tools"),
            mock.patch.object(transport, "run") as scp,
            mock.patch.object(
                transport,
                "ssh",
                side_effect=[
                    SimpleNamespace(stdout=self.remote_dir),
                    SimpleNamespace(stdout=""),
                    None,
                ],
            ) as ssh,
        ):
            transport.transfer(
                self.config, "update", ["--component", "frontend"], self.packet, self.bundle
            )

        archive = self.tmp / "bundle.tar.gz"
        scp.assert_called_once_with(
            [
                "scp",
                *transport.ssh_options(self.config, scp=True),
                str(archive),
                f"{self.config['REMOTE_USER']}@{self.config['REMOTE_HOST']}:{self.remote_dir}/",
            ]
        )
        with tarfile.open(archive, "r:gz") as stream:
            self.assertEqual(
                {member.name for member in stream if member.isfile()},
                {"bundle/Deploy/scripts/remote.py", "bundle/frontend/index.html"},
            )
            with stream.extractfile("bundle/frontend/index.html") as entry:
                self.assertEqual(entry.read(), b"<html></html>")

        run_remote = ssh.call_args_list[1]
        extract, start = run_remote.args[1].split(" && ")
        self.assertEqual(
            shlex.split(extract)[:3],
            ["tar", "-xzf", f"{self.remote_dir}/bundle.tar.gz"],
        )
        self.assertEqual(
            shlex.split(start),
            [
                "python3",
                f"{self.remote_dir}/bundle/Deploy/scripts/remote.py",
                "update",
                "test",
                "--component",
                "frontend",
            ],
        )
        self.assertEqual(json.loads(run_remote.kwargs["input_text"]), self.packet)
        ssh.assert_called_with(self.config, f"rm -rf -- {self.remote_dir}", check=False)

    def test_upload_failure_cleans_staging_without_starting_controller(self):
        with (
            mock.patch.object(transport, "require_tools"),
            mock.patch.object(transport, "run", side_effect=DeployError("upload failed")),
            mock.patch.object(
                transport, "ssh", side_effect=[SimpleNamespace(stdout=self.remote_dir), None]
            ) as ssh,
            self.assertRaisesRegex(DeployError, "upload failed"),
        ):
            transport.transfer(self.config, "check", [], self.packet, self.bundle)

        self.assertEqual(ssh.call_count, 2)
        ssh.assert_called_with(self.config, f"rm -rf -- {self.remote_dir}", check=False)
