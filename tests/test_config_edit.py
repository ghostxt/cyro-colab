# -*- coding: utf-8 -*-
"""项目配置原地编辑与重命名保护的单元测试。"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from cryo_colab import session_manager, web_console
from tests._helpers import CryoTestCase, valid_cfg


def _req() -> SimpleNamespace:
    return SimpleNamespace(headers={"host": "127.0.0.1:9000", "x-cryo-token": web_console.CRYO_TOKEN})


class ConfigEditTests(CryoTestCase):
    def test_api_config_updates_and_normalizes_in_place(self):
        apps = {"demo": valid_cfg(gpu="L4", remote_port=8080, local_port=8080, max_cu_cap=5.0, note="旧")}
        payload = web_console.ConfigReq(config={
            "gpu": "g4", "remote_port": 7860, "local_port": 17860, "max_cu_cap": 20.0,
            "idle_timeout_min": 30, "new_503_retries": 4, "expose_mode": "vps", "public_base_url": "https://h3.example.com",
            "cache_paths": ["/content/venv_h3"], "aria2_models": [],
            "start_cmd": "python3 app.py --port 7860", "note": "新备注",
        })
        saved = {}
        with mock.patch.object(web_console.config, "load_apps", return_value=apps), \
                mock.patch.object(web_console.config, "save_apps", side_effect=saved.update):
            res = web_console.api_config("demo", payload, _req())
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["app_name"], "demo")
        self.assertEqual(res["config"]["gpu"], "G4")
        self.assertEqual(res["config"]["new_503_retries"], 4)
        self.assertEqual((res["config"]["remote_port"], res["config"]["local_port"]), (7860, 17860))
        self.assertEqual((res["config"]["max_cu_cap"], res["config"]["expose_mode"], res["config"]["public_base_url"]),
                         (20.0, "vps", "https://h3.example.com"))
        self.assertEqual(saved["demo"]["note"], "新备注")
        self.assertEqual(saved["demo"]["new_503_retries"], 4)

    def test_new_503_retries_defaults_and_clamping(self):
        self.assertEqual(web_console.config.normalize_cfg(valid_cfg(aria2_models=[]))["new_503_retries"], 2)
        self.assertEqual(web_console.config.normalize_cfg(valid_cfg(aria2_models=[], new_503_retries=0))["new_503_retries"], 0)
        self.assertEqual(web_console.config.normalize_cfg(valid_cfg(aria2_models=[], new_503_retries=-3))["new_503_retries"], 0)
        self.assertEqual(web_console.config.normalize_cfg(valid_cfg(aria2_models=[], new_503_retries=20))["new_503_retries"], 5)
        k_cfg = valid_cfg(provider="kaggle", gpu="T4x2", max_cu_cap=0, aria2_models=[])
        self.assertEqual(web_console.config.normalize_cfg(k_cfg)["new_503_retries"], 0)

    def test_api_config_rejects_missing_app_and_invalid_fields(self):
        with mock.patch.object(web_console.config, "load_apps", return_value={}):
            with self.assertRaises(web_console.HTTPException) as missing:
                web_console.api_config("ghost", web_console.ConfigReq(config={"gpu": "L4"}), _req())
        self.assertEqual(missing.exception.status_code, 404)

        original = valid_cfg(gpu="L4", max_cu_cap=5.0)
        apps = {"demo": dict(original)}
        with mock.patch.object(web_console.config, "load_apps", return_value=apps), \
                mock.patch.object(web_console.config, "save_apps") as save:
            for bad in ({"max_cu_cap": 0}, {"work_dir": "/tmp/outside"}, {"remote_port": 70000}):
                with self.assertRaises(web_console.HTTPException) as err:
                    web_console.api_config("demo", web_console.ConfigReq(config=bad), _req())
                self.assertEqual(err.exception.status_code, 400)
            save.assert_not_called()
        self.assertEqual(apps["demo"], original)

    def test_api_config_rename_idle_succeeds_and_blocks_conflict_or_running(self):
        apps = {"demo": valid_cfg(aria2_models=[]), "other": valid_cfg(aria2_models=[])}
        ctx = session_manager.get_or_create_context("demo")
        ctx.status = "stopped"
        saved = {}
        with mock.patch.object(web_console.config, "load_apps", return_value=dict(apps)), \
                mock.patch.object(web_console.config, "save_apps", side_effect=saved.update), \
                mock.patch.object(web_console.colab_cli, "session_alive", return_value=False):
            # 重名冲突 -> 409
            with self.assertRaises(web_console.HTTPException) as conflict:
                web_console.api_config("demo", web_console.ConfigReq(config={"gpu": "G4"}, new_name="other"), _req())
            self.assertEqual(conflict.exception.status_code, 409)
            # 空闲改名 -> 成功迁移键名并清理旧空闲上下文
            res = web_console.api_config("demo", web_console.ConfigReq(config={"gpu": "G4"}, new_name="demo-v2"), _req())
        self.assertEqual(res["app_name"], "demo-v2")
        self.assertIn("demo-v2", saved)
        self.assertNotIn("demo", saved)
        self.assertNotIn("demo", session_manager.SESSION_REGISTRY)

        # 运行中实例：禁止改名 (409)，但允许原地编辑配置（下次启动生效）
        run_ctx = session_manager.get_or_create_context("live")
        run_ctx.status = "running"
        live_apps = {"live": valid_cfg(aria2_models=[], max_cu_cap=5.0)}
        with mock.patch.object(web_console.config, "load_apps", return_value=live_apps), \
                mock.patch.object(web_console.config, "save_apps"), \
                mock.patch.object(web_console.colab_cli, "session_alive", return_value=True):
            with self.assertRaises(web_console.HTTPException) as busy_rename:
                web_console.api_config("live", web_console.ConfigReq(config={"max_cu_cap": 12.0}, new_name="live2"), _req())
            self.assertEqual(busy_rename.exception.status_code, 409)
            ok_live = web_console.api_config("live", web_console.ConfigReq(config={"max_cu_cap": 12.0}), _req())
        self.assertEqual((ok_live["config"]["max_cu_cap"], ok_live["deferred"]), (12.0, True))

    def test_idle_auto_stop_default_and_api_live_toggle(self):
        cfg_default = web_console.config.normalize_cfg(valid_cfg(aria2_models=[]))
        self.assertFalse(cfg_default["idle_auto_stop"])
        cfg_on = web_console.config.normalize_cfg(valid_cfg(aria2_models=[], idle_auto_stop=True))
        self.assertTrue(cfg_on["idle_auto_stop"])

        self.addCleanup(session_manager.SESSION_REGISTRY.clear)
        apps = {"live": dict(cfg_default, idle_timeout_min=15)}
        ctx = session_manager.get_or_create_context("live")
        ctx.status, ctx.started_by = "running", "alice"
        saved = {}
        with mock.patch.object(web_console.config, "load_apps", return_value=apps), \
                mock.patch.object(web_console.config, "save_apps", side_effect=saved.update):
            res = web_console.api_idle("live", web_console.IdleReq(idle_auto_stop=True, idle_timeout_min=25), _req())
        self.assertTrue(res["idle_auto_stop"])
        self.assertEqual(res["idle_timeout_min"], 25)
        self.assertFalse(saved["live"]["idle_auto_stop"])
        self.assertEqual(saved["live"]["idle_timeout_min"], 25)
        self.assertIs(ctx.idle_auto_stop, True)
        self.assertEqual(ctx.idle_timeout_min, 25)
        self.assertTrue(any("闲置自动关机已开启" in line for line in ctx.logs))

        # 运行中关闭闲置自动关机同样立即生效
        apps2 = {"live": dict(saved["live"])}
        with mock.patch.object(web_console.config, "load_apps", return_value=apps2), \
                mock.patch.object(web_console.config, "save_apps", side_effect=saved.update):
            web_console.api_idle("live", web_console.IdleReq(idle_auto_stop=False, idle_timeout_min=10), _req())
        self.assertIs(ctx.idle_auto_stop, False)
        self.assertEqual(ctx.idle_timeout_min, 10)
        self.assertTrue(any("闲置自动关机已关闭" in line for line in ctx.logs))

        # api_config 编辑运行中实例时也实时同步闲置开关与阈值
        apps3 = {"live": dict(saved["live"])}
        with mock.patch.object(web_console.config, "load_apps", return_value=apps3), \
                mock.patch.object(web_console.config, "save_apps", side_effect=saved.update):
            web_console.api_config("live", web_console.ConfigReq(config={"idle_auto_stop": True, "idle_timeout_min": 10}), _req())
        self.assertIs(ctx.idle_auto_stop, True)
        self.assertEqual(ctx.idle_timeout_min, 10)

    def test_watchdog_respects_live_idle_auto_stop_toggle(self):
        self.addCleanup(session_manager.SESSION_REGISTRY.clear)
        ctx = session_manager.get_or_create_context("demo")
        ctx.status, ctx.gpu, ctx.idle_auto_stop, ctx.idle_timeout_min = "running", "L4", False, 2
        cfg = valid_cfg(gpu="L4", idle_timeout_min=2, max_cu_cap=50.0, aria2_models=[])
        ticks = [0.0, 200.0, 400.0, 490.0, 580.0, 670.0]
        tick_idx = {"i": 0}

        def fake_time():
            val = ticks[min(tick_idx["i"], len(ticks) - 1)]
            tick_idx["i"] += 1
            return val

        waits = {"n": 0}

        def fake_wait(_sec):
            waits["n"] += 1
            if waits["n"] == 3:
                ctx.idle_auto_stop = True  # 运行中动态重新开启闲置关机
            return waits["n"] > 6

        with mock.patch.object(session_manager.time, "time", side_effect=fake_time), \
                mock.patch.object(ctx.stop_event, "wait", side_effect=fake_wait), \
                mock.patch.object(session_manager, "update_access_url"), \
                mock.patch.object(session_manager.colab_cli, "capture_colab", side_effect=[
                    (0, "CACHE_STATE:\nGPU_UTIL:0\n"), (0, ""),
                    (0, "CACHE_STATE:\nGPU_UTIL:0\n"), (0, ""),
                    (0, "CACHE_STATE:\nGPU_UTIL:0\n"), (0, ""),
                    (0, "CACHE_STATE:\nGPU_UTIL:0\n"), (0, ""),
                ]):
            session_manager.keepalive_and_watchdog(ctx, cfg)
        # 前 2 轮已超过 2 分钟但开关关闭，不触发关机；第 3 轮重新打开后重新累计并于第 4 轮触发 idle_timeout
        self.assertEqual(ctx.end_reason, "idle_timeout")
        self.assertEqual(waits["n"], 4)

    def test_web_page_exposes_edit_button_and_modal_without_inner_html(self):
        page = web_console.PAGE.replace("__TOKEN_JSON__", json.dumps("tok")).replace("__WEB_PORT__", "9000")
        for needle in ("api/config/", "api/idle/", "edit-modal", "编辑", "ed-save", "ed-json",
                       "ed-idle-auto", "ed-new-retries", "new_503_retries", "idle-switch", "idle-min-inp"):
            self.assertIn(needle, page)
        self.assertNotIn("innerHTML", page)
        if shutil.which("node"):
            script = page.split("<script>", 1)[1].rsplit("</script>", 1)[0]
            proc = subprocess.run(["node", "--check"], input=script, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
