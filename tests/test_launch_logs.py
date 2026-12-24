# -*- coding: utf-8 -*-
"""启动日志采集（ctx.logs + run_stream tee + /api/logs）与 colab new 503 重试的回归测试。"""
from __future__ import annotations

import contextlib
import io
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import colab_cli, colab_public_api, session_manager, web_console
from cryo_colab import bootstrap_runner
from tests._helpers import BlockingStream, CryoTestCase, FakeProc, popen_factory, valid_cfg


def _run_stream_patch(procs):
    factory, calls = popen_factory(procs)
    patcher = mock.patch.object(colab_cli.subprocess, "Popen", new=factory)
    bin_patcher = mock.patch.object(colab_cli, "colab_bin", return_value="/usr/bin/colab")
    return patcher, bin_patcher, calls


class RunStreamTeeTests(unittest.TestCase):
    def test_tees_output_to_callback_and_terminal(self):
        procs = [FakeProc(["line-1\n", "line-2\n"], 0)]
        patcher, bin_patcher, _ = _run_stream_patch(procs)
        collected, out = [], io.StringIO()
        with patcher, bin_patcher, contextlib.redirect_stdout(out):
            colab_cli.run_stream(["new", "-s", "demo"], timeout=30, on_output=collected.append)
        self.assertEqual(collected, ["line-1\n", "line-2\n"])
        self.assertIn("line-2", out.getvalue())

    def test_failure_error_contains_output_tail(self):
        procs = [FakeProc(["boot...\n", "Error: 503 Service Unavailable\n"], 1)]
        patcher, bin_patcher, _ = _run_stream_patch(procs)
        with patcher, bin_patcher, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError) as caught:
                colab_cli.run_stream(["new", "-s", "demo"], timeout=30)
        self.assertIn("503 Service Unavailable", str(caught.exception))

    def test_timeout_kills_process(self):
        proc = FakeProc([], None)
        proc.stdout = BlockingStream()
        patcher, bin_patcher, _ = _run_stream_patch([proc])
        with patcher, bin_patcher, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "命令超时"):
                colab_cli.run_stream(["new", "-s", "demo"], timeout=0.2)
        self.assertTrue(proc.killed)


class RunStreamRetryTests(unittest.TestCase):
    def test_retries_matched_error_then_succeeds(self):
        procs = [FakeProc(["ColabRequestError: .../assign?nbh=0708b558: Service Unavailable\n"], 1),
                 FakeProc(["ok\n"], 0)]
        patcher, bin_patcher, calls = _run_stream_patch(procs)
        collected = []
        with patcher, bin_patcher, contextlib.redirect_stdout(io.StringIO()):
            colab_cli.run_stream(["new"], timeout=30, on_output=collected.append,
                                 retry_on=colab_cli.BACKEND_503_RE, retries=3, backoff=(0, 0, 0))
        self.assertEqual(len(calls), 2)
        self.assertTrue(any("重试 (1/3)" in line for line in collected))

    def test_retry_exhaustion_raises_last_error(self):
        procs = [FakeProc(["Error: 503 Service Unavailable\n"], 1) for _ in range(4)]
        patcher, bin_patcher, calls = _run_stream_patch(procs)
        with patcher, bin_patcher, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "503 Service Unavailable"):
                colab_cli.run_stream(["new"], timeout=30, retry_on=colab_cli.BACKEND_503_RE,
                                     retries=3, backoff=(0, 0, 0))
        self.assertEqual(len(calls), 1 + 3)

    def test_unmatched_error_not_retried(self):
        procs = [FakeProc(["permission denied\n"], 1)]
        patcher, bin_patcher, calls = _run_stream_patch(procs)
        with patcher, bin_patcher, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "permission denied"):
                colab_cli.run_stream(["new"], timeout=30, retry_on=colab_cli.BACKEND_503_RE,
                                     retries=3, backoff=(0, 0, 0))
        self.assertEqual(len(calls), 1)

    def test_abort_event_cancels_backoff(self):
        procs = [FakeProc(["Error: 503 Service Unavailable\n"], 1)]
        patcher, bin_patcher, calls = _run_stream_patch(procs)
        abort = threading.Event()
        abort.set()
        with patcher, bin_patcher, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "取消"):
                colab_cli.run_stream(["new"], timeout=30, retry_on=colab_cli.BACKEND_503_RE,
                                     retries=3, backoff=(60, 60, 60), abort=abort)
        self.assertEqual(len(calls), 1)


