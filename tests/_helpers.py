# -*- coding: utf-8 -*-
"""跨测试模块共享夹具：纯内存或独立临时目录，不写仓库共享路径、不发网络、不起子进程。"""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cryo_colab import colab_cli, config, user_store


def valid_cfg(**overrides):
    cfg = {
        "gpu": "L4",
        "remote_port": 8188,
        "local_port": 8188,
        "idle_timeout_min": 20,
        "max_cu_cap": 5.0,
        "mount_drive": False,
        "work_dir": "/content/demo",
        "always_cmd": "true",
        "init_build_cmd": "echo build",
        "aria2_models": [
            "https://example.com/model.gguf|/content/demo|model.gguf",
        ],
        "start_cmd": "python3 app.py --port 8188",
        "expose_mode": "local",
    }
    cfg.update(overrides)
    return cfg


class CryoTestCase(unittest.TestCase):
    """每个用例独占临时 CONFIG_PATH，避免 load_apps/save_apps 触碰仓库根 apps.json。"""

    def setUp(self):
        super().setUp()
        colab_cli.invalidate_snapshots()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config_dir = Path(tmp.name)
        self.config_path = self.config_dir / "apps.json"
        patcher = mock.patch.object(config, "CONFIG_PATH", self.config_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        auth_patcher = mock.patch.object(user_store, "AUTH_DB_PATH", self.config_dir / "auth.db")
        auth_patcher.start()
        self.addCleanup(auth_patcher.stop)

    def allow_public_https(self):
        patcher = mock.patch.object(config, "_assert_public_https")
        fake = patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def patch_env(self, **values):
        patcher = mock.patch.dict(os.environ, values, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)


class FakeProc:
    """按预置行产出 stdout 的假子进程；rc 可配，stdout 换成 BlockingStream 可模拟挂死。"""

    def __init__(self, lines, rc):
        self.stdout = io.StringIO("".join(lines))
        self._rc, self.killed = rc, False

    def wait(self, timeout=None):
        return self._rc

    def kill(self):
        self.killed, self._rc = True, -9

    def poll(self):
        return self._rc


class BlockingStream:
    """永不产出也永不 EOF 的流：读取线程会一直阻塞，模拟挂死的子进程输出管道。"""

    def __iter__(self):
        threading.Event().wait(30)
        return iter(())


def popen_factory(procs):
    """生成 subprocess.Popen 替身工厂：按调用顺序返回 procs，并记录每次调用的 (cmd, kwargs)。"""
    calls = []

    def factory(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return procs[len(calls) - 1]

    return factory, calls


class FakeHTTPResponse:
    def __init__(self, payload):
        self.payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def read(self, limit=-1):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class FakeOpener:
    def __init__(self, payload):
        self.payload = payload
        self.requests = []
        self.timeouts = []

    def open(self, req, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        return FakeHTTPResponse(self.payload)
