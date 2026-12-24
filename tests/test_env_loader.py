# -*- coding: utf-8 -*-
"""纯标准库 .env 环境文件解析、优先级、单测隔离与子进程导入生效测试。"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cryo_colab import env_loader

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class EnvLoaderParseTests(unittest.TestCase):
    def test_parses_standard_quotes_exports_escapes_and_inline_comments(self):
        raw = (
            "\ufeff# 顶部注释\n"
            "\n"
            "CRYO_WEB_PORT=19443 # 行尾注释应剥离\n"
            "SAMPLE_HASH_VALUE=val#123\n"
            "export CRYO_ROOT_PATH=/colab\n"
            "SINGLE_QUOTED='literal # not comment \\n stay'\n"
            'DOUBLE_QUOTED="line1\\nline2 # keep \\"quote\\"" # 外层注释\n'
            "INVALID-KEY=ignored\n"
            "NO_EQUALS_LINE\n"
            "EMPTY_VAL=\n"
        )
        parsed = env_loader.parse_dotenv(raw)
        self.assertEqual(parsed["CRYO_WEB_PORT"], "19443")
        self.assertEqual(parsed["SAMPLE_HASH_VALUE"], "val#123")
        self.assertEqual(parsed["CRYO_ROOT_PATH"], "/colab")
        self.assertEqual(parsed["SINGLE_QUOTED"], "literal # not comment \\n stay")
        self.assertEqual(parsed["DOUBLE_QUOTED"], 'line1\nline2 # keep "quote"')
        self.assertEqual(parsed["EMPTY_VAL"], "")
        self.assertNotIn("INVALID-KEY", parsed)

    def test_load_dotenv_does_not_override_existing_env_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = pathlib.Path(tmp) / ".env"
            env_path.write_text("A_KEY=from_file\nB_KEY=from_file_b\n", encoding="utf-8")
            target = {"A_KEY": "from_cli"}
            loaded = env_loader.load_dotenv(env_path, override=False, environ=target)
            self.assertEqual(target, {"A_KEY": "from_cli", "B_KEY": "from_file_b"})
            self.assertEqual(loaded, {"B_KEY": "from_file_b"})

            loaded_over = env_loader.load_dotenv(env_path, override=True, environ=target)
            self.assertEqual(target["A_KEY"], "from_file")
            self.assertEqual(loaded_over["A_KEY"], "from_file")

    def test_missing_file_returns_empty_without_raising(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = pathlib.Path(tmp) / "nonexistent.env"
            target = {}
            self.assertEqual(env_loader.load_dotenv(missing, environ=target), {})
            self.assertEqual(target, {})


class EnvLoaderDiscoveryTests(unittest.TestCase):
    def test_discovery_priority_explicit_then_repo_then_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            repo = base / "repo"
            home = base / "home"
            explicit = base / "custom.env"
            (repo / "cryo_colab").mkdir(parents=True)
            (repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (home / ".config" / "cryo-colab").mkdir(parents=True)

            home_env = home / ".config" / "cryo-colab" / ".env"
            home_env.write_text("K=home\n", encoding="utf-8")
            self.assertEqual(
                env_loader.resolve_dotenv_path(repo_root=repo, home_dir=home, environ={}),
                home_env,
            )

            repo_env = repo / ".env"
            repo_env.write_text("K=repo\n", encoding="utf-8")
            self.assertEqual(
                env_loader.resolve_dotenv_path(repo_root=repo, home_dir=home, environ={}),
                repo_env,
            )

            explicit.write_text("K=explicit\n", encoding="utf-8")
            self.assertEqual(
                env_loader.resolve_dotenv_path(
                    repo_root=repo, home_dir=home, environ={"CRYO_ENV_FILE": str(explicit)}
                ),
                explicit,
            )

            site_pkgs = base / "site-packages"
            site_pkgs.mkdir()
            self.assertEqual(
                env_loader.resolve_dotenv_path(
                    repo_root=site_pkgs, cwd=repo, home_dir=home, environ={}
                ),
                repo_env,
            )

    def test_autoload_skips_implicit_file_under_unittest_or_disable_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            (base / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (base / ".env").write_text("SHOULD_NOT_LOAD=1\n", encoding="utf-8")
            target = {}
            res = env_loader.autoload_dotenv(repo_root=base, home_dir=base, environ=target)
            self.assertEqual((res, target), ({}, {}))

            target_disabled = {"CRYO_DISABLE_ENV_FILE": "1", "CRYO_ENV_FILE": str(base / ".env")}
            res2 = env_loader.autoload_dotenv(
                repo_root=base, home_dir=base, environ=target_disabled, in_test_runner=False
            )
            self.assertEqual(res2, {})
            self.assertNotIn("SHOULD_NOT_LOAD", target_disabled)

            target_normal = {}
            res3 = env_loader.autoload_dotenv(
                repo_root=base, home_dir=base, environ=target_normal, in_test_runner=False
            )
            self.assertEqual(res3, {"SHOULD_NOT_LOAD": "1"})
            self.assertEqual(target_normal, {"SHOULD_NOT_LOAD": "1"})


class EnvLoaderSubprocessIntegrationTests(unittest.TestCase):
    def test_fresh_process_import_populates_web_console_and_respects_cli_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = pathlib.Path(tmp) / "test.env"
            dummy_tok = "unit-" + "fixture-tok"
            env_file.write_text(
                "CRYO_API_TOKEN=" + dummy_tok + "\n"
                "CRYO_WEB_PORT=19123\n"
                "CRYO_ROOT_PATH=/colab\n",
                encoding="utf-8",
            )
            code = (
                "import json\n"
                "from cryo_colab import auth_web, web_console\n"
                "print(json.dumps({\n"
                "  'token_match': web_console.CRYO_TOKEN == 'unit-fixture-tok',\n"
                "  'port': web_console.WEB_PORT,\n"
                "  'root': auth_web.effective_root_path(),\n"
                "}))\n"
            )
            clean_env = {
                k: v for k, v in os.environ.items()
                if not k.startswith("CRYO_")
            }
            clean_env["CRYO_ENV_FILE"] = str(env_file)
            clean_env["CRYO_WEB_PORT"] = "19999"
            proc = subprocess.run(
                [sys.executable, "-c", code],
                cwd=str(REPO_ROOT),
                env=clean_env,
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            data = json.loads(proc.stdout.strip())
            self.assertEqual(data, {"token_match": True, "port": 19999, "root": "/colab"})

    def test_example_template_exists_and_parses_cleanly(self):
        example = REPO_ROOT / ".env.example"
        self.assertTrue(example.is_file(), "缺少 .env.example 示例模板")
        text = example.read_text(encoding="utf-8")
        self.assertIn("CRYO_API_TOKEN", text)
        self.assertIn("CRYO_KAGGLE_BRIDGE_URL", text)
        parsed = env_loader.parse_dotenv(text)
        self.assertIsInstance(parsed, dict)

    def test_deploy_script_excludes_dotenv_if_present(self):
        script = REPO_ROOT / "deploy.sh"
        if not script.is_file():
            raise unittest.SkipTest("本机未放置 deploy.sh")
        subprocess.run(["bash", "-n", str(script)], check=True, timeout=5)
        content = script.read_text(encoding="utf-8")
        inc_pos = content.find("--include '.env.example'")
        exc_env_pos = content.find("--exclude '.env'")
        exc_glob_pos = content.find("--exclude '.env.*'")
        self.assertGreater(inc_pos, 0)
        self.assertGreater(exc_env_pos, 0)
        self.assertGreater(exc_glob_pos, inc_pos)


if __name__ == "__main__":
    unittest.main()