class Backend503MatchTests(unittest.TestCase):
    PRODUCTION_TEXT = ("ColabRequestError: Failed to issue request POST "
                       "https://colab.research.google.com/tun/m/assign?nbh=0708b558"
                       "&variant=GPU&accelerator=G4: Service Unavailable")

    def test_matches_literal_and_case(self):
        self.assertTrue(colab_cli.is_backend_unavailable("Error: 503 Service Unavailable"))
        self.assertTrue(colab_cli.is_backend_unavailable("rpc error: 503 service unavailable"))

    def test_matches_production_reason_phrase_without_numeric_code(self):
        # 生产实据：colab-cli 的 ColabRequestError 只带 reason 短语，不含数字 503。
        self.assertTrue(colab_cli.is_backend_unavailable(self.PRODUCTION_TEXT))

    def test_rejects_unrelated_output(self):
        for text in ("", "HTTP 404 Not Found", "Bad Gateway", "Internal Server Error", "all good"):
            self.assertFalse(colab_cli.is_backend_unavailable(text))


class SessionContextLogTests(unittest.TestCase):
    def test_log_stamps_splits_and_echoes(self):
        ctx = session_manager.SessionContext("demo")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ctx.log("第一行\n第二行")
        self.assertEqual([line[9:] for line in ctx.logs], ["第一行", "第二行"])
        self.assertRegex(next(iter(ctx.logs)), r"^\d{2}:\d{2}:\d{2} ")
        self.assertIn("第二行", out.getvalue())

    def test_log_echo_false_only_buffers(self):
        ctx = session_manager.SessionContext("demo")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ctx.log("静默行", echo=False)
        self.assertEqual([line[9:] for line in ctx.logs], ["静默行"])
        self.assertEqual(out.getvalue(), "")

    def test_log_buffer_is_bounded(self):
        ctx = session_manager.SessionContext("demo")
        with contextlib.redirect_stdout(io.StringIO()):
            for index in range(500):
                ctx.log("line-%s" % index, echo=False)
        self.assertEqual(len(ctx.logs), 400)
        self.assertIn("line-499", ctx.logs[-1])


class LaunchNew503Tests(CryoTestCase):
    def setUp(self):
        super().setUp()
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False

    def tearDown(self):
        session_manager.SESSION_REGISTRY.clear()
        super().tearDown()

    def _capture(self, args, **kwargs):
        if args[0] == "usage":
            return 0, "Current balance: 9.00\nUsage rate: 1.20/hr"
        if args[0] == "sessions":
            return 0, "No active sessions"
        text = kwargs.get("input_text") or ""
        if "BOOT_LAUNCHED" in text:
            return 0, "BOOT_LAUNCHED"
        if ".boot_done" in text:
            return 0, "BOOT_OK cache="
        return 0, ""

    def _launch(self, run_stream):
        proc = mock.Mock()
        proc.poll.return_value = None
        out = io.StringIO()
        with mock.patch.object(session_manager.config, "load_apps", return_value={"demo": valid_cfg()}), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", side_effect=self._capture), \
                mock.patch.object(session_manager.colab_cli, "session_alive", side_effect=[False] + [True] * 20), \
                mock.patch.object(session_manager.colab_cli, "run_stream", side_effect=run_stream) as rs, \
                mock.patch.object(session_manager, "port_free", return_value=True), \
                mock.patch.object(session_manager, "spawn_ssh_tunnel", return_value=proc), \
                mock.patch.object(session_manager, "keepalive_and_watchdog"), \
                mock.patch.object(session_manager, "safe_stop_session"), \
                mock.patch.object(session_manager.bootstrap_runner.tempfile, "gettempdir",
                                  return_value=str(self.config_dir)), \
                mock.patch.object(session_manager.time, "sleep"), \
                contextlib.redirect_stdout(out):
            session_manager.launch_app("demo")
        return session_manager.SESSION_REGISTRY["demo"], out.getvalue(), rs

    def test_new_passes_503_retry_policy_and_tees_output(self):
        def run_stream(args, **kwargs):
            if args[0] == "new" and kwargs.get("on_output"):
                kwargs["on_output"]("assigned T4...\n")

