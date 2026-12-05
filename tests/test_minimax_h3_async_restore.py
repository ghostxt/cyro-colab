# -*- coding: utf-8 -*-
"""MiniMax-H3 异步媒体恢复解耦、进度日志、mtime 保留防回传与索引防误清回归测试。"""
from __future__ import annotations

import contextlib
import io
import os
import pathlib
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

from cryo_colab import config
from tests.test_minimax_h3_sync import _load_h3_profile, _materialize_sync_module, _write_fake_h3_repo


def _write_fake_h3_repo_with_reconcile(repo_dir: pathlib.Path) -> None:
    """在基础假仓库上补充会真正把未命中资产标 available=0 的 reconcile_catalog。"""
    _write_fake_h3_repo(repo_dir)
    ws_py = repo_dir / "h3_app" / "workspace_store.py"
    text = ws_py.read_text(encoding="utf-8")
    real_reconcile = (
        "    def reconcile_catalog(self, seen, roots, *, started_ns):\n"
        "        seen_set = set(seen)\n"
        "        with closing(sqlite3.connect(self.database)) as db, db:\n"
        "            for aid, path in db.execute('SELECT id, path FROM assets WHERE available=1').fetchall():\n"
        "                if path not in seen_set:\n"
        "                    db.execute('UPDATE assets SET available=0 WHERE id=?', (aid,))\n"
    )
    assert "    def reconcile_catalog(self, seen, roots, *, started_ns): pass\n" in text
    ws_py.write_text(text.replace("    def reconcile_catalog(self, seen, roots, *, started_ns): pass\n", real_reconcile), encoding="utf-8")


