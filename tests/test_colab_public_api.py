# -*- coding: utf-8 -*-
"""Colab Public API 建机适配器单元测试（路由、ID 规范化、endpoint 解析、重试、脱敏与 helper 端到端）。"""
from __future__ import annotations

import contextlib, io, json, os, re, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

from cryo_colab import colab_public_api
from tests._helpers import CryoTestCase


class ConfigRoutingTests(unittest.TestCase):
    def test_auto_mode_switches_by_quota_project(self):
        self.assertEqual(colab_public_api.resolve_create_backend({}), ("legacy", ""))
        self.assertEqual(colab_public_api.resolve_create_backend({"CRYO_GCP_QUOTA_PROJECT": "proj-123"}), ("public_api", "proj-123"))
        self.assertEqual(colab_public_api.resolve_create_backend({"CRYO_COLAB_CREATE_BACKEND": "auto", "CRYO_GCP_QUOTA_PROJECT": " proj-xyz "}),
                         ("public_api", "proj-xyz"))

    def test_explicit_modes_and_validation(self):
        self.assertEqual(colab_public_api.resolve_create_backend({"CRYO_COLAB_CREATE_BACKEND": "legacy", "CRYO_GCP_QUOTA_PROJECT": "p"}), ("legacy", "p"))
        self.assertEqual(colab_public_api.resolve_create_backend({"CRYO_COLAB_CREATE_BACKEND": "public_api", "CRYO_GCP_QUOTA_PROJECT": "p"}), ("public_api", "p"))
        with self.assertRaisesRegex(ValueError, "CRYO_GCP_QUOTA_PROJECT"):
            colab_public_api.resolve_create_backend({"CRYO_COLAB_CREATE_BACKEND": "public_api"})
        with self.assertRaisesRegex(ValueError, "CRYO_COLAB_CREATE_BACKEND"):
            colab_public_api.resolve_create_backend({"CRYO_COLAB_CREATE_BACKEND": "invalid"})


class PureHelperTests(unittest.TestCase):
    RFC1035_RE = re.compile(r"^[a-z][a-z0-9-]{0,61}[a-z0-9]$")

    def test_make_runtime_id_satisfies_rfc1035_and_uniqueness(self):
        for name in ("qwen2.5-7b-l4", "My_App.01", "A" * 64, "123_start", "x"):
            rid1, rid2 = colab_public_api.make_runtime_id(name), colab_public_api.make_runtime_id(name)
            self.assertRegex(rid1, self.RFC1035_RE, name)
            self.assertRegex(rid2, self.RFC1035_RE, name)
            self.assertNotEqual(rid1, rid2)
            self.assertTrue(rid1.startswith("cryo-"))

    def test_extract_endpoint_from_url(self):
        self.assertEqual(colab_public_api.extract_endpoint_from_url("https://8080-gpu-t4-s-abc123def-f.prod.colab.dev/"), "gpu-t4-s-abc123def")
        self.assertEqual(colab_public_api.extract_endpoint_from_url("https://8080-gpu-t4-s-usw1b2-hx6bd75rjs8s-b.us-west1.prod.r.colab.dev"), "gpu-t4-s-usw1b2-hx6bd75rjs8s")
        self.assertEqual(colab_public_api.extract_endpoint_from_url("https://8080-m-s-xyz999-f.colab.googleusercontent.com:443"), "m-s-xyz999")
        for bad in ("", "https://example.com/", "https://gpu-t4-s-abc-f.prod.colab.dev", "https://8080-noid.prod.colab.dev"):
            self.assertEqual(colab_public_api.extract_endpoint_from_url(bad), "", bad)

    def test_retryable_classification_and_sanitization(self):
        for args in ((503, ["NO_RUNTIMES"], "no cap"), (200, ["NO_RUNTIMES"], ""), (429, [], ""), (502, [], ""), (200, ["UNAVAILABLE"], "")):
            self.assertTrue(colab_public_api.is_retryable_error(*args), args)
        for args in ((403, ["PERMISSION_DENIED"], "denied"), (400, ["INVALID_ARGUMENT"], "bad"), (401, [], "unauth")):
            self.assertFalse(colab_public_api.is_retryable_error(*args), args)
        cleaned = colab_public_api.sanitize_text('Authorization: Bearer ya29.SECRET_ABC "token":"tok-999" "refresh_token":"1//REF_ZZZ"')
        for secret in ("ya29.SECRET_ABC", "tok-999", "1//REF_ZZZ"):
            self.assertNotIn(secret, cleaned)


