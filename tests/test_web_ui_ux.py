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
            'id="deck-switch"',
            'id="card-colab"',
            'id="card-kaggle"',
            'data-deck="kaggle"',
            "@keyframes card-flick-out",
            "@keyframes card-draw-in",
            "#20beff",
            'id="provider"',
            'id="ed-provider"',
            'id="ed-run-hours"',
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
    append(...nodes) { nodes.forEach(n => { if (n && typeof n === "object") n._parent = this; this.children.push(n); }); },
    appendChild(n) { if (n && typeof n === "object") n._parent = this; this.children.push(n); return n; },
    insertBefore(n, ref) {
      if (n && typeof n === "object") n._parent = this;
      const old = this.children.indexOf(n);
      if (old >= 0) this.children.splice(old, 1);
      const pos = ref ? this.children.indexOf(ref) : -1;
      if (pos >= 0) this.children.splice(pos, 0, n); else this.children.push(n);
      return n;
    },
    replaceChildren(...nodes) { this.children = [...nodes]; nodes.forEach(n => { if (n && typeof n === "object") n._parent = this; }); },
    querySelector() { return null; },
    querySelectorAll(sel) {
      if (sel === ":scope > .raid-card") return this.children.filter(c => String(c.className || "").includes("raid-card"));
      return [];
    },
    focus() {},
    remove() { if (this._parent) { const i = this._parent.children.indexOf(this); if (i >= 0) this._parent.children.splice(i, 1); } },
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
renderCardPortal(boxLocal, {expose_mode: "vps", public_url: "", public_base_url: "", status: "running"}, "http://127.0.0.1:8080", "console.example.com", true);
results.running_local = { hidden: boxLocal.hidden, links: collectLinks(boxLocal) };

const boxVpsHttps = document.createElement("div");
renderCardPortal(boxVpsHttps, {expose_mode: "vps", public_url: "https://h3.example.com", public_base_url: "https://h3.example.com", status: "running"}, "http://127.0.0.1:7860", "console.example.com", true);
results.running_vps_https = { hidden: boxVpsHttps.hidden, links: collectLinks(boxVpsHttps) };
return results;
""")
        for st in ("idle", "starting", "waiting_drive_auth", "error", "stopping", "stopped"):
            self.assertTrue(result[st]["hidden"], st + " 状态不应展示通道入口")
            self.assertEqual(result[st]["links"], [], st + " 状态不应渲染任何访问链接")
        self.assertFalse(result["running_local"]["hidden"])
        self.assertEqual(result["running_local"]["links"], ["http://127.0.0.1:8080"])
        self.assertFalse(result["running_vps_https"]["hidden"])
        self.assertEqual(result["running_vps_https"]["links"], ["https://h3.example.com"])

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

    def test_deck_switch_toggles_theme_filters_provider_and_updates_hud(self):
        result = self._run_node("""
const sample = {
  usage: "Current balance: 12.0\\nUsage rate: 1.5/hr",
  sessions: "[c1] ep | Hardware: L4",
  active_sessions: ["c1"],
  apps: {
    c1: {provider: "colab", gpu: "L4", local_port: 18081, remote_port: 18081, start_cmd: "echo c1", expose_mode: "vps"},
    k1: {provider: "kaggle", gpu: "T4x2", local_port: 18082, remote_port: 18082, max_run_hours: 4.0, start_cmd: "echo k1", expose_mode: "vps"}
  },
  endpoints: {
    c1: {status: "running", expose_mode: "vps", local_url: "http://127.0.0.1:18081", status_detail: "ok"},
    k1: {status: "idle", expose_mode: "vps", local_url: "http://127.0.0.1:18082", status_detail: "idle"}
  },
  summary: {overall_status: "running", starting_count: 0, running_count: 1, active_count: 1, remaining_cu: 12.0, hourly_cu: 1.5},
  kaggle: {weekly_used_h: 3.5, weekly_limit_h: 30.0, weekly_remaining_h: 26.5, hourly_burn_h: 0.0, starting_count: 0, running_count: 0, active_sessions: [], raw: "used=3.5h/30.0h"}
};
lastStatusRes = sample;
applyDeck("colab", false);
renderSummary(sample);
renderList(sample);
const colabDeck = document.body.dataset.deck;
const colabApps = byId("apps").children.map(c => c.dataset.app).filter(Boolean);
const colabLbl = byId("g-all-lbl").textContent;
applyDeck("kaggle", true);
renderSummary(sample);
renderList(sample);
const kaggleDeck = document.body.dataset.deck;
const kaggleApps = byId("apps").children.map(c => c.dataset.app).filter(Boolean);
const kaggleLbl = byId("g-all-lbl").textContent;
const kaggleCu = byId("stat-cu").textContent;
const colabPip = byId("card-colab-pip").textContent;
const kagglePip = byId("card-kaggle-pip").textContent;
return { colabDeck, colabApps, colabLbl, kaggleDeck, kaggleApps, kaggleLbl, kaggleCu, colabPip, kagglePip };
""")
        self.assertEqual(result["colabDeck"], "colab")
        self.assertEqual(result["colabApps"], ["c1"])
        self.assertIn("Colab", result["colabLbl"])
        self.assertEqual(result["kaggleDeck"], "kaggle")
        self.assertEqual(result["kaggleApps"], ["k1"])
        self.assertIn("Kaggle", result["kaggleLbl"])
        self.assertIn("26.5", result["kaggleCu"])
        self.assertIn("1", result["colabPip"])
        self.assertIn("0", result["kagglePip"])


if __name__ == "__main__":
    unittest.main()
