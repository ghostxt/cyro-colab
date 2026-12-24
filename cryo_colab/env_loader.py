# -*- coding: utf-8 -*-
"""纯标准库 .env 环境文件解析与启动期注入（进程已有环境变量优先，单测默认隔离）。"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Dict, MutableMapping, Optional

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "$": "$"}


def _parse_double_quoted(val: str) -> Optional[str]:
    buf, i, n = [], 1, len(val)
    while i < n:
        ch = val[i]
        if ch == "\\":
            if i + 1 >= n:
                return None
            nxt = val[i + 1]
            buf.append(_ESCAPES.get(nxt, "\\" + nxt))
            i += 2
            continue
        if ch == '"':
            tail = val[i + 1 :].lstrip()
            return "".join(buf) if (not tail or tail.startswith("#")) else None
        buf.append(ch)
        i += 1
    return None


def _parse_value(raw_val: str) -> str:
    trimmed = raw_val.strip()
    if not trimmed:
        return ""
    if trimmed.startswith("'"):
        end = trimmed.find("'", 1)
        if end != -1:
            tail = trimmed[end + 1 :].lstrip()
            if not tail or tail.startswith("#"):
                return trimmed[1:end]
    elif trimmed.startswith('"'):
        dq = _parse_double_quoted(trimmed)
        if dq is not None:
            return dq
    for idx, ch in enumerate(raw_val):
        if ch == "#" and idx > 0 and raw_val[idx - 1].isspace():
            return raw_val[:idx].strip()
    return trimmed


def parse_dotenv(text: str) -> Dict[str, str]:
    """解析 .env 文本内容为键值字典，不打印或回显任何值。"""
    cleaned = (text or "").lstrip("\ufeff")
    out: Dict[str, str] = {}
    for raw_line in cleaned.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export ") and len(stripped) > 7:
            stripped = stripped[7:].lstrip()
        if "=" not in stripped:
            continue
        key_part, raw_val = stripped.split("=", 1)
        key = key_part.strip()
        if not _KEY_RE.fullmatch(key):
            continue
        out[key] = _parse_value(raw_val)
    return out


def resolve_dotenv_path(
    *,
    repo_root: Optional[Path] = None,
    cwd: Optional[Path] = None,
    home_dir: Optional[Path] = None,
    environ: Optional[MutableMapping[str, str]] = None,
) -> Optional[Path]:
    """按 CRYO_ENV_FILE > 包源码根或工作目录 .env（含 pyproject.toml）> ~/.config/cryo-colab/.env 解析路径。"""
    env = os.environ if environ is None else environ
    explicit = str(env.get("CRYO_ENV_FILE") or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
    work = Path(cwd) if cwd is not None else (Path.cwd() if repo_root is None else None)
    for candidate in (root, work):
        if candidate is not None and (candidate / "pyproject.toml").is_file() and (candidate / ".env").is_file():
            return candidate / ".env"
    home = Path(home_dir) if home_dir is not None else Path.home()
    user_env = home / ".config" / "cryo-colab" / ".env"
    if user_env.is_file():
        return user_env
    return None


def load_dotenv(
    path: Optional[Path] = None,
    *,
    override: bool = False,
    environ: Optional[MutableMapping[str, str]] = None,
) -> Dict[str, str]:
    """读取指定 .env 文件并写入环境变量（默认只补不覆），返回本次实际写入的键值。"""
    env = os.environ if environ is None else environ
    target = Path(path).expanduser() if path is not None else resolve_dotenv_path(environ=env)
    if target is None or not target.is_file():
        return {}
    parsed = parse_dotenv(target.read_text(encoding="utf-8"))
    applied: Dict[str, str] = {}
    for key, val in parsed.items():
        if override or key not in env:
            env[key] = val
            applied[key] = val
    return applied


def autoload_dotenv(
    *,
    repo_root: Optional[Path] = None,
    home_dir: Optional[Path] = None,
    environ: Optional[MutableMapping[str, str]] = None,
    in_test_runner: Optional[bool] = None,
) -> Dict[str, str]:
    """包导入期自动加载：支持 CRYO_DISABLE_ENV_FILE=1 禁用，unittest/pytest 下默认跳过宿主机隐式 .env。"""
    env = os.environ if environ is None else environ
    if str(env.get("CRYO_DISABLE_ENV_FILE") or "").strip().lower() in {"1", "true", "yes"}:
        return {}
    testing = ("unittest" in sys.modules or "pytest" in sys.modules) if in_test_runner is None else bool(in_test_runner)
    if testing and not str(env.get("CRYO_ENV_FILE") or "").strip():
        return {}
    target = resolve_dotenv_path(repo_root=repo_root, home_dir=home_dir, environ=env)
    return load_dotenv(target, override=False, environ=env) if target is not None else {}
