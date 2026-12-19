import json
import posixpath
import shlex
import subprocess
import unittest
from contextlib import nullcontext
from unittest import mock

from Deploy.lib import cli, transport
from Deploy.lib.common import DeployError
from Deploy.tests.helpers import TemporaryDirectoryMixin, make_config


class TransferTest(TemporaryDirectoryMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.config = make_config()
        self.bundle = self.tmp / "bundle"
        self.remote_tmp_root = posixpath.dirname(self.config["DEPLOY_ROOT"])
        self.remote_dir = f"{self.remote_tmp_root}/.apptemplate-deploy.Abc123"
        self.control_path = str(self.tmp / "control")
        self.packet = {"metadata": {"appVersion": "test-version"}}
        for relative, content in (
            ("Deploy/scripts/remote.py", b"print('released')"),
            ("frontend/index.html", b"<html></html>"),
        ):
            path = self.bundle / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def test_controller_bundle_excludes_local_development_services(self):
        transport.copy_controller(self.tmp)
        self.assertTrue((self.tmp / "Deploy/compose.yml").is_file())
        self.assertFalse((self.tmp / "Deploy/dev").exists())

    def test_uploads_incrementally_via_rsync_and_updates_component_cache(self):
        def runner(args, **kwargs):
            stdout = self.remote_dir + "\n" if args[0] == "ssh" and "mktemp" in args[-1] else ""
            return subprocess.CompletedProcess(args, 0, stdout, "")

        with (
            mock.patch.object(transport, "require_tools") as require,
            mock.patch.object(transport, "run", side_effect=runner) as run,
        ):
            transport.transfer(
                self.config,
                "update",
                ["--component", "frontend"],
                self.packet,
                self.bundle,
                control_path=self.control_path,
            )

        require.assert_called_once_with("ssh", "rsync")
        expected_cache = f"{self.config['DEPLOY_ROOT']}/.upload-cache/frontend"
        uploads = [item.args[0] for item in run.call_args_list if item.args[0][0] == "rsync"]
        self.assertEqual(len(uploads), 1)
        upload = uploads[0]
        self.assertIn("--checksum", upload)
        self.assertIn("--compress", upload)
        self.assertIn("--timeout=120", upload)
        self.assertNotIn("--times", upload)
        self.assertIn(f"--link-dest={expected_cache}", upload)
        self.assertIn(f"ControlPath={self.control_path}", upload[upload.index("--rsh") + 1])
        self.assertEqual(
            upload[-2:],
            [
                f"{self.bundle}/",
                f"{self.config['REMOTE_USER']}@{self.config['REMOTE_HOST']}:{self.remote_dir}/bundle/",
            ],
        )

        remote_exec = [
            item
            for item in run.call_args_list
            if item.args[0][0] == "ssh" and "remote.py" in item.args[0][-1]
        ][0]
        self.assertEqual(
            shlex.split(remote_exec.args[0][-1]),
            [
                "python3",
                f"{self.remote_dir}/bundle/Deploy/scripts/remote.py",
                "update",
                "test",
                "--component",
                "frontend",
            ],
        )
        self.assertEqual(json.loads(remote_exec.kwargs["input_text"]), self.packet)
        cleanup_cmd = run.call_args_list[-1].args[0][-1]
        self.assertIn(expected_cache, cleanup_cmd)
        self.assertIn(f"rm -rf -- {self.remote_dir}", cleanup_cmd)

    def test_non_new_release_actions_use_controller_cache_to_preserve_site_cache(self):
        for action, arguments, expected_key in (
            ("update", ["--component", "frontend"], "frontend"),
            ("update", ["--component", "backend"], "backend"),
            ("update", ["--component", "frontend", "--version", "r1"], "controller"),
            ("rollback", ["--component", "frontend"], "controller"),
            ("check", ["--component", "frontend"], "controller"),
            ("sync-env", ["--component", "backend"], "controller"),
        ):
            with self.subTest(action=action, arguments=arguments):
                self.assertEqual(transport.upload_cache_key(action, arguments), expected_key)

    def test_upload_failure_cleans_staging_without_starting_controller_or_touching_cache(self):
        def runner(args, **kwargs):
            if args[0] == "rsync":
                raise DeployError("upload failed")
            stdout = self.remote_dir + "\n" if args[0] == "ssh" and "mktemp" in args[-1] else ""
            return subprocess.CompletedProcess(args, 0, stdout, "")

        with (
            mock.patch.object(transport, "require_tools"),
            mock.patch.object(transport, "run", side_effect=runner) as run,
            self.assertRaisesRegex(DeployError, "upload failed"),
        ):
            transport.transfer(
                self.config,
                "check",
                [],
                self.packet,
                self.bundle,
                control_path=self.control_path,
            )

        self.assertFalse(
            any("remote.py" in item.args[0][-1] for item in run.call_args_list if item.args[0][0] == "ssh")
        )
        cleanup_cmd = run.call_args_list[-1].args[0][-1]
        self.assertEqual(cleanup_cmd, f"rm -rf -- {self.remote_dir}")
        self.assertNotIn(".upload-cache", cleanup_cmd)

    def test_ssh_master_retries_transient_close_and_skips_auth_failures(self):
        transient = subprocess.CompletedProcess([], 255, "", "Connection closed by 203.0.113.10")
        ok = subprocess.CompletedProcess([], 0, "", "")
        with (
            mock.patch.object(transport, "run", side_effect=[transient, ok]) as run,
            mock.patch.object(transport.time, "sleep") as sleep,
        ):
            transport.establish_ssh_master(["ssh", "203.0.113.10"])
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(1)

        denied = subprocess.CompletedProcess([], 255, "", "Permission denied (publickey).")
        with (
            mock.patch.object(transport, "run", return_value=denied) as run,
            mock.patch.object(transport.time, "sleep") as sleep,
            self.assertRaises(DeployError),
        ):
            transport.establish_ssh_master(["ssh", "203.0.113.10"])
        run.assert_called_once()
        sleep.assert_not_called()

    def test_prebuilt_backend_image_skips_local_docker_login(self):
        digest = "sha256:" + "a" * 64
        image = f"registry.cn-hangzhou.aliyuncs.com/demo/app@{digest}"
        config = make_config(
            APP_VERSION="abc1234",
            BACKEND_IMAGE=image,
            REGISTRY_USERNAME="user",
            REGISTRY_PASSWORD="secret",
        )
        dest = self.tmp / "dest"
        dest.mkdir()
        with (
            mock.patch.object(cli, "require_tools") as require,
            mock.patch.object(cli, "run") as run,
        ):
            metadata = cli.local_build(config, "backend", dest)
        require.assert_not_called()
        run.assert_not_called()
        self.assertEqual(metadata["backendImage"], image)

    def test_missing_server_backend_env_stops_before_build_and_transfer(self):
        result = subprocess.CompletedProcess([], 1, "", "")
        with (
            mock.patch.object(cli, "ssh_connection", return_value=nullcontext(self.control_path)),
            mock.patch.object(cli, "ssh", return_value=result) as ssh,
            mock.patch.object(cli, "local_build") as build,
            mock.patch.object(cli, "transfer") as transfer,
            self.assertRaisesRegex(DeployError, "backend.env is missing or unreadable"),
        ):
            cli.remote_action(self.config, "update", "backend")

        path = self.config["BACKEND_ENV_FILE"]
        self.assertEqual(ssh.call_args.args, (self.config, f"test -f {path} && test -r {path}"))
        self.assertEqual(ssh.call_args.kwargs["control_path"], self.control_path)
        build.assert_not_called()
        transfer.assert_not_called()

    def test_supplied_backend_env_can_initialize_a_server_without_the_file(self):
        backend_env = "SECRET_KEY=fixture\n"
        with (
            mock.patch.object(cli, "ssh_connection", return_value=nullcontext(self.control_path)),
            mock.patch.object(cli, "check_remote_backend_env") as check_remote,
            mock.patch.object(cli, "local_build", return_value=self.packet["metadata"]),
            mock.patch.object(cli, "transfer") as transfer,
        ):
            cli.remote_action(self.config, "update", "backend", backend_env=backend_env)

        check_remote.assert_not_called()
        self.assertEqual(transfer.call_args.args[3]["backendEnv"], backend_env)
