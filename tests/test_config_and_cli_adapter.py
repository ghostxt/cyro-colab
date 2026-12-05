# -*- coding: utf-8 -*-
"""cryo_colab.config 与 cryo_colab.colab_cli 的单元测试。

拆分后按模块 patch（config._assert_public_https / colab_cli.colab_bin），
所有网络（urllib/socket.getaddrinfo）与子进程（colab/ssh）均使用 mock 隔离，
不下载任何模型权重，也不创建真实 Colab 实例。
"""
from __future__ import annotations

import contextlib
import io
import json
import socket
import subprocess
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import cryo_colab
from cryo_colab import colab_cli, config
from tests._helpers import BlockingStream, CryoTestCase, FakeProc, popen_factory, valid_cfg

REPO_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_ADDRS = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


def fake_colab():
    """统一让 colab_cli.colab_bin 指向假路径；子进程调用仍由各用例 mock。"""
    return mock.patch.object(colab_cli, "colab_bin", return_value="/bin/colab")


def quiet_stdout():
    return contextlib.redirect_stdout(io.StringIO())


class DefaultAppsTests(CryoTestCase):
    def test_default_apps_keys(self):
        self.assertEqual(list(config.DEFAULT_APPS.keys()), ["deepseek", "qwen2.5-7b-l4"])

    def test_deepseek_and_qwen_l4_configs(self):
        ds = config.DEFAULT_APPS["deepseek"]
        self.assertEqual((ds["gpu"], ds["mount_drive"], "/content/res" in ds["init_build_cmd"]), ("G4", False, True))
        self.assertIn("CTX=524288", ds["start_cmd"])
        self.assertEqual((ds["cache_models_to_drive"], ds["cache_paths"], ds["ready_timeout_sec"]), (False, [], 1200))
        qwen = config.DEFAULT_APPS["qwen2.5-7b-l4"]
        self.assertEqual((qwen["gpu"], qwen["mount_drive"], qwen["init_build_cmd"]), ("L4", True, "__LLAMACPP_SETUP__"))
        self.assertTrue(qwen["cache_models_to_drive"])

    def test_defaults_contain_no_wrong_external_commands(self):
        text = json.dumps(config.DEFAULT_APPS)
        for wrong in ("colab install", "llama-cuda.tar.gz", "colab auth"):
            self.assertNotIn(wrong, text)

    def test_default_expose_modes_match_service_kind(self):
        self.assertEqual((config.DEFAULT_APPS["deepseek"]["expose_mode"], config.DEFAULT_APPS["deepseek"]["gpu"]), ("local", "G4"))
        self.assertEqual((config.DEFAULT_APPS["qwen2.5-7b-l4"]["expose_mode"], config.DEFAULT_APPS["qwen2.5-7b-l4"]["gpu"]), ("local", "L4"))

    def test_every_default_app_normalizes(self):
        self.allow_public_https()
        for name, cfg in config.DEFAULT_APPS.items():
            normalized = config.normalize_cfg(cfg)
            self.assertIn(normalized["gpu"], config.VALID_GPUS, name)
            self.assertTrue(normalized["work_dir"].startswith("/content"), name)
            self.assertEqual(normalized["expose_mode"], cfg["expose_mode"], name)
            self.assertEqual(normalized["mount_drive"], cfg["mount_drive"], name)


class ExposeModeTests(CryoTestCase):
    def test_valid_modes_constant_and_defaults(self):
        self.assertEqual(config.VALID_EXPOSE_MODES, {"local", "trycloudflare"})
        self.assertEqual(config.normalize_expose_mode(""), "local")
        self.assertEqual(config.normalize_expose_mode(None), "local")

    def test_normalize_expose_mode_is_case_insensitive(self):
        for raw, expected in ((" Local ", "local"), ("TRYCLOUDFLARE", "trycloudflare"), ("tryCloudflare", "trycloudflare")):
            self.assertEqual(config.normalize_expose_mode(raw), expected, raw)

    def test_normalize_expose_mode_rejects_unknown_values(self):
        for raw in ("gradio", "ngrok", "public", "local trycloudflare"):
            with self.assertRaises(ValueError, msg=raw):
                config.normalize_expose_mode(raw)

    def test_normalize_cfg_infers_expose_mode_from_start_cmd(self):
        self.allow_public_https()
        cases = (
            ("exec llama-server -m /content/llm/model.gguf", "local"),
            ("python3 -m vllm serve Qwen/Qwen3.8-27B", "local"),
            ("python3 /content/ComfyUI/main.py --port 8188", "trycloudflare"),
            ("python3 webui.py --listen", "trycloudflare"),
            ("python3 app.py --server-port 7860", "trycloudflare"),
            ("python3 launch.py", "trycloudflare"),
            ("python3 server.py --port 9999", "local"),
        )
        for start_cmd, expected in cases:
            inferred = config.normalize_cfg(valid_cfg(expose_mode=None, start_cmd=start_cmd))["expose_mode"]
            self.assertEqual(inferred, expected, start_cmd)

    def test_normalize_cfg_honours_explicit_expose_mode(self):
        self.allow_public_https()
        api_cfg = valid_cfg(start_cmd="exec llama-server -m model.gguf", expose_mode=" TryCloudflare ")
        self.assertEqual(config.normalize_cfg(api_cfg)["expose_mode"], "trycloudflare")
        self.assertEqual(config.normalize_cfg(valid_cfg(expose_mode="LOCAL"))["expose_mode"], "local")
        self.assertEqual(config.normalize_cfg(valid_cfg())["expose_mode"], "local")
        blank = valid_cfg(expose_mode="", start_cmd="python3 main.py --port 8188")
        self.assertEqual(config.normalize_cfg(blank)["expose_mode"], "trycloudflare")
        with self.assertRaises(ValueError):
            config.normalize_cfg(valid_cfg(expose_mode="ngrok"))