<<<<<<< HEAD
        env_without_override = {k: v for k, v in os.environ.items()
                                if k not in {"COLAB_CLI_ASSIGN_RETRIES", "CRYO_GCP_QUOTA_PROJECT", "CRYO_COLAB_CREATE_BACKEND"}}
        with mock.patch.dict(os.environ, env_without_override, clear=True):
            ctx, _, rs = self._launch(run_stream)
=======
        ctx, _, rs = self._launch(run_stream)
>>>>>>> parent of f664b5b (feat: 新增异步任务网关、.env 自动加载与可配置 503 重试策略)
        self.assertEqual(ctx.status, "running")
        new_call = next(call for call in rs.call_args_list if call[0][0][0] == "new")
        self.assertIs(new_call[1]["retry_on"], colab_cli.BACKEND_503_RE)
        self.assertEqual(new_call[1]["retries"], 3)
        self.assertEqual(new_call[1]["backoff"], session_manager.NEW_503_BACKOFF_S)
        self.assertIs(new_call[1]["abort"], ctx.stop_event)
        self.assertIn("assigned T4...", "\n".join(ctx.logs))
        for token in ("==== 启动 [demo]", "[1/4]", "[4/4]", "远端服务就绪"):
            self.assertIn(token, "\n".join(ctx.logs))

<<<<<<< HEAD
    def test_new_uses_configured_503_retries_and_preserves_inner_env(self):
        base = {k: v for k, v in os.environ.items()
                if k not in {"CRYO_GCP_QUOTA_PROJECT", "CRYO_COLAB_CREATE_BACKEND"}}
        base["COLAB_CLI_ASSIGN_RETRIES"] = "2"
        for configured, expected in ((0, 0), (4, 4), (9, 5)):
            with mock.patch.dict(os.environ, base, clear=True):
                _, _, rs = self._launch(lambda args, **kwargs: None, cfg=valid_cfg(new_503_retries=configured))
            new_call = next(call for call in rs.call_args_list if call[0][0][0] == "new")
            self.assertEqual(new_call[1]["retries"], expected)
            self.assertEqual(new_call[1]["env"], {"COLAB_CLI_ASSIGN_RETRIES": "2"})

