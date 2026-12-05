# -*- coding: utf-8 -*-
"""模块 9：独立登录页与控制台多用户/CU 账本浮层模板（纯 DOM API 渲染，无动态 HTML 拼接）。"""
from __future__ import annotations

import html
import json

LOGIN_PAGE_TEMPLATE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>CRYO // PHANTOM GATE</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Bangers&family=Noto+Sans+SC:wght@500;700;900&display=swap" rel="stylesheet">
<style>
:root{--red:#d90429;--ink:#0b090a;--paper:#fbf8f1;--paper-dim:#ece4d3;--yellow:#ffbe0b;--cyan:#00f5d4;--cyan-ink:#003b36;--sans:"Noto Sans SC",-apple-system,BlinkMacSystemFont,sans-serif;--comic:"Bangers","Noto Sans SC",sans-serif;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;--ease-snap:cubic-bezier(0.16,1,0.3,1)}*{box-sizing:border-box;margin:0;padding:0}[hidden]{display:none!important}
body{min-height:100vh;display:flex;align-items:center;justify-content:center;padding:20px;background-color:var(--red);background-image:radial-gradient(rgba(11,9,10,0.26) 2px,transparent 2.4px),linear-gradient(125deg,var(--red) 0%,var(--red) 58%,#b30221 58%,#b30221 100%);background-size:16px 16px,100% 100%;color:var(--ink);font-family:var(--sans)}
.gate-card{width:min(460px,100%);background:var(--ink);color:var(--paper);border:4px solid var(--paper);box-shadow:10px 10px 0 var(--yellow);transform:rotate(-0.4deg)}
.gate-head{background:var(--red);border-bottom:4px solid var(--paper);padding:16px 20px;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:nowrap}
.gate-title{font-family:var(--comic);font-size:30px;letter-spacing:0.03em;line-height:1;color:var(--paper);text-shadow:3px 3px 0 var(--ink);transform:skewX(-8deg);white-space:nowrap}
.gate-port{font-family:var(--mono);font-size:11px;font-weight:900;background:var(--yellow);color:var(--ink);padding:3px 8px;border:2px solid var(--ink);transform:skewX(-8deg);white-space:nowrap;flex-shrink:0}
.gate-body{padding:22px;display:flex;flex-direction:column;gap:15px}
.setup-warn{background:var(--yellow);color:var(--ink);border:3px solid var(--paper);padding:11px 13px;font-size:13px;font-weight:900;line-height:1.5}
.setup-warn code{font-family:var(--mono);background:var(--ink);color:var(--cyan);padding:1px 6px}
.field{display:flex;flex-direction:column;gap:6px}.field label{font-size:13px;font-weight:900;color:var(--yellow)}
input{background:var(--paper);color:var(--ink);border:3px solid var(--ink);box-shadow:4px 4px 0 var(--red);padding:10px 12px;font:700 14px var(--sans);width:100%}input:-webkit-autofill{-webkit-text-fill-color:var(--ink);box-shadow:0 0 0 1000px var(--paper) inset}
input:focus{outline:3px solid var(--cyan);outline-offset:2px}
.login-btn{margin-top:4px;padding:12px 16px;border:3px solid var(--paper);background:var(--yellow);color:var(--ink);font:900 16px var(--sans);cursor:pointer;transform:skewX(-8deg);box-shadow:5px 5px 0 var(--red);transition:transform 140ms var(--ease-snap),background-color 140ms ease-out}
.login-btn:hover:not(:disabled){background:var(--cyan);transform:skewX(-8deg) translate(-2px,-2px)}.login-btn:disabled{opacity:0.5;cursor:not-allowed}
.err-box{padding:10px 12px;border:3px solid var(--paper);background:var(--red);color:var(--paper);font-size:13px;font-weight:900}
.gate-foot{padding:11px 22px;border-top:2px solid #2b2224;font-size:12px;color:#d6cec2;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}
.gate-foot code{font-family:var(--mono);color:var(--yellow)}
</style></head><body data-root-path="__ROOT_PATH__" data-cookie-domain="__COOKIE_DOMAIN__">
<form id="login-form" class="gate-card" novalidate>
  <div class="gate-head"><h1 class="gate-title">CRYO // PHANTOM GATE</h1><span class="gate-port">ACCESS GATE</span></div>
  <div class="gate-body">
    <div id="setup-box" class="setup-warn" __SETUP_HIDDEN__>尚未初始化管理员账号：请通过 SSH 执行 <code>cryo-colab passwd admin</code> 或设置环境变量 <code>CRYO_ADMIN_PASSWORD</code> 后重启服务。</div>
    <div class="field"><label for="u">代号 (USERNAME)</label><input id="u" name="username" type="text" autocomplete="username" placeholder="输入用户名 (如 admin)" required></div>
    <div class="field"><label for="p">通行密钥 (PASSWORD)</label><input id="p" name="password" type="password" autocomplete="current-password" placeholder="输入登录密码" required></div>
    <button id="go" class="login-btn" type="submit">验证身份并进入控制台 !</button>
    <div id="err" class="err-box" hidden></div>
  </div>
  <div class="gate-foot"><span>忘记密码可在宿主机执行 <code>cryo-colab passwd 用户名</code> 重置</span><span>SESSION COOKIE · ANTI-PROXY-DRIFT</span></div>
</form>
<script>
const form = document.getElementById("login-form"), uEl = document.getElementById("u"), pEl = document.getElementById("p"), btn = document.getElementById("go"), errEl = document.getElementById("err");
function apiUrl(p) { const r = String(p || "").replace(/^[/]+/, ""), rp = document.body.dataset.rootPath || "", pn = window.location.pathname || "/"; return rp ? (rp + "/" + r) : ((pn.endsWith("/") ? "" : (pn + "/")) + r); }
function safeNextUrl() {
  const raw = new URLSearchParams(window.location.search).get("next") || "", dom = (document.body.dataset.cookieDomain || "").toLowerCase();
  if (!raw || !dom || !dom.startsWith(".")) return "";
  try { const u = new URL(raw), h = u.hostname.toLowerCase(); if (u.protocol === "https:" && !u.username && !u.password && h.endsWith(dom) && h.length > dom.length) return u.href; } catch (_) {}
  return "";
}
function showErr(msg) { errEl.hidden = !msg; errEl.textContent = msg || ""; }
form.addEventListener("submit", async function (ev) {
  ev.preventDefault(); showErr("");
  const username = uEl.value.trim(), password = pEl.value;
  if (!username || !password) { showErr("请填写用户名与密码"); (!username ? uEl : pEl).focus(); return; }
  btn.disabled = true; btn.textContent = "验证中...";
  try {
    const res = await fetch(apiUrl("api/auth/login"), {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({username: username, password: password})});
    if (!res.ok) {
      let msg = "登录失败 (" + res.status + ")";
      try { const d = await res.json(); if (d && d.detail) msg = String(d.detail); } catch (_) {}
      showErr(msg); return;
    }
    const next = safeNextUrl(); if (next) window.location.assign(next); else window.location.reload();
  } catch (e) { showErr("网络请求异常: " + String(e.message || e)); }
  finally { btn.disabled = false; btn.textContent = "验证身份并进入控制台 !"; }
});
uEl.focus();
</script></body></html>"""

AUTH_OVERLAY_TEMPLATE = """<style>
.user-pill{font-family:var(--mono);font-size:12px;font-weight:900;background:var(--cyan);color:var(--cyan-ink);padding:4px 9px;border:2px solid var(--paper);transform:skewX(-6deg);white-space:nowrap}
.starter-chip{font-family:var(--mono);font-size:11px;font-weight:900;padding:2px 7px;border:1px solid var(--ink);background:#fff6cc;color:var(--ink)}
.auth-dialog{width:min(880px,100%);max-height:90vh;display:flex;flex-direction:column;background:var(--ink);color:var(--paper);border:4px solid var(--paper);box-shadow:10px 10px 0 var(--cyan)}
.auth-dialog.narrow{width:min(440px,100%)}
.auth-dialog .panel-cut{background:var(--red);color:var(--paper);border-bottom-color:var(--paper)}
.auth-body{padding:16px 18px;overflow-y:auto;display:flex;flex-direction:column;gap:14px}
.lg-sec{background:#161214;border:2px solid #352b2e;padding:12px 14px;display:flex;flex-direction:column;gap:10px}
.lg-sec-head{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;font-family:var(--mono);font-size:12px;font-weight:900;color:var(--yellow);border-bottom:2px solid #2e2427;padding-bottom:5px}
.u-create-bar{display:grid;grid-template-columns:1.1fr 1.2fr 0.8fr 0.9fr auto;gap:8px;align-items:end}
.u-table-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
.u-table{width:100%;min-width:560px;border-collapse:collapse;font-size:12px;background:var(--paper);color:var(--ink);border:3px solid var(--ink)}
.u-table th{background:var(--yellow);color:var(--ink);font-weight:900;text-align:left;padding:8px 10px;border-bottom:3px solid var(--ink)}
.u-table td{padding:8px 10px;border-bottom:2px solid var(--ink);vertical-align:middle;font-weight:700}
.u-acts{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.mini-btn{padding:4px 8px;border:2px solid var(--ink);background:var(--paper-dim);color:var(--ink);font:900 11px var(--sans);cursor:pointer}
.mini-btn:hover{background:var(--yellow)}.mini-btn.danger{background:var(--red);color:var(--paper)}
.inline-box{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}
.inline-box input{width:150px;padding:4px 7px;font-size:12px;background:var(--paper);color:var(--ink)}
.auth-dialog input,.auth-dialog select{background:var(--paper);color:var(--ink)}
body.role-user .summon-panel,body.role-user #toggle-summon{display:none!important}body.role-user .arena{grid-template-columns:1fr!important}
@media (max-width:780px){.u-create-bar{grid-template-columns:1fr 1fr}}
@media (max-width:680px){.user-pill{transform:none;white-space:normal;font-size:11px}}
</style>
<script>
(function () {
  let me = __USER_JSON__, starters = {};
  const el = function (tag, cls, txt) { const n = document.createElement(tag); if (cls) n.className = cls; if (txt !== undefined) n.textContent = txt; return n; };
  if (me.role !== "admin") document.body.classList.add("role-user");
  function fmtCuText(u) { return u.username + " · " + Number(u.cu_used || 0).toFixed(2) + (u.cu_limit ? ("/" + Number(u.cu_limit).toFixed(0)) : "") + " CU"; }
  function fmtCuTitle(u) { return u.username + " [" + String(u.role || "user").toUpperCase() + "] · 已耗 " + Number(u.cu_used || 0).toFixed(2) + (u.cu_limit ? ("/" + Number(u.cu_limit).toFixed(2)) : "") + " CU"; }
  const tools = document.querySelector(".hud-tools"), pill = el("span", "user-pill", fmtCuText(me));
  pill.title = fmtCuTitle(me);
  const ledgerBtn = el("button", "cmd-btn btn-go", me.role === "admin" ? "用户与账本" : "个人账单"); ledgerBtn.type = "button";
  const pwdBtn = el("button", "cmd-btn btn-ghost", "改密码"); pwdBtn.type = "button";
  const outBtn = el("button", "cmd-btn btn-abort", "退出"); outBtn.type = "button";
  if (tools) { const acctGrp = el("div", "tool-group acct-group"); acctGrp.append(pill, ledgerBtn, pwdBtn, outBtn); tools.appendChild(acctGrp); }

  // 修改个人密码弹窗（支持表单回车提交、点击遮罩与 Esc 关闭）
  const pwdMask = el("div", "modal-mask"); pwdMask.hidden = true;
  const pwdDlg = el("div", "auth-dialog narrow"), pwdHead = el("div", "panel-cut"), pwdBody = el("form", "auth-body");
  pwdDlg.setAttribute("role", "dialog"); pwdDlg.setAttribute("aria-modal", "true"); pwdBody.noValidate = true;
  const pwdClose = el("button", "cmd-btn btn-ghost", "关闭 ×"); pwdClose.type = "button";
  pwdHead.append(el("h2", "", "修改登录密码"), pwdClose);
  function pwdField(lbl, ph, ac) { const f = el("div", "field"), l = el("label", "", lbl), i = el("input"); i.type = "password"; i.placeholder = ph; i.autocomplete = ac; f.append(l, i); return {wrap: f, inp: i}; }
  const fOld = pwdField("当前密码", "输入当前密码", "current-password"), fNew = pwdField("新密码 (至少 8 位)", "输入新密码", "new-password"), fCfm = pwdField("确认新密码", "再次输入新密码", "new-password");
  const pwdMsg = el("div", "comic-toast"); pwdMsg.hidden = true;
  const pwdSave = el("button", "cmd-btn btn-summon", "确认更新密码 !"); pwdSave.type = "submit";
  pwdBody.append(fOld.wrap, fNew.wrap, fCfm.wrap, pwdSave, pwdMsg); pwdDlg.append(pwdHead, pwdBody); pwdMask.appendChild(pwdDlg); document.body.appendChild(pwdMask);
  pwdClose.onclick = function () { pwdMask.hidden = true; };
  pwdMask.addEventListener("click", function (ev) { if (ev.target === pwdMask) pwdMask.hidden = true; });
  pwdBtn.onclick = function () { fOld.inp.value = fNew.inp.value = fCfm.inp.value = ""; pwdMsg.hidden = true; pwdMask.hidden = false; fOld.inp.focus(); };
  pwdBody.addEventListener("submit", async function (ev) {
    ev.preventDefault();
    if (!fOld.inp.value) { pwdMsg.hidden = false; pwdMsg.className = "comic-toast"; pwdMsg.textContent = "请先输入当前密码"; fOld.inp.focus(); return; }
    if (fNew.inp.value.length < 8) { pwdMsg.hidden = false; pwdMsg.className = "comic-toast"; pwdMsg.textContent = "新密码长度至少 8 位"; fNew.inp.focus(); return; }
    if (fNew.inp.value !== fCfm.inp.value) { pwdMsg.hidden = false; pwdMsg.className = "comic-toast"; pwdMsg.textContent = "两次输入的新密码不一致"; fCfm.inp.focus(); return; }
    pwdSave.disabled = true; pwdSave.textContent = "保存中...";
    try {
      const r = await api("api/auth/password", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({current_password: fOld.inp.value, new_password: fNew.inp.value})});
      if (r && r.csrf_token) window.__cryoCsrf = r.csrf_token;
      pwdMask.hidden = true; showFeedback("密码已修改，其他设备上的旧登录会话已自动失效！", "ok");
    } catch (e) { pwdMsg.hidden = false; pwdMsg.className = "comic-toast"; pwdMsg.textContent = String(e.message || e); }
    finally { pwdSave.disabled = false; pwdSave.textContent = "确认更新密码 !"; }
  });

  // 用户管理与 CU 账本弹窗（支持点击遮罩与 Esc 关闭）
  const lgMask = el("div", "modal-mask"); lgMask.hidden = true;
  const lgDlg = el("div", "auth-dialog"), lgHead = el("div", "panel-cut"), lgBody = el("div", "auth-body");
  lgDlg.setAttribute("role", "dialog"); lgDlg.setAttribute("aria-modal", "true");
  const lgClose = el("button", "cmd-btn btn-ghost", "关闭 ×"); lgClose.type = "button";
  lgHead.append(el("h2", "", me.role === "admin" ? "用户管理与 CU 估算账本" : "个人 CU 消耗账单"), lgClose);
  const lgToast = el("div", "comic-toast"); lgToast.hidden = true;
  const lgContent = el("div"); lgContent.style.display = "flex"; lgContent.style.flexDirection = "column"; lgContent.style.gap = "14px";
  lgBody.append(lgToast, lgContent); lgDlg.append(lgHead, lgBody); lgMask.appendChild(lgDlg); document.body.appendChild(lgMask);
  lgClose.onclick = function () { lgMask.hidden = true; };
  lgMask.addEventListener("click", function (ev) { if (ev.target === lgMask) lgMask.hidden = true; });
  window.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { if (!pwdMask.hidden) pwdMask.hidden = true; else if (!lgMask.hidden) lgMask.hidden = true; } });
  function lgNote(txt, ok) { lgToast.hidden = !txt; lgToast.className = "comic-toast" + (ok ? " ok" : ""); lgToast.textContent = txt || ""; }

  function buildSessionsTable(rows) {
    const wrap = el("div", "u-table-wrap"), tbl = el("table", "u-table"), thead = el("thead"), trH = el("tr"), tbody = el("tbody");
    ["应用", "启动人", "GPU", "启动时间", "状态 / 原因", "估算消耗 CU"].forEach(function (h) { trH.appendChild(el("th", "", h)); });
    thead.appendChild(trH);
    if (!rows || !rows.length) { const tr = el("tr"), td = el("td", "", "暂无算力消耗记录"); td.colSpan = 6; tr.appendChild(td); tbody.appendChild(tr); }
    else rows.forEach(function (s) {
      const tr = el("tr"), st = s.ended_at ? ("已结束 (" + (s.end_reason || "stopped") + ")") : "运行计费中";
      [s.app_name, s.username, s.gpu, new Date(s.started_at * 1000).toLocaleString(), st, Number(s.cu_burned || 0).toFixed(3) + " CU"].forEach(function (v) { tr.appendChild(el("td", "", v)); });
      tbody.appendChild(tr);
    });
    tbl.append(thead, tbody); wrap.appendChild(tbl); return wrap;
  }

  async function loadLedger(keepNotice) {
    if (!keepNotice) lgNote("");
    lgContent.replaceChildren(el("div", "sync-pill", "正在读取账本数据..."));
    try {
      if (me.role !== "admin") {
        const d = await api("api/auth/me"); me = d.user; pill.textContent = fmtCuText(me); pill.title = fmtCuTitle(me);
        const s1 = el("div", "lg-sec"), h1 = el("div", "lg-sec-head"); h1.append(el("span", "", "01 // 个人算力概览"), el("span", "sync-pill", "已耗 " + Number(me.cu_used).toFixed(2) + " CU · 配额 " + (me.cu_limit ? (Number(me.cu_limit).toFixed(2) + " CU") : "不限")));
        s1.append(h1, el("div", "sync-pill", "按本人点击启动的实例时长估算；如需调整配额请联系管理员。"));
        const s2 = el("div", "lg-sec"), h2 = el("div", "lg-sec-head"); h2.append(el("span", "", "02 // 最近算力消耗流水")); s2.append(h2, buildSessionsTable(d.sessions));
        lgContent.replaceChildren(s1, s2);
        return;
      }
      const d = await api("api/users");
      const bar = el("form", "u-create-bar"); bar.noValidate = true;
      function cInp(lbl, type, ph) { const f = el("div", "field"), i = el("input"); i.type = type; i.placeholder = ph; f.append(el("label", "", lbl), i); return {f: f, i: i}; }
      const cU = cInp("新建用户名", "text", "如 alice"), cP = cInp("初始密码 (>=8位)", "password", "设置初始密码"), cLim = cInp("CU 配额上限", "number", "留空为不限");
      cLim.i.step = "0.5"; cLim.i.min = "0.5";
      const fRole = el("div", "field"), sRole = el("select");
      [["user", "普通成员 (user)"], ["admin", "管理员 (admin)"]].forEach(function (kv) { const o = el("option", "", kv[1]); o.value = kv[0]; sRole.appendChild(o); });
      fRole.append(el("label", "", "角色权限"), sRole);
      const addB = el("button", "cmd-btn btn-go", "创建账号 !"); addB.type = "submit";
      bar.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const uname = cU.i.value.trim();
        if (!uname || cP.i.value.length < 8) { lgNote("请填写用户名且初始密码至少 8 位", false); (!uname ? cU.i : cP.i).focus(); return; }
        addB.disabled = true; addB.textContent = "创建中...";
        try {
          const lim = cLim.i.value.trim() === "" ? null : Number(cLim.i.value);
          await api("api/users", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({username: uname, password: cP.i.value, role: sRole.value, cu_limit: lim})});
          await loadLedger(true); lgNote("已创建用户 [" + uname.toLowerCase() + "]", true);
        } catch (e) { lgNote(String(e.message || e), false); }
        finally { addB.disabled = false; addB.textContent = "创建账号 !"; }
      });
      bar.append(cU.f, cP.f, fRole, cLim.f, addB);

      const uWrap = el("div", "u-table-wrap"), tbl = el("table", "u-table"), thead = el("thead"), trH = el("tr"), tbody = el("tbody");
      ["用户名", "角色", "状态", "累计消耗 CU", "配额上限", "管理操作"].forEach(function (h) { trH.appendChild(el("th", "", h)); });
      thead.appendChild(trH);
      (d.users || []).forEach(function (u) {
        const tr = el("tr"), tdAct = el("td"), acts = el("div", "u-acts"), slot = el("div");
        [u.username, u.role, u.disabled ? "已禁用" : "正常", Number(u.cu_used).toFixed(3) + " CU", u.cu_limit !== null ? (Number(u.cu_limit).toFixed(2) + " CU") : "不限"].forEach(function (v) { tr.appendChild(el("td", "", v)); });
        function mini(txt, cls, fn) { const b = el("button", "mini-btn" + (cls ? " " + cls : ""), txt); b.type = "button"; b.onclick = fn; return b; }
        acts.appendChild(mini("设配额", "", function () {
          slot.replaceChildren(); const box = el("div", "inline-box"), inp = el("input"); inp.type = "number"; inp.step = "0.5"; inp.placeholder = "留空=不限"; inp.value = u.cu_limit !== null ? u.cu_limit : "";
          async function saveLim() { try { await api("api/users/" + encodeURIComponent(u.username) + "/update", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({cu_limit: inp.value.trim() === "" ? null : Number(inp.value), clear_cu_limit: inp.value.trim() === ""})}); await loadLedger(true); lgNote("已更新 [" + u.username + "] 配额上限", true); } catch (e) { lgNote(String(e.message || e), false); } }
          inp.addEventListener("keydown", function (ke) { if (ke.key === "Enter") saveLim(); if (ke.key === "Escape") slot.replaceChildren(); });
          box.append(inp, mini("保存", "", saveLim), mini("取消", "", function () { slot.replaceChildren(); })); slot.appendChild(box); inp.focus();
        }));
        acts.appendChild(mini("重置密码", "", function () {
          slot.replaceChildren(); const box = el("div", "inline-box"), inp = el("input"); inp.type = "password"; inp.placeholder = "新密码 (>=8位)";
          async function doReset() { if (inp.value.length < 8) { lgNote("新密码至少 8 位", false); inp.focus(); return; } try { await api("api/users/" + encodeURIComponent(u.username) + "/password", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({new_password: inp.value})}); lgNote("已重置 [" + u.username + "] 密码并踢出旧会话", true); slot.replaceChildren(); } catch (e) { lgNote(String(e.message || e), false); } }
          inp.addEventListener("keydown", function (ke) { if (ke.key === "Enter") doReset(); if (ke.key === "Escape") slot.replaceChildren(); });
          box.append(inp, mini("确认重置", "", doReset), mini("取消", "", function () { slot.replaceChildren(); })); slot.appendChild(box); inp.focus();
        }));
        acts.appendChild(mini("清零账单", "", async function () { if (!window.confirm("确认清零 [" + u.username + "] 的累计 CU 消耗记录？")) return; try { await api("api/users/" + encodeURIComponent(u.username) + "/update", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({reset_cu_used: true})}); await loadLedger(true); lgNote("已清零 [" + u.username + "] 累计消耗", true); } catch (e) { lgNote(String(e.message || e), false); } }));
        acts.appendChild(mini(u.disabled ? "启用" : "禁用", "", async function () { try { await api("api/users/" + encodeURIComponent(u.username) + "/update", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({disabled: !u.disabled})}); await loadLedger(true); lgNote("已" + (u.disabled ? "启用" : "禁用") + "账号 [" + u.username + "]", true); } catch (e) { lgNote(String(e.message || e), false); } }));
        if (u.username !== me.username) acts.appendChild(mini("删除", "danger", async function () { if (!window.confirm("确认永久删除账号 [" + u.username + "]？")) return; try { await api("api/users/" + encodeURIComponent(u.username) + "/delete", {method: "POST"}); await loadLedger(true); lgNote("已删除账号 [" + u.username + "]", true); } catch (e) { lgNote(String(e.message || e), false); } }));
        tdAct.append(acts, slot); tr.appendChild(tdAct); tbody.appendChild(tr);
      });
      tbl.append(thead, tbody); uWrap.appendChild(tbl);
      const secCreate = el("div", "lg-sec"), hCreate = el("div", "lg-sec-head"); hCreate.append(el("span", "", "01 // 新建账号")); secCreate.append(hCreate, bar);
      const secUsers = el("div", "lg-sec"), hUsers = el("div", "lg-sec-head"); hUsers.append(el("span", "", "02 // 账号与配额总览"), el("span", "sync-pill", "全部累计记账: " + Number(d.total_tracked_cu || 0).toFixed(3) + " CU")); secUsers.append(hUsers, uWrap);
      const secSess = el("div", "lg-sec"), hSess = el("div", "lg-sec-head"); hSess.append(el("span", "", "03 // 最近 30 条算力消耗流水"), el("span", "sync-pill", "按点击启动人计账")); secSess.append(hSess, buildSessionsTable(d.sessions));
      lgContent.replaceChildren(secCreate, secUsers, secSess);
    } catch (e) { lgNote(String(e.message || e), false); }
  }
  ledgerBtn.onclick = function () { lgMask.hidden = false; loadLedger(); };
  outBtn.onclick = async function () { try { await api("api/auth/logout", {method: "POST"}); } catch (_) {} window.location.reload(); };

  function decorateCards() {
    document.querySelectorAll(".raid-card").forEach(function (cardEl) {
      const appName = cardEl.dataset.app, fCol = cardEl.querySelector(".fighter-col");
      if (me.role !== "admin") {
        cardEl.querySelectorAll(".tactics-col button").forEach(function (b) { if (b.textContent === "编辑" || b.textContent === "删除") b.hidden = true; });
      }
      if (!fCol) return;
      let tag = fCol.querySelector(".starter-chip"); const info = starters[appName];
      if (info && info.started_by) {
        const txt = info.started_by + " · " + Number(info.burned_cu || 0).toFixed(2) + " CU";
        if (!tag) { tag = el("span", "starter-chip"); fCol.appendChild(tag); }
        if (tag.textContent !== txt) { tag.textContent = txt; tag.title = "启动人: " + info.started_by + " · 本次累计估算 " + Number(info.burned_cu || 0).toFixed(3) + " CU"; }
      } else if (tag) tag.remove();
    });
  }

  const origFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    if (window.__cryoCsrf && init && init.headers && init.headers["X-Cryo-Token"]) init.headers["X-Cryo-Token"] = window.__cryoCsrf;
    const res = await origFetch(input, init);
    if (res.status === 401 && String(input).indexOf("api/auth/login") < 0) { window.location.reload(); return res; }
    if (res.ok && /(^|[/])api[/]status$/.test(String(input))) {
      res.clone().json().then(function (d) {
        if (d && d.user) { me = d.user; pill.textContent = fmtCuText(me); pill.title = fmtCuTitle(me); }
        starters = (d && d.starters) || {}; setTimeout(decorateCards, 0);
      }).catch(function () {});
    }
    return res;
  };
})();
</script>"""


def render_login_page(web_port: int, needs_setup: bool, root_path: str = "", cookie_domain: str = "") -> str:
    return (LOGIN_PAGE_TEMPLATE
            .replace("__WEB_PORT__", str(int(web_port)))
            .replace("__ROOT_PATH__", html.escape(root_path or "", quote=True))
            .replace("__COOKIE_DOMAIN__", html.escape(cookie_domain or "", quote=True))
            .replace("__SETUP_HIDDEN__", "" if needs_setup else "hidden"))


def render_auth_overlay(user: dict) -> str:
    safe_user = {"username": user["username"], "role": user["role"],
                 "cu_used": user.get("cu_used", 0.0), "cu_limit": user.get("cu_limit")}
    return AUTH_OVERLAY_TEMPLATE.replace("__USER_JSON__", json.dumps(safe_user, ensure_ascii=False))
