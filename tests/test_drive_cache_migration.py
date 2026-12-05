# -*- coding: utf-8 -*-
"""旧配置自愈迁移、Drive 两阶段挂载、双层云盘缓存与只读快照的单元测试。

所有用例都用 mock 隔离 `colab` 子进程、SSH 与网络；不下载模型、不创建真实 Colab 实例。
"""
from __future__ import annotations

import io
import json
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from cryo_colab import (bootstrap_runner, colab_cli, config, drive_mount, remote_bootstrap, session_manager,
                        web_console)
from tests._helpers import CryoTestCase, valid_cfg

LEGACY_DEEPSEEK = {
    "gpu": "G4",
    "remote_port": 18080,
    "local_port": 18080,
    "work_dir": "/content/deepseek-colab",
    "always_cmd": "true",
    "init_build_cmd": "bash /content/vm/build.sh",
    "aria2_models": [],
    "start_cmd": "CTX=262144 bash /content/vm/boot.sh",
    "expose_mode": "vps",
}


class ConfigMigrationTests(CryoTestCase):
    def test_migrate_rewrites_known_broken_fields(self):
        apps, notes = config.migrate_apps({"deepseek": dict(LEGACY_DEEPSEEK)})
        fixed = apps["deepseek"]
        self.assertEqual(fixed["init_build_cmd"], "mkdir -p /content/res /mnt/ram")
        self.assertIn("CTX=524288", fixed["start_cmd"])
        self.assertNotIn("CTX=262144", fixed["start_cmd"])
        self.assertEqual(fixed["ready_timeout_sec"], 1200)
        self.assertEqual(len(notes), 3)
        self.assertTrue(all(note.startswith("[deepseek]") for note in notes))

    def test_migrate_keeps_clean_config_and_non_dict_entries(self):
        clean = dict(LEGACY_DEEPSEEK, init_build_cmd="mkdir -p /content/res", start_cmd="bash /content/vm/boot.sh",
                     ready_timeout_sec=1200)
        apps, notes = config.migrate_apps({"app": clean, "broken": "not-a-dict"})
        self.assertEqual(notes, [])
        self.assertEqual(apps["app"], clean)
        self.assertEqual(apps["broken"], "not-a-dict")

    def test_migrate_disables_drive_mount_when_both_cache_layers_are_off(self):
        base = dict(valid_cfg(), start_cmd="bash /content/vm/boot.sh", ready_timeout_sec=1200,
                    mount_drive=True, cache_models_to_drive=False, cache_paths=[])
        apps, notes = config.migrate_apps({"ds": base, "qwen": dict(base, cache_models_to_drive=True)})
        self.assertFalse(apps["ds"]["mount_drive"])
        self.assertTrue(apps["qwen"]["mount_drive"])
        self.assertEqual(len(notes), 1)
        self.assertIn("mount_drive", notes[0])

    def test_migrate_bumps_short_ready_timeout_only_for_boot_sh_apps(self):
        slow = dict(LEGACY_DEEPSEEK, init_build_cmd="true", start_cmd="bash /content/vm/boot.sh", ready_timeout_sec=300)
        apps, notes = config.migrate_apps({"slow": slow, "fast": dict(valid_cfg(ready_timeout_sec=300))})
        self.assertEqual(apps["slow"]["ready_timeout_sec"], 1200)
        self.assertEqual(apps["fast"]["ready_timeout_sec"], 300)
        self.assertEqual(len(notes), 1)
        self.assertIn("1200", notes[0])

    def test_load_apps_persists_migration_to_disk(self):
        self.config_path.write_text(json.dumps({"deepseek": dict(LEGACY_DEEPSEEK)}), encoding="utf-8")
        with redirect_stdout(io.StringIO()) as out:
            apps = config.load_apps()
        self.assertIn("已迁移旧配置", out.getvalue())
        self.assertEqual(json.loads(self.config_path.read_text(encoding="utf-8"))["deepseek"]["init_build_cmd"],
                         "mkdir -p /content/res /mnt/ram")
        self.assertIn("CTX=524288", apps["deepseek"]["start_cmd"])

    def test_config_path_env_override_and_installed_layout(self):
        self.patch_env(CRYO_CONFIG_PATH=str(self.config_path))
        self.assertEqual(config._default_config_path(), self.config_path)
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(config._default_config_path(),
                             Path(__file__).resolve().parents[1] / "apps.json")


class ConfigFieldTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()

    def test_cache_and_readiness_defaults(self):
        cfg = config.normalize_cfg(valid_cfg(mount_drive=None, cache_paths=None, ready_timeout_sec=None))
        self.assertEqual((cfg["mount_drive"], cfg["cache_models_to_drive"], cfg["cache_paths"],
                          cfg["ready_timeout_sec"], cfg["drive_auth_wait_sec"], cfg["note"]),
                         (True, True, [], 300, 180, ""))
        noted = config.normalize_cfg(valid_cfg(note="  推理测试项目  "))
        self.assertEqual(noted["note"], "推理测试项目")

    def test_ready_timeout_is_clamped_and_cache_paths_validated(self):
        self.assertEqual(config.normalize_cfg(valid_cfg(ready_timeout_sec=5))["ready_timeout_sec"], 30)
        self.assertEqual(config.normalize_cfg(valid_cfg(ready_timeout_sec=99999))["ready_timeout_sec"], 3600)
        with self.assertRaises(ValueError):
            config.normalize_cfg(valid_cfg(cache_paths=["/etc/passwd"]))
        with self.assertRaises(ValueError):
            config.normalize_cfg(valid_cfg(work_dir="/content"))

    def test_g4_rate_present_in_unverified_fallback(self):
        self.assertEqual(config.FALLBACK_RATES_UNVERIFIED["G4"], 10.05)


class DriveCacheBootstrapTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()

    def _script(self, **overrides):
        return remote_bootstrap.generate_remote_bootstrap("demo", valid_cfg(**overrides))

    def test_script_has_model_cache_hit_spacelow_and_readiness_gate(self):
        script = self._script(cache_paths=["/content/llama"], ready_timeout_sec=1200)
        for token in ("MODEL_CACHE_HIT_0", '"$MODELCACHE"/model.gguf', "DRIVE_SPACE_LOW",
                      "SERVICE_NOT_READY", "STAGE:cache_save", "content/llama", "seq 1 600",
                      'cp -f /content/demo/model.gguf "$MODELCACHE"/model.gguf.tmp',
                      "--warning=no-file-changed", "stage ready", "touch /content/.boot_done",
                      "/content/.cache_state", "setsid nohup bash /content/cryo_cache_save.sh"):
            self.assertIn(token, script)
        self.assertNotIn("seq 1 60;", script)

    def test_drive_missing_degrades_without_failing(self):
        script = self._script(cache_models_to_drive=False)
        self.assertIn("echo DRIVE_MISSING", script)
        self.assertIn("MODEL_CACHE=0", script)
        self.assertIn("mv -f /content/.dl_stage/0/model.gguf /content/demo/model.gguf", script)

    def test_cloudflared_never_emitted_in_vps_mode(self):
        self.assertNotIn("cloudflared", self._script(expose_mode="vps"))
        self.assertNotIn("cloudflared", self._script(expose_mode="trycloudflare"))


class DriveMountTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()
        self.patch_env(CRYO_RCLONE_REMOTE="off")
        drive_mount.clear_all()
        self.addCleanup(drive_mount.clear_all)

    def _popen(self, rc=None):
        proc = mock.Mock()
        proc.poll.return_value = rc
        proc.stdin = mock.Mock()
        proc.stdout = iter(["Please visit:\n", "https://accounts.google.com/o/oauth2/auth?state=x\n"])
        return proc

    def test_captures_auth_url_and_releases_stdin(self):
        proc = self._popen(rc=0)
        with mock.patch.object(drive_mount.colab_cli, "colab_bin", return_value="/opt/colab"), \
                mock.patch.object(drive_mount.subprocess, "Popen", return_value=proc) as popen:
            mount = drive_mount.begin("demo")
            mount.thread.join(5)
            self.assertEqual(mount.url, "https://accounts.google.com/o/oauth2/auth?state=x")
            self.assertTrue(mount.send_enter())
            proc.stdin.write.assert_called_once_with("\n")
            proc.stdin.flush.assert_called_once()
        kwargs = popen.call_args[1]
        self.assertTrue(kwargs["start_new_session"])
        self.assertIs(kwargs["stdin"], drive_mount.subprocess.PIPE)
        self.assertEqual(popen.call_args[0][0][1:3], ["drivemount", "-s"])

    def test_waiting_past_deadline_stops_child_and_returns_false(self):
        proc = self._popen(rc=None)
        seen = []
        with mock.patch.object(drive_mount.colab_cli, "colab_bin", return_value="/opt/colab"), \
                mock.patch.object(drive_mount.subprocess, "Popen", return_value=proc), \
                mock.patch.object(drive_mount.time, "time", side_effect=[0.0, 0.0, 999.0]):
            ok, detail = drive_mount.ensure_drive_mounted("demo", 5, seen.append, None)
        self.assertFalse(ok)
        self.assertIn("超时", detail)
        self.assertEqual(seen[0], "https://accounts.google.com/o/oauth2/auth?state=x")

    def test_unconsented_app_skips_mount_until_cleared(self):
        drive_mount.UNCONSENTED.discard("demo")
        seen = []
        with mock.patch.object(drive_mount.colab_cli, "colab_bin", return_value="/opt/colab"), \
                mock.patch.object(drive_mount.subprocess, "Popen", return_value=self._popen(rc=1)), \
                mock.patch.object(drive_mount.time, "time", side_effect=[0.0, 0.0, 999.0]), \
                redirect_stdout(io.StringIO()):
            ok, _ = drive_mount.ensure_drive_mounted("demo", 180, seen.append, None)
        self.assertFalse(ok)
        self.assertIn("demo", drive_mount.UNCONSENTED)
        with mock.patch.object(drive_mount, "try_rclone_mount", return_value=False), \
                mock.patch.object(drive_mount, "begin") as begin, redirect_stdout(io.StringIO()):
            ok, detail = drive_mount.ensure_drive_mounted("demo", 180, None, None)
        self.assertFalse(ok)
        self.assertIn("跳过", detail)
        begin.assert_not_called()
        drive_mount.UNCONSENTED.discard("demo")

    def test_mount_phase_degrades_when_cli_fails(self):
        ctx = session_manager.SessionContext("demo")
        calls = []
        with mock.patch.object(drive_mount, "ensure_drive_mounted", return_value=(False, "boom")), \
                redirect_stdout(io.StringIO()) as out:
            ok = drive_mount.mount_phase(ctx, config.normalize_cfg(valid_cfg(mount_drive=True)), "demo",
                                         lambda: calls.append(1))
        self.assertFalse(ok)
        self.assertEqual(calls, [])
        self.assertIn("按无缓存流程继续", out.getvalue())
        self.assertEqual(ctx.drive_auth_url, "")

    def test_mount_phase_verifies_remote_path(self):
        ctx = session_manager.SessionContext("demo")
        with mock.patch.object(drive_mount, "ensure_drive_mounted", return_value=(True, "")), \
                mock.patch.object(drive_mount, "verify_mounted", return_value=True), \
                redirect_stdout(io.StringIO()):
            ok = drive_mount.mount_phase(ctx, config.normalize_cfg(valid_cfg(mount_drive=True)), "demo", lambda: None)
        self.assertTrue(ok)
        self.assertEqual(ctx.last_message, "Google Drive 已挂载")

    def test_rclone_mount_uses_oauth_token_and_quota_project(self):
        self.assertIn("creds.refresh_token", drive_mount._OAUTH_HELPER)
        with mock.patch.object(drive_mount, "_resolve_drive_oauth", return_value=("tok-1", "proj-1")), \
                mock.patch.object(drive_mount.colab_cli, "capture_colab", return_value=(0, "RCLONE_MOUNT_OK")) as cap, \
                mock.patch.object(drive_mount, "begin") as begin:
            self.assertEqual(drive_mount.ensure_drive_mounted("demo", 30), (True, ""))
        begin.assert_not_called()
        code = cap.call_args.kwargs["input_text"]
        self.assertIn("X-Goog-User-Project: proj-1", code)
        self.assertIn("--drive-use-trash=false", code)
        self.assertNotIn("refresh_token", code)


