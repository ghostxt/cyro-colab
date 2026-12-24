# -*- coding: utf-8 -*-
"""Kaggle 免费层反向 WSS 桥接、租约鉴权、OpenSSH ControlMaster 与实例生命周期管理。"""
from __future__ import annotations

import asyncio, contextlib, hmac, os, secrets, subprocess, tempfile, threading, time, urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple

from . import bootstrap_runner, config, kaggle_cli, remote_bootstrap
from .ssh_tunnel import port_free, ssh_identity

try:  # pragma: no cover - 取决于运行环境是否安装 Web 依赖
    from fastapi import Request, WebSocket
except ImportError:  # pragma: no cover
    Request = WebSocket = object  # type: ignore[assignment,misc]

LEASE_LOCK = threading.RLock()
LEASES: Dict[str, "KaggleLease"] = {}
BRIDGE_CONNECT_TIMEOUT_S, ORPHAN_TIMEOUT_S, MAX_TUNNEL_HEALS = 300, 300, 3


@dataclass
class KaggleLease:
    app_name: str
    token: str
    kernel_ref: str = ""
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    revoked: bool = False
    local_ssh_port: int = 0
    ctl_sock_path: Path = field(default_factory=lambda: (Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())) / ("cryo-kssh-" + secrets.token_hex(6) + ".sock"))
    ready_event: threading.Event = field(default_factory=threading.Event)
    last_diag: str = ""
    fatal_error: str = ""


def resolve_bridge_urls() -> Tuple[str, str]:
    """解析控制面公网回调地址，返回 (http_base, ws_base)。"""
    raw = (os.environ.get("CRYO_KAGGLE_BRIDGE_URL") or "").strip().rstrip("/")
    if not raw: raise RuntimeError("未配置 CRYO_KAGGLE_BRIDGE_URL（需填写控制面公网 HTTPS 地址供 Kaggle 容器反向回连）")
    parsed, allow_local = urllib.parse.urlparse(raw), os.environ.get("CRYO_ALLOW_LOCAL_BRIDGE") == "1"
    if parsed.scheme == "https" and parsed.hostname: ws_scheme = "wss"
    elif allow_local and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}: ws_scheme = "ws"
    else: raise RuntimeError("非法 CRYO_KAGGLE_BRIDGE_URL（须为 https:// 地址）: " + raw)
    return raw, ws_scheme + raw[len(parsed.scheme):]

def issue_lease(app_name: str, kernel_ref: str = "") -> KaggleLease:
    app_name = config.validate_app_name(app_name)
    lease = KaggleLease(app_name=app_name, token=secrets.token_urlsafe(32), kernel_ref=kernel_ref)
    with LEASE_LOCK:
        if (old := LEASES.get(app_name)) is not None: old.revoked = True; old.ready_event.set()
        LEASES[app_name] = lease
    return lease

def get_lease(app_name: str) -> Optional[KaggleLease]:
    with LEASE_LOCK: return LEASES.get(app_name)
def has_lease(app_name: str) -> bool: return get_lease(app_name) is not None
def revoke_lease(app_name: str) -> None:
    with LEASE_LOCK:
        if (lease := LEASES.get(app_name)) is not None:
            lease.revoked = True; lease.ready_event.set()
            with contextlib.suppress(OSError):
                lease.ctl_sock_path.unlink(missing_ok=True); lease.ctl_sock_path.with_suffix(".err").unlink(missing_ok=True)

def verify_lease_token(app_name: str, auth_header: str) -> KaggleLease:
    """常量时间校验一次性 launch_token；非法返回 403，已撤销返回 410。"""
    from . import web_console
    app_name, raw = config.validate_app_name(app_name), str(auth_header or "").strip()
    token, lease = (raw[7:].strip() if raw.lower().startswith("bearer ") else ""), get_lease(app_name)
    if lease is None or not token or not hmac.compare_digest(token, lease.token):
        raise web_console.HTTPException(status_code=403, detail="invalid kaggle lease token")
    if lease.revoked: raise web_console.HTTPException(status_code=410, detail="kaggle lease revoked")
    lease.last_seen = time.time(); return lease


def _ssh_base_opts(lease: KaggleLease) -> list:
    return ["-p", str(int(lease.local_ssh_port)), "-i", str(ssh_identity()), "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=15"]


