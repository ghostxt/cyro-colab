# -*- coding: utf-8 -*-
"""模块 5：无头服务器上的 Google Drive 挂载（两阶段授权）。

`colab drivemount` 在需要首次授权时会打印授权链接，然后读 `/dev/tty`（拿不到就退回 stdin）。
服务器上的 Web 进程没有终端，直接把 stdin 接到管道并让子进程脱离控制终端，就能：
  1. 读到 `https://accounts.google.com/...` 授权链接，交给 Web 控制台展示；
  2. 用户在浏览器完成授权并点「继续」后，由 `go_event` 触发写入换行，挂载继续；
  3. 账号已授权过时 CLI 不打印链接、直接挂载完成，全自动零交互。
"""
from __future__ import annotations

import json, os, re, shutil, subprocess, threading, time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import colab_cli

AUTH_URL_RE = re.compile(r"https://accounts\.google\.com/[^\s\"']+")
_SECRET_KV_RE = re.compile(r'("(?:access_token|refresh_token|client_secret)"\s*:\s*")[^"]+(")')
MOUNTS: Dict[str, "DriveMount"] = {}
# 仅跳过交互式 colab drivemount 授权等待，绝不阻断全自动 rclone 无头挂载。
UNCONSENTED: set = set()
RCLONE_MOUNT_RETRIES = 2
RCLONE_RETRY_BACKOFF_S = 5
DEFAULT_RCLONE_REMOTES = ("cryo-gdrive", "gdrive")
_LOCK = threading.RLock()
_CACHED_QUOTA_PROJECT = ""
_OAUTH_HELPER = (
    "import json, os\n"
    "from colab_cli.common import state\n"
    "from colab_cli.auth import get_credentials\n"
    "from google.auth.transport.requests import Request\n"
    "sess = get_credentials(state.client_oauth_config, provider=state.auth_provider)\n"
    "creds = sess.credentials\n"
    "if creds.refresh_token or not creds.valid or not creds.token:\n"
    "    creds.refresh(Request())\n"
    "proj = os.environ.get('CRYO_GCP_QUOTA_PROJECT') or getattr(creds, 'quota_project_id', '') or ''\n"
    "if not proj:\n"
    "    r = sess.get('https://cloudresourcemanager.googleapis.com/v1/projects', timeout=15)\n"
    "    for p in (r.json().get('projects', []) if r.status_code == 200 else []):\n"
    "        pid = p.get('projectId', '')\n"
    "        if not pid or p.get('lifecycleState') != 'ACTIVE':\n"
    "            continue\n"
    "        chk = sess.get('https://www.googleapis.com/drive/v3/about?fields=storageQuota',\n"
    "                       headers={'X-Goog-User-Project': pid}, timeout=10)\n"
    "        if chk.status_code == 200:\n"
    "            proj = pid\n"
    "            break\n"
    "print('CRYO_OAUTH_JSON:' + json.dumps({'token': creds.token or '', 'project': proj}))\n"
)


class DriveMount:
    """单个应用的挂载子进程：后台读输出、抓授权链接、按需回写换行。"""

    def __init__(self, app_name: str):
        self.app_name, self.url, self.lines = app_name, "", []
        self.proc: Optional[subprocess.Popen] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        cmd = [colab_cli.colab_bin(), "drivemount", "-s", self.app_name]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, start_new_session=True)
        self.thread = threading.Thread(target=self._reader, name="cryo-drive-" + self.app_name, daemon=True)
        self.thread.start()

    def _reader(self) -> None:
        stream = self.proc.stdout if self.proc is not None else None
        if stream is None: return
        for line in stream:
            self.lines.append(line.rstrip("\n"))
            matched = AUTH_URL_RE.search(line)
            if matched and not self.url: self.url = matched.group(0)
        try: self.proc.wait(timeout=5)
        except Exception: pass

    def running(self) -> bool: return self.proc is not None and self.proc.poll() is None
    def rc(self) -> Optional[int]: return None if self.proc is None else self.proc.poll()
    def summary(self, limit: int = 600) -> str: return "\n".join(self.lines).strip()[-limit:]

    def send_enter(self) -> bool:
        """授权完成后放行 CLI 的 stdin 等待（写入换行并刷新）；子进程已退出时写失败返回 False。"""
        if self.proc is None or self.proc.stdin is None: return False
        try: self.proc.stdin.write("\n"); self.proc.stdin.flush(); return True
        except (OSError, ValueError): return False

    def stop(self) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None: return
        try: proc.terminate(); proc.wait(timeout=5)
        except Exception:
            try: proc.kill()
            except Exception: pass

def begin(app_name: str) -> DriveMount:
    with _LOCK:
        mount = MOUNTS.get(app_name)
        if mount is None or not mount.running():
            mount = DriveMount(app_name); mount.start(); MOUNTS[app_name] = mount
        return mount

