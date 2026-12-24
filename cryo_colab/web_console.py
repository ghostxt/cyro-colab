# -*- coding: utf-8 -*-
"""模块 4：本机 Web 控制台与 FastAPI/Pydantic 按需兼容桩（页面模板在 `web_page.py`，只用 DOM API 写入）。"""
from __future__ import annotations

import hmac, json, os, secrets, threading
from contextlib import asynccontextmanager
from typing import Optional

from . import auth_page, auth_web, colab_cli, config, drive_mount, job_gateway, kaggle_bridge, kaggle_cli, notebook_parser, session_manager, user_store
from .web_page import PAGE

try:  # pragma: no cover - 取决于运行环境是否安装 Web 依赖
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import HTMLResponse
    from pydantic import BaseModel, Field
    import uvicorn
    HAVE_WEB_DEPS = True
except ImportError:  # pragma: no cover - 由测试环境覆盖
    HAVE_WEB_DEPS = False
    uvicorn = None  # type: ignore[assignment]

    class HTTPException(Exception):
        def __init__(self, status_code: int, detail=None, headers=None):
            super().__init__(detail)
            self.status_code, self.detail, self.headers = status_code, detail, headers

    class Request:
        def __init__(self, headers=None): self.headers = dict(headers or {})

    class HTMLResponse(str): pass

    class FastAPI:
        def __init__(self, *args, **kwargs): self.lifespan = kwargs.get("lifespan")
        def get(self, *args, **kwargs): return lambda func: func
        def post(self, *args, **kwargs): return lambda func: func
        def websocket(self, *args, **kwargs): return lambda func: func

    class BaseModel:
        def __init__(self, **data):
            for key, value in data.items(): setattr(self, key, value)
        def dict(self): return dict(vars(self))

    def Field(default=None, **kwargs): return default


CRYO_TOKEN = os.environ.get("CRYO_API_TOKEN") or secrets.token_urlsafe(24)
WEB_PORT = int(os.environ.get("CRYO_WEB_PORT", "9000") or 9000)
LOCAL_HOSTS = {"0.0.0.0:9000", "127.0.0.1:9000", "localhost:9000"}
LOCAL_ORIGINS = {"http://0.0.0.0:9000", "http://127.0.0.1:9000", "http://localhost:9000"}
SNAPSHOT_TTL = 30.0


def _env_set(name: str) -> set:
    return {item.strip().lower().rstrip("/") for item in os.environ.get(name, "").split(",") if item.strip()}

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    job_gateway.reconcile_interrupted_jobs()
    try: yield
    finally: job_gateway.shutdown_workers(); session_manager.stop_everything()

app = FastAPI(lifespan=_lifespan)


class ImportReq(BaseModel):
    app_name: str = Field(..., min_length=1, max_length=64); source: str = Field(..., min_length=1); provider: str = Field(default="", max_length=16); gpu: str = ""
    use_ai: bool = False; expose_mode: str = Field(default="", max_length=32); public_base_url: str = Field(default="", max_length=240); note: str = Field(default="", max_length=240)
class NoteReq(BaseModel): note: str = Field(default="", max_length=240)
class ConfigReq(BaseModel): config: dict = Field(default_factory=dict); new_name: str = Field(default="", max_length=64)
class IdleReq(BaseModel): idle_auto_stop: bool = False; idle_timeout_min: Optional[int] = None


