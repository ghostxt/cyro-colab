# -*- coding: utf-8 -*-
"""模块 7a：Web 控制台样式与静态 HTML 骨架（供 `web_page.py` 组装为完整 `PAGE`）。"""
from __future__ import annotations

STYLE = """
:root{--red:#d90429;--red-dark:#9b021d;--theme:#d90429;--theme-split:#b30221;--theme-dark:#9b021d;--ink:#0b090a;--paper:#fbf8f1;--paper-dim:#ece4d3;--accent:#ffbe0b;--yellow:var(--accent);--cyan:#00f5d4;--cyan-ink:#003b36;--memo-bg:#fff6cc;--sans:"Noto Sans SC",-apple-system,BlinkMacSystemFont,sans-serif;--comic:"Bangers","Noto Sans SC",sans-serif;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;--ease-snap:cubic-bezier(0.16,1,0.3,1)}
body[data-deck="kaggle"]{--theme:#005bbb;--theme-split:#003f88;--theme-dark:#004a99;--accent:#20beff;--yellow:var(--accent);--cyan:#7bf1a8;--cyan-ink:#052e16;--memo-bg:#e8f7ff}
*{box-sizing:border-box;margin:0;padding:0}[hidden]{display:none!important}::selection{background:var(--yellow);color:var(--ink)}::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-track{background:var(--ink)}::-webkit-scrollbar-thumb{background:var(--yellow);border:2px solid var(--ink)}
@keyframes halftone-drift{from{background-position:0 0,0 0}to{background-position:32px 32px,0 0}}
@keyframes star-pulse{0%,100%{transform:rotate(45deg) scale(1)}50%{transform:rotate(225deg) scale(1.22)}}
@keyframes seg-scan{0%,100%{filter:brightness(1);transform:skewX(-16deg) scaleY(1)}50%{filter:brightness(1.35);transform:skewX(-16deg) scaleY(1.28)}}
@keyframes card-deal{from{opacity:0;transform:translateX(16px)}to{opacity:1;transform:translateX(0)}}
@keyframes card-flick-out{0%{z-index:2;transform:skewX(-10deg) translate3d(0,0,0) rotate(0deg) scale(1)}46%{z-index:2;transform:skewX(-10deg) translate3d(-26px,12px,0) rotate(-6deg) scale(0.94)}47%{z-index:1}100%{z-index:1;transform:skewX(-10deg) translate3d(14px,-8px,0) rotate(2.8deg) scale(0.95);filter:brightness(0.84)}}
@keyframes card-draw-in{0%{z-index:1;transform:skewX(-10deg) translate3d(14px,-8px,0) rotate(2.8deg) scale(0.95);filter:brightness(0.84)}46%{z-index:1;transform:skewX(-10deg) translate3d(24px,-15px,0) rotate(5deg) scale(1.03);filter:brightness(1)}47%{z-index:3}100%{z-index:2;transform:skewX(-10deg) translate3d(0,0,0) rotate(0deg) scale(1);filter:brightness(1)}}
@keyframes screen-jolt{0%{transform:translate(0,0)}25%{transform:translate(-5px,4px)}50%{transform:translate(5px,-3px)}75%{transform:translate(-3px,-2px)}100%{transform:translate(0,0)}}
body{background-color:var(--theme);background-image:radial-gradient(rgba(11,9,10,0.26) 2px,transparent 2.4px),linear-gradient(125deg,var(--theme) 0%,var(--theme) 58%,var(--theme-split) 58%,var(--theme-split) 100%);background-size:16px 16px,100% 100%;animation:halftone-drift 18s linear infinite;color:var(--ink);font-family:var(--sans);font-size:14px;line-height:1.45;caret-color:var(--theme);overflow-x:hidden;transition:background-color 260ms ease-out}
body.jolt .raid-shell{animation:screen-jolt 240ms var(--ease-snap)}
a{color:var(--theme-dark);font-weight:700;text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:3px;word-break:break-all}a:hover{background:var(--yellow);color:var(--ink)}
button,input,select,textarea{font:inherit;color:inherit}button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible,a:focus-visible{outline:3px solid var(--cyan);outline-offset:2px}
#fx-canvas{position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:90}
#cutin-stage{position:fixed;inset:0;pointer-events:none;z-index:95;display:flex;align-items:center;justify-content:center;overflow:hidden;opacity:0;transition:opacity 140ms ease-out}#cutin-stage.active{opacity:1}
.cutin-band{width:120vw;margin-left:-10vw;background:var(--ink);border-top:6px solid var(--yellow);border-bottom:6px solid var(--paper);padding:22px 14vw;transform:rotate(-5deg) scaleY(0);transition:transform 260ms var(--ease-snap);box-shadow:0 18px 0 rgba(11,9,10,0.65);display:flex;align-items:center;justify-content:space-between;gap:20px}
#cutin-stage.active .cutin-band{transform:rotate(-5deg) scaleY(1)}#cutin-stage.abort .cutin-band{background:var(--red);border-top-color:var(--ink);border-bottom-color:var(--yellow)}#cutin-stage.summon .cutin-band{background:var(--yellow);color:var(--ink);border-top-color:var(--ink);border-bottom-color:var(--theme)}
.cutin-main{font-family:var(--comic);font-size:52px;letter-spacing:0.04em;color:var(--paper);text-shadow:4px 4px 0 var(--theme)}#cutin-stage.abort .cutin-main{text-shadow:4px 4px 0 var(--ink)}#cutin-stage.summon .cutin-main{color:var(--ink);text-shadow:4px 4px 0 var(--paper)}
.cutin-target{font-family:var(--mono);font-size:18px;font-weight:900;background:var(--yellow);color:var(--ink);padding:6px 14px;border:3px solid var(--ink);transform:skewX(-10deg)}
.raid-shell,.raid-shell *{min-width:0}
.raid-shell{max-width:1480px;width:100%;margin:0 auto;padding:16px 20px 52px;display:flex;flex-direction:column;gap:16px;position:relative;z-index:2}
.hud-banner{background:var(--ink);color:var(--paper);border:4px solid var(--ink);box-shadow:7px 7px 0 var(--yellow);padding:12px 16px 14px;max-width:100%}
.hud-top{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-bottom:10px;border-bottom:3px solid var(--theme)}
.title-cluster{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.deck-h1{font-size:inherit;font-weight:inherit;margin:0;display:inline-flex}
.deck-switch{position:relative;display:inline-grid;padding:9px 18px 4px 2px;background:transparent;border:0;cursor:pointer;text-align:left}
.deck-card{grid-area:1/1;display:inline-flex;align-items:center;gap:9px;padding:5px 13px;border:3px solid var(--paper);color:var(--paper);white-space:nowrap;transition:transform 220ms var(--ease-snap),filter 180ms ease-out,box-shadow 220ms var(--ease-snap)}
.deck-card.card-colab{background:#d90429}.deck-card.card-kaggle{background:#005bbb}
.deck-card.is-front{z-index:2;transform:skewX(-10deg) translate3d(0,0,0) rotate(0deg) scale(1);box-shadow:4px 4px 0 var(--yellow)}
.deck-card.is-back{z-index:1;transform:skewX(-10deg) translate3d(14px,-8px,0) rotate(2.8deg) scale(0.95);box-shadow:3px 3px 0 #000;filter:brightness(0.84)}
.deck-switch:hover .deck-card.is-back{transform:skewX(-10deg) translate3d(20px,-11px,0) rotate(4.4deg) scale(0.96);filter:brightness(0.98)}
.deck-card.shuffling-out{animation:card-flick-out 360ms var(--ease-snap) forwards}
.deck-card.shuffling-in{animation:card-draw-in 360ms var(--ease-snap) forwards}
.ransom-title{font-family:var(--comic);font-size:29px;letter-spacing:0.03em;line-height:1;color:var(--paper);white-space:nowrap}
.card-pip{font-family:var(--mono);font-size:11px;font-weight:900;background:var(--ink);color:var(--yellow);padding:2px 6px;border:2px solid var(--paper)}
.card-kaggle .card-pip{color:#20beff}
.deck-hint{font-family:var(--mono);font-size:11px;font-weight:700;color:#d6cec2}
.port-stamp{font-family:var(--mono);font-size:12px;font-weight:900;background:var(--yellow);color:var(--ink);padding:3px 8px;border:2px solid var(--paper);transform:skewX(-8deg)}
.hud-tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap;max-width:100%}
.tool-group{display:flex;align-items:center;gap:6px;flex-wrap:wrap;background:#171214;border:2px solid #352b2e;padding:4px 7px;max-width:100%}.tool-group.acct-group{border-color:var(--cyan-ink)}
.sync-pill{font-family:var(--mono);font-size:11px;color:var(--yellow);font-weight:700;white-space:nowrap}
.hud-notice{margin-top:9px;display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:#1a1416;border-left:4px solid var(--yellow);padding:5px 10px;font-size:12px;font-weight:700;color:#ece4d3}
.hud-notice-tag{font-family:var(--mono);font-size:11px;font-weight:900;background:var(--yellow);color:var(--ink);padding:1px 6px}
.hud-gauges{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:10px}
.gauge-box{background:var(--paper);color:var(--ink);border:3px solid var(--ink);padding:10px 13px;transform:skewX(-6deg);box-shadow:4px 4px 0 var(--theme);display:flex;flex-direction:column;gap:4px;text-align:left;cursor:pointer;transition:transform 160ms var(--ease-snap),box-shadow 160ms var(--ease-snap),border-color 140ms ease-out}
.gauge-box:hover{transform:skewX(-6deg) translate(-3px,-3px);box-shadow:7px 7px 0 var(--cyan)}.gauge-box:active{transform:skewX(-6deg) translate(1px,1px);box-shadow:2px 2px 0 var(--cyan)}.gauge-box.is-active{border-color:var(--cyan);box-shadow:5px 5px 0 var(--cyan)}
.gauge-box>*{transform:skewX(6deg);width:100%}.gauge-box.sp-card{background:var(--yellow);box-shadow:4px 4px 0 var(--paper)}.gauge-box.sp-card:hover,.gauge-box.sp-card.is-active{box-shadow:6px 6px 0 var(--cyan)}
.g-head{display:flex;justify-content:space-between;align-items:center;gap:6px;font-size:12px;font-weight:900;border-bottom:2px solid var(--ink);padding-bottom:3px}
.g-tag{font-family:var(--mono);font-size:11px;background:var(--ink);color:var(--yellow);padding:1px 5px;white-space:nowrap}
.g-val{font-family:var(--comic);font-size:28px;line-height:1.05;letter-spacing:0.02em;font-variant-numeric:tabular-nums;display:flex;align-items:center;gap:7px;color:var(--ink)}
.g-sub{font-size:11px;font-weight:700;color:#2b2325;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sp-track{height:10px;background:var(--ink);border:2px solid var(--ink);padding:2px;margin-top:1px;overflow:hidden}
.sp-fill{height:100%;background:repeating-linear-gradient(-45deg,var(--cyan) 0 8px,#00bfa5 8px 16px);width:100%;transform-origin:left center;transition:transform 420ms var(--ease-snap)}.sp-fill.low{background:var(--red)}
.star-dot{width:12px;height:12px;background:var(--ink);display:inline-block;transform:rotate(45deg);border:2px solid var(--ink);flex-shrink:0}.star-dot.running{background:var(--cyan);animation:star-pulse 2.4s var(--ease-snap) infinite}.star-dot.starting{background:var(--yellow);animation:star-pulse 1.1s var(--ease-snap) infinite}.star-dot.error{background:var(--red)}
.comic-panel{background:var(--paper);border:4px solid var(--ink);box-shadow:8px 8px 0 var(--ink);position:relative;max-width:100%}
.panel-cut{background:var(--yellow);color:var(--ink);border-bottom:4px solid var(--ink);padding:11px 16px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.panel-cut h2{font-size:20px;font-weight:900;letter-spacing:-0.01em;transform:skewX(-6deg)}
.deck-head-left{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.deck-tools{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.seg-tabs{display:inline-flex;border:3px solid var(--ink);background:var(--paper);box-shadow:3px 3px 0 var(--ink);max-width:100%}
.seg-tab{border:0;border-right:2px solid var(--ink);background:transparent;color:var(--ink);padding:5px 11px;font-size:12px;font-weight:900;cursor:pointer;white-space:nowrap;transition:background-color 140ms ease-out,color 140ms ease-out}
.seg-tab:last-child{border-right:0}.seg-tab:hover:not(.is-active){background:var(--paper-dim)}.seg-tab.is-active{background:var(--ink);color:var(--yellow)}
.search-inp{background:var(--paper);color:var(--ink);border:3px solid var(--ink);box-shadow:3px 3px 0 var(--ink);padding:6px 10px;font-size:12px;font-weight:700;width:210px;transition:box-shadow 140ms var(--ease-snap)}
.search-inp:focus{box-shadow:4px 4px 0 var(--cyan)}
.field{display:flex;flex-direction:column;gap:6px}.field label{font-size:13px;font-weight:900;color:var(--yellow);letter-spacing:0.02em}.field-row{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.ai-toggle{display:flex;align-items:center;gap:10px;background:#1c1618;border:2px solid var(--paper);padding:8px 10px;font-size:12px;font-weight:700;color:var(--paper);cursor:pointer;user-select:none;transition:border-color 140ms ease-out}.ai-toggle:hover{border-color:var(--yellow)}.ai-toggle input{width:16px;height:16px;accent-color:var(--yellow);cursor:pointer}
input[type="text"],input[type="password"],input[type="number"],input[type="url"],select,textarea{background:var(--paper);color:var(--ink);border:3px solid var(--ink);box-shadow:3px 3px 0 var(--theme);padding:9px 11px;font-size:13px;font-weight:700;width:100%;transition:transform 140ms var(--ease-snap),box-shadow 140ms var(--ease-snap)}
input:-webkit-autofill{-webkit-text-fill-color:var(--ink);box-shadow:0 0 0 1000px var(--paper) inset}
textarea{resize:vertical;min-height:76px;font-family:var(--mono);font-size:12px;line-height:1.45}input::placeholder,textarea::placeholder{color:#5c5248;font-weight:500}
input[type="text"]:focus,input[type="password"]:focus,input[type="number"]:focus,input[type="url"]:focus,select:focus,textarea:focus{transform:translate(-2px,-2px);box-shadow:5px 5px 0 var(--cyan)}
.cmd-btn{position:relative;overflow:hidden;display:inline-flex;align-items:center;justify-content:center;gap:5px;padding:6px 11px;border:3px solid var(--ink);background:var(--paper);color:var(--ink);font-size:12px;font-weight:900;cursor:pointer;transform:skewX(-8deg);box-shadow:3px 3px 0 var(--ink);transition:transform 140ms var(--ease-snap),background-color 140ms ease-out,box-shadow 140ms var(--ease-snap);white-space:nowrap}
.cmd-btn::after{content:"";position:absolute;inset:0;background:linear-gradient(110deg,transparent 20%,rgba(255,255,255,0.6) 50%,transparent 80%);transform:translateX(-120%);transition:transform 320ms var(--ease-snap);pointer-events:none}
.cmd-btn:hover:not(:disabled){background:var(--yellow);transform:skewX(-8deg) translate(-2px,-2px);box-shadow:5px 5px 0 var(--ink)}.cmd-btn:hover:not(:disabled)::after{transform:translateX(120%)}
.cmd-btn:active:not(:disabled){transform:skewX(-8deg) translate(1px,1px);box-shadow:1px 1px 0 var(--ink)}.cmd-btn:disabled{opacity:0.45;cursor:not-allowed}
.btn-summon{background:var(--yellow);color:var(--ink);font-size:15px;padding:10px 16px;border-color:var(--paper);box-shadow:5px 5px 0 var(--theme)}.btn-summon:hover:not(:disabled){background:var(--cyan);color:var(--ink)}
.btn-summon-open{background:var(--ink);color:var(--yellow);border-color:var(--ink);box-shadow:3px 3px 0 var(--theme)}.btn-summon-open:hover:not(:disabled){background:var(--theme);color:var(--paper)}
.btn-go{background:var(--cyan);color:var(--cyan-ink)}.btn-stop{background:var(--yellow);color:var(--ink)}.btn-abort{background:var(--red);color:var(--paper)}.btn-abort:hover:not(:disabled){background:#ff1e42;color:var(--yellow)}.btn-ghost{background:var(--paper-dim);color:var(--ink)}.btn-log-alert{background:var(--yellow);color:var(--ink);border-color:var(--red)}
.comic-toast{padding:10px 12px;border:3px solid var(--paper);font-size:12px;font-weight:900;background:var(--red);color:var(--paper);word-break:break-word}.comic-toast.ok{background:var(--cyan);color:var(--ink);border-color:var(--ink)}
.toast-dock{position:fixed;right:20px;bottom:20px;z-index:99;max-width:min(420px,calc(100vw - 32px));display:flex;flex-direction:column;gap:8px;pointer-events:none}.toast-dock .comic-toast{pointer-events:auto;box-shadow:6px 6px 0 var(--ink);cursor:pointer}
.deck-list{padding:16px;display:flex;flex-direction:column;gap:14px;background-image:radial-gradient(rgba(11,9,10,0.08) 1.5px,transparent 2px);background-size:12px 12px}
.raid-card{background:#fffdf9;border:4px solid var(--ink);box-shadow:6px 6px 0 var(--ink);display:flex;flex-direction:column;gap:11px;padding:13px 16px}.raid-card.card-enter{animation:card-deal 260ms var(--ease-snap) backwards}
.raid-card.is-running{background:#f2fffb;box-shadow:6px 6px 0 var(--cyan-ink)}.raid-card.is-starting{background:#fffbeb;box-shadow:6px 6px 0 var(--yellow)}.raid-card.is-error{background:#fff5f6;box-shadow:6px 6px 0 var(--red)}
.card-head{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-bottom:10px;border-bottom:2px solid var(--ink)}
.fighter-col{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.fighter-name{font-family:var(--mono);font-size:15px;font-weight:900;background:var(--ink);color:var(--paper);padding:3px 10px;transform:skewX(-6deg);overflow-wrap:anywhere}
.meta-inline{font-family:var(--mono);font-size:12px;font-weight:700;color:#3d3336}
.side-block.idle-col{background:var(--paper);border-left-color:var(--cyan-ink);gap:6px}.side-block.idle-col.is-off{background:#fff5f6;border-left-color:var(--red)}
.idle-row{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.idle-sw-wrap{display:inline-flex;align-items:center;gap:8px;cursor:pointer;user-select:none}
.idle-switch{position:relative;width:44px;height:22px;border:2px solid var(--ink);background:#2b2224;transform:skewX(-10deg);box-shadow:2px 2px 0 var(--ink);cursor:pointer;padding:0;flex-shrink:0;transition:background-color 160ms var(--ease-snap),border-color 140ms ease-out}
.idle-switch.is-on{background:var(--cyan)}.idle-switch.is-off{border-color:var(--red)}
.idle-switch .sw-knob{position:absolute;top:2px;left:2px;width:14px;height:14px;background:var(--paper);border:2px solid var(--ink);transition:transform 180ms var(--ease-snap),background-color 140ms ease-out}
.idle-switch.is-on .sw-knob{transform:translateX(20px);background:var(--ink);border-color:var(--ink)}
.idle-switch:hover:not(:disabled){box-shadow:3px 3px 0 var(--yellow)}.idle-switch:disabled{opacity:0.45;cursor:not-allowed}
.idle-st{font-family:var(--mono);font-size:11px;font-weight:900;padding:1px 6px;border:2px solid var(--ink);background:var(--cyan);color:var(--cyan-ink);transform:skewX(-6deg)}
.side-block.idle-col.is-off .idle-st{background:var(--red);color:var(--paper)}
.idle-min-wrap{display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:900;color:var(--ink)}
.idle-min-inp{width:62px!important;padding:3px 6px!important;font-family:var(--mono);font-size:12px!important;font-weight:900;text-align:center;border:2px solid var(--ink)!important;box-shadow:2px 2px 0 var(--ink)!important;background:var(--paper);color:var(--ink)}
.idle-min-inp:focus{transform:none!important;box-shadow:3px 3px 0 var(--cyan)!important}
.side-block.idle-col.is-off .idle-min-wrap{opacity:0.65}
.state-stamp{display:inline-block;font-size:12px;font-weight:900;padding:2px 9px;border:2px solid var(--ink);background:var(--paper-dim);transform:skewX(-6deg)}
.state-stamp.running{background:var(--cyan);color:var(--cyan-ink)}.state-stamp.starting,.state-stamp.waiting_drive_auth{background:var(--yellow);color:var(--ink)}.state-stamp.error{background:var(--red);color:var(--paper)}.state-stamp.stopping{background:var(--ink);color:var(--yellow)}
.tactics-col{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.more-wrap{position:relative}.more-menu{position:absolute;right:0;top:calc(100% + 6px);z-index:30;min-width:132px;background:var(--ink);border:3px solid var(--paper);box-shadow:6px 6px 0 var(--ink);padding:5px;display:flex;flex-direction:column;gap:4px}
.more-item{width:100%;text-align:left;padding:6px 9px;border:2px solid transparent;background:#1a1416;color:var(--paper);font-size:12px;font-weight:900;cursor:pointer;white-space:nowrap}.more-item:hover:not(:disabled){background:var(--yellow);color:var(--ink)}.more-item.danger{color:#ff6b7f}.more-item.danger:hover:not(:disabled){background:var(--red);color:var(--paper)}
.card-body{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(260px,1fr);gap:14px;align-items:start}
.state-col,.side-col{display:flex;flex-direction:column;gap:9px}
.speech-box{background:var(--paper);border-left:4px solid var(--ink);padding:8px 11px;font-size:13px;font-weight:700;color:var(--ink);word-break:break-word}.raid-card.is-error .speech-box{border-left-color:var(--red);background:#ffeef0;color:#7a0217}
.cache-pill{font-size:12px;font-weight:900;padding:5px 10px;border-left:4px solid var(--ink);word-break:break-word}.cache-pill.saving{background:var(--yellow);color:var(--ink)}.cache-pill.done{background:var(--cyan);color:var(--cyan-ink)}.cache-pill.failed{background:#ffe5e9;color:var(--red-dark);border-left-color:var(--red)}
.combo-meter{display:flex;flex-direction:column;gap:4px}.combo-cells{display:grid;grid-template-columns:repeat(8,1fr);gap:4px}
.c-seg{height:9px;border:2px solid var(--ink);background:var(--paper-dim);transform:skewX(-16deg)}.c-seg.done{background:var(--cyan)}.c-seg.active{background:var(--theme);animation:seg-scan 0.9s ease-in-out infinite}.c-seg.err{background:var(--ink)}
.combo-lbl{font-family:var(--mono);font-size:11px;font-weight:900;color:var(--theme-dark)}
.cmd-line{display:flex;justify-content:space-between;align-items:center;gap:10px;font-family:var(--mono);font-size:12px;background:var(--ink);color:var(--paper);border:0;padding:7px 10px;width:100%;max-width:100%;overflow:hidden;text-align:left;cursor:pointer;transition:color 140ms ease-out}
.cmd-line:hover{color:var(--yellow)}.cmd-txt{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.cmd-copy{font-size:11px;font-weight:900;background:var(--yellow);color:var(--ink);padding:1px 6px;flex-shrink:0}
.side-block{background:var(--paper-dim);border-left:4px solid var(--ink);padding:9px 11px;display:flex;flex-direction:column;gap:7px}.side-block.note-col{background:var(--memo-bg);border-left-color:var(--yellow)}
.side-head{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:11px;font-weight:900;border-bottom:1px solid rgba(11,9,10,0.2);padding-bottom:4px}
.url-card{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px}.url-card.drive-auth-card{background:#fff6cc;border-left:4px solid var(--red);padding:7px 10px}
.url-main{display:flex;flex-direction:column;gap:1px}.url-tag{font-size:11px;font-weight:900;color:#4a3f42}
.mini-copy,.note-edit-btn{padding:2px 7px;border:2px solid var(--ink);background:var(--paper);color:var(--ink);font:900 11px var(--sans);cursor:pointer;flex-shrink:0}.mini-copy:hover,.note-edit-btn:hover{background:var(--yellow)}
.note-body,.note-none{font-size:13px;font-weight:700;word-break:break-word;cursor:pointer;border-bottom:1px dashed transparent}.note-none{font-size:12px;color:#5c5248;font-style:italic;font-weight:500}.note-body:hover,.note-none:hover{border-bottom-color:var(--ink)}
.dossier{background:var(--ink);color:var(--paper);border:4px solid var(--paper);box-shadow:8px 8px 0 var(--ink);padding:16px}
.dossier pre{background:#161214;color:var(--cyan);border:2px solid var(--yellow);padding:12px;font-family:var(--mono);font-size:12px;overflow-x:auto;max-height:320px;white-space:pre-wrap;word-break:break-word;margin-top:10px}
.raw-split{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:10px}.empty-callout{padding:36px 20px;text-align:center;font-size:16px;font-weight:900;border:3px dashed var(--ink);background:var(--paper)}
.modal-mask{position:fixed;inset:0;z-index:88;background:rgba(11,9,10,0.82);display:flex;align-items:center;justify-content:center;padding:16px}
.edit-dialog{width:min(980px,100%);max-height:92vh;display:flex;flex-direction:column;background:var(--ink);color:var(--paper);border:4px solid var(--paper);box-shadow:10px 10px 0 var(--yellow)}
.edit-dialog.narrow{width:min(620px,100%)}.edit-dialog .panel-cut{background:var(--theme);color:var(--paper);border-bottom-color:var(--paper)}
.edit-body{padding:16px 18px;overflow-y:auto;display:flex;flex-direction:column;gap:12px}
.ed-group{background:#161214;border:2px solid #352b2e;padding:12px 14px;display:flex;flex-direction:column;gap:10px}
.ed-group-title{font-family:var(--mono);font-size:12px;font-weight:900;color:var(--yellow);letter-spacing:0.04em;border-bottom:2px solid #2e2427;padding-bottom:5px}
.ed-grid4{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;align-items:end}
.edit-foot{padding:12px 18px;border-top:3px solid var(--theme);display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;background:#161214}
.log-dialog{width:min(980px,100%)}.log-tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.log-dialog pre{background:#161214;color:var(--cyan);border:2px solid var(--yellow);margin:14px 18px 18px;padding:12px;font-family:var(--mono);font-size:12px;line-height:1.5;overflow:auto;max-height:62vh;white-space:pre-wrap;word-break:break-word}
@media (max-width:1080px){.hud-gauges,.ed-grid4{grid-template-columns:repeat(2,minmax(0,1fr))}.card-body{grid-template-columns:minmax(0,1fr)}}
@media (max-width:680px){.raid-shell{padding:10px 10px 40px;gap:12px}.hud-banner{padding:10px 11px 12px;box-shadow:5px 5px 0 var(--yellow)}.ransom-title{font-size:21px;padding:3px 9px}.hud-gauges,.ed-grid4,.field-row,.raw-split{grid-template-columns:minmax(0,1fr)}.gauge-box,.gauge-box>*{transform:none}.gauge-box{padding:8px 10px;box-shadow:3px 3px 0 var(--red)}.g-val{font-size:22px}.deck-head-left,.deck-tools,.search-inp{width:100%}.seg-tabs{width:100%;display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}.seg-tab{border-bottom:2px solid var(--ink);text-align:center}.seg-tab:nth-child(even){border-right:0}.seg-tab:nth-last-child(-n+2){border-bottom:0}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation-duration:0.01ms!important;animation-iteration-count:1!important;transition-duration:0.01ms!important}#fx-canvas{display:none}}
"""

