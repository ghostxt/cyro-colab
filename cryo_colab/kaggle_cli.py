# -*- coding: utf-8 -*-
"""Kaggle 免费层 CLI 适配、kernel-metadata 生成、容器入口脚本渲染与周配额本地账本。"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from . import config, user_store

_KAGGLE_SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS kaggle_sessions ("
    "  id INTEGER PRIMARY KEY AUTOINCREMENT, app_name TEXT NOT NULL, username TEXT NOT NULL,"
    "  gpu TEXT NOT NULL, kernel_ref TEXT NOT NULL DEFAULT '', started_at REAL NOT NULL,"
    "  updated_at REAL NOT NULL, ended_at REAL, hours_used REAL NOT NULL DEFAULT 0.0,"
    "  end_reason TEXT NOT NULL DEFAULT '');"
)
_STATUS_RE = re.compile(r'(?:KernelWorkerStatus\.|status\s+"?(?:KernelWorkerStatus\.)?)([A-Za-z]+)', re.IGNORECASE)


def kaggle_bin() -> str:
    """定位本机 kaggle 可执行文件（兼容 systemd 默认 PATH 缺失 ~/.local/bin 的场景）。"""
    home = Path.home()
    candidates = [
        (os.environ.get("CRYO_KAGGLE_BIN") or "").strip(),
        shutil.which("kaggle") or "",
        str(Path(sys.executable).resolve().parent / "kaggle"),
        str(home / ".local" / "bin" / "kaggle"),
        str(home / ".local" / "share" / "uv" / "tools" / "kaggle" / "bin" / "kaggle"),
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise RuntimeError("未找到 kaggle 可执行文件（已检查 PATH、当前虚拟环境与 ~/.local/bin/kaggle）；请在 VPS 执行 uv tool install kaggle --with six")


def resolve_kaggle_username() -> str:
    """解析 Kaggle 账号用户名（仅取 username 字段，绝不打印或透传 key）。"""
    env_user = (os.environ.get("KAGGLE_USERNAME") or "").strip()
    if env_user:
        return env_user
    cfg_dir = Path(os.environ.get("KAGGLE_CONFIG_DIR") or (Path.home() / ".kaggle")).expanduser()
    cred_file = cfg_dir / "kaggle.json"
    if cred_file.is_file():
        try:
            data = json.loads(cred_file.read_text(encoding="utf-8"))
            uname = str(data.get("username") or "").strip()
            if uname:
                return uname
        except Exception:
            pass
    raise RuntimeError("未检测到 Kaggle 用户名，请设置 KAGGLE_USERNAME 或在宿主机配置 ~/.kaggle/kaggle.json")


def default_kernel_slug(app_name: str) -> str:
    """将应用名转为合法 Kaggle kernel slug（小写字母/数字/连字符，6-50 字符）。"""
    core = re.sub(r"[^a-z0-9]+", "-", str(app_name or "app").lower()).strip("-")
    slug = ("cryo-" + (core or "app"))[:50].rstrip("-")
    return slug if len(slug) >= 6 else (slug + "-gpu")


def build_kernel_metadata(username: str, slug: str, cfg: dict) -> dict:
    """构建 Kaggle API kernel-metadata.json；免费层 GPU 固定映射到 NvidiaTeslaT4 (T4x2)。"""
    use_gpu = str(cfg.get("gpu") or "T4x2").upper() != "CPU"
    meta = {
        "id": username + "/" + slug,
        "title": slug,
        "code_file": "cryo_kaggle_entry.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": use_gpu,
        "enable_tpu": False,
        "enable_internet": True,
        "dataset_sources": list(cfg.get("kaggle_datasets") or []),
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": list(cfg.get("kaggle_models") or []),
    }
    if use_gpu:
        meta["machine_shape"] = "NvidiaTeslaT4"
    return meta


def render_entry_script(bridge_http_url: str, bridge_ws_url: str, app_name: str,
                        launch_token: str, ssh_pubkey: str, max_run_sec: int,
                        orphan_timeout_sec: int = 300) -> str:
    """生成在 Kaggle 容器内运行的自包含 Python 入口脚本（软链 /content + 回环 sshd + WSS 桥 + 失联自毁）。"""
    cfg_json = json.dumps({
        "http_url": bridge_http_url.rstrip("/") + "/api/kaggle/lease/" + app_name,
        "ws_url": bridge_ws_url.rstrip("/") + "/api/kaggle/bridge/" + app_name,
        "token": launch_token,
        "pubkey": ssh_pubkey.strip(),
        "max_run_sec": max(300, int(max_run_sec)),
        "orphan_timeout_sec": max(60, int(orphan_timeout_sec)),
    })
    return (
        "import base64, json, os, pathlib, secrets, select, socket, ssl, struct, subprocess, threading, time, urllib.error, urllib.parse, urllib.request\n"
        f"CFG = json.loads({cfg_json!r})\n"
        "STOP_FILE = pathlib.Path('/tmp/.cryo_stop')\n"
        "T0 = time.time()\n"
        "LAST_OK = [T0]\n"
        "def check_lease(diag='', fails=0):\n"
        "    hdrs = {'Authorization': 'Bearer ' + CFG['token'], 'Content-Type': 'application/json', 'User-Agent': 'CryoColab-Bridge/1.0'}\n"
        "    if diag: hdrs['X-Cryo-Diag'] = str(diag).replace('\\r', ' ').replace('\\n', ' ')[:200]\n"
        "    if fails: hdrs['X-Cryo-Bridge-Fails'] = str(int(fails))\n"
        "    req = urllib.request.Request(CFG['http_url'], data=b'{}', method='POST', headers=hdrs)\n"
        "    try:\n"
        "        with urllib.request.urlopen(req, timeout=15) as r:\n"
        "            if r.status == 200: LAST_OK[0] = time.time(); return 'ok'\n"
        "    except urllib.error.HTTPError as e:\n"
        "        body = ''\n"
        "        try: body = e.read(256).decode('utf-8', errors='ignore')\n"
        "        except Exception: pass\n"
        "        if e.code == 410 or (e.code == 403 and 'kaggle lease' in body.lower()): return 'revoked'\n"
        "    except Exception as e:\n"
        "        print('[cryo] lease err:', e, flush=True)\n"
        "    return 'err'\n"
        "print('[cryo] boot', flush=True)\n"
        "if check_lease('boot') == 'revoked':\n"
        "    print('LEASE_REVOKED', flush=True); os._exit(0)\n"
        "os.makedirs('/tmp/cryo-content', exist_ok=True)\n"
        "if not os.path.lexists('/content'): os.symlink('/tmp/cryo-content', '/content')\n"
        "if not os.path.exists('/usr/sbin/sshd'):\n"
        "    subprocess.run(['bash', '-c', '(apt-get update -qq || true) && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends openssh-server >/dev/null'], check=True)\n"
        "os.makedirs('/run/sshd', exist_ok=True); os.makedirs('/root/.ssh', mode=0o700, exist_ok=True); os.chmod('/root/.ssh', 0o700)\n"
        "subprocess.run(['usermod', '-p', '*', 'root'], capture_output=True)\n"
        "pathlib.Path('/root/.ssh/authorized_keys').write_text(CFG['pubkey'] + '\\n', encoding='utf-8')\n"
        "os.chmod('/root/.ssh/authorized_keys', 0o600)\n"
        "env_lines = [k + '=' + os.environ[k] for k in ('PATH', 'LD_LIBRARY_PATH', 'LIBRARY_PATH', 'CUDA_HOME', 'PYTHONPATH') if os.environ.get(k) and '\\n' not in os.environ[k]]\n"
        "pathlib.Path('/root/.ssh/environment').write_text('\\n'.join(env_lines) + '\\n', encoding='utf-8'); os.chmod('/root/.ssh/environment', 0o600)\n"
        "if not os.path.exists('/tmp/cryo_host_ed25519'):\n"
        "    subprocess.run(['ssh-keygen', '-t', 'ed25519', '-N', '', '-q', '-f', '/tmp/cryo_host_ed25519'], check=True)\n"
        "pathlib.Path('/tmp/cryo_sshd_config').write_text('ListenAddress 127.0.0.1\\nPort 2222\\nHostKey /tmp/cryo_host_ed25519\\nStrictModes no\\nPasswordAuthentication no\\nPermitRootLogin prohibit-password\\nPermitUserEnvironment yes\\nAllowTcpForwarding yes\\nAuthorizedKeysFile /root/.ssh/authorized_keys\\nPidFile /tmp/cryo_sshd.pid\\n', encoding='utf-8')\n"
        "subprocess.Popen(['/usr/sbin/sshd', '-D', '-f', '/tmp/cryo_sshd_config'])\n"
        "for _ in range(50):\n"
        "    try:\n"
        "        with socket.create_connection(('127.0.0.1', 2222), timeout=0.2): break\n"
        "    except OSError: time.sleep(0.2)\n"
        "else:\n"
        "    check_lease('sshd_listen_failed'); raise RuntimeError('sshd failed to listen on 127.0.0.1:2222')\n"
        "print('[cryo] sshd ready', flush=True); check_lease('sshd_ready')\n"
        "def watchdog():\n"
        "    while True:\n"
        "        time.sleep(30)\n"
        "        st = check_lease()\n"
        "        if STOP_FILE.exists() or st == 'revoked' or (time.time() - T0) >= CFG['max_run_sec'] or (time.time() - LAST_OK[0]) >= CFG['orphan_timeout_sec']:\n"
        "            STOP_FILE.touch(exist_ok=True); os._exit(0)\n"
        "threading.Thread(target=watchdog, daemon=True).start()\n"
        "def ws_send(sock, op, data):\n"
        "    m = secrets.token_bytes(4); n = len(data)\n"
        "    ext = bytes([0x80 | n]) if n < 126 else (struct.pack('!BH', 0xFE, n) if n < 65536 else struct.pack('!BQ', 0xFF, n))\n"
        "    pkt = bytes([0x80 | op]) + ext + m + bytes(b ^ m[i & 3] for i, b in enumerate(data))\n"
        "    sock.settimeout(30.0); sock.sendall(pkt)\n"
        "def ws_recv_exact(sock, n):\n"
        "    buf = bytearray()\n"
        "    while len(buf) < n:\n"
        "        chunk = sock.recv(n - len(buf))\n"
        "        if not chunk: raise EOFError()\n"
        "        buf.extend(chunk)\n"
        "    return bytes(buf)\n"
        "def ws_read_frame(sock):\n"
        "    sock.settimeout(0.05)\n"
        "    try: b0 = sock.recv(1)\n"
        "    except (socket.timeout, ssl.SSLWantReadError): return None, b''\n"
        "    if not b0: raise EOFError()\n"
        "    sock.settimeout(30.0); b1 = ws_recv_exact(sock, 1)[0]; op = b0[0] & 0x0F; ln = b1 & 0x7F\n"
        "    if ln == 126: ln = struct.unpack('!H', ws_recv_exact(sock, 2))[0]\n"
        "    elif ln == 127: ln = struct.unpack('!Q', ws_recv_exact(sock, 8))[0]\n"
        "    mask = ws_recv_exact(sock, 4) if (b1 & 0x80) else b''\n"
        "    pay = ws_recv_exact(sock, ln)\n"
        "    if mask: pay = bytes(b ^ mask[i & 3] for i, b in enumerate(pay))\n"
        "    return op, pay\n"
        "def bridge_once():\n"
        "    u = urllib.parse.urlparse(CFG['ws_url']); tls = u.scheme == 'wss'\n"
        "    raw = socket.create_connection((u.hostname, u.port or (443 if tls else 80)), timeout=20)\n"
        "    ws = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) if tls else raw\n"
        "    ws.settimeout(30.0); key = base64.b64encode(secrets.token_bytes(16)).decode()\n"
        "    req = f'GET {u.path or \"/\"} HTTP/1.1\\r\\nHost: {u.netloc}\\r\\nUser-Agent: CryoColab-Bridge/1.0\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\nSec-WebSocket-Key: {key}\\r\\nSec-WebSocket-Version: 13\\r\\nAuthorization: Bearer {CFG[\"token\"]}\\r\\n\\r\\n'\n"
        "    ws.sendall(req.encode()); resp = b''\n"
        "    while not resp.endswith(b'\\r\\n\\r\\n') and len(resp) < 4096:\n"
        "        c = ws.recv(1)\n"
        "        if not c: raise EOFError()\n"
        "        resp += c\n"
        "    if b' 101 ' not in resp.split(b'\\r\\n', 1)[0]: raise RuntimeError(resp[:120].decode(errors='ignore'))\n"
        "    LAST_OK[0] = time.time(); local = socket.create_connection(('127.0.0.1', 2222), timeout=10)\n"
        "    local.settimeout(30.0)\n"
        "    try:\n"
        "        while not STOP_FILE.exists():\n"
        "            rlist = [ws] if (tls and ws.pending() > 0) else select.select([ws, local], [], [], 1.0)[0]\n"
        "            if ws in rlist:\n"
        "                op, pay = ws_read_frame(ws)\n"
        "                if op is not None:\n"
        "                    LAST_OK[0] = time.time()\n"
        "                    if op == 8: break\n"
        "                    if op == 9: ws_send(ws, 10, pay)\n"
        "                    elif op in (0, 1, 2) and pay: local.sendall(pay)\n"
        "            if local in rlist:\n"
        "                d = local.recv(16384)\n"
        "                if not d: break\n"
        "                ws_send(ws, 2, d)\n"
        "    finally:\n"
        "        for s in (local, ws):\n"
        "            try: s.close()\n"
        "            except Exception: pass\n"
        "WS_FAILS = 0\n"
        "while not STOP_FILE.exists():\n"
        "    try:\n"
        "        bridge_once(); WS_FAILS = 0\n"
        "        if check_lease() == 'revoked': os._exit(0)\n"
        "        time.sleep(1)\n"
        "    except Exception as exc:\n"
        "        WS_FAILS += 1; msg = str(exc).splitlines()[0][:180]\n"
        "        print('[cryo] wss err:', msg, flush=True)\n"
        "        if check_lease('wss_err=' + msg, WS_FAILS) == 'revoked': os._exit(0)\n"
        "        time.sleep(4)\n"
    )


def push_kernel(app_name: str, cfg: dict, entry_code: str,
                on_output: Optional[Callable[[str], None]] = None) -> str:
    """将 kernel-metadata.json 与入口脚本推送至 Kaggle 后台执行，返回 `<username>/<slug>`。"""
    username = resolve_kaggle_username()
    slug = str(cfg.get("kaggle_kernel_slug") or "").strip() or default_kernel_slug(app_name)
    meta = build_kernel_metadata(username, slug, cfg)
    tmpdir = Path(tempfile.mkdtemp(prefix="cryo-kaggle-"))
    try:
        os.chmod(tmpdir, 0o700)
        (tmpdir / "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        (tmpdir / "cryo_kaggle_entry.py").write_text(entry_code, encoding="utf-8")
        env = dict(os.environ, HOME=str(Path.home()))
        proc = subprocess.run([kaggle_bin(), "kernels", "push", "-p", str(tmpdir)],
                              capture_output=True, text=True, timeout=120, env=env)
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if on_output and out:
            on_output(out)
        if proc.returncode != 0 or "kernel push error:" in out.lower():
            if "No module named 'six'" in out:
                raise RuntimeError("kaggle 缺少上游未声明依赖 six，请在宿主机执行: uv tool install --force kaggle --with six\n" + out[-300:])
            if "maximum batch gpu session count" in out.lower():
                raise RuntimeError("Kaggle 并发后台 GPU 会话已达上限(2)，请在 Kaggle 网页 Active Events 取消旧任务后重试: " + out[-300:])
            raise RuntimeError("kaggle kernels push 失败: " + out[-400:])
        return meta["id"]
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def kernel_status(kernel_ref: str, timeout: float = 30.0) -> str:
    """查询 Kaggle kernel 最新运行状态（queued / running / complete / error / unknown）。"""
    try:
        proc = subprocess.run([kaggle_bin(), "kernels", "status", kernel_ref], capture_output=True, text=True, timeout=timeout, env=dict(os.environ, HOME=str(Path.home())))
    except Exception: return "unknown"
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    matched = _STATUS_RE.search(out)
    return matched.group(1).lower() if matched else ("error" if proc.returncode != 0 else "unknown")

def kernel_output_tail(kernel_ref: str, limit: int = 500) -> str:
    """拉取 Kaggle kernel 日志尾部，供提前退出/报错时快速定位根因。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="cryo-klog-"))
    try:
        subprocess.run([kaggle_bin(), "kernels", "output", kernel_ref, "-p", str(tmpdir)], capture_output=True, text=True, timeout=25, env=dict(os.environ, HOME=str(Path.home())))
        for p in sorted(tmpdir.glob("*.log")):
            txt = p.read_text(encoding="utf-8", errors="ignore").strip()
            if txt: return txt[-limit:]
    except Exception: pass
    finally: shutil.rmtree(tmpdir, ignore_errors=True)
    return ""