def _guard(request: Request, need_token: bool) -> None:
    """Host/Origin 校验 + 会话 Cookie 或常量时间 Token 认证；支持 Nginx/Caddy 反代、子路径与显式白名单。"""
    host = auth_web._header(request, "host").strip().lower()
    bare = host[:-4] if host.endswith(":443") else (host[:-3] if host.endswith(":80") else host)
    allow_any, allowed = os.environ.get("CRYO_ALLOW_ANY_HOST") == "1", _env_set("CRYO_ALLOWED_HOSTS")
    if not host or not (allow_any or host.endswith(":" + str(WEB_PORT)) or host in LOCAL_HOSTS or host in allowed or bare in allowed):
        raise HTTPException(status_code=400, detail="bad host")
    origin = auth_web._header(request, "origin").rstrip("/").lower()
    allowed_origins = {"http://" + h for h in allowed} | {"https://" + h for h in allowed}
    origins = LOCAL_ORIGINS | _env_set("CRYO_ALLOWED_ORIGINS") | allowed_origins | {"http://" + host, "https://" + host, "http://" + bare, "https://" + bare}
    if origin and not (allow_any or origin in origins):
        raise HTTPException(status_code=403, detail="bad origin")
    if need_token:
        auth_web.require_auth(request, CRYO_TOKEN, need_csrf=True, admin_only=False)


def _user(request: Request, *, need_csrf: bool = True, admin_only: bool = False) -> dict:
    _guard(request, False)
    return auth_web.require_auth(request, CRYO_TOKEN, need_csrf=need_csrf, admin_only=admin_only)


@app.get("/", response_class=HTMLResponse)
def web_ui(request: Request):
    _guard(request, False)
    rpath = auth_web.effective_root_path(request)
    user = auth_web.authenticate_request(request, need_csrf=False, master_token=CRYO_TOKEN)
    if user is None:
        return auth_page.render_login_page(WEB_PORT, not user_store.ensure_initialized(), rpath, auth_web.cookie_domain())
    rendered = (PAGE.replace("__TOKEN_JSON__", json.dumps(user["csrf_token"]))
                .replace("__WEB_PORT__", str(WEB_PORT))
                .replace('data-root-path=""', 'data-root-path="' + rpath + '"'))
    return rendered.replace("</body>", auth_page.render_auth_overlay(user) + "</body>") if user["auth_type"] == "cookie" else rendered


_STAGE_NOTES = {"apt": "正在安装系统依赖 (apt)", "always": "正在执行启动前预置脚本 (always_cmd)",
                "drive": "正在检查并准备 Google Drive 缓存目录", "cache_restore": "正在从云盘恢复工作区缓存",
                "build": "正在执行首次环境构建 (init_build_cmd)", "models": "正在拉取或从云盘恢复模型权重",
                "wait_service": "正在启动主服务并等待端口就绪", "cache_save": "正在回写工作区缓存至 Google Drive",
                "ready": "远端服务已就绪，正在维持 SSH 隧道"}
_STATUS_FALLBACKS = {"waiting_drive_auth": "等待完成 Google Drive 浏览器授权后继续引导",
                     "starting": "正在分配云端 GPU 实例并初始化引导", "running": "服务运行中", "error": "启动或运行异常，实例已回收",
                     "stopping": "正在断开隧道并销毁云端实例", "stopped": "实例已销毁（0 CU 待机）", "idle": "未启动（0 CU 待机）"}
_CACHE_NOTES = {"saving": "☁ 正在后台异步回写 Google Drive 缓存（服务已就绪可用，写完前请勿立即销毁）",
                "done": "✓ Google Drive 缓存已异步落盘", "failed": "⚠ 云盘缓存异步写入未完成（不影响本次使用，下次启动将自动重建）"}

def _describe_status(status: str, stage: str, last_message: str, cache_state: str = "") -> str:
    msg, stage_desc = (last_message or "").strip(), _STAGE_NOTES.get(stage, "阶段: " + stage if stage else "")
    if status == "starting":
        return (stage_desc + " · " + msg) if (stage_desc and msg and msg != stage_desc) else (stage_desc or msg or _STATUS_FALLBACKS["starting"])
    base = msg or _STATUS_FALLBACKS.get(status, _STATUS_FALLBACKS["idle"])
    return (base + " · 后台异步回写云盘缓存中") if (status == "running" and cache_state == "saving") else base