def spawn_master_tunnel(app_name: str, cfg: dict, lease: KaggleLease) -> subprocess.Popen:
    """经由回环 WSS 桥建立 OpenSSH ControlMaster 与 127.0.0.1 端口转发。"""
    err_path = lease.ctl_sock_path.with_suffix(".err")
    with contextlib.suppress(OSError):
        lease.ctl_sock_path.unlink(missing_ok=True); err_path.unlink(missing_ok=True)
    forward = "127.0.0.1:%d:127.0.0.1:%d" % (int(cfg["local_port"]), int(cfg["remote_port"]))
    err_fh = err_path.open("wb")
    try:
        return subprocess.Popen(["ssh", "-M", "-S", str(lease.ctl_sock_path), "-N", "-L", forward, *_ssh_base_opts(lease),
                                 "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3", "root@127.0.0.1"], stderr=err_fh)
    finally:
        err_fh.close()


def ssh_python(lease: KaggleLease, code: str, timeout: float = 120.0) -> Tuple[int, str]:
    """复用 ControlMaster 在 Kaggle 容器内执行标准输入 Python 代码。"""
    cmd = ["ssh", "-S", str(lease.ctl_sock_path), *_ssh_base_opts(lease), "root@127.0.0.1", "python3", "-"]
    try:
        proc = subprocess.run(cmd, input=code, text=True, capture_output=True, timeout=timeout)
        return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()
    except subprocess.TimeoutExpired as exc:
        return 124, "[TIMEOUT] kaggle ssh_python >" + str(timeout) + "s: " + str(exc)
    except OSError as exc:
        return 127, "[ERROR] " + str(exc)


def _send_remote_stop(lease: KaggleLease) -> None:
    if not lease.local_ssh_port or not lease.ctl_sock_path.exists(): return
    stop_py = "import os, pathlib; pathlib.Path('/tmp/.cryo_stop').touch(); os.system('pkill -TERM -f cryo_kaggle_entry.py 2>/dev/null || true')\n"
    with contextlib.suppress(Exception): ssh_python(lease, stop_py, timeout=8.0)

def stop_kaggle_session(app_name: str, ctx=None) -> None:
    """优雅或强制销毁 Kaggle 会话：发送自毁信号、撤销租约并清理本地隧道。"""
    from . import session_manager
    app_name = config.validate_app_name(app_name)
    if ctx is None: ctx = session_manager.SESSION_REGISTRY.get(app_name)
    log = ctx.log if ctx is not None else print
    if ctx is not None: ctx.stop_event.set()
    lease = get_lease(app_name)
    if lease is not None: _send_remote_stop(lease); revoke_lease(app_name)
    if ctx is not None:
        session_manager.terminate_tunnel(ctx)
        if ctx.status != "error": ctx.status, ctx.last_message = "stopped", "实例已销毁"
        ctx.public_url, ctx.access_url, ctx.drive_auth_url, ctx.stage, ctx.cache_state, ctx.idle_auto_stop = "", "", "", "", "", False
    log("Kaggle 实例 [%s] 已发送自毁并撤销租约（0 CU）。" % app_name)


def _upload_and_run_bootstrap(ctx, app_name: str, cfg: dict, lease: KaggleLease, ensure_running) -> None:
    script = remote_bootstrap.generate_remote_bootstrap(app_name, cfg)
    upload_py = (
        f"import pathlib, subprocess\n"
        f"pathlib.Path('/content/bootstrap.sh').write_text({script!r}, encoding='utf-8')\n"
        f"print(subprocess.run(['bash', '-c', {bootstrap_runner.LAUNCH_BASH!r}], capture_output=True, text=True).stdout.strip())\n"
    )
    code, out = ssh_python(lease, upload_py, timeout=60.0)
    if code != 0 or ("BOOT_LAUNCHED" not in out and "BOOT_ALREADY" not in out):
        raise RuntimeError("Kaggle bootstrap 启动失败: " + out[-400:])
    budget = min(config.BOOTSTRAP_TIMEOUT_S, int(cfg["ready_timeout_sec"]) + 300)
    deadline = time.time() + budget
    while True:
        _, out = ssh_python(lease, remote_bootstrap.BOOT_PROBE, timeout=bootstrap_runner.PROBE_TIMEOUT_S)
        if "BOOT_OK" in out:
            ctx.stage = "ready"
            ctx.log("远端 Kaggle 服务就绪 (BOOT_OK)")
            return
        if "BOOT_FAILED" in out:
            raise RuntimeError("Kaggle bootstrap 失败: " + out.split("BOOT_FAILED", 1)[1][-1200:])
        if time.time() >= deadline:
            raise RuntimeError("Kaggle bootstrap 超时（%ss 内未就绪；阶段 %s）" % (budget, ctx.stage or "-"))
        stage, progress = bootstrap_runner._stage_of(out), bootstrap_runner._progress_of(out)
        if stage != ctx.stage:
            ctx.log("引导阶段: " + (ctx.stage or "-") + " -> " + (stage or "等待远端状态"))
        ctx.stage = stage
        ctx.last_message = "引导中: " + (stage or "等待远端状态") + ((" · " + progress) if progress else "")
        ensure_running(ctx, app_name)