def finish(app_name: str) -> None:
    with _LOCK: mount = MOUNTS.pop(app_name, None)
    if mount is not None: mount.stop()

def get(app_name: str) -> Optional[DriveMount]:
    with _LOCK: return MOUNTS.get(app_name)

def clear_all() -> None:
    with _LOCK: names = list(MOUNTS)
    for name in names: finish(name)

def verify_mounted(app_name: str) -> bool:
    """在远端确认 `/content/drive/MyDrive` 真实可见，避免 CLI 退出码与实际情况不一致。"""
    code, out = colab_cli.capture_colab(
        ["exec", "-s", app_name, "--timeout", "60"],
        input_text="import os; print('DRIVE_OK' if os.path.isdir('/content/drive/MyDrive') else 'DRIVE_MISSING')", timeout=120)
    return code == 0 and "DRIVE_OK" in out


def mount_phase(ctx, cfg: dict, app_name: str, ensure_running: Callable[[], None]) -> bool:
    """挂载阶段：优先无头 rclone 挂载；失败降级交互授权或无缓存流程（不中断启动）。"""
    log_fn = getattr(ctx, "log", print)

    def on_wait(url: str) -> None:
        ctx.drive_auth_url = url
        ctx.status, ctx.last_message = "waiting_drive_auth", "等待 Google Drive 授权"

    ok, detail = ensure_drive_mounted(app_name, int(cfg["drive_auth_wait_sec"]), on_wait, ctx.drive_go, log_fn=log_fn)
    ctx.drive_auth_url = ""
    ctx.status = "starting"
    if not ok:
        ctx.last_message = "Drive 未挂载，无缓存继续引导"
        log_fn("⚠️ Google Drive 未挂载，本次按无缓存流程继续: " + detail.replace("\n", " ")[:300])
        return False
    ensure_running()
    if not verify_mounted(app_name):
        ctx.last_message = "Drive 路径探测失败，无缓存继续引导"
        log_fn("⚠️ Google Drive 路径探测失败，本次按无缓存流程继续。")
        return False
    ctx.last_message = "Google Drive 已挂载"
    return True


def _colab_python() -> str:
    """从本机 `colab` 脚本首行 shebang 解析其所属 Python 解释器；非真实脚本时返回空串。"""
    try:
        bin_path = Path(colab_cli.colab_bin())
        if not bin_path.is_file(): return ""
        first = bin_path.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
    except OSError: return ""
    if first.startswith("#!"):
        parts = first[2:].strip().split()
        if parts:
            cand = Path(parts[-1] if parts[0].endswith("env") and len(parts) > 1 else parts[0])
            if cand.is_file(): return str(cand)
    sibling = bin_path.resolve().parent / "python3"
    return str(sibling) if sibling.is_file() else ""

def _resolve_drive_oauth() -> Tuple[str, str]:
    """复用 colab-cli 已授权的 OAuth2 凭据提取短期 access_token 与可用 GCP 配额项目。"""
    global _CACHED_QUOTA_PROJECT
    py = _colab_python()
    if not py: return "", ""
    env = dict(os.environ)
    if _CACHED_QUOTA_PROJECT and not env.get("CRYO_GCP_QUOTA_PROJECT"): env["CRYO_GCP_QUOTA_PROJECT"] = _CACHED_QUOTA_PROJECT
    try: proc = subprocess.run([py, "-c", _OAUTH_HELPER], capture_output=True, text=True, timeout=30, env=env)
    except Exception: return "", ""
    for line in (proc.stdout or "").splitlines():
        if line.startswith("CRYO_OAUTH_JSON:"):
            try:
                data = json.loads(line.split("CRYO_OAUTH_JSON:", 1)[1])
                token, project = str(data.get("token") or ""), str(data.get("project") or "")
                if project: _CACHED_QUOTA_PROJECT = project
                return token, project
            except Exception: return "", ""
    return "", ""


def _sanitize_mount_log(text: str, limit: int = 240) -> str:
    cleaned = _SECRET_KV_RE.sub(r"\1***\2", (text or "").strip()).replace("\n", " | ")
    return cleaned[-limit:]


def _valid_rclone_drive_entry(entry) -> bool:
    if not isinstance(entry, dict) or entry.get("type") != "drive" or not entry.get("token"):
        return False
    try:
        parsed = json.loads(str(entry["token"]))
        return isinstance(parsed, dict) and bool(parsed.get("access_token") or parsed.get("refresh_token"))
    except Exception:
        return False