def _endpoint_payload(app_cfg: dict, ctx) -> dict:
    """聚合单个应用的访问地址；不做 normalize_cfg 的 DNS 校验，避免状态轮询触发网络请求。"""
    expose_mode = config.normalize_expose_mode(str(app_cfg.get("expose_mode") or "vps"))
    try: local_port = int(app_cfg.get("remote_port", 7860) if app_cfg.get("local_port") is None else app_cfg.get("local_port"))
    except (TypeError, ValueError): local_port = 7860
    local_url = "http://127.0.0.1:" + str(local_port)
    public_base = config.normalize_public_base_url(str(app_cfg.get("public_base_url") or ""))
    public_url = (ctx.public_url if (ctx and ctx.public_url) else public_base)
    status, last_message, stage = (ctx.status if ctx else "idle"), (ctx.last_message if ctx else ""), (ctx.stage if ctx else "")
    cache_state, active_run = (getattr(ctx, "cache_state", "") if ctx else ""), (ctx is not None and status in {"starting", "waiting_drive_auth", "running"})
    idle_on = bool(ctx.idle_auto_stop) if (active_run and ctx.idle_auto_stop is not None) else False
    idle_min = ctx.idle_timeout_min if (active_run and ctx.idle_timeout_min is not None) else int(app_cfg.get("idle_timeout_min") or 20)
    return {"expose_mode": expose_mode, "local_url": local_url, "public_base_url": public_base, "public_url": public_url,
            "access_url": (ctx.access_url if (ctx and ctx.access_url) else (public_url or local_url)), "status": status, "last_message": last_message,
            "stage": stage, "drive_auth_url": ctx.drive_auth_url if ctx else "", "cache_state": cache_state,
            "cache_note": _CACHE_NOTES.get(cache_state, ""), "idle_auto_stop": idle_on, "idle_timeout_min": idle_min,
            "status_detail": _describe_status(status, stage, last_message, cache_state)}

def _sessions_text(busy: bool) -> tuple:
    if busy: return "[colab] Session startup in progress...", []
    sessions = colab_cli.cached_capture(["sessions"], ttl=SNAPSHOT_TTL)[1]
    return sessions, colab_cli.parse_active_sessions(sessions)

def _usage_text(busy: bool) -> str:
    return "" if busy else colab_cli.cached_capture(["usage"], ttl=SNAPSHOT_TTL)[1]


@app.get("/api/status")
def api_status(request: Request):
    user = _user(request, need_csrf=False)
    apps = config.load_apps()
    busy = any(ctx.status in {"starting", "waiting_drive_auth"} and ctx.thread is not None and ctx.thread.is_alive()
               for ctx in session_manager.SESSION_REGISTRY.values())
    sessions, active = _sessions_text(busy)
    usage_raw, endpoints, starters, starting_count, running_count = _usage_text(busy), {}, {}, 0, 0
    parsed_usage = colab_cli.parse_usage(usage_raw)
    for name, app_cfg in apps.items():
        ctx = session_manager.SESSION_REGISTRY.get(name)
        item = _endpoint_payload(app_cfg, ctx)
        if name in active and item["status"] in {"idle", "stopped"}:
            item["status"], item["status_detail"] = "running", _describe_status("running", item["stage"], item["last_message"])
        if ctx is not None and ctx.started_by and item["status"] in {"starting", "waiting_drive_auth", "running"}:
            starters[name] = {"started_by": ctx.started_by, "burned_cu": round(ctx.burned_cu, 4)}
        starting_count += int(item["status"] in {"starting", "waiting_drive_auth"})
        running_count += int(item["status"] == "running")
        endpoints[name] = item
    overall = "starting" if starting_count > 0 else ("running" if (running_count > 0 or active) else "idle")
    summary = {"overall_status": overall, "starting_count": starting_count, "running_count": running_count,
               "active_count": len(active), "remaining_cu": parsed_usage["balance"], "hourly_cu": parsed_usage["rate"]}
    user_view = {k: user[k] for k in ("username", "role", "cu_used", "cu_limit")}
    k_sum = kaggle_cli.status_summary(apps, session_manager.SESSION_REGISTRY)
    return {"usage": usage_raw, "sessions": sessions, "active_sessions": active, "apps": apps,
            "endpoints": endpoints, "summary": summary, "user": user_view, "starters": starters, "kaggle": k_sum}


