# -*- coding: utf-8 -*-
"""模块 5：无头服务器上的 Google Drive 挂载（两阶段授权）。

`colab drivemount` 在需要首次授权时会打印授权链接，然后读 `/dev/tty`（拿不到就退回 stdin）。
服务器上的 Web 进程没有终端，直接把 stdin 接到管道并让子进程脱离控制终端，就能：
  1. 读到 `https://accounts.google.com/...` 授权链接，交给 Web 控制台展示；
  2. 用户在浏览器完成授权并点「继续」后，由 `go_event` 触发写入换行，挂载继续；
  3. 账号已授权过时 CLI 不打印链接、直接挂载完成，全自动零交互。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import colab_cli

AUTH_URL_RE = re.compile(r"https://accounts\.google\.com/[^\s\"']+")
MOUNTS: Dict[str, "DriveMount"] = {}
# 上一次已拿到授权链接但未完成的会话：后续启动只等很短时间，避免每次冷启动白等几分钟。
UNCONSENTED: set = set()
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
        self.app_name = app_name
        self.proc: Optional[subprocess.Popen] = None
        self.thread: Optional[threading.Thread] = None
        self.url = ""
        self.lines: List[str] = []

    def start(self) -> None:
        cmd = [colab_cli.colab_bin(), "drivemount", "-s", self.app_name]
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, start_new_session=True)
        self.thread = threading.Thread(target=self._reader, name="cryo-drive-" + self.app_name, daemon=True)
        self.thread.start()

    def _reader(self) -> None:
        stream = self.proc.stdout if self.proc is not None else None
        if stream is None:
            return
        for line in stream:
            self.lines.append(line.rstrip("\n"))
            matched = AUTH_URL_RE.search(line)
            if matched and not self.url:
                self.url = matched.group(0)
        try:
            self.proc.wait(timeout=5)
        except Exception:
            pass

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def rc(self) -> Optional[int]:
        return None if self.proc is None else self.proc.poll()

    def send_enter(self) -> bool:
        """授权完成后放行 CLI 的 stdin 等待（写入换行并刷新）；子进程已退出时写失败返回 False。"""
        if self.proc is None or self.proc.stdin is None:
            return False
        try:
            self.proc.stdin.write("\n")
            self.proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def summary(self, limit: int = 600) -> str:
        text = "\n".join(self.lines).strip()
        return text[-limit:]

    def stop(self) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def begin(app_name: str) -> DriveMount:
    with _LOCK:
        mount = MOUNTS.get(app_name)
        if mount is None or not mount.running():
            mount = DriveMount(app_name)
            mount.start()
            MOUNTS[app_name] = mount
        return mount


def finish(app_name: str) -> None:
    with _LOCK:
        mount = MOUNTS.pop(app_name, None)
    if mount is not None:
        mount.stop()


def get(app_name: str) -> Optional[DriveMount]:
    with _LOCK:
        return MOUNTS.get(app_name)


def clear_all() -> None:
    with _LOCK:
        names = list(MOUNTS)
    for name in names:
        finish(name)


def verify_mounted(app_name: str) -> bool:
    """在远端确认 `/content/drive/MyDrive` 真实可见，避免 CLI 退出码与实际情况不一致。"""
    code, out = colab_cli.capture_colab(
        ["exec", "-s", app_name, "--timeout", "60"],
        input_text="import os; print('DRIVE_OK' if os.path.isdir('/content/drive/MyDrive') else 'DRIVE_MISSING')",
        timeout=120)
    return code == 0 and "DRIVE_OK" in out


def mount_phase(ctx, cfg: dict, app_name: str, ensure_running: Callable[[], None]) -> bool:
    """挂载阶段：授权链接交给调用方展示，失败或超时只降级为无缓存流程（不中断启动）。"""
    def on_wait(url: str) -> None:
        ctx.drive_auth_url = url
        ctx.status, ctx.last_message = "waiting_drive_auth", "等待 Google Drive 授权"

    ok, detail = ensure_drive_mounted(app_name, int(cfg["drive_auth_wait_sec"]), on_wait, ctx.drive_go)
    ctx.drive_auth_url = ""
    ctx.status = "starting"
    if not ok:
        ctx.last_message = "Drive 未挂载，无缓存继续引导"
        print("⚠️ Google Drive 未挂载，本次按无缓存流程继续: " + detail.replace("\n", " ")[:300])
        return False
    ensure_running()
    if not verify_mounted(app_name):
        ctx.last_message = "Drive 路径探测失败，无缓存继续引导"
        print("⚠️ Google Drive 路径探测失败，本次按无缓存流程继续。")
        return False
    ctx.last_message = "Google Drive 已挂载"
    return True


def _colab_python() -> str:
    """从本机 `colab` 脚本首行 shebang 解析其所属 Python 解释器；非真实脚本时返回空串。"""
    try:
        bin_path = Path(colab_cli.colab_bin())
        if not bin_path.is_file():
            return ""
        first = bin_path.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
    except OSError:
        return ""
    if first.startswith("#!"):
        parts = first[2:].strip().split()
        if parts:
            candidate = Path(parts[-1] if parts[0].endswith("env") and len(parts) > 1 else parts[0])
            if candidate.is_file():
                return str(candidate)
    sibling = bin_path.resolve().parent / "python3"
    return str(sibling) if sibling.is_file() else ""


def _resolve_drive_oauth() -> Tuple[str, str]:
    """复用 colab-cli 已授权的 OAuth2 凭据提取短期 access_token 与可用 GCP 配额项目。"""
    global _CACHED_QUOTA_PROJECT
    py = _colab_python()
    if not py:
        return "", ""
    env = dict(os.environ)
    if _CACHED_QUOTA_PROJECT and not env.get("CRYO_GCP_QUOTA_PROJECT"):
        env["CRYO_GCP_QUOTA_PROJECT"] = _CACHED_QUOTA_PROJECT
    try:
        proc = subprocess.run([py, "-c", _OAUTH_HELPER], capture_output=True, text=True, timeout=30, env=env)
    except Exception:
        return "", ""
    for line in (proc.stdout or "").splitlines():
        if line.startswith("CRYO_OAUTH_JSON:"):
            try:
                data = json.loads(line.split("CRYO_OAUTH_JSON:", 1)[1])
                token = str(data.get("token") or "")
                project = str(data.get("project") or "")
                if project:
                    _CACHED_QUOTA_PROJECT = project
                return token, project
            except Exception:
                return "", ""
    return "", ""


def _rclone_mount_code(token: str, project: str) -> str:
    """生成在远端 Colab VM 内以 rclone 无头挂载 `/content/drive/MyDrive` 的 Python 代码。"""
    token_json = json.dumps({"access_token": token, "token_type": "Bearer", "expiry": "2099-01-01T00:00:00Z"})
    header_arg = (", '--header', " + repr("X-Goog-User-Project: " + project)) if project else ""
    return (
        "import os, subprocess, time\n"
        "mp = '/content/drive/MyDrive'\n"
        "if os.path.ismount(mp):\n"
        "    print('RCLONE_MOUNT_OK')\n"
        "else:\n"
        "    os.makedirs(mp, exist_ok=True)\n"
        "    subprocess.run(['bash', '-c', 'command -v rclone >/dev/null && command -v fusermount3 >/dev/null || '\n"
        "                    '(apt-get update -qq && apt-get install -y -qq rclone fuse3 >/dev/null)'], check=True)\n"
        "    env = dict(os.environ, RCLONE_CONFIG_CRYO_TYPE='drive', RCLONE_CONFIG_CRYO_SCOPE='drive.file',\n"
        "               RCLONE_CONFIG_CRYO_TOKEN=" + repr(token_json) + ")\n"
        "    subprocess.run(['rclone', 'mount', 'cryo:', mp, '--daemon', '--drive-use-trash=false'"
        + header_arg + "], env=env, check=True)\n"
        "    for _ in range(15):\n"
        "        if os.path.ismount(mp):\n"
        "            print('RCLONE_MOUNT_OK')\n"
        "            break\n"
        "        time.sleep(1)\n"
    )


def try_rclone_mount(app_name: str) -> bool:
    """尝试用本机已授权的 colab-cli OAuth2 令牌在远端无头挂载 Drive，免去 dfs_ephemeral 二次浏览器授权。"""
    token, project = _resolve_drive_oauth()
    if not token:
        return False
    code, out = colab_cli.capture_colab(
        ["exec", "-s", app_name, "--timeout", "180"],
        input_text=_rclone_mount_code(token, project),
        timeout=300)
    if code == 0 and "RCLONE_MOUNT_OK" in out:
        UNCONSENTED.discard(app_name)
        return True
    return False


def ensure_drive_mounted(app_name: str, wait_sec: int,
                         on_wait: Optional[Callable[[str], None]] = None,
                         go_event: Optional[threading.Event] = None) -> tuple:
    """尽力挂载 Drive，返回 (是否成功, 失败摘要)。等待授权超过 wait_sec 即放弃且不抛异常。"""
    if app_name in UNCONSENTED:
        return False, "上次未完成 Google Drive 授权，本次直接跳过；重新授权请执行 cryo-colab drive " + app_name
    if try_rclone_mount(app_name):
        return True, ""
    wait_sec = max(0, int(wait_sec))
    mount = begin(app_name)
    deadline = time.time() + wait_sec
    try:
        while True:
            if mount.url and on_wait is not None:
                on_wait(mount.url)
            if mount.url and go_event is not None and go_event.is_set():
                go_event.clear()
                mount.send_enter()
            if not mount.running():
                break
            if time.time() >= deadline:
                mount.stop()
                if mount.url:
                    UNCONSENTED.add(app_name)
                return False, "等待 Google Drive 授权超时（" + str(wait_sec) + "s）"
            time.sleep(2)
        code = mount.rc()
        if code == 0:
            UNCONSENTED.discard(app_name)
            return True, ""
        if mount.url:
            UNCONSENTED.add(app_name)
        return False, mount.summary()
    finally:
        finish(app_name)
