# -*- coding: utf-8 -*-
"""回归测试：BOOT_OK cache= 空值 IndexError、探针空字段防护、异常栈打印与 colab new 300s 超时。"""
from __future__ import annotations

import contextlib
import io
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

from cryo_colab import bootstrap_runner, remote_bootstrap, session_manager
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

    def test_streaming_gpu_peak_sampler_and_atomic_watchdog_probe(self):
        script = remote_bootstrap.generate_remote_bootstrap("demo", valid_cfg())
        self.assertIn("nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits -l 5", script)
        self.assertIn("/tmp/.gpu_peak", script)
        chk = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

        # 验证采样管道 + 看门狗探针端到端：两次心跳间的短任务峰值 (42%) 能被捕获并在读后原子归零
        with tempfile.TemporaryDirectory() as tmp:
            peak_file = pathlib.Path(tmp) / ".gpu_peak"
            consumer = remote_bootstrap.GPU_PEAK_CONSUMER_PY.replace("/tmp/.gpu_peak", str(peak_file))
            subprocess.run(["python3", "-c", consumer], input="0\n0\n42\n0\n0\n", text=True, check=True)
            self.assertEqual(peak_file.read_text(encoding="utf-8").strip(), "42")

            probe = (session_manager.WATCHDOG_PROBE_PY
                     .replace("/tmp/.gpu_peak", str(peak_file))
                     .replace("['nvidia-smi', '--query-gpu=utilization.gpu', '--format=csv,noheader,nounits']",
                              "['printf', '0\\n']"))
            r1 = subprocess.run(["python3", "-c", probe], text=True, capture_output=True, check=True)
            self.assertIn("GPU_UTIL:42", r1.stdout)
            self.assertFalse(peak_file.exists())

            # 下一个空闲周期：无新峰值且瞬时为 0 -> GPU_UTIL:0
            r2 = subprocess.run(["python3", "-c", probe], text=True, capture_output=True, check=True)
            self.assertIn("GPU_UTIL:0", r2.stdout)

        # 验证 1% 低负载同样可重置看门狗闲置计时（阈值由 3% 下调至 1%）
        ctx = session_manager.SessionContext("demo")
        ctx.idle_auto_stop = True

        def fake_low(args, **kwargs):
            return (0, "GPU_UTIL:1\nCACHE_STATE:") if args[0] == "exec" else (0, "Current balance: 5.0\nUsage rate: 1.0/hr")

        with mock.patch.object(ctx.stop_event, "wait", side_effect=[False, False, True]), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", side_effect=fake_low), \
                mock.patch.object(session_manager.time, "time", side_effect=[0.0, 300.0, 1600.0]), \
                contextlib.redirect_stdout(io.StringIO()):
            session_manager.keepalive_and_watchdog(ctx, valid_cfg(idle_timeout_min=5, max_cu_cap=50.0))
        self.assertIn("闲置 0m/5m", ctx.last_message)
        self.assertEqual(ctx.end_reason, "")

    def test_boot_probe_falls_back_to_cryo_service_log_and_dumps_rclone_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            content = root / "content"
            rclone_log = root / "rclone.log"
            content.mkdir()
            (content / ".boot_stage").write_text("wait_service", encoding="utf-8")
            (content / "cryo_service.log").write_text(
                "09:40:01 [h3-sync] bound /content/minimax-h3/h3/ComfyUI/output\n"
                "09:40:02 [h3-sync] restore core start\r09:40:03 [h3-sync] restore core done\n",
                encoding="utf-8",
            )
            probe = (
                remote_bootstrap.boot_probe_code(wait_sec=0)
                .replace("/content", str(content))
                .replace("/tmp/rclone.log", str(rclone_log))
                .replace("subprocess.run(['pgrep','-f','" + str(content) + "/bootstrap.sh'], capture_output=True).returncode == 0", "True")
            )
            r_run = subprocess.run(["python3", "-c", probe], text=True, capture_output=True, check=True)
            self.assertIn("BOOT_RUNNING stage=wait_service", r_run.stdout)
            self.assertIn("restore core done", r_run.stdout)

            # 存在 timeline.txt 时仍优先展示 timeline（不影响 DeepSeek 链路）
            (content / "res").mkdir()
            (content / "res" / "timeline.txt").write_text("stage-a\nstage-b\n", encoding="utf-8")
            r_tl = subprocess.run(["python3", "-c", probe], text=True, capture_output=True, check=True)
            self.assertIn("tl=stage-b", r_tl.stdout)

            # 失败诊断包含 /tmp/rclone.log 与 /content/h3_drive_sync.log
            (content / ".boot_rc").write_text("1", encoding="utf-8")
            rclone_log.write_text("NOTICE: drive rate limit 429\n", encoding="utf-8")
            (content / "h3_drive_sync.log").write_text("09:41:00 [h3-sync] restore media 1/10\n", encoding="utf-8")
            r_fail = subprocess.run(["python3", "-c", probe], text=True, capture_output=True, check=True)
            self.assertIn("BOOT_FAILED rc=1", r_fail.stdout)
            self.assertIn("drive rate limit 429", r_fail.stdout)
            self.assertIn("restore media 1/10", r_fail.stdout)


if __name__ == "__main__":
    unittest.main()