def _valid_name_or_400(app_name: str) -> str:
    try: return config.validate_app_name(app_name)
    except ValueError as exc: raise HTTPException(status_code=400, detail=str(exc))

@app.get("/api/status/{app_name}")
def api_app_status(app_name: str, request: Request):
    _user(request, need_csrf=False); app_name, apps = _valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: raise HTTPException(status_code=404, detail="应用不存在")
    ctx = session_manager.SESSION_REGISTRY.get(app_name)
    endpoint = _endpoint_payload(apps[app_name], ctx)
    if ctx is not None and ctx.thread is not None and ctx.thread.is_alive():
        return {"app_name": app_name, "session_alive": True, "usage": "", "endpoint": endpoint, "config": apps[app_name]}
    active = colab_cli.parse_active_sessions(colab_cli.cached_capture(["sessions"], ttl=SNAPSHOT_TTL)[1])
    if app_name in active and endpoint["status"] in {"idle", "stopped"}:
        endpoint["status"], endpoint["status_detail"] = "running", _describe_status("running", endpoint["stage"], endpoint["last_message"])
    return {"app_name": app_name, "session_alive": app_name in active,
            "usage": colab_cli.cached_capture(["usage"], ttl=SNAPSHOT_TTL)[1], "endpoint": endpoint, "config": apps[app_name]}

@app.get("/api/logs/{app_name}")
def api_app_logs(app_name: str, request: Request):
    """返回该实例本次启动至今的本地日志缓冲（有界 400 行），供前端日志弹窗轮询。"""
    _user(request, need_csrf=False); app_name, apps = _valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: raise HTTPException(status_code=404, detail="应用不存在")
    ctx = session_manager.SESSION_REGISTRY.get(app_name)
    return {"app_name": app_name, "status": (ctx.status if ctx else "idle"), "logs": ("\n".join(ctx.logs) if ctx else "")}

@app.post("/api/drive/{app_name}")
def api_drive_continue(app_name: str, request: Request):
    _guard(request, True); app_name = _valid_name_or_400(app_name)
    ctx = session_manager.SESSION_REGISTRY.get(app_name)
    if drive_mount.get(app_name) is not None:
        session_manager.get_or_create_context(app_name).drive_go.set(); return {"status": "continue"}
    if ctx is not None and ctx.status in {"starting", "running"}: return {"status": "already_mounted"}
    raise HTTPException(status_code=409, detail="当前没有等待中的 Google Drive 授权")


@app.post("/api/import")
def api_import(req: ImportReq, request: Request):
    _user(request, admin_only=True)
    try:
        name = config.validate_app_name(req.app_name)
        notebook = notebook_parser.fetch_notebook(req.source, name)
        prov = config.normalize_provider(getattr(req, "provider", "") or (str(notebook.get("provider") or "colab") if "cells" not in notebook else "colab"))
        default_gpu = "T4x2" if prov == "kaggle" else "L4"
        gpu = config.normalize_gpu(req.gpu or (str(notebook.get("gpu") or default_gpu) if "cells" not in notebook else default_gpu), provider=prov)
        if "cells" not in notebook:
            cfg = dict(config.normalize_cfg(dict(notebook, provider=prov), gpu))
        else:
            parsed = dict(notebook_parser.parse_ipynb_llm(notebook, "T4" if prov == "kaggle" else gpu) if req.use_ai else notebook_parser.parse_ipynb_static(notebook, "T4" if prov == "kaggle" else gpu))
            cfg = dict(config.normalize_cfg(dict(parsed, provider=prov, gpu=gpu, max_cu_cap=(0.0 if prov == "kaggle" else parsed.get("max_cu_cap", 5.0))), gpu))
        if req.expose_mode: cfg["expose_mode"] = config.normalize_expose_mode(req.expose_mode)
        if getattr(req, "public_base_url", ""): cfg["public_base_url"] = config.normalize_public_base_url(req.public_base_url)
        note_text = str(getattr(req, "note", "") or "").strip()[:240]
        if note_text: cfg["note"] = note_text
        else: cfg.setdefault("note", str(notebook.get("note") or "").strip()[:240])
        apps = config.load_apps()
        apps[name] = cfg
        config.save_apps(apps)
    except Exception as exc: raise HTTPException(status_code=400, detail=str(exc))
    return {"status": "ok", "config": cfg}