class ValidationTests(CryoTestCase):
    def test_app_name_rules(self):
        for name in ("a", "A", "demo-1", "my.app_1", "x" * 64, "  padded  "):
            self.assertEqual(config.validate_app_name(name), name.strip())
        for name in ("", "-dash", ".dot", "a" * 65, "a..b", "名字", "a b", "a/b"):
            with self.assertRaises(ValueError, msg=name):
                config.validate_app_name(name)

    def test_normalize_gpu_and_port(self):
        for raw, expected in (("l4", "L4"), (" T4 ", "T4"), ("a100", "A100"), ("H100", "H100"), ("G4", "G4")):
            self.assertEqual(config.normalize_gpu(raw), expected)
        self.assertEqual(config.normalize_gpu(""), "L4")
        for raw in ("P100", "A10G", "L40"):
            with self.assertRaises(ValueError, msg=raw):
                config.normalize_gpu(raw)
        self.assertEqual((config._port(None, 8188), config._port("8081", 8188)), (8188, 8081))
        for value in (0, 65536, "abc"):
            with self.assertRaises(ValueError, msg=str(value)):
                config._port(value, 8188)

    def test_normalize_cfg_defaults_and_overrides(self):
        self.allow_public_https()
        cfg = config.normalize_cfg({
            "gpu": "t4",
            "remote_port": "8081",
            "work_dir": "/content/x/",
            "aria2_models": ["https://example.com/a.safetensors?download=true|/content/x/models/|a.safetensors"],
            "start_cmd": "python3 app.py",
        })
        self.assertEqual(cfg["gpu"], "T4")
        self.assertEqual((cfg["remote_port"], cfg["local_port"]), (8081, 8081))
        self.assertEqual((cfg["idle_timeout_min"], cfg["max_cu_cap"]), (20, 5.0))
        self.assertEqual(cfg["work_dir"], "/content/x")
        self.assertEqual(cfg["always_cmd"], "true")
        self.assertEqual(cfg["init_build_cmd"], "mkdir -p /content/x")
        self.assertEqual(cfg["expose_mode"], "trycloudflare")
        self.assertEqual(
            cfg["aria2_models"],
            ["https://example.com/a.safetensors?download=true|/content/x/models|a.safetensors"],
        )
        self.assertEqual(config.normalize_cfg(valid_cfg(idle_timeout_min=0))["idle_timeout_min"], 1)
        self.assertEqual(config.normalize_cfg(valid_cfg(gpu="A100"), gpu="h100")["gpu"], "H100")

    def test_normalize_cfg_rejects_bad_inputs(self):
        self.allow_public_https()
        for work in ("/home/user/app", "/content/../etc", "/content", "relative/path"):
            with self.assertRaises(ValueError, msg=work):
                config.normalize_cfg(valid_cfg(work_dir=work))
        for item in ("https://example.com/a.bin|/content/demo", "https://example.com/a.bin|/tmp|a.bin",
                     "https://example.com/a.bin|/content/demo|.."):
            with self.assertRaises(ValueError, msg=item):
                config.normalize_cfg(valid_cfg(aria2_models=[item]))
        for overrides in ({"remote_port": 0}, {"local_port": 70000}, {"max_cu_cap": 0}, {"start_cmd": "   "}):
            with self.assertRaises(ValueError, msg=str(overrides)):
                config.normalize_cfg(valid_cfg(**overrides))
        with self.assertRaises(ValueError):
            config.normalize_cfg("not a dict")

    def test_atomic_write_json_creates_parent_and_cleans_tmp(self):
        path = self.config_dir / "nested" / "apps.json"
        config._atomic_write_json(path, {"a": "中文"})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"a": "中文"})
        self.assertEqual(list(path.parent.glob(".apps_*")), [])
        config._atomic_write_json(path, {"a": 2})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"a": 2})
        with mock.patch.object(config.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                config._atomic_write_json(self.config_path, {"a": 1})
        self.assertFalse(self.config_path.exists())
        self.assertEqual(list(self.config_dir.glob(".apps_*")), [])

    def test_load_and_save_apps_roundtrip(self):
        self.assertEqual(config.load_apps(), config.DEFAULT_APPS)
        self.assertTrue(self.config_path.exists())
        config.save_apps({"demo": {"gpu": "L4"}})
        self.assertEqual(config.load_apps(), {"demo": {"gpu": "L4"}})
        self.config_path.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            config.load_apps()

    def test_die_prints_stderr_and_exits(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                config._die("boom", 2)
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("boom", stderr.getvalue())


class PublicHttpsTests(CryoTestCase):
    def test_rejects_non_https_and_empty_host(self):
        for url in ("http://example.com/a", "ftp://example.com/a", "https://", "not-a-url"):
            with self.assertRaises(ValueError, msg=url):
                config._assert_public_https(url)

    def test_rejects_localhost_local_metadata_and_private_literals(self):
        for url in ("https://localhost/a", "https://foo.local/a",
                    "https://metadata.google.internal/computeMetadata/v1/", "https://127.0.0.1/x",
                    "https://10.1.2.3/x", "https://192.168.1.1/x", "https://169.254.169.254/x",
                    "https://[::1]/x", "https://[fd00::1]/x"):
            with self.assertRaises(ValueError, msg=url):
                config._assert_public_https(url)

    def test_domain_resolution_and_literal_must_be_public(self):
        with mock.patch("socket.getaddrinfo", return_value=PUBLIC_ADDRS):
            config._assert_public_https("https://8.8.8.8/x")
            config._assert_public_https("https://example.com/x")
        private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))]
        with mock.patch("socket.getaddrinfo", return_value=private):
            with self.assertRaises(ValueError):
                config._assert_public_https("https://example.com/x")

    def test_safe_redirect_validates_each_hop(self):
        handler = config._SafeRedirect()
        req = urllib.request.Request("https://example.com/a")
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://example.com/b")
        with mock.patch("socket.getaddrinfo", return_value=PUBLIC_ADDRS):
            redirected = handler.redirect_request(req, None, 302, "Found", {}, "https://example.com/b")
        self.assertIsInstance(redirected, urllib.request.Request)
        self.assertEqual(redirected.full_url, "https://example.com/b")


