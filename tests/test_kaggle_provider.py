# -*- coding: utf-8 -*-
"""Kaggle 免费层 provider 配置、CLI 适配、反向租约桥接与周配额账本单元测试。"""
from __future__ import annotations

import datetime
import json
import pathlib
import re
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import config, kaggle_bridge, kaggle_cli, notebook_parser, remote_bootstrap, session_manager, user_store, web_console
from tests._helpers import CryoTestCase, valid_cfg

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _req() -> SimpleNamespace:
    return SimpleNamespace(headers={"host": "127.0.0.1:9000", "x-cryo-token": web_console.CRYO_TOKEN})


class KaggleConfigAndPresetsTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()

    def test_provider_and_gpu_normalization(self):
        self.assertEqual(config.normalize_provider(""), "colab")
        self.assertEqual(config.normalize_provider(" KAGGLE "), "kaggle")
        with self.assertRaises(ValueError):
            config.normalize_provider("aws")
        for raw, expected in (("t4x2", "T4x2"), ("2xT4", "T4x2"), ("T4×2", "T4x2"), ("", "T4x2"), ("cpu", "CPU")):
            self.assertEqual(config.normalize_gpu(raw, provider="kaggle"), expected)
        for bad in ("P100", "L4", "G4", "A100"):
            with self.assertRaises(ValueError, msg=bad):
                config.normalize_gpu(bad, provider="kaggle")

    def test_normalize_cfg_kaggle_defaults_and_validation(self):
        cfg = config.normalize_cfg({
            "provider": "kaggle",
            "remote_port": 18082,
            "work_dir": "/content/llm",
            "start_cmd": "exec llama-server --port 18082",
            "kaggle_datasets": ["owner/my-weights"],
            "kaggle_models": ["google/gemma/gguf/2b"],
        })
        self.assertEqual((cfg["provider"], cfg["gpu"], cfg["max_cu_cap"], cfg["max_run_hours"]),
                         ("kaggle", "T4x2", 0.0, 4.0))
        self.assertEqual((cfg["mount_drive"], cfg["cache_models_to_drive"]), (False, False))
        self.assertEqual(cfg["kaggle_datasets"], ["owner/my-weights"])
        self.assertEqual(cfg["kaggle_models"], ["google/gemma/gguf/2b"])

        for bad in ({"max_run_hours": 0.1}, {"max_run_hours": 12.0}, {"max_cu_cap": -1},
                    {"kaggle_kernel_slug": "Bad_Slug"}, {"kaggle_datasets": ["invalid-no-slash"]},
                    {"kaggle_models": ["only/two"]}):
            with self.assertRaises(ValueError, msg=str(bad)):
                config.normalize_cfg({
                    "provider": "kaggle", "remote_port": 18082, "work_dir": "/content/llm",
                    "start_cmd": "exec app", **bad,
                })

    def test_bootstrap_stamp_isolates_kaggle_without_breaking_colab(self):
        colab_cfg = valid_cfg(aria2_models=[], init_build_cmd="echo build")
        kaggle_cfg = dict(colab_cfg, provider="kaggle", gpu="T4x2", max_cu_cap=0.0, max_run_hours=4.0)
        s_colab = remote_bootstrap.generate_remote_bootstrap("demo", colab_cfg)
        s_kaggle = remote_bootstrap.generate_remote_bootstrap("demo", kaggle_cfg)
        st_c = re.search(r"^STAMP=([0-9a-f]{16})$", s_colab, re.M).group(1)
        st_k = re.search(r"^STAMP=([0-9a-f]{16})$", s_kaggle, re.M).group(1)
        self.assertNotEqual(st_c, st_k)

    def test_kaggle_asset_presets_normalize_and_pass_bash_check(self):
        for rel, port, hours in (
            ("assets/qwen2.5-32b-kaggle.json", 18082, 4.0),
            ("assets/qwen2.5-7b-kaggle.json", 18083, 6.0),
        ):
            path = REPO_ROOT / rel
            self.assertTrue(path.is_file(), rel)
            raw = notebook_parser.fetch_notebook(str(path), path.stem)
            cfg = config.normalize_cfg(raw)
            self.assertEqual((cfg["provider"], cfg["gpu"], cfg["remote_port"], cfg["max_cu_cap"], cfg["max_run_hours"]),
                             ("kaggle", "T4x2", port, 0.0, hours))
            self.assertIn("--tensor-split 1,1", cfg["start_cmd"])
            with mock.patch.object(remote_bootstrap, "resolve_llamacpp_urls",
                                   return_value=("https://example.com/b.tgz", "https://example.com/c.tgz")):
                script = remote_bootstrap.generate_remote_bootstrap(path.stem, cfg)
            proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)


