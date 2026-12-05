# -*- coding: utf-8 -*-
"""模块 10：Web 会话 Cookie 认证、RBAC 权限校验与多用户/CU 账本 API 路由。"""
from __future__ import annotations

import contextlib, hmac, json, os, re
from typing import Optional

from . import user_store

COOKIE_NAME, COOKIE_MAX_AGE = "cryo_session", 604800
VALID_ROOT_PATH_RE = re.compile(r"^/[A-Za-z0-9._/-]*$")
VALID_COOKIE_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?){2,}$")

try:  # pragma: no cover - 取决于运行环境是否安装 Web 依赖
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse as _FastAPIJSONResponse
    from pydantic import BaseModel, Field
    _HAVE_FASTAPI = True
except ImportError:  # pragma: no cover - 单测环境使用轻量兼容桩
    _HAVE_FASTAPI = False
    HTTPException = None  # type: ignore[assignment]
    Request = object  # type: ignore[assignment,misc]

    class BaseModel:
        def __init__(self, **data):
            for key, val in self._defaults().items():
                setattr(self, key, val)
            for key, val in data.items():
                setattr(self, key, val)

        @classmethod
        def _defaults(cls) -> dict:
            return {k: v for k, v in cls.__dict__.items() if not k.startswith("_") and not callable(v)}

    def Field(default=None, **kwargs): return default


class CompatJSONResponse:
    """无 FastAPI 环境下的响应兼容对象，保持 .status_code / .headers / .body 一致。"""
    def __init__(self, content: dict, status_code: int = 200, headers: Optional[dict] = None):
        self.status_code, self.headers = status_code, dict(headers or {})
        self.body = json.dumps(content, ensure_ascii=False).encode("utf-8")

def _json_response(content: dict, status_code: int = 200, headers: Optional[dict] = None):
    cls = _FastAPIJSONResponse if _HAVE_FASTAPI else CompatJSONResponse
    return cls(content=content, status_code=status_code, headers=headers)

class LoginReq(BaseModel):
    username: str = Field(default="", max_length=64); password: str = Field(default="", max_length=256)

class ChangePasswordReq(BaseModel):
    current_password: str = Field(default="", max_length=256); new_password: str = Field(default="", max_length=256)

class CreateUserReq(BaseModel):
    username: str = Field(default="", max_length=64); password: str = Field(default="", max_length=256)
    role: str = Field(default="user", max_length=16); cu_limit: Optional[float] = Field(default=None)

class UpdateUserReq(BaseModel):
    role: Optional[str] = Field(default=None, max_length=16); disabled: Optional[bool] = Field(default=None)
    cu_limit: Optional[float] = Field(default=None); clear_cu_limit: bool = Field(default=False)
    reset_cu_used: bool = Field(default=False)

class ResetPasswordReq(BaseModel):
    new_password: str = Field(default="", max_length=256)

def _header(request, name: str) -> str:
    headers = getattr(request, "headers", None) or {}
    direct = headers.get(name) or headers.get(name.lower())
    if direct is not None: return str(direct)
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target: return str(v)
    return ""

def _extract_session_cookies(request) -> list:
    pref = COOKIE_NAME + "="
    return [c[len(pref):].strip() for p in _header(request, "cookie").split(";") if (c := p.strip()).startswith(pref) and c[len(pref):].strip()]

def _extract_session_cookie(request) -> str:
    return (_extract_session_cookies(request) or [""])[0]

def cookie_domain() -> str:
    """读取并校验可选跨子域 Cookie Domain（默认空=host-only；要求至少三级域名，防止泄漏至 apex 如 .example.com）。"""
    raw = (os.environ.get("CRYO_COOKIE_DOMAIN") or "").strip().lower()
    if not raw: return ""
    bare = raw[1:] if raw.startswith(".") else raw
    if not VALID_COOKIE_DOMAIN_RE.fullmatch(bare):
        raise ValueError("非法 CRYO_COOKIE_DOMAIN（须为至少三级合法域名，如 .console.example.com）: " + repr(raw))
    return "." + bare

