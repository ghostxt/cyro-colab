# -*- coding: utf-8 -*-
"""跨子域会话 Cookie（CRYO_COOKIE_DOMAIN）、安全 ?next= 回跳与每次启动默认关闭闲置自动关机测试。"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import auth_page, auth_web, config, session_manager, user_store, web_console
from tests._helpers import CryoTestCase, valid_cfg


def _req(cookie="", token="", host="console.example.com", **extra):
    headers = {"host": host}
    if cookie:
        headers["cookie"] = cookie
    if token:
        headers["x-cryo-token"] = token
    headers.update(extra)
    return SimpleNamespace(headers=headers)


def _set_cookie(resp) -> str:
    return resp.headers.get("set-cookie") or resp.headers.get("Set-Cookie") or ""


def _cookie_pair(resp) -> str:
    return _set_cookie(resp).split(";", 1)[0]


def _json_body(resp) -> dict:
    body = resp.body.decode("utf-8") if isinstance(resp.body, bytes) else str(resp.body)
    return json.loads(body)


class CookieDomainAndAuthTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.db_path = self.config_dir / "auth.db"
        p = mock.patch.object(user_store, "AUTH_DB_PATH", self.db_path)
        p.start()
        self.addCleanup(p.stop)
        user_store.reset_rate_limits()
        self.patch_env(CRYO_ALLOWED_HOSTS="console.example.com", CRYO_COOKIE_DOMAIN="")

    def test_cookie_domain_default_host_only_and_configured_subdomain(self):
        user_store.create_user("admin", "AdminSecret#123", role="admin")
        https_req = _req(**{"x-forwarded-proto": "https"})

        # 默认未设置 CRYO_COOKIE_DOMAIN：保持 host-only，无 Domain=，SameSite=Lax，HTTPS 加 Secure
        r0 = auth_web.api_login(auth_web.LoginReq(username="admin", password="AdminSecret#123"), https_req)
        sc0 = _set_cookie(r0)
        self.assertNotIn("Domain=", sc0)
        self.assertIn("Path=/", sc0)
        self.assertIn("HttpOnly", sc0)
        self.assertIn("SameSite=Lax", sc0)
        self.assertIn("Secure", sc0)
        self.assertNotIn("SameSite=None", sc0)

        # 启用 CRYO_COOKIE_DOMAIN=.console.example.com：登录、改密续期、退出均带一致 Domain/Path/Secure/SameSite=Lax
        self.patch_env(CRYO_COOKIE_DOMAIN=".console.example.com")
        r_login = auth_web.api_login(auth_web.LoginReq(username="admin", password="AdminSecret#123"), https_req)
        sc_login = _set_cookie(r_login)
        for attr in ("Path=/", "HttpOnly", "SameSite=Lax", "Secure", "Domain=.console.example.com"):
            self.assertIn(attr, sc_login)
        self.assertNotIn("SameSite=None", sc_login)
        c1, csrf1 = _cookie_pair(r_login), _json_body(r_login)["csrf_token"]

        # /api/auth/me 仅凭 Cookie 即可返回 200（供 nginx auth_request 使用，无需 CSRF）
        me = auth_web.api_me(_req(cookie=c1))
        self.assertEqual(me["user"]["username"], "admin")
        # 写操作仍强制要求 CSRF
        with self.assertRaises(web_console.HTTPException) as no_csrf:
            auth_web.api_create_user(auth_web.CreateUserReq(username="u1", password="UserPass#123", role="user"), _req(cookie=c1))
        self.assertEqual(no_csrf.exception.status_code, 403)

        # 改密续期同样带 Domain=.console.example.com
        r_rot = auth_web.api_change_password(
            auth_web.ChangePasswordReq(current_password="AdminSecret#123", new_password="AdminNew#45678"),
            _req(cookie=c1, token=csrf1, **{"x-forwarded-proto": "https"}))
        sc_rot = _set_cookie(r_rot)
        for attr in ("Path=/", "HttpOnly", "SameSite=Lax", "Secure", "Domain=.console.example.com"):
            self.assertIn(attr, sc_rot)
        c2, csrf2 = _cookie_pair(r_rot), _json_body(r_rot)["csrf_token"]

        # 退出清除 cookie 必须使用同一组 Domain/Path/Secure/Max-Age=0，且服务端会话立即失效
        r_out = auth_web.api_logout(_req(cookie=c2, token=csrf2, **{"x-forwarded-proto": "https"}))
        sc_out = _set_cookie(r_out)
        for attr in ("cryo_session=", "Path=/", "Max-Age=0", "HttpOnly", "SameSite=Lax", "Secure", "Domain=.console.example.com"):
            self.assertIn(attr, sc_out)
        with self.assertRaises(web_console.HTTPException) as unauth:
            auth_web.api_me(_req(cookie=c2))
        self.assertEqual(unauth.exception.status_code, 401)
        # 未带 Cookie 访问 /api/auth/me 返回 401；系统级 X-Cryo-Token 行为不变
        with self.assertRaises(web_console.HTTPException) as anon:
            auth_web.api_me(_req())
        self.assertEqual(anon.exception.status_code, 401)
        tok_me = auth_web.api_me(_req(token=web_console.CRYO_TOKEN))
        self.assertEqual(tok_me["user"]["username"], "admin")

    def test_cookie_domain_rejects_apex_or_malformed_values(self):
        self.patch_env(CRYO_COOKIE_DOMAIN="console.example.com")
        self.assertEqual(auth_web.cookie_domain(), ".console.example.com")
        for bad in (".example.com", "example.com", ".com", "*.console.example.com", ".console.example.com; Path=/", "bad..console.example.com", "a b.console.example.com"):
            self.patch_env(CRYO_COOKIE_DOMAIN=bad)
            with self.assertRaises(ValueError, msg=bad):
                auth_web.cookie_domain()

    def test_dual_cookie_header_accepts_valid_domain_cookie_and_logout_revokes_all(self):
        user_store.create_user("admin", "AdminSecret#123", role="admin")
        valid_tok, csrf = user_store.issue_session("admin")
        dual_hdr = "cryo_session=stale_host_only_tok; cryo_session=" + valid_tok
        me = auth_web.api_me(_req(cookie=dual_hdr))
        self.assertEqual(me["user"]["username"], "admin")
        auth_web.api_logout(_req(cookie=dual_hdr, token=csrf))
        with self.assertRaises(web_console.HTTPException) as err:
            auth_web.api_me(_req(cookie="cryo_session=" + valid_tok))
        self.assertEqual(err.exception.status_code, 401)

    def test_login_page_safe_next_redirect_only_allows_https_cookie_subdomains(self):
        html_off = auth_page.render_login_page(9000, False, "/colab", cookie_domain="")
        self.assertIn('data-cookie-domain=""', html_off)
        html_on = auth_page.render_login_page(9000, False, "/colab", cookie_domain=".console.example.com")
        self.assertIn('data-cookie-domain=".console.example.com"', html_on)
        node = shutil.which("node")
        if node:
            script = html_on.split("<script>", 1)[1].rsplit("</script>", 1)[0]
            chk = subprocess.run([node, "--check"], input=script, text=True, capture_output=True)
            self.assertEqual(chk.returncode, 0, chk.stderr)
            # 在 Node 中抽取 safeNextUrl 进行白名单矩阵验证
            fn_src = "function safeNextUrl" + script.split("function safeNextUrl", 1)[1].split("function showErr", 1)[0]
            node_eval = (
                fn_src + "\n"
                "function run(dom, search) {\n"
                "  global.document = { body: { dataset: { cookieDomain: dom } } };\n"
                "  global.window = { location: { search: search } };\n"
                "  return safeNextUrl();\n"
                "}\n"
                "const cases = [\n"
                "  ['.console.example.com', '?next=' + encodeURIComponent('https://h3.console.example.com/app?a=1'), 'https://h3.console.example.com/app?a=1'],\n"
                "  ['.console.example.com', '?next=' + encodeURIComponent('http://h3.console.example.com/app'), ''],\n"
                "  ['.console.example.com', '?next=' + encodeURIComponent('https://example.com/'), ''],\n"
                "  ['.console.example.com', '?next=' + encodeURIComponent('https://evilconsole.example.com/'), ''],\n"
                "  ['.console.example.com', '?next=' + encodeURIComponent('https://u:p@h3.console.example.com/'), ''],\n"
                "  ['.console.example.com', '?next=' + encodeURIComponent('javascript:alert(1)'), ''],\n"
                "  ['', '?next=' + encodeURIComponent('https://h3.console.example.com/'), ''],\n"
                "];\n"
                "for (const [d, s, exp] of cases) {\n"
                "  const got = run(d, s);\n"
                "  if (got !== exp) { console.error({d, s, exp, got}); process.exit(1); }\n"
                "}\n"
            )
            res = subprocess.run([node, "-e", node_eval], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)


class IdleAutoStopDefaultOffTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()
        session_manager.SESSION_REGISTRY.clear()
        session_manager.STOP_ALL.clear()
        session_manager._STOPPING = False
        self.addCleanup(session_manager.SESSION_REGISTRY.clear)

    def test_launch_always_resets_idle_auto_stop_off_even_if_cfg_or_prev_run_was_on(self):
        self.assertFalse(config.normalize_cfg(valid_cfg(aria2_models=[]))["idle_auto_stop"])
        # 模拟旧配置或上一轮曾开启 idle_auto_stop=True
        ctx = session_manager.get_or_create_context("demo")
        ctx.idle_auto_stop = True
        cfg_true = valid_cfg(aria2_models=[], idle_auto_stop=True, idle_timeout_min=30)
        with mock.patch.object(session_manager.config, "load_apps", return_value={"demo": cfg_true}), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", return_value=(0, "Current balance: 0.1\nUsage rate: 0/hr")), \
                mock.patch.object(session_manager.colab_cli, "session_alive", return_value=False):
            session_manager.launch_app("demo")
        self.assertIs(ctx.idle_auto_stop, False)
        self.assertEqual(ctx.idle_timeout_min, 30)

    def test_api_idle_requires_running_instance_to_enable_and_does_not_persist_on_for_next_launch(self):
        apps = {"demo": config.normalize_cfg(valid_cfg(aria2_models=[], idle_timeout_min=20))}
        saved = {}
        req = _req(host="127.0.0.1:9000", token=web_console.CRYO_TOKEN)

        # 未启动时试图打开闲置自动关机应返回 409；仅改分钟数（开关关）允许保存
        with mock.patch.object(web_console.config, "load_apps", return_value=apps), \
                mock.patch.object(web_console.config, "save_apps", side_effect=saved.update):
            with self.assertRaises(web_console.HTTPException) as err:
                web_console.api_idle("demo", web_console.IdleReq(idle_auto_stop=True, idle_timeout_min=25), req)
            self.assertEqual(err.exception.status_code, 409)
            r_min = web_console.api_idle("demo", web_console.IdleReq(idle_auto_stop=False, idle_timeout_min=25), req)
        self.assertEqual((r_min["idle_auto_stop"], r_min["idle_timeout_min"]), (False, 25))
        self.assertEqual(saved["demo"]["idle_timeout_min"], 25)
        self.assertFalse(saved["demo"]["idle_auto_stop"])

        # 启动后（running）手动打开：本次生效且 _endpoint_payload 返回 True，但磁盘仍保持 False
        ctx = session_manager.get_or_create_context("demo")
        ctx.status, ctx.idle_auto_stop, ctx.idle_timeout_min = "running", False, 25
        with mock.patch.object(web_console.config, "load_apps", return_value=saved), \
                mock.patch.object(web_console.config, "save_apps", side_effect=saved.update):
            r_on = web_console.api_idle("demo", web_console.IdleReq(idle_auto_stop=True, idle_timeout_min=15), req)
        self.assertEqual((r_on["idle_auto_stop"], r_on["idle_timeout_min"]), (True, 15))
        self.assertIs(ctx.idle_auto_stop, True)
        self.assertFalse(saved["demo"]["idle_auto_stop"])
        ep_run = web_console._endpoint_payload(saved["demo"], ctx)
        self.assertTrue(ep_run["idle_auto_stop"])
        self.assertEqual(ep_run["idle_timeout_min"], 15)

        # 下次 api_start 立即复位为 False
        ctx.status, ctx.thread = "stopped", None
        with mock.patch.object(web_console.config, "load_apps", return_value=saved), \
                mock.patch.object(web_console.session_manager, "launch_app"):
            web_console.api_start("demo", req)
            ctx.thread.join(5)
        self.assertIs(ctx.idle_auto_stop, False)


if __name__ == "__main__":
    unittest.main()