class KaggleCliAndLedgerTests(CryoTestCase):
    def test_kernel_metadata_and_entry_script_compilation(self):
        self.allow_public_https()
        cfg = config.normalize_cfg({
            "provider": "kaggle", "gpu": "T4x2", "remote_port": 18082,
            "work_dir": "/content/llm", "start_cmd": "exec app",
            "kaggle_datasets": ["alice/ds1"], "kaggle_models": ["org/m/gguf/v1"],
        })
        meta = kaggle_cli.build_kernel_metadata("alice", "cryo-qwen-32b", cfg)
        self.assertEqual(meta["id"], "alice/cryo-qwen-32b")
        self.assertTrue(meta["is_private"])
        self.assertTrue(meta["enable_gpu"])
        self.assertTrue(meta["enable_internet"])
        self.assertEqual(meta["machine_shape"], "NvidiaTeslaT4")
        self.assertEqual(meta["dataset_sources"], ["alice/ds1"])
        self.assertEqual(meta["model_sources"], ["org/m/gguf/v1"])

        entry = kaggle_cli.render_entry_script(
            "https://cryo.example.com", "wss://cryo.example.com", "qwen32",
            "tok-secret-123", "ssh-ed25519 AAAA test", max_run_sec=14400, orphan_timeout_sec=300,
        )
        compile(entry, "<cryo_kaggle_entry>", "exec")
        for token in ("/tmp/cryo-content", "/content", "127.0.0.1", "2222", "/tmp/.cryo_stop", "300", "StrictModes no"):
            self.assertIn(token, entry, token)

    def test_weekly_quota_window_and_sqlite_isolation_from_cu(self):
        # 2026-12-20 12:00 UTC is Sunday; most recent Saturday 00:00 UTC is 2026-12-19 00:00 UTC
        now = datetime.datetime(2026, 12, 20, 12, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        win = kaggle_cli.weekly_window_start(now)
        expected = datetime.datetime(2026, 12, 19, 0, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(win, expected)

        user_store.create_user("alice", "password123", role="user", cu_limit=5.0)
        sid = kaggle_cli.begin_kaggle_session("qwen-k", "alice", "T4x2", "alice/cryo-qwen-k", now=now - 3600)
        kaggle_cli.record_kaggle_hours(sid, 1.5, now=now)
        kaggle_cli.end_kaggle_session(sid, "stopped", now=now)

        usage = kaggle_cli.get_weekly_usage(now=now)
        self.assertAlmostEqual(usage["used_hours"], 1.5, places=3)
        self.assertAlmostEqual(usage["remaining_hours"], 28.5, places=3)
        # Colab CU ledger must remain untouched (0.0 CU)
        alice = [u for u in user_store.list_users() if u["username"] == "alice"][0]
        self.assertEqual(alice["cu_used"], 0.0)


class KaggleBridgeAndConsoleTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        session_manager.SESSION_REGISTRY.clear()
        kaggle_bridge.LEASES.clear()
        self.addCleanup(kaggle_bridge.LEASES.clear)
        self.addCleanup(session_manager.SESSION_REGISTRY.clear)

    def test_lease_verification_403_and_410_on_revoke(self):
        lease = kaggle_bridge.issue_lease("kdemo", "alice/cryo-kdemo")
        self.assertIs(kaggle_bridge.verify_lease_token("kdemo", "Bearer " + lease.token), lease)
        with self.assertRaises(web_console.HTTPException) as bad:
            kaggle_bridge.verify_lease_token("kdemo", "Bearer wrong")
        self.assertEqual(bad.exception.status_code, 403)
        kaggle_bridge.revoke_lease("kdemo")
        with self.assertRaises(web_console.HTTPException) as gone:
            kaggle_bridge.verify_lease_token("kdemo", "Bearer " + lease.token)
        self.assertEqual(gone.exception.status_code, 410)

    def test_api_status_adds_kaggle_summary_without_breaking_colab_contract(self):
        apps = {
            "demo": valid_cfg(expose_mode="vps", local_port=8080, remote_port=8080),
            "kapp": {
                "provider": "kaggle", "gpu": "T4x2", "remote_port": 18082, "local_port": 18082,
                "idle_timeout_min": 20, "max_cu_cap": 0.0, "max_run_hours": 4.0,
                "work_dir": "/content/llm", "start_cmd": "exec app", "expose_mode": "vps",
            },
        }
        ctx = session_manager.get_or_create_context("kapp")
        ctx.status, ctx.gpu = "running", "T4x2"
        with mock.patch.object(web_console.colab_cli, "capture_colab", return_value=(0, "")), \
                mock.patch.object(web_console.config, "load_apps", return_value=apps):
            data = web_console.api_status(_req())
        self.assertIn("kaggle", data)
        self.assertEqual(data["kaggle"]["running_count"], 1)
        self.assertEqual(data["kaggle"]["active_sessions"], ["kapp"])
        self.assertEqual(data["kaggle"]["weekly_limit_h"], 30.0)
        self.assertIn("overall_status", data["summary"])

    def test_launch_and_stop_dispatch_to_kaggle_without_colab_cu_gate(self):
        self.allow_public_https()
        kcfg = config.normalize_cfg({
            "provider": "kaggle", "gpu": "T4x2", "remote_port": 18082, "local_port": 18082,
            "work_dir": "/content/llm", "start_cmd": "exec app",
        })
        with mock.patch.object(session_manager.config, "load_apps", return_value={"kapp": kcfg}), \
                mock.patch.object(session_manager.colab_cli, "capture_colab") as colab_cap, \
                mock.patch.object(session_manager.kaggle_bridge, "run_kaggle_lifecycle") as run_k:
            session_manager.launch_app("kapp")
        run_k.assert_called_once()
        colab_cap.assert_not_called()

        with mock.patch.object(session_manager.config, "load_apps", return_value={"kapp": kcfg}), \
                mock.patch.object(session_manager.kaggle_bridge, "stop_kaggle_session") as stop_k, \
                mock.patch.object(session_manager.colab_cli, "capture_colab") as colab_stop:
            session_manager.safe_stop_session("kapp")
        stop_k.assert_called_once()
        colab_stop.assert_not_called()

    def test_register_routes_exposes_fastapi_request_and_websocket_hints(self):
        import typing
        recorded = {}

        class FakeApp:
            def post(self, path):
                return lambda fn: recorded.setdefault(("POST", path), fn) or fn
            def websocket(self, path):
                return lambda fn: recorded.setdefault(("WS", path), fn) or fn

        kaggle_bridge.register_routes(FakeApp())
        lease_hints = typing.get_type_hints(recorded[("POST", "/api/kaggle/lease/{app_name}")])
        ws_hints = typing.get_type_hints(recorded[("WS", "/api/kaggle/bridge/{app_name}")])
        self.assertIs(lease_hints["request"], kaggle_bridge.Request)
        self.assertIs(ws_hints["websocket"], kaggle_bridge.WebSocket)

    def test_kaggle_bin_discovers_local_bin_and_missing_sets_error_status(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = pathlib.Path(tmp)
            local_k = fake_home / ".local" / "bin" / "kaggle"
            local_k.parent.mkdir(parents=True)
            local_k.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(local_k, 0o755)
            with mock.patch.object(kaggle_cli.shutil, "which", return_value=None), \
                    mock.patch.object(kaggle_cli.Path, "home", return_value=fake_home):
                self.assertEqual(kaggle_cli.kaggle_bin(), str(local_k))

            local_k.unlink()
            with mock.patch.object(kaggle_cli.shutil, "which", return_value=None), \
                    mock.patch.object(kaggle_cli.Path, "home", return_value=fake_home), \
                    mock.patch.object(kaggle_cli.sys, "executable", str(fake_home / "bin" / "python3")):
                with self.assertRaises(RuntimeError):
                    kaggle_cli.kaggle_bin()

                self.allow_public_https()
                self.patch_env(CRYO_KAGGLE_BRIDGE_URL="https://cryo.example.com", KAGGLE_USERNAME="alice")
                kcfg = config.normalize_cfg({
                    "provider": "kaggle", "gpu": "T4x2", "remote_port": 18089, "local_port": 18089,
                    "work_dir": "/content/probe", "start_cmd": "exec app",
                })
                pub = fake_home / "id_ed25519.pub"
                pub.write_text("ssh-ed25519 AAAA test\n", encoding="utf-8")
                with mock.patch.object(session_manager.config, "load_apps", return_value={"demo": kcfg}), \
                        mock.patch.object(kaggle_bridge, "port_free", return_value=True), \
                        mock.patch.object(kaggle_bridge, "ssh_identity", return_value=fake_home / "id_ed25519"):
                    session_manager.launch_app("demo")
                ctx = session_manager.SESSION_REGISTRY["demo"]
                self.assertEqual(ctx.status, "error")
                self.assertIn("未找到 kaggle 可执行文件", "\n".join(ctx.logs))

    def test_push_kernel_surfaces_actionable_hint_on_missing_six(self):
        self.patch_env(KAGGLE_USERNAME="alice")
        cfg = config.normalize_cfg({"provider": "kaggle", "gpu": "T4x2", "remote_port": 18089, "work_dir": "/content/probe", "start_cmd": "exec app"})
        err_proc = subprocess.CompletedProcess([], 1, stdout="", stderr="ModuleNotFoundError: No module named 'six'\n")
        with mock.patch.object(kaggle_cli, "kaggle_bin", return_value="/bin/kaggle"), \
                mock.patch.object(kaggle_cli.subprocess, "run", return_value=err_proc):
            with self.assertRaises(RuntimeError) as caught:
                kaggle_cli.push_kernel("demo", cfg, "print(1)")
        self.assertIn("uv tool install --force kaggle --with six", str(caught.exception))
        quota_proc = subprocess.CompletedProcess([], 0, stdout="Kernel push error: Maximum batch GPU session count of 2 reached.\n", stderr="")
        with mock.patch.object(kaggle_cli, "kaggle_bin", return_value="/bin/kaggle"), \
                mock.patch.object(kaggle_cli.subprocess, "run", return_value=quota_proc):
            with self.assertRaisesRegex(RuntimeError, "Maximum batch GPU session count of 2 reached"):
                kaggle_cli.push_kernel("demo", cfg, "print(1)")

    def test_kernel_status_parses_enum_and_plain_formats(self):
        for out_txt, expected in (('alice/cryo-demo has status "KernelWorkerStatus.ERROR"', "error"),
                                  ('alice/cryo-demo has status "KernelWorkerStatus.COMPLETE"', "complete"),
                                  ('alice/cryo-demo has status "KernelWorkerStatus.RUNNING"', "running"),
                                  ('alice/cryo-demo has status "queued"', "queued")):
            proc = subprocess.CompletedProcess([], 0, stdout=out_txt + "\n", stderr="")
            with mock.patch.object(kaggle_cli, "kaggle_bin", return_value="/bin/kaggle"), \
                    mock.patch.object(kaggle_cli.subprocess, "run", return_value=proc):
                self.assertEqual(kaggle_cli.kernel_status("alice/cryo-demo"), expected, out_txt)

    def test_lease_diag_header_logs_and_fast_fails_on_ws_upgrade_rejection(self):
        recorded = {}
        class FakeApp:
            def post(self, path): return lambda fn: recorded.setdefault(("POST", path), fn) or fn
            def websocket(self, path): return lambda fn: recorded.setdefault(("WS", path), fn) or fn
        kaggle_bridge.register_routes(FakeApp())
        lease = kaggle_bridge.issue_lease("kdemo", "alice/cryo-kdemo")
        ctx = session_manager.get_or_create_context("kdemo")
        req = SimpleNamespace(headers={"authorization": "Bearer " + lease.token, "x-cryo-diag": "wss_err=HTTP/1.1 404 Not Found", "x-cryo-bridge-fails": "3"})
        self.assertEqual(recorded[("POST", "/api/kaggle/lease/{app_name}")]("kdemo", req), {"status": "ok"})
        self.assertTrue(lease.ready_event.is_set())
        self.assertIn("Upgrade", lease.fatal_error); self.assertIn("404", lease.fatal_error)
        self.assertIn("wss_err=HTTP/1.1 404 Not Found", "\n".join(ctx.logs))

    def test_early_complete_or_error_fetches_kernel_output_tail(self):
        self.allow_public_https(); self.patch_env(CRYO_KAGGLE_BRIDGE_URL="https://cryo.example.com", KAGGLE_USERNAME="alice")
        kcfg = config.normalize_cfg({"provider": "kaggle", "gpu": "T4x2", "remote_port": 18089, "local_port": 18089, "work_dir": "/content/probe", "start_cmd": "exec app"})
        (self.config_dir / "id_ed25519.pub").write_text("ssh-ed25519 AAAA test\n", encoding="utf-8")
        ticks = iter([0.0, 0.0, 0.0, 25.0, 25.0, 25.0, 25.0])
        with mock.patch.object(session_manager.config, "load_apps", return_value={"kdemo": kcfg}), \
                mock.patch.object(kaggle_bridge, "port_free", return_value=True), \
                mock.patch.object(kaggle_bridge, "ssh_identity", return_value=self.config_dir / "id_ed25519"), \
                mock.patch.object(kaggle_cli, "push_kernel", return_value="alice/cryo-kdemo"), \
                mock.patch.object(kaggle_cli, "kernel_status", return_value="complete"), \
                mock.patch.object(kaggle_cli, "kernel_output_tail", return_value="[cryo] wss err: HTTP/1.1 404 Not Found"), \
                mock.patch.object(kaggle_bridge.time, "time", side_effect=lambda: next(ticks, 25.0)):
            session_manager.launch_app("kdemo")
        ctx = session_manager.SESSION_REGISTRY["kdemo"]
        self.assertEqual(ctx.status, "error"); self.assertIn("status=complete", ctx.last_message); self.assertIn("404 Not Found", ctx.last_message)

    def test_ws_framing_handles_kex_and_64k_payloads_and_surfaces_ssh_stderr(self):
        import socket, threading
        script = kaggle_cli.render_entry_script("https://cryo.example.com", "wss://cryo.example.com", "demo", "tok", "ssh-ed25519 AAAA", 3600)
        for token in ("PermitUserEnvironment yes", "/root/.ssh/environment", "usermod", "op in (0, 1, 2)", "select.select([ws, local]", "ws.pending()"):
            self.assertIn(token, script)
        self.assertNotIn("pump_local", script)
        fn_src = "import secrets, socket, ssl, struct\ndef ws_send(" + script.split("def ws_send(", 1)[1].split("def bridge_once():", 1)[0]
        ns = {}; exec(fn_src, ns)
        s1, s2 = socket.socketpair()
        self.addCleanup(s1.close); self.addCleanup(s2.close)
        # 空闲超时（模拟 TLS 1.3 非应用记录）安全返回 (None, b'')
        self.assertEqual(ns["ws_read_frame"](s2), (None, b""))
        for sample in (b"SSH-2.0-OpenSSH_9.6\r\n", b"K" * 1400, b"Z" * 70000):
            t = threading.Thread(target=ns["ws_send"], args=(s1, 2, sample)); t.start()
            op, pay = ns["ws_read_frame"](s2); t.join(2)
            self.assertEqual((op, pay), (2, sample))
        self.allow_public_https(); self.patch_env(CRYO_KAGGLE_BRIDGE_URL="https://cryo.example.com", KAGGLE_USERNAME="alice")
        kcfg = config.normalize_cfg({"provider": "kaggle", "gpu": "T4x2", "remote_port": 18089, "local_port": 18089, "work_dir": "/content/probe", "start_cmd": "exec app"})
        (self.config_dir / "id_ed25519.pub").write_text("ssh-ed25519 AAAA test\n", encoding="utf-8")
        def fake_push(app, cfg, entry, on_output=None):
            lease = kaggle_bridge.get_lease(app); lease.local_ssh_port = 22222; lease.ready_event.set(); return "alice/cryo-kdemo"
        def fake_tunnel(app, cfg, lease):
            lease.ctl_sock_path.with_suffix(".err").write_text("Permission denied (publickey).\n", encoding="utf-8")
            return SimpleNamespace(poll=lambda: 255, returncode=255, terminate=lambda: None, wait=lambda timeout=None: 255)
        with mock.patch.object(session_manager.config, "load_apps", return_value={"kdemo": kcfg}), \
                mock.patch.object(kaggle_bridge, "port_free", return_value=True), \
                mock.patch.object(kaggle_bridge, "ssh_identity", return_value=self.config_dir / "id_ed25519"), \
                mock.patch.object(kaggle_cli, "push_kernel", side_effect=fake_push), \
                mock.patch.object(kaggle_bridge, "spawn_master_tunnel", side_effect=fake_tunnel):
            session_manager.launch_app("kdemo")
        self.assertIn("Permission denied (publickey).", session_manager.SESSION_REGISTRY["kdemo"].last_message)
        # 看门狗发现隧道退出时应触发 ensure_master_tunnel 自愈而非直接结束守护
        wctx = session_manager.get_or_create_context("kheal")
        wctx.tunnel = SimpleNamespace(poll=lambda: 255, terminate=lambda: None, wait=lambda timeout=None: 255)
        wlease = kaggle_bridge.KaggleLease("kheal", "tok", "alice/cryo-kheal")
        waits = {"n": 0}
        def w_wait(_s): waits["n"] += 1; return waits["n"] > 1
        with mock.patch.object(wctx.stop_event, "wait", side_effect=w_wait), \
                mock.patch.object(kaggle_bridge, "ensure_master_tunnel") as heal, \
                mock.patch.object(kaggle_bridge, "ssh_python", return_value=(0, "GPU_UTIL:12\n")) as probe, \
                mock.patch.object(kaggle_cli, "record_kaggle_hours"), \
                mock.patch.object(kaggle_cli, "get_weekly_usage", return_value={"used_hours": 0.0, "limit_hours": 30.0}):
            kaggle_bridge._watchdog_loop(wctx, kcfg, wlease, 0, "print(1)")
        heal.assert_called_once(); probe.assert_called_once()


if __name__ == "__main__":
    unittest.main()