BODY_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>CRYO // PHANTOM RAID DECK</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Bangers&family=Noto+Sans+SC:wght@500;700;900&display=swap" rel="stylesheet">
<style>__STYLE__</style></head><body data-root-path="" data-deck="colab">
<canvas id="fx-canvas" aria-hidden="true"></canvas>
<div id="cutin-stage" aria-hidden="true"><div class="cutin-band"><span id="cutin-main" class="cutin-main">ALL-OUT RAID !!</span><span id="cutin-target" class="cutin-target">TARGET</span></div></div>
<div id="toast-dock" class="toast-dock" aria-live="polite"></div>
<div class="raid-shell">
  <header class="hud-banner">
    <div class="hud-top">
      <div class="title-cluster"><h1 class="deck-h1"><button id="deck-switch" class="deck-switch" type="button" aria-label="点击切换 Colab 与 Kaggle 免费算力卡组" title="点击切换 Colab / Kaggle 免费算力卡组"><span id="card-colab" class="deck-card card-colab is-front"><span class="ransom-title">CRYO // COLAB DECK</span><span id="card-colab-pip" class="card-pip">0 RUN</span></span><span id="card-kaggle" class="deck-card card-kaggle is-back"><span class="ransom-title">CRYO // KAGGLE T4x2</span><span id="card-kaggle-pip" class="card-pip">0 RUN</span></span></button></h1><span class="port-stamp">:__WEB_PORT__</span><span id="deck-hint" class="deck-hint">点击卡组切换阵营</span></div>
      <div class="hud-tools"><div class="tool-group sys-group"><span id="sync-time" class="sync-pill">SYNCING...</span><button id="toggle-raw" class="cmd-btn btn-ghost" type="button">CLI 侦察</button><button id="refresh" class="cmd-btn btn-stop" type="button">刷新</button></div></div>
    </div>
    <div class="hud-notice"><span class="hud-notice-tag">NOTICE</span><span id="hud-notice-txt">免费或 CU &le; 0 时，平台随时可能切断 SSH 与本地通道；关闭或销毁实例将立即退回 0 CU。</span></div>
    <div class="hud-gauges">
      <button id="g-all" class="gauge-box is-active" type="button" title="点击显示当前阵营全部项目契约"><div class="g-head"><span id="g-all-lbl">Colab 总状态</span><span id="stat-sessions-tag" class="g-tag">0 会话</span></div><div class="g-val"><span id="stat-dot" class="star-dot"></span><span id="stat-overall">侦测中</span></div><div id="stat-overall-sub" class="g-sub">点击查看全部契约</div></button>
      <button id="g-starting" class="gauge-box" type="button" title="点击筛选启动中 / 待授权任务"><div class="g-head"><span>启动中的任务</span><span id="stat-running-tag" class="g-tag">0 运行中</span></div><div id="stat-starting" class="g-val">0 TASK</div><div id="stat-starting-sub" class="g-sub">当前无冷启动任务</div></button>
      <button id="g-cu" class="gauge-box sp-card" type="button" title="点击展开或收起 CLI 原始账单快照"><div class="g-head"><span id="g-cu-lbl">剩余 CU (SP 槽)</span><span id="g-cu-tag" class="g-tag">CLI 快照</span></div><div id="stat-cu" class="g-val">-- CU</div><div class="sp-track"><div id="sp-bar" class="sp-fill"></div></div><div id="stat-cu-sub" class="g-sub">展开 colab usage 账单</div></button>
      <button id="g-rate" class="gauge-box" type="button" title="点击筛选正在运行的活跃实例"><div class="g-head"><span id="g-rate-lbl">每小时消耗 CU</span><span class="g-tag">筛选活跃</span></div><div id="stat-rate" class="g-val">0.00 /HR</div><div id="stat-rate-sub" class="g-sub">0 CU 潜伏待机中</div></button>
    </div>
  </header>
  <section id="raw-panel" class="dossier" hidden><div style="display:flex;justify-content:space-between;align-items:center;gap:12px"><strong id="raw-title">COLAB CLI 原始电报快照 (30s TTL)</strong><button id="close-raw" class="cmd-btn btn-ghost" type="button">收起日志</button></div><div class="raw-split"><div><div id="raw-left-lbl" class="sync-pill">colab usage</div><pre id="usage">暂无数据</pre></div><div><div id="raw-right-lbl" class="sync-pill">colab sessions</div><pre id="sessions">暂无数据</pre></div></div></section>
  <main class="comic-panel">
    <div class="panel-cut">
      <div class="deck-head-left">
        <h2 id="deck-list-title">项目列表</h2>
        <div id="seg-tabs" class="seg-tabs" role="tablist">
          <button class="seg-tab is-active" data-filter="all" type="button">全部 (0)</button>
          <button class="seg-tab" data-filter="running" type="button">运行中 (0)</button>
          <button class="seg-tab" data-filter="starting" type="button">启动中 (0)</button>
          <button class="seg-tab" data-filter="error" type="button">异常 (0)</button>
        </div>
      </div>
      <div class="deck-tools">
        <input id="app-search" class="search-inp" type="search" placeholder="搜索项目代号 / 备注...">
        <button id="toggle-summon" class="cmd-btn btn-summon-open" type="button">+ 添加项目</button>
      </div>
    </div>
    <div id="apps" class="deck-list"></div>
  </main>
  <section id="inspector" class="dossier" hidden><div style="display:flex;justify-content:space-between;align-items:center;gap:12px"><strong id="inspector-title" style="color:var(--yellow);font-size:16px">机密情报档案</strong><button id="close-inspector" class="cmd-btn btn-stop" type="button">合上档案</button></div><pre id="preview"></pre></section>
