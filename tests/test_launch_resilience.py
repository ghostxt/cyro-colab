# -*- coding: utf-8 -*-
"""回归测试：BOOT_OK cache= 空值 IndexError、探针空字段防护、异常栈打印与 colab new 300s 超时。"""
from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

from cryo_colab import bootstrap_runner, session_manager
from tests._helpers import CryoTestCase, valid_cfg


class LaunchResilienceTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False

    def tearDown(self):
        session_manager.SESSION_REGISTRY.clear()
        super().tearDown()

    def test_bootstrap_boot_ok_with_empty_cache_state_does_not_raise_index_error(self):
        ctx = session_manager.SessionContext("qwen3.8-27b")
        with mock.patch.object(bootstrap_runner, "_launch"), \
                mock.patch.object(bootstrap_runner.colab_cli, "capture_colab", return_value=(0, "BOOT_OK cache=")):
            bootstrap_runner.run(ctx, "qwen3.8-27b", valid_cfg(ready_timeout_sec=600), lambda *a: None)
        self.assertEqual((ctx.stage, ctx.cache_state), ("ready", ""))

    def test_watchdog_handles_empty_cache_state_and_gpu_util_without_index_error(self):
        ctx = session_manager.SessionContext("demo")

        def fake(args, **kwargs):
            return (0, "GPU_UTIL:\nCACHE_STATE:") if args[0] == "exec" else (0, "Current balance: 5.0\nUsage rate: 1.5/hr")

        with mock.patch.object(ctx.stop_event, "wait", side_effect=[False, True]), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", side_effect=fake), \
                mock.patch.object(session_manager.time, "time", side_effect=[0.0, 10.0]), \
                contextlib.redirect_stdout(io.StringIO()):
            session_manager.keepalive_and_watchdog(ctx, valid_cfg())
        self.assertEqual((ctx.status, ctx.cache_state), ("running", ""))

    def test_launch_app_uses_300s_new_timeout_and_prints_traceback_on_error(self):
        seen_timeouts = []

        def fake_new(args, timeout=300.0, **kwargs):
            seen_timeouts.append((args, timeout))
            raise IndexError("simulated index error")

        out = io.StringIO()
        with mock.patch.object(session_manager.config, "load_apps", return_value={"demo": valid_cfg()}), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", return_value=(0, "Current balance: 9.0\nUsage rate: 0/hr")), \
                mock.patch.object(session_manager.colab_cli, "session_alive", return_value=False), \
                mock.patch.object(session_manager.colab_cli, "run_stream", side_effect=fake_new), \
                contextlib.redirect_stdout(out):
            session_manager.launch_app("demo")
        self.assertEqual(seen_timeouts, [(["new", "-s", "demo", "--gpu", "L4"], 300)])
        text = out.getvalue()
        self.assertIn("Traceback (most recent call last):", text)
        self.assertIn("simulated index error", text)


if __name__ == "__main__":
    unittest.main()