def ensure_master_tunnel(ctx, app_name: str, cfg: dict, lease: KaggleLease) -> None:
    """确保 OpenSSH ControlMaster 存活；若 WSS 重连导致旧隧道退出则自动等待新端口并重建。"""
    from . import session_manager
    if ctx.tunnel is not None and ctx.tunnel.poll() is None and lease.ctl_sock_path.exists():
        return
    session_manager.terminate_tunnel(ctx)
    if not lease.local_ssh_port:
        lease.ready_event.wait(25.0)
    if lease.fatal_error: raise RuntimeError(lease.fatal_error)
    if lease.revoked or not lease.local_ssh_port:
        raise RuntimeError("Kaggle 租约已取消或桥接端口未就绪")
    ctx.tunnel = spawn_master_tunnel(app_name, cfg, lease)
    ctl_deadline = time.time() + 25.0
    while not lease.ctl_sock_path.exists():
        if ctx.tunnel.poll() is not None:
            err_p = lease.ctl_sock_path.with_suffix(".err")
            err_txt = err_p.read_text(encoding="utf-8", errors="ignore").strip()[-300:] if err_p.is_file() else ""
            raise RuntimeError("Kaggle ControlMaster SSH 建立失败 exit=%s%s" % (ctx.tunnel.returncode, (": " + err_txt) if err_txt else ""))
        if time.time() >= ctl_deadline: raise RuntimeError("Kaggle ControlMaster 控制套接字未就绪")
        time.sleep(0.3)

