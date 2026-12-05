# -*- coding: utf-8 -*-
"""独立应用配置档（qwen3.8-27b / deepseek-v4.1 / minimax-h3）契约与缓存逻辑测试。"""
from __future__ import annotations

import os
import pathlib
import subprocess
import tempfile
import time
import unittest

from cryo_colab import bootstrap_runner, config, notebook_parser, remote_bootstrap, session_manager, web_console, web_page

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _profile_path(*candidates: str) -> pathlib.Path:
    for rel in candidates:
        path = REPO_ROOT / rel
        if path.is_file():
            return path
    raise unittest.SkipTest("未找到本地配置档: " + ", ".join(candidates))


class AppProfileContractTests(unittest.TestCase):
    def test_tqllm_profile_normalizes_and_builds_valid_bootstrap(self):
        path = _profile_path("assets/qwen3.8-27b.json", "tmp/qwen3.8-27b.json", "tqllm.json")
        raw = notebook_parser.fetch_notebook(str(path), "qwen3.8-27b")
        cfg = config.normalize_cfg(raw)
        migrated, notes = config.migrate_apps({"qwen3.8-27b": cfg})
        self.assertEqual(notes, [])
        self.assertEqual((migrated["qwen3.8-27b"]["gpu"], cfg["mount_drive"]), ("L4", True))
        self.assertEqual(len(cfg["aria2_models"]), 3)
        self.assertTrue(any("Qwen3.8-27B-TQ_S.gguf" in item for item in cfg["aria2_models"]))
        script = remote_bootstrap.generate_remote_bootstrap("qwen3.8-27b", cfg)
        proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_deepseek_v41_profile_caches_compiled_llama_via_drive(self):
        path = _profile_path("assets/deepseek-v4.1.json", "tmp/deepseek-v4.1.json", "tmp/ds41.json")
        raw = notebook_parser.fetch_notebook(str(path), "ds4.1")
        cfg = config.normalize_cfg(raw)
        migrated, notes = config.migrate_apps({"ds4.1": cfg})
        self.assertEqual(notes, [])
        ds = migrated["ds4.1"]
        self.assertEqual((ds["gpu"], ds["mount_drive"], ds["cache_models_to_drive"], ds["cache_paths"]),
                         ("G4", True, False, ["/content/llama"]))
        self.assertIn("libpin.so", ds["always_cmd"])
        self.assertIn("pin.c", ds["always_cmd"])
        self.assertIn("libpin.so", config.DEFAULT_APPS["deepseek"]["always_cmd"])
        script = remote_bootstrap.generate_remote_bootstrap("ds4.1", ds)
        proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("content/llama", script)

    def test_deepseek_v41_build_wrapper_cold_warm_and_invalidation(self):
        path = _profile_path("assets/deepseek-v4.1.json", "tmp/deepseek-v4.1.json", "tmp/ds41.json")
        raw = notebook_parser.fetch_notebook(str(path), "ds4.1")
        cfg = config.normalize_cfg(raw)
        self.assertIn("build.orig.sh", cfg["always_cmd"])
        install_snippet = cfg["always_cmd"].split("printf '%s'", 1)[1].split("&&", 1)[1].strip()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            vm = root / "vm"
            patches = vm / "patches"
            cache_dir = root / "drive_cache"
            patches.mkdir(parents=True)
            cache_dir.mkdir(parents=True)
            (cache_dir / "build.stamp").write_text("stamp-v1", encoding="utf-8")
            (patches / "01-test.patch").write_text("patch-v1\n", encoding="utf-8")
            counter = root / "build_count.txt"
            orig = vm / "build.sh"
            orig.write_text(
                "#!/bin/bash\n"
                "set -euo pipefail\n"
                "R=\"${CRYO_CONTENT_ROOT:-/content}\"\n"
                "n=$(cat \"$R/build_count.txt\" 2>/dev/null || echo 0)\n"
                "echo $((n + 1)) > \"$R/build_count.txt\"\n"
                "mkdir -p \"$R/llama/bin\"\n"
                "printf '#!/bin/sh\\nif [ \"${1:-}\" = \"--version\" ]; then echo llama-test; exit 0; fi\\nexit 0\\n'"
                " > \"$R/llama/bin/llama-server\"\n"
                "chmod +x \"$R/llama/bin/llama-server\"\n",
                encoding="utf-8",
            )
            orig.chmod(0o755)
            env = dict(os.environ, CRYO_CONTENT_ROOT=str(root), CACHE=str(cache_dir))
            wrap = subprocess.run(["bash", "-c", install_snippet], env=env, text=True, capture_output=True)
            self.assertEqual(wrap.returncode, 0, wrap.stderr)

            r1 = subprocess.run(["bash", str(vm / "build.sh")], env=env, text=True, capture_output=True)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(counter.read_text(encoding="utf-8").strip(), "1")
            self.assertTrue((root / "llama" / ".build_fp").is_file())
            self.assertTrue((cache_dir / "build.stamp").is_file())

            r2 = subprocess.run(["bash", str(vm / "build.sh")], env=env, text=True, capture_output=True)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(counter.read_text(encoding="utf-8").strip(), "1")
            self.assertIn("build cached", (root / "res" / "build.txt").read_text(encoding="utf-8"))

            (patches / "01-test.patch").write_text("patch-v2\n", encoding="utf-8")
            r3 = subprocess.run(["bash", str(vm / "build.sh")], env=env, text=True, capture_output=True)
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertEqual(counter.read_text(encoding="utf-8").strip(), "2")
            self.assertFalse((cache_dir / "build.stamp").exists())

    def test_minimax_h3_profile_local_posix_sqlite_and_drive_sync(self):
        path = _profile_path("assets/minimax-h3.json", "tmp/minimax-h3.json")
        raw = notebook_parser.fetch_notebook(str(path), "minimax-h3")
        cfg = config.normalize_cfg(raw)
        migrated, notes = config.migrate_apps({"minimax-h3": cfg})
        self.assertEqual(notes, [])
        h3 = migrated["minimax-h3"]
        self.assertEqual(
            (h3["gpu"], h3["remote_port"], h3["expose_mode"], h3["public_base_url"], h3["mount_drive"], h3["cache_models_to_drive"], h3["cache_paths"]),
            ("G4", 7860, "vps", "https://h3.example.com", True, False, ["/content/venv_h3"]),
        )
        self.assertIn("H3_WORKSPACE_DIR=", h3["start_cmd"])
        self.assertIn("exec env", h3["start_cmd"])
        script = remote_bootstrap.generate_remote_bootstrap("minimax-h3", h3)
        proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        prep_cmd = h3["start_cmd"].split("&& RAM_DIR=", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            local_out = root / "minimax-h3" / "h3" / "ComfyUI" / "output"
            local_gradio = root / "minimax-h3" / "h3" / "gradio_outputs"
            drive_base = root / "drive" / "MyDrive" / "MiniMax-H3"
            (drive_base / "output").mkdir(parents=True)
            (drive_base / "gradio_outputs" / ".h3-workspace").mkdir(parents=True)
            # 模拟先前 FUSE 失败残留的 0 字节损坏库与已有产出视频
            (drive_base / "workspace.sqlite3").write_bytes(b"")
            (drive_base / "gradio_outputs" / ".h3-workspace" / "workspace.sqlite3").write_bytes(b"")
            (drive_base / "output" / "prev.mp4").write_text("old-video", encoding="utf-8")
            local_out.mkdir(parents=True)
            local_gradio.mkdir(parents=True)

            env = dict(os.environ, CRYO_CONTENT_ROOT=str(root), CRYO_SYNC_ONCE="1")
            res = subprocess.run(["bash", "-c", prep_cmd], env=env, text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)

            # 关键断言：软链必须指向本地 POSIX 目录 h3-local，绝不指向 FUSE 挂载点 drive/MyDrive
            self.assertTrue(local_out.is_symlink())
            self.assertTrue(local_gradio.is_symlink())
            self.assertNotIn("drive/MyDrive", str(local_out.resolve()))
            self.assertNotIn("drive/MyDrive", str(local_gradio.resolve()))
            self.assertEqual((local_out / "prev.mp4").read_text(encoding="utf-8"), "old-video")

            # 模拟 WorkspaceStore 在本地 H3_WORKSPACE_DIR 初始化 SQLite + 子目录中间产物 + 输入参考图
            import contextlib, sqlite3
            ws_db = root / "h3-local" / "workspace" / "workspace.sqlite3"
            with contextlib.closing(sqlite3.connect(ws_db)) as conn, conn:
                conn.executescript("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY); INSERT INTO jobs VALUES ('j1');")
            ws_asset = root / "h3-local" / "workspace" / "storyboards" / "shot1.json"
            ws_asset.parent.mkdir(parents=True, exist_ok=True)
            ws_asset.write_text('{"v":1}', encoding="utf-8")
            in_ref = root / "minimax-h3" / "h3" / "ComfyUI" / "input" / "ref.png"
            in_ref.write_text("ref-img", encoding="utf-8")

            # 核心回归场景：模拟 setup_h3.py 执行 git checkout --detach 把 ComfyUI/output 软链冲成普通目录并写入占位与孤儿视频
            local_out.unlink()
            local_out.mkdir(parents=True)
            (local_out / "_output_images_will_be_put_here").write_text("", encoding="utf-8")
            (local_out / "orphan_after_checkout.mp4").write_text("rescued-video", encoding="utf-8")
            self.assertFalse(local_out.is_symlink())

            # 验证 --patch-runner 注入 --rebind、--output-directory 与退出刷盘，且 --once 自动自愈软链并同步全部产物
            fake_runner = root / "minimax-h3" / "run_h3.sh"
            fake_runner.write_text(
                '#!/usr/bin/env bash\nfree_port "$COMFY_PORT"\nexec "$PYTHON_BIN" -u main.py \\\n  --enable-cors-header "*"\ncleanup() {\n  exit "$status"\n}\n',
                encoding="utf-8",
            )
            res_patch = subprocess.run(
                ["python3", str(root / "h3_drive_sync.py"), str(root), "--patch-runner", str(fake_runner)],
                env=env, text=True, capture_output=True,
            )
            self.assertEqual(res_patch.returncode, 0, res_patch.stderr)
            patched_sh = fake_runner.read_text(encoding="utf-8")
            self.assertIn("--rebind", patched_sh)
            self.assertIn("--output-directory", patched_sh)
            self.assertIn("--input-directory", patched_sh)

            res2 = subprocess.run(["python3", str(root / "h3_drive_sync.py"), str(root), "--once"],
                                  env=env, text=True, capture_output=True)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            # 软链已自愈恢复，孤儿视频与本地占位文件均保留在 h3-local/output，且视频/输入/workspace 资产已上云盘
            self.assertTrue(local_out.is_symlink())
            self.assertTrue((root / "h3-local" / "output" / "_output_images_will_be_put_here").exists())
            self.assertFalse((drive_base / "output" / "_output_images_will_be_put_here").exists())
            self.assertEqual((drive_base / "output" / "orphan_after_checkout.mp4").read_text(encoding="utf-8"), "rescued-video")
            self.assertEqual((drive_base / "input" / "ref.png").read_text(encoding="utf-8"), "ref-img")
            self.assertEqual((drive_base / "workspace" / "storyboards" / "shot1.json").read_text(encoding="utf-8"), '{"v":1}')
            self.assertGreater((drive_base / "workspace.sqlite3").stat().st_size, 0)

            # 同字节长度文件修改 mtime 后仍能覆盖同步到云盘
            ws_asset.write_text('{"v":2}', encoding="utf-8")
            os.utime(ws_asset, (time.time() + 10, time.time() + 10))
            subprocess.run(["python3", str(root / "h3_drive_sync.py"), str(root), "--once"], env=env, check=True)
            self.assertEqual((drive_base / "workspace" / "storyboards" / "shot1.json").read_text(encoding="utf-8"), '{"v":2}')

    def test_legacy_minimax_h3_migrates_and_stop_flushes_sync(self):
        from unittest import mock
        legacy_h3 = {
            "gpu": "G4", "remote_port": 7860, "local_port": 7860, "mount_drive": True,
            "cache_models_to_drive": False, "cache_paths": ["/content/venv_h3"],
            "ready_timeout_sec": 1200, "work_dir": "/content/minimax-h3",
            "always_cmd": "true", "init_build_cmd": "mkdir -p /content/minimax-h3", "aria2_models": [],
            "start_cmd": "cat <<'CRYO_H3_SYNC' > /content/h3_drive_sync.py\nCRYO_H3_SYNC\nbash /content/minimax-h3/run_h3.sh",
            "expose_mode": "trycloudflare",
        }
        migrated, notes = config.migrate_apps({"minimax-h3": legacy_h3})
        self.assertGreaterEqual(len(notes), 1)
        self.assertIn("--patch-runner", migrated["minimax-h3"]["start_cmd"])
        self.assertEqual(migrated["minimax-h3"]["expose_mode"], "vps")
        self.assertNotIn("public_base_url", migrated["minimax-h3"])

        with mock.patch.object(session_manager.config, "load_apps", return_value=migrated), \
                mock.patch.object(session_manager.colab_cli, "session_alive", return_value=True), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", return_value=(0, "")) as cap, \
                mock.patch.object(session_manager, "safe_stop_session") as stop:
            session_manager.request_stop("minimax-h3")
        self.assertEqual(cap.call_count, 1)
        self.assertIn("--once", cap.call_args.kwargs["input_text"])
        stop.assert_called_once_with("minimax-h3")

    def test_async_drive_cache_save_releases_ready_and_surfaces_ui_notice(self):
        from unittest import mock
        cfg = config.normalize_cfg({
            "gpu": "L4", "remote_port": 8086, "local_port": 8086, "mount_drive": True,
            "cache_models_to_drive": True, "cache_paths": ["/content/extra"],
            "work_dir": "/content/app", "init_build_cmd": "mkdir -p /content/app",
            "aria2_models": ["https://huggingface.co/org/repo/resolve/main/m.gguf|/content/app|m.gguf"],
            "start_cmd": "exec python3 -m http.server 8086",
        })
        script = remote_bootstrap.generate_remote_bootstrap("demo", cfg)
        proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # 后台缓存脚本通过 setsid nohup 脱离主流程，不得在启动服务前同步 cp 模型，也不得阻塞 .boot_done
        self.assertNotIn("stage cache_save\n", script)
        self.assertIn("printf 'saving' > /content/.cache_state", script)
        self.assertLess(script.index("setsid nohup bash /content/cryo_cache_save.sh"),
                        script.index("echo BOOTSTRAP_DONE"))

        ctx = session_manager.SessionContext("demo")
        with mock.patch.object(bootstrap_runner, "_launch"), \
                mock.patch.object(bootstrap_runner.colab_cli, "capture_colab", return_value=(0, "BOOT_OK cache=saving\n")):
            bootstrap_runner.run(ctx, "demo", cfg, lambda *a: None)
        self.assertEqual((ctx.stage, ctx.cache_state), ("ready", "saving"))

        ctx.status, ctx.last_message = "running", "服务运行中"
        ep_saving = web_console._endpoint_payload(cfg, ctx)
        self.assertEqual(ep_saving["cache_state"], "saving")
        self.assertIn("异步", ep_saving["cache_note"])
        self.assertIn("异步", ep_saving["status_detail"])

        ctx.cache_state = "failed"
        ep_failed = web_console._endpoint_payload(cfg, ctx)
        self.assertIn("下次启动", ep_failed["cache_note"])
        self.assertIn("cache-pill", web_page.PAGE)
        self.assertIn("cache_state", web_page.PAGE)

    def test_async_cache_failure_cleans_tmp_and_leaves_next_boot_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = pathlib.Path(tmp) / "ColabCache" / "demo"
            models = cache / "models"
            models.mkdir(parents=True)
            state_file = pathlib.Path(tmp) / ".cache_state"
            # 模拟上一版有效缓存与残留半截 .tmp 文件
            (cache / "workspace.tar.zst").write_bytes(b"prev-good-archive")
            (cache / "build.stamp").write_text("old_stamp", encoding="utf-8")
            (cache / "workspace.tar.zst.tmp").write_bytes(b"leftover-partial")
            (models / "m.gguf.tmp").write_bytes(b"leftover-model-partial")
            # 模拟本次异步写中途失败（tar 返回 >1），验证不会覆盖旧缓存、不写新 stamp，且标记 failed
            sim = (
                f'CACHE="{cache}"; MODELCACHE="{models}"; STAMP="new_stamp"; CACHE_OK=1\n'
                'rm -f "$CACHE/workspace.tar.zst.tmp"\n'
                'if { (echo partial > "$CACHE/workspace.tar.zst.tmp"; exit 2) || [ $? -eq 1 ]; } '
                '&& rm -f "$CACHE/build.stamp" && mv -f "$CACHE/workspace.tar.zst.tmp" "$CACHE/workspace.tar.zst" '
                '&& printf \'%s\' "$STAMP" > "$CACHE/build.stamp"; then\n'
                '  :\n'
                'else\n'
                '  rm -f "$CACHE/workspace.tar.zst.tmp"; CACHE_OK=0\n'
                'fi\n'
                f'if [ "$CACHE_OK" = 1 ]; then printf done > "{state_file}"; else printf failed > "{state_file}"; fi\n'
            )
            res = subprocess.run(["bash", "-c", sim], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(state_file.read_text(encoding="utf-8"), "failed")
            self.assertFalse((cache / "workspace.tar.zst.tmp").exists())
            self.assertEqual((cache / "workspace.tar.zst").read_bytes(), b"prev-good-archive")
            self.assertEqual((cache / "build.stamp").read_text(encoding="utf-8"), "old_stamp")

    def test_deepseek_missing_libpin_migrates_and_probe_surfaces_fetch_log(self):
        stale = {
            "gpu": "G4", "remote_port": 18080, "local_port": 18080,
            "mount_drive": True, "cache_models_to_drive": False, "cache_paths": ["/content/llama"],
            "ready_timeout_sec": 1200, "work_dir": "/content/deepseek-colab",
            "always_cmd": "git clone --depth 1 https://github.com/leonxger/deepseek-colab.git /content/deepseek-colab"
                          " && cp -r /content/deepseek-colab/vm /content/vm",
            "init_build_cmd": "mkdir -p /content/res /mnt/ram /content/llama",
            "aria2_models": [],
            "start_cmd": "CTX=524288 UBATCH=2048 MOE_CACHE_MIB=70430 DYN=110 MMPROJ=1 bash /content/vm/boot.sh",
            "expose_mode": "vps",
        }
        migrated, notes = config.migrate_apps({"ds4.1": stale})
        self.assertEqual(len(notes), 1)
        self.assertIn("libpin.so", migrated["ds4.1"]["always_cmd"])
        again, notes2 = config.migrate_apps(migrated)
        self.assertEqual((again, notes2), (migrated, []))

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "res").mkdir(parents=True)
            (root / ".boot_stage").write_text("wait_service", encoding="utf-8")
            tl = root / "res" / "timeline.txt"
            fl = root / "res" / "fetch.log"
            tl.write_text("146s 11:44:18 pin: DONE pinned=68719476736 fails=0\n", encoding="utf-8")
            fl.write_text("11:44:25 engram 45.2/110.6 GB, last 5 s 2210 MB/s, avg 2180 MB/s\n", encoding="utf-8")
            os.utime(tl, (1000, 1000))
            os.utime(fl, (1010, 1010))
            probe = remote_bootstrap.boot_probe_code(wait_sec=0).replace("/content/", str(root) + "/")
            probe = probe.replace("subprocess.run(['pgrep','-f','" + str(root) + "/bootstrap.sh'],"
                                  " capture_output=True).returncode == 0", "True")
            proc = subprocess.run(["python3", "-c", probe], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            progress = bootstrap_runner._progress_of(proc.stdout)
            self.assertIn("pin: DONE", progress)
            self.assertIn("engram 45.2/110.6 GB", progress)


if __name__ == "__main__":
    unittest.main()
