# -*- coding: utf-8 -*-
"""Google Colab Public API 建机适配层。

通过 `colab` 虚拟环境 Python 复用 `colab_cli.auth.get_credentials()`、`colab_cli.client.Client`
与 `colab_cli.state.StateStore`：
  1. 带 `X-Goog-User-Project` 调 `POST /v1beta/runtimes?runtimeId=<id>` 并轮询 Operation；
  2. 查 `/tun/m/assignments` 按 `url` 解析真实 `endpoint`（兜底从主机名提取），防默认模式被 prune；
  3. 用 `StateStore` 文件锁与 `0o600` 权限写入 `sessions.json`，后续 `exec`/`ssh`/隧道保持默认模式；
  4. 取消、解析失败或写盘失败时尽力 `DELETE /v1beta/runtimes/{id}` 防孤儿实例计费。
"""
from __future__ import annotations

import json, os, re, secrets, subprocess, threading, time, urllib.parse
from typing import Callable, Dict, Iterable, Mapping, Optional, Tuple

from . import colab_cli, config

PUBLIC_API_BASE = "https://colaboratory.googleapis.com/v1beta"
VALID_CREATE_BACKENDS = {"auto", "public_api", "legacy"}
RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}
RETRYABLE_REASONS = {"NO_RUNTIMES", "UNAVAILABLE", "DEADLINE_EXCEEDED"}
_JSON_PREFIX = "CRYO_PUBLIC_API_JSON:"
_SECRET_RE = re.compile(
    r'("(?:access_token|refresh_token|token|client_secret)"\s*:\s*")[^"]+(")'
    r"|(\b(?:Authorization|X-Colab-Runtime-Proxy-Token)\s*:\s*(?:Bearer\s+)?)[^\s\"',]+",
    re.IGNORECASE,
)


class _AbortedError(RuntimeError):
    """子进程执行期间收到外部停止信号。"""


def resolve_create_backend(environ: Optional[Mapping[str, str]] = None) -> Tuple[str, str]:
    """解析建机后端与配额项目：`auto` 在设置 `CRYO_GCP_QUOTA_PROJECT` 时启用 Public API。"""
    env = os.environ if environ is None else environ
    mode = str(env.get("CRYO_COLAB_CREATE_BACKEND") or "auto").strip().lower()
    if mode not in VALID_CREATE_BACKENDS:
        raise ValueError("不支持的 CRYO_COLAB_CREATE_BACKEND=" + repr(mode) + "，可选: auto, public_api, legacy")
    project = str(env.get("CRYO_GCP_QUOTA_PROJECT") or "").strip()
    if mode == "legacy":
        return "legacy", project
    if mode == "public_api":
        if not project:
            raise ValueError("CRYO_COLAB_CREATE_BACKEND=public_api 必须设置 CRYO_GCP_QUOTA_PROJECT")
        return "public_api", project
    return ("public_api", project) if project else ("legacy", "")


def make_runtime_id(app_name: str) -> str:
    """将应用名规范化为满足 RFC-1035 的唯一 runtimeId（小写字母开头，[a-z0-9-]，总长 <= 63）。"""
    slug = re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9-]+", "-", (app_name or "app").lower()).strip("-")) or "app"
    slug = slug[:48].rstrip("-") or "app"
    return "cryo-%s-%s" % (slug, secrets.token_hex(4))


def extract_endpoint_from_url(url: str) -> str:
    """兜底解析：从 `https://8080-<endpoint>-<shard>....` 的主机名提取真实 endpoint。"""
    host = (urllib.parse.urlparse(str(url or "").strip()).hostname or "").lower()
    if "." not in host:
        return ""
    matched = re.fullmatch(r"8080-([a-z0-9-]+)-[a-z]", host.split(".", 1)[0])
    return matched.group(1) if matched else ""


def sanitize_text(text: str, limit: int = 360) -> str:
    """脱敏日志或错误信息中的令牌与 Authorization 头。"""
    cleaned = _SECRET_RE.sub(lambda m: (m.group(1) + "***" + m.group(2)) if m.group(1) else ((m.group(3) or "") + "***"),
                             str(text or "").strip())
    return cleaned if len(cleaned) <= limit else cleaned[:limit]


def is_retryable_error(http_status: int, reasons: Iterable[str], message: str = "") -> bool:
    """根据 HTTP 状态码与 error.details[].reason 判断是否可按退避策略重试。"""
    reason_set = {str(r).strip().upper() for r in (reasons or []) if str(r).strip()}
    return bool(reason_set & RETRYABLE_REASONS) or (int(http_status or 0) in RETRYABLE_HTTP_STATUSES) or colab_cli.is_backend_unavailable(message)


