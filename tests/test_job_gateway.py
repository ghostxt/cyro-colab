# -*- coding: utf-8 -*-
"""通用异步任务网关（Colab / Kaggle 统一，auth.db + 本地落盘，单应用并发 1）单元测试。"""
from __future__ import annotations

import asyncio, http.server, json, threading, time, typing, unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import config, job_gateway, kaggle_bridge, session_manager, user_store, web_console
from tests._helpers import CryoTestCase, valid_cfg


def _req(body: bytes = b"", *, query=None, token=None, cookie="", host="127.0.0.1:9000", **extra):
    headers = {"host": host}
    if token is not None: headers["x-cryo-token"] = token
    elif not cookie: headers["x-cryo-token"] = web_console.CRYO_TOKEN
    if cookie: headers["cookie"] = cookie
    headers.update(extra)
    return SimpleNamespace(headers=headers, query_params=dict(query or {}), body=body)


def _resp_json(resp) -> dict:
    if isinstance(resp, dict): return resp
    return json.loads(resp.body.decode("utf-8") if isinstance(resp.body, bytes) else str(resp.body))


def _resp_bytes(resp) -> bytes:
    if hasattr(resp, "body") and isinstance(resp.body, (bytes, bytearray)): return bytes(resp.body)
    with open(resp.path, "rb") as fh: return fh.read()