@app.post("/api/note/{app_name}")
def api_note(app_name: str, req: NoteReq, request: Request):
    _user(request); app_name, apps = _valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: raise HTTPException(status_code=404, detail="应用不存在")
    note_text = str(getattr(req, "note", "") or "").strip()[:240]
    apps[app_name] = dict(apps[app_name], note=note_text); config.save_apps(apps)
    return {"status": "ok", "note": note_text}


@app.post("/api/idle/{app_name}")
def api_idle(app_name: str, req: IdleReq, request: Request):
    """每次启动默认关闭；仅运行/启动中可手动开启（仅对本次生效，不持久化开启状态），分钟数持久化。"""
    user, app_name, apps = _user(request), _valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: raise HTTPException(status_code=404, detail="应用不存在")
    ctx, want_on = session_manager.SESSION_REGISTRY.get(app_name), bool(getattr(req, "idle_auto_stop", False))
    in_mem_busy = ctx is not None and ctx.status in {"starting", "waiting_drive_auth", "running"}
    if in_mem_busy: auth_web.assert_can_stop(ctx, user)
    elif want_on: raise HTTPException(status_code=409, detail="每次启动默认关闭闲置自动关机，请先启动实例后再手动开启")
    patch = {"idle_auto_stop": False, **({"idle_timeout_min": req.idle_timeout_min} if getattr(req, "idle_timeout_min", None) is not None else {})}
    try: cfg = config.normalize_cfg({**apps[app_name], **patch})
    except Exception as exc: raise HTTPException(status_code=400, detail=str(exc))
    apps[app_name] = cfg; config.save_apps(apps)
    if in_mem_busy: session_manager.set_idle_policy(app_name, want_on, cfg["idle_timeout_min"])
    return {"status": "ok", "idle_auto_stop": want_on, "idle_timeout_min": cfg["idle_timeout_min"]}
@app.post("/api/config/{app_name}")
def api_config(app_name: str, req: ConfigReq, request: Request):
    _user(request, admin_only=True)
    app_name, apps = _valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: raise HTTPException(status_code=404, detail="应用不存在")
    raw_cfg = getattr(req, "config", None)
    if not isinstance(raw_cfg, dict): raise HTTPException(status_code=400, detail="config 必须是对象")
    raw_new = str(getattr(req, "new_name", "") or "").strip()
    target = _valid_name_or_400(raw_new) if raw_new else app_name
    ctx = session_manager.SESSION_REGISTRY.get(app_name)
    in_mem_busy = ctx is not None and ctx.status in {"starting", "waiting_drive_auth", "running"}
    if target != app_name:
        if target in apps: raise HTTPException(status_code=409, detail="目标应用名已存在")
        if in_mem_busy or colab_cli.session_alive(app_name): raise HTTPException(status_code=409, detail="运行或引导中的实例不支持改名，请先停止")
    try: cfg = config.normalize_cfg({**apps[app_name], **raw_cfg})
    except Exception as exc: raise HTTPException(status_code=400, detail=str(exc))
    updated = dict(apps)
    if target != app_name: updated.pop(app_name, None)
    updated[target] = cfg; config.save_apps(updated)
    if target != app_name:
        with session_manager.SESSION_LOCK: session_manager.SESSION_REGISTRY.pop(app_name, None)
    elif in_mem_busy and ("idle_auto_stop" in raw_cfg or "idle_timeout_min" in raw_cfg):
        session_manager.set_idle_policy(target, cfg["idle_auto_stop"] if "idle_auto_stop" in raw_cfg else bool(ctx.idle_auto_stop), cfg["idle_timeout_min"])
    return {"status": "ok", "app_name": target, "config": cfg, "deferred": bool(in_mem_busy)}
