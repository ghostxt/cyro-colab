# -*- coding: utf-8 -*-
"""单一 vps 暴露模式、应用级 public_base_url、去 cloudflared 与 SSH 127.0.0.1 绑定测试。"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import unittest
from unittest import mock

from cryo_colab import config, notebook_parser, remote_bootstrap, session_manager, ssh_tunnel, web_console
from tests._helpers import CryoTestCase, valid_cfg

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class VpsExposureModeTests(CryoTestCase):
    def setUp(self):
        super().setUp()
        self.allow_public_https()
        session_manager.SESSION_REGISTRY.clear()
        self.addCleanup(session_manager.SESSION_REGISTRY.clear)

    def test_only_vps_mode_supported_and_legacy_modes_migrate_cleanly(self):
        self.assertEqual(config.VALID_EXPOSE_MODES, {"vps"})
        for raw in ("", "vps", "VPS", "local", "trycloudflare"):
            self.assertEqual(config.normalize_expose_mode(raw), "vps", raw)
        with self.assertRaises(ValueError):
            config.normalize_expose_mode("ngrok")

        legacy_h3 = {
            "gpu": "G4", "remote_port": 7860, "local_port": 7860, "mount_drive": True,
            "cache_models_to_drive": False, "cache_paths": ["/content/venv_h3"],
            "ready_timeout_sec": 1200, "work_dir": "/content/minimax-h3",
            "always_cmd": "true", "init_build_cmd": "mkdir -p /content/minimax-h3", "aria2_models": [],
            "start_cmd": "cat <<'CRYO_H3_SYNC' > /content/h3_drive_sync.py\nHOOK_TAG = '# CRYO_H3_REBIND_V4'\nCRYO_H3_SYNC\nbash /content/minimax-h3/run_h3.sh",
            "expose_mode": "trycloudflare",
        }
        migrated, notes = config.migrate_apps({"minimax-h3": legacy_h3})
        self.assertEqual(migrated["minimax-h3"]["expose_mode"], "vps")
        # public_base_url 属部署方私有配置：迁移不再代填，缺省回退 127.0.0.1 转发地址。
        self.assertNotIn("public_base_url", migrated["minimax-h3"])
        self.assertTrue(notes)
        self.assertEqual(config.migrate_apps(migrated), (migrated, []))

    def test_public_base_url_validation_and_minimax_asset_contract(self):
        self.assertEqual(config.normalize_public_base_url(""), "")
        self.assertEqual(config.normalize_public_base_url("https://h3.example.com/"), "https://h3.example.com")
        for bad in ("http://h3.example.com", "javascript:alert(1)", "https://u:p@h3.example.com",
                    "https://h3.example.com?a=1", "https://h3.example.com#frag", "not-a-url"):
            with self.assertRaises(ValueError, msg=bad):
                config.normalize_public_base_url(bad)

        raw = notebook_parser.fetch_notebook(str(REPO_ROOT / "assets" / "minimax-h3.json"), "minimax-h3")
        cfg = config.normalize_cfg(raw)
        self.assertEqual(cfg["expose_mode"], "vps")
        self.assertEqual(cfg["public_base_url"], "https://h3.example.com")

    def test_no_cloudflared_in_bootstrap_and_no_remote_public_url_probe(self):
        cfg = config.normalize_cfg(valid_cfg(expose_mode="vps", public_base_url="https://h3.example.com", local_port=7860, remote_port=7860))
        script = remote_bootstrap.generate_remote_bootstrap("minimax-h3", cfg)
        self.assertNotIn("cloudflared", script)
        self.assertNotIn(".public_url", script)
        self.assertNotIn("trycloudflare", script)

        ctx = session_manager.SessionContext("minimax-h3")
        with mock.patch.object(session_manager.colab_cli, "capture_colab") as cap:
            session_manager.update_access_url(ctx, cfg)
        cap.assert_not_called()
        self.assertEqual(ctx.public_url, "https://h3.example.com")
        self.assertEqual(ctx.access_url, "https://h3.example.com")

        cfg_no_pub = config.normalize_cfg(valid_cfg(expose_mode="vps", public_base_url="", local_port=18080, remote_port=18080))
        ctx2 = session_manager.SessionContext("deepseek")
        with mock.patch.object(session_manager.colab_cli, "capture_colab") as cap2:
            session_manager.update_access_url(ctx2, cfg_no_pub)
        cap2.assert_not_called()
        self.assertEqual(ctx2.public_url, "")
        self.assertEqual(ctx2.access_url, "http://127.0.0.1:18080")

    def test_ssh_tunnel_and_port_free_bind_loopback_127_0_0_1_not_0_0_0_0(self):
        cfg = config.normalize_cfg(valid_cfg(local_port=7860, remote_port=7860))
        with mock.patch.object(session_manager.colab_cli, "colab_bin", return_value="/usr/bin/colab"), \
                mock.patch.object(session_manager, "ssh_identity", return_value=pathlib.Path("/tmp/id_ed25519")), \
                mock.patch.object(session_manager.subprocess, "Popen") as popen:
            session_manager.spawn_ssh_tunnel("minimax-h3", cfg)
        args = popen.call_args[0][0]
        self.assertIn("127.0.0.1:7860:127.0.0.1:7860", args)
        self.assertNotIn("0.0.0.0:7860:127.0.0.1:7860", args)

        fake_sock = mock.MagicMock()
        with mock.patch.object(ssh_tunnel.socket, "socket", return_value=fake_sock):
            self.assertTrue(ssh_tunnel.port_free(7860))
        fake_sock.bind.assert_called_once_with(("127.0.0.1", 7860))

    def test_console_portal_displays_only_https_public_base_url_when_configured(self):
        cfg = config.normalize_cfg(valid_cfg(local_port=7860, remote_port=7860, public_base_url="https://h3.example.com"))
        ctx = session_manager.SessionContext("minimax-h3")
        ctx.status = "running"
        ep = web_console._endpoint_payload(cfg, ctx)
        self.assertEqual(ep["expose_mode"], "vps")
        self.assertEqual(ep["local_url"], "http://127.0.0.1:7860")
        self.assertEqual(ep["public_base_url"], "https://h3.example.com")
        self.assertEqual(ep["public_url"], "https://h3.example.com")
        self.assertEqual(ep["access_url"], "https://h3.example.com")

        node = shutil.which("node")
        if node:
            script = web_console.PAGE.split("<script>", 1)[1].rsplit("</script>", 1)[0]
            self.assertNotIn("trycloudflare", web_console.PAGE)
            fn_start = script.index("function urlRow(")
            fn_end = script.index("function card(")
            helper_js = script[fn_start:fn_end]
            eval_js = (
                "function mk(tag) { return { tag, className: '', textContent: '', href: '', target: '', rel: '', type: '', hidden: false, children: [], "
                "append(...a) { this.children.push(...a); }, appendChild(c) { this.children.push(c); return c; }, replaceChildren(...a) { this.children = [...a]; }, "
                "addEventListener() {} }; }\n"
                "global.document = { createElement: mk, addEventListener() {}, querySelectorAll() { return []; } };\n"
                + helper_js
                + "\nfunction linksOf(node) { let out = []; if (node.href) out.push(node.href); for (const c of (node.children || [])) out.push(...linksOf(c)); return out; }\n"
                "const p1 = mk('div'); renderCardPortal(p1, {expose_mode: 'vps', public_url: 'https://h3.example.com', public_base_url: 'https://h3.example.com'}, 'http://127.0.0.1:7860', 'console.example.com', true);\n"
                "const p2 = mk('div'); renderCardPortal(p2, {expose_mode: 'vps', public_url: '', public_base_url: ''}, 'http://127.0.0.1:18080', 'console.example.com', true);\n"
                "console.log(JSON.stringify({https_only: linksOf(p1), fallback: linksOf(p2)}));\n"
            )
            res = subprocess.run([node, "-e", eval_js], text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["https_only"], ["https://h3.example.com"])
            self.assertEqual(out["fallback"], ["http://127.0.0.1:18080"])


if __name__ == "__main__":
    unittest.main()