_HELPER_SCRIPT = r"""
import json, re, sys, time, urllib.parse
from colab_cli.state import SessionState, StateStore

BASE, PREFIX = "https://colaboratory.googleapis.com/v1beta", "CRYO_PUBLIC_API_JSON:"
def emit(obj): print(PREFIX + json.dumps(obj, ensure_ascii=False), flush=True)
def extract_err(d, fb=""):
    e = d.get("error") if isinstance(d, dict) else None
    if not isinstance(e, dict): return [], fb
    return [str(x["reason"]) for x in (e.get("details") or []) if isinstance(x, dict) and x.get("reason")], str(e.get("message") or fb)
def op_url(n):
    n = str(n or "").strip()
    if n.startswith(("http://", "https://")): return n
    if n.startswith("v1beta/"): return "https://colaboratory.googleapis.com/" + n
    return (BASE + "/" + n) if n.startswith("operations/") else (BASE + "/operations/" + n.lstrip("/"))
def extract_ep(u):
    h = (urllib.parse.urlparse(str(u or "").strip()).hostname or "").lower()
    m = re.fullmatch(r"8080-([a-z0-9-]+)-[a-z]", h.split(".", 1)[0]) if "." in h else None
    return m.group(1) if m else ""
def cleanup(sess, hdrs, rid):
    try: sess.delete(BASE + "/runtimes/" + urllib.parse.quote(rid, safe=""), headers=hdrs, timeout=30)
    except Exception: pass
def jbody(r):
    try: return r.json()
    except Exception: return {}

def run():
    req = json.loads(sys.stdin.read() or "{}")
    act = req.get("action", "create")
    if act == "remove_local":
        StateStore().remove(str(req["app_name"]))
        emit({"ok": True}); return
    from colab_cli.auth import get_credentials
    from colab_cli.client import Client, Prod
    from colab_cli.common import state
    sess = get_credentials(state.client_oauth_config, provider=state.auth_provider)
    hdrs = {"X-Goog-User-Project": str(req["quota_project"]), "Accept": "application/json"}
    rid = str(req["runtime_id"])
    if act == "delete":
        r = sess.delete(BASE + "/runtimes/" + urllib.parse.quote(rid, safe=""), headers=hdrs, timeout=max(5.0, float(req.get("timeout", 60.0))))
        emit({"ok": bool(r.ok or r.status_code == 404), "http_status": r.status_code, "message": "HTTP " + str(r.status_code) if (r.ok or r.status_code == 404) else r.text[:300]})
        return
    app_name, gpu = str(req["app_name"]), str(req["gpu"])
    poll_iv = max(0.01, float(req.get("poll_interval", 2.0)))
    assign_delays = [float(x) for x in req.get("assign_delays", [1.0, 2.0])]
    timeout = max(5.0, float(req.get("timeout", 240.0)))
    deadline = time.monotonic() + timeout
    body = {"runtimeSpec": {"variant": "VARIANT_GPU", "accelerator": gpu, "shape": "SHAPE_STANDARD"}}
    r = sess.post(BASE + "/runtimes?runtimeId=" + urllib.parse.quote(rid, safe=""), headers=hdrs, json=body, timeout=min(60.0, timeout))
    data = jbody(r)
    if not r.ok:
        rs, msg = extract_err(data, r.text[:300])
        emit({"ok": False, "http_status": r.status_code, "reasons": rs, "message": msg, "runtime_id": rid}); return
    op = data if isinstance(data, dict) else {}
    op_name = op.get("name") or ""
    while not op.get("done"):
        if not op_name:
            emit({"ok": False, "http_status": 502, "reasons": [], "message": "Public API 未返回 operation name", "runtime_id": rid}); return
        if time.monotonic() >= deadline:
            cleanup(sess, hdrs, rid)
            emit({"ok": False, "http_status": 504, "reasons": ["DEADLINE_EXCEEDED"], "message": "等待 runtime operation 超时", "runtime_id": rid}); return
        time.sleep(min(poll_iv, max(0.01, deadline - time.monotonic())))
        ro = sess.get(op_url(op_name), headers=hdrs, timeout=30)
        op = jbody(ro)
        if not ro.ok:
            rs, msg = extract_err(op, ro.text[:300])
            emit({"ok": False, "http_status": ro.status_code, "reasons": rs, "message": msg, "runtime_id": rid}); return
    if op.get("error"):
        rs, msg = extract_err(op, "operation failed")
        emit({"ok": False, "http_status": 200, "reasons": rs, "message": msg, "runtime_id": rid}); return
    conn = ((op.get("response") or {}).get("connectionInfo")) or {}
    token, url, exp = str(conn.get("token") or ""), str(conn.get("url") or ""), conn.get("expireTime") or None
    if not token or not url:
        cleanup(sess, hdrs, rid)
        emit({"ok": False, "http_status": 502, "reasons": [], "message": "connectionInfo 缺少 token 或 url", "runtime_id": rid}); return
    norm_url, client, ep, ep_src = url.rstrip("/"), Client(Prod(), sess), "", ""
    for idx in range(len(assign_delays) + 1):
        try:
            for item in (client.list_assignments() or []):
                iu = str(getattr(getattr(item, "runtime_proxy_info", None), "url", "") or "").rstrip("/")
                if iu and iu == norm_url:
                    ep, ep_src = str(getattr(item, "endpoint", "") or ""), "assignments"; break
        except Exception: pass
        if ep: break
        if idx < len(assign_delays): time.sleep(assign_delays[idx])
    if not ep:
        ep = extract_ep(url)
        if ep: ep_src = "url_fallback"
    if not ep:
        cleanup(sess, hdrs, rid)
        emit({"ok": False, "http_status": 502, "reasons": [], "message": "无法解析真实 endpoint，已回收 runtime", "runtime_id": rid}); return
    try:
        StateStore().add(SessionState(name=app_name, token=token, url=url, endpoint=ep, token_expires_at=exp,
                                      variant="GPU", accelerator=gpu, machine_shape="STANDARD"))
    except Exception as exc:
        cleanup(sess, hdrs, rid)
        emit({"ok": False, "http_status": 500, "reasons": [], "message": "写入 sessions.json 失败: " + str(exc), "runtime_id": rid}); return
    emit({"ok": True, "runtime_id": rid, "endpoint": ep, "endpoint_source": ep_src, "url": url, "expire_time": str(exp or ""), "accelerator": gpu})

try: run()
except Exception as exc: emit({"ok": False, "http_status": 500, "reasons": [], "message": type(exc).__name__ + ": " + str(exc)})
"""
_CREATE_HELPER = _HELPER_SCRIPT


