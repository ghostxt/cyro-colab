# -*- coding: utf-8 -*-
"""cryo_colab.notebook_parser 与 cryo_colab.remote_bootstrap 的单元测试。

安全校验统一 patch `config._assert_public_https`，网络 patch `urllib.request.urlopen` /
`build_opener`，heredoc 随机源 patch `secrets.token_hex`；不下载模型、不调用 colab/ssh 子进程。
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import tempfile
from pathlib import Path
from unittest import mock

from cryo_colab import config, notebook_parser, remote_bootstrap
from tests._helpers import CryoTestCase, FakeHTTPResponse, FakeOpener, valid_cfg


def notebook(*lines):
    return {"cells": [{"cell_type": "code", "source": [line + ("" if line.endswith("\n") else "\n")]} for line in lines]}


def assert_contains(testcase, text, expected_items):
    for item in expected_items:
        testcase.assertIn(item, text)


def llama_release(tag, *cudas):
    assets = [{"name": f"{prefix}llama-{tag}-bin-ubuntu-cuda-{cuda}-x64.tar.gz"}
              for cuda in cudas for prefix in ("", "cudart-")]
    return {"tag_name": tag, "assets": assets}


class FetchNotebookTests(CryoTestCase):
    def test_local_file_suffix_and_cwd_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, evil = Path(tmp, "root"), Path(tmp, "root_evil")
            root.mkdir(), evil.mkdir()
            Path(root, "demo.ipynb").write_text(json.dumps(notebook("!pip install x")), encoding="utf-8")
            Path(root, "app.json").write_text('{"gpu":"G4","start_cmd":"bash boot.sh"}', encoding="utf-8")
            Path(root, "empty.json").write_text("{}", encoding="utf-8")
            (evil / "demo.ipynb").write_text(json.dumps(notebook()), encoding="utf-8")
            with contextlib.chdir(root):
                self.assertIn("cells", notebook_parser.fetch_notebook("demo.ipynb"))
                for src in ("app.json", '{"gpu":"G4","start_cmd":"bash boot.sh"}', '{"deepseek-v4.1":{"gpu":"G4","start_cmd":"bash boot.sh"}}'):
                    self.assertEqual(notebook_parser.fetch_notebook(src)["gpu"], "G4")
                for source in ("empty.json", "missing.ipynb", str(evil / "demo.ipynb"), "../root_evil/demo.ipynb"):
                    with self.assertRaises(ValueError, msg=source):
                        notebook_parser.fetch_notebook(source)

    def test_remote_urls_rewrite_to_raw_and_validate_before_fetch(self):
        guard = self.allow_public_https()
        for source in ("https://github.com/org/repo/blob/main/demo.ipynb",
                       "https://colab.research.google.com/github/org/repo/blob/main/demo.ipynb"):
            opener = FakeOpener(notebook())
            with mock.patch("urllib.request.build_opener", return_value=opener):
                notebook_parser.fetch_notebook(source)
            guard.assert_called_with("https://raw.githubusercontent.com/org/repo/main/demo.ipynb")
            self.assertEqual((opener.timeouts, opener.requests[0].get_header("User-agent")), ([20], "CryoColab"))

    def test_remote_oversize_and_missing_cells_rejected(self):
        self.allow_public_https()
        with mock.patch("urllib.request.build_opener", return_value=FakeOpener(b"x" * 9)), \
                mock.patch.object(config, "NB_MAX_BYTES", 8), self.assertRaises(ValueError):
            notebook_parser.fetch_notebook("https://example.com/big.ipynb")
        with mock.patch("urllib.request.build_opener", return_value=FakeOpener({"notebook": {}})):
            with self.assertRaises(ValueError):
                notebook_parser.fetch_notebook("https://example.com/demo.ipynb")


class ShellParsingTests(CryoTestCase):
    def test_split_chain_and_shell_line(self):
        self.assertEqual(notebook_parser._split_chain('echo "a && b" && echo c; echo "d;e"'),
                         ['echo "a && b"', "echo c", 'echo "d;e"'])
        self.assertEqual(notebook_parser._split_chain("  a &&  && b ; "), ["a", "b"])
        self.assertEqual(notebook_parser._split_chain("# comment && x"), [])
        for raw, expected in (
            ("!pip install x", "python3 -m pip install x"), ("%pip install x", "python3 -m pip install x"),
            ("%cd /content/x", "cd /content/x"), ("%matplotlib inline", ""), ("  echo hi  ", "echo hi"),
        ):
            self.assertEqual(notebook_parser._shell_line(raw), expected, raw)

    def test_extract_dl_entry_flags_and_filenames(self):
        cases = (
            ("wget -O /content/models/a.pt https://example.com/a.pt", "https://example.com/a.pt|/content/models|a.pt"),
            ("wget https://example.com/b.pt -O /content/models/b.pt", "https://example.com/b.pt|/content/models|b.pt"),
            ('curl -L -o model.gguf "https://example.com/model.gguf?download=true"',
             "https://example.com/model.gguf?download=true|/content|model.gguf"),
            ("aria2c -d /content/dl -o x.safetensors https://example.com/x.safetensors",
             "https://example.com/x.safetensors|/content/dl|x.safetensors"),
            ("aria2c --dir=/content/dl --out=y.onnx https://example.com/y.onnx",
             "https://example.com/y.onnx|/content/dl|y.onnx"),
            ("wget -P models https://example.com/z.pt", "https://example.com/z.pt|/content/models|z.pt"),
            ("wget --output-dir=/content/models https://example.com/a.pt", "https://example.com/a.pt|/content|a.pt"),
            ("curl --output /content/models/b.pt https://example.com/b.pt",
             "https://example.com/b.pt|/content/models|b.pt"),
        )
        for line, expected in cases:
            self.assertEqual(notebook_parser._extract_dl_entry(line, "/content"), expected, line)
        self.assertIsNone(notebook_parser._extract_dl_entry("echo https://example.com/a.pt", "/content"))
        self.assertIsNone(notebook_parser._extract_dl_entry("wget https://example.com/a.txt", "/content"))

    def test_extract_hf_entry_order_independent(self):
        cases = (
            ("huggingface-cli download org/repo weights.bin --local-dir /content/hf",
             "https://huggingface.co/org/repo/resolve/main/weights.bin|/content/hf|weights.bin"),
            ("hf download --local-dir /content/hf2 --repo-type model org/repo2 w2.safetensors",
             "https://huggingface.co/org/repo2/resolve/main/w2.safetensors|/content/hf2|w2.safetensors"),
            ("hf download --local-dir=relative org/repo3 w3.gguf",
             "https://huggingface.co/org/repo3/resolve/main/w3.gguf|/content/relative|w3.gguf"),
        )
        for line, expected in cases:
            self.assertEqual(notebook_parser._extract_hf_entry(line, "/content"), expected, line)
        self.assertIsNone(notebook_parser._extract_hf_entry("huggingface-cli download org/repo", "/content"))
        self.assertIsNone(notebook_parser._extract_hf_entry("echo hi", "/content"))


class StaticParserTests(CryoTestCase):
    def test_full_notebook_extraction(self):
        self.allow_public_https()
        cfg = notebook_parser.parse_ipynb_static(notebook(
            "!pip install -r /content/ComfyUI/requirements.txt",
            "%cd /content/ComfyUI",
            "git clone --depth 1 https://github.com/comfyanonymous/ComfyUI /content/ComfyUI",
            "wget -O /content/ComfyUI/models/checkpoints/model.safetensors https://example.com/model.safetensors",
            "huggingface-cli download org/repo enc.safetensors --local-dir /content/ComfyUI/models/text_encoders",
            "apt-get install -y ffmpeg",
            "python main.py --port 8188",
        ), "l4")
        init = cfg["init_build_cmd"]
        self.assertIn("python3 -m pip install -r /content/ComfyUI/requirements.txt", init)
        self.assertIn("mkdir -p /content/ComfyUI && cd /content/ComfyUI", init)
        self.assertIn("git clone --depth 1", init)
        self.assertNotIn("colab install", init)
        self.assertEqual((cfg["work_dir"], cfg["always_cmd"]), ("/content/ComfyUI", "apt-get install -y ffmpeg"))
        self.assertEqual((cfg["remote_port"], cfg["local_port"], cfg["gpu"]), (8188, 8188, "L4"))
        self.assertEqual(cfg["aria2_models"], [
            "https://example.com/model.safetensors|/content/ComfyUI/models/checkpoints|model.safetensors",
            "https://huggingface.co/org/repo/resolve/main/enc.safetensors|/content/ComfyUI/models/text_encoders|enc.safetensors",
        ])
        self.assertEqual(cfg["start_cmd"], "cd /content/ComfyUI && python main.py --port 8188")

    def test_cd_compound_remainder_is_not_lost(self):
        self.allow_public_https()
        cfg = notebook_parser.parse_ipynb_static(notebook(
            "cd /content/proj && pip install -r requirements.txt",
            "cd /content/proj; wget -q https://example.com/w.gguf",
            'cd "/content/my app" && python3 main.py --port 9000',
        ))
        self.assertIn("python3 -m pip install -r requirements.txt", cfg["init_build_cmd"])
        self.assertIn("https://example.com/w.gguf|/content/proj|w.gguf", cfg["aria2_models"])
        self.assertEqual((cfg["work_dir"], cfg["remote_port"]), ("/content/my app", 9000))
        self.assertIn("'/content/my app'", cfg["start_cmd"])

    def test_pip_variants_defaults_tunnel_and_invalid_gpu(self):
        self.allow_public_https()
        cfg = notebook_parser.parse_ipynb_static(notebook(
            "%pip install -q torch", "pip3 install requests", "!python3 -m pip install --upgrade pip",
            "sudo apt-get install -y ffmpeg"))
        self.assertIn("python3 -m pip install -q torch", cfg["init_build_cmd"])
        self.assertIn("python3 -m pip install requests", cfg["init_build_cmd"])
        self.assertNotIn("colab install", cfg["init_build_cmd"])
        self.assertEqual(cfg["always_cmd"], "sudo apt-get install -y ffmpeg")
        cfg = notebook_parser.parse_ipynb_static(notebook("echo hello"))
        self.assertEqual((cfg["work_dir"], cfg["remote_port"], cfg["aria2_models"]), ("/content/app", 7860, []))
        self.assertIn("python3 main.py --port 7860", cfg["start_cmd"])
        cfg = notebook_parser.parse_ipynb_static(notebook("python3 main.py --fast"))
        self.assertEqual((cfg["remote_port"], "--port 8188" in cfg["start_cmd"]), (8188, True))
        cfg = notebook_parser.parse_ipynb_static(
            notebook("!cloudflared tunnel --url http://localhost:8188", "%matplotlib inline")
        )
        self.assertNotIn("cloudflared", json.dumps(cfg))
        self.assertEqual(cfg["aria2_models"], [])
        with self.assertRaises(ValueError):
            notebook_parser.parse_ipynb_static(notebook(), "P100")

    def test_expose_mode_follows_detected_service(self):
        self.allow_public_https()
        cases = {"llama-server -m /content/m.gguf": "local", "vllm serve org/model": "local",
                 "python3 main.py --port 8188": "trycloudflare", "python3 app.py": "trycloudflare",
                 "python3 webui.py --port 7860": "trycloudflare", "echo hello": "trycloudflare"}
        for line, expected in cases.items():
            self.assertEqual(notebook_parser.parse_ipynb_static(notebook(line))["expose_mode"], expected, line)
        direct = notebook_parser.parse_ipynb_static({"gpu": "G4", "start_cmd": "bash boot.sh", "remote_port": 18080}, "")
        self.assertEqual((direct["gpu"], direct["remote_port"], direct["expose_mode"]), ("G4", 18080, "local"))


class LlmParserTests(CryoTestCase):
    def test_without_api_key_falls_back_without_network(self):
        self.allow_public_https()
        self.patch_env(OPENAI_API_KEY="")
        with mock.patch("urllib.request.urlopen") as urlopen:
            cfg = notebook_parser.parse_ipynb_llm(notebook("python main.py --port 8000"), "L4")
        urlopen.assert_not_called()
        self.assertEqual(cfg["remote_port"], 8000)

    def test_llm_response_merged_and_exception_falls_back(self):
        self.allow_public_https()
        self.patch_env(OPENAI_API_KEY="test-key")
        payload = {"choices": [{"message": {"content": '```json\n{"remote_port": 9999, "local_port": 9999, '
                                                    '"start_cmd": "vllm serve org/model --port 9999"}\n```'}}]}
        with mock.patch("urllib.request.urlopen", return_value=FakeHTTPResponse(payload)):
            cfg = notebook_parser.parse_ipynb_llm(notebook("python main.py --port 8000"), "t4")
        self.assertEqual((cfg["remote_port"], cfg["gpu"]), (9999, "T4"))
        self.assertEqual((cfg["work_dir"], cfg["start_cmd"]), ("/content/app", "vllm serve org/model --port 9999"))
        self.assertEqual(cfg["expose_mode"], "local")
        with mock.patch("urllib.request.urlopen", side_effect=OSError("network down")), \
                contextlib.redirect_stdout(io.StringIO()):
            cfg = notebook_parser.parse_ipynb_llm(notebook("python main.py --port 8000"), "L4")
        self.assertEqual(cfg["remote_port"], 8000)
        self.assertIn("python main.py", cfg["start_cmd"])


class LlamaAssetTests(CryoTestCase):
    def _resolve(self, payload):
        with mock.patch("urllib.request.urlopen", return_value=FakeHTTPResponse(payload)):
            return remote_bootstrap.resolve_llamacpp_urls()

    def test_prefers_cuda_12_8_and_pairs_cudart(self):
        bin_url, cudart_url = self._resolve([llama_release("b12224", "12.4", "12.8")])
        base = "https://github.com/ggml-org/llama.cpp/releases/download/b12224/"
        self.assertEqual((bin_url, cudart_url), (base + "llama-b12224-bin-ubuntu-cuda-12.8-x64.tar.gz",
                                                 base + "cudart-llama-b12224-bin-ubuntu-cuda-12.8-x64.tar.gz"))

    def test_cross_release_selection_and_fallbacks(self):
        bin_url, cudart_url = self._resolve([llama_release("b13000", "12.4"), llama_release("b12999", "12.8")])
        assert_contains(self, bin_url, ("b12999", "cuda-12.8"))
        self.assertIn("cudart-llama-b12999", cudart_url)
        self.assertIn("cuda-12.4", self._resolve([llama_release("b12000", "12.4")])[0])
        with contextlib.redirect_stdout(io.StringIO()):
            bin_url, cudart_url = self._resolve(
                [{"tag_name": "b99999", "assets": [{"name": "llama-b99999-bin-ubuntu-cuda-12.8-x64.tar.gz"}]}]
            )
            self.assertIn("b12224", bin_url)
            self.assertIn("cudart-llama-b12224", cudart_url)
            with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
                bin_url, cudart_url = remote_bootstrap.resolve_llamacpp_urls()
        self.assertTrue(bin_url.endswith("llama-b12224-bin-ubuntu-cuda-12.8-x64.tar.gz"))
        self.assertTrue(cudart_url.endswith("cudart-llama-b12224-bin-ubuntu-cuda-12.8-x64.tar.gz"))

    def test_llama_setup_lines_discover_layout_and_export_env(self):
        with mock.patch.object(
            remote_bootstrap, "resolve_llamacpp_urls",
            return_value=("https://example.com/bin.tgz", "https://example.com/cudart.tgz"),
        ):
            script = "\n".join(remote_bootstrap._llama_setup_lines())
        assert_contains(self, script, (
            "tar -xzf /tmp/llama-bin.tar.gz -C /content/llm", "tar -xzf /tmp/llama-cudart.tar.gz -C /content/llm",
            "find /content/llm -type f -name llama-server", "find /content/llm -type f -name 'libcudart.so*'",
            "LLAMA_LAYOUT_NOT_FOUND", "> /content/llm/env.sh", "export LLAMA_BIN=%s", "LD_LIBRARY_PATH",
            "https://example.com/bin.tgz", "https://example.com/cudart.tgz",
        ))


class HeredocTests(CryoTestCase):
    def test_random_suffix_and_collision(self):
        body = "echo safe"
        tag = remote_bootstrap._new_heredoc_tag("CRYO_START_EOF", body)
        self.assertRegex(tag, r"^CRYO_START_EOF_[0-9a-f]{16}$")
        self.assertNotIn(tag, body)
        with mock.patch.object(remote_bootstrap.secrets, "token_hex", return_value="deadbeef"):
            with self.assertRaises(ValueError):
                remote_bootstrap._new_heredoc_tag("CRYO_START_EOF", "x CRYO_START_EOF_deadbeef y")


class BootstrapTests(CryoTestCase):
    def _generate(self, app_name="demo", cfg=None):
        self.allow_public_https()
        return remote_bootstrap.generate_remote_bootstrap(app_name, cfg or valid_cfg())

    def test_bootstrap_contains_staging_venv_atomic_cache_and_boot_marker(self):
        cfg = valid_cfg()
        script = self._generate(cfg=cfg)
        self.assertTrue(script.startswith("#!/bin/bash\nset -e\n"))
        assert_contains(self, script, (
            "rm -f /content/.boot_done", "mkdir -p /content/.dl_stage/0",
            "aria2c -i /tmp/cryo_models.txt -x 16 -s 16 -k 1M",
            "printf '%s\\n  dir=%s\\n  out=%s\\n' https://example.com/model.gguf "
            "/content/.dl_stage/0 model.gguf >> /tmp/cryo_models.txt",
            'python3 -m venv --system-site-packages "$VENV"', "VENV=/content/cryo-venv",
            "find /usr/local/lib/python3*/dist-packages \\( -type f -o -type l \\) -cnewer /tmp/cryo_pip_marker",
            "tar -I 'zstd -3'", "-T /tmp/cryo_new_pkgs.txt", '"$CACHE/workspace.tar.zst.tmp"',
            'mv -f "$CACHE/workspace.tar.zst.tmp" "$CACHE/workspace.tar.zst"',
            'printf \'%s\' "$STAMP" > "$CACHE/build.stamp"', 'wait "$DL_PID"',
            "mv -f /content/.dl_stage/0/model.gguf /content/demo/model.gguf", "MODEL_MISSING_0",
            'kill -0 "$SVC_PID"', "touch /content/.boot_done", "echo BOOTSTRAP_DONE",
        ))
        self.assertNotIn("colab install", script)
        normalized = config.normalize_cfg(cfg)
        expected = hashlib.sha256("|".join([
            normalized["work_dir"], normalized["init_build_cmd"], "\n".join(normalized["aria2_models"]),
            "\n".join(normalized["cache_paths"]), str(normalized["cache_models_to_drive"]),
        ]).encode("utf-8")).hexdigest()[:16]
        self.assertIn("STAMP=" + expected + "\n", script)

    def test_bootstrap_heredoc_always_cmd_and_weight_excludes(self):
        script = self._generate(cfg=valid_cfg(
            start_cmd="echo 'single quotes are fine' && exec app", always_cmd="apt-get install -y ffmpeg"))
        matches = re.findall(r"cat > /content/cryo_start\.sh << '(CRYO_START_EOF_[0-9a-f]+)'", script)
        self.assertEqual((len(matches), "\n" + matches[0] + "\n" in script), (1, True))
        assert_contains(self, script, ("echo 'single quotes are fine' && exec app", "apt-get install -y ffmpeg"))
        for pattern in ("*.safetensors", "*.gguf", "*.ckpt", "*.pth", "*.pt", "*.bin", "*.onnx"):
            self.assertIn("--exclude='%s'" % pattern, script)

    def test_qwen_setup_expansion_and_stamp_binding(self):
        self.allow_public_https()
        qwen_cfg = valid_cfg(work_dir="/content/llm", init_build_cmd="__LLAMACPP_SETUP__",
                             start_cmd="source /content/llm/env.sh && exec \"$LLAMA_BIN\" -m /content/llm/model.gguf")
        with mock.patch.object(remote_bootstrap, "resolve_llamacpp_urls",
                               return_value=("https://example.com/bin.tgz", "https://example.com/cudart.tgz")):
            qwen_script = remote_bootstrap.generate_remote_bootstrap("qwen3.8-27b", qwen_cfg)
            cfgs = [config.normalize_cfg(dict(qwen_cfg, init_build_cmd=v)) for v in ("echo one", "echo two")]
            stamp_scripts = [remote_bootstrap.generate_remote_bootstrap("qwen3.8-27b", cfg) for cfg in cfgs]
            stamp_scripts += [remote_bootstrap.generate_remote_bootstrap("demo", cfg) for cfg in (
                valid_cfg(), valid_cfg(aria2_models=["https://example.com/other.gguf|/content/demo|other.gguf"]),
                valid_cfg(work_dir="/content/other"))]
        self.assertNotIn("__LLAMACPP_SETUP__", qwen_script)
        assert_contains(self, qwen_script, (
            "LLAMA_LAYOUT_NOT_FOUND", "> /content/llm/env.sh",
            "source /content/llm/env.sh", "https://example.com/bin.tgz",
        ))
        stamps = [re.search(r"^STAMP=([0-9a-f]{16})$", script, re.M).group(1) for script in stamp_scripts]
        self.assertEqual(len(set(stamps)), len(stamps))

    def test_cloudflared_tunnel_only_when_expose_mode_is_trycloudflare(self):
        script = self._generate(cfg=valid_cfg(expose_mode="trycloudflare"))
        assert_contains(self, script, (
            "if ! command -v cloudflared > /dev/null 2>&1; then",
            "curl -fsSL --retry 3 -o /usr/local/bin/cloudflared",
            "cloudflared-linux-amd64 && chmod +x /usr/local/bin/cloudflared",
            "rm -f /content/cryo_tunnel.log && nohup cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8188",
            "> /content/cryo_tunnel.log 2>&1 < /dev/null &",
            "grep -Eo 'https://[a-zA-Z0-9-]+\\.trycloudflare\\.com'", "printf '%s\\n' \"$PUBLIC_URL\" > /content/.public_url",
            "TUNNEL_PENDING",
        ))
        self.assertLess(script.index("nohup bash /content/cryo_start.sh"), script.index("nohup cloudflared"))
        self.assertNotIn("exit 1", script.split("command -v cloudflared", 1)[1].split("touch /content/.boot_done")[0])
        self.assertNotIn("cloudflared", self._generate(cfg=valid_cfg()))

    def test_bootstrap_rejects_bad_name_and_cfg(self):
        self.allow_public_https()
        for name, cfg in (("bad name", valid_cfg()), ("demo", valid_cfg(start_cmd=""))):
            with self.assertRaises(ValueError):
                remote_bootstrap.generate_remote_bootstrap(name, cfg)
