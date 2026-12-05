# -*- coding: utf-8 -*-
"""销毁（强制停止）语义的单元测试：掐保活、断隧道、立刻 `colab stop`，全部 mock 隔离。"""
from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import session_manager, web_console
from tests._helpers import CryoTestCase, valid_cfg


class DestroyTests(CryoTestCase):
    """销毁不接受保活心跳等待：状态先变 stopping，收尾后变 stopped。"""

    def test_destroy_wait_sets_stopped_and_stops_keepalive(self):
        ctx = session_manager.SessionContext("demo")
        ctx.status, ctx.stage = "running", "ready"
        ctx.tunnel = mock.Mock()
        with mock.patch.dict(session_manager.SESSION_REGISTRY, {"demo": ctx}, clear=False), \
                mock.patch.object(session_manager, "safe_stop_session") as stop, \
                mock.patch.object(session_manager, "terminate_tunnel") as kill:
            session_manager.destroy_app("demo", wait=True)
        self.assertTrue(ctx.stop_event.is_set())
        kill.assert_called_once_with(ctx)
        stop.assert_called_once_with("demo")
        self.assertEqual((ctx.status, ctx.last_message), ("stopped", "实例已销毁"))

    def test_destroy_without_context_still_stops_orphan_session(self):
        session_manager.SESSION_REGISTRY.pop("orphan", None)
        with mock.patch.object(session_manager, "safe_stop_session") as stop:
            session_manager.destroy_app("orphan", wait=True)
        stop.assert_called_once_with("orphan")

    def test_destroy_async_returns_before_colab_stop_finishes(self):
        gate, done = threading.Event(), threading.Event()

        def slow_stop(_name):
            gate.set()
            done.wait(2)

        ctx = session_manager.SessionContext("demo")
        with mock.patch.dict(session_manager.SESSION_REGISTRY, {"demo": ctx}, clear=False), \
                mock.patch.object(session_manager, "safe_stop_session", side_effect=slow_stop), \
                mock.patch.object(session_manager, "terminate_tunnel"):
            session_manager.destroy_app("demo", wait=False)
            self.assertEqual(ctx.status, "stopping")
            self.assertTrue(gate.wait(2))
            done.set()
        for _ in range(100):
            if ctx.status == "stopped":
                break
            time.sleep(0.02)
        self.assertEqual(ctx.status, "stopped")

    def test_destroy_endpoint_and_page_button(self):
        request = SimpleNamespace(headers={"host": "127.0.0.1:9000", "x-cryo-token": web_console.CRYO_TOKEN})
        with mock.patch.object(web_console.config, "load_apps", return_value={"demo": valid_cfg()}), \
                mock.patch.object(web_console.session_manager, "destroy_app") as destroy:
            self.assertEqual(web_console.api_destroy("demo", request), {"status": "destroying"})
        destroy.assert_called_once_with("demo", wait=False)
        with mock.patch.object(web_console.config, "load_apps", return_value={}):
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console.api_destroy("ghost", request)
        self.assertEqual(caught.exception.status_code, 404)
        self.assertIn("api/destroy/", web_console.PAGE)
        self.assertNotIn('"/api/', web_console.PAGE)
        self.assertIn("销毁", web_console.PAGE)


if __name__ == "__main__":
    unittest.main()
