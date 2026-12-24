# -*- coding: utf-8 -*-
"""google-colab-cli 0.7.5 适配层。

只负责拼装本机 `colab` 子进程并解析其文本输出；不在这里做任何生命周期决策。
所有长构建必须由调用方显式传入 timeout：
  - `run_stream` 用于需要实时透传输出的 new/upload，逐行 tee 给 on_output 并透传终端，
    非零退出抛 RuntimeError（附输出尾部便于定位 503 等后端错误）；重试策略由调用方
    以 retry_on/retries/backoff/abort 参数显式传入；
  - `run_visible` 用于需要终端交互的 drivemount，超时返回 124；
  - `capture_colab` 用于 stdin 代码执行与 usage/sessions 查询，超时返回 124、不可执行返回 127，
    绝不抛出子进程异常，便于守护线程连续轮询。
"""
from __future__ import annotations

import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import _die

TIMEOUT_EXIT = 124
OS_ERROR_EXIT = 127
# colab-cli 的 ColabRequestError 只带 HTTP reason 短语（"Service Unavailable"，无数字 503），
# 因此匹配 "503 Service Unavailable" 与裸 "Service Unavailable" 两种写法；不匹配 502/504 的 reason。
BACKEND_503_RE = re.compile(r"\b(?:503\s+)?service\s+unavailable\b", re.IGNORECASE)
_COLAB_LOCK = threading.RLock()
_SNAPSHOT_LOCK = threading.RLock()
_SNAPSHOTS: Dict[Tuple[str, ...], Tuple[float, int, str]] = {}


def is_backend_unavailable(text: str) -> bool:
    """判断 colab 输出是否为后端 503（reason 短语 Service Unavailable，高峰期分配失败，可重试）。"""
    return bool(BACKEND_503_RE.search(text or ""))


def colab_bin() -> str:
    """返回本机 colab 路径；缺失时提示 uv tool install 并以退出码 1 中止。"""
    found = shutil.which("colab")
    if not found:
        _die("未找到 colab。先执行 uv tool install google-colab-cli，并确认 which colab 有输出。")
    return found


def colab_python() -> str:
    """从本机 `colab` 脚本首行 shebang 解析其所属 Python 解释器；非真实脚本时返回空串。"""
    try:
        bin_path = Path(colab_bin())
        if not bin_path.is_file():
            return ""
        first = bin_path.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
    except (OSError, IndexError):
        return ""
    if first.startswith("#!"):
        parts = first[2:].strip().split()
        if parts:
            cand = Path(parts[-1] if parts[0].endswith("env") and len(parts) > 1 else parts[0])
            if cand.is_file():
                return str(cand)
    sibling = bin_path.resolve().parent / "python3"
    return str(sibling) if sibling.is_file() else ""


def _print_cmd(cmd: List[str]) -> None:
    """以可直接复制回终端的 shell 形式回显将执行的 colab 命令。"""
    print("+", " ".join(shlex.quote(part) for part in cmd), flush=True)


def _stream_once(args: List[str], timeout: float, on_output) -> None:
    """单次执行并逐行 tee：实时透传终端 + 回调 + 保留尾部；超时杀进程，非零退出附尾部抛出。"""
    cmd = [colab_bin(), *args]
    _print_cmd(cmd)
    tail: List[str] = []
    with _COLAB_LOCK:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
        lines: "queue.Queue[Optional[str]]" = queue.Queue()

        def pump() -> None:
            for line in proc.stdout or ():
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                proc.kill()
                proc.wait()
                raise RuntimeError("命令超时: " + " ".join(cmd))
            try:
                item = lines.get(timeout=min(1.0, remaining))
            except queue.Empty:
                continue
            if item is None:
                break
            print(item, end="", flush=True)
            tail.append(item)
            if on_output is not None:
                on_output(item)
        code = proc.wait()
    if code != 0:
        excerpt = "".join(tail[-20:]).strip()[-600:]
        raise RuntimeError("命令失败: " + " ".join(cmd) + (("\n" + excerpt) if excerpt else ""))