def _parse_helper_stdout(stdout: str) -> dict:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(_JSON_PREFIX):
            try:
                parsed = json.loads(line[len(_JSON_PREFIX) :])
                if isinstance(parsed, dict): return parsed
            except json.JSONDecodeError:
                pass
    return {}


def _run_helper(script: str, payload: dict, timeout: float, abort: Optional[threading.Event] = None) -> dict:
    py = colab_cli.colab_python()
    if not py:
        raise RuntimeError("无法定位 colab 虚拟环境 Python 解释器，确认 which colab 指向有效脚本")
    proc = subprocess.Popen([py, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, errors="replace")
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(payload)); proc.stdin.close()
    deadline = time.monotonic() + timeout
    while proc.poll() is None:
        if abort is not None and abort.is_set():
            proc.kill(); proc.wait()
            raise _AbortedError("命令已取消（收到停止请求）")
        if time.monotonic() >= deadline:
            proc.kill(); proc.wait()
            return {"ok": False, "http_status": 504, "reasons": ["DEADLINE_EXCEEDED"], "message": "Public API 建机超时"}
        time.sleep(0.2)
    stdout = proc.stdout.read() if proc.stdout else ""
    stderr = proc.stderr.read() if proc.stderr else ""
    parsed = _parse_helper_stdout(stdout)
    return parsed if parsed else {"ok": False, "http_status": 500, "reasons": [],
                                  "message": sanitize_text(stderr or stdout or ("helper exit=" + str(proc.returncode)))}


def _emit_log(on_output: Optional[Callable[[str], None]], line: str) -> None:
    print(line, flush=True)
    if on_output is not None:
        on_output(line + "\n")