class MiniMaxH3AsyncRestoreTests(unittest.TestCase):
    def test_start_cmd_uses_fast_restore_core_and_defers_media_to_daemon(self):
        h3 = _load_h3_profile()
        self.assertIn("--restore-core", h3["start_cmd"])
        self.assertIn("CRYO_H3_REBIND_V4", h3["start_cmd"])
        self.assertNotIn('"$VROOT" --restore &&', h3["start_cmd"])

    def test_restore_core_skips_media_and_restore_media_preserves_mtime_with_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _sync_py, mod = _materialize_sync_module(root)
            drive_base = root / "drive" / "MyDrive" / "MiniMax-H3"
            (drive_base / "output" / "h3").mkdir(parents=True)
            (drive_base / "input").mkdir(parents=True)
            (drive_base / "workspace" / "storyboards").mkdir(parents=True)

            old_mtime = time.time() - 7200
            vid1 = drive_base / "output" / "h3" / "hist_a.mp4"
            vid2 = drive_base / "output" / "h3" / "hist_b.mp4"
            ref1 = drive_base / "input" / "ref.png"
            ws1 = drive_base / "workspace" / "storyboards" / "s1.json"
            vid1.write_bytes(b"A" * 4096)
            vid2.write_bytes(b"B" * 4096)
            ref1.write_bytes(b"R" * 1024)
            ws1.write_text('{"ok":1}', encoding="utf-8")
            for p in (vid1, vid2, ref1, ws1):
                os.utime(p, (old_mtime, old_mtime))

            with contextlib.closing(sqlite3.connect(drive_base / "workspace.sqlite3")) as conn, conn:
                conn.executescript("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                                   "INSERT INTO settings VALUES ('owner_secret', 'keep');")

            buf_core = io.StringIO()
            with contextlib.redirect_stdout(buf_core):
                mod.restore_core(root)
            core_logs = buf_core.getvalue()
            self.assertIn("restore core start", core_logs)
            self.assertIn("restore core done", core_logs)
            # 核心恢复已就绪 workspace 与 sqlite，但未拉取大体积媒体目录，且未置位完成标记
            self.assertTrue((root / "h3-local" / "workspace" / "workspace.sqlite3").is_file())
            self.assertTrue((root / "h3-local" / "workspace" / "storyboards" / "s1.json").is_file())
            self.assertFalse((root / "h3-local" / "output" / "h3" / "hist_a.mp4").exists())
            self.assertFalse((root / "h3-local" / "input" / "ref.png").exists())
            self.assertFalse((root / "h3-local" / ".media_restore_done").exists())

            buf_media = io.StringIO()
            with contextlib.redirect_stdout(buf_media):
                mod.restore_media(root)
            media_logs = buf_media.getvalue()
            self.assertIn("restore media:", media_logs)
            self.assertIn("restore media done:", media_logs)
            self.assertTrue((root / "h3-local" / ".media_restore_done").is_file())
            local_vid1 = root / "h3-local" / "output" / "h3" / "hist_a.mp4"
            self.assertEqual(local_vid1.read_bytes(), b"A" * 4096)
            self.assertEqual((root / "h3-local" / "input" / "ref.png").read_bytes(), b"R" * 1024)
            # 恢复后保留源 mtime，紧接着 sync_once 不得把刚恢复的文件反向重传回 Drive
            self.assertAlmostEqual(local_vid1.stat().st_mtime, old_mtime, delta=2.0)

            uploads = []
            orig_copy = mod._atomic_copy_file

            def spy_copy(src, dst):
                uploads.append((str(src), str(dst)))
                return orig_copy(src, dst)

            mod._atomic_copy_file = spy_copy
            try:
                mod.sync_once(root, min_age=0.0, last_db_mtime=time.time() + 10)
            finally:
                mod._atomic_copy_file = orig_copy
            self.assertFalse(any("hist_a.mp4" in d or "hist_b.mp4" in d or "ref.png" in d for _, d in uploads), uploads)

    def test_restore_media_retries_single_failure_and_completes_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _sync_py, mod = _materialize_sync_module(root)
            drive_base = root / "drive" / "MyDrive" / "MiniMax-H3"
            (drive_base / "output" / "h3").mkdir(parents=True)
            (drive_base / "output" / "h3" / "good.mp4").write_bytes(b"good-data")
            (drive_base / "output" / "h3" / "flaky.mp4").write_bytes(b"flaky-data")
            mod.restore_core(root)

            orig_copy = mod._atomic_copy_file
            attempts = {"flaky": 0}

            def flaky_copy(src, dst):
                if src.name == "flaky.mp4":
                    attempts["flaky"] += 1
                    if attempts["flaky"] == 1:
                        raise OSError(5, "transient FUSE timeout")
                return orig_copy(src, dst)

            mod._atomic_copy_file = flaky_copy
            try:
                mod.restore_media(root)
            finally:
                mod._atomic_copy_file = orig_copy
            self.assertEqual(attempts["flaky"], 2)
            self.assertEqual((root / "h3-local" / "output" / "h3" / "good.mp4").read_bytes(), b"good-data")
            self.assertEqual((root / "h3-local" / "output" / "h3" / "flaky.mp4").read_bytes(), b"flaky-data")
            self.assertTrue((root / "h3-local" / ".media_restore_done").is_file())

    def test_build_ui_waits_for_media_restore_before_reconciling_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _sync_py, mod = _materialize_sync_module(root)
            repo_dir = root / "minimax-h3"
            _write_fake_h3_repo_with_reconcile(repo_dir)

            drive_base = root / "drive" / "MyDrive" / "MiniMax-H3"
            (drive_base / "output" / "h3").mkdir(parents=True)
            (drive_base / "output" / "h3" / "in_db.mp4").write_bytes(b"in-db-mp4")
            (drive_base / "output" / "h3" / "unindexed.mp4").write_bytes(b"unindexed-mp4")

            # 预先在 Drive 的 workspace.sqlite3 中登记 in_db.mp4（unindexed.mp4 尚未入库）
            loc_in_db = (root / "h3-local" / "output" / "h3" / "in_db.mp4").resolve()
            with contextlib.closing(sqlite3.connect(drive_base / "workspace.sqlite3")) as conn, conn:
                conn.executescript(
                    "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                    "CREATE TABLE assets (id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,"
                    " modified REAL NOT NULL, available INTEGER NOT NULL, metadata TEXT NOT NULL);"
                    "CREATE TABLE media_catalog (asset_id TEXT PRIMARY KEY);"
                    "INSERT INTO settings VALUES ('owner_secret', 's');"
                )
                conn.execute(
                    "INSERT INTO assets VALUES ('a1', ?, 'Video', 100.0, 1, '{\"_media\":{\"version\":1}}')",
                    (str(loc_in_db),),
                )
                conn.execute("INSERT INTO media_catalog VALUES ('a1')")

            # 只执行前置核心恢复，媒体文件尚未落盘
            mod.restore_core(root)
            sys.path.insert(0, str(repo_dir))
            try:
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("H3_WORKSPACE_DIR", None)
                    os.environ.pop("GRADIO_OUTPUT_DIR", None)
                    app = mod._install_h3_hooks(root, repo_dir)
                    t0 = time.monotonic()
                    app.build_ui()
                    elapsed = time.monotonic() - t0
                    # build_ui 不阻塞等待后台恢复，且不会提前把 in_db.mp4 reconcile 成 available=0
                    self.assertLess(elapsed, 2.0)
                    from h3_app import media_catalog as mc
                    rows_mid, total_mid = mc.catalog_inventory("Video", 48)
                    self.assertEqual(total_mid, 1)
                    self.assertTrue(rows_mid[0]["path"].endswith("in_db.mp4"))

                    # 后台完成媒体恢复并落标后，扫描线程自动补扫，in_db.mp4 与 unindexed.mp4 全部可见
                    mod.restore_media(root)
                    deadline = time.monotonic() + 5.0
                    total_after = 0
                    while time.monotonic() < deadline:
                        _, total_after = mc.catalog_inventory("Video", 48)
                        if total_after == 2:
                            break
                        time.sleep(0.1)
                    self.assertEqual(total_after, 2)
            finally:
                sys.path.remove(str(repo_dir))
                for k in [k for k in sys.modules if k.startswith(("h3_app", "h3_ui"))]:
                    sys.modules.pop(k, None)

    def test_patch_runner_upgrades_v3_without_duplication_and_config_migrates_v3_to_v4(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _sync_py, mod = _materialize_sync_module(root)
            runner = root / "minimax-h3" / "run_h3.sh"
            runner.parent.mkdir(parents=True)
            runner.write_text(
                '#!/usr/bin/env bash\n'
                '"${PYTHON_BIN:-python3}" "/content/h3_drive_sync.py" "/content" --rebind # CRYO_H3_REBIND_V3\n'
                'log "Setup finished after 5s"\n'
                'exec "$PYTHON_BIN" main.py --enable-cors-header "*" \\\n'
                '    --output-directory "/content/h3-local/output" \\\n'
                '    --input-directory "/content/h3-local/input"\n',
                encoding="utf-8",
            )
            mod.patch_runner(root, runner)
            patched = runner.read_text(encoding="utf-8")
            self.assertIn("# CRYO_H3_REBIND_V4", patched)
            self.assertNotIn("# CRYO_H3_REBIND_V3", patched)
            self.assertEqual(patched.count("--rebind"), 1)
            self.assertEqual(patched.count("--output-directory"), 1)

        v3_h3 = dict(_load_h3_profile(), start_cmd="cat <<'CRYO_H3_SYNC' > /content/h3_drive_sync.py\n"
                     "HOOK_TAG = '# CRYO_H3_REBIND_V3'\nCRYO_H3_SYNC\nbash /content/minimax-h3/run_h3.sh")
        migrated, notes = config.migrate_apps({"minimax-h3": v3_h3})
        self.assertEqual(len(notes), 1)
        self.assertIn("CRYO_H3_REBIND_V4", migrated["minimax-h3"]["start_cmd"])
        self.assertIn("--restore-core", migrated["minimax-h3"]["start_cmd"])
        self.assertEqual(config.migrate_apps(migrated), (migrated, []))


if __name__ == "__main__":
    unittest.main()