def weekly_window_start(now: Optional[float] = None) -> float:
    dt = datetime.datetime.fromtimestamp(time.time() if now is None else float(now), tz=datetime.timezone.utc)
    return (dt - datetime.timedelta(days=(dt.weekday() - 5) % 7)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

def weekly_quota_limit() -> float:
    try: return max(1.0, float(os.environ.get("CRYO_KAGGLE_WEEKLY_HOURS") or 30.0))
    except (TypeError, ValueError): return 30.0

def begin_kaggle_session(app_name: str, username: str, gpu: str, kernel_ref: str = "", now: Optional[float] = None) -> int:
    ts = float(time.time() if now is None else now)
    with user_store._db() as conn:
        conn.executescript(_KAGGLE_SCHEMA_SQL)
        conn.execute("UPDATE kaggle_sessions SET ended_at=?, end_reason='superseded' WHERE app_name=? AND ended_at IS NULL", (ts, app_name))
        cur = conn.execute("INSERT INTO kaggle_sessions(app_name, username, gpu, kernel_ref, started_at, updated_at, hours_used) VALUES(?,?,?,?,?,?,0.0)",
                           (app_name, username or "cli", gpu, kernel_ref, ts, ts))
        return int(cur.lastrowid or 0)

def record_kaggle_hours(session_id: int, delta_hours: float, now: Optional[float] = None) -> None:
    if session_id <= 0 or delta_hours < 0: return
    ts = float(time.time() if now is None else now)
    with user_store._db() as conn:
        conn.executescript(_KAGGLE_SCHEMA_SQL)
        conn.execute("UPDATE kaggle_sessions SET hours_used=hours_used+?, updated_at=? WHERE id=? AND ended_at IS NULL", (float(delta_hours), ts, session_id))

def end_kaggle_session(session_id: int, reason: str = "stopped", now: Optional[float] = None) -> None:
    if session_id <= 0: return
    ts = float(time.time() if now is None else now)
    with user_store._db() as conn:
        conn.executescript(_KAGGLE_SCHEMA_SQL)
        conn.execute("UPDATE kaggle_sessions SET ended_at=?, updated_at=?, end_reason=? WHERE id=? AND ended_at IS NULL", (ts, ts, str(reason or "stopped")[:64], session_id))

def get_weekly_usage(now: Optional[float] = None) -> dict:
    ts = float(time.time() if now is None else now)
    win, limit = weekly_window_start(ts), weekly_quota_limit()
    with user_store._db() as conn:
        conn.executescript(_KAGGLE_SCHEMA_SQL)
        row = conn.execute("SELECT COALESCE(SUM(hours_used), 0.0) AS s FROM kaggle_sessions WHERE updated_at >= ?", (win,)).fetchone()
    used = float(row["s"] if row is not None else 0.0)
    return {"used_hours": round(used, 3), "limit_hours": round(limit, 2), "remaining_hours": round(max(0.0, limit - used), 3), "reset_epoch": win + 7 * 86400}


def status_summary(apps: Dict[str, dict], registry: dict, now: Optional[float] = None) -> dict:
    """聚合 Kaggle 免费层面板摘要（供 `/api/status` 顶层 `kaggle` 字段返回）。"""
    usage = get_weekly_usage(now=now)
    starting, running, active = 0, 0, []
    for name, cfg in (apps or {}).items():
        if not isinstance(cfg, dict) or (cfg.get("provider") or "colab") != "kaggle":
            continue
        ctx = registry.get(name)
        st = ctx.status if ctx is not None else "idle"
        if st in {"starting", "waiting_drive_auth"}:
            starting += 1
        elif st == "running":
            running += 1
            active.append(name)
    raw = (
        f"Kaggle Free Tier (T4x2 32GB)\n"
        f"Weekly tracked usage: {usage['used_hours']:.2f}h / {usage['limit_hours']:.1f}h "
        f"(remaining ~{usage['remaining_hours']:.2f}h)\n"
        f"Active Kaggle sessions: {', '.join(active) if active else 'none'}"
    )
    return {
        "weekly_used_h": usage["used_hours"],
        "weekly_limit_h": usage["limit_hours"],
        "weekly_remaining_h": usage["remaining_hours"],
        "hourly_burn_h": float(running),
        "starting_count": starting,
        "running_count": running,
        "active_sessions": active,
        "raw": raw,
    }