def create_runtime(
    app_name: str, gpu: str, quota_project: str, *, timeout: float = 300.0,
    retries: int = 2, backoff: tuple = (15, 30, 45),
    abort: Optional[threading.Event] = None, on_output: Optional[Callable[[str], None]] = None,
) -> Dict[str, str]:
    """通过 Colab Public API 创建 GPU runtime 并写入 `sessions.json`，返回非敏感元数据。"""
    app_name = config.validate_app_name(app_name)
    gpu_val = config.normalize_gpu(gpu, provider="colab")
    project = str(quota_project or "").strip()
    if not project:
        raise ValueError("缺少 GCP 配额项目 ID (CRYO_GCP_QUOTA_PROJECT)")
    attempt = 0
    while True:
        attempt += 1
        rid = make_runtime_id(app_name)
        _emit_log(on_output, "[public-api] 创建 %s runtime (%s)..." % (gpu_val, rid))
        payload = {"action": "create", "app_name": app_name, "runtime_id": rid, "gpu": gpu_val,
                   "quota_project": project, "timeout": max(30.0, float(timeout) - 10.0)}
        try:
            res = _run_helper(_HELPER_SCRIPT, payload, timeout=timeout, abort=abort)
        except _AbortedError:
            delete_runtime(rid, project, timeout=60.0)
            raise RuntimeError("Public API 建机已取消（收到停止请求）")
        if res.get("ok"):
            if res.get("endpoint_source") == "url_fallback":
                _emit_log(on_output, "[public-api] 警告: /tun/m/assignments 未命中，已从 URL 主机名兜底解析 endpoint")
            _emit_log(on_output, "[public-api] 就绪: endpoint=%s" % res.get("endpoint", ""))
            return {"runtime_id": str(res.get("runtime_id") or rid), "endpoint": str(res.get("endpoint") or ""),
                    "url": str(res.get("url") or ""), "expire_time": str(res.get("expire_time") or ""),
                    "accelerator": str(res.get("accelerator") or gpu_val)}
        status = int(res.get("http_status") or 0)
        reasons = [str(r) for r in (res.get("reasons") or []) if r]
        msg = sanitize_text(str(res.get("message") or "unknown error"))
        tag = ",".join(reasons) if reasons else ("HTTP " + str(status) if status else "ERROR")
        err_text = "Public API 建机失败 [%s]: %s" % (tag, msg)
        if attempt > retries or not is_retryable_error(status, reasons, msg):
            raise RuntimeError(err_text)
        delay = backoff[min(attempt - 1, len(backoff) - 1)] if backoff else 0
        _emit_log(on_output, "%s，%ss 后重试 (%s/%s)" % (err_text[:140], delay, attempt, retries))
        if abort is not None:
            if abort.wait(delay): raise RuntimeError("Public API 建机已取消（收到停止请求）")
        elif delay:
            time.sleep(delay)


def delete_runtime(runtime_id: str, quota_project: str, *, timeout: float = 60.0) -> Tuple[bool, str]:
    """按 runtimeId 调用 `DELETE /v1beta/runtimes/{id}` 释放实例（404 视为已释放）。"""
    rid, project = str(runtime_id or "").strip(), str(quota_project or "").strip()
    if not rid or not project:
        return False, "缺少 runtime_id 或 quota_project"
    try:
        res = _run_helper(_HELPER_SCRIPT, {"action": "delete", "runtime_id": rid, "quota_project": project, "timeout": timeout}, timeout=timeout)
    except Exception as exc:
        return False, sanitize_text(str(exc))
    status, msg = res.get("http_status"), str(res.get("message") or "").strip()
    detail = ("HTTP %s: %s" % (status, msg)) if (status and msg and str(status) not in msg) else (msg or ("HTTP " + str(status or "")))
    return bool(res.get("ok")), sanitize_text(detail)


def remove_local_session(app_name: str, *, timeout: float = 30.0) -> bool:
    """从 `colab-cli` 本地 `sessions.json` 移除指定会话条目。"""
    try:
        return bool(_run_helper(_HELPER_SCRIPT, {"action": "remove_local", "app_name": app_name}, timeout=timeout).get("ok"))
    except Exception:
        return False


def try_stop_via_public_api(session_name: str, runtime_id: str, log_fn: Callable[[str], None]) -> bool:
    """启用 `CRYO_COLAB_DELETE_VIA_PUBLIC_API=1` 且具备 runtime_id 时通过 Public API 删除并清本地记录。"""
    if str(os.environ.get("CRYO_COLAB_DELETE_VIA_PUBLIC_API") or "").strip().lower() not in {"1", "true", "yes"}:
        return False
    project = str(os.environ.get("CRYO_GCP_QUOTA_PROJECT") or "").strip()
    if not runtime_id or not project:
        return False
    ok, detail = delete_runtime(runtime_id, project, timeout=60.0)
    remove_local_session(session_name)
    colab_cli.invalidate_snapshots()
    if not ok:
        log_fn("Public API delete_runtime 返回失败: %s，回退 colab stop" % detail[:200])
    return ok