def run_stream(args: List[str], timeout: float = 300.0, on_output=None,
               retry_on=None, retries: int = 0, backoff: tuple = (15, 30, 45), abort=None) -> None:
    """透传输出执行 colab 子命令；超时或非零退出统一转成 RuntimeError（附输出尾部）。

    retries > 0 时按 backoff 退避重试：retry_on（正则）命中错误信息才重试，
    abort（threading.Event）置位时在退避中立即取消并抛 RuntimeError。
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            _stream_once(args, timeout, on_output)
            return
        except RuntimeError as exc:
            if attempt > retries or (retry_on is not None and not retry_on.search(str(exc))):
                raise
            delay = backoff[min(attempt - 1, len(backoff) - 1)] if backoff else 0
            notice = ("命令失败（%s），%ss 后重试 (%s/%s)"
                      % (" ".join(str(exc).split())[:120], delay, attempt, retries))
            print(notice, flush=True)
            if on_output is not None:
                on_output(notice + "\n")
            if abort is not None:
                if abort.wait(delay):
                    raise RuntimeError("命令已取消（收到停止请求）: " + " ".join([colab_bin(), *args]))
            elif delay:
                time.sleep(delay)


def run_visible(args: List[str], timeout: float) -> int:
    """保留终端交互（drivemount 首次授权）；超时返回 TIMEOUT_EXIT 而不抛异常。"""
    cmd = [colab_bin(), *args]
    _print_cmd(cmd)
    try:
        with _COLAB_LOCK:
            return subprocess.run(cmd, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        return TIMEOUT_EXIT


def capture_colab(args: List[str], input_text: Optional[str] = None, timeout: float = 90.0) -> tuple:
    """捕获 stdout+stderr；超时返回 TIMEOUT_EXIT、不可执行返回 OS_ERROR_EXIT。"""
    env = dict(os.environ, REQUEST_TIMEOUT=str(max(30, min(90, int(timeout)))))
    try:
        with _COLAB_LOCK:
            proc = subprocess.run([colab_bin(), *args], input=input_text, text=True,
                                  capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        return TIMEOUT_EXIT, "[TIMEOUT] " + " ".join(args) + " >" + str(timeout) + "s: " + str(exc)
    except OSError as exc:
        return OS_ERROR_EXIT, "[ERROR] " + str(exc)
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def cached_capture(args: List[str], ttl: float = 30.0, timeout: float = 60.0) -> tuple:
    """`sessions` / `usage` 这类只读查询的短 TTL 快照，避免 HTTP 请求线程被 `colab` 子进程阻塞。"""
    key = tuple(args)
    now = time.time()
    with _SNAPSHOT_LOCK:
        hit = _SNAPSHOTS.get(key)
        if hit is not None and now - hit[0] < ttl:
            return hit[1], hit[2]
    code, out = capture_colab(list(args), timeout=timeout)
    if code == 0:
        with _SNAPSHOT_LOCK:
            _SNAPSHOTS[key] = (now, code, out)
    return code, out


def invalidate_snapshots() -> None:
    """会话或余额发生变化（new/stop）后立刻丢弃快照，下次读取重新采样。"""
    with _SNAPSHOT_LOCK:
        _SNAPSHOTS.clear()


def parse_active_sessions(sessions_output: str) -> List[str]:
    """排除 `[colab]` 横幅与 ANSI 噪声，只保留 `[name] ... | Hardware:` 的精确会话名。"""
    active = []
    for line in (sessions_output or "").splitlines():
        text = line.strip()
        if text.startswith("[colab]"):
            continue
        matched = re.match(r"^\[([^\]\?]+)\]\s+\S+\s+\|\s+Hardware:", text)
        if matched:
            active.append(matched.group(1))
    return active


def session_alive(name: str) -> bool:
    """精确匹配会话名，不能用裸子串（train 不应命中 train-a）。"""
    code, out = capture_colab(["sessions"], timeout=60)
    if code != 0 and not out:
        return False
    return name in parse_active_sessions(out)


def parse_usage(usage_output: str) -> dict:
    """解析余额与实测费率；解析失败的字段为 None，raw 始终保留原文。"""
    balance = re.search(r"Current balance:\s*(-?[0-9]+(?:\.[0-9]+)?)", usage_output or "")
    rate = re.search(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)\s*/hr", usage_output or "")
    return {
        "balance": float(balance.group(1)) if balance else None,
        "rate": float(rate.group(1)) if rate else None,
        "raw": usage_output or "",
    }
