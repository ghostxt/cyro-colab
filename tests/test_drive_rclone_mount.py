# -*- coding: utf-8 -*-
"""Google Drive 无头 rclone 自动挂载顺序、重试、日志与 refresh_token 续期单测。"""
from __future__ import annotations

import json
import subprocess
import unittest
from unittest import mock

from cryo_colab import drive_mount
from tests._helpers import CryoTestCase


class DriveRcloneAutoMountTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        drive_mount.clear_all()
        drive_mount.UNCONSENTED.clear()
        self.addCleanup(drive_mount.clear_all)
        self.addCleanup(drive_mount.UNCONSENTED.clear)

    def test_unconsented_does_not_block_auto_rclone_mount_and_clears_on_success(self):
        drive_mount.UNCONSENTED.add("minimax")
        logs = []
        with mock.patch.object(drive_mount, "_resolve_rclone_remote", return_value=None), \
                mock.patch.object(drive_mount, "_resolve_drive_oauth", return_value=("tok-short", "proj-1")), \
                mock.patch.object(drive_mount.colab_cli, "capture_colab", return_value=(0, "RCLONE_MOUNT_OK")) as cap, \
                mock.patch.object(drive_mount, "begin") as begin:
            ok, detail = drive_mount.ensure_drive_mounted("minimax", 30, log_fn=logs.append)
        self.assertTrue(ok)
        self.assertEqual(detail, "")
        self.assertNotIn("minimax", drive_mount.UNCONSENTED)
        begin.assert_not_called()
        cap.assert_called_once()
        self.assertTrue(any("无头挂载成功" in line for line in logs))

    def test_unconsented_still_skips_interactive_fallback_after_auto_mount_fails(self):
        drive_mount.UNCONSENTED.add("minimax")
        logs = []
        with mock.patch.object(drive_mount, "_resolve_rclone_remote", return_value=None), \
                mock.patch.object(drive_mount, "_resolve_drive_oauth", return_value=("tok-short", "")), \
                mock.patch.object(drive_mount.colab_cli, "capture_colab", return_value=(124, "[TIMEOUT] apt-get")) as cap, \
                mock.patch.object(drive_mount.time, "sleep"), \
                mock.patch.object(drive_mount, "begin") as begin:
            ok, detail = drive_mount.ensure_drive_mounted("minimax", 180, log_fn=logs.append)
        self.assertFalse(ok)
        self.assertIn("跳过", detail)
        self.assertEqual(cap.call_count, drive_mount.RCLONE_MOUNT_RETRIES)
        begin.assert_not_called()
        self.assertTrue(any("TIMEOUT" in line for line in logs))

    def test_rclone_mount_retries_transient_timeout_and_succeeds(self):
        logs = []
        replies = [(124, "[TIMEOUT] apt-get update stalled"), (0, "RCLONE_MOUNT_OK")]
        with mock.patch.object(drive_mount, "_resolve_rclone_remote", return_value=None), \
                mock.patch.object(drive_mount, "_resolve_drive_oauth", return_value=("tok-1", "proj-1")), \
                mock.patch.object(drive_mount.colab_cli, "capture_colab", side_effect=replies) as cap, \
                mock.patch.object(drive_mount.time, "sleep") as slp:
            ok = drive_mount.try_rclone_mount("minimax", log_fn=logs.append)
        self.assertTrue(ok)
        self.assertEqual(cap.call_count, 2)
        slp.assert_called_once()
        self.assertTrue(any("第 1/2 次" in line and "rc=124" in line for line in logs))
        self.assertTrue(any("无头挂载成功" in line for line in logs))

    def test_host_rclone_remote_passes_refreshable_token_via_env_without_logging_secrets(self):
        token_blob = json.dumps({
            "access_token": "ya29.ACCESS_SECRET_VAL",
            "token_type": "Bearer",
            "refresh_token": "1//REFRESH_SECRET_VAL",
            "expiry": "2026-11-28T01:00:00Z",
        })
        dump = json.dumps({
            "other": {"type": "s3"},
            "gdrive": {
                "type": "drive",
                "scope": "drive.file",
                "client_id": "cid-123",
                "client_secret": "csec-SUPERSECRET",
                "token": token_blob,
                "root_folder_id": "folder-9",
            },
        })
        fake_proc = subprocess.CompletedProcess(["rclone", "config", "dump"], 0, stdout=dump, stderr="")
        logs = []
        with mock.patch.dict("os.environ", {"CRYO_RCLONE_REMOTE": "gdrive"}), \
                mock.patch.object(drive_mount.shutil, "which", return_value="/usr/bin/rclone"), \
                mock.patch.object(drive_mount.subprocess, "run", return_value=fake_proc), \
                mock.patch.object(drive_mount, "_resolve_drive_oauth") as oauth_fallback, \
                mock.patch.object(drive_mount.colab_cli, "capture_colab", return_value=(0, "RCLONE_MOUNT_OK")) as cap:
            ok, _ = drive_mount.ensure_drive_mounted("minimax", 30, log_fn=logs.append)
        self.assertTrue(ok)
        oauth_fallback.assert_not_called()
        code = cap.call_args.kwargs["input_text"]
        self.assertIn("'--config', '/dev/null'", code)
        self.assertIn("RCLONE_CONFIG_CRYO_TOKEN", code)
        self.assertIn("1//REFRESH_SECRET_VAL", code)
        self.assertIn("RCLONE_CONFIG_CRYO_CLIENT_ID", code)
        self.assertIn("RCLONE_CONFIG_CRYO_CLIENT_SECRET", code)
        self.assertIn("RCLONE_CONFIG_CRYO_ROOT_FOLDER_ID", code)
        self.assertNotIn("2099-01-01", code)
        # 凭据绝对不能泄露进日志
        joined_logs = "\n".join(logs)
        self.assertNotIn("REFRESH_SECRET_VAL", joined_logs)
        self.assertNotIn("ACCESS_SECRET_VAL", joined_logs)
        self.assertNotIn("csec-SUPERSECRET", joined_logs)
        self.assertIn("gdrive", joined_logs)

    def test_host_rclone_auto_detects_single_drive_remote_and_respects_off(self):
        token_blob = json.dumps({"access_token": "a", "refresh_token": "r", "expiry": "2026-11-28T01:00:00Z"})
        dump = json.dumps({"my_custom_drive": {"type": "drive", "token": token_blob}})
        fake_proc = subprocess.CompletedProcess(["rclone", "config", "dump"], 0, stdout=dump, stderr="")
        with mock.patch.dict("os.environ", {}, clear=False), \
                mock.patch.object(drive_mount.shutil, "which", return_value="/usr/bin/rclone"), \
                mock.patch.object(drive_mount.subprocess, "run", return_value=fake_proc):
            os_env_pop = drive_mount.os.environ.pop("CRYO_RCLONE_REMOTE", None)
            try:
                found = drive_mount._resolve_rclone_remote()
            finally:
                if os_env_pop is not None:
                    drive_mount.os.environ["CRYO_RCLONE_REMOTE"] = os_env_pop
        self.assertIsNotNone(found)
        self.assertEqual(found["remote_name"], "my_custom_drive")

        with mock.patch.dict("os.environ", {"CRYO_RCLONE_REMOTE": "off"}):
            self.assertIsNone(drive_mount._resolve_rclone_remote())

    def test_rclone_mount_includes_log_file_and_timeout_guards(self):
        code_oauth = drive_mount._rclone_mount_code("tok-short", "proj-1")
        code_remote = drive_mount._rclone_mount_code_from_remote({"token": '{"access_token":"a","refresh_token":"r"}'})
        for code in (code_oauth, code_remote):
            for flag in ("'--log-file', '/tmp/rclone.log'", "'--log-level', 'NOTICE'",
                         "'--contimeout', '30s'", "'--timeout', '60s'",
                         "'--low-level-retries', '3'", "'--retries', '3'"):
                self.assertIn(flag, code)

    def test_rclone_mount_avoids_apt_fuse3_removal_and_uses_tmp_mount_symlink(self):
        code = drive_mount._rclone_mount_code_from_remote({"token": '{"access_token":"a","refresh_token":"r"}'})
        compile(code, "<rclone_mount>", "exec")
        self.assertNotIn("fuse3", code)
        self.assertNotIn("apt-get install -y -qq rclone", code)
        for token in (
            "shutil.which('fusermount')",
            "https://downloads.rclone.org/rclone-current-linux-amd64.zip",
            "https://github.com/rclone/rclone/releases/latest/download/rclone-current-linux-amd64.zip",
            "/usr/local/bin/rclone",
            "/tmp/cryo-gdrive",
            "os.symlink(real_mp, mp)",
        ):
            self.assertIn(token, code, token)


if __name__ == "__main__":
    unittest.main()