def _watchdog_loop(ctx, cfg: dict, lease: KaggleLease, k_sid: int, watchdog_probe_py: str) -> None:
    from . import session_manager
    max_hours = float(cfg.get("max_run_hours") or 4.0)
    idle_seconds, elapsed_h, failures, heals = 0.0, 0.0, 0, 0
    started = last = time.time()
    ctx.log("Kaggle 守护启动: 单次上限 %.2fh | 闲置断电 %sm" % (max_hours, cfg["idle_timeout_min"]))
    while not ctx.stop_event.wait(90) and not session_manager.STOP_ALL.is_set():
        if ctx.tunnel is not None and ctx.tunnel.poll() is not None:
            heals += 1
            if heals > MAX_TUNNEL_HEALS:
                ctx.log("Kaggle 反向隧道连续自愈 %s 次失败，结束守护。" % MAX_TUNNEL_HEALS); return
            try:
                ensure_master_tunnel(ctx, ctx.app_name, cfg, lease)
                ctx.log("Kaggle 反向隧道已重连（第 %s 次自愈）" % heals)
            except Exception as exc:
                ctx.log("Kaggle 隧道重连失败 %s/%s: %s" % (heals, MAX_TUNNEL_HEALS, exc)); continue
        session_manager.update_access_url(ctx, cfg)
        _, out = ssh_python(lease, watchdog_probe_py, timeout=90.0)
        if "GPU_UTIL:" not in out:
            failures += 1
            ctx.log("Kaggle 探针失败 %s/3: %s" % (failures, out[:160]))
            if failures >= 3: return
            continue
        failures, heals = 0, 0
        val_txt = (out.split("GPU_UTIL:", 1)[1].split() or ["0"])[0]
        try:
            util = int(float(val_txt))
        except ValueError:
            util = 0
        now = time.time()
        delta = max(0.0, now - last)
        last = now
        step_h = delta / 3600.0
        elapsed_h += step_h
        kaggle_cli.record_kaggle_hours(k_sid, step_h, now=now)
        auto_stop = cfg.get("idle_auto_stop", False) if ctx.idle_auto_stop is None else bool(ctx.idle_auto_stop)
        timeout_min = int(cfg["idle_timeout_min"]) if ctx.idle_timeout_min is None else max(1, int(ctx.idle_timeout_min))
        if not auto_stop:
            idle_seconds = 0.0
        elif now - started > min(180, timeout_min * 60):
            idle_seconds = idle_seconds + delta if (util < 1 and getattr(ctx, "active_jobs", 0) <= 0) else 0.0
        wk = kaggle_cli.get_weekly_usage(now=now)
        idle_txt = ("闲置 %sm/%sm" % (int(idle_seconds) // 60, timeout_min)) if auto_stop else "闲置关机已关"
        msg = "GPU %s%% | %s | 本次 %.2fh/%.1fh (周 %.1f/%.0fh)" % (util, idle_txt, elapsed_h, max_hours, wk["used_hours"], wk["limit_hours"])
        ctx.status, ctx.last_message = "running", msg
        if auto_stop and idle_seconds >= timeout_min * 60:
            ctx.end_reason = "idle_timeout"; ctx.log("闲置超时，触发 Kaggle 容器退出。"); return
        if elapsed_h >= max_hours:
            ctx.end_reason = "max_run_hours"; ctx.log("达到单次运行上限 %.2fh，触发 Kaggle 容器退出。" % max_hours); return


def run_kaggle_lifecycle(ctx, app_name: str, cfg: dict, ensure_running, watchdog_probe_py: str) -> None:
    """Kaggle 免费层完整启动链路：校验回调 -> push -> 等 WSS 回连 -> ControlMaster -> bootstrap -> 守护。"""
    from . import session_manager
    k_sid, lease = 0, None
    try:
        ensure_running(ctx, app_name)
        if not port_free(cfg["local_port"]):
            raise RuntimeError("本地端口 " + str(cfg["local_port"]) + " 已被占用")
        http_base, ws_base = resolve_bridge_urls()
        key_path = ssh_identity(); pub_path = key_path.with_suffix(".pub")
        pubkey = (pub_path.read_text(encoding="utf-8").strip() if pub_path.is_file() else
                  subprocess.run(["ssh-keygen", "-y", "-f", str(key_path)], capture_output=True, text=True, check=True).stdout.strip())
        lease = issue_lease(app_name)
        max_sec = int(float(cfg.get("max_run_hours") or 4.0) * 3600)
        entry = kaggle_cli.render_entry_script(http_base, ws_base, app_name, lease.token, pubkey, max_sec, ORPHAN_TIMEOUT_S)
        ctx.log("[1/4] 推送私有 Kaggle Notebook (GPU=%s, 0 CU)..." % cfg["gpu"])
        kernel_ref = kaggle_cli.push_kernel(app_name, cfg, entry, on_output=lambda s: ctx.log(s, echo=False))
        lease.kernel_ref = kernel_ref
        k_sid = kaggle_cli.begin_kaggle_session(app_name, ctx.started_by or "cli", cfg["gpu"], kernel_ref)
        ctx.log("[2/4] 等待 Kaggle 容器回连 WSS 桥接（最长 %ss，kernel=%s）" % (BRIDGE_CONNECT_TIMEOUT_S, kernel_ref))
        deadline = time.time() + BRIDGE_CONNECT_TIMEOUT_S
        next_poll = time.time() + 20
        while not lease.ready_event.wait(2.0):
            ensure_running(ctx, app_name)
            if time.time() >= deadline:
                raise RuntimeError("等待 Kaggle 容器反向回连超时（%ss）" % BRIDGE_CONNECT_TIMEOUT_S)
            if time.time() >= next_poll:
                next_poll = time.time() + 20
                kst = kaggle_cli.kernel_status(kernel_ref)
                ctx.last_message = "等待 Kaggle 容器就绪 (status=%s)" % kst
                if kst in {"error", "complete"}:
                    tail = kaggle_cli.kernel_output_tail(kernel_ref)
                    raise RuntimeError("Kaggle Kernel 提前结束 (status=%s): %s%s" % (kst, kernel_ref, ("\n" + tail) if tail else ""))
        if lease.fatal_error:
            raise RuntimeError(lease.fatal_error)
        if lease.revoked or not lease.local_ssh_port:
            raise RuntimeError("Kaggle 租约已取消或桥接端口未就绪")
        ctx.log("[3/4] 建立 OpenSSH ControlMaster 隧道与远端引导...")
        ensure_master_tunnel(ctx, app_name, cfg, lease)
        _upload_and_run_bootstrap(ctx, app_name, cfg, lease, ensure_running)
        ensure_master_tunnel(ctx, app_name, cfg, lease)
        ctx.status, ctx.last_message = "running", "Kaggle 免费服务运行中"
        session_manager.update_access_url(ctx, cfg)
        ctx.log("[4/4] Kaggle 隧道就绪（本地 127.0.0.1:%s -> 远端 %s）" % (cfg["local_port"], cfg["remote_port"]))
        _watchdog_loop(ctx, cfg, lease, k_sid, watchdog_probe_py)
    except (Exception, SystemExit) as exc:
        ctx.status, ctx.last_message = "error", session_manager._trim(str(exc))
        ctx.log("Kaggle 启动/运行失败 [%s]: %s" % (app_name, exc))
    finally:
        if k_sid > 0:
            kaggle_cli.end_kaggle_session(k_sid, ctx.end_reason or ctx.status or "stopped")
        stop_kaggle_session(app_name, ctx)
        with session_manager.SESSION_LOCK:
            if session_manager.SESSION_REGISTRY.get(app_name) is ctx:
                ctx.thread = None


def register_routes(app) -> None:
    """在 FastAPI 实例上挂载 Kaggle 租约校验与反向 WebSocket 隧道桥接路由。"""
    from . import auth_web, session_manager

    @app.post("/api/kaggle/lease/{app_name}")
    def api_kaggle_lease(app_name: str, request: Request):
        lease = verify_lease_token(app_name, auth_web._header(request, "authorization"))
        diag, fails_s = auth_web._header(request, "x-cryo-diag").strip()[:220], auth_web._header(request, "x-cryo-bridge-fails").strip()
        if diag and diag != lease.last_diag:
            lease.last_diag = diag
            if (ctx := session_manager.SESSION_REGISTRY.get(lease.app_name)) is not None: ctx.log("[Kaggle 容器回传] " + diag)
        if fails_s.isdigit() and int(fails_s) >= 3 and diag.startswith("wss_err=HTTP/1."):
            lease.fatal_error = "Kaggle 容器 HTTP 已连通，但 WSS 升级被反代拒绝 (%s)；请为反代配置 proxy_http_version 1.1、Upgrade 与 Connection \"upgrade\"" % diag[8:]
            lease.ready_event.set()
        return {"status": "ok"}

    if not hasattr(app, "websocket"): return

    @app.websocket("/api/kaggle/bridge/{app_name}")
    async def ws_kaggle_bridge(websocket: WebSocket, app_name: str):
        try: lease = verify_lease_token(app_name, websocket.headers.get("authorization", ""))
        except Exception as exc:
            await websocket.close(code=4410 if getattr(exc, "status_code", 403) == 410 else 4403); return
        await websocket.accept()
        accepted, holder = asyncio.Event(), {}
        async def _on_tcp(reader, writer):
            if accepted.is_set(): writer.close(); return
            holder["r"], holder["w"] = reader, writer; accepted.set()
        server = await asyncio.start_server(_on_tcp, "127.0.0.1", 0)
        my_port = int(server.sockets[0].getsockname()[1])
        lease.local_ssh_port = my_port; lease.ready_event.set()
        try:
            await asyncio.wait_for(accepted.wait(), timeout=60.0)
            reader, writer = holder["r"], holder["w"]
            async def tcp_to_ws():
                while not lease.revoked:
                    if not (data := await reader.read(16384)): break
                    await websocket.send_bytes(data)
            async def ws_to_tcp():
                while not lease.revoked:
                    if not (data := await websocket.receive_bytes()): break
                    writer.write(data); await writer.drain()
            _, pending = await asyncio.wait({asyncio.create_task(tcp_to_ws()), asyncio.create_task(ws_to_tcp())}, return_when=asyncio.FIRST_COMPLETED)
            for p in pending: p.cancel()
        except Exception: pass
        finally:
            if lease.local_ssh_port == my_port and not lease.revoked and not lease.fatal_error:
                lease.local_ssh_port = 0; lease.ready_event.clear()
            if "w" in holder:
                with contextlib.suppress(Exception): holder["w"].close()
            server.close()
            with contextlib.suppress(Exception): await server.wait_closed()
            with contextlib.suppress(Exception): await websocket.close()
