# -*- coding: utf-8 -*-
"""模块 11：Colab / Kaggle 统一通用异步任务网关（auth.db 元数据 + 本地落盘，单应用并发 1）。"""
from __future__ import annotations

import collections, contextlib, http.client, inspect, json, os, re, secrets, socket, threading, time, urllib.parse
from pathlib import Path
from typing import Dict, Optional

from . import auth_web, config, session_manager, user_store

try:  # pragma: no cover - 取决于运行环境是否安装 Web 依赖
    from fastapi import Request
    from fastapi.responses import FileResponse as _FastAPIFileResponse
    _HAVE_FASTAPI = True
except ImportError:  # pragma: no cover - 单测环境使用轻量兼容桩
    _HAVE_FASTAPI, Request, _FastAPIFileResponse = False, object, None  # type: ignore[assignment,misc]

JOB_ID_RE = re.compile(r"^[0-9a-f]{24}$")
ALLOWED_METHODS, ALLOWED_AFTER, TERMINAL_STATUSES = {"GET", "POST", "PUT", "PATCH", "DELETE"}, {"keep", "stop"}, {"succeeded", "failed", "canceled"}
_FORBIDDEN_FWD = {"host", "connection", "content-length", "transfer-encoding", "cookie", "x-cryo-token"}
_CHUNK_SIZE, _MAX_DB_ROWS = 65536, 500
_JOB_SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS async_jobs (job_id TEXT PRIMARY KEY, app_name TEXT NOT NULL, provider TEXT NOT NULL,"
    " submitted_by TEXT NOT NULL, auth_type TEXT NOT NULL DEFAULT 'api_token', target_method TEXT NOT NULL,"
    " target_path TEXT NOT NULL, after_policy TEXT NOT NULL DEFAULT 'keep', timeout_sec INTEGER NOT NULL DEFAULT 600,"
    " req_headers TEXT NOT NULL DEFAULT '{}', req_bytes INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, upstream_status INTEGER,"
    " res_content_type TEXT NOT NULL DEFAULT '', res_disposition TEXT NOT NULL DEFAULT '', res_bytes INTEGER NOT NULL DEFAULT 0,"
    " res_file TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, started_at REAL,"
    " finished_at REAL, updated_at REAL NOT NULL);"
    "CREATE INDEX IF NOT EXISTS idx_async_jobs_created ON async_jobs(created_at DESC);"
    "CREATE INDEX IF NOT EXISTS idx_async_jobs_app ON async_jobs(app_name, status);")
_LOCK, _COLD_STARTED_BY_GATEWAY = threading.RLock(), set()
_APP_QUEUES: Dict[str, collections.deque] = {}; _APP_WORKERS: Dict[str, threading.Thread] = {}
_ACTIVE_JOB_IDS: Dict[str, set] = {}; _JOB_CANCEL_EVENTS: Dict[str, threading.Event] = {}
_INFLIGHT_CONNS: Dict[str, http.client.HTTPConnection] = {}
class _CanceledError(Exception): pass
class CompatFileResponse:
    def __init__(self, path: str, media_type: str = "application/octet-stream", status_code: int = 200, headers: Optional[dict] = None):
        self.path, self.media_type, self.status_code = str(path), media_type, status_code
        self.headers = dict(headers or {}); self.headers.setdefault("content-type", media_type)
    @property
    def body(self) -> bytes: return Path(self.path).read_bytes()
def _wc():
    from . import web_console
    return web_console
def _fail(code: int, detail: str): raise _wc().HTTPException(status_code=code, detail=detail)
def _unlink(p: Path) -> None:
    with contextlib.suppress(OSError): p.unlink()
def _close_conn(conn) -> None:
    with contextlib.suppress(Exception):
        if getattr(conn, "sock", None) is not None: conn.sock.shutdown(socket.SHUT_RDWR)
    with contextlib.suppress(Exception): conn.close()
def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    try: return max(1, int(raw)) if raw else default
    except ValueError: return default
def result_ttl_sec() -> int: return _env_int("CRYO_JOB_TTL_SEC", 3600)
def max_req_bytes() -> int: return _env_int("CRYO_JOB_MAX_REQ_BYTES", 64 * 1024 * 1024)
def max_res_bytes() -> int: return _env_int("CRYO_JOB_MAX_RES_BYTES", 256 * 1024 * 1024)
def max_spool_bytes() -> int: return _env_int("CRYO_JOB_MAX_SPOOL_BYTES", 1024 * 1024 * 1024)
def _clean_hdr(val: str) -> str: return str(val or "").replace("\r", "").replace("\n", "").strip()