class SnapshotAndGuardTests(CryoTestCase):
    def test_cached_capture_reuses_success_and_invalidate_forces_resample(self):
        with mock.patch.object(colab_cli, "capture_colab", return_value=(0, "Current balance: 1.00")) as capture:
            self.assertEqual(colab_cli.cached_capture(["usage"], ttl=60)[1], "Current balance: 1.00")
            colab_cli.cached_capture(["usage"], ttl=60)
            self.assertEqual(capture.call_count, 1)
            colab_cli.invalidate_snapshots()
            colab_cli.cached_capture(["usage"], ttl=60)
            self.assertEqual(capture.call_count, 2)

    def test_failed_capture_is_not_cached(self):
        with mock.patch.object(colab_cli, "capture_colab", return_value=(124, "")) as capture:
            colab_cli.cached_capture(["sessions"], ttl=60)
            colab_cli.cached_capture(["sessions"], ttl=60)
        self.assertEqual(capture.call_count, 2)

    def test_guard_accepts_whitelisted_hosts_only(self):
        with mock.patch.dict("os.environ", {"CRYO_ALLOWED_HOSTS": "vps.example.com:9000"}):
            web_console._guard(mock.Mock(headers={"host": "vps.example.com:9000",
                                               "x-cryo-token": web_console.CRYO_TOKEN}), True)
        with mock.patch.dict("os.environ", {"CRYO_ALLOW_ANY_HOST": "1"}):
            web_console._guard(mock.Mock(headers={"host": "10.0.0.5:8000",
                                                  "x-cryo-token": web_console.CRYO_TOKEN}), True)
        with mock.patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(web_console.HTTPException):
                web_console._guard(mock.Mock(headers={"host": "10.0.0.5:8000",
                                                      "x-cryo-token": web_console.CRYO_TOKEN}), True)

    def test_drive_continue_endpoint(self):
        request = mock.Mock(headers={"host": "127.0.0.1:9000", "x-cryo-token": web_console.CRYO_TOKEN})
        session_manager.SESSION_REGISTRY.pop("demo", None)
        with mock.patch.object(web_console.drive_mount, "get", return_value=None):
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console.api_drive_continue("demo", request)
        self.assertEqual(caught.exception.status_code, 409)
        ctx = session_manager.get_or_create_context("demo")
        ctx.status = "starting"
        with mock.patch.object(web_console.drive_mount, "get", return_value=None):
            self.assertEqual(web_console.api_drive_continue("demo", request), {"status": "already_mounted"})
        ctx.status = "waiting_drive_auth"
        with mock.patch.object(web_console.drive_mount, "get", return_value=object()):
            self.assertEqual(web_console.api_drive_continue("demo", request), {"status": "continue"})
        self.assertTrue(ctx.drive_go.is_set())


