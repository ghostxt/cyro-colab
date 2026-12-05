# -*- coding: utf-8 -*-
"""Web 控制台布局交互优化回归测试：未就绪隐藏访问入口、通道去重、筛选/排序、弹窗与响应式守卫。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest

from cryo_colab import auth_page, web_console, web_page


def _extract_main_script() -> str:
    rendered = web_console.PAGE.replace("__TOKEN_JSON__", json.dumps("tok")).replace("__WEB_PORT__", "9000")
    match = re.search(r"<script>(.*)</script>", rendered, re.DOTALL)
    assert match is not None, "web_page.PAGE 缺少 <script> 块"
    return match.group(1)


class WebUiStructureTests(unittest.TestCase):
    def test_console_contains_refactored_layout_and_controls(self):
        page = web_page.PAGE
        for token in (
            'id="summon-modal"',
            'id="toggle-summon"',
            'id="seg-tabs"',
            'id="app-search"',
            "more-menu",
            'id="log-copy"',
            'id="log-refresh"',
            'id="log-follow"',
            "cmd-copy",
            "renderCardPortal",
            "sortAppNames",
            "cleanBubbleText",
        ):
            self.assertIn(token, page, token)
        self.assertNotIn("innerHTML", page)
        self.assertNotIn('"/api/', page)

    def test_auth_overlay_and_login_polish(self):
        login_html = auth_page.render_login_page(9000, False, "")
        self.assertIn("ACCESS GATE", login_html)
        self.assertIn("flex-wrap:nowrap", login_html)
        overlay = auth_page.render_auth_overlay(
            {"username": "admin", "role": "admin", "cu_used": 1.25, "cu_limit": 10.0}
        )
        self.assertIn("body.role-user #toggle-summon", overlay)
        self.assertIn("pill.title", overlay)
        self.assertNotIn("innerHTML", overlay)

    def test_main_script_passes_node_syntax_check(self):
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node 不可用")
        proc = subprocess.run([node_bin, "--check"], input=_extract_main_script(), text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class WebUiBehaviorTests(unittest.TestCase):
    def _run_node(self, snippet: str) -> dict:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node 不可用")
        script = _extract_main_script().replace("refresh().catch(console.error);", "")
        harness = """
const vm = require("vm");
function makeEl(tag) {
  return {
    tagName: String(tag || "DIV").toUpperCase(),
    className: "",
    textContent: "",
    title: "",
    href: "",
    target: "",
    rel: "",
    hidden: false,
    disabled: false,
    dataset: {},
    style: {},
    children: [],
    listeners: {},
    classList: {
      toggle() {}, add() {}, remove() {}, contains() { return false; }
    },
    setAttribute(k, v) { this[k] = v; },
    getAttribute(k) { return this[k]; },
    addEventListener(ev, fn) { this.listeners[ev] = fn; },
    append(...nodes) { this.children.push(...nodes); },
    appendChild(n) { this.children.push(n); return n; },
    replaceChildren(...nodes) { this.children = [...nodes]; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {},
    remove() {},
    getContext() { return null; },
  };
}
const elements = new Map();
const document = {
  body: makeEl("BODY"),
  createElement: makeEl,
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeEl("DIV"));
    return elements.get(id);
  },
  querySelector() { return makeEl("DIV"); },
  querySelectorAll() { return []; },
  addEventListener() {},
};
const windowObj = {
  location: { hostname: "demo.host", pathname: "/" },
  matchMedia: () => ({ matches: true }),
  innerWidth: 1440,
  innerHeight: 900,
  addEventListener() {},
  confirm: () => true,
};
const sandbox = {
  window: windowObj,
  document,
  navigator: { clipboard: { writeText: async () => {} } },
  console,
  setTimeout: () => 1,
  clearTimeout: () => {},
  requestAnimationFrame: () => 1,
  performance: { now: () => 0 },
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  URL,
  encodeURIComponent,
  JSON,
  Number,
  String,
  Boolean,
  Object,
  Array,
  Math,
  Map,
  Set,
  Date,
  Error,
};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);
const out = vm.runInContext(%s, sandbox);
process.stdout.write(JSON.stringify(out));
""" % (json.dumps(script), json.dumps("(function(){" + snippet + "})()"))
        proc = subprocess.run([node_bin, "-e", harness], text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_portal_hidden_before_running_and_deduped_when_running(self):
        result = self._run_node("""