class ColabCliAdapterTests(CryoTestCase):
    def test_colab_bin_found_and_missing(self):
        with mock.patch("shutil.which", return_value="/usr/local/bin/colab"):
            self.assertEqual(colab_cli.colab_bin(), "/usr/local/bin/colab")
        with mock.patch("shutil.which", return_value=None), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                colab_cli.colab_bin()
        self.assertEqual(caught.exception.code, 1)

    def test_run_stream_success_and_failure(self):
        factory, calls = popen_factory([FakeProc(["ok\n"], 0)])
        with fake_colab(), mock.patch("subprocess.Popen", new=factory), quiet_stdout():
            colab_cli.run_stream(["sessions"], timeout=30)
        self.assertEqual(calls[0][0], ["/bin/colab", "sessions"])
        with fake_colab(), mock.patch("subprocess.Popen", new=popen_factory([FakeProc(["boom\n"], 3)])[0]), quiet_stdout():
            with self.assertRaises(RuntimeError):
                colab_cli.run_stream(["new"])

    def test_run_stream_timeout_raises(self):
        hung = FakeProc([], 0)
        hung.stdout = BlockingStream()
        with fake_colab(), mock.patch("subprocess.Popen", new=popen_factory([hung])[0]), quiet_stdout(), \
                self.assertRaises(RuntimeError):
            colab_cli.run_stream(["exec"], timeout=0.2)
        self.assertTrue(hung.killed)

    def test_run_visible_returns_codes(self):
        with fake_colab(), mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 7)), quiet_stdout():
            self.assertEqual(colab_cli.run_visible(["drivemount"], timeout=10), 7)
        expired = subprocess.TimeoutExpired("colab", 10)
        with fake_colab(), mock.patch("subprocess.run", side_effect=expired), quiet_stdout():
            self.assertEqual(colab_cli.run_visible(["drivemount"], timeout=10), colab_cli.TIMEOUT_EXIT)

    def test_capture_colab_passes_stdin_and_timeout(self):
        proc = subprocess.CompletedProcess([], 0, stdout="stdout", stderr="stderr")
        with fake_colab(), mock.patch("subprocess.run", return_value=proc) as run:
            code, out = colab_cli.capture_colab(
                ["exec", "-s", "demo", "--timeout", "45"], input_text="print('x')", timeout=120)
        self.assertEqual((code, out), (0, "stdoutstderr"))
        self.assertEqual(run.call_args[0][0][0], "/bin/colab")
        self.assertEqual(run.call_args.kwargs["input"], "print('x')")
        self.assertEqual(run.call_args.kwargs["timeout"], 120)
        self.assertEqual(run.call_args.kwargs["env"]["REQUEST_TIMEOUT"], "90")
        self.assertTrue(run.call_args.kwargs["text"])
        self.assertTrue(run.call_args.kwargs["capture_output"])

    def test_capture_colab_timeout_and_oserror(self):
        expired = subprocess.TimeoutExpired("colab", 45)
        with fake_colab(), mock.patch("subprocess.run", side_effect=expired):
            code, out = colab_cli.capture_colab(["exec"], timeout=45)
        self.assertEqual(code, colab_cli.TIMEOUT_EXIT)
        self.assertIn("[TIMEOUT]", out)
        with fake_colab(), mock.patch("subprocess.run", side_effect=OSError("no exec")):
            code, out = colab_cli.capture_colab(["usage"])
        self.assertEqual(code, colab_cli.OS_ERROR_EXIT)
        self.assertIn("[ERROR]", out)
        self.assertEqual((colab_cli.TIMEOUT_EXIT, colab_cli.OS_ERROR_EXIT), (124, 127))

    def test_parse_active_sessions_excludes_banner_and_ansi(self):
        output = "\n".join([
            "[colab] No active sessions found on server.",
            "[train-a] https://colab.research.google.com/x | Hardware: T4 | CUDA",
            "[my.app_1] endpoint | Hardware: L4",
            "[?25l progress noise",
            "[broken?] endpoint | Hardware: A100",
        ])
        self.assertEqual(colab_cli.parse_active_sessions(output), ["train-a", "my.app_1"])

    def test_session_alive_is_exact_not_substring(self):
        sessions = (0, "[train] endpoint | Hardware: T4\n")
        with mock.patch.object(colab_cli, "capture_colab", return_value=sessions):
            self.assertTrue(colab_cli.session_alive("train"))
            self.assertFalse(colab_cli.session_alive("tra"))
            self.assertFalse(colab_cli.session_alive("train-a"))
        with mock.patch.object(colab_cli, "capture_colab", return_value=(1, "")):
            self.assertFalse(colab_cli.session_alive("train"))

    def test_parse_usage(self):
        parsed = colab_cli.parse_usage("Current balance: 12.50\nUsage rate: 1.07/hr\nActive assignments: 0")
        self.assertEqual((parsed["balance"], parsed["rate"]), (12.5, 1.07))
        negative = colab_cli.parse_usage("Current balance: -2.50")
        self.assertEqual((negative["balance"], negative["rate"]), (-2.5, None))
        empty = colab_cli.parse_usage("")
        self.assertEqual((empty["balance"], empty["rate"], empty["raw"]), (None, None, ""))