</div>
<div id="summon-modal" class="modal-mask" hidden><div class="edit-dialog narrow" role="dialog" aria-modal="true" aria-labelledby="sm-title">
  <div class="panel-cut"><h2 id="sm-title">添加项目契约</h2><button id="sm-close" class="cmd-btn btn-ghost" type="button">关闭 &times;</button></div>
  <div class="edit-body">
    <div class="field"><label for="name">项目代号 (NAME)</label><input id="name" type="text" placeholder="如 comfyui-flux / qwen-coder"></div>
    <div class="field"><label for="src">来源卷轴 (.ipynb 链接 / 本地路径 / JSON)</label><textarea id="src" rows="5" placeholder="粘贴 GitHub .ipynb 链接、本地 .ipynb/.json 路径，或多行 JSON 配置..."></textarea></div>
    <div class="field-row">
      <div class="field"><label for="provider">算力阵营 (provider)</label><select id="provider"><option value="colab">Google Colab (CU)</option><option value="kaggle">Kaggle Free (T4x2 免费)</option></select></div>
      <div class="field"><label for="gpu">武装核心 (GPU)</label><select id="gpu"><option value="">按配置 / 默认 L4</option><option value="L4">L4</option><option value="T4">T4</option><option value="G4">G4</option><option value="A100">A100</option><option value="H100">H100</option></select></div>
    </div>
    <div class="field-row">
      <div class="field"><label for="expose">潜入通道 (访问方式)</label><select id="expose"><option value="vps">vps（VPS 反代）</option></select></div>
      <div class="field"><label for="pub-url">HTTPS 主入口 (public_base_url)</label><input id="pub-url" type="url" placeholder="如 https://h3.example.com（留空仅本机转发）"></div>
    </div>
    <div class="field"><label for="note">备注信息 (作战便签)</label><input id="note" type="text" placeholder="记录模型规格、用途或启动提示..."></div>
    <label class="ai-toggle"><input id="ai" type="checkbox"><span>启用 AI 参谋解析（失败自动回退静态规则）</span></label>
    <div id="feedback" class="comic-toast" hidden></div>
  </div>
  <div class="edit-foot"><div style="margin-left:auto;display:flex;gap:10px"><button id="sm-cancel" class="cmd-btn btn-ghost" type="button">取消</button><button id="imp" class="cmd-btn btn-summon" type="button">解析并缔结契约 !</button></div></div>