def is_https_request(request) -> bool:
    forced = (os.environ.get("CRYO_COOKIE_SECURE") or "").strip()
    if forced in {"0", "1"}: return forced == "1"
    proto = _header(request, "x-forwarded-proto").split(",", 1)[0].strip().lower()
    if proto == "https":
        client = getattr(request, "client", None)
        chost = getattr(client, "host", "") if client else ""
        if not chost or chost in {"127.0.0.1", "::1", "localhost"} or os.environ.get("CRYO_TRUST_PROXY") == "1": return True
    return _header(request, "origin").strip().lower().startswith("https://") or str(getattr(getattr(request, "url", None), "scheme", "") or "").lower() == "https"

def _cookie_header(value: str, max_age: int, secure: bool) -> str:
    attrs = ["%s=%s" % (COOKIE_NAME, value), "Path=/", "Max-Age=%d" % max_age, "HttpOnly", "SameSite=Lax"]
    dom = cookie_domain()
    if dom: attrs.append("Domain=" + dom)
    if secure: attrs.append("Secure")
    return "; ".join(attrs)


def _exc_cls():
    from . import web_console
    return web_console.HTTPException


def authenticate_request(request, *, need_csrf: bool, master_token: str) -> Optional[dict]:
    """同时支持系统级 X-Cryo-Token（CLI / deploy.sh）与浏览器 HttpOnly 会话 Cookie。"""
    supplied = _header(request, "x-cryo-token")
    if supplied and master_token and hmac.compare_digest(supplied.encode("utf-8"), master_token.encode("utf-8")):
        return {"username": "admin", "role": "admin", "disabled": False,
                "cu_used": 0.0, "cu_limit": None, "csrf_token": master_token, "auth_type": "api_token"}
    user = next((u for tok in _extract_session_cookies(request) if (u := user_store.verify_session(tok)) is not None), None)
    if user is None: return None
    if need_csrf:
        expected = user["csrf_token"]
        if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            raise _exc_cls()(status_code=403, detail="缺少或无效的 CSRF 令牌，请刷新页面重试")
    return dict(user, auth_type="cookie")


def require_auth(request, master_token: str, *, need_csrf: bool = True, admin_only: bool = False) -> dict:
    exc = _exc_cls()
    user = authenticate_request(request, need_csrf=False, master_token=master_token)
    if user is None:
        has_cookie = bool(_extract_session_cookie(request))
        has_token_hdr = any(str(k).lower() == "x-cryo-token" for k in (getattr(request, "headers", None) or {}))
        if not has_cookie and has_token_hdr:
            raise exc(status_code=403, detail="missing X-Cryo-Token")
        raise exc(status_code=401, detail="请先登录")
    if need_csrf and user["auth_type"] == "cookie":
        supplied = _header(request, "x-cryo-token")
        if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), user["csrf_token"].encode("utf-8")):
            raise exc(status_code=403, detail="缺少或无效的 CSRF 令牌")
    if admin_only and user["role"] != "admin":
        raise exc(status_code=403, detail="需要管理员权限")
    return user


def _guard_and_user(request, *, need_csrf: bool = True, admin_only: bool = False) -> dict:
    from . import web_console
    web_console._guard(request, False)
    return require_auth(request, web_console.CRYO_TOKEN, need_csrf=need_csrf, admin_only=admin_only)


def _client_ip(request) -> str:
    client = getattr(request, "client", None)
    chost = getattr(client, "host", "") if client else ""
    if not chost or chost in {"127.0.0.1", "::1", "localhost"} or os.environ.get("CRYO_TRUST_PROXY") == "1":
        real_ip = _header(request, "x-real-ip").strip()
        if real_ip: return real_ip
        xff = _header(request, "x-forwarded-for").rsplit(",", 1)[-1].strip()
        if xff: return xff
    return chost or "local"

def api_login(req: LoginReq, request: Request):
    from . import web_console
    web_console._guard(request, False)
    exc = _exc_cls()
    if not user_store.ensure_initialized():
        raise exc(status_code=503, detail="尚未初始化管理员账号，请在宿主机执行 cryo-colab passwd admin")
    try:
        user = user_store.authenticate(req.username, req.password, client_ip=_client_ip(request))
        sess_tok, csrf_tok = user_store.issue_session(user["username"], ttl_sec=COOKIE_MAX_AGE)
    except user_store.AuthRateLimitError as rate_err: raise exc(status_code=429, detail=str(rate_err))
    except PermissionError as auth_err: raise exc(status_code=401, detail=str(auth_err))
    cookie = _cookie_header(sess_tok, COOKIE_MAX_AGE, is_https_request(request))
    return _json_response({"status": "ok", "user": user, "csrf_token": csrf_tok}, headers={"Set-Cookie": cookie})

