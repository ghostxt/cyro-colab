# -*- coding: utf-8 -*-
"""cryo_colab.session_manager 单元测试：SSH 身份、隧道、生命周期、看门狗与访问地址追踪。"""
from __future__ import annotations

import contextlib
import io
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from cryo_colab import config, session_manager
from tests._helpers import CryoTestCase, valid_cfg


def quiet(callable_obj, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return callable_obj(*args, **kwargs)


class SessionTestCase(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False

    def tearDown(self):
        for ctx in list(session_manager.SESSION_REGISTRY.values()):
            ctx.stop_event.set()
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False
        super().tearDown()


class SshIdentityTests(SessionTestCase):
    def test_prefers_existing_key_without_generating(self):
        key_dir = self.config_dir / ".ssh"
        key_dir.mkdir()
        (key_dir / "id_ecdsa").write_text("key", encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=self.config_dir), \
                mock.patch("subprocess.run") as run:
            self.assertEqual(session_manager.ssh_identity(), key_dir / "id_ecdsa")
        run.assert_not_called()


class PortAndTunnelTests(SessionTestCase):
    def test_spawn_ssh_tunnel_uses_absolute_colab_and_identity(self):
        identity = Path("/k/id_ed25519")
        with mock.patch.object(session_manager, "ssh_identity", return_value=identity), \
                mock.patch.object(session_manager.colab_cli, "colab_bin",
                                  return_value="/opt/colab/bin/colab"), \
                mock.patch("subprocess.Popen") as popen:
            session_manager.spawn_ssh_tunnel("demo", valid_cfg(remote_port=8080, local_port=18080))
        args = popen.call_args[0][0]
        self.assertEqual(args[0], "ssh")
        self.assertIn("0.0.0.0:18080:127.0.0.1:8080", args)
        self.assertIn("ProxyCommand=/opt/colab/bin/colab ssh -s demo --proxy-mode", args)
        for option in ("IdentitiesOnly=yes", "ExitOnForwardFailure=yes",
                       "ServerAliveInterval=30", "StrictHostKeyChecking=no"):
            self.assertIn(option, args)
        self.assertIn(str(identity), args)
        self.assertEqual(args[-1], config.SSH_DEST)

    def test_terminate_tunnel_covers_timeout_exit_and_noop(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("ssh", 5), None]
        ctx = session_manager.SessionContext("demo")
        ctx.tunnel = proc
        session_manager.terminate_tunnel(ctx)
        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()
        exited = mock.Mock()
        exited.poll.return_value = 0
        ctx.tunnel = exited
        session_manager.terminate_tunnel(ctx)
        exited.terminate.assert_not_called()
        session_manager.terminate_tunnel(ctx)
        self.assertIsNone(ctx.tunnel)

    def test_extract_trycloudflare_url(self):
        self.assertEqual(
            session_manager.extract_trycloudflare_url(
                "INF | https://brave-tiger-42.trycloudflare.com | ready"),
            "https://brave-tiger-42.trycloudflare.com")
        self.assertEqual(session_manager.extract_trycloudflare_url("https://x.ngrok.io"), "")
        self.assertEqual(session_manager.extract_trycloudflare_url(""), "")


class LifecycleTests(SessionTestCase):
    def test_context_registry_defaults_and_request_stop(self):
        first = session_manager.get_or_create_context("demo")
        self.assertIs(first, session_manager.get_or_create_context("demo"))
        self.assertIsNot(session_manager.get_or_create_context("other"), first)
        self.assertEqual((first.public_url, first.access_url), ("", ""))
        with mock.patch.object(session_manager, "safe_stop_session") as stop:
            session_manager.request_stop("demo")
            session_manager.request_stop("ghost")
        self.assertTrue(first.stop_event.is_set())
        self.assertEqual([call.args for call in stop.call_args_list],
                         [("demo",), ("ghost",)])

    def test_safe_stop_session_clears_urls_and_rejects_bad_name(self):
        ctx = session_manager.get_or_create_context("demo")
        ctx.public_url = "https://demo.trycloudflare.com"
        ctx.access_url = "https://demo.trycloudflare.com"
        with mock.patch.object(session_manager.colab_cli, "capture_colab",
                               return_value=(0, "")) as capture, \
                mock.patch.object(session_manager.colab_cli, "session_alive",
                                  side_effect=[True, False]) as alive, \
                mock.patch.object(session_manager.time, "sleep") as sleep:
            quiet(session_manager.safe_stop_session, "demo")
        capture.assert_called_once_with(["stop", "-s", "demo"], timeout=90)
        self.assertEqual(alive.call_count, 2)
        sleep.assert_called_once_with(3)
        self.assertEqual(ctx.status, "stopped")
        self.assertEqual(ctx.last_message, "实例已销毁")
        self.assertEqual((ctx.public_url, ctx.access_url), ("", ""))
        with self.assertRaises(ValueError):
            session_manager.safe_stop_session("../evil")

    def test_stop_everything_is_idempotent_and_marks_stop_all(self):
        ctx = session_manager.get_or_create_context("demo")
        ctx.status = "running"
        with mock.patch.object(session_manager.colab_cli, "session_alive", return_value=False), \
                mock.patch.object(session_manager, "safe_stop_session") as stop:
            quiet(session_manager.stop_everything)
            quiet(session_manager.stop_everything)
        stop.assert_called_once_with("demo")
        self.assertTrue(ctx.stop_event.is_set())
        self.assertTrue(session_manager.STOP_ALL.is_set())

    def test_ensure_running_blocks_after_stop_request_and_missing_session(self):
        ctx = session_manager.SessionContext("demo")
        ctx.stop_event.set()
        with self.assertRaises(RuntimeError):
            session_manager._ensure_running(ctx, "demo")
        session_manager.STOP_ALL.set()
        ctx.stop_event.clear()
        with self.assertRaises(RuntimeError):
            session_manager._ensure_running(ctx, "demo")
        session_manager.STOP_ALL.clear()
        with mock.patch.object(session_manager.colab_cli, "session_alive", return_value=False):
            with self.assertRaises(RuntimeError):
                session_manager._ensure_running(ctx, "demo", True)
        with mock.patch.object(session_manager.colab_cli, "session_alive", return_value=True):
            session_manager._ensure_running(ctx, "demo", True)

    def test_launch_app_refuses_low_balance_and_stop_all(self):
        with mock.patch.object(session_manager.config, "load_apps",
                               return_value={"demo": valid_cfg()}), \
                mock.patch.object(session_manager.colab_cli, "capture_colab",
                                  return_value=(0, "Current balance: 0.00\nUsage rate: 1.00/hr")), \
                mock.patch.object(session_manager.colab_cli, "session_alive", return_value=False), \
                mock.patch.object(session_manager.colab_cli, "run_stream") as run_stream:
            quiet(session_manager.launch_app, "demo")
        run_stream.assert_not_called()
        self.assertIn("余额不足", session_manager.SESSION_REGISTRY["demo"].last_message)
        session_manager.STOP_ALL.set()
        with mock.patch.object(session_manager.config, "load_apps",
                               return_value={"demo": valid_cfg()}), \
                mock.patch.object(session_manager.colab_cli, "capture_colab") as capture, \
                mock.patch.object(session_manager.colab_cli, "session_alive", return_value=False):
            quiet(session_manager.launch_app, "demo")
        capture.assert_not_called()
        self.assertEqual(session_manager.SESSION_REGISTRY["demo"].status, "error")

class LaunchAddressTests(SessionTestCase):
    def _run_launch(self, cfg, remote_url_text=""):
        proc = mock.Mock()
        proc.poll.return_value = None
        created = []

        def capture(args, **kwargs):
            if args[0] == "usage":
                return 0, "Current balance: 9.00\nUsage rate: 1.20/hr"
            if args[0] == "sessions":
                return 0, "[demo] endpoint | Hardware: L4" if created else "No active sessions"
            text = kwargs.get("input_text") or ""
            if ".public_url" in text:
                return 0, remote_url_text
            if "DRIVE_OK" in text:
                return 0, "DRIVE_OK"
            if "BOOT_LAUNCHED" in text:
                return 0, "BOOT_LAUNCHED"
            if ".boot_done" in text:
                return 0, "BOOT_OK"
            return 0, ""

        def run_stream(args, **kwargs):
            if args and args[0] == "new":
                created.append(True)

        with mock.patch.object(session_manager.config, "load_apps",
                               return_value={"demo": cfg}), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", side_effect=capture), \
                mock.patch.object(session_manager.colab_cli, "run_stream", side_effect=run_stream), \
                mock.patch.object(session_manager.colab_cli, "run_visible", return_value=0), \
                mock.patch.object(session_manager, "port_free", return_value=True), \
                mock.patch.object(session_manager, "spawn_ssh_tunnel", return_value=proc), \
                mock.patch.object(session_manager, "keepalive_and_watchdog"), \
                mock.patch.object(session_manager, "safe_stop_session"), \
                mock.patch.object(session_manager.bootstrap_runner.tempfile, "gettempdir",
                                  return_value=str(self.config_dir)), \
                mock.patch.object(session_manager.time, "sleep"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                session_manager.launch_app("demo")
        return out.getvalue(), session_manager.SESSION_REGISTRY["demo"]

    def test_local_mode_exposes_local_port_and_keeps_terminal_clean(self):
        out, ctx = self._run_launch(valid_cfg(expose_mode="local", local_port=8188))
        self.assertNotIn("http://0.0.0.0:", out)
        self.assertNotIn("trycloudflare.com", out)
        self.assertEqual(ctx.status, "running")
        self.assertEqual(ctx.last_message, "服务运行中")
        self.assertEqual(ctx.public_url, "")
        self.assertEqual(ctx.access_url, "http://0.0.0.0:8188")

    def test_trycloudflare_mode_stores_public_url_without_printing(self):
        out, ctx = self._run_launch(
            valid_cfg(expose_mode="trycloudflare", local_port=8188),
            "https://calm-sky-123.trycloudflare.com\n")
        self.assertNotIn("http://0.0.0.0:", out)
        self.assertNotIn("trycloudflare.com", out)
        self.assertEqual(ctx.public_url, "https://calm-sky-123.trycloudflare.com")
        self.assertEqual(ctx.access_url, "https://calm-sky-123.trycloudflare.com")
        self.assertEqual(ctx.last_message, "服务运行中")

    def test_trycloudflare_falls_back_to_local_until_url_available(self):
        out, ctx = self._run_launch(
            valid_cfg(expose_mode="trycloudflare", local_port=8188, mount_drive=False), "")
        self.assertIn("跳过 Google Drive 挂载", out)
        self.assertNotIn("trycloudflare.com", out)
        self.assertEqual(ctx.public_url, "")
        self.assertEqual(ctx.access_url, "http://0.0.0.0:8188")


class WatchdogTests(SessionTestCase):
    def _cfg(self, **overrides):
        cfg = {"gpu": "L4", "local_port": 8188, "idle_timeout_min": 20,
               "max_cu_cap": 5.0, "expose_mode": "local"}
        cfg.update(overrides)
        return cfg

    def _run(self, ctx, waits, response, times=(0.0, 10.0), **overrides):
        with mock.patch.object(ctx.stop_event, "wait", side_effect=waits), \
                mock.patch.object(session_manager.colab_cli, "capture_colab",
                                  side_effect=response), \
                mock.patch.object(session_manager.time, "time", side_effect=times):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                session_manager.keepalive_and_watchdog(ctx, self._cfg(**overrides))
        return out.getvalue()

    def test_three_consecutive_probe_failures_disconnect(self):
        ctx = session_manager.SessionContext("demo")
        calls = []

        def fake(args, **kwargs):
            calls.append(args); return 0, "no probe"

        self._run(ctx, [False, False, False], fake)
        self.assertEqual(len(calls), 3)

    def test_probe_success_resets_failure_streak(self):
        ctx = session_manager.SessionContext("demo")
        responses = [(0, "no probe"), (0, "no probe"), (0, "GPU_UTIL:40"),
                     (0, "Current balance: 5.00\nUsage rate: 1.00/hr"),
                     (0, "no probe"), (0, "GPU_UTIL:40"),
                     (0, "Current balance: 5.00\nUsage rate: 1.00/hr")]
        self._run(ctx, [False] * 5 + [True], lambda args, **kw: responses.pop(0),
                  times=[0.0] * 6)
        self.assertEqual(responses, [])

    def test_live_usage_rate_is_preferred(self):
        ctx = session_manager.SessionContext("demo")

        def fake(args, **kwargs):
            return (0, "GPU_UTIL:77") if args[0] == "exec" else (0, "Current balance: 5.00\nUsage rate: 1.25/hr")

        self._run(ctx, [False, False, True], fake, times=[0.0, 10.0, 20.0])
        self.assertEqual(ctx.status, "running")
        self.assertIn("1.25/h", ctx.last_message)
        self.assertIn("实测", ctx.last_message)

    def test_idle_timeout_disconnects_after_grace(self):
        ctx = session_manager.SessionContext("demo")

        def fake(args, **kwargs):
            return (0, "GPU_UTIL:0") if args[0] == "exec" else (0, "Current balance: 5.00\nUsage rate: 1.00/hr")

        self._run(ctx, [False], fake, times=[0.0, 100.0], idle_timeout_min=1)
        self.assertIn("闲置 1m", ctx.last_message)

    def test_tunnel_exit_respawns_before_giving_up(self):
        ctx, proc = session_manager.SessionContext("demo"), mock.Mock()
        proc.poll.return_value = 0
        ctx.tunnel = proc
        with mock.patch.object(session_manager.colab_cli, "capture_colab") as capture, \
                mock.patch.object(session_manager, "spawn_ssh_tunnel", return_value=proc) as spawn, \
                mock.patch.object(session_manager.time, "sleep"):
            self._run(ctx, [False] * 6, (0, "GPU_UTIL:50"))
        capture.assert_not_called()
        self.assertEqual(spawn.call_count, session_manager.MAX_TUNNEL_HEALS)

    def test_trycloudflare_probe_updates_urls_without_terminal_output(self):
        ctx = session_manager.SessionContext("demo")
        probes = []

        def fake(args, **kwargs):
            text = kwargs.get("input_text") or ""
            if "nvidia-smi" in text:
                return 0, "GPU_UTIL:50"
            if ".public_url" in text:
                probes.append(text)
                return 0, "https://soft-river-9.trycloudflare.com"
            return 0, "Current balance: 5.00\nUsage rate: 1.00/hr"

        out = self._run(ctx, [False, True], fake, expose_mode="trycloudflare")
        self.assertEqual(len(probes), 1)
        self.assertEqual(ctx.public_url, "https://soft-river-9.trycloudflare.com")
        self.assertEqual(ctx.access_url, "https://soft-river-9.trycloudflare.com")
        self.assertNotIn("trycloudflare.com", out)
        self.assertNotIn("http://127.0.0.1:", out)

    def test_local_mode_keeps_local_access_url_without_public_probe(self):
        ctx = session_manager.SessionContext("demo")
        probes = []

        def fake(args, **kwargs):
            text = kwargs.get("input_text") or ""
            if ".public_url" in text:
                probes.append(text)
            if "nvidia-smi" in text:
                return 0, "GPU_UTIL:50"
            return 0, "Current balance: 5.00\nUsage rate: 1.00/hr"

        self._run(ctx, [False, True], fake)
        self.assertEqual(probes, [])
        self.assertEqual(ctx.public_url, "")
        self.assertEqual(ctx.access_url, "http://0.0.0.0:8188")


if __name__ == "__main__":
    unittest.main()