</div></div>
<div id="log-modal" class="modal-mask" hidden><div class="edit-dialog log-dialog" role="dialog" aria-modal="true" aria-labelledby="log-title">
  <div class="panel-cut"><h2 id="log-title">启动日志</h2><div class="log-tools"><span id="log-follow" class="sync-pill">自动滚底中</span><button id="log-copy" class="cmd-btn btn-ghost" type="button">复制日志</button><button id="log-refresh" class="cmd-btn btn-stop" type="button">立即刷新</button><button id="log-close" class="cmd-btn btn-ghost" type="button">关闭 &times;</button></div></div>
  <pre id="log-view">（暂无日志，点击启动后在此实时显示）</pre>
</div></div>
<div id="edit-modal" class="modal-mask" hidden><div class="edit-dialog" role="dialog" aria-modal="true" aria-labelledby="ed-title">
  <div class="panel-cut"><h2 id="ed-title">编辑项目契约</h2><div style="display:flex;gap:8px"><button id="ed-mode-btn" class="cmd-btn btn-stop" type="button">JSON 源码模式</button><button id="ed-close" class="cmd-btn btn-ghost" type="button">关闭 &times;</button></div></div>
  <div class="edit-body">
    <div id="ed-warn" class="comic-toast" hidden>当前实例正在运行或引导中：改名已锁定，保存的配置将在下次启动时生效。</div>
    <div id="ed-form-view" style="display:flex;flex-direction:column;gap:12px">
      <div class="ed-group"><div class="ed-group-title">01 // 基础与资源</div><div class="ed-grid4"><div class="field"><label for="ed-name">项目代号 (NAME)</label><input id="ed-name" type="text"></div><div class="field"><label for="ed-provider">算力阵营 (provider)</label><select id="ed-provider"><option value="colab">Google Colab</option><option value="kaggle">Kaggle Free</option></select></div><div class="field"><label for="ed-gpu">武装核心 (GPU)</label><select id="ed-gpu"><option value="L4">L4</option><option value="T4">T4</option><option value="G4">G4</option><option value="A100">A100</option><option value="H100">H100</option><option value="T4x2">T4x2</option><option value="CPU">CPU</option></select></div><div class="field"><label for="ed-work">工作目录 (work_dir)</label><input id="ed-work" type="text" placeholder="/content/app"></div></div><div class="field-row"><div class="field"><label for="ed-expose">潜入通道 (访问方式)</label><select id="ed-expose"><option value="vps">vps（VPS 反代）</option></select></div><div class="field"><label for="ed-pub-url">HTTPS 主入口 (public_base_url)</label><input id="ed-pub-url" type="url" placeholder="如 https://h3.example.com"></div></div><div class="field"><label for="ed-note">备注便签 (note)</label><input id="ed-note" type="text" placeholder="记录模型规格、用途或启动提示..."></div></div>
      <div class="ed-group"><div class="ed-group-title">02 // 端口、配额与云盘缓存</div><div class="ed-grid4"><div class="field"><label for="ed-rport">远端端口 (remote_port)</label><input id="ed-rport" type="number" min="1" max="65535"></div><div class="field"><label for="ed-lport">本地端口 (local_port)</label><input id="ed-lport" type="number" min="1" max="65535"></div><div class="field"><label for="ed-cap">预算上限 CU (max_cu_cap)</label><input id="ed-cap" type="number" step="0.5" min="0"></div><div class="field"><label for="ed-run-hours">Kaggle 限时小时 (max_run_hours)</label><input id="ed-run-hours" type="number" step="0.5" min="0" max="11.5"></div></div><div class="field-row" style="grid-template-columns:repeat(3,1fr)"><div class="field"><label for="ed-idle">闲置断电分钟 (idle_timeout_min)</label><input id="ed-idle" type="number" min="1"></div><div class="field"><label for="ed-ready">就绪超时秒 (ready_timeout_sec)</label><input id="ed-ready" type="number" min="30" max="3600"></div><div class="field"><label for="ed-new-retries">503 重试次数 (new_503_retries)</label><input id="ed-new-retries" type="number" min="0" max="5"></div></div><div class="field-row"><div class="field"><label for="ed-dwait">授权等待秒 (drive_auth_wait_sec)</label><input id="ed-dwait" type="number" min="0" max="1800"></div><div class="field"><label for="ed-kdatasets">Kaggle 预挂载数据集 (每行 owner/slug)</label><textarea id="ed-kdatasets" rows="2" placeholder="owner/dataset-slug"></textarea></div></div><div class="field-row" style="grid-template-columns:repeat(3,1fr)"><label class="ai-toggle"><input id="ed-idle-auto" type="checkbox"><span>启用闲置自动关机</span></label><label class="ai-toggle"><input id="ed-drive" type="checkbox"><span>挂载 Google Drive 缓存</span></label><label class="ai-toggle"><input id="ed-mcache" type="checkbox"><span>模型缓存至 Google Drive</span></label></div><div class="field-row"><div class="field"><label for="ed-cpaths">额外缓存目录 (cache_paths，每行一个 /content/...)</label><textarea id="ed-cpaths" rows="2" placeholder="/content/venv_h3"></textarea></div><div class="field"><label for="ed-models">模型直链清单 (aria2_models，每行 https直链|/content/目录|文件名)</label><textarea id="ed-models" rows="2" placeholder="https://.../m.gguf|/content/app|m.gguf"></textarea></div></div></div>
      <div class="ed-group"><div class="ed-group-title">03 // 启动命令链</div><div class="field"><label for="ed-always">启动前预置脚本 (always_cmd)</label><textarea id="ed-always" rows="2"></textarea></div><div class="field"><label for="ed-build">首次构建命令 (init_build_cmd)</label><textarea id="ed-build" rows="3"></textarea></div><div class="field"><label for="ed-start">主服务启动命令 (start_cmd)</label><textarea id="ed-start" rows="4"></textarea></div></div>
    </div>
    <div id="ed-json-view" class="field" hidden><label for="ed-json">完整配置 JSON（与表单双向同步，可直接粘贴整段 JSON）</label><textarea id="ed-json" rows="16"></textarea></div>
  </div>
  <div class="edit-foot"><div id="ed-feedback" class="comic-toast" hidden></div><div style="margin-left:auto;display:flex;gap:10px"><button id="ed-cancel" class="cmd-btn btn-ghost" type="button">取消</button><button id="ed-save" class="cmd-btn btn-summon" type="button">保存契约修改 !</button></div></div>