def _resolve_rclone_remote(log_fn: Optional[Callable[[str], None]] = None) -> Optional[dict]:
    """从宿主机本机 rclone 配置读取带 refresh_token 的 Google Drive remote（不写日志、不落盘）。"""
    raw = os.environ.get("CRYO_RCLONE_REMOTE", "").strip()
    if raw.lower() in {"off", "none", "0", "false"}:
        return None
    rclone_bin = shutil.which("rclone")
    if not rclone_bin:
        return None
    try:
        proc = subprocess.run([rclone_bin, "config", "dump"], capture_output=True, text=True, timeout=15)
        cfg = json.loads(proc.stdout or "{}") if proc.returncode == 0 else {}
    except Exception:
        return None
    if not isinstance(cfg, dict):
        return None
    chosen = ""
    if raw:
        if _valid_rclone_drive_entry(cfg.get(raw)):
            chosen = raw
        elif log_fn:
            log_fn("⚠️ 宿主机 rclone 未找到有效的 drive remote [" + raw + "]，回退 colab-cli 短期令牌")
    else:
        for cand in DEFAULT_RCLONE_REMOTES:
            if _valid_rclone_drive_entry(cfg.get(cand)):
                chosen = cand; break
        if not chosen:
            drives = [k for k, v in cfg.items() if _valid_rclone_drive_entry(v)]
            if len(drives) == 1:
                chosen = drives[0]
    if not chosen:
        return None
    entry = cfg[chosen]
    return {
        "remote_name": chosen, "token": str(entry["token"]),
        "client_id": str(entry.get("client_id") or ""), "client_secret": str(entry.get("client_secret") or ""),
        "scope": str(entry.get("scope") or "drive"), "root_folder_id": str(entry.get("root_folder_id") or ""),
        "team_drive": str(entry.get("team_drive") or ""),
    }


def _build_rclone_mount_code(env_vars: Dict[str, str], extra_args: List[str]) -> str:
    """生成远端 Colab VM 内免 apt fuse3 冲突、挂载 /tmp/cryo-gdrive 并软链 /content/drive/MyDrive 的 Python 代码。"""
    env_items = ", ".join(f"{k}={v!r}" for k, v in env_vars.items())
    args_tail = ("".join(", " + repr(a) for a in extra_args)) if extra_args else ""
    return (
        "import os, pathlib, shutil, subprocess, time, urllib.request, zipfile\n"
        "mp, real_mp = '/content/drive/MyDrive', '/tmp/cryo-gdrive'\n"
        "if os.path.ismount(mp) or os.path.ismount('/content/drive') or (os.path.ismount(real_mp) and os.path.isdir(mp)):\n"
        "    print('RCLONE_MOUNT_OK')\n"
        "else:\n"
        "    if not (shutil.which('fusermount') or shutil.which('fusermount3')):\n"
        "        subprocess.run(['bash', '-c', '(apt-get update -qq || true) && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends fuse >/dev/null'], check=True)\n"
        "    if not shutil.which('rclone'):\n"
        "        zpath = '/tmp/rclone.zip'\n"
        "        for u in ('https://downloads.rclone.org/rclone-current-linux-amd64.zip', 'https://github.com/rclone/rclone/releases/latest/download/rclone-current-linux-amd64.zip'):\n"
        "            try: urllib.request.urlretrieve(u, zpath); break\n"
        "            except Exception:\n"
        "                if 'github.com' in u: raise\n"
        "        with zipfile.ZipFile(zpath) as zf:\n"
        "            entry = [n for n in zf.namelist() if n.endswith('/rclone')][0]\n"
        "            pathlib.Path('/usr/local/bin/rclone').write_bytes(zf.read(entry))\n"
        "        os.chmod('/usr/local/bin/rclone', 0o755); os.remove(zpath)\n"
        "    os.makedirs(real_mp, exist_ok=True); os.makedirs('/content/drive', exist_ok=True)\n"
        "    env = dict(os.environ, " + env_items + ")\n"
        "    if not os.path.ismount(real_mp):\n"
        "        subprocess.run(['rclone', 'mount', 'cryo:', real_mp, '--config', '/dev/null', '--daemon', '--drive-use-trash=false',\n"
        "                        '--log-file', '/tmp/rclone.log', '--log-level', 'NOTICE',\n"
        "                        '--contimeout', '30s', '--timeout', '60s', '--low-level-retries', '3', '--retries', '3'"
        + args_tail + "], env=env, check=True)\n"
        "    for _ in range(20):\n"
        "        if os.path.ismount(real_mp):\n"
        "            if os.path.islink(mp) or os.path.isfile(mp): os.unlink(mp)\n"
        "            elif os.path.isdir(mp): shutil.rmtree(mp)\n"
        "            os.symlink(real_mp, mp); print('RCLONE_MOUNT_OK'); break\n"
        "        time.sleep(1)\n"
    )