def spool_dir() -> Path:
    override = (os.environ.get("CRYO_JOB_SPOOL_DIR") or "").strip()
    base = Path(override).expanduser() if override else (user_store.AUTH_DB_PATH.parent / "job_spool")
    base.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError): os.chmod(base, 0o700)
    return base
@contextlib.contextmanager
def _jdb():
    with user_store._db() as conn:
        conn.executescript(_JOB_SCHEMA_SQL); yield conn
def _param(request, q_key: str, h_key: str, default: str = "") -> str:
    val = (getattr(request, "query_params", None) or {}).get(q_key)
    if val is not None and str(val).strip() != "": return str(val).strip()
    hv = auth_web._header(request, h_key).strip() if h_key else ""
    return hv if hv != "" else default
def validate_job_id(job_id: str) -> str:
    val = str(job_id or "").strip().lower()
    if not JOB_ID_RE.fullmatch(val): _fail(400, "非法 job_id")
    return val
def validate_target_path(raw: str, port: int) -> str:
    val = str(raw or "/").strip() or "/"
    if not val.startswith("/") or val.startswith("//") or any(c.isspace() or ord(c) < 32 for c in val): _fail(400, "非法目标路径 path")
    p = urllib.parse.urlsplit("http://127.0.0.1:%d%s" % (int(port), val))
    if p.scheme != "http" or p.hostname != "127.0.0.1" or p.port != int(port): _fail(400, "非法目标路径 path")
    return val

def _extract_forward_headers(request) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in (getattr(request, "headers", None) or {}).items():
        lk = str(k).lower()
        if lk in {"content-type", "accept"}: out[str(k)] = _clean_hdr(v)
        elif lk.startswith("x-cryo-forward-"):
            target = str(k)[15:].strip()
            if target and target.lower() not in _FORBIDDEN_FWD and all(c.isalnum() or c in "-_" for c in target): out[target] = _clean_hdr(v)
    return out
