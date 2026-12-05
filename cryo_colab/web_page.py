# -*- coding: utf-8 -*-
"""模块 7：Web 控制台页面模板（纯 DOM API 写入，按 window.location.hostname 渲染访问地址）。"""
from __future__ import annotations

from .web_page_styles import BODY_HTML, FX_SCRIPT, STYLE

SCRIPT = r"""
const token = __TOKEN_JSON__;
const STAGES = ["apt", "always", "drive", "cache_restore", "build", "models", "wait_service", "ready"];
const STATUS_LABELS = {idle:"潜伏待机",starting:"充能引导中",waiting_drive_auth:"等待云盘授权",running:"出击运行中",stopping:"撤退销毁中",stopped:"已归零待机",error:"作战异常"};
const byId = function (id) { return document.getElementById(id); };
const splitLines = function (s) { return String(s || "").split(/\r?\n/).map(function (x) { return x.trim(); }).filter(Boolean); };
let pollTimer = 0, filterMode = "all", searchQuery = "", lastStatusRes = null, editTarget = "", editJsonMode = false, logTarget = "", logTimer = 0, logAutoFollow = true;
function apiUrl(p) { const r = String(p || "").replace(/^[/]+/, ""), rp = document.body.dataset.rootPath || "", pn = window.location.pathname || "/"; return rp ? (rp + "/" + r) : ((pn.endsWith("/") ? "" : (pn + "/")) + r); }
async function api(path, opt) {
  opt = Object.assign({}, opt); opt.headers = Object.assign({"X-Cryo-Token": token}, opt.headers || {});
  const res = await fetch(apiUrl(path), opt);
  if (!res.ok) { const raw = await res.text(); let msg = raw || ("请求失败 (" + res.status + ")"); try { const d = JSON.parse(raw); if (d && d.detail) msg = typeof d.detail === "string" ? d.detail : JSON.stringify(d.detail); } catch (_) {} throw new Error(msg); }
  return res.json();
}
async function copyText(text, btnEl, okLabel) {
  if (navigator.clipboard && navigator.clipboard.writeText) { try { await navigator.clipboard.writeText(text || ""); } catch (_) {} }
  if (!btnEl) return;
  const orig = btnEl.dataset.orig || btnEl.textContent; btnEl.dataset.orig = orig; btnEl.textContent = okLabel || "已复制";
  clearTimeout(btnEl._ct); btnEl._ct = setTimeout(function () { btnEl.textContent = orig; }, 1200);
}
function showFeedback(text, kind) {
  const box = byId("feedback"), dock = byId("toast-dock");
  if (box && !byId("summon-modal").hidden) { box.hidden = false; box.className = "comic-toast " + (kind || ""); box.textContent = text; }
  if (dock) { const item = document.createElement("div"); item.className = "comic-toast " + (kind || ""); item.textContent = text; item.title = "点击关闭提示"; item.onclick = function () { item.remove(); }; dock.appendChild(item); while (dock.children.length > 3) dock.firstChild.remove(); setTimeout(function () { item.remove(); }, kind === "ok" ? 4200 : 6500); }
}
function showPreview(title, data) { const ins = byId("inspector"); ins.hidden = false; byId("inspector-title").textContent = title; byId("preview").textContent = JSON.stringify(data, null, 2); ins.scrollIntoView({behavior: REDUCED ? "auto" : "smooth", block: "nearest"}); }
function urlRow(label, url) {
  const wrap = document.createElement("div"), main = document.createElement("div"), tag = document.createElement("span"), link = document.createElement("a"), cp = document.createElement("button");
  wrap.className = "url-card"; main.className = "url-main"; tag.className = "url-tag"; tag.textContent = label;
  link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer"; link.textContent = url;
  cp.type = "button"; cp.className = "mini-copy"; cp.textContent = "复制"; cp.addEventListener("click", function () { copyText(url, cp, "已复制"); });
  main.append(tag, link); wrap.append(main, cp); return wrap;
}
function btn(text, cls, onClick) {
  const b = document.createElement("button"); b.type = "button"; b.className = "cmd-btn " + (cls || ""); b.textContent = text;
  b.addEventListener("click", async function (ev) { b.disabled = true; try { await onClick(ev); } catch (err) { showFeedback(String(err.message || err), "error"); } finally { b.disabled = false; } });
  return b;
}
function menuItem(text, cls, onClick, closeMenu) {
  const b = document.createElement("button"); b.type = "button"; b.className = "more-item" + (cls ? " " + cls : ""); b.textContent = text;
  b.addEventListener("click", async function (ev) { if (closeMenu) closeMenu(); b.disabled = true; try { await onClick(ev); } catch (err) { showFeedback(String(err.message || err), "error"); } finally { b.disabled = false; } });
  return b;
}
function closeAllMenus(except) { document.querySelectorAll(".more-menu").forEach(function (m) { if (m !== except) m.hidden = true; }); }
document.addEventListener("click", function (ev) { if (!ev.target || !ev.target.closest || !ev.target.closest(".more-wrap")) closeAllMenus(null); });
function cleanBubbleText(endpoint) {
  endpoint = endpoint || {};
  let msg = String(endpoint.status_detail || endpoint.last_message || "未启动（0 CU 待机）").trim();
  if (endpoint.cache_note) msg = msg.replace(/\s*·\s*后台异步回写云盘缓存中$/, "");
  if (endpoint.status === "starting") msg = msg.replace(/\s*·\s*引导中:\s*[a-zA-Z0-9_-]+\s*(?=·|$)/, "");
  return msg || "未启动（0 CU 待机）";
}
function sortAppNames(names, endpoints, active) {
  const act = new Set(active || []);
  function rank(name) {
    const st = ((endpoints || {})[name] || {}).status || "idle";
    if (act.has(name) || st === "running") return 0;
    if (st === "starting" || st === "waiting_drive_auth" || st === "stopping") return 1;
    if (st === "error") return 2;
    return 3;
  }
  return names.slice().sort(function (a, b) { return rank(a) - rank(b); });
}
function patchStageTrack(track, status, stage) {
  const cells = track.querySelector(".combo-cells"), segs = cells ? cells.children : [], idx = STAGES.indexOf(stage);
  STAGES.forEach(function (st, i) {
    const cls = "c-seg" + ((status === "running" || (idx >= 0 && i < idx) || stage === "ready") ? " done" : ((idx === i && (status === "starting" || status === "waiting_drive_auth")) ? " active" : ((status === "error" && idx === i) ? " err" : "")));
    if (segs[i] && segs[i].className !== cls) segs[i].className = cls;
  });
  let cap = track.querySelector(".combo-lbl");
  if (stage) { const capText = "STAGE [" + (idx >= 0 ? (idx + 1) + "/8" : "RUN") + "] >> " + stage.toUpperCase(); if (!cap) { cap = document.createElement("div"); cap.className = "combo-lbl"; track.appendChild(cap); } if (cap.textContent !== capText) cap.textContent = capText; }
  else if (cap) cap.remove();
}
function buildStageTrack(status, stage) {
  const wrap = document.createElement("div"), cells = document.createElement("div"); wrap.className = "combo-meter"; cells.className = "combo-cells";
  STAGES.forEach(function (st, i) { const seg = document.createElement("span"); seg.className = "c-seg"; seg.title = "STAGE " + (i + 1) + "/8: " + st; cells.appendChild(seg); });
  wrap.appendChild(cells); patchStageTrack(wrap, status, stage); return wrap;
}
function renderCardTactics(cActs, name, cfg, statusText, isRunning, inStartup) {
  cActs.replaceChildren();
  const busy = isRunning || inStartup || statusText === "stopping", alertLog = inStartup || statusText === "error";
  if (statusText === "waiting_drive_auth") cActs.appendChild(btn("已完成授权，继续", "btn-stop", async function (ev) { await api("api/drive/" + encodeURIComponent(name), {method: "POST"}); triggerCutIn("DRIVE LINKED !!", name, "raid", ev); await refresh(); }));
  else if (isRunning) cActs.appendChild(btn("关闭", "btn-stop", async function (ev) { const cs = ((lastStatusRes && lastStatusRes.endpoints && lastStatusRes.endpoints[name]) || {}).cache_state; if (cs === "saving" && !window.confirm("云盘缓存正在后台回写，立即关闭会导致本次缓存丢失。确认关闭 [" + name + "]？")) return; await api("api/stop/" + encodeURIComponent(name), {method: "POST"}); triggerCutIn("FALL BACK !!", name, "summon", ev); await refresh(); }));
  else if (!inStartup && statusText !== "stopping") cActs.appendChild(btn("启动 !", "btn-go", async function (ev) { await api("api/start/" + encodeURIComponent(name), {method: "POST"}); triggerCutIn("ALL-OUT RAID !!", name + " [" + (cfg.gpu || "L4") + "]", "raid", ev); await refresh(); }));
  if (busy) cActs.appendChild(btn(inStartup ? "强行中断销毁" : "销毁", "btn-abort", async function (ev) { const cs = ((lastStatusRes && lastStatusRes.endpoints && lastStatusRes.endpoints[name]) || {}).cache_state; if (!window.confirm((cs === "saving" ? "⚠ 云盘缓存正在后台回写，强行销毁将导致缓存不完整！\n" : "") + "确认立即销毁 [" + name + "] 的云端实例并退回 0 CU？")) return; await api("api/destroy/" + encodeURIComponent(name), {method: "POST"}); triggerCutIn("FORCE ABORT !!", name + " -> 0 CU", "abort", ev); await refresh(); }));
  cActs.appendChild(btn(alertLog ? "查看日志" : "日志", alertLog ? "btn-log-alert" : "btn-ghost", async function () { openLogModal(name); }));
  const wrap = document.createElement("div"), mBtn = document.createElement("button"), menu = document.createElement("div");
  wrap.className = "more-wrap"; mBtn.type = "button"; mBtn.className = "cmd-btn btn-ghost"; mBtn.textContent = "更多 ▾"; menu.className = "more-menu"; menu.hidden = true;
  const closeMenu = function () { menu.hidden = true; };
  mBtn.addEventListener("click", function (ev) { ev.stopPropagation(); const open = menu.hidden; closeAllMenus(menu); menu.hidden = !open; });
  menu.appendChild(menuItem("编辑", "", async function () { openEditModal(name, (lastStatusRes && lastStatusRes.apps && lastStatusRes.apps[name]) || cfg, isRunning || inStartup); }, closeMenu));
  menu.appendChild(menuItem("查看", "", async function () { const detail = await api("api/status/" + encodeURIComponent(name)); showPreview("战术情报 · " + name, detail); }, closeMenu));
  if (!busy) menu.appendChild(menuItem("清理残余", "", async function (ev) { await api("api/destroy/" + encodeURIComponent(name), {method: "POST"}); triggerCutIn("CLEANUP !!", name + " -> 0 CU", "abort", ev); await refresh(); }, closeMenu));
  menu.appendChild(menuItem("删除", "danger", async function (ev) { if (!window.confirm("确认删除项目 [" + name + "]？若实例正在运行将一并停止并删除配置。")) return; await api("api/delete/" + encodeURIComponent(name), {method: "POST"}); triggerCutIn("ERASE CONTRACT", name, "abort", ev); showFeedback("已删除项目 [" + name + "]", "ok"); await refresh(); }, closeMenu));
  wrap.append(mBtn, menu); cActs.appendChild(wrap);
}
function renderCardPortal(cPortal, endpoint, localUrl, pageHost, isRunning) {
  cPortal.replaceChildren();
  if (!isRunning) { cPortal.hidden = true; return; }
  cPortal.hidden = false;
  const head = document.createElement("div"), lbl = document.createElement("span"), mode = document.createElement("span");
  head.className = "side-head"; lbl.textContent = "通道入口"; mode.textContent = endpoint.expose_mode || "local";
  head.append(lbl, mode); cPortal.appendChild(head);
  if (endpoint.expose_mode === "trycloudflare") {
    if (endpoint.public_url) { cPortal.appendChild(urlRow("公网入口 (trycloudflare.com)", endpoint.public_url)); cPortal.appendChild(urlRow("备选本地映射", localUrl)); }
    else { cPortal.appendChild(urlRow("本地映射（公网隧道等待中）", localUrl)); }
  } else { cPortal.appendChild(urlRow("本地 / VPS 映射", localUrl)); }
}
function card(name, cfg, active, endpoint, idx) {
  endpoint = endpoint || {};
  const pageHost = (window.location.hostname || "127.0.0.1"), rawLocal = endpoint.local_url || ("http://0.0.0.0:" + Number(cfg.local_port));
  const localUrl = rawLocal.replace("0.0.0.0", pageHost), statusText = endpoint.status || "idle";
  const inStartup = statusText === "starting" || statusText === "waiting_drive_auth", isRunning = (active || []).indexOf(name) >= 0 || statusText === "running";
  const row = document.createElement("article"); row.dataset.app = name;
  row.className = "raid-card card-enter" + (isRunning ? " is-running" : (inStartup ? " is-starting" : (statusText === "error" ? " is-error" : "")));
  row.style.animationDelay = Math.min(200, (idx || 0) * 40) + "ms";
  row.addEventListener("animationend", function () { row.classList.remove("card-enter"); row.style.animationDelay = ""; }, {once: true});
  const head = document.createElement("div"), body = document.createElement("div"), cSide = document.createElement("div");
  head.className = "card-head"; body.className = "card-body"; cSide.className = "side-col";
  const cName = document.createElement("div"), title = document.createElement("div"), stamp = document.createElement("span"), meta = document.createElement("span");
  cName.className = "fighter-col"; title.className = "fighter-name"; title.textContent = name;
  stamp.className = "state-stamp " + statusText; stamp.textContent = STATUS_LABELS[statusText] || statusText;
  meta.className = "meta-inline"; meta.textContent = (cfg.gpu || "L4") + " · :" + String(cfg.local_port || cfg.remote_port || 7860) + " · " + (endpoint.expose_mode || cfg.expose_mode || "local");
  cName.append(title, stamp, meta);
  const cState = document.createElement("div"), bubble = document.createElement("div");
  cState.className = "state-col"; bubble.className = "speech-box"; bubble.textContent = cleanBubbleText(endpoint);
  cState.appendChild(bubble);
  if (endpoint.cache_note) { const cp = document.createElement("div"); cp.className = "cache-pill " + (endpoint.cache_state || ""); cp.textContent = endpoint.cache_note; cState.appendChild(cp); }
  if (inStartup || isRunning || endpoint.stage) cState.appendChild(buildStageTrack(statusText, endpoint.stage || (isRunning ? "ready" : "")));
  if (endpoint.drive_auth_url) { const dRow = urlRow("需要 Google 授权（完成后点右上继续）", endpoint.drive_auth_url); dRow.classList.add("drive-auth-card"); dRow.dataset.url = endpoint.drive_auth_url; cState.appendChild(dRow); }
  const cmd = document.createElement("button"), cmdTxt = document.createElement("span"), cmdCp = document.createElement("span");
  cmd.type = "button"; cmd.className = "cmd-line"; cmd.dataset.cmd = cfg.start_cmd || ""; cmd.title = "点击复制完整启动命令: " + cmd.dataset.cmd;
  cmdTxt.className = "cmd-txt"; cmdTxt.textContent = "$ " + cmd.dataset.cmd; cmdCp.className = "cmd-copy"; cmdCp.textContent = "复制";
  cmd.append(cmdTxt, cmdCp);
  cmd.addEventListener("click", function () { copyText(cmd.dataset.cmd || "", cmdCp, "✓ 已复制"); });
  cState.appendChild(cmd);
  const cPortal = document.createElement("div"); cPortal.className = "side-block portal-col";
  cPortal.dataset.portalKey = [isRunning ? "1" : "0", endpoint.expose_mode || "local", endpoint.public_url || "", localUrl, pageHost].join("|");
  renderCardPortal(cPortal, endpoint, localUrl, pageHost, isRunning);
  const cIdle = document.createElement("div"), iRow = document.createElement("div"), swWrap = document.createElement("div"), swBtn = document.createElement("button"), swKnob = document.createElement("span"), swLbl = document.createElement("span"), swSt = document.createElement("span"), mWrap = document.createElement("label"), mInp = document.createElement("input"), mUnit = document.createElement("span");
  cIdle.className = "side-block idle-col"; iRow.className = "idle-row"; swWrap.className = "idle-sw-wrap"; swBtn.type = "button"; swBtn.setAttribute("role", "switch"); swKnob.className = "sw-knob"; swBtn.appendChild(swKnob); swLbl.textContent = "闲置自动关机"; swLbl.style.cssText = "font-size:12px;font-weight:900"; swSt.className = "idle-st"; swWrap.append(swBtn, swLbl, swSt);
  mWrap.className = "idle-min-wrap"; mInp.type = "number"; mInp.min = "1"; mInp.max = "1440"; mInp.className = "idle-min-inp"; mInp.title = "闲置自动关机阈值（分钟），修改后回车或失焦立即生效"; mUnit.textContent = "分钟"; mWrap.append(mInp, mUnit); iRow.append(swWrap, mWrap); cIdle.appendChild(iRow);
  function syncIdleUi(on, mins) { cIdle.classList.toggle("is-off", !on); swBtn.dataset.on = on ? "1" : "0"; swBtn.className = "idle-switch " + (on ? "is-on" : "is-off"); swBtn.setAttribute("aria-checked", on ? "true" : "false"); swBtn.title = on ? "关闭闲置自动关机（运行中即时生效）" : "开启闲置自动关机（运行中即时生效）"; swSt.textContent = on ? "ON" : "OFF"; if (document.activeElement !== mInp) mInp.value = String(mins); mInp.dataset.saved = String(mins); }
  async function commitIdle(nextOn, nextMin) { const mins = Math.max(1, Math.min(1440, Math.round(Number(nextMin) || Number(mInp.dataset.saved || 20)))); swBtn.disabled = mInp.disabled = true; try { const r = await api("api/idle/" + encodeURIComponent(name), {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({idle_auto_stop: nextOn, idle_timeout_min: mins})}); syncIdleUi(Boolean(r.idle_auto_stop), Number(r.idle_timeout_min || mins)); showFeedback(r.idle_auto_stop ? ("[" + name + "] 闲置自动关机: 开（" + r.idle_timeout_min + " 分钟，已生效）") : ("[" + name + "] 闲置自动关机: 关（预算上限仍生效）"), "ok"); await refresh(); } catch (err) { syncIdleUi(swBtn.dataset.on === "1", Number(mInp.dataset.saved || 20)); showFeedback(String(err.message || err), "error"); } finally { swBtn.disabled = mInp.disabled = false; } }
  swWrap.addEventListener("click", function () { if (!swBtn.disabled) commitIdle(swBtn.dataset.on !== "1", mInp.value); }); mInp.addEventListener("change", function () { commitIdle(swBtn.dataset.on === "1", mInp.value); });
  mInp.addEventListener("keydown", function (ke) { if (ke.key === "Enter") { ke.preventDefault(); mInp.blur(); } }); syncIdleUi(cfg.idle_auto_stop !== false, Number(cfg.idle_timeout_min || 20));
  const cNote = document.createElement("div"), nHead = document.createElement("div"), nLbl = document.createElement("span"), nEdit = document.createElement("button"), nBody = document.createElement("div");
  cNote.className = "side-block note-col"; nHead.className = "side-head"; nLbl.textContent = "备注"; nEdit.type = "button"; nEdit.className = "note-edit-btn"; nEdit.textContent = "改备注"; nHead.append(nLbl, nEdit);
  nBody.className = cfg.note ? "note-body" : "note-none"; nBody.dataset.note = cfg.note || ""; nBody.title = "点击编辑备注"; nBody.textContent = cfg.note || "未填写作战便签（点击填写）";
  function renderNoteView() { nEdit.hidden = false; cNote.replaceChildren(nHead, nBody); }
  function openNoteEditor() {
    cNote.dataset.editing = "1"; nEdit.hidden = true; cNote.replaceChildren(nHead); const inp = document.createElement("input"), bar = document.createElement("div");
    inp.type = "text"; inp.value = nBody.dataset.note || ""; inp.placeholder = "输入备注信息..."; bar.style.display = "flex"; bar.style.gap = "6px";
    async function saveNote() { await api("api/note/" + encodeURIComponent(name), {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({note: inp.value.trim()})}); delete cNote.dataset.editing; nBody.dataset.note = inp.value.trim(); nBody.className = nBody.dataset.note ? "note-body" : "note-none"; nBody.textContent = nBody.dataset.note || "未填写作战便签（点击填写）"; renderNoteView(); await refresh(); }
    function cancelNote() { delete cNote.dataset.editing; renderNoteView(); }
    inp.addEventListener("keydown", function (ke) { if (ke.key === "Enter") saveNote().catch(function (e) { showFeedback(String(e.message || e), "error"); }); if (ke.key === "Escape") cancelNote(); });
    bar.append(btn("保存", "btn-go", saveNote), btn("取消", "btn-ghost", async function () { cancelNote(); })); cNote.append(inp, bar); inp.focus();
  }
  nEdit.onclick = openNoteEditor; nBody.addEventListener("click", openNoteEditor); renderNoteView();
  const cActs = document.createElement("div"); cActs.className = "tactics-col";
  cActs.dataset.actsKey = [statusText, isRunning ? "1" : "0", inStartup ? "1" : "0", cfg.gpu || "L4"].join("|");
  renderCardTactics(cActs, name, cfg, statusText, isRunning, inStartup);
  cSide.append(cPortal, cIdle, cNote); head.append(cName, cActs); body.append(cState, cSide); row.append(head, body);
  row._refs = { meta, syncIdleUi, cState, stamp, bubble, cmd, cmdTxt, cNote, nBody, cPortal, cActs }; return row;
}
function updateCard(row, name, cfg, active, endpoint) {
  endpoint = endpoint || {};
  const pageHost = (window.location.hostname || "127.0.0.1"), rawLocal = endpoint.local_url || ("http://0.0.0.0:" + Number(cfg.local_port));
  const localUrl = rawLocal.replace("0.0.0.0", pageHost), statusText = endpoint.status || "idle";
  const inStartup = statusText === "starting" || statusText === "waiting_drive_auth", isRunning = (active || []).indexOf(name) >= 0 || statusText === "running", refs = row._refs || {};
  row.classList.toggle("is-running", isRunning); row.classList.toggle("is-starting", inStartup); row.classList.toggle("is-error", statusText === "error");
  const metaTxt = (cfg.gpu || "L4") + " · :" + String(cfg.local_port || cfg.remote_port || 7860) + " · " + (endpoint.expose_mode || cfg.expose_mode || "local");
  if (refs.meta && refs.meta.textContent !== metaTxt) refs.meta.textContent = metaTxt;
  if (refs.syncIdleUi) refs.syncIdleUi(cfg.idle_auto_stop !== false, Number(cfg.idle_timeout_min || 20));
  if (refs.stamp) { const st = STATUS_LABELS[statusText] || statusText, sc = "state-stamp " + statusText; if (refs.stamp.textContent !== st) refs.stamp.textContent = st; if (refs.stamp.className !== sc) refs.stamp.className = sc; }
  if (refs.bubble) { const msg = cleanBubbleText(endpoint); if (refs.bubble.textContent !== msg) refs.bubble.textContent = msg; }
  if (refs.cState) {
    let cp = refs.cState.querySelector(".cache-pill");
    if (endpoint.cache_note) { const cCls = "cache-pill " + (endpoint.cache_state || ""); if (!cp) { cp = document.createElement("div"); refs.cState.insertBefore(cp, refs.bubble ? refs.bubble.nextSibling : null); } if (cp.className !== cCls) cp.className = cCls; if (cp.textContent !== endpoint.cache_note) cp.textContent = endpoint.cache_note; } else if (cp) cp.remove();
    const stage = endpoint.stage || (isRunning ? "ready" : ""), needCombo = inStartup || isRunning || Boolean(endpoint.stage);
    let track = refs.cState.querySelector(".combo-meter");
    if (needCombo) { if (track) patchStageTrack(track, statusText, stage); else { track = buildStageTrack(statusText, stage); refs.cState.insertBefore(track, refs.cmd || null); } } else if (track) track.remove();
    let authRow = refs.cState.querySelector(".drive-auth-card");
    if (endpoint.drive_auth_url) {
      if (!authRow || authRow.dataset.url !== endpoint.drive_auth_url) { if (authRow) authRow.remove(); const dRow = urlRow("需要 Google 授权（完成后点右上继续）", endpoint.drive_auth_url); dRow.classList.add("drive-auth-card"); dRow.dataset.url = endpoint.drive_auth_url; refs.cState.insertBefore(dRow, refs.cmd || null); }
    } else if (authRow) authRow.remove();
  }
  if (refs.cmd && refs.cmd.dataset.cmd !== (cfg.start_cmd || "")) {
    const rawCmd = cfg.start_cmd || ""; refs.cmd.dataset.cmd = rawCmd; refs.cmd.title = "点击复制完整启动命令: " + rawCmd; if (refs.cmdTxt) refs.cmdTxt.textContent = "$ " + rawCmd;
  }
  if (refs.cNote && refs.nBody && !refs.cNote.dataset.editing && !refs.cNote.querySelector("input") && refs.nBody.dataset.note !== (cfg.note || "")) {
    const noteVal = cfg.note || ""; refs.nBody.dataset.note = noteVal; refs.nBody.className = noteVal ? "note-body" : "note-none"; refs.nBody.textContent = noteVal || "未填写作战便签（点击填写）";
  }
  if (refs.cPortal) {
    const portalKey = [isRunning ? "1" : "0", endpoint.expose_mode || "local", endpoint.public_url || "", localUrl, pageHost].join("|");
    if (refs.cPortal.dataset.portalKey !== portalKey) { refs.cPortal.dataset.portalKey = portalKey; renderCardPortal(refs.cPortal, endpoint, localUrl, pageHost, isRunning); }
  }
  if (refs.cActs) {
    const actsKey = [statusText, isRunning ? "1" : "0", inStartup ? "1" : "0", cfg.gpu || "L4"].join("|");
    if (refs.cActs.dataset.actsKey !== actsKey) { refs.cActs.dataset.actsKey = actsKey; renderCardTactics(refs.cActs, name, cfg, statusText, isRunning, inStartup); }
  }
}
function syncGaugeActive() {
  byId("g-all").classList.toggle("is-active", filterMode === "all"); byId("g-starting").classList.toggle("is-active", filterMode === "starting");
  byId("g-rate").classList.toggle("is-active", filterMode === "running" || filterMode === "active"); byId("g-cu").classList.toggle("is-active", !byId("raw-panel").hidden);
  const seg = byId("seg-tabs"); if (seg) seg.querySelectorAll(".seg-tab").forEach(function (b) { b.classList.toggle("is-active", b.dataset.filter === filterMode || (filterMode === "active" && b.dataset.filter === "running")); });
}
function renderList(res) {
  const root = byId("apps"), eps = res.endpoints || {}, act = res.active_sessions || [], apps = res.apps || {};
  const allNames = sortAppNames(Object.keys(apps), eps, act), q = searchQuery.trim().toLowerCase();
  let cRun = 0, cStart = 0, cErr = 0;
  allNames.forEach(function (name) {
    const st = (eps[name] || {}).status || "idle", running = act.indexOf(name) >= 0 || st === "running";
    if (running) cRun++; if (st === "starting" || st === "waiting_drive_auth") cStart++; if (st === "error") cErr++;
  });
  const labels = {all: "全部 (" + allNames.length + ")", running: "运行中 (" + cRun + ")", starting: "启动中 (" + cStart + ")", error: "异常 (" + cErr + ")"};
  const seg = byId("seg-tabs"); if (seg) seg.querySelectorAll(".seg-tab").forEach(function (b) { const t = labels[b.dataset.filter]; if (t && b.textContent !== t) b.textContent = t; });
  const names = allNames.filter(function (name) {
    const st = (eps[name] || {}).status || "idle", running = act.indexOf(name) >= 0 || st === "running";
    if (filterMode === "running" && !running) return false;
    if (filterMode === "starting" && st !== "starting" && st !== "waiting_drive_auth") return false;
    if (filterMode === "error" && st !== "error") return false;
    if (filterMode === "active" && !running && st !== "starting" && st !== "waiting_drive_auth") return false;
    if (q) { const hay = (name + " " + String((apps[name] || {}).note || "") + " " + String((apps[name] || {}).gpu || "")).toLowerCase(); if (hay.indexOf(q) < 0) return false; }
    return true;
  });
  syncGaugeActive();
  let emptyEl = root.querySelector(":scope > .empty-callout");
  if (!names.length) {
    const emptyMsg = allNames.length ? "当前筛选或搜索条件下无匹配实例。" : "小队空缺！点击右上角「+ 添加项目」导入 Notebook 或 JSON 召唤算力实例。";
    if (!emptyEl) { emptyEl = document.createElement("div"); emptyEl.className = "empty-callout"; root.appendChild(emptyEl); }
    if (emptyEl.textContent !== emptyMsg) emptyEl.textContent = emptyMsg;
    root.querySelectorAll(":scope > .raid-card").forEach(function (c) { c.remove(); }); return;
  }
  if (emptyEl) emptyEl.remove();
  const existingCards = new Map();
  root.querySelectorAll(":scope > .raid-card").forEach(function (el) { if (el.dataset.app) existingCards.set(el.dataset.app, el); });
  names.forEach(function (name, idx) {
    let cardEl = existingCards.get(name);
    if (cardEl) { existingCards.delete(name); updateCard(cardEl, name, apps[name], act, eps[name] || {}); }
    else { cardEl = card(name, apps[name], act, eps[name] || {}, idx); }
    const currentAtIdx = root.children[idx]; if (currentAtIdx !== cardEl) root.insertBefore(cardEl, currentAtIdx || null);
  });
  existingCards.forEach(function (el) { el.remove(); });
}
function renderSummary(res) {
  const sum = res.summary || {}, starting = Number(sum.starting_count || 0), running = Number(sum.running_count || 0), active = Number(sum.active_count || (res.active_sessions || []).length || 0);
  const dot = byId("stat-dot"), overallEl = byId("stat-overall"), overallSub = byId("stat-overall-sub");
  const dotCls = "star-dot " + (starting > 0 ? "starting" : (running > 0 ? "running" : "")); if (dot.className !== dotCls) dot.className = dotCls;
  const oText = starting > 0 ? "CHARGING!" : (running > 0 ? "ALL-OUT RAID" : "HIDEOUT IDLE");
  const oSub = starting > 0 ? (starting + " 引导 · " + running + " 在线") : (running > 0 ? (running + " 台 GPU 火力全开") : "0 CU 零消耗待命");
  if (overallEl.textContent !== oText) overallEl.textContent = oText; if (overallSub.textContent !== oSub) overallSub.textContent = oSub;
  const sTag = byId("stat-sessions-tag"), rTag = byId("stat-running-tag"), sStarting = byId("stat-starting");
  if (sTag.textContent !== active + " 会话") sTag.textContent = active + " 会话"; if (rTag.textContent !== running + " 运行中") rTag.textContent = running + " 运行中"; if (sStarting.textContent !== starting + " TASK") sStarting.textContent = starting + " TASK";
  const startingNames = Object.keys(res.endpoints || {}).filter(function (k) { const st = res.endpoints[k].status; return st === "starting" || st === "waiting_drive_auth"; });
  const sSubEl = byId("stat-starting-sub"), sSubText = startingNames.length ? ("筛选: " + startingNames.join(", ")) : "当前无冷启动任务";
  if (sSubEl.textContent !== sSubText) sSubEl.textContent = sSubText;
  const cu = sum.remaining_cu, rate = sum.hourly_cu, spBar = byId("sp-bar"), cuEl = byId("stat-cu"), rateEl = byId("stat-rate");
  if (cu !== null && cu !== undefined) rollNumber(cuEl, Number(cu), 2, " CU"); else if (cuEl.textContent !== "-- CU") cuEl.textContent = "-- CU";
  const spTransform = "scaleX(" + (((cu !== null && cu !== undefined) ? Math.max(4, Math.min(100, Number(cu))) : 100) / 100) + ")", spCls = "sp-fill" + ((cu !== null && cu !== undefined && cu <= 2.0) ? " low" : "");
  if (spBar.style.transform !== spTransform) spBar.style.transform = spTransform; if (spBar.className !== spCls) spBar.className = spCls;
  const cuSubEl = byId("stat-cu-sub"), cuSubText = (cu !== null && cu !== undefined && cu <= 0.5) ? "SP 见底 (<= 0.50 CU)，已锁定启动" : "展开 colab usage 账单";
  if (cuSubEl.textContent !== cuSubText) cuSubEl.textContent = cuSubText;
  if (rate !== null && rate !== undefined) rollNumber(rateEl, Number(rate), 2, " /HR"); else if (rateEl.textContent !== "0.00 /HR") rateEl.textContent = "0.00 /HR";
  const rateSubEl = byId("stat-rate-sub"), rateSubText = (rate && cu && rate > 0) ? ("预计可战 " + (Number(cu) / Number(rate)).toFixed(1) + "h") : "当前 0 燃耗";
  if (rateSubEl.textContent !== rateSubText) rateSubEl.textContent = rateSubText;
}
async function refresh() {
  const res = await api("api/status"); lastStatusRes = res;
  const uEl = byId("usage"), sEl = byId("sessions"), uText = res.usage || "（启动忙或暂无输出）", sText = res.sessions || "（无活跃会话）";
  if (uEl.textContent !== uText) uEl.textContent = uText; if (sEl.textContent !== sText) sEl.textContent = sText;
  byId("sync-time").textContent = "SYNC " + new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
  renderSummary(res); renderList(res);
  const anySaving = Object.keys(res.endpoints || {}).some(function (k) { return (res.endpoints[k] || {}).cache_state === "saving"; });
  clearTimeout(pollTimer); pollTimer = setTimeout(function () { refresh().catch(console.error); }, Number((res.summary || {}).starting_count || 0) > 0 ? 4000 : (anySaving ? 12000 : 60000));
}
function showEditErr(msg) { const fb = byId("ed-feedback"); fb.hidden = !msg; fb.className = "comic-toast"; fb.textContent = msg || ""; }
function fillEditForm(c) {
  c = c || {}; byId("ed-gpu").value = c.gpu || "L4"; byId("ed-expose").value = c.expose_mode || "local"; byId("ed-work").value = c.work_dir || "/content/app";
  byId("ed-rport").value = c.remote_port || 7860; byId("ed-lport").value = c.local_port || c.remote_port || 7860; byId("ed-cap").value = c.max_cu_cap !== undefined ? c.max_cu_cap : 5; byId("ed-idle").value = c.idle_timeout_min || 20;
  byId("ed-idle-auto").checked = c.idle_auto_stop !== false; byId("ed-ready").value = c.ready_timeout_sec || 300; byId("ed-dwait").value = c.drive_auth_wait_sec !== undefined ? c.drive_auth_wait_sec : 180; byId("ed-drive").checked = c.mount_drive !== false; byId("ed-mcache").checked = c.cache_models_to_drive !== false;
  byId("ed-note").value = c.note || ""; byId("ed-cpaths").value = (c.cache_paths || []).join("\n"); byId("ed-models").value = (c.aria2_models || []).join("\n");
  byId("ed-always").value = c.always_cmd || "true"; byId("ed-build").value = c.init_build_cmd || ""; byId("ed-start").value = c.start_cmd || "";
}
function collectEditForm() {
  const rp = Number(byId("ed-rport").value || 7860), dw = byId("ed-dwait").value;
  return {gpu: byId("ed-gpu").value, expose_mode: byId("ed-expose").value, work_dir: byId("ed-work").value.trim(), remote_port: rp, local_port: Number(byId("ed-lport").value || rp), max_cu_cap: Number(byId("ed-cap").value), idle_auto_stop: byId("ed-idle-auto").checked, idle_timeout_min: Number(byId("ed-idle").value), ready_timeout_sec: Number(byId("ed-ready").value), drive_auth_wait_sec: dw === "" ? 180 : Number(dw), mount_drive: byId("ed-drive").checked, cache_models_to_drive: byId("ed-mcache").checked, note: byId("ed-note").value.trim(), cache_paths: splitLines(byId("ed-cpaths").value), aria2_models: splitLines(byId("ed-models").value), always_cmd: byId("ed-always").value.trim() || "true", init_build_cmd: byId("ed-build").value.trim(), start_cmd: byId("ed-start").value.trim()};
}
function setEditMode(jsonMode) {
  if (jsonMode && !editJsonMode) byId("ed-json").value = JSON.stringify(collectEditForm(), null, 2);
  else if (!jsonMode && editJsonMode) { try { fillEditForm(JSON.parse(byId("ed-json").value)); } catch (e) { showEditErr("JSON 语法错误: " + e.message); return; } }
  editJsonMode = jsonMode; showEditErr(""); byId("ed-form-view").hidden = jsonMode; byId("ed-json-view").hidden = !jsonMode; byId("ed-mode-btn").textContent = jsonMode ? "切换表单模式" : "JSON 源码模式";
}
function openEditModal(name, cfg, busy) {
  editTarget = name; editJsonMode = false; byId("ed-title").textContent = "编辑项目契约 · " + name; byId("ed-name").value = name; byId("ed-name").disabled = Boolean(busy); byId("ed-warn").hidden = !busy;
  fillEditForm(cfg); byId("ed-json").value = JSON.stringify(cfg || {}, null, 2); byId("ed-form-view").hidden = false; byId("ed-json-view").hidden = true; byId("ed-mode-btn").textContent = "JSON 源码模式"; showEditErr(""); byId("edit-modal").hidden = false;
}
function closeEditModal() { byId("edit-modal").hidden = true; editTarget = ""; }
function openSummonModal() { byId("feedback").hidden = true; byId("summon-modal").hidden = false; byId("name").focus(); }
function closeSummonModal() { byId("summon-modal").hidden = true; }
function updateLogFollowBadge() { const el = byId("log-follow"); if (el) el.textContent = logAutoFollow ? "自动滚底中" : "已暂停滚底"; }
async function pollLog() {
  if (!logTarget) return;
  try {
    const res = await api("api/logs/" + encodeURIComponent(logTarget)), pre = byId("log-view"), txt = res.logs || "（暂无日志，点击启动后在此实时显示）";
    if (pre.textContent !== txt) { pre.textContent = txt; if (logAutoFollow) pre.scrollTop = pre.scrollHeight; }
    byId("log-title").textContent = "启动日志 · " + res.app_name + " [" + (STATUS_LABELS[res.status] || res.status || "idle") + "]";
  } catch (_) {}
  clearTimeout(logTimer); if (logTarget) logTimer = setTimeout(pollLog, 3000);
}
function openLogModal(name) { closeLogModal(); logTarget = name; logAutoFollow = true; updateLogFollowBadge(); byId("log-view").textContent = "（加载中…）"; byId("log-modal").hidden = false; pollLog(); }
function closeLogModal() { logTarget = ""; clearTimeout(logTimer); byId("log-modal").hidden = true; }
byId("log-view").addEventListener("scroll", function () { const p = byId("log-view"); logAutoFollow = p.scrollTop + p.clientHeight >= p.scrollHeight - 36; updateLogFollowBadge(); });
byId("log-copy").onclick = function () { copyText(byId("log-view").textContent || "", byId("log-copy"), "✓ 已复制"); };
byId("log-refresh").onclick = function () { pollLog(); };
byId("log-close").onclick = closeLogModal; byId("log-modal").addEventListener("click", function (ev) { if (ev.target === byId("log-modal")) closeLogModal(); });
byId("sm-close").onclick = byId("sm-cancel").onclick = closeSummonModal; byId("summon-modal").addEventListener("click", function (ev) { if (ev.target === byId("summon-modal")) closeSummonModal(); });
byId("ed-close").onclick = byId("ed-cancel").onclick = closeEditModal; byId("ed-mode-btn").onclick = function () { setEditMode(!editJsonMode); }; byId("edit-modal").addEventListener("click", function (ev) { if (ev.target === byId("edit-modal")) closeEditModal(); });
window.addEventListener("keydown", function (ev) { if (ev.key !== "Escape") return; closeAllMenus(null); if (!byId("edit-modal").hidden) closeEditModal(); if (!byId("log-modal").hidden) closeLogModal(); if (!byId("summon-modal").hidden) closeSummonModal(); });
byId("ed-save").onclick = async function (ev) {
  if (!editTarget) return; showEditErr(""); const btnEl = byId("ed-save"); btnEl.disabled = true;
  try {
    const cfgObj = editJsonMode ? JSON.parse(byId("ed-json").value) : collectEditForm();
    const res = await api("api/config/" + encodeURIComponent(editTarget), {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({config: cfgObj, new_name: byId("ed-name").value.trim()})});
    closeEditModal(); triggerCutIn("CONTRACT FORGED !!", res.app_name, "summon", ev); showFeedback(res.deferred ? ("契约 [" + res.app_name + "] 已更新（当前实例运行中，下次启动生效）") : ("契约 [" + res.app_name + "] 配置已保存生效！"), "ok"); await refresh();
  } catch (err) { showEditErr("保存失败: " + String(err.message || err)); } finally { btnEl.disabled = false; }
};
function toggleRawPanel() { const p = byId("raw-panel"); p.hidden = !p.hidden; syncGaugeActive(); }
function setFilter(mode) { filterMode = (filterMode === mode && mode !== "all") ? "all" : mode; if (lastStatusRes) renderList(lastStatusRes); }
byId("g-all").onclick = function () { setFilter("all"); }; byId("g-starting").onclick = function () { setFilter("starting"); }; byId("g-rate").onclick = function () { setFilter("running"); };
byId("g-cu").onclick = byId("toggle-raw").onclick = byId("close-raw").onclick = toggleRawPanel; byId("close-inspector").onclick = function () { byId("inspector").hidden = true; };
byId("seg-tabs").addEventListener("click", function (ev) { const b = ev.target && ev.target.closest ? ev.target.closest(".seg-tab") : null; if (b && b.dataset.filter) { filterMode = b.dataset.filter; if (lastStatusRes) renderList(lastStatusRes); } });
byId("app-search").addEventListener("input", function (ev) { searchQuery = ev.target.value || ""; if (lastStatusRes) renderList(lastStatusRes); });
byId("toggle-summon").onclick = openSummonModal;
byId("refresh").onclick = function (ev) { triggerCutIn("RECON SCAN !!", "SYNC STATUS", "summon", ev); refresh().catch(console.error); };
byId("imp").onclick = async function (ev) {
  const nameInput = byId("name"), srcInput = byId("src"), payload = {app_name: nameInput.value.trim(), source: srcInput.value.trim(), gpu: byId("gpu").value, use_ai: byId("ai").checked, expose_mode: byId("expose").value, note: byId("note").value.trim()};
  if (!payload.app_name || !payload.source) { showFeedback("请先填写「项目代号」与「来源卷轴」内容！", "error"); (!payload.app_name ? nameInput : srcInput).focus(); return; }
  try { const res = await api("api/import", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)}); nameInput.value = ""; srcInput.value = ""; byId("note").value = ""; closeSummonModal(); triggerCutIn("NEW CONTRACT !!", payload.app_name, "summon", ev); showFeedback("契约缔结成功: [" + payload.app_name + "] 已加入编队！", "ok"); showPreview("新缔结契约配置 · " + payload.app_name, res.config); await refresh(); } catch (err) { showFeedback("召唤失败: " + String(err.message || err), "error"); }
};
refresh().catch(console.error);
"""

PAGE = BODY_HTML.replace("__STYLE__", STYLE).replace("__SCRIPT__", FX_SCRIPT + SCRIPT)