def _thread_launch(app_name: str) -> None:
    try: session_manager.launch_app(app_name)
    except Exception as exc:
        ctx = session_manager.get_or_create_context(app_name)
        if ctx.cu_session_id > 0: user_store.end_cu_session(ctx.cu_session_id, "error"); ctx.cu_session_id = 0
        ctx.status, ctx.last_message = "error", session_manager._trim(str(exc))
        print("启动 " + app_name + " 失败: " + str(exc))
@app.post("/api/start/{app_name}")
def api_start(app_name: str, request: Request):
    user, app_name, apps = _user(request), _valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: raise HTTPException(status_code=404, detail="应用不存在")
    starter = auth_web.check_start_quota(user)
    with session_manager.SESSION_LOCK:
        ctx = session_manager.get_or_create_context(app_name)
        if ctx.thread is not None and ctx.thread.is_alive(): raise HTTPException(status_code=409, detail="该应用已在运行/启动中")
        prov = (apps[app_name].get("provider") or "colab")
        ctx.started_by, ctx.idle_auto_stop, ctx.idle_timeout_min = starter, False, int(apps[app_name].get("idle_timeout_min") or 20)
        ctx.cu_session_id = user_store.begin_cu_session(app_name, starter, str(apps[app_name].get("gpu") or "L4")) if (starter and prov == "colab") else 0
        ctx.stop_event.clear()
        ctx.thread = threading.Thread(target=_thread_launch, args=(app_name,), name="cryo-" + app_name, daemon=False)
        ctx.thread.start()
    return {"status": "starting"}


@app.post("/api/stop/{app_name}")
def api_stop(app_name: str, request: Request):
    user, app_name = _user(request), _valid_name_or_400(app_name)
    auth_web.assert_can_stop(session_manager.SESSION_REGISTRY.get(app_name), user)
    session_manager.request_stop(app_name); return {"status": "stopped"}

@app.post("/api/destroy/{app_name}")
def api_destroy(app_name: str, request: Request):
    user, app_name = _user(request), _valid_name_or_400(app_name)
    if app_name not in config.load_apps(): raise HTTPException(status_code=404, detail="应用不存在")
    auth_web.assert_can_stop(session_manager.SESSION_REGISTRY.get(app_name), user)
    session_manager.destroy_app(app_name, wait=False); return {"status": "destroying"}

@app.post("/api/delete/{app_name}")
def api_delete(app_name: str, request: Request):
    _user(request, admin_only=True)
    app_name, apps = _valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: raise HTTPException(status_code=404, detail="应用不存在")
    ctx = session_manager.SESSION_REGISTRY.get(app_name)
    if (ctx is not None and ctx.status in {"starting", "waiting_drive_auth", "running"}) or colab_cli.session_alive(app_name):
        session_manager.request_stop(app_name)
    apps.pop(app_name, None); config.save_apps(apps)
    with session_manager.SESSION_LOCK: session_manager.SESSION_REGISTRY.pop(app_name, None)
    return {"status": "deleted"}

auth_web.register_routes(app); kaggle_bridge.register_routes(app); job_gateway.register_routes(app)

def serve(port: int = 0) -> None:
    global WEB_PORT
    if not HAVE_WEB_DEPS: config._die("缺少 Web 依赖：请先 python3 -m pip install fastapi uvicorn pydantic websockets", 2)
    WEB_PORT = int(port or WEB_PORT)
    bind_host = (os.environ.get("CRYO_BIND_HOST") or "0.0.0.0").strip() or "0.0.0.0"
    config.load_apps(); ready = user_store.ensure_initialized()
    print("CryoColab 控制台: http://" + bind_host + ":" + str(WEB_PORT) + (" (管理员已就绪)" if ready else " (待执行 cryo-colab passwd admin)"))
    try: uvicorn.run(app, host=bind_host, port=WEB_PORT)
    finally: session_manager.stop_everything()