function collectLinks(node) {
  let out = [];
  if (node.tagName === "A") out.push(node.href);
  for (const c of (node.children || [])) out = out.concat(collectLinks(c));
  return out;
}
const results = {};
for (const st of ["idle", "starting", "waiting_drive_auth", "error", "stopping", "stopped"]) {
  const box = document.createElement("div");
  renderCardPortal(box, {expose_mode: "trycloudflare", public_url: "https://a.trycloudflare.com", access_url: "https://a.trycloudflare.com", status: st}, "http://demo.host:8188", "demo.host", false);
  results[st] = { hidden: box.hidden, links: collectLinks(box) };
}
const boxLocal = document.createElement("div");
renderCardPortal(boxLocal, {expose_mode: "local", status: "running"}, "http://demo.host:8080", "demo.host", true);
results.running_local = { hidden: boxLocal.hidden, links: collectLinks(boxLocal) };

const boxCfReady = document.createElement("div");
renderCardPortal(boxCfReady, {expose_mode: "trycloudflare", public_url: "https://ok.trycloudflare.com", access_url: "https://ok.trycloudflare.com", status: "running"}, "http://demo.host:7860", "demo.host", true);
results.running_cf_ready = { hidden: boxCfReady.hidden, links: collectLinks(boxCfReady) };

const boxCfPending = document.createElement("div");
renderCardPortal(boxCfPending, {expose_mode: "trycloudflare", public_url: "", access_url: "http://0.0.0.0:7860", status: "running"}, "http://demo.host:7860", "demo.host", true);
results.running_cf_pending = { hidden: boxCfPending.hidden, links: collectLinks(boxCfPending) };
return results;
""")
        for st in ("idle", "starting", "waiting_drive_auth", "error", "stopping", "stopped"):
            self.assertTrue(result[st]["hidden"], st + " 状态不应展示通道入口")
            self.assertEqual(result[st]["links"], [], st + " 状态不应渲染任何访问链接")
        self.assertFalse(result["running_local"]["hidden"])
        self.assertEqual(result["running_local"]["links"], ["http://demo.host:8080"])
        self.assertFalse(result["running_cf_ready"]["hidden"])
        self.assertEqual(result["running_cf_ready"]["links"], ["https://ok.trycloudflare.com", "http://demo.host:7860"])
        self.assertFalse(result["running_cf_pending"]["hidden"])
        self.assertEqual(result["running_cf_pending"]["links"], ["http://demo.host:7860"])

    def test_sort_priority_and_bubble_dedup(self):
        result = self._run_node("""
const sorted = sortAppNames(
  ["idle-a", "err-b", "start-c", "run-d", "idle-e"],
  {
    "idle-a": {status: "idle"},
    "err-b": {status: "error"},
    "start-c": {status: "starting"},
    "run-d": {status: "running"},
    "idle-e": {status: "stopped"}
  },
  ["run-d"]
);
const b1 = cleanBubbleText({
  status: "running",
  status_detail: "GPU 50% | 约耗 1.0 CU · 后台异步回写云盘缓存中",
  cache_note: "正在后台异步回写 Google Drive 缓存"
});
const b2 = cleanBubbleText({
  status: "starting",
  status_detail: "正在拉取或从云盘恢复模型权重 · 引导中: models · aria2c 50%",
  cache_note: ""
});
return { sorted, b1, b2 };
""")
        self.assertEqual(result["sorted"], ["run-d", "start-c", "err-b", "idle-a", "idle-e"])
        self.assertNotIn("后台异步回写云盘缓存中", result["b1"])
        self.assertIn("GPU 50%", result["b1"])
        self.assertNotIn("引导中: models ·", result["b2"])
        self.assertIn("aria2c 50%", result["b2"])


if __name__ == "__main__":
    unittest.main()