def api_logout(request: Request):
    _guard_and_user(request, need_csrf=True, admin_only=False)
    for sess in _extract_session_cookies(request): user_store.revoke_session(sess)
    return _json_response({"status": "ok"}, headers={"Set-Cookie": _cookie_header("", 0, is_https_request(request))})


def api_me(request: Request):
    user = _guard_and_user(request, need_csrf=False, admin_only=False)
    sessions = user_store.list_cu_sessions(limit=20, username=user["username"]) if user["auth_type"] == "cookie" else []
    safe = {k: user[k] for k in ("username", "role", "cu_used", "cu_limit")}
    return {"user": safe, "sessions": sessions}


def api_change_password(req: ChangePasswordReq, request: Request):
    user = _guard_and_user(request, need_csrf=True, admin_only=False)
    exc = _exc_cls()
    try:
        user_store.change_own_password(user["username"], req.current_password, req.new_password)
        sess_tok, csrf_tok = user_store.issue_session(user["username"], ttl_sec=COOKIE_MAX_AGE)
    except PermissionError as err:
        raise exc(status_code=400, detail=str(err))
    except ValueError as err:
        raise exc(status_code=400, detail=str(err))
    cookie = _cookie_header(sess_tok, COOKIE_MAX_AGE, is_https_request(request))
    return _json_response({"status": "ok", "csrf_token": csrf_tok}, headers={"Set-Cookie": cookie})


def api_list_users(request: Request):
    _guard_and_user(request, need_csrf=False, admin_only=True)
    users = user_store.list_users()
    total_cu = round(sum(float(u.get("cu_used") or 0.0) for u in users), 4)
    return {"users": users, "total_tracked_cu": total_cu, "sessions": user_store.list_cu_sessions(limit=30)}


def api_create_user(req: CreateUserReq, request: Request):
    _guard_and_user(request, need_csrf=True, admin_only=True)
    try:
        created = user_store.create_user(req.username, req.password, role=req.role or "user", cu_limit=req.cu_limit)
    except ValueError as err:
        raise _exc_cls()(status_code=400, detail=str(err))
    return {"status": "ok", "user": created}


def api_update_user(username: str, req: UpdateUserReq, request: Request):
    _guard_and_user(request, need_csrf=True, admin_only=True)
    limit_arg = None if req.clear_cu_limit else (req.cu_limit if req.cu_limit is not None else user_store._UNSET)
    try:
        updated = user_store.update_user(username, role=req.role, disabled=req.disabled,
                                         cu_limit=limit_arg, reset_cu_used=bool(req.reset_cu_used))
    except KeyError as err:
        raise _exc_cls()(status_code=404, detail=str(err))
    except ValueError as err:
        raise _exc_cls()(status_code=400, detail=str(err))
    return {"status": "ok", "user": updated}


def api_admin_reset_password(username: str, req: ResetPasswordReq, request: Request):
    _guard_and_user(request, need_csrf=True, admin_only=True)
    try:
        user_store.admin_reset_password(username, req.new_password)
    except KeyError as err:
        raise _exc_cls()(status_code=404, detail=str(err))
    except ValueError as err:
        raise _exc_cls()(status_code=400, detail=str(err))
    return {"status": "ok"}


def api_delete_user(username: str, request: Request):
    actor = _guard_and_user(request, need_csrf=True, admin_only=True)
    try:
        user_store.delete_user(username, actor=actor["username"])
    except KeyError as err:
        raise _exc_cls()(status_code=404, detail=str(err))
    except ValueError as err:
        raise _exc_cls()(status_code=400, detail=str(err))
    return {"status": "ok"}


def normalize_root_path(raw: str) -> str:
    val = str(raw or "").strip()
    if not val or val == "/":
        return ""
    val = "/" + val.strip("/")
    if ".." in val.split("/") or "//" in val or not VALID_ROOT_PATH_RE.fullmatch(val):
        raise ValueError("非法 CRYO_ROOT_PATH: " + repr(raw))
    return val