class CreateAndDeleteRuntimeTests(CryoTestCase):
    def test_create_runtime_retries_no_runtimes_then_succeeds_without_leaking_token(self):
        replies = [
            {"ok": False, "http_status": 200, "reasons": ["NO_RUNTIMES"], "message": 'No T4 "token":"SECRET_TOK"', "runtime_id": "cryo-demo-11111111"},
            {"ok": True, "runtime_id": "cryo-demo-22222222", "endpoint": "gpu-t4-s-ok", "url": "https://8080-gpu-t4-s-ok-f.prod.colab.dev",
             "expire_time": "2026-11-28T03:00:00Z", "accelerator": "T4", "endpoint_source": "assignments", "token": "SHOULD_BE_STRIPPED"},
        ]
        logs = []
        with mock.patch.object(colab_public_api, "_run_helper", side_effect=replies) as rh, \
                mock.patch.object(colab_public_api, "make_runtime_id", side_effect=["cryo-demo-11111111", "cryo-demo-22222222"]), \
                contextlib.redirect_stdout(io.StringIO()):
            res = colab_public_api.create_runtime("demo", "T4", "proj-1", retries=2, backoff=(0, 0), on_output=logs.append)
        self.assertEqual((rh.call_count, res["endpoint"], res["runtime_id"]), (2, "gpu-t4-s-ok", "cryo-demo-22222222"))
        self.assertNotIn("token", res)
        joined = "\n".join(logs)
        self.assertIn("NO_RUNTIMES", joined)
        self.assertNotIn("SECRET_TOK", joined)
        self.assertNotIn("SHOULD_BE_STRIPPED", joined)

    def test_create_runtime_fails_fast_on_403_and_400(self):
        for status, reason in ((403, "PERMISSION_DENIED"), (400, "INVALID_ARGUMENT")):
            reply = {"ok": False, "http_status": status, "reasons": [reason], "message": "denied"}
            with mock.patch.object(colab_public_api, "_run_helper", return_value=reply) as rh, contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, reason):
                    colab_public_api.create_runtime("demo", "T4", "proj-1", retries=3, backoff=(0, 0, 0))
            self.assertEqual(rh.call_count, 1)

    def test_create_runtime_abort_cancels_backoff_and_cleans_orphan(self):
        abort = threading.Event(); abort.set()
        reply = {"ok": False, "http_status": 503, "reasons": ["NO_RUNTIMES"], "message": "busy"}
        with mock.patch.object(colab_public_api, "_run_helper", return_value=reply) as rh, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "取消"):
                colab_public_api.create_runtime("demo", "T4", "proj-1", retries=3, backoff=(60,), abort=abort)
        self.assertEqual(rh.call_count, 1)
        with mock.patch.object(colab_public_api, "_run_helper", side_effect=colab_public_api._AbortedError("aborted")), \
                mock.patch.object(colab_public_api, "make_runtime_id", return_value="cryo-demo-deadbeef"), \
                mock.patch.object(colab_public_api, "delete_runtime", return_value=(True, "deleted")) as del_rt, \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "取消"):
                colab_public_api.create_runtime("demo", "T4", "proj-1", retries=0, abort=abort)
        del_rt.assert_called_once_with("cryo-demo-deadbeef", "proj-1", timeout=60.0)

    def test_delete_runtime_treats_404_as_success(self):
        with mock.patch.object(colab_public_api, "_run_helper", return_value={"ok": True, "http_status": 404, "message": "not found"}):
            ok, detail = colab_public_api.delete_runtime("cryo-demo-1", "proj-1")
        self.assertTrue(ok)
        self.assertIn("404", detail)