def _wait_terminal(job_id: str, req, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        info = job_gateway.api_get_job(job_id, req)
        if info["status"] in {"succeeded", "failed", "canceled"}: return info
        time.sleep(0.02)
    raise AssertionError("job did not finish in time: " + job_id)


def _start_mock_server(handler_cls):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


class JobGatewayTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()
        session_manager.SESSION_REGISTRY.clear(); session_manager.STOP_ALL.clear(); session_manager._STOPPING = False
        job_gateway.reset_gateway_state(); user_store.reset_rate_limits()

    def tearDown(self):
        job_gateway.shutdown_workers(); job_gateway.reset_gateway_state()
        for ctx in list(session_manager.SESSION_REGISTRY.values()):
            ctx.stop_event.set()
            if ctx.thread is not None and ctx.thread.is_alive(): ctx.thread.join(2)
        session_manager.SESSION_REGISTRY.clear(); session_manager.STOP_ALL.clear(); session_manager._STOPPING = False
        super().tearDown()

    def test_register_routes_exposes_fastapi_request_hints(self):
        recorded = {}
        class FakeApp:
            def get(self, p): return lambda fn: recorded.setdefault(("GET", p), fn) or fn
            def post(self, p): return lambda fn: recorded.setdefault(("POST", p), fn) or fn
        job_gateway.register_routes(FakeApp())
        for key in (("POST", "/api/jobs/{app_name}"), ("GET", "/api/jobs"), ("GET", "/api/jobs/{job_id}"),
                    ("GET", "/api/jobs/{job_id}/result"), ("POST", "/api/jobs/{job_id}/cancel")):
            self.assertIn(key, recorded)
            self.assertIs(typing.get_type_hints(recorded[key])["request"], job_gateway.Request, key)

    def test_warm_binary_passthrough_and_header_isolation(self):
        seen, wav_bytes = [], b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00DATA\x01\x02\x03"
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): return
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                if self.path == "/empty":
                    self.send_response(204); self.end_headers(); return
                self.send_response(200); self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Disposition", 'inline; filename="out.wav"')
                self.send_header("Content-Length", str(len(wav_bytes))); self.end_headers(); self.wfile.write(wav_bytes)
        srv, port = _start_mock_server(Handler)
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        apps = {"ktts": config.normalize_cfg({
            "provider": "kaggle", "gpu": "T4x2", "local_port": port, "remote_port": port, "work_dir": "/content/tts", "start_cmd": "exec app"})}
        session_manager.get_or_create_context("ktts").status = "running"
        req = _req(b'{"text":"hello"}', query={"path": "/v1/audio/speech?voice=a", "method": "POST", "after": "keep"},
                   token=web_console.CRYO_TOKEN, cookie="cryo_session=secret-cookie",
                   **{"content-type": "application/json", "x-cryo-forward-authorization": "Bearer up-tok"})
        with mock.patch.object(config, "load_apps", return_value=apps):
            sub = asyncio.run(job_gateway.api_submit_job("ktts", req))
            self.assertEqual(sub.status_code, 202)
            payload = _resp_json(sub)
            self.assertEqual((payload["provider"], payload["status"]), ("kaggle", "queued"))
            info = _wait_terminal(payload["job_id"], _req())
            self.assertEqual((info["status"], info["upstream_status"], info["result_content_type"], info["result_ready"]),
                             ("succeeded", 200, "audio/wav", True))
            res = job_gateway.api_get_job_result(payload["job_id"], _req())
            self.assertEqual(_resp_bytes(res), wav_bytes)
            hdrs = {k.lower(): v for k, v in dict(res.headers).items()}
            self.assertEqual((hdrs.get("x-cryo-upstream-status"), hdrs.get("content-disposition")), ("200", 'inline; filename="out.wav"'))
            j2 = _resp_json(asyncio.run(job_gateway.api_submit_job("ktts", _req(b"", query={"path": "/empty"}))))["job_id"]
            info2 = _wait_terminal(j2, _req())
            self.assertEqual((info2["status"], info2["upstream_status"], info2["result_bytes"]), ("succeeded", 204, 0))
            self.assertEqual(_resp_bytes(job_gateway.api_get_job_result(j2, _req())), b"")
        self.assertEqual((seen[0][0], seen[0][2], seen[0][1].get("authorization")), ("/v1/audio/speech?voice=a", b'{"text":"hello"}', "Bearer up-tok"))
        self.assertNotIn("x-cryo-token", seen[0][1]); self.assertNotIn("cookie", seen[0][1])

    def test_cold_start_serial_queue_and_after_policies(self):
        in_flight, order, lock = {"cur": 0, "max": 0}, [], threading.Lock()
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): return
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
                with lock:
                    in_flight["cur"] += 1; in_flight["max"] = max(in_flight["max"], in_flight["cur"]); order.append("start:" + body)
                time.sleep(0.08)
                with lock: order.append("end:" + body); in_flight["cur"] -= 1
                out = ("ok:" + body).encode("utf-8")
                self.send_response(200); self.send_header("Content-Type", "text/plain"); self.send_header("Content-Length", str(len(out)))
                self.end_headers(); self.wfile.write(out)
        srv, port = _start_mock_server(Handler)
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        apps = {"colab_app": config.normalize_cfg(valid_cfg(local_port=port, remote_port=port, aria2_models=[], idle_timeout_min=15))}
        launches = []
        def fake_launch(name):
            launches.append(name); ctx = session_manager.get_or_create_context(name)
            ctx.status = "starting"; time.sleep(0.05); ctx.status = "running"; ctx.stop_event.wait(3.0)
        with mock.patch.object(config, "load_apps", return_value=apps), \
                mock.patch.object(session_manager, "launch_app", side_effect=fake_launch), \
                mock.patch.object(session_manager, "request_stop") as req_stop:
            j1 = _resp_json(asyncio.run(job_gateway.api_submit_job("colab_app", _req(b"1", query={"path": "/run", "after": "stop"}))))["job_id"]
            j2 = _resp_json(asyncio.run(job_gateway.api_submit_job("colab_app", _req(b"2", query={"path": "/run", "after": "keep"}))))["job_id"]
            self.assertEqual((_wait_terminal(j1, _req())["status"], _wait_terminal(j2, _req())["status"]), ("succeeded", "succeeded"))
            self.assertEqual((launches, in_flight["max"], order), (["colab_app"], 1, ["start:1", "end:1", "start:2", "end:2"]))
            req_stop.assert_not_called()
            ctx = session_manager.get_or_create_context("colab_app")
            self.assertEqual((ctx.idle_auto_stop, ctx.idle_timeout_min), (True, 15))
            j3 = _resp_json(asyncio.run(job_gateway.api_submit_job("colab_app", _req(b"3", query={"path": "/run", "after": "stop"}))))["job_id"]
            self.assertEqual(_wait_terminal(j3, _req())["status"], "succeeded")
            deadline = time.time() + 2.0
            while not req_stop.called and time.time() < deadline: time.sleep(0.02)
            req_stop.assert_called_once_with("colab_app"); ctx.stop_event.set()

    def test_sqlite_persistence_reconcile_and_spool_ttl_410(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): return
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0)); out = b'{"ok":true}'
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out)))
                self.end_headers(); self.wfile.write(out)
        srv, port = _start_mock_server(Handler)
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        apps = {"demo": config.normalize_cfg(valid_cfg(local_port=port, remote_port=port, aria2_models=[]))}
        session_manager.get_or_create_context("demo").status = "running"
        with mock.patch.object(config, "load_apps", return_value=apps):
            jid = _resp_json(asyncio.run(job_gateway.api_submit_job("demo", _req(b"{}", query={"path": "/ok"}))))["job_id"]
            self.assertEqual(_wait_terminal(jid, _req())["status"], "succeeded")
            orphan_id, now = "deadbeef" * 3, time.time()
            with user_store._db() as conn:
                conn.execute("INSERT INTO async_jobs (job_id, app_name, provider, submitted_by, auth_type, target_method, target_path,"
                             " after_policy, timeout_sec, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                             (orphan_id, "demo", "colab", "admin", "api_token", "POST", "/", "keep", 60, "running", now, now))
            self.assertEqual(job_gateway.reconcile_interrupted_jobs(), 1)
            self.assertEqual(job_gateway.api_get_job(orphan_id, _req())["status"], "failed")
            job_gateway.purge_spool(now=time.time() + 7200)
            meta = job_gateway.api_get_job(jid, _req())
            self.assertEqual((meta["status"], meta["result_ready"]), ("succeeded", False))
            with self.assertRaises(web_console.HTTPException) as gone: job_gateway.api_get_job_result(jid, _req())
            self.assertEqual(gone.exception.status_code, 410)

    def test_cancel_queued_and_cold_booting_job(self):
        apps, started_ev = {"demo": config.normalize_cfg(valid_cfg(aria2_models=[]))}, threading.Event()
        def slow_boot(name):
            ctx = session_manager.get_or_create_context(name); ctx.status = "starting"; started_ev.set(); ctx.stop_event.wait(3.0)
        with mock.patch.object(config, "load_apps", return_value=apps), \
                mock.patch.object(session_manager, "launch_app", side_effect=slow_boot), \
                mock.patch.object(session_manager, "request_stop") as req_stop:
            j1 = _resp_json(asyncio.run(job_gateway.api_submit_job("demo", _req(b"a", query={"path": "/a"}))))["job_id"]
            j2 = _resp_json(asyncio.run(job_gateway.api_submit_job("demo", _req(b"b", query={"path": "/b"}))))["job_id"]
            self.assertTrue(started_ev.wait(2.0))
            self.assertEqual(job_gateway.api_cancel_job(j2, _req())["status"], "canceled")
            self.assertEqual(job_gateway.api_cancel_job(j1, _req())["status"], "canceled")
            deadline = time.time() + 2.0
            while not req_stop.called and time.time() < deadline: time.sleep(0.02)
            req_stop.assert_called_once_with("demo"); session_manager.get_or_create_context("demo").stop_event.set()

    def test_rbac_ssrf_and_payload_limits(self):
        user_store.create_user("admin", "AdminPass#123", role="admin")
        user_store.create_user("alice", "AlicePass#123", role="user")
        user_store.create_user("bob", "BobPass#1234", role="user")
        a_tok, a_csrf = user_store.issue_session("alice")
        b_tok, b_csrf = user_store.issue_session("bob")
        apps = {"demo": config.normalize_cfg(valid_cfg(aria2_models=[]))}
        ctx = session_manager.get_or_create_context("demo"); ctx.status, ctx.started_by = "running", "alice"
        with mock.patch.object(config, "load_apps", return_value=apps):
            for bad_path in ("http://evil.com/x", "//evil.com/x", "no-slash", "/bad path", "/a\r\nb"):
                with self.assertRaises(web_console.HTTPException) as err:
                    asyncio.run(job_gateway.api_submit_job("demo", _req(b"", query={"path": bad_path})))
                self.assertEqual(err.exception.status_code, 400, bad_path)
            self.patch_env(CRYO_JOB_MAX_REQ_BYTES="4")
            with self.assertRaises(web_console.HTTPException) as too_big:
                asyncio.run(job_gateway.api_submit_job("demo", _req(b"12345", query={"path": "/ok"})))
            self.assertEqual(too_big.exception.status_code, 413)
            self.patch_env(CRYO_JOB_MAX_REQ_BYTES="1048576")
            with self.assertRaises(web_console.HTTPException) as forbid_stop:
                asyncio.run(job_gateway.api_submit_job("demo", _req(b"x", query={"path": "/ok", "after": "stop"},
                                                                    cookie="cryo_session=" + b_tok, token=b_csrf)))
            self.assertEqual(forbid_stop.exception.status_code, 403)
            with mock.patch.object(job_gateway, "_app_worker_loop"):
                a_job = _resp_json(asyncio.run(job_gateway.api_submit_job(
                    "demo", _req(b"x", query={"path": "/ok"}, cookie="cryo_session=" + a_tok, token=a_csrf))))["job_id"]
            with self.assertRaises(web_console.HTTPException) as fg:
                job_gateway.api_get_job(a_job, _req(cookie="cryo_session=" + b_tok, token=""))
            self.assertEqual(fg.exception.status_code, 403)
            with self.assertRaises(web_console.HTTPException) as fc:
                job_gateway.api_cancel_job(a_job, _req(cookie="cryo_session=" + b_tok, token=b_csrf))
            self.assertEqual(fc.exception.status_code, 403)
            self.assertEqual(job_gateway.api_list_jobs(_req(cookie="cryo_session=" + b_tok, token=""))["jobs"], [])
            self.assertEqual(len(job_gateway.api_list_jobs(_req(cookie="cryo_session=" + a_tok, token=""))["jobs"]), 1)

    def test_watchdog_resets_idle_timer_when_active_jobs_positive(self):
        cfg = config.normalize_cfg(valid_cfg(aria2_models=[], idle_timeout_min=1))
        ctx = session_manager.get_or_create_context("demo")
        ctx.idle_auto_stop, ctx.idle_timeout_min, ctx.active_jobs = True, 1, 1
        ticks, waits = iter([0.0, 400.0, 800.0, 1200.0]), {"n": 0}
        def fake_wait(_sec): waits["n"] += 1; return waits["n"] > 2
        with mock.patch.object(session_manager.time, "time", side_effect=lambda: next(ticks, 1200.0)), \
                mock.patch.object(ctx.stop_event, "wait", side_effect=fake_wait), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", return_value=(0, "GPU_UTIL:0\n")):
            session_manager.keepalive_and_watchdog(ctx, cfg)
        self.assertNotEqual(ctx.end_reason, "idle_timeout")

        kctx = session_manager.get_or_create_context("kdemo")
        kctx.idle_auto_stop, kctx.idle_timeout_min, kctx.active_jobs = True, 1, 1
        kticks, kwaits = iter([0.0, 400.0, 800.0, 1200.0]), {"n": 0}
        def k_wait(_sec): kwaits["n"] += 1; return kwaits["n"] > 2
        kcfg = config.normalize_cfg({"provider": "kaggle", "gpu": "T4x2", "remote_port": 18082,
                                     "work_dir": "/content/a", "start_cmd": "exec app", "idle_timeout_min": 1})
        lease = kaggle_bridge.KaggleLease("kdemo", "tok", time.time())
        with mock.patch.object(kaggle_bridge.time, "time", side_effect=lambda: next(kticks, 1200.0)), \
                mock.patch.object(kctx.stop_event, "wait", side_effect=k_wait), \
                mock.patch.object(kaggle_bridge, "ssh_python", return_value=(0, "GPU_UTIL:0\n")), \
                mock.patch.object(kaggle_bridge.kaggle_cli, "record_kaggle_hours"), \
                mock.patch.object(kaggle_bridge.kaggle_cli, "get_weekly_usage", return_value={"used_hours": 0.0, "limit_hours": 30.0}):
            kaggle_bridge._watchdog_loop(kctx, kcfg, lease, 0, "print(1)")
        self.assertNotEqual(kctx.end_reason, "idle_timeout")


if __name__ == "__main__":
    unittest.main()