def effective_root_path(request=None) -> str:
    env_val = normalize_root_path(os.environ.get("CRYO_ROOT_PATH", ""))
    if env_val or request is None:
        return env_val
    xf = _header(request, "x-forwarded-prefix").split(",", 1)[0].strip()
    if xf:
        client = getattr(request, "client", None)
        chost = getattr(client, "host", "") if client else ""
        if not chost or chost in {"127.0.0.1", "::1", "localhost"} or os.environ.get("CRYO_TRUST_PROXY") == "1":
            with contextlib.suppress(ValueError):
                return normalize_root_path(xf)
    return ""


_SEC_HEADERS = (
    (b"x-frame-options", b"DENY"), (b"content-security-policy", b"frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"same-origin"),
)

class RootPathMiddleware:
    """ASGI 前缀适配与安全响应头注入（防点击劫持、MIME 嗅探及 HTTPS 下 HSTS）。"""
    def __init__(self, app): self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") not in {"http", "websocket"}:
            await self.app(scope, receive, send); return
        hdrs = dict((k.lower(), v.decode("latin1", errors="ignore")) for k, v in (scope.get("headers") or ()))
        client = scope.get("client")
        trusted = (not client or client[0] in {"127.0.0.1", "::1", "localhost"} or os.environ.get("CRYO_TRUST_PROXY") == "1")
        prefix = normalize_root_path(os.environ.get("CRYO_ROOT_PATH", ""))
        if not prefix and trusted and hdrs.get(b"x-forwarded-prefix"):
            with contextlib.suppress(ValueError): prefix = normalize_root_path(hdrs[b"x-forwarded-prefix"].split(",", 1)[0])
        if prefix:
            path = scope.get("path") or "/"
            if path == prefix or path.startswith(prefix + "/"): scope = dict(scope, path=(path[len(prefix):] or "/"), root_path=prefix)
            elif not scope.get("root_path"): scope = dict(scope, root_path=prefix)
        if scope.get("type") != "http":
            await self.app(scope, receive, send); return
        is_https = (os.environ.get("CRYO_COOKIE_SECURE") == "1" or scope.get("scheme") == "https"
                    or (trusted and hdrs.get(b"x-forwarded-proto", "").split(",", 1)[0].strip().lower() == "https"))
        is_api = (scope.get("path") or "/").startswith("/api/")

        async def send_with_sec(msg):
            if msg.get("type") == "http.response.start":
                out_h = list(msg.get("headers") or ())
                existing = {k.lower() for k, _ in out_h}
                for k, v in _SEC_HEADERS:
                    if k not in existing: out_h.append((k, v))
                if is_https and b"strict-transport-security" not in existing:
                    out_h.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                if is_api and b"cache-control" not in existing:
                    out_h.append((b"cache-control", b"no-store"))
                msg = dict(msg, headers=out_h)
            await send(msg)

        await self.app(scope, receive, send_with_sec)


def register_routes(app) -> None:
    if hasattr(app, "add_middleware"):
        app.add_middleware(RootPathMiddleware)
    app.post("/api/auth/login")(api_login)
    app.post("/api/auth/logout")(api_logout)
    app.get("/api/auth/me")(api_me)
    app.post("/api/auth/password")(api_change_password)
    app.get("/api/users")(api_list_users)
    app.post("/api/users")(api_create_user)
    app.post("/api/users/{username}/update")(api_update_user)
    app.post("/api/users/{username}/password")(api_admin_reset_password)
    app.post("/api/users/{username}/delete")(api_delete_user)


def check_start_quota(user: dict) -> str:
    if user["auth_type"] != "cookie":
        return ""
    try:
        user_store.check_can_start(user["username"])
    except PermissionError as exc:
        raise _exc_cls()(status_code=403, detail=str(exc))
    return user["username"]


def assert_can_stop(ctx, user: dict) -> None:
    if user["role"] != "admin" and ctx is not None and ctx.started_by and ctx.started_by != user["username"]:
        if ctx.status in {"starting", "waiting_drive_auth", "running"}:
            raise _exc_cls()(status_code=403, detail="该实例由 [" + ctx.started_by + "] 启动，仅启动人或管理员可停止")
