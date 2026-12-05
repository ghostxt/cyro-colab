# -*- coding: utf-8 -*-
"""MiniMax-H3 启动重绑时机、真实路径媒体库自动索引与 FUSE 原子上传回归测试。"""
from __future__ import annotations

import contextlib
import importlib.util
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid

from cryo_colab import config, notebook_parser

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_h3_profile() -> dict:
    raw = notebook_parser.fetch_notebook(str(REPO_ROOT / "assets" / "minimax-h3.json"), "minimax-h3")
    return config.normalize_cfg(raw)


def _materialize_sync_module(root: pathlib.Path):
    h3 = _load_h3_profile()
    prep_cmd = h3["start_cmd"].split("\npython3 ", 1)[0]
    res = subprocess.run(["bash", "-c", prep_cmd], env=dict(os.environ, CRYO_CONTENT_ROOT=str(root)), text=True, capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr)
    sync_py = root / "h3_drive_sync.py"
    spec = importlib.util.spec_from_file_location(f"h3_drive_sync_{uuid.uuid4().hex}", sync_py)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return sync_py, mod


def _write_fake_h3_repo(repo_dir: pathlib.Path) -> None:
    """构建贴合上游 keboqi/minimax-h3 真实目录冻死与 catalog 行为的最小包结构。"""
    (repo_dir / "h3_app").mkdir(parents=True, exist_ok=True)
    (repo_dir / "h3_ui").mkdir(parents=True, exist_ok=True)
    (repo_dir / "h3_app" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / "h3_ui" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / "h3_app" / "workspace_store.py").write_text(
        "from contextlib import closing\nfrom pathlib import Path\nimport json, os, sqlite3, uuid\n"
        "class WorkspaceStore:\n"
        "    def __init__(self, root):\n"
        "        self.root = Path(root).resolve(); self.root.mkdir(parents=True, exist_ok=True)\n"
        "        self.database = self.root / 'workspace.sqlite3'\n"
        "        with closing(sqlite3.connect(self.database)) as db, db:\n"
        "            db.executescript('''CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);\n"
        "                CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL,\n"
        "                    kind TEXT NOT NULL, modified REAL NOT NULL, available INTEGER NOT NULL, metadata TEXT NOT NULL);\n"
        "                CREATE TABLE IF NOT EXISTS media_catalog (asset_id TEXT PRIMARY KEY);\n"
        "                CREATE TABLE IF NOT EXISTS storyboards (id TEXT PRIMARY KEY, payload TEXT NOT NULL);\n"
        "                CREATE TABLE IF NOT EXISTS soundstage_projects (name TEXT PRIMARY KEY, payload TEXT NOT NULL);\n"
        "                INSERT OR IGNORE INTO settings VALUES ('owner_secret', 'sec');''')\n"
        "    def index_assets(self, records):\n"
        "        with closing(sqlite3.connect(self.database)) as db, db:\n"
        "            for path, kind, meta in records:\n"
        "                p = Path(path).resolve(); aid = uuid.uuid5(uuid.NAMESPACE_URL, p.as_uri()).hex\n"
        "                db.execute('INSERT INTO assets VALUES (?,?,?,?,1,?) ON CONFLICT(path) DO UPDATE SET '\n"
        "                           'modified=excluded.modified, available=1, metadata=excluded.metadata',\n"
        "                           (aid, str(p), kind, p.stat().st_mtime, json.dumps(meta)))\n"
        "                if '_media' in meta: db.execute('INSERT OR IGNORE INTO media_catalog VALUES (?)', (aid,))\n"
        "    def reconcile_catalog(self, seen, roots, *, started_ns): pass\n"
        "    def catalog_page(self, *, kind, limit=None, roots=None, **_kw):\n"
        "        where, params = 'FROM assets a JOIN media_catalog c ON c.asset_id=a.id WHERE available=1 AND kind=? ', [kind]\n"
        "        if roots:\n"
        "            prefs = [str(r) + os.sep for r in roots]\n"
        "            where += 'AND (' + ' OR '.join('substr(path,1,?)=?' for _ in prefs) + ') '\n"
        "            for pf in prefs: params.extend([len(pf), pf])\n"
        "        with closing(sqlite3.connect(self.database)) as db:\n"
        "            db.row_factory = sqlite3.Row\n"
        "            total = db.execute('SELECT COUNT(*) ' + where, params).fetchone()[0]\n"
        "            rows = db.execute('SELECT a.* ' + where + 'ORDER BY modified DESC', params).fetchall()\n"
        "        out = [{**dict(r), 'metadata': json.loads(r['metadata'])} for r in rows]\n"
        "        return (out[:limit] if limit else out), total\n",
        encoding="utf-8",
    )
    (repo_dir / "h3_app" / "media_catalog.py").write_text(
        "from pathlib import Path\nimport time\n_CATALOG = None\n"
        "class MediaCatalog:\n"
        "    def __init__(self, store, runtime):\n"
        "        self.store, self.runtime = store, runtime; cfg = runtime()\n"
        "        self.roots = (cfg.output_dir.resolve(), cfg.outputs_dir.resolve())\n"
        "    def prepare(self, source, metadata):\n"
        "        path = Path(source).resolve()\n"
        "        if path.suffix.lower() != '.mp4' or not any(path.is_relative_to(r) for r in self.roots): return None\n"
        "        st = path.stat(); details = dict(metadata)\n"
        "        details['_media'] = {'version': 1, 'size': st.st_size, 'mtime_ns': st.st_mtime_ns,\n"
        "                             'registered_ns': time.time_ns(), 'family': details.get('family', 'MiniMax H3'),\n"
        "                             'thumbnail': None, 'preview_available': False, 'caption': path.name}\n"
        "        return path, 'Video', details\n"
        "    def register(self, source, metadata):\n"
        "        rec = self.prepare(source, metadata)\n"
        "        if rec: self.store.index_assets([rec])\n"
        "def configure_media_catalog(store, runtime):\n"
        "    global _CATALOG; _CATALOG = MediaCatalog(store, runtime); return _CATALOG\n"
        "def get_media_catalog(): return _CATALOG\n"
        "def catalog_inventory(mode, limit):\n"
        "    return _CATALOG.store.catalog_page(kind=mode, limit=limit, roots=_CATALOG.roots) if _CATALOG else ([], 0)\n"
        "def register_created_media(source, metadata):\n"
        "    if _CATALOG is not None: _CATALOG.register(source, metadata)\n",
        encoding="utf-8",
    )
    (repo_dir / "h3_ui" / "asset_index.py").write_text(
        "import json\nfrom pathlib import Path\nfrom time import time_ns\nfrom h3_app.media_catalog import get_media_catalog\n"
        "class AssetIndex:\n"
        "    def __init__(self, store, list_paths, *, catalog=None):\n"
        "        self.store, self.list_paths, self.catalog = store, list_paths, (catalog or get_media_catalog())\n"
        "    def rebuild(self):\n"
        "        seen, recs = [], []\n"
        "        for src in self.list_paths('Video'):\n"
        "            sidecar = Path(str(src) + '.settings.json')\n"
        "            snap = json.loads(sidecar.read_text(encoding='utf-8')) if sidecar.is_file() else {}\n"
        "            r = self.catalog.prepare(src, snap)\n"
        "            if r: recs.append(r); seen.append(str(r[0]))\n"
        "        if recs: self.store.index_assets(recs)\n"
        "        self.store.reconcile_catalog(seen, self.catalog.roots, started_ns=time_ns())\n"
        "        yield f'Historical scan complete: {len(seen)} files.'\n",
        encoding="utf-8",
    )
    (repo_dir / "h3_ui" / "application.py").write_text(
        "from dataclasses import dataclass, replace\nfrom pathlib import Path\nimport os\n"
        "from h3_app.workspace_store import WorkspaceStore\nfrom h3_app.media_catalog import configure_media_catalog\n"
        "@dataclass(frozen=True)\nclass RuntimeConfig:\n"
        "    comfy_dir: Path\n    outputs_dir: Path\n"
        "    input_root: Path | None = None\n    output_root: Path | None = None\n    thumbnail_root: Path | None = None\n"
        "    @property\n    def input_dir(self): return self.input_root or (self.comfy_dir / 'input')\n"
        "    @property\n    def output_dir(self): return self.output_root or (self.comfy_dir / 'output')\n"
        "    @property\n    def gallery_thumbnails_dir(self): return self.thumbnail_root or (self.outputs_dir / '.gallery_thumbnails')\n"
        "SCRIPT_DIR = Path(__file__).resolve().parents[1]\nCOMFY_DIR = (SCRIPT_DIR / 'h3' / 'ComfyUI').resolve()\n"
        "OUTPUTS_DIR = Path(os.environ.get('GRADIO_OUTPUT_DIR', str(SCRIPT_DIR / 'h3' / 'gradio_outputs'))).resolve()\n"
        "RUNTIME = RuntimeConfig(comfy_dir=COMFY_DIR, outputs_dir=OUTPUTS_DIR)\n"
        "INPUT_DIR, OUTPUT_DIR, GALLERY_THUMBNAILS_DIR = RUNTIME.input_dir, RUNTIME.output_dir, RUNTIME.gallery_thumbnails_dir\n"
        "class _Jobs: store = None\nJOBS = _Jobs()\n"
        "def _runtime_config():\n"
        "    return replace(RUNTIME, input_root=INPUT_DIR, output_root=OUTPUT_DIR,\n"
        "                   outputs_dir=OUTPUTS_DIR, thumbnail_root=GALLERY_THUMBNAILS_DIR)\n"
        "class _Media:\n"
        "    @staticmethod\n    def list_media_paths(mode):\n"
        "        if mode != 'Video': return []\n"
        "        rt = _runtime_config(); out = []\n"
        "        for r in (rt.output_dir.resolve(), rt.outputs_dir.resolve()):\n"
        "            if r.is_dir(): out.extend(sorted(r.rglob('*.mp4')))\n"
        "        return out\n"
        "MEDIA = _Media()\n"
        "def build_ui(*_a, **_kw):\n"
        "    JOBS.store = WorkspaceStore(os.environ['H3_WORKSPACE_DIR'])\n"
        "    configure_media_catalog(JOBS.store, _runtime_config); return {'ok': True}\n"
        "def main():\n    import argparse; argparse.ArgumentParser().parse_args(); build_ui()\n",
        encoding="utf-8",
    )


