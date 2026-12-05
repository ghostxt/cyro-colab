# -*- coding: utf-8 -*-
"""cryo_colab.web_console 与 cryo_colab.cli 的单元测试。

Web 依赖缺失时使用模块内兼容桩断言；外部命令 patch `web_console.colab_cli.*`，
会话动作 patch `web_console.session_manager.*`，配置 patch `web_console.config.*`。
所有测试只调用本地函数，不启动真实 uvicorn，也不创建真实 Colab 实例。
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import cli, session_manager, web_console
from tests._helpers import CryoTestCase, valid_cfg


def request_headers(**overrides):
    headers = {"host": "127.0.0.1:9000", "x-cryo-token": web_console.CRYO_TOKEN}
    headers.update(overrides)
    return SimpleNamespace(headers=headers)


class WebCliTestCase(CryoTestCase):
    def setUp(self):
        super().setUp()
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False

    def tearDown(self):
        for ctx in list(session_manager.SESSION_REGISTRY.values()):
            ctx.stop_event.set()
            if ctx.thread is not None and ctx.thread.is_alive():
                ctx.thread.join(5)
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False
        super().tearDown()


class WebGuardTests(WebCliTestCase):
    def test_valid_request_passes(self):
        web_console._guard(request_headers(), True)

    def test_bad_host_rejected(self):
        for host in ("127.0.0.1:8000", "", "localhost"):
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console._guard(request_headers(host=host), True)
            self.assertEqual(caught.exception.status_code, 400)

    def test_host_is_case_insensitive(self):
        web_console._guard(request_headers(host="LocalHost:9000"), True)

    def test_bad_origin_rejected(self):
        with self.assertRaises(web_console.HTTPException) as caught:
            web_console._guard(request_headers(origin="http://evil.example"), True)
        self.assertEqual(caught.exception.status_code, 403)
        web_console._guard(request_headers(origin="http://127.0.0.1:9000/"), True)
        web_console._guard(request_headers(origin="http://localhost:9000"), True)

    def test_token_required_for_api(self):
        for headers in (request_headers(**{"x-cryo-token": "wrong"}),
                        request_headers(**{"x-cryo-token": ""})):
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console._guard(headers, True)
            self.assertEqual(caught.exception.status_code, 403)

    def test_token_not_required_for_page(self):
        web_console._guard(request_headers(**{"x-cryo-token": "wrong"}), False)


class WebEndpointTests(WebCliTestCase):
    def test_web_ui_embeds_token_and_avoids_inner_html(self):
        html = web_console.web_ui(request_headers())
        self.assertIn(json.dumps(web_console.CRYO_TOKEN), html)
        self.assertNotIn("__TOKEN_JSON__", html)
        self.assertNotIn("__WEB_PORT__", html)
        self.assertNotIn("innerHTML", html)
        self.assertNotIn("tactical-reticle", html)
        for required in ("createElement", "textContent", '<textarea id="src"', 'id="expose"', 'id="pub-url"', 'id="note"',
                         'id="g-starting"', 'id="g-rate"', "endpoints", "public_url", "public_base_url", "60000",
                         "Colab 总状态", "启动中的任务", "剩余 CU", "每小时消耗 CU", "添加项目", "项目列表",
                         "备注信息", "status_detail", "api/note/"):
            self.assertIn(required, html, required)
        self.assertNotIn("trycloudflare.com", html)
        self.assertNotIn('"/api/', html)

    def test_web_ui_rejects_bad_host(self):
        with self.assertRaises(web_console.HTTPException):
            web_console.web_ui(request_headers(host="evil.example"))

    def test_api_status_returns_usage_sessions_apps_and_endpoints(self):
        def fake(args, **kwargs):
            if args[0] == "sessions":
                return 0, "[demo] endpoint | Hardware: L4\n"
            return 0, "Current balance: 3.00\nUsage rate: 1.10/hr"

        apps = {
            "demo": valid_cfg(expose_mode="vps", local_port=8080, remote_port=8080),
            "webui": valid_cfg(expose_mode="vps", public_base_url="https://h3.example.com"),
            "legacy": valid_cfg(expose_mode="", start_cmd="python3 app.py --port 7860"),
        }
        ctx = session_manager.get_or_create_context("webui")
        ctx.public_url = "https://h3.example.com"
        ctx.access_url = ctx.public_url
        ctx.status = "running"
        with mock.patch.object(web_console.colab_cli, "capture_colab", side_effect=fake), \
                mock.patch.object(web_console.config, "load_apps", return_value=apps):
            data = web_console.api_status(request_headers())
        self.assertEqual(data["active_sessions"], ["demo"])
        self.assertIn("Hardware: L4", data["sessions"])
        self.assertIn("Usage rate", data["usage"])
        self.assertEqual(data["apps"], apps)
        self.assertEqual(data["endpoints"]["demo"], {
            "expose_mode": "vps", "local_url": "http://127.0.0.1:8080", "public_base_url": "",
            "public_url": "", "access_url": "http://127.0.0.1:8080", "status": "running", "last_message": "",
            "stage": "", "drive_auth_url": "", "cache_state": "", "cache_note": "",
            "idle_auto_stop": False, "idle_timeout_min": 20, "status_detail": "服务运行中"})
        self.assertEqual(data["endpoints"]["webui"], {
            "expose_mode": "vps", "local_url": "http://127.0.0.1:8188", "public_base_url": "https://h3.example.com",
            "public_url": "https://h3.example.com",
            "access_url": "https://h3.example.com", "status": "running", "last_message": "",
            "stage": "", "drive_auth_url": "", "cache_state": "", "cache_note": "",
            "idle_auto_stop": False, "idle_timeout_min": 20, "status_detail": "服务运行中"})
        self.assertEqual(data["endpoints"]["legacy"]["expose_mode"], "vps")
        self.assertEqual(data["summary"], {
            "overall_status": "running", "starting_count": 0, "running_count": 2,
            "active_count": 1, "remaining_cu": 3.0, "hourly_cu": 1.1})

    def test_api_import_and_note_update(self):
        cfg = dict(valid_cfg(), note="旧备注")
        with mock.patch.object(web_console.config, "load_apps", return_value={"demo": cfg}), \
                mock.patch.object(web_console.config, "save_apps") as save:
            res = web_console.api_note("demo", web_console.NoteReq(note="  新备注说明  "), request_headers())
        self.assertEqual(res, {"status": "ok", "note": "新备注说明"})
        save.assert_called_once_with({"demo": dict(cfg, note="新备注说明")})

    def test_api_app_status_and_delete(self):
        apps = {"demo": valid_cfg(expose_mode="local", local_port=8080, remote_port=8080)}
        with mock.patch.object(web_console.colab_cli, "capture_colab", return_value=(0, "[demo] x | Hardware: L4\n")), \
                mock.patch.object(web_console.config, "load_apps", return_value=dict(apps)), \
                mock.patch.object(web_console.config, "save_apps") as save, \
                mock.patch.object(web_console.session_manager, "request_stop") as stop:
            detail = web_console.api_app_status("demo", request_headers())
            self.assertTrue(detail["session_alive"])
            self.assertEqual(detail["endpoint"]["local_url"], "http://127.0.0.1:8080")
            self.assertEqual(web_console.api_delete("demo", request_headers()), {"status": "deleted"})
        stop.assert_called_once_with("demo")
        save.assert_called_once_with({})

    def test_api_import_saves_parsed_config(self):
        parsed = valid_cfg()
        with mock.patch.object(web_console.notebook_parser, "fetch_notebook", return_value={"cells": []}), \
                mock.patch.object(web_console.notebook_parser, "parse_ipynb_static", return_value=parsed), \
                mock.patch.object(web_console.config, "load_apps", return_value={}), \
                mock.patch.object(web_console.config, "save_apps") as save:
            result = web_console.api_import(
                web_console.ImportReq(app_name="demo", source="https://example.com/x.ipynb",
                                      gpu="l4", use_ai=False, expose_mode=" TryCloudflare ",
                                      public_base_url="https://h3.example.com/", note=" 测试备注 "),
                request_headers())
        self.assertEqual((result["status"], result["config"]["expose_mode"], result["config"]["public_base_url"], result["config"]["note"]),
                         ("ok", "vps", "https://h3.example.com", "测试备注"))
        save.assert_called_once_with({"demo": result["config"]})

    def test_api_import_rejects_invalid_expose_mode(self):
        with mock.patch.object(web_console.notebook_parser, "fetch_notebook", return_value={"cells": []}), \
                mock.patch.object(web_console.notebook_parser, "parse_ipynb_static", return_value=valid_cfg()), \
                mock.patch.object(web_console.config, "save_apps") as save:
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console.api_import(
                    web_console.ImportReq(app_name="demo", source="https://example.com/x.ipynb", expose_mode="ngrok"),
                    request_headers())
        self.assertEqual(caught.exception.status_code, 400)
        save.assert_not_called()

    def test_api_import_uses_llm_when_requested(self):
        with mock.patch.object(web_console.notebook_parser, "fetch_notebook", return_value={"cells": []}), \
                mock.patch.object(web_console.notebook_parser, "parse_ipynb_llm", return_value=valid_cfg()) as llm, \
                mock.patch.object(web_console.notebook_parser, "parse_ipynb_static") as static, \
                mock.patch.object(web_console.config, "load_apps", return_value={}), \
                mock.patch.object(web_console.config, "save_apps"):
            web_console.api_import(
                web_console.ImportReq(app_name="demo", source="https://example.com/x.ipynb", gpu="L4", use_ai=True),
                request_headers())
        llm.assert_called_once()
        static.assert_not_called()

    def test_api_import_rejects_invalid_name(self):
        with mock.patch.object(web_console.config, "load_apps", return_value={}), \
                mock.patch.object(web_console.config, "save_apps") as save:
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console.api_import(
                    web_console.ImportReq(app_name="../evil", source="https://example.com/x.ipynb", gpu="L4", use_ai=False),
                    request_headers())
        self.assertEqual(caught.exception.status_code, 400)
        save.assert_not_called()

    def test_api_import_wraps_parser_failure(self):
        with mock.patch.object(web_console.notebook_parser, "fetch_notebook", side_effect=ValueError("bad notebook")), \
                mock.patch.object(web_console.config, "save_apps") as save:
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console.api_import(
                    web_console.ImportReq(app_name="demo", source="https://example.com/x.ipynb", gpu="L4", use_ai=False),
                    request_headers())
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("bad notebook", caught.exception.detail)
        save.assert_not_called()

    def test_thread_launch_swallows_errors(self):
        with mock.patch.object(web_console.session_manager, "launch_app",
                               side_effect=RuntimeError("boom")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            web_console._thread_launch("demo")
        self.assertIn("boom", out.getvalue())

    def test_api_start_spawns_worker_and_rejects_duplicate(self):
        gate, entered = threading.Event(), threading.Event()

        def blocking_launch(app_name):
            entered.set()
            gate.wait(5)

        ctx = None
        try:
            with mock.patch.object(web_console.config, "load_apps",
                                   return_value={"demo": valid_cfg()}), \
                    mock.patch.object(web_console.session_manager, "launch_app",
                                      side_effect=blocking_launch):
                self.assertEqual(web_console.api_start("demo", request_headers()),
                                 {"status": "starting"})
                self.assertTrue(entered.wait(5))
                with self.assertRaises(web_console.HTTPException) as caught:
                    web_console.api_start("demo", request_headers())
                self.assertEqual(caught.exception.status_code, 409)
                ctx = session_manager.SESSION_REGISTRY["demo"]
                self.assertFalse(ctx.thread.daemon)
        finally:
            gate.set()
            if ctx is not None and ctx.thread is not None:
                ctx.thread.join(5)

    def test_api_start_unknown_app_404_and_invalid_name_400(self):
        with mock.patch.object(web_console.config, "load_apps", return_value={}):
            with self.assertRaises(web_console.HTTPException) as caught:
                web_console.api_start("ghost", request_headers())
        self.assertEqual(caught.exception.status_code, 404)
        with self.assertRaises(web_console.HTTPException) as caught:
            web_console.api_start("../evil", request_headers())
        self.assertEqual(caught.exception.status_code, 400)

    def test_api_stop_calls_request_stop_and_validates_name(self):
        with mock.patch.object(web_console.session_manager, "request_stop") as stop:
            self.assertEqual(web_console.api_stop("demo", request_headers()),
                             {"status": "stopped"})
        stop.assert_called_once_with("demo")
        with self.assertRaises(web_console.HTTPException) as caught:
            web_console.api_stop("bad name", request_headers())
        self.assertEqual(caught.exception.status_code, 400)

    def test_lifespan_calls_stop_everything_on_exit(self):
        async def run_lifespan():
            async with web_console._lifespan(None):
                pass

        with mock.patch.object(web_console.session_manager, "stop_everything") as stop:
            asyncio.run(run_lifespan())
        stop.assert_called_once()

    @unittest.skipIf(web_console.HAVE_WEB_DEPS, "fastapi 已安装，无法验证缺依赖提示")
    def test_serve_without_web_deps_prints_install_hint(self):
        err = io.StringIO()
        with mock.patch.object(web_console.config, "load_apps", return_value={}), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                web_console.serve()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("python3 -m pip install fastapi uvicorn pydantic", err.getvalue())

    @unittest.skipUnless(web_console.HAVE_WEB_DEPS, "需要已安装 fastapi/uvicorn")
    def test_serve_runs_uvicorn_and_cleans_up(self):
        with mock.patch.object(web_console.config, "load_apps", return_value={}), \
                mock.patch.object(web_console.uvicorn, "run") as run, \
                mock.patch.object(web_console.session_manager, "stop_everything") as stop, \
                contextlib.redirect_stdout(io.StringIO()):
            web_console.serve()
        run.assert_called_once_with(web_console.app, host="0.0.0.0", port=9000)
        stop.assert_called_once()


class CliEntryTests(WebCliTestCase):
    def test_cli_import_saves_and_rejects_bad_name(self):
        parsed = valid_cfg()
        with mock.patch.object(cli.notebook_parser, "fetch_notebook", return_value={"cells": []}), \
                mock.patch.object(cli.notebook_parser, "parse_ipynb_static", return_value=parsed), \
                mock.patch.object(cli.config, "load_apps", return_value={}), \
                mock.patch.object(cli.config, "save_apps") as save, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            cli.cli_import("demo", "https://example.com/x.ipynb", "L4")
            save.assert_called_once_with({"demo": parsed})
            self.assertIn('"gpu": "L4"', out.getvalue())
            save.reset_mock()
            with self.assertRaises(ValueError):
                cli.cli_import("../evil", "https://example.com/x.ipynb", "L4")
            save.assert_not_called()

    def test_main_usage_error_exits_two(self):
        for argv in (["CryoColab.py", "bogus"], ["CryoColab.py", "up"],
                     ["CryoColab.py", "down"], ["CryoColab.py", "import", "demo"]):
            with mock.patch.object(cli.sys, "argv", argv), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    cli.main()
            self.assertEqual(caught.exception.code, 2)

    def test_main_dispatches_up_down_and_import(self):
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "up", "demo"]), \
                mock.patch.object(cli.session_manager, "launch_app") as up:
            cli.main()
        up.assert_called_once_with("demo")
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "down", "demo"]), \
                mock.patch.object(cli.session_manager, "request_stop") as down:
            cli.main()
        down.assert_called_once_with("demo")
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "import", "demo", "src.ipynb"]), \
                mock.patch.object(cli, "cli_import") as imp:
            cli.main()
        imp.assert_called_once_with("demo", "src.ipynb", "")
        with mock.patch.object(cli.sys, "argv",
                               ["CryoColab.py", "import", "demo", "src.ipynb", "T4"]), \
                mock.patch.object(cli, "cli_import") as imp:
            cli.main()
        imp.assert_called_once_with("demo", "src.ipynb", "T4")

    def test_main_defaults_to_web_and_entrypoint_contract(self):
        for argv in (["CryoColab.py"], ["CryoColab.py", "web"]):
            with mock.patch.object(cli.sys, "argv", argv), mock.patch.object(cli.web_console, "serve") as serve:
                cli.main()
            serve.assert_called_once()
        self.assertTrue(callable(cli.main))


if __name__ == "__main__":
    unittest.main()
