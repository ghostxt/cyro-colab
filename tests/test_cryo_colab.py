# -*- coding: utf-8 -*-
"""CryoColab 薄入口、模块化源码结构与 plan.md 一致性测试。

本文件只做导入、属性代理与静态文本检查；所有外部命令仍由其他按模块拆分的测试
用 unittest.mock 隔离，不下载模型、不创建真实 Colab/SSH 子进程。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import tomllib
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import CryoColab
import cryo_colab
from cryo_colab import cli, colab_cli, config, notebook_parser, remote_bootstrap, session_manager, web_console
from tests._helpers import valid_cfg

REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_SYMBOLS = {
    "__init__": ("__all__",),
    "config": (
        "CONFIG_PATH", "CONFIG_LOCK", "DEFAULT_APPS", "_atomic_write_json", "load_apps", "save_apps",
        "validate_app_name", "normalize_gpu", "VALID_EXPOSE_MODES", "normalize_expose_mode",
        "_infer_expose_mode", "_port", "_assert_public_https", "_SafeRedirect", "normalize_cfg",
        "migrate_apps", "_default_config_path", "COLAB_RESERVED_PORTS",
    ),
    "colab_cli": (
        "colab_bin", "run_stream", "run_visible", "capture_colab", "parse_active_sessions", "session_alive",
        "parse_usage", "cached_capture", "invalidate_snapshots",
    ),
    "notebook_parser": (
        "fetch_notebook", "_split_chain", "_shell_line", "_extract_dl_entry", "_extract_hf_entry",
        "parse_ipynb_static", "parse_ipynb_llm",
    ),
    "remote_bootstrap": (
        "resolve_llamacpp_urls", "_llama_setup_lines", "_cloudflared_tunnel_lines",
        "_new_heredoc_tag", "generate_remote_bootstrap", "boot_probe_code", "BOOT_PROBE",
    ),
    "session_manager": (
        "SessionContext", "SESSION_LOCK", "SESSION_REGISTRY", "STOP_ALL", "get_or_create_context", "ssh_identity",
        "port_free", "terminate_tunnel", "spawn_ssh_tunnel", "safe_stop_session", "stop_everything",
        "extract_trycloudflare_url", "update_access_url", "_ensure_running", "keepalive_and_watchdog",
        "launch_app", "request_stop",
    ),
    "bootstrap_runner": ("run",),
    "drive_mount": ("DriveMount", "begin", "finish", "get", "clear_all", "ensure_drive_mounted", "mount_phase", "verify_mounted", "AUTH_URL_RE"),
    "web_page": ("PAGE",),
    "user_store": ("AUTH_DB_PATH", "ensure_initialized", "create_user", "authenticate", "issue_session", "verify_session", "record_cu_delta"),
    "auth_web": ("COOKIE_NAME", "authenticate_request", "require_auth", "api_login", "api_change_password", "api_list_users"),
    "auth_page": ("render_login_page", "render_auth_overlay"),
    "web_console": ("HAVE_WEB_DEPS", "CRYO_TOKEN", "LOCAL_HOSTS", "LOCAL_ORIGINS", "HTTPException", "Request", "HTMLResponse",
                    "ImportReq", "_guard", "PAGE", "app", "web_ui", "api_status", "_endpoint_payload", "api_import", "api_start", "api_stop", "serve"),
    "cli": ("cli_import", "cli_passwd", "cli_users", "main"),
}


class ThinEntryTestCase(unittest.TestCase):
    def setUp(self):
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False

    def tearDown(self):
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False


class ReExportTests(ThinEntryTestCase):
    def test_reexports_all_package_symbols(self):
        self.assertEqual(list(CryoColab.__all__), list(cryo_colab.__all__))
        for name in cryo_colab.__all__:
            self.assertIs(getattr(CryoColab, name), getattr(cryo_colab, name), name)

    def test_module_uses_proxy_and_is_shorter_than_80_lines(self):
        source = (REPO_ROOT / "CryoColab.py").read_text(encoding="utf-8")
        self.assertLess(len(source.splitlines()), 80)
        self.assertTrue(issubclass(type(CryoColab), types.ModuleType))
        self.assertEqual(type(CryoColab).__name__, "_ThinEntryModule")
        self.assertIn("cryo_colab.cli.main()", source)

    def test_function_symbols_keep_defining_module(self):
        for name in ("main", "launch_app", "fetch_notebook", "generate_remote_bootstrap", "normalize_cfg"):
            self.assertTrue(getattr(CryoColab, name).__module__.startswith("cryo_colab."), name)

    def test_legacy_private_patch_targets_available(self):
        for name in ("_STOPPING", "_lifespan", "_thread_launch", "_ensure_running", "_split_chain",
                     "_llama_setup_lines", "_guard", "_die", "_port"):
            self.assertTrue(hasattr(CryoColab, name), name)


class PatchPassthroughTests(ThinEntryTestCase):
    def test_patch_launch_app_reaches_session_manager(self):
        original = session_manager.launch_app
        with mock.patch.object(CryoColab, "launch_app", return_value="ok") as fake:
            self.assertIs(session_manager.launch_app, fake)
            self.assertEqual(CryoColab.launch_app("demo"), "ok")
        self.assertIs(session_manager.launch_app, original)

    def test_patch_guard_reaches_config_used_by_parser(self):
        with mock.patch.object(CryoColab, "_assert_public_https") as fake:
            self.assertIs(config._assert_public_https, fake)
            self.assertIs(notebook_parser.config._assert_public_https, fake)

    def test_patch_capture_colab_reaches_session_alive(self):
        reply = (0, "[demo] endpoint | Hardware: L4\n")
        with mock.patch.object(CryoColab, "capture_colab", return_value=reply) as fake:
            self.assertTrue(CryoColab.session_alive("demo"))
        fake.assert_called_once_with(["sessions"], timeout=60)

    def test_patch_web_token_is_seen_by_guard(self):
        request = SimpleNamespace(headers={"host": "127.0.0.1:9000", "x-cryo-token": "temp-token"})
        with mock.patch.object(CryoColab, "CRYO_TOKEN", "temp-token"):
            self.assertEqual((web_console.CRYO_TOKEN, CryoColab._guard(request, True)), ("temp-token", None))

    def test_patch_registry_and_stop_flags_roundtrip(self):
        registry = {"demo": object()}
        with mock.patch.object(CryoColab, "SESSION_REGISTRY", registry):
            self.assertIs(session_manager.SESSION_REGISTRY, registry)
        with mock.patch.object(CryoColab, "_STOPPING", True):
            self.assertIs(session_manager._STOPPING, True)
        self.assertIs(session_manager._STOPPING, False)

    def test_legacy_stdlib_aliases_point_at_owner_modules(self):
        self.assertIs(CryoColab.time, session_manager.time)
        self.assertIs(CryoColab.Path, config.Path)
        self.assertIs(CryoColab.secrets, remote_bootstrap.secrets)


class ThinEntryCliTests(ThinEntryTestCase):
    def test_main_dispatches_up_and_down_through_patched_entry(self):
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "up", "demo"]), \
                mock.patch.object(CryoColab, "launch_app") as up:
            CryoColab.main()
        up.assert_called_once_with("demo")
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "down", "demo"]), \
                mock.patch.object(CryoColab, "request_stop") as down:
            CryoColab.main()
        down.assert_called_once_with("demo")
    def test_main_defaults_to_web(self):
        with mock.patch.object(cli.sys, "argv", []), mock.patch.object(CryoColab, "serve") as serve:
            CryoColab.main()
        serve.assert_called_once_with(0)

    def test_main_web_accepts_port(self):
        argv = ["CryoColab.py", "web", "19443"]
        with mock.patch.object(cli.sys, "argv", argv), mock.patch.object(CryoColab, "serve") as serve:
            CryoColab.main()
        serve.assert_called_once_with(19443)

    def test_cli_import_uses_patched_parser_and_config(self):
        cfg = valid_cfg()
        with mock.patch.object(CryoColab, "fetch_notebook", return_value={"cells": []}), \
                mock.patch.object(CryoColab, "parse_ipynb_static", return_value=cfg), \
                mock.patch.object(CryoColab, "load_apps", return_value={}), \
                mock.patch.object(CryoColab, "save_apps") as save, \
                contextlib.redirect_stdout(io.StringIO()):
            CryoColab.cli_import("demo", "https://example.com/x.ipynb", "L4")
        save.assert_called_once_with({"demo": cfg})

    def test_main_usage_error_exits_two(self):
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "bogus"]), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                CryoColab.main()
        self.assertEqual(caught.exception.code, 2)


class SourceStructureTests(unittest.TestCase):
    def test_package_module_files_exist(self):
        for name in MODULE_SYMBOLS:
            self.assertTrue((REPO_ROOT / "cryo_colab" / (name + ".py")).is_file(), name)

    def test_source_line_budgets(self):
        self.assertLess(len((REPO_ROOT / "CryoColab.py").read_text(encoding="utf-8").splitlines()), 80)
        for path in sorted((REPO_ROOT / "cryo_colab").glob("*.py")):
            self.assertLessEqual(len(path.read_text(encoding="utf-8").splitlines()), 350, path.name)
        for path in sorted((REPO_ROOT / "tests").glob("*.py")):
            self.assertLessEqual(len(path.read_text(encoding="utf-8").splitlines()), 350, path.name)
        for path in (p for p in sorted(REPO_ROOT.rglob("*.py")) if not any(k.startswith(".") for k in p.relative_to(REPO_ROOT).parts)):
            self.assertLess(len(path.read_text(encoding="utf-8").splitlines()), 400, str(path))

    def test_required_module_symbols(self):
        for module_name, symbols in MODULE_SYMBOLS.items():
            module = importlib.import_module("cryo_colab." + module_name)
            for symbol in symbols:
                self.assertTrue(hasattr(module, symbol), module_name + "." + symbol)

    def test_pyproject_declares_cli_script_and_package(self):
        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["scripts"]["cryo-colab"], "cryo_colab.cli:main")
        self.assertEqual(data["tool"]["setuptools"]["packages"], ["cryo_colab"])
        self.assertEqual(("CryoColab" in data["tool"]["setuptools"]["py-modules"], data["project"]["readme"]),
                         (True, "plan.md"))


class ExposeModeContractTests(unittest.TestCase):
    """跨模块校验默认应用、模式归一化与 cloudflared 引导脚本的契约。"""

    def test_boot_probe_surfaces_remote_build_logs(self):
        probe = session_manager.BOOT_PROBE
        for token in ("BOOT_OK", "BOOT_FAILED", "/content/res/build.txt", "/content/res/build_cmake.log",
                      "/content/boot.log", "BOOT_RUNNING", "/content/.boot_stage"):
            self.assertIn(token, probe)
        compile(probe, "<boot_probe>", "exec")

    def test_trim_keeps_head_and_tail(self):
        self.assertEqual(session_manager._trim(" short "), "short")
        long_text = "A" * 500 + "B" * 500
        trimmed = session_manager._trim(long_text)
        self.assertEqual((len(trimmed) <= 700, trimmed[:1], trimmed[-1:], "..." in trimmed), (True, "A", "B", True))

    def test_default_apps_and_normalizer(self):
        self.assertEqual(list(config.DEFAULT_APPS.keys()), ["deepseek", "qwen2.5-7b-l4"])
        self.assertEqual(config.DEFAULT_APPS["deepseek"]["expose_mode"], "local")
        self.assertEqual((config.DEFAULT_APPS["qwen2.5-7b-l4"]["gpu"], config.DEFAULT_APPS["deepseek"]["mount_drive"]),
                         ("L4", False))
        self.assertEqual(config.VALID_EXPOSE_MODES, {"local", "trycloudflare"})
        self.assertEqual(config.normalize_expose_mode(" TRYCloudflare "), "trycloudflare")
        with self.assertRaises(ValueError):
            config.normalize_expose_mode("ngrok")

    def test_bootstrap_adds_cloudflared_only_for_trycloudflare(self):
        with mock.patch.object(config, "_assert_public_https"):
            script = remote_bootstrap.generate_remote_bootstrap(
                "demo", valid_cfg(expose_mode="trycloudflare"))
            local = remote_bootstrap.generate_remote_bootstrap("demo", valid_cfg(expose_mode="local"))
        for token in ("cloudflared tunnel --no-autoupdate --url", "/content/cryo_tunnel.log",
                      "/content/.public_url", "TUNNEL_PENDING"):
            self.assertIn(token, script)
        self.assertNotIn("cloudflared", local)


class PlanDocumentationTests(unittest.TestCase):
    """校验 plan.md 与模块化实现、已核实命令保持一致。"""

    def plan_text(self):
        return (REPO_ROOT / "plan.md").read_text(encoding="utf-8")

    def bash_blocks(self, text):
        return re.findall(r"^```bash\n(.*?)\n```$", text, flags=re.MULTILINE | re.DOTALL)

    def test_plan_embeds_current_entry_verbatim(self):
        matched = re.search(
            r"<!-- BEGIN-EMBEDDED-CRYOCOLAB-PY -->\n```python\n(.*?)\n```\n"
            r"<!-- END-EMBEDDED-CRYOCOLAB-PY -->",
            self.plan_text(),
            flags=re.DOTALL,
        )
        self.assertIsNotNone(matched, "plan.md 缺少嵌入代码标记/代码块")
        source = (REPO_ROOT / "CryoColab.py").read_text(encoding="utf-8")
        self.assertEqual(matched.group(1).rstrip("\n"), source.rstrip("\n"))

    def test_plan_embeds_current_pyproject_verbatim(self):
        matched = re.search(
            r"### 5\.3 pyproject\.toml\n\n```toml\n(.*?)\n```",
            self.plan_text(),
            flags=re.DOTALL,
        )
        self.assertIsNotNone(matched, "plan.md 缺少 pyproject.toml 代码块")
        expected = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertEqual(matched.group(1).rstrip("\n"), expected.rstrip("\n"))

    def test_plan_documents_modular_tree_and_responsibilities(self):
        text = self.plan_text()
        for item in (
            "pyproject.toml", "CryoColab.py", "cryo_colab/__init__.py", "cryo_colab/config.py",
            "cryo_colab/colab_cli.py", "cryo_colab/notebook_parser.py", "cryo_colab/remote_bootstrap.py",
            "cryo_colab/session_manager.py", "cryo_colab/web_console.py", "cryo_colab/cli.py",
            "DEFAULT_APPS", "colab_bin", "fetch_notebook", "generate_remote_bootstrap",
            "SessionContext", "HAVE_WEB_DEPS", "cli_import", "薄入口", "patch",
            "VALID_EXPOSE_MODES", "normalize_expose_mode", "extract_trycloudflare_url", "endpoints",
        ):
            self.assertIn(item, text, item)

    def test_plan_documents_pyproject_and_cli_web_usage(self):
        text = self.plan_text()
        for item in (
            '[project.scripts]', 'cryo-colab = "cryo_colab.cli:main"', "cryo-colab import",
            "cryo-colab up", "cryo-colab down", "cryo-colab web", "./CryoColab.py",
            "X-Cryo-Token", "127.0.0.1:9000",
        ):
            self.assertIn(item, text, item)

    def test_plan_bash_blocks_have_no_stale_commands(self):
        blocks = self.bash_blocks(self.plan_text())
        self.assertGreaterEqual(len(blocks), 2, "plan.md 应包含初始化与使用命令块")
        for block in blocks:
            for raw_line in block.splitlines():
                line = raw_line.strip()
                self.assertNotRegex(line, r"^colab\s+auth\b")
                self.assertNotIn("colab install", line)
                self.assertNotIn("llama-cuda.tar.gz", line)
                self.assertNotIn("minimax_h3_w4a8_pruned.safetensors", line)

    def test_plan_preserves_verified_facts_and_security_constraints(self):
        text = self.plan_text()
        for item in (
            "google-colab-cli", "0.7.5", "Python>=3.12", "隐藏子命令", "无会话", "oauth2",
            "id_ed25519", "ssh-keygen", "drivemount", "终端", "X-Cryo-Token", "CRYO_API_TOKEN",
            "hmac.compare_digest", "免费", "SSH", "python3 -m pip install",
            "minimax_h3_fl2va_pruned-w4a8_convrot_pruned.safetensors", "build.stamp", ".dl_stage",
            ".boot_done", "SessionContext", "keepalive_and_watchdog", "generate_remote_bootstrap",
            "colab usage", "Usage rate", "ProxyCommand", "ExitOnForwardFailure=yes",
            "没有 `colab` 可执行文件", "--proxy-mode", "自动新建", "session_alive",
            "Host", "Origin", "is_global", "20MB", "常量时间", "SSRF",
            "expose_mode", "trycloudflare", "cloudflared", "/content/cryo_tunnel.log",
            "/content/.public_url", "endpoints", "access_url", "public_url",
        ):
            self.assertIn(item, text, item)

    def test_plan_omits_wrong_model_and_latest_archive_url(self):
        text = self.plan_text()
        self.assertNotIn("minimax_h3_w4a8_pruned.safetensors", text)
        self.assertNotIn("releases/latest/download/llama-cuda.tar.gz", text)

    def test_plan_states_modular_layout_and_acceptance_commands(self):
        text = self.plan_text()
        for item in (
            "模块化", "cryo_colab/", "< 80 行", "≤ 350 行",
            'python3 -B -W error -m unittest discover -s tests -p "test_*.py" -v',
        ):
            self.assertIn(item, text, item)
        self.assertNotIn("# ==================== 模块 1", text)
        self.assertNotIn("from fastapi import FastAPI", text)

    def test_plan_documents_troubleshooting_and_attribution_matrix(self):
        text = self.plan_text()
        for item in (
            "[设计缺陷]", "[实现 Bug]", "[环境配置]", "[外部依赖限制]",
            "CACHE_CORRUPT_REBUILD", "SERVICE_EXITED", "LLAMA_LAYOUT_NOT_FOUND", "MODEL_MISSING_",
        ):
            self.assertIn(item, text, item)
        self.assertTrue((REPO_ROOT / "README.md").is_file(), "缺少 README.md")
        readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        for item in ("[设计缺陷]", "[实现 Bug]", "[环境配置]", "[外部依赖限制]", "cryo-colab",
                     "expose_mode", "trycloudflare", "endpoints"):
            self.assertIn(item, readme_text, item)


if __name__ == "__main__":
    unittest.main()