class HelperScriptEndToEndTests(unittest.TestCase):
    """用临时 fake colab_cli 包真实运行内嵌 helper 脚本，验证 HTTP 请求、assignments 对齐与 StateStore 落盘。"""

    def _make_fake_pkg(self, root: Path, scenario: dict) -> Path:
        pkg = root / "colab_cli"; pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")
        (pkg / "common.py").write_text("class _S:\n client_oauth_config=''; auth_provider='oauth2'\nstate=_S()\n", encoding="utf-8")
        (pkg / "state.py").write_text(
            "import json, pathlib\n"
            "class SessionState:\n def __init__(self, **kw): self.data=kw; self.name=kw['name']\n"
            "class StateStore:\n"
            " def __init__(self, path=None): self.path=pathlib.Path(path or %r)\n"
            " def _load(self): return json.loads(self.path.read_text()) if self.path.exists() else {}\n"
            " def add(self, s): d=self._load(); d[s.name]=s.data; self.path.write_text(json.dumps(d))\n"
            " def remove(self, name): d=self._load(); d.pop(name, None); self.path.write_text(json.dumps(d))\n" % str(root / "sessions.json"),
            encoding="utf-8",
        )
        (pkg / "auth.py").write_text(
            "import json, pathlib\n"
            "SC=json.loads((pathlib.Path(__file__).parent/'scenario.json').read_text())\n"
            "LP=pathlib.Path(__file__).parent/'requests.json'\n"
            "class Resp:\n"
            " def __init__(self, st, b): self.status_code=st; self.ok=200<=st<300; self._b=b; self.text=json.dumps(b) if isinstance(b,(dict,list)) else str(b)\n"
            " def json(self): return self._b\n"
            "class Sess:\n"
            " def __init__(self): self.i=0\n"
            " def _rec(self, m, u, h=None, j=None):\n"
            "  xs=json.loads(LP.read_text()) if LP.exists() else []; xs.append({'method':m,'url':u,'headers':h or {},'json':j}); LP.write_text(json.dumps(xs))\n"
            " def post(self, u, headers=None, json=None, timeout=None): self._rec('POST',u,headers,json); x=SC['post']; return Resp(x['status'],x['body'])\n"
            " def get(self, u, headers=None, timeout=None): self._rec('GET',u,headers); ops=SC['ops']; x=ops[min(self.i,len(ops)-1)]; self.i+=1; return Resp(x['status'],x['body'])\n"
            " def delete(self, u, headers=None, timeout=None): self._rec('DELETE',u,headers); x=SC.get('delete',{'status':200,'body':{}}); return Resp(x['status'],x['body'])\n"
            "def get_credentials(*a, **k): return Sess()\n",
            encoding="utf-8",
        )
        (pkg / "client.py").write_text(
            "import json, pathlib\nfrom types import SimpleNamespace\n"
            "SC=json.loads((pathlib.Path(__file__).parent/'scenario.json').read_text())\n"
            "class Prod: pass\n"
            "class Client:\n"
            " def __init__(self, e, s): self.n=0\n"
            " def list_assignments(self):\n"
            "  rs=SC.get('assignments_rounds',[[]]); c=rs[min(self.n,len(rs)-1)]; self.n+=1\n"
            "  return [SimpleNamespace(endpoint=a['endpoint'], runtime_proxy_info=SimpleNamespace(url=a['url'])) for a in c]\n",
            encoding="utf-8",
        )
        return root

    def _run_helper(self, root: Path, payload: dict) -> tuple:
        proc = subprocess.run([sys.executable, "-c", colab_public_api._CREATE_HELPER], input=json.dumps(payload),
                              text=True, capture_output=True, timeout=15, env=dict(os.environ, PYTHONPATH=str(root)))
        reqs_p, sess_p = root / "colab_cli" / "requests.json", root / "sessions.json"
        return (proc, colab_public_api._parse_helper_stdout(proc.stdout),
                json.loads(reqs_p.read_text()) if reqs_p.exists() else [],
                json.loads(sess_p.read_text()) if sess_p.exists() else {})

    def test_helper_creates_polls_resolves_endpoint_and_writes_sessions(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._make_fake_pkg(Path(td), {
                "post": {"status": 200, "body": {"name": "operations/op-123"}},
                "ops": [{"status": 200, "body": {"name": "operations/op-123", "done": False}},
                        {"status": 200, "body": {"name": "operations/op-123", "done": True, "response": {"connectionInfo": {
                            "token": "PROXY_SECRET_TOKEN_XYZ", "expireTime": "2026-11-28T04:00:00Z",
                            "url": "https://8080-gpu-t4-s-realep-f.prod.colab.dev/"}}}}],
                "assignments_rounds": [[], [{"endpoint": "gpu-t4-s-realep", "url": "https://8080-gpu-t4-s-realep-f.prod.colab.dev"}]],
            })
            proc, data, reqs, sessions = self._run_helper(root, {
                "action": "create", "app_name": "qwen2.5-7b-l4", "runtime_id": "cryo-qwen2-5-7b-l4-12345678",
                "gpu": "T4", "quota_project": "proj-demo-1", "poll_interval": 0.01, "assign_delays": [0.01], "timeout": 10.0,
            })
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual((data["ok"], data["endpoint"], data["endpoint_source"]), (True, "gpu-t4-s-realep", "assignments"))
            self.assertNotIn("PROXY_SECRET_TOKEN_XYZ", proc.stdout + proc.stderr)
            self.assertEqual(reqs[0]["headers"]["X-Goog-User-Project"], "proj-demo-1")
            self.assertEqual(reqs[0]["json"], {"runtimeSpec": {"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_STANDARD"}})
            self.assertEqual(reqs[1]["url"], "https://colaboratory.googleapis.com/v1beta/operations/op-123")
            saved = sessions["qwen2.5-7b-l4"]
            self.assertEqual((saved["name"], saved["token"], saved["endpoint"], saved["token_expires_at"], saved["variant"], saved["accelerator"], saved["machine_shape"]),
                             ("qwen2.5-7b-l4", "PROXY_SECRET_TOKEN_XYZ", "gpu-t4-s-realep", "2026-11-28T04:00:00Z", "GPU", "T4", "STANDARD"))

    def test_helper_url_fallback_error_reason_and_orphan_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._make_fake_pkg(Path(td), {
                "post": {"status": 200, "body": {"name": "operations/op-fb"}},
                "ops": [{"status": 200, "body": {"done": True, "response": {"connectionInfo": {
                    "token": "TOK_FB", "expireTime": "2026-11-28T04:00:00Z", "url": "https://8080-gpu-l4-s-fallback9-f.prod.colab.dev"}}}}],
                "assignments_rounds": [[], []],
            })
            _, data, _, sessions = self._run_helper(root, {
                "action": "create", "app_name": "demo", "runtime_id": "cryo-demo-aaaaaaaa", "gpu": "L4",
                "quota_project": "proj-1", "poll_interval": 0.01, "assign_delays": [0.01], "timeout": 10.0,
            })
            self.assertEqual((data["ok"], data["endpoint"], data["endpoint_source"], sessions["demo"]["endpoint"]),
                             (True, "gpu-l4-s-fallback9", "url_fallback", "gpu-l4-s-fallback9"))
        with tempfile.TemporaryDirectory() as td:
            root = self._make_fake_pkg(Path(td), {
                "post": {"status": 200, "body": {"name": "operations/op-err"}},
                "ops": [{"status": 200, "body": {"done": True, "error": {"code": 8, "message": "No runtimes", "details": [{"reason": "NO_RUNTIMES"}]}}}],
            })
            _, data, _, sessions = self._run_helper(root, {
                "action": "create", "app_name": "demo", "runtime_id": "cryo-demo-bbbbbbbb", "gpu": "T4",
                "quota_project": "proj-1", "poll_interval": 0.01, "assign_delays": [], "timeout": 10.0,
            })
            self.assertEqual((data["ok"], data["reasons"], sessions), (False, ["NO_RUNTIMES"], {}))
        with tempfile.TemporaryDirectory() as td:
            root = self._make_fake_pkg(Path(td), {
                "post": {"status": 200, "body": {"name": "operations/op-bad"}},
                "ops": [{"status": 200, "body": {"done": True, "response": {"connectionInfo": {
                    "token": "TOK_ORPHAN", "expireTime": "2026-11-28T04:00:00Z", "url": "https://unexpected.example.com"}}}}],
                "assignments_rounds": [[]], "delete": {"status": 200, "body": {}},
            })
            _, data, reqs, sessions = self._run_helper(root, {
                "action": "create", "app_name": "demo", "runtime_id": "cryo-demo-cccccccc", "gpu": "T4",
                "quota_project": "proj-1", "poll_interval": 0.01, "assign_delays": [], "timeout": 10.0,
            })
            self.assertEqual((data["ok"], sessions), (False, {}))
            self.assertEqual(len([r for r in reqs if r["method"] == "DELETE" and "cryo-demo-cccccccc" in r["url"]]), 1)


if __name__ == "__main__":
    unittest.main()