=======
>>>>>>> parent of f664b5b (feat: 新增异步任务网关、.env 自动加载与可配置 503 重试策略)
    def test_503_failure_visible_in_status_and_logs(self):
        def run_stream(args, **kwargs):
            if args[0] == "new":
                raise RuntimeError("命令失败: colab new\nError: 503 Service Unavailable")

        base = {k: v for k, v in os.environ.items()
                if k not in {"CRYO_GCP_QUOTA_PROJECT", "CRYO_COLAB_CREATE_BACKEND"}}
        with mock.patch.dict(os.environ, base, clear=True):
            ctx, out, rs = self._launch(run_stream)
        self.assertEqual(ctx.status, "error")
        self.assertIn("503 Service Unavailable", ctx.last_message)
        logs = "\n".join(ctx.logs)
        self.assertIn("[1/4]", logs)
        self.assertIn("503 Service Unavailable", logs)
        new_calls = [call for call in rs.call_args_list if call[0][0][0] == "new"]
        self.assertEqual(len(new_calls), 1)

    def test_launch_uses_public_api_when_quota_project_configured(self):
        env = {"CRYO_GCP_QUOTA_PROJECT": "proj-demo-1", "CRYO_COLAB_CREATE_BACKEND": "auto"}
        created = {
            "runtime_id": "cryo-demo-12345678",
            "endpoint": "gpu-t4-s-abc",
            "url": "https://8080-gpu-t4-s-abc-f.prod.colab.dev",
            "expire_time": "2026-11-28T04:00:00Z",
            "accelerator": "T4",
        }
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(colab_public_api, "create_runtime", return_value=created) as create_rt:
            ctx, _, rs = self._launch(lambda args, **kwargs: None, cfg=valid_cfg(gpu="T4"))
        self.assertEqual(ctx.status, "running")
        self.assertEqual(ctx.runtime_id, "cryo-demo-12345678")
        create_rt.assert_called_once()
        self.assertEqual(create_rt.call_args[0], ("demo", "T4", "proj-demo-1"))
        self.assertEqual(create_rt.call_args.kwargs["retries"], 2)
        new_calls = [call for call in rs.call_args_list if call[0][0][0] == "new"]
        self.assertEqual(new_calls, [])
        self.assertIn("Public API", "\n".join(ctx.logs))

    def test_safe_stop_can_delete_via_public_api_when_enabled(self):
        ctx = session_manager.get_or_create_context("demo")
        ctx.runtime_id = "cryo-demo-99999999"
        ctx.status = "running"
        env = {"CRYO_GCP_QUOTA_PROJECT": "proj-demo-1", "CRYO_COLAB_DELETE_VIA_PUBLIC_API": "1"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(session_manager.config, "load_apps", return_value={"demo": valid_cfg()}), \
                mock.patch.object(colab_public_api, "delete_runtime", return_value=(True, "ok")) as del_rt, \
                mock.patch.object(colab_public_api, "remove_local_session") as rm_local, \
                mock.patch.object(session_manager.colab_cli, "capture_colab", return_value=(0, "")) as cap, \
                mock.patch.object(session_manager.colab_cli, "session_alive", return_value=False), \
                contextlib.redirect_stdout(io.StringIO()):
            session_manager.safe_stop_session("demo")
        del_rt.assert_called_once_with("cryo-demo-99999999", "proj-demo-1", timeout=60.0)
        rm_local.assert_called_once_with("demo")
        cap.assert_not_called()
        self.assertEqual(ctx.runtime_id, "")
        self.assertEqual(ctx.status, "stopped")


class BootstrapStageLogTests(CryoTestCase):
    def test_stage_transitions_and_ready_are_logged(self):
        ctx = session_manager.SessionContext("demo")
        replies = [(0, "BOOT_RUNNING stage=apt tl=apt\n"), (0, "BOOT_RUNNING stage=build tl=make\n"),
                   (0, "BOOT_OK cache=\n")]
        with mock.patch.object(bootstrap_runner, "_launch"), \
                mock.patch.object(bootstrap_runner.colab_cli, "capture_colab", side_effect=replies), \
                contextlib.redirect_stdout(io.StringIO()):
            bootstrap_runner.run(ctx, "demo", valid_cfg(ready_timeout_sec=600), lambda *a: None)
        logs = "\n".join(ctx.logs)
        self.assertIn("引导阶段: - -> apt", logs)
        self.assertIn("引导阶段: apt -> build", logs)
        self.assertIn("远端服务就绪 (BOOT_OK)", logs)


class ApiLogsTests(CryoTestCase):
    def _req(self):
        return SimpleNamespace(headers={"host": "127.0.0.1:9000", "x-cryo-token": web_console.CRYO_TOKEN})

    def setUp(self):
        super().setUp()
        session_manager.SESSION_REGISTRY.clear()

    def tearDown(self):
        session_manager.SESSION_REGISTRY.clear()
        super().tearDown()

    def test_logs_endpoint_returns_buffered_lines(self):
        ctx = session_manager.get_or_create_context("demo")
        ctx.status = "starting"
        with contextlib.redirect_stdout(io.StringIO()):
            ctx.log("[1/4] 拉起 L4 实例: demo")
        with mock.patch.object(web_console.config, "load_apps", return_value={"demo": valid_cfg()}):
            res = web_console.api_app_logs("demo", self._req())
        self.assertEqual(res["app_name"], "demo")
        self.assertEqual(res["status"], "starting")
        self.assertIn("[1/4] 拉起 L4 实例: demo", res["logs"])

    def test_logs_endpoint_404_and_idle_default(self):
        with mock.patch.object(web_console.config, "load_apps", return_value={"demo": valid_cfg()}):
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console.api_app_logs("ghost", self._req())
            res = web_console.api_app_logs("demo", self._req())
        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual((res["status"], res["logs"]), ("idle", ""))

    def test_page_contains_log_modal_and_endpoint(self):
        for token in ("api/logs/", "log-modal", "log-view", "启动日志"):
            self.assertIn(token, web_console.PAGE)


if __name__ == "__main__":
    unittest.main()