class PageTemplateTests(CryoTestCase):
    def test_page_uses_loopback_portal_and_drive_button(self):
        page = web_console.PAGE
        self.assertIn("127.0.0.1:", page)
        self.assertIn("public_base_url", page)
        self.assertIn("api/drive/", page)
        self.assertNotIn('"/api/', page)
        self.assertIn("已完成授权", page)
        self.assertIn("60000", page)
        self.assertNotIn("innerHTML", page)


class BootstrapLaunchResilienceTests(CryoTestCase):
    """首次 `colab exec` 要顺带启动内核，实测可超 120s；必须给足预算并能安全重试。"""

    def setUp(self):
        super().setUp()
        self.allow_public_https()

    def test_launch_retries_kernel_boot_timeout_and_accepts_already(self):
        self.assertGreaterEqual(bootstrap_runner.KERNEL_BOOT_TIMEOUT_S, 240)
        self.assertIn("/content/.boot_lock", bootstrap_runner.LAUNCH_BASH)
        self.assertIn("BOOT_ALREADY", bootstrap_runner.LAUNCH_BASH)
        budgets, replies = [], [(colab_cli.TIMEOUT_EXIT, "[TIMEOUT]"), (0, "BOOT_ALREADY")]

        def capture(args, **kwargs):
            budgets.append(kwargs.get("timeout"))
            return replies.pop(0)

        with mock.patch.object(bootstrap_runner.colab_cli, "capture_colab", side_effect=capture) as cap, \
                mock.patch.object(bootstrap_runner.colab_cli, "run_stream"), \
                mock.patch.object(bootstrap_runner.time, "sleep"), \
                mock.patch.object(bootstrap_runner.tempfile, "gettempdir", return_value=self.config_dir):
            bootstrap_runner._launch("demo", valid_cfg())
        self.assertEqual(budgets, [bootstrap_runner.KERNEL_BOOT_TIMEOUT_S] * 2)
        self.assertIn("bootstrap.sh", cap.call_args_list[0].kwargs["input_text"])

    def test_launch_gives_up_with_last_exit_code(self):
        with mock.patch.object(bootstrap_runner.colab_cli, "capture_colab", return_value=(127, "[ERROR] no colab")), \
                mock.patch.object(bootstrap_runner.colab_cli, "run_stream"), \
                mock.patch.object(bootstrap_runner.time, "sleep"), \
                mock.patch.object(bootstrap_runner.tempfile, "gettempdir", return_value=self.config_dir):
            with self.assertRaises(RuntimeError) as caught:
                bootstrap_runner._launch("demo", valid_cfg())
        self.assertIn("exit=127", str(caught.exception))

    def test_probe_reports_dead_bootstrap_instead_of_running_forever(self):
        probe = remote_bootstrap.BOOT_PROBE
        for token in ("pgrep", "/content/bootstrap.sh", "rc=missing", "tl=", "/content/res/timeline.txt"):
            self.assertIn(token, probe)
        compile(probe, "<boot_probe>", "exec")

    def test_probe_progress_line_reaches_last_message(self):
        ctx = mock.Mock(stage="", last_message="")
        running = "BOOT_RUNNING stage=wait_service tl=742s 08:29:37 pin:"
        with mock.patch.object(bootstrap_runner, "_launch"), \
                mock.patch.object(bootstrap_runner.colab_cli, "capture_colab", return_value=(0, running)), \
                mock.patch.object(bootstrap_runner.time, "time", side_effect=[0.0, 1.0, 999999.0]):
            with self.assertRaises(RuntimeError) as caught:
                bootstrap_runner.run(ctx, "demo", valid_cfg(ready_timeout_sec=30), lambda *a: None)
        self.assertIn("330s", str(caught.exception))
        self.assertEqual(bootstrap_runner._progress_of(running), "742s 08:29:37 pin:")
        self.assertEqual(bootstrap_runner._progress_of("BOOT_RUNNING stage=build tl=\n"), "")
        self.assertIn("pin:", ctx.last_message)


if __name__ == "__main__":
    unittest.main()