class MiniMaxH3SyncRegressionTests(unittest.TestCase):
    def test_patch_runner_injects_rebind_after_setup_git_reset_not_only_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _sync_py, mod = _materialize_sync_module(root)
            mod.rebind_all(root, check_git=False)
            comfy_dir = root / "minimax-h3" / "h3" / "ComfyUI"
            runner = root / "minimax-h3" / "run_h3.sh"
            state_log = root / "order.log"
            runner.write_text(
                "#!/usr/bin/env bash\nset -Eeuo pipefail\n"
                f'SCRIPT_DIR="{root / "minimax-h3"}"\nCOMFY_DIR="{comfy_dir}"\nPYTHON_BIN="{sys.executable}"\n'
                'COMFY_PORT="8188"\nGRADIO_SERVER_PORT="7860"\nCOMFY_URL="http://127.0.0.1:8188"\n'
                'free_port() { :; }\nlog() { printf "[h3-run] %s\\n" "$*"; }\n'
                'cleanup() {\n  local status=$?\n  free_port "$GRADIO_SERVER_PORT"\n  free_port "$COMFY_PORT"\n  exit "$status"\n}\n'
                'trap cleanup EXIT INT TERM\n'
                'rm -rf "$COMFY_DIR/output" && mkdir -p "$COMFY_DIR/output"\n'
                'touch "$COMFY_DIR/output/_output_images_will_be_put_here"\n'
                'free_port "$COMFY_PORT"\nfree_port "$GRADIO_SERVER_PORT"\n'
                'log "Setup finished after 5s; starting ComfyUI at $COMFY_URL"\n'
                f'if [[ -L "$COMFY_DIR/output" ]]; then echo "comfy_symlink=1" >> "{state_log}"; else echo "comfy_symlink=0" >> "{state_log}"; fi\n'
                '(\n  cd "$COMFY_DIR"\n  exec "$PYTHON_BIN" -c "pass" \\\n    --enable-cors-header "*"\n) &\nCOMFY_PID=$!\n'
                'log "Starting Gradio"\n'
                'PYTHONPATH="$SCRIPT_DIR:${PYTHONPATH:-}" "$PYTHON_BIN" -u "$SCRIPT_DIR/gradio_app.py" &\nGRADIO_PID=$!\n'
                'wait "$COMFY_PID" "$GRADIO_PID" || true\n',
                encoding="utf-8",
            )
            (root / "minimax-h3" / "gradio_app.py").write_text("print('legacy')\n", encoding="utf-8")
            _write_fake_h3_repo(root / "minimax-h3")

            mod.patch_runner(root, runner)
            patched = runner.read_text(encoding="utf-8")
            cleanup_block, after_cleanup = patched.split("trap cleanup EXIT INT TERM", 1)
            self.assertNotIn("--rebind", cleanup_block)
            self.assertLess(after_cleanup.index("--rebind"), after_cleanup.index('log "Setup finished'))
            self.assertIn("--launch-ui", after_cleanup)

            env = dict(os.environ, H3_WORKSPACE_DIR=str(root / "h3-local" / "workspace"))
            run_res = subprocess.run(["bash", str(runner)], env=env, text=True, capture_output=True)
            self.assertEqual(run_res.returncode, 0, run_res.stderr)
            self.assertIn("comfy_symlink=1", state_log.read_text(encoding="utf-8"))
            self.assertTrue((comfy_dir / "output").is_symlink())

    def test_fuse_write_failure_leaving_same_size_ghost_is_retried_until_committed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _sync_py, mod = _materialize_sync_module(root)
            drive_base = root / "drive" / "MyDrive" / "MiniMax-H3"
            drive_base.mkdir(parents=True)
            mod.restore(root)

            vid_name = "fl2va_1795843694_421eb858711441ad93ceb049d9d5a2e0_00001_.mp4"
            local_vid = root / "h3-local" / "output" / "h3" / vid_name
            local_vid.parent.mkdir(parents=True, exist_ok=True)
            payload = b"video-bytes-" * 1024
            local_vid.write_bytes(payload)
            (root / "h3-local" / "output" / "h3" / (vid_name + ".settings.json")).write_text('{"schema_version":1}', encoding="utf-8")

            drive_vid = drive_base / "output" / "h3" / vid_name
            real_copyfile, real_copyfileobj = mod.shutil.copyfile, mod.shutil.copyfileobj
            armed = {"on": True}

            def _inject_fuse_ghost():
                drive_vid.parent.mkdir(parents=True, exist_ok=True)
                drive_vid.write_bytes(b"\x00" * len(payload))
                raise OSError(5, "Input/output error on FUSE close")

            def flaky_copyfile(s, d, *a, **kw):
                if armed["on"] and vid_name in str(d):
                    armed["on"] = False
                    _inject_fuse_ghost()
                return real_copyfile(s, d, *a, **kw)

            def flaky_copyfileobj(fs, fd, *a, **kw):
                if armed["on"] and vid_name in getattr(fd, "name", ""):
                    armed["on"] = False
                    _inject_fuse_ghost()
                return real_copyfileobj(fs, fd, *a, **kw)

            mod.shutil.copyfile, mod.shutil.copyfileobj = flaky_copyfile, flaky_copyfileobj
            try:
                mod.sync_once(root, min_age=0.0, last_db_mtime=0.0)
            finally:
                mod.shutil.copyfile, mod.shutil.copyfileobj = real_copyfile, real_copyfileobj

            mod.sync_once(root, min_age=0.0, last_db_mtime=0.0)
            self.assertEqual(drive_vid.read_bytes(), payload)

    def test_media_catalog_real_path_auto_registers_and_survives_second_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _sync_py, mod = _materialize_sync_module(root)
            repo_dir = root / "minimax-h3"
            _write_fake_h3_repo(repo_dir)
            drive_base = root / "drive" / "MyDrive" / "MiniMax-H3"
            (drive_base / "output" / "h3").mkdir(parents=True)
            (drive_base / "output" / "h3" / "hist_001.mp4").write_bytes(b"hist-mp4")
            (drive_base / "output" / "h3" / "hist_001.mp4.settings.json").write_text('{"schema_version":1,"family":"MiniMax H3"}', encoding="utf-8")
            with contextlib.closing(sqlite3.connect(drive_base / "workspace.sqlite3")) as conn, conn:
                conn.executescript("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                                   "INSERT INTO settings VALUES ('owner_secret', 'keep-me');")

            mod.restore(root)
            sys.path.insert(0, str(repo_dir))
            try:
                app = mod._install_h3_hooks(root, repo_dir)
                app.build_ui()
                from h3_app import media_catalog as mc
                rows, total = mc.catalog_inventory("Video", 48)
                self.assertEqual((total, rows[0]["path"].endswith("hist_001.mp4")), (1, True))

                comfy_out = repo_dir / "h3" / "ComfyUI" / "output"
                if comfy_out.is_symlink():
                    comfy_out.unlink()
                comfy_out.mkdir(parents=True, exist_ok=True)
                new_vid = root / "h3-local" / "output" / "h3" / "new_002.mp4"
                new_vid.write_bytes(b"new-mp4")
                mc.register_created_media(new_vid, {"family": "MiniMax H3"})
                self.assertEqual(mc.catalog_inventory("Video", 48)[1], 2)
                mod.sync_once(root, min_age=0.0, last_db_mtime=0.0)
            finally:
                os.environ.pop("H3_WORKSPACE_DIR", None)
                os.environ.pop("GRADIO_OUTPUT_DIR", None)
                sys.path.remove(str(repo_dir))
                for k in [k for k in sys.modules if k.startswith(("h3_app", "h3_ui"))]:
                    sys.modules.pop(k, None)

            shutil.rmtree(root / "h3-local")
            shutil.rmtree(repo_dir)
            _sync_py2, mod2 = _materialize_sync_module(root)
            _write_fake_h3_repo(repo_dir)
            ws_db = root / "h3-local" / "workspace" / "workspace.sqlite3"
            ws_db.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.closing(sqlite3.connect(ws_db)) as conn, conn:
                conn.executescript("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                                   "CREATE TABLE assets (id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,"
                                   " modified REAL NOT NULL, available INTEGER NOT NULL, metadata TEXT NOT NULL);"
                                   "INSERT INTO settings VALUES ('owner_secret', 'empty-instance');")
            mod2.sync_once(root, min_age=0.0, last_db_mtime=0.0)
            with contextlib.closing(sqlite3.connect(drive_base / "workspace.sqlite3")) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 2)

            mod2.restore(root)
            sys.path.insert(0, str(repo_dir))
            try:
                app2 = mod2._install_h3_hooks(root, repo_dir)
                app2.build_ui()
                from h3_app import media_catalog as mc2
                self.assertEqual(mc2.catalog_inventory("Video", 48)[1], 2)
            finally:
                os.environ.pop("H3_WORKSPACE_DIR", None)
                os.environ.pop("GRADIO_OUTPUT_DIR", None)
                sys.path.remove(str(repo_dir))
                for k in [k for k in sys.modules if k.startswith(("h3_app", "h3_ui"))]:
                    sys.modules.pop(k, None)

    def test_migrate_apps_upgrades_v2_minimax_h3_profile_to_v4(self):
        v2_h3 = dict(_load_h3_profile(), start_cmd="cat <<'CRYO_H3_SYNC' > /content/h3_drive_sync.py\n"
                     "HOOK_TAG = '# CRYO_H3_REBIND_HOOK'\n--patch-runner\nCRYO_H3_SYNC\nbash /content/minimax-h3/run_h3.sh")
        migrated, notes = config.migrate_apps({"minimax-h3": v2_h3})
        self.assertEqual(len(notes), 1)
        self.assertIn("CRYO_H3_REBIND_V4", migrated["minimax-h3"]["start_cmd"])
        self.assertIn("--launch-ui", migrated["minimax-h3"]["start_cmd"])
        self.assertIn("--restore-core", migrated["minimax-h3"]["start_cmd"])
        self.assertEqual(config.migrate_apps(migrated), (migrated, []))


if __name__ == "__main__":
    unittest.main()
