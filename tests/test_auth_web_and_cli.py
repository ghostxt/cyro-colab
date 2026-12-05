# -*- coding: utf-8 -*-
"""Web 登录/多用户权限边界、HTTPS 反代 Cookie、看门狗 CU 记账与 CLI 改密测试。"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import auth_web, cli, session_manager, user_store, web_console
from tests._helpers import CryoTestCase, valid_cfg


def _req(cookie="", token="", host="127.0.0.1:9000", **extra):
    headers = {"host": host}
    if cookie:
        headers["cookie"] = cookie
    if token:
        headers["x-cryo-token"] = token
    headers.update(extra)
    return SimpleNamespace(headers=headers)


def _extract_cookie(resp) -> str:
    raw = (resp.headers.get("set-cookie") or resp.headers.get("Set-Cookie") or "")
    return raw.split(";", 1)[0]


def _json_body(resp) -> dict:
    if isinstance(resp, dict):
        return resp
    body = resp.body.decode("utf-8") if isinstance(resp.body, bytes) else str(resp.body)
    return json.loads(body)


class WebAuthAndRbacTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.db_path = self.config_dir / "auth.db"
        p = mock.patch.object(user_store, "AUTH_DB_PATH", self.db_path)
        p.start()
        self.addCleanup(p.stop)
        user_store.reset_rate_limits()
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False

    def tearDown(self):
        for ctx in list(session_manager.SESSION_REGISTRY.values()):
            ctx.stop_event.set()
            if ctx.thread is not None and ctx.thread.is_alive():
                ctx.thread.join(5)
        session_manager.SESSION_REGISTRY.clear()
        super().tearDown()

    def test_unauthenticated_root_returns_login_page_without_leaking_token(self):
        html = str(web_console.web_ui(_req()))
        self.assertNotIn(web_console.CRYO_TOKEN, html)
        self.assertNotIn("innerHTML", html)
        self.assertIn("api/auth/login", html)
        self.assertNotIn('"/api/', html)
        self.assertIn("尚未初始化管理员", html)
        with self.assertRaises(web_console.HTTPException) as unauth:
            web_console.api_status(_req())
        self.assertEqual(unauth.exception.status_code, 401)

    def test_login_cookie_csrf_https_flag_and_password_rotation(self):
        user_store.create_user("admin", "AdminSecret#123", role="admin")
        resp = auth_web.api_login(auth_web.LoginReq(username="admin", password="AdminSecret#123"),
                                  _req(**{"x-forwarded-proto": "https"}))
        raw_set_cookie = resp.headers.get("set-cookie") or resp.headers.get("Set-Cookie") or ""
        self.assertIn("HttpOnly", raw_set_cookie)
        self.assertIn("SameSite=Lax", raw_set_cookie)
        self.assertIn("Secure", raw_set_cookie)
        cookie_pair = _extract_cookie(resp)
        body = _json_body(resp)
        self.assertEqual((body["user"]["username"], body["user"]["role"]), ("admin", "admin"))

        # 已登录访问首页：注入会话专属 CSRF，不暴露全局 CRYO_TOKEN，且无 innerHTML
        console_html = str(web_console.web_ui(_req(cookie=cookie_pair)))
        self.assertNotIn(web_console.CRYO_TOKEN, console_html)
        self.assertNotIn("innerHTML", console_html)
        self.assertIn('input[type="password"]', console_html)
        self.assertIn("用户与账本", console_html)
        csrf = body["csrf_token"]
        self.assertIn(json.dumps(csrf), console_html)

        # 缺少 CSRF 头部的写操作被拦截
        with self.assertRaises(web_console.HTTPException) as bad_csrf:
            auth_web.api_create_user(
                auth_web.CreateUserReq(username="bob", password="BobPassword#1", role="user"),
                _req(cookie=cookie_pair))
        self.assertEqual(bad_csrf.exception.status_code, 403)

        # 携带合法 Cookie + CSRF 修改密码后，旧 Cookie 失效，响应签发新 Cookie
        rot = auth_web.api_change_password(
            auth_web.ChangePasswordReq(current_password="AdminSecret#123", new_password="AdminNew#45678"),
            _req(cookie=cookie_pair, token=csrf))
        new_cookie = _extract_cookie(rot)
        self.assertNotEqual(new_cookie, cookie_pair)
        with self.assertRaises(web_console.HTTPException):
            web_console.api_status(_req(cookie=cookie_pair, token=csrf))
        new_csrf = _json_body(rot)["csrf_token"]
        me = auth_web.api_me(_req(cookie=new_cookie, token=new_csrf))
        self.assertEqual(me["user"]["username"], "admin")

        # 登出后服务端立即吊销该会话，重放旧 Cookie 必须被 401 拒绝
        auth_web.api_logout(_req(cookie=new_cookie, token=new_csrf))
        with self.assertRaises(web_console.HTTPException) as after_out:
            web_console.api_status(_req(cookie=new_cookie, token=new_csrf))
        self.assertEqual(after_out.exception.status_code, 401)

    def test_security_headers_injected_by_middleware_for_https_and_http(self):
        import asyncio
        captured = {}

        async def dummy_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def fake_send(msg):
            if msg["type"] == "http.response.start":
                captured["headers"] = {k.decode("latin1").lower(): v.decode("latin1") for k, v in msg["headers"]}

        mw = auth_web.RootPathMiddleware(dummy_app)
        asyncio.run(mw({"type": "http", "path": "/api/status", "headers": [(b"x-forwarded-proto", b"https")]}, None, fake_send))
        h = captured["headers"]
        self.assertEqual(h["x-frame-options"], "DENY")
        self.assertIn("frame-ancestors 'none'", h["content-security-policy"])
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertEqual(h["referrer-policy"], "same-origin")
        self.assertIn("max-age=", h["strict-transport-security"])
        self.assertEqual(h["cache-control"], "no-store")

        asyncio.run(mw({"type": "http", "path": "/", "headers": []}, None, fake_send))
        self.assertNotIn("strict-transport-security", captured["headers"])
        self.assertEqual(captured["headers"]["x-frame-options"], "DENY")

    def test_client_ip_prefers_real_ip_and_uses_rightmost_xff(self):
        self.assertEqual(auth_web._client_ip(_req(**{"x-forwarded-for": "9.9.9.9, 10.0.0.1, 203.0.113.5"})), "203.0.113.5")
        self.assertEqual(auth_web._client_ip(_req(**{"x-real-ip": "198.51.100.7", "x-forwarded-for": "9.9.9.9"})), "198.51.100.7")

    def test_https_reverse_proxy_host_normalization_on_standard_443(self):
        self.patch_env(CRYO_ALLOWED_HOSTS="cryo.example.com")
        web_console._guard(_req(host="cryo.example.com", origin="https://cryo.example.com"), False)
        web_console._guard(_req(host="cryo.example.com:443", origin="https://cryo.example.com"), False)
        # Nginx 默认 proxy_pass 未覆写 Host (仍为 127.0.0.1:9000) 时，允许白名单域名的浏览器 Origin
        web_console._guard(_req(host="127.0.0.1:9000", origin="https://cryo.example.com"), False)

    def test_relative_paths_and_cryo_root_path_middleware(self):
        import asyncio
        self.assertEqual(auth_web.normalize_root_path(""), "")
        self.assertEqual(auth_web.normalize_root_path("/"), "")
        self.assertEqual(auth_web.normalize_root_path("cryo/sub/"), "/cryo/sub")
        with self.assertRaises(ValueError):
            auth_web.normalize_root_path("/cryo/../bad")

        self.patch_env(CRYO_ROOT_PATH="/cryo")
        login_html = str(web_console.web_ui(_req()))
        self.assertIn('data-root-path="/cryo"', login_html)
        self.assertIn("ACCESS GATE", login_html)
        self.assertNotIn('"/api/', login_html)

        user_store.create_user("admin", "AdminSecret#123", role="admin")
        sess_tok, _ = user_store.issue_session("admin")
        console_html = str(web_console.web_ui(_req(cookie="cryo_session=" + sess_tok)))
        self.assertIn('data-root-path="/cryo"', console_html)
        self.assertIn('id="toast-dock"', console_html)
        self.assertIn("u-table-wrap", console_html)
        self.assertIn("window.confirm", console_html)
        self.assertIn("card-head", console_html)
        self.assertIn("tool-group acct-group", console_html)
        self.assertIn("ed-group-title", console_html)
        self.assertIn("toggle-summon", console_html)
        self.assertNotIn('"/api/', console_html)
        import shutil, subprocess
        node_bin = shutil.which("node")
        if node_bin:
            for block in (login_html.split("<script>", 1)[1].rsplit("</script>", 1)[0],
                          console_html.rsplit("<script>", 1)[1].rsplit("</script>", 1)[0]):
                proc = subprocess.run([node_bin, "--check"], input=block, text=True, capture_output=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)

        # 验证 X-Forwarded-Prefix 在未设 CRYO_ROOT_PATH 时也可自动识别前缀
        self.patch_env(CRYO_ROOT_PATH="")
        prefixed_html = str(web_console.web_ui(_req(**{"x-forwarded-prefix": "/panel/"})))
        self.assertIn('data-root-path="/panel"', prefixed_html)

        # 验证 ASGI 前缀中间件同时兼容 Nginx 原样透传 (/cryo/api/status) 与去前缀 (/api/status)，且不误剥 /cryogenic
        seen = []

        async def dummy_app(scope, receive, send):
            seen.append((scope.get("path"), scope.get("root_path", "")))

        mw = auth_web.RootPathMiddleware(dummy_app)
        self.patch_env(CRYO_ROOT_PATH="/cryo")
        for raw_path in ("/cryo", "/cryo/", "/cryo/api/status", "/api/status", "/cryogenic/x"):
            asyncio.run(mw({"type": "http", "path": raw_path, "headers": []}, None, None))
        self.assertEqual(seen, [
            ("/", "/cryo"),
            ("/", "/cryo"),
            ("/api/status", "/cryo"),
            ("/api/status", "/cryo"),
            ("/cryogenic/x", "/cryo"),
        ])

    def test_rbac_blocks_regular_user_from_admin_routes_and_other_users_sessions(self):
        user_store.create_user("admin", "AdminPass#123", role="admin")
        user_store.create_user("alice", "AlicePass#123", role="user", cu_limit=5.0)
        user_store.create_user("bob", "BobPass#12345", role="user", cu_limit=0.5)
        user_store.record_cu_delta(user_store.begin_cu_session("old", "bob", "L4"), 0.6)

        a_tok, a_csrf = user_store.issue_session("alice")
        b_tok, b_csrf = user_store.issue_session("bob")
        a_req = _req(cookie="cryo_session=" + a_tok, token=a_csrf)
        b_req = _req(cookie="cryo_session=" + b_tok, token=b_csrf)

        # 普通用户禁止导入、改脚本配置、删项目或管理用户
        for fn, args in (
            (web_console.api_import, (web_console.ImportReq(app_name="x", source="https://a/b.ipynb"), a_req)),
            (web_console.api_config, ("demo", web_console.ConfigReq(config={}), a_req)),
            (web_console.api_delete, ("demo", a_req)),
            (auth_web.api_list_users, (a_req,)),
        ):
            with self.assertRaises(web_console.HTTPException) as err:
                fn(*args)
            self.assertEqual(err.exception.status_code, 403)

        # 超配额的 bob 无法启动新实例；未超额的 alice 可以启动并记录 started_by
        with mock.patch.object(web_console.config, "load_apps", return_value={"demo": valid_cfg()}), \
                mock.patch.object(web_console.session_manager, "launch_app"):
            with self.assertRaises(web_console.HTTPException) as over:
                web_console.api_start("demo", b_req)
            self.assertEqual(over.exception.status_code, 403)
            res = web_console.api_start("demo", a_req)
            self.assertEqual(res["status"], "starting")
            ctx = session_manager.SESSION_REGISTRY["demo"]
            ctx.thread.join(5)
            self.assertEqual(ctx.started_by, "alice")

        # alice 运行中的实例不允许普通用户 bob 销毁，但允许 alice 本人或管理员停止
        ctx = session_manager.get_or_create_context("demo")
        ctx.started_by, ctx.status = "alice", "running"
        with mock.patch.object(web_console.config, "load_apps", return_value={"demo": valid_cfg()}), \
                mock.patch.object(web_console.session_manager, "destroy_app") as destroy:
            with self.assertRaises(web_console.HTTPException) as denied:
                web_console.api_destroy("demo", b_req)
            self.assertEqual(denied.exception.status_code, 403)
            web_console.api_destroy("demo", a_req)
            destroy.assert_called_once_with("demo", wait=False)


class WatchdogLedgerAndCliTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.db_path = self.config_dir / "auth.db"
        p = mock.patch.object(user_store, "AUTH_DB_PATH", self.db_path)
        p.start()
        self.addCleanup(p.stop)

    def test_watchdog_records_cu_and_stops_when_user_quota_exceeded(self):
        user_store.create_user("alice", "AlicePass#123", role="user", cu_limit=0.5)
        ctx = session_manager.SessionContext("demo")
        ctx.started_by = "alice"
        ctx.cu_session_id = user_store.begin_cu_session("demo", "alice", "L4")

        def fake_capture(args, **kwargs):
            if args[0] == "exec":
                return 0, "GPU_UTIL:80"
            if args[0] == "usage":
                return 0, "Current balance: 10.00\nUsage rate: 2.00/hr"
            return 0, "[demo] x | Hardware: L4"

        # 0s -> 1000s 消耗 1000/3600 * 2.0 = 0.555 CU > 0.50 CU 配额上限，触发立即返回停止
        with mock.patch.object(ctx.stop_event, "wait", side_effect=[False, False]), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", side_effect=fake_capture), \
                mock.patch.object(session_manager.time, "time", side_effect=[0.0, 1000.0]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            session_manager.keepalive_and_watchdog(
                ctx, {"gpu": "L4", "local_port": 8188, "idle_timeout_min": 20, "max_cu_cap": 10.0, "expose_mode": "local"})
        self.assertIn("个人 CU 配额", out.getvalue())
        users = {u["username"]: u for u in user_store.list_users()}
        self.assertAlmostEqual(users["alice"]["cu_used"], 1000.0 / 3600.0 * 2.0, places=3)

    def test_cli_passwd_and_users_commands_never_echo_password(self):
        secret_input = "SuperSafe#9876\n"
        out = io.StringIO()
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "passwd", "admin"]), \
                mock.patch.object(cli.sys, "stdin", io.StringIO(secret_input)), \
                contextlib.redirect_stdout(out):
            cli.main()
        printed = out.getvalue()
        self.assertIn("admin", printed)
        self.assertNotIn("SuperSafe#9876", printed)
        self.assertEqual(user_store.authenticate("admin", "SuperSafe#9876")["role"], "admin")

        users_out = io.StringIO()
        with mock.patch.object(cli.sys, "argv", ["CryoColab.py", "users"]), \
                contextlib.redirect_stdout(users_out):
            cli.main()
        parsed = json.loads(users_out.getvalue())
        self.assertEqual(parsed[0]["username"], "admin")
        self.assertNotIn("password_hash", parsed[0])


if __name__ == "__main__":
    unittest.main()