</div></div>
<script>__SCRIPT__</script></body></html>"""

FX_SCRIPT = r"""
const REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const fxCanvas = document.getElementById("fx-canvas"), fxCtx = fxCanvas && fxCanvas.getContext ? fxCanvas.getContext("2d") : null;
let shards = [], fxRaf = 0, cutTimer = 0, lastNums = {};
function resizeFx() { if (!fxCanvas) return; fxCanvas.width = window.innerWidth; fxCanvas.height = window.innerHeight; }
window.addEventListener("resize", resizeFx); resizeFx();
function spawnBurst(x, y, palette, word) {
  if (REDUCED || !fxCtx) return;
  for (let i = 0; i < 20; i++) { const ang = (Math.PI * 2 * i) / 20 + (Math.random() - 0.5) * 0.3, spd = 5 + Math.random() * 13; shards.push({x: x, y: y, vx: Math.cos(ang) * spd, vy: Math.sin(ang) * spd - 2, r: 5 + Math.random() * 8, rot: Math.random() * 6, vr: (Math.random() - 0.5) * 0.4, c: palette[i % palette.length], life: 1}); }
  if (word) shards.push({x: x, y: y - 12, vx: 0, vy: -2.4, word: word, c: palette[0], life: 1.15});
  if (!fxRaf) fxRaf = requestAnimationFrame(stepFx);
}
function stepFx() {
  fxCtx.clearRect(0, 0, fxCanvas.width, fxCanvas.height); shards = shards.filter(function (p) { return p.life > 0.04; });
  shards.forEach(function (p) {
    p.x += p.vx; p.y += p.vy; p.life -= 0.034; fxCtx.save(); fxCtx.globalAlpha = Math.max(0, Math.min(1, p.life)); fxCtx.translate(p.x, p.y);
    if (p.word) { fxCtx.rotate(-0.12); fxCtx.font = "900 28px Bangers, sans-serif"; fxCtx.strokeStyle = "#0b090a"; fxCtx.lineWidth = 6; fxCtx.strokeText(p.word, -40, 0); fxCtx.fillStyle = p.c; fxCtx.fillText(p.word, -40, 0); }
    else { p.vy += 0.45; p.rot += p.vr; fxCtx.rotate(p.rot); fxCtx.fillStyle = p.c; fxCtx.strokeStyle = "#0b090a"; fxCtx.lineWidth = 2; fxCtx.beginPath(); fxCtx.moveTo(0, -p.r); fxCtx.lineTo(p.r * 0.85, p.r); fxCtx.lineTo(-p.r * 0.9, p.r * 0.5); fxCtx.closePath(); fxCtx.fill(); fxCtx.stroke(); }
    fxCtx.restore();
  });
  fxRaf = shards.length ? requestAnimationFrame(stepFx) : 0;
}
function triggerCutIn(headline, targetName, mode, ev) {
  const stage = document.getElementById("cutin-stage"); document.getElementById("cutin-main").textContent = headline; document.getElementById("cutin-target").textContent = targetName; stage.className = "active " + (mode || "");
  if (!REDUCED) { document.body.classList.remove("jolt"); void document.body.offsetWidth; document.body.classList.add("jolt"); }
  spawnBurst(ev && ev.clientX ? ev.clientX : window.innerWidth * 0.5, ev && ev.clientY ? ev.clientY : window.innerHeight * 0.45, mode === "abort" ? ["#d90429", "#ffbe0b", "#fbf8f1"] : ["#00f5d4", "#ffbe0b", "#fbf8f1"], mode === "abort" ? "SMASH!!" : "TAKE OVER!");
  clearTimeout(cutTimer); cutTimer = setTimeout(function () { stage.className = ""; }, 660);
}
function rollNumber(el, target, decimals, suffix) {
  const key = el.id, from = (key in lastNums) ? lastNums[key] : null, targetStr = target.toFixed(decimals) + suffix; lastNums[key] = target;
  if (from === null || REDUCED || Math.abs(target - from) < 0.005) { if (el.textContent !== targetStr) el.textContent = targetStr; return; }
  const t0 = performance.now(); (function tick(now) { const p = Math.min(1, (now - t0) / 400); el.textContent = (from + (target - from) * (1 - Math.pow(1 - p, 3))).toFixed(decimals) + suffix; if (p < 1) requestAnimationFrame(tick); else el.textContent = targetStr; })(t0);
}
let activeDeck = "colab", shuffleTimer = 0;
const GPU_OPTS = {colab: [["", "按配置 / 默认 L4"], ["L4", "L4"], ["T4", "T4"], ["G4", "G4"], ["A100", "A100"], ["H100", "H100"]], kaggle: [["", "按配置 / 默认 T4x2"], ["T4x2", "T4x2 (双卡 32GB)"], ["CPU", "CPU"]]};
function syncGpuSelect(selEl, prov, keepVal, allowBlank) {
  if (!selEl) return;
  const list = (GPU_OPTS[prov === "kaggle" ? "kaggle" : "colab"] || GPU_OPTS.colab).filter(function (kv) { return allowBlank || kv[0]; });
  selEl.replaceChildren();
  list.forEach(function (kv) { const o = document.createElement("option"); o.value = kv[0]; o.textContent = kv[1]; selEl.appendChild(o); });
  const ok = list.some(function (kv) { return kv[0] === keepVal; });
  selEl.value = ok ? keepVal : list[0][0];
}
function applyDeck(nextDeck, animate, ev) {
  const deck = nextDeck === "kaggle" ? "kaggle" : "colab", prev = activeDeck;
  activeDeck = deck;
  if (document.body && document.body.dataset) document.body.dataset.deck = deck;
  try { if (window.localStorage) window.localStorage.setItem("cryo_deck", deck); } catch (_) {}
  const cColab = document.getElementById("card-colab"), cKaggle = document.getElementById("card-kaggle");
  const frontEl = deck === "kaggle" ? cKaggle : cColab, backEl = deck === "kaggle" ? cColab : cKaggle;
  clearTimeout(shuffleTimer);
  if (frontEl && backEl) {
    frontEl.classList.remove("shuffling-out", "shuffling-in", "is-back"); backEl.classList.remove("shuffling-out", "shuffling-in", "is-front");
    frontEl.classList.add("is-front"); backEl.classList.add("is-back");
    if (animate && prev !== deck && !REDUCED) {
      void frontEl.offsetWidth;
      frontEl.classList.add("shuffling-in"); backEl.classList.add("shuffling-out");
      spawnBurst(ev && ev.clientX ? ev.clientX : 200, ev && ev.clientY ? ev.clientY : 52, deck === "kaggle" ? ["#20beff", "#7bf1a8", "#fbf8f1"] : ["#d90429", "#ffbe0b", "#fbf8f1"], deck === "kaggle" ? "KAGGLE!" : "COLAB!");
      shuffleTimer = setTimeout(function () { frontEl.classList.remove("shuffling-in"); backEl.classList.remove("shuffling-out"); }, 380);
    }
  }
  const nEl = document.getElementById("hud-notice-txt"), titleEl = document.getElementById("deck-list-title");
  if (nEl) nEl.textContent = deck === "kaggle" ? "Kaggle 免费双卡 T4x2 (32GB) 每周共享约 30h 配额、单次上限 12h，不消耗 Colab CU；关闭或失联 300s 自动自毁归零。" : "免费或 CU ≤ 0 时，平台随时可能切断 SSH 与本地通道；关闭或销毁实例将立即退回 0 CU。";
  if (titleEl) titleEl.textContent = deck === "kaggle" ? "项目列表 · KAGGLE FREE" : "项目列表 · COLAB";
  const rTitle = document.getElementById("raw-title"), rL = document.getElementById("raw-left-lbl"), rR = document.getElementById("raw-right-lbl");
  if (rTitle) rTitle.textContent = deck === "kaggle" ? "KAGGLE FREE 配额与活跃实例快照" : "COLAB CLI 原始电报快照 (30s TTL)";
  if (rL) rL.textContent = deck === "kaggle" ? "kaggle weekly ledger" : "colab usage";
  if (rR) rR.textContent = deck === "kaggle" ? "kaggle sessions" : "colab sessions";
  const smProv = document.getElementById("provider"); if (smProv) { smProv.value = deck; syncGpuSelect(document.getElementById("gpu"), deck, "", true); }
}
function renderSummary(res) {
  const sum = res.summary || {}, ksum = res.kaggle || {}, eps = res.endpoints || {}, apps = res.apps || {}, byId = function (id) { return document.getElementById(id); };
  const isK = activeDeck === "kaggle", colabRun = Number(sum.running_count || 0), kaggleRun = Number(ksum.running_count || 0);
  const cPip = byId("card-colab-pip"), kPip = byId("card-kaggle-pip");
  if (cPip) cPip.textContent = colabRun + " RUN"; if (kPip) kPip.textContent = kaggleRun + " RUN";
  byId("g-all-lbl").textContent = isK ? "Kaggle 总状态" : "Colab 总状态"; byId("g-cu-lbl").textContent = isK ? "本周免费额度 (SP 槽)" : "剩余 CU (SP 槽)";
  byId("g-cu-tag").textContent = isK ? "本地估算" : "CLI 快照"; byId("g-rate-lbl").textContent = isK ? "当前并发燃耗" : "每小时消耗 CU";
  const starting = isK ? Number(ksum.starting_count || 0) : Number(sum.starting_count || 0), running = isK ? kaggleRun : colabRun;
  const active = isK ? Number((ksum.active_sessions || []).length || running) : Number(sum.active_count || (res.active_sessions || []).length || 0);
  const dot = byId("stat-dot"), overallEl = byId("stat-overall"), overallSub = byId("stat-overall-sub");
  const dotCls = "star-dot " + (starting > 0 ? "starting" : (running > 0 ? "running" : "")); if (dot.className !== dotCls) dot.className = dotCls;
  const oText = starting > 0 ? "CHARGING!" : (running > 0 ? (isK ? "FREE T4x2 LIVE" : "ALL-OUT RAID") : "HIDEOUT IDLE");
  const oSub = starting > 0 ? (starting + " 引导 · " + running + " 在线") : (running > 0 ? (running + (isK ? " 台免费双卡在线" : " 台 GPU 火力全开")) : (isK ? "0h 待命 (不扣 CU)" : "0 CU 零消耗待命"));
  if (overallEl.textContent !== oText) overallEl.textContent = oText; if (overallSub.textContent !== oSub) overallSub.textContent = oSub;
  const sTag = byId("stat-sessions-tag"), rTag = byId("stat-running-tag"), sStarting = byId("stat-starting");
  if (sTag.textContent !== active + " 会话") sTag.textContent = active + " 会话"; if (rTag.textContent !== running + " 运行中") rTag.textContent = running + " 运行中"; if (sStarting.textContent !== starting + " TASK") sStarting.textContent = starting + " TASK";
  const startingNames = Object.keys(eps).filter(function (k) { const st = eps[k].status; return ((apps[k] || {}).provider || "colab") === activeDeck && (st === "starting" || st === "waiting_drive_auth"); });
  const sSubEl = byId("stat-starting-sub"), sSubText = startingNames.length ? ("筛选: " + startingNames.join(", ")) : "当前无冷启动任务";
  if (sSubEl.textContent !== sSubText) sSubEl.textContent = sSubText;
  const spBar = byId("sp-bar"), cuEl = byId("stat-cu"), rateEl = byId("stat-rate"), cuSubEl = byId("stat-cu-sub"), rateSubEl = byId("stat-rate-sub");
  if (isK) {
    const rem = Number(ksum.weekly_remaining_h != null ? ksum.weekly_remaining_h : 30), lim = Math.max(1, Number(ksum.weekly_limit_h || 30)), burn = Number(ksum.hourly_burn_h || 0);
    rollNumber(cuEl, rem, 1, " / " + lim.toFixed(0) + "H"); spBar.style.transform = "scaleX(" + Math.max(4, Math.min(100, (rem / lim) * 100)) / 100 + ")";
    spBar.className = "sp-fill" + (rem <= 2.0 ? " low" : ""); cuSubEl.textContent = "本周已追踪 " + Number(ksum.weekly_used_h || 0).toFixed(1) + "h · 周六 00:00 UTC 重置";
    rollNumber(rateEl, burn, 1, " H/HR"); rateSubEl.textContent = burn > 0 ? ("0.00 CU · 预计可战 " + (rem / burn).toFixed(1) + "h") : "0.00 CU · 当前无免费实例运行"; return;
  }
  const cu = sum.remaining_cu, rate = sum.hourly_cu;
  if (cu !== null && cu !== undefined) rollNumber(cuEl, Number(cu), 2, " CU"); else if (cuEl.textContent !== "-- CU") cuEl.textContent = "-- CU";
  const spTransform = "scaleX(" + (((cu !== null && cu !== undefined) ? Math.max(4, Math.min(100, Number(cu))) : 100) / 100) + ")", spCls = "sp-fill" + ((cu !== null && cu !== undefined && cu <= 2.0) ? " low" : "");
  if (spBar.style.transform !== spTransform) spBar.style.transform = spTransform; if (spBar.className !== spCls) spBar.className = spCls;
  const cuSubText = (cu !== null && cu !== undefined && cu <= 0.5) ? "SP 见底 (<= 0.50 CU)，已锁定启动" : "展开 colab usage 账单";
  if (cuSubEl.textContent !== cuSubText) cuSubEl.textContent = cuSubText;
  if (rate !== null && rate !== undefined) rollNumber(rateEl, Number(rate), 2, " /HR"); else if (rateEl.textContent !== "0.00 /HR") rateEl.textContent = "0.00 /HR";
  const rateSubText = (rate && cu && rate > 0) ? ("预计可战 " + (Number(cu) / Number(rate)).toFixed(1) + "h") : "当前 0 燃耗";
  if (rateSubEl.textContent !== rateSubText) rateSubEl.textContent = rateSubText;
}
function syncRawSnapshot(res) {
  const uEl = document.getElementById("usage"), sEl = document.getElementById("sessions"), k = (res && res.kaggle) || {};
  const uText = activeDeck === "kaggle" ? (k.raw || "（暂无 Kaggle 配额记录）") : ((res && res.usage) || "（启动忙或暂无输出）");
  const sText = activeDeck === "kaggle" ? ((k.active_sessions && k.active_sessions.length) ? k.active_sessions.join("\n") : "（无活跃 Kaggle 实例）") : ((res && res.sessions) || "（无活跃会话）");
  if (uEl.textContent !== uText) uEl.textContent = uText; if (sEl.textContent !== sText) sEl.textContent = sText;
}
"""