async def _spool_request_body(request, dst: Path, limit: int) -> int:
    cl_raw = auth_web._header(request, "content-length").strip()
    if cl_raw.isdigit() and int(cl_raw) > limit: _fail(413, "请求体超过大小上限")
    total, fd = 0, os.open(str(dst), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            if callable(stream_fn := getattr(request, "stream", None)):
                async for chunk in stream_fn():
                    if not chunk: continue
                    total += len(chunk)
                    if total > limit: _fail(413, "请求体超过大小上限")
                    fh.write(chunk)
            else:
                raw = getattr(request, "body", b"")
                if callable(raw): raw = raw()
                if inspect.isawaitable(raw): raw = await raw
                data = bytes(raw or b"")
                if len(data) > limit: _fail(413, "请求体超过大小上限")
                fh.write(data); total = len(data)
        return total
    except Exception: _unlink(dst); raise
def _sync_active_count(app_name: str) -> None:
    if (ctx := session_manager.SESSION_REGISTRY.get(app_name)) is not None: ctx.active_jobs = len(_ACTIVE_JOB_IDS.get(app_name, ()))
def _update_job(job_id: str, **fields) -> None:
    if not fields: return
    fields["updated_at"] = time.time()
    with _jdb() as conn: conn.execute("UPDATE async_jobs SET " + ", ".join(k + "=?" for k in fields) + " WHERE job_id=?", (*fields.values(), job_id))
def _load_job(job_id: str) -> Optional[dict]:
    with _jdb() as conn: row = conn.execute("SELECT * FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()
    return dict(row) if row is not None else None
def reconcile_interrupted_jobs() -> int:
    ts, base = time.time(), spool_dir()
    with _LOCK: active = set(_JOB_CANCEL_EVENTS.keys())
    with _jdb() as conn:
        stale = [r["job_id"] for r in conn.execute("SELECT job_id FROM async_jobs WHERE status IN ('queued','booting','running')").fetchall() if r["job_id"] not in active]
        for jid in stale:
            conn.execute("UPDATE async_jobs SET status='failed', error=?, finished_at=?, updated_at=? WHERE job_id=?", ("服务进程重启，未完成任务已中断", ts, ts, jid))
            _unlink(base / (jid + ".req"))
    return len(stale)
def purge_spool(now: Optional[float] = None) -> None:
    ts, cap, base = float(time.time() if now is None else now), max_spool_bytes(), spool_dir()
    cutoff = ts - result_ttl_sec()
    with _jdb() as conn:
        for r in conn.execute("SELECT job_id, res_file FROM async_jobs WHERE status IN ('succeeded','failed','canceled') AND res_file != '' AND COALESCE(finished_at, updated_at) < ?", (cutoff,)).fetchall():
            _unlink(base / r["res_file"]); conn.execute("UPDATE async_jobs SET res_file='' WHERE job_id=?", (r["job_id"],))
        live = conn.execute("SELECT job_id, res_file FROM async_jobs WHERE status IN ('succeeded','failed','canceled') AND res_file != '' ORDER BY COALESCE(finished_at, updated_at) ASC").fetchall()
        sized = [(r["job_id"], base / r["res_file"], (base / r["res_file"]).stat().st_size if (base / r["res_file"]).is_file() else 0) for r in live]
        total = sum(sz for _, _, sz in sized)
        for jid, p, sz in sized:
            if total <= cap: break
            _unlink(p); conn.execute("UPDATE async_jobs SET res_file='' WHERE job_id=?", (jid,)); total -= sz
        for r in conn.execute("SELECT job_id, res_file FROM async_jobs WHERE status IN ('succeeded','failed','canceled') ORDER BY created_at DESC LIMIT -1 OFFSET ?", (_MAX_DB_ROWS,)).fetchall():
            if r["res_file"]: _unlink(base / r["res_file"])
            conn.execute("DELETE FROM async_jobs WHERE job_id=?", (r["job_id"],))
def _ensure_instance_ready(app_name: str, cfg: dict, job: dict, cancel_ev: threading.Event) -> None:
    ctx = session_manager.get_or_create_context(app_name)
    if ctx.status == "running": return
    _update_job(job["job_id"], status="booting", started_at=time.time())
    with session_manager.SESSION_LOCK:
        ctx = session_manager.get_or_create_context(app_name)
        if ctx.status != "running" and (ctx.thread is None or not ctx.thread.is_alive()):
            _COLD_STARTED_BY_GATEWAY.add(app_name)
            prov, starter = (cfg.get("provider") or "colab"), (job["submitted_by"] if job.get("auth_type") == "cookie" else "")
            ctx.started_by, ctx.idle_auto_stop, ctx.idle_timeout_min = starter, False, int(cfg.get("idle_timeout_min") or 20)
            ctx.cu_session_id = user_store.begin_cu_session(app_name, starter, str(cfg.get("gpu") or "L4")) if (starter and prov == "colab") else 0
            ctx.stop_event.clear()
            ctx.thread = threading.Thread(target=_wc()._thread_launch, args=(app_name,), name="cryo-" + app_name, daemon=False)
            ctx.thread.start()
    deadline = time.time() + max(int(cfg.get("ready_timeout_sec") or 300) + 660, 1200)
    while True:
        if cancel_ev.is_set() or session_manager.STOP_ALL.is_set(): raise _CanceledError()
        if ctx.status == "running": return
        if ctx.status in {"error", "stopped"} and (ctx.thread is None or not ctx.thread.is_alive()):
            _COLD_STARTED_BY_GATEWAY.discard(app_name); raise RuntimeError("实例启动失败: " + (ctx.last_message or ctx.status))
        if time.time() >= deadline: raise RuntimeError("等待实例启动就绪超时")
        cancel_ev.wait(0.1)
def _forward_to_local(cfg: dict, job: dict, req_path: Path, res_path: Path, cancel_ev: threading.Event) -> None:
    jid = job["job_id"]
    _update_job(jid, status="running", started_at=job.get("started_at") or time.time())
    req_len = req_path.stat().st_size if req_path.is_file() else 0
    conn = http.client.HTTPConnection("127.0.0.1", int(cfg["local_port"]), timeout=float(job["timeout_sec"]))
    with _LOCK: _INFLIGHT_CONNS[jid] = conn
    try:
        conn.putrequest(job["target_method"], job["target_path"]); conn.putheader("Content-Length", str(req_len))
        for k, v in json.loads(job.get("req_headers") or "{}").items(): conn.putheader(k, v)
        conn.endheaders()
        if req_len > 0 and req_path.is_file():
            with req_path.open("rb") as rf:
                while (chunk := rf.read(_CHUNK_SIZE)):
                    if cancel_ev.is_set(): raise _CanceledError()
                    conn.send(chunk)
        resp = conn.getresponse()
        limit, total, preview, fd = max_res_bytes(), 0, bytearray(), os.open(str(res_path), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as wf:
                while (chunk := resp.read(_CHUNK_SIZE)):
                    if cancel_ev.is_set(): raise _CanceledError()
                    total += len(chunk)
                    if total > limit: raise RuntimeError("上游响应体超过大小上限")
                    if len(preview) < 400: preview.extend(chunk[: 400 - len(preview)])
                    wf.write(chunk)
        except Exception: _unlink(res_path); raise
        ctype, disp = _clean_hdr(resp.getheader("Content-Type") or "application/octet-stream"), _clean_hdr(resp.getheader("Content-Disposition") or "")
        ok = 200 <= resp.status < 300
        err = "" if ok else ("上游服务返回 HTTP %d: %s" % (resp.status, preview.decode("utf-8", errors="ignore").strip()[:240]))
        _update_job(jid, status=("succeeded" if ok else "failed"), upstream_status=int(resp.status),
                    res_content_type=ctype, res_disposition=disp, res_bytes=total, res_file=res_path.name, error=err, finished_at=time.time())
    except Exception:
        if cancel_ev.is_set(): raise _CanceledError()
        raise
    finally:
        with _LOCK: _INFLIGHT_CONNS.pop(jid, None)
        with contextlib.suppress(Exception): conn.close()
def _run_one_job(app_name: str, job_id: str, cancel_ev: threading.Event) -> None:
    base = spool_dir()
    req_path, res_path, canceled_before_running, after_policy = base / (job_id + ".req"), base / (job_id + ".res"), False, "keep"
    try:
        job = _load_job(job_id)
        if job is None or job["status"] == "canceled" or cancel_ev.is_set(): return
        after_policy, apps = job["after_policy"], config.load_apps()
        if app_name not in apps: raise RuntimeError("应用配置不存在: " + app_name)
        cfg = config.normalize_cfg(apps[app_name])
        _ensure_instance_ready(app_name, cfg, job, cancel_ev)
        ctx = session_manager.get_or_create_context(app_name)
        if app_name in _COLD_STARTED_BY_GATEWAY and after_policy == "keep" and not ctx.idle_auto_stop:
            session_manager.set_idle_policy(app_name, True, int(cfg.get("idle_timeout_min") or 20))
        _forward_to_local(cfg, job, req_path, res_path, cancel_ev)
    except _CanceledError:
        ctx = session_manager.SESSION_REGISTRY.get(app_name)
        canceled_before_running = (ctx is None or ctx.status != "running")
        _update_job(job_id, status="canceled", finished_at=time.time())
    except Exception as exc: _update_job(job_id, status="failed", error=session_manager._trim(str(exc), 500), finished_at=time.time())
    finally:
        _unlink(req_path)
        with _LOCK:
            _JOB_CANCEL_EVENTS.pop(job_id, None); _ACTIVE_JOB_IDS.get(app_name, set()).discard(job_id); _sync_active_count(app_name)
            q_empty = not _ACTIVE_JOB_IDS.get(app_name) and not _APP_QUEUES.get(app_name)
            stop_now = q_empty and (after_policy == "stop" or (canceled_before_running and app_name in _COLD_STARTED_BY_GATEWAY))
            if stop_now: _COLD_STARTED_BY_GATEWAY.discard(app_name)
        if stop_now:
            with contextlib.suppress(Exception): session_manager.request_stop(app_name)
        with contextlib.suppress(Exception): purge_spool()
def _app_worker_loop(app_name: str) -> None:
    while True:
        with _LOCK:
            q = _APP_QUEUES.get(app_name)
            if not q: _APP_WORKERS.pop(app_name, None); return
            job_id = q.popleft(); cancel_ev = _JOB_CANCEL_EVENTS.get(job_id) or threading.Event()
        _run_one_job(app_name, job_id, cancel_ev)
def _format_job(row: dict) -> dict:
    ctx, rf = session_manager.SESSION_REGISTRY.get(row["app_name"]), (row.get("res_file") or "")
    return {"job_id": row["job_id"], "app_name": row["app_name"], "provider": row["provider"], "submitted_by": row["submitted_by"],
            "target_method": row["target_method"], "target_path": row["target_path"], "after": row["after_policy"],
            "timeout_sec": int(row["timeout_sec"]), "status": row["status"], "instance_status": ctx.status if ctx else "idle",
            "stage": ctx.stage if ctx else "", "instance_message": ctx.last_message if ctx else "", "upstream_status": row["upstream_status"],
            "req_bytes": int(row["req_bytes"] or 0), "result_content_type": row["res_content_type"], "result_bytes": int(row["res_bytes"] or 0),
            "result_ready": bool(row["status"] == "succeeded" and rf and (spool_dir() / rf).is_file()), "error": row["error"],
            "created_at": row["created_at"], "started_at": row["started_at"], "finished_at": row["finished_at"]}
def _assert_job_access(row: Optional[dict], user: dict) -> dict:
    if row is None: _fail(404, "任务不存在")
    if user["role"] != "admin" and row["submitted_by"] != user["username"]: _fail(403, "无权访问该任务")
    return row
async def api_submit_job(app_name: str, request: Request):
    wc = _wc()
    user, app_name, apps = wc._user(request, need_csrf=True), wc._valid_name_or_400(app_name), config.load_apps()
    if app_name not in apps: _fail(404, "应用不存在")
    cfg = config.normalize_cfg(apps[app_name]); auth_web.check_start_quota(user)
    method, after = _param(request, "method", "x-cryo-target-method", "POST").upper(), _param(request, "after", "x-cryo-after", "keep").lower()
    if method not in ALLOWED_METHODS: _fail(400, "不支持的 method")
    if after not in ALLOWED_AFTER: _fail(400, "非法 after 策略，仅支持 keep 或 stop")
    target_path = validate_target_path(_param(request, "path", "x-cryo-target-path", "/"), cfg["local_port"])
    try: timeout_sec = int(_param(request, "timeout_sec", "x-cryo-timeout-sec", "600"))
    except ValueError: _fail(400, "timeout_sec 须为整数")
    if not (5 <= timeout_sec <= 3600): _fail(400, "timeout_sec 须在 5 到 3600 之间")
    if after == "stop": auth_web.assert_can_stop(session_manager.SESSION_REGISTRY.get(app_name), user)
    purge_spool(); job_id = secrets.token_hex(12)
    req_bytes = await _spool_request_body(request, spool_dir() / (job_id + ".req"), max_req_bytes())
    now, prov = time.time(), cfg.get("provider") or "colab"
    with _jdb() as conn:
        conn.execute("INSERT INTO async_jobs (job_id, app_name, provider, submitted_by, auth_type, target_method, target_path,"
                     " after_policy, timeout_sec, req_headers, req_bytes, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (job_id, app_name, prov, user["username"], user["auth_type"], method, target_path, after, timeout_sec,
                      json.dumps(_extract_forward_headers(request), ensure_ascii=False), req_bytes, "queued", now, now))
    with _LOCK:
        _JOB_CANCEL_EVENTS[job_id] = threading.Event(); _ACTIVE_JOB_IDS.setdefault(app_name, set()).add(job_id)
        _APP_QUEUES.setdefault(app_name, collections.deque()).append(job_id)
        session_manager.get_or_create_context(app_name).active_jobs = len(_ACTIVE_JOB_IDS[app_name])
        if (w := _APP_WORKERS.get(app_name)) is None or not w.is_alive():
            w = threading.Thread(target=_app_worker_loop, args=(app_name,), name="cryo-job-" + app_name, daemon=True)
            _APP_WORKERS[app_name] = w; w.start()
    return auth_web._json_response({"job_id": job_id, "app_name": app_name, "provider": prov, "status": "queued",
                                    "poll_url": "api/jobs/" + job_id, "result_url": "api/jobs/" + job_id + "/result"}, status_code=202)
def api_list_jobs(request: Request):
    wc = _wc()
    user, app_filter = wc._user(request, need_csrf=False), _param(request, "app_name", "", "")
    try: limit = max(1, min(100, int(_param(request, "limit", "", "20"))))
    except ValueError: limit = 20
    clauses, params = [], []
    if user["role"] != "admin": clauses.append("submitted_by=?"); params.append(user["username"])
    if app_filter: clauses.append("app_name=?"); params.append(wc._valid_name_or_400(app_filter))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with _jdb() as conn: rows = conn.execute("SELECT * FROM async_jobs" + where + " ORDER BY created_at DESC LIMIT ?", (*params, limit)).fetchall()
    return {"jobs": [_format_job(dict(r)) for r in rows]}
def api_get_job(job_id: str, request: Request):
    return _format_job(_assert_job_access(_load_job(validate_job_id(job_id)), _wc()._user(request, need_csrf=False)))
def api_get_job_result(job_id: str, request: Request):
    row = _assert_job_access(_load_job(validate_job_id(job_id)), _wc()._user(request, need_csrf=False))
    st = row["status"]
    if st in {"queued", "booting", "running"}: _fail(409, "任务尚未完成 (status=" + st + ")")
    if st == "canceled": _fail(409, "任务已取消")
    if st == "failed" and not row["res_file"]: _fail(409, "任务执行失败，无结果文件: " + (row["error"] or "unknown"))
    res_path = (spool_dir() / row["res_file"]) if row["res_file"] else None
    if res_path is None or not res_path.is_file(): _fail(410, "结果文件已过期清理")
    hdrs = {"X-Cryo-Upstream-Status": str(row["upstream_status"] or 200)}
    if row["res_disposition"]: hdrs["Content-Disposition"] = row["res_disposition"]
    code, ctype = (200 if st == "succeeded" else int(row["upstream_status"] or 502)), (row["res_content_type"] or "application/octet-stream")
    cls = _FastAPIFileResponse if (_HAVE_FASTAPI and _FastAPIFileResponse is not None) else CompatFileResponse
    return cls(path=str(res_path), status_code=code, media_type=ctype, headers=hdrs)
def api_cancel_job(job_id: str, request: Request):
    user, jid = _wc()._user(request, need_csrf=True), validate_job_id(job_id)
    row = _assert_job_access(_load_job(jid), user)
    if row["status"] in TERMINAL_STATUSES: return {"status": row["status"], "job_id": jid}
    app_name, removed_from_q = row["app_name"], False
    with _LOCK:
        if (ev := _JOB_CANCEL_EVENTS.get(jid)) is not None: ev.set()
        if (q := _APP_QUEUES.get(app_name)) is not None and jid in q:
            q.remove(jid); removed_from_q = True
            _JOB_CANCEL_EVENTS.pop(jid, None); _ACTIVE_JOB_IDS.get(app_name, set()).discard(jid); _sync_active_count(app_name)
        conn = _INFLIGHT_CONNS.get(jid)
    if conn is not None: _close_conn(conn)
    if removed_from_q: _unlink(spool_dir() / (jid + ".req"))
    _update_job(jid, status="canceled", finished_at=time.time())
    return {"status": "canceled", "job_id": jid}
def shutdown_workers() -> None:
    with _LOCK:
        for ev in _JOB_CANCEL_EVENTS.values(): ev.set()
        for q in _APP_QUEUES.values(): q.clear()
        conns, workers = list(_INFLIGHT_CONNS.values()), list(_APP_WORKERS.values())
    for c in conns: _close_conn(c)
    for w in workers:
        if w.is_alive() and w is not threading.current_thread(): w.join(timeout=2)
def reset_gateway_state() -> None:
    with _LOCK:
        _APP_QUEUES.clear(); _APP_WORKERS.clear(); _ACTIVE_JOB_IDS.clear()
        _JOB_CANCEL_EVENTS.clear(); _INFLIGHT_CONNS.clear(); _COLD_STARTED_BY_GATEWAY.clear()
def register_routes(app) -> None:
    app.post("/api/jobs/{app_name}")(api_submit_job); app.get("/api/jobs")(api_list_jobs)
    app.get("/api/jobs/{job_id}")(api_get_job); app.get("/api/jobs/{job_id}/result")(api_get_job_result)
    app.post("/api/jobs/{job_id}/cancel")(api_cancel_job)