def _rclone_mount_code(token: str, project: str) -> str:
    """兼容回退路径：用 colab-cli 短期 access_token 生成远端 rclone 挂载脚本（不传 refresh_token）。"""
    token_json = json.dumps({"access_token": token, "token_type": "Bearer", "expiry": "2099-01-01T00:00:00Z"})
    env_vars = {"RCLONE_CONFIG_CRYO_TYPE": "drive", "RCLONE_CONFIG_CRYO_SCOPE": "drive.file", "RCLONE_CONFIG_CRYO_TOKEN": token_json}
    extra = ["--header", "X-Goog-User-Project: " + project] if project else []
    return _build_rclone_mount_code(env_vars, extra)


def _rclone_mount_code_from_remote(remote: dict) -> str:
    """用宿主机带 refresh_token 的 rclone remote 生成远端自动续期挂载脚本。"""
    env_vars = {"RCLONE_CONFIG_CRYO_TYPE": "drive", "RCLONE_CONFIG_CRYO_TOKEN": remote["token"],
                "RCLONE_CONFIG_CRYO_SCOPE": remote.get("scope") or "drive"}
    for key, env_k in (("client_id", "RCLONE_CONFIG_CRYO_CLIENT_ID"), ("client_secret", "RCLONE_CONFIG_CRYO_CLIENT_SECRET"),
                       ("root_folder_id", "RCLONE_CONFIG_CRYO_ROOT_FOLDER_ID"), ("team_drive", "RCLONE_CONFIG_CRYO_TEAM_DRIVE")):
        if remote.get(key):
            env_vars[env_k] = remote[key]
    return _build_rclone_mount_code(env_vars, [])


def try_rclone_mount(app_name: str, log_fn: Optional[Callable[[str], None]] = None) -> bool:
    """优先用宿主机可续期 rclone remote，回退 colab-cli OAuth 短期令牌；失败自动重试并记脱敏日志。"""
    emit = log_fn or (lambda _msg: None)
    remote = _resolve_rclone_remote(log_fn=emit)
    if remote:
        code_text = _rclone_mount_code_from_remote(remote)
        source_label = "宿主机 rclone remote [" + remote["remote_name"] + "]（支持自动续期）"
    else:
        token, project = _resolve_drive_oauth()
        if not token:
            emit("未检测到可用的宿主机 rclone remote 或 colab-cli OAuth 令牌，降级交互授权")
            return False
        code_text = _rclone_mount_code(token, project)
        source_label = "colab-cli 短期令牌（约 1h 过期，长跑建议在宿主机配置 rclone gdrive）"
    for attempt in range(1, RCLONE_MOUNT_RETRIES + 1):
        emit("尝试无头挂载 Google Drive（第 %d/%d 次，凭据源: %s）" % (attempt, RCLONE_MOUNT_RETRIES, source_label))
        rc, out = colab_cli.capture_colab(["exec", "-s", app_name, "--timeout", "180"], input_text=code_text, timeout=300)
        if rc == 0 and "RCLONE_MOUNT_OK" in out:
            UNCONSENTED.discard(app_name)
            emit("Google Drive 无头挂载成功")
            return True
        emit("无头挂载失败（第 %d/%d 次, rc=%s）: %s" % (attempt, RCLONE_MOUNT_RETRIES, rc, _sanitize_mount_log(out) or "无输出"))
        if attempt < RCLONE_MOUNT_RETRIES:
            time.sleep(RCLONE_RETRY_BACKOFF_S)
    return False


def ensure_drive_mounted(app_name: str, wait_sec: int,
                         on_wait: Optional[Callable[[str], None]] = None,
                         go_event: Optional[threading.Event] = None,
                         log_fn: Optional[Callable[[str], None]] = None) -> tuple:
    """先尝试无头 rclone 自动挂载（不被 UNCONSENTED 阻断）；失败再按 UNCONSENTED 决定是否走交互授权。"""
    if try_rclone_mount(app_name, log_fn=log_fn):
        return True, ""
    if app_name in UNCONSENTED:
        return False, "无头自动挂载失败且上次未完成交互授权，本次直接跳过；重新授权请执行 cryo-colab drive " + app_name
    wait_sec = max(0, int(wait_sec))
    mount = begin(app_name)
    deadline = time.time() + wait_sec
    try:
        while True:
            if mount.url and on_wait is not None:
                on_wait(mount.url)
            if mount.url and go_event is not None and go_event.is_set():
                go_event.clear(); mount.send_enter()
            if not mount.running():
                break
            if time.time() >= deadline:
                mount.stop()
                if mount.url: UNCONSENTED.add(app_name)
                return False, "等待 Google Drive 授权超时（" + str(wait_sec) + "s）"
            time.sleep(2)
        if mount.rc() == 0:
            UNCONSENTED.discard(app_name); return True, ""
        if mount.url: UNCONSENTED.add(app_name)
        return False, mount.summary()
    finally:
        finish(app_name)