class PackageContractTests(unittest.TestCase):
    def test_config_path_defaults_to_repository_root_apps_json(self):
        self.assertEqual(config.CONFIG_PATH, REPO_ROOT / "apps.json")

    def test_package_aggregates_config_and_colab_cli_exports(self):
        self.assertIs(cryo_colab.config, config)
        for name in ("DEFAULT_APPS", "CONFIG_PATH", "VALID_GPUS", "normalize_cfg", "_assert_public_https",
                     "VALID_EXPOSE_MODES", "normalize_expose_mode"):
            self.assertIs(getattr(cryo_colab, name), getattr(config, name), name)
            self.assertIn(name, cryo_colab.__all__, name)
        self.assertIs(cryo_colab.colab_cli, colab_cli)
        for name in ("colab_bin", "run_stream", "capture_colab", "parse_usage"):
            self.assertIs(getattr(cryo_colab, name), getattr(colab_cli, name), name)

    def test_optional_downstream_modules_are_safe_imports(self):
        for name in ("notebook_parser", "remote_bootstrap", "session_manager", "web_console", "cli"):
            self.assertTrue(hasattr(cryo_colab, name), name)

    def test_all_exported_names_resolve(self):
        for name in cryo_colab.__all__:
            self.assertTrue(hasattr(cryo_colab, name), name)

    def test_modified_sources_stay_within_line_budget(self):
        for relative in ("cryo_colab/config.py", "cryo_colab/__init__.py",
                         "tests/_helpers.py", "tests/test_config_and_cli_adapter.py"):
            lines = (REPO_ROOT / relative).read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 350, relative)


if __name__ == "__main__":
    unittest.main()
