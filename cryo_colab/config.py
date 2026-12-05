# -*- coding: utf-8 -*-
"""配置常量、apps.json 持久化与安全校验。

本模块只依赖标准库：常量与默认应用定义在此收敛，CLI/解析器/隧道/Web 均从这里取配置。
`_assert_public_https` 在函数体内按模块全局名解析，测试可 patch 本模块同名属性。
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shlex
import socket
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

VALID_APP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
VALID_GPUS = {"T4", "L4", "G4", "A100", "H100"}
# 仅保留单一 vps 暴露方式（127.0.0.1 SSH 转发 + VPS 反代）；历史 local/trycloudflare 自动迁移为 vps。
VALID_EXPOSE_MODES = {"vps"}
LEGACY_EXPOSE_MODES = {"local", "trycloudflare"}
MODEL_EXTS = (".safetensors", ".gguf", ".pth", ".ckpt", ".pt", ".bin", ".onnx")
NB_MAX_BYTES = 20 * 1024 * 1024
# Colab VM 内 8080 被内部代理占用，应用端口必须避开。
COLAB_RESERVED_PORTS = {8080}

# 仅在 colab usage 解析失败时兜底；数值来自实测心跳日志，仍属未核实。
FALLBACK_RATES_UNVERIFIED = {"T4": 1.07, "L4": 1.54, "G4": 10.05, "A100": 5.30, "H100": 8.90}

LLAMA_RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
LLAMA_PINNED_TAG = "b12224"
LLAMA_PINNED_CUDA = "12.8"
VENV = "/content/cryo-venv"
STAGE = "/content/.dl_stage"
BOOTSTRAP_TIMEOUT_S = 3600
SSH_DEST = "root@colab-runtime"  # ProxyCommand 桥接下该主机名只是标签，用户名必须为 root

DEFAULT_APPS = {
    "deepseek": {
        "gpu": "G4",
        "remote_port": 18080,
        "local_port": 18080,
        "idle_timeout_min": 30,
        "max_cu_cap": 15.0,
        # 该应用的 250GB 权重直推 tmpfs、编译产物每次重建，Drive 缓存毫无收益，挂载只会多花一轮内核冷启动。
        "mount_drive": False,
        "cache_models_to_drive": False,
        "cache_paths": [],
        "ready_timeout_sec": 1200,
        "work_dir": "/content/deepseek-colab",
        "always_cmd": (
            "rm -rf /content/deepseek-colab /content/vm /content/secrets && "
            "git clone --depth 1 https://github.com/leonxger/deepseek-colab.git /content/deepseek-colab && "
            "cp -r /content/deepseek-colab/vm /content/vm && "
            "(command -v gcc >/dev/null || apt-get install -y -qq gcc libc6-dev >/dev/null) && "
            "gcc -shared -fPIC -O2 -o /content/vm/libpin.so /content/vm/pin.c -ldl -lpthread && "
            "mkdir -p /content/secrets && chmod 700 /content/secrets && "
            "printf '%s' \"${DEEPSEEK_API_KEY:-sk-cryo-deepseek}\" > /content/secrets/key && chmod 600 /content/secrets/key"
        ),
        "init_build_cmd": "mkdir -p /content/res /mnt/ram",
        "aria2_models": [],
        "start_cmd": (
            "CTX=524288 UBATCH=2048 MOE_CACHE_MIB=70430 DYN=110 DMA=0 MMPROJ=1 "
            "DRAFT=1 UNCENSOR=1 WORKERS=64 bash /content/vm/boot.sh && "
            "exec tail -f /content/res/server.log /content/res/gate.log"
        ),
        "expose_mode": "vps",
        "public_base_url": "",
        "note": "DeepSeek 双槽长上下文推理服务（tmpfs 直推，不挂云盘）",
    },
    "qwen2.5-7b-l4": {
        "gpu": "L4",
        "remote_port": 18081,
        "local_port": 18081,
        "idle_timeout_min": 15,
        "max_cu_cap": 5.0,
        "mount_drive": True,
        "drive_auth_wait_sec": 180,
        "cache_models_to_drive": True,
        "cache_paths": [],
        "ready_timeout_sec": 300,
        "work_dir": "/content/llm",
        "always_cmd": "true",
        "init_build_cmd": "__LLAMACPP_SETUP__",
        "aria2_models": [
            "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf|/content/llm|model.gguf",
        ],
        "start_cmd": (
            "source /content/llm/env.sh && exec \"$LLAMA_BIN\" -m /content/llm/model.gguf "
            "-ngl 99 -fa on -c 32768 --host 127.0.0.1 --port 18081"
        ),
        "expose_mode": "vps",
        "public_base_url": "",
        "note": "Qwen2.5-7B 轻量 OpenAI 兼容推理（支持 Google Drive 权重缓存）",
    },
}


def _default_config_path() -> Path:
    """配置路径优先级：CRYO_CONFIG_PATH > 仓库根（存在 pyproject.toml）> 用户配置目录。"""
    override = os.environ.get("CRYO_CONFIG_PATH")
    if override: return Path(override).expanduser()
    root = Path(__file__).resolve().parent.parent
    return (root / "apps.json") if (root / "pyproject.toml").is_file() else (Path.home() / ".config" / "cryo-colab" / "apps.json")

CONFIG_PATH, CONFIG_LOCK = _default_config_path(), threading.RLock()

def _die(msg: str, code: int = 1) -> None:
    print(msg, file=sys.stderr); raise SystemExit(code)

def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".apps_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False); handle.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path): os.unlink(tmp_path)
        raise

def _num(value, default: float) -> float:
    """宽松数值化：迁移代码要能处理字符串、布尔与缺失值，不因类型脏数据抛异常。"""
    if isinstance(value, bool): return default
    try: return float(value)
    except (TypeError, ValueError): return default

def _h3_canonical_start_cmd() -> str:
    asset = Path(__file__).resolve().parent.parent / "assets" / "minimax-h3.json"
    if not asset.is_file(): return ""
    try: return str(json.loads(asset.read_text(encoding="utf-8")).get("start_cmd") or "")
    except Exception: return ""


def _migrate_app(cfg: dict) -> tuple:
    """把历史版本写过已知坏字段的配置就地升级，返回 (新配置, 迁移说明列表)。"""
    notes = []
    always = str(cfg.get("always_cmd") or "")
    init = str(cfg.get("init_build_cmd") or "")
    start = str(cfg.get("start_cmd") or "")
    if "vm/boot.sh" in start and "/content/vm" in always and "libpin.so" not in always:
        pin_cmd = ("(command -v gcc >/dev/null || apt-get install -y -qq gcc libc6-dev >/dev/null) && "
                   "gcc -shared -fPIC -O2 -o /content/vm/libpin.so /content/vm/pin.c -ldl -lpthread")
        needle = "cp -r /content/deepseek-colab/vm /content/vm"
        new_always = always.replace(needle, needle + " && " + pin_cmd, 1) if needle in always else (always + "\n" + pin_cmd)
        cfg = dict(cfg, always_cmd=new_always)
        notes.append("always_cmd: 补齐 gcc 编译 /content/vm/libpin.so（避免 boot.sh 等待 pin_result 卡死 600s）")
    if "vm/build.sh" in init and "vm/boot.sh" in start:
        # boot.sh 自己会编译 llama.cpp；预跑 build.sh 时 /content/res 还不存在，必然失败。
        cfg = dict(cfg, init_build_cmd="mkdir -p /content/res /mnt/ram")
        notes.append("init_build_cmd: vm/build.sh -> mkdir -p /content/res /mnt/ram（boot.sh 自行编译）")
    if "CTX=262144" in start:
        # 上游 serve.sh 用 -np 2 双槽，CTX 必须是单槽上下文的两倍。
        cfg = dict(cfg, start_cmd=start.replace("CTX=262144", "CTX=524288"))
        notes.append("start_cmd: CTX=262144 -> CTX=524288（serve.sh -np 2 双槽契约）")
    if "vm/boot.sh" in start and _num(cfg.get("ready_timeout_sec"), 0) < 600:
        # 这类应用要先把 250GB 权重流进 tmpfs 再 punch/pin/engram，实测 780s，300s 默认值必然误判。
        old = cfg.get("ready_timeout_sec", 300)
        cfg = dict(cfg, ready_timeout_sec=1200)
        notes.append("ready_timeout_sec: " + str(old) + " -> 1200（vm/boot.sh 冷启动实测约 780s）")
    if "CRYO_H3_SYNC" in start and "CRYO_H3_REBIND_V4" not in start:
        h3_start = _h3_canonical_start_cmd()
        if h3_start:
            cfg = dict(cfg, start_cmd=h3_start)
            notes.append("start_cmd: 升级 MiniMax-H3 云盘同步 v4（异步并发媒体恢复 + 进度日志 + 防误覆盖索引）")
    raw_mode = str(cfg.get("expose_mode") or "").strip().lower()
    if raw_mode in LEGACY_EXPOSE_MODES:
        cfg = dict(cfg, expose_mode="vps")
        notes.append("expose_mode: " + raw_mode + " -> vps")
    if (cfg.get("mount_drive") is True and cfg.get("cache_models_to_drive") is False
            and not cfg.get("cache_paths")):
        # 两层缓存全关时挂 Drive 只剩开销：先花一轮内核冷启动才拿到授权链接，命中率为零。
        cfg = dict(cfg, mount_drive=False)
        notes.append("mount_drive: True -> False（模型缓存与 cache_paths 均未开启，挂载零收益）")
    return cfg, notes


def migrate_apps(apps: dict) -> tuple:
    """批量迁移；返回 (迁移后应用表, 说明列表)。非对象条目原样保留。"""
    result, changed = {}, []
    for name, cfg in apps.items():
        if isinstance(cfg, dict):
            cfg, notes = _migrate_app(cfg)
            changed.extend("[" + str(name) + "] " + note for note in notes)
        result[name] = cfg
    return result, changed


def load_apps() -> dict:
    """读取 apps.json；缺失时写入默认应用，并把旧版坏字段迁移结果立刻落盘。"""
    with CONFIG_LOCK:
        if not CONFIG_PATH.exists():
            _atomic_write_json(CONFIG_PATH, DEFAULT_APPS)
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("apps.json 必须是对象")
        data, notes = migrate_apps(data)
        if notes:
            _atomic_write_json(CONFIG_PATH, data)
    for note in notes:
        print("已迁移旧配置 " + note)
    return data


def save_apps(apps: dict) -> None:
    with CONFIG_LOCK:
        _atomic_write_json(CONFIG_PATH, apps)


def validate_app_name(name: str) -> str:
    name = (name or "").strip()
    if not VALID_APP_NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError("非法应用名 " + repr(name) + "：仅允许字母/数字开头，含字母、数字、点号、下划线、连字符（1-64 位，禁止 '..'）")
    return name


def normalize_gpu(gpu: str) -> str:
    value = (gpu or "L4").strip().upper()
    if value not in VALID_GPUS:
        raise ValueError("不支持的 GPU " + repr(gpu) + "，可选: " + str(sorted(VALID_GPUS)) + "（CLI 对未知值会静默当成 A100）")
    return value


def normalize_expose_mode(mode: str) -> str:
    """规范化暴露方式：仅保留 vps；历史 local/trycloudflare 与空值统一归为 vps。"""
    value = str(mode or "vps").strip().lower()
    if value in LEGACY_EXPOSE_MODES: return "vps"
    if value not in VALID_EXPOSE_MODES:
        raise ValueError("不支持的 expose_mode " + repr(mode) + "，可选: " + str(sorted(VALID_EXPOSE_MODES)))
    return value

def normalize_public_base_url(raw: str) -> str:
    """校验应用级 HTTPS 公网入口（如 https://h3.example.com）；留空表示仅本机转发。"""
    val = str(raw or "").strip().rstrip("/")
    if not val: return ""
    p = urllib.parse.urlparse(val)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.query or p.fragment or any(c.isspace() for c in val):
        raise ValueError("非法 public_base_url（须为纯净 https:// 入口）: " + repr(raw))
    return val

def _infer_expose_mode(start_cmd: str) -> str:
    return "vps"


def _port(value, fallback: int) -> int:
    port = int(fallback if value is None else value)
    if not 1 <= port <= 65535:
        raise ValueError("非法端口 " + str(port))
    return port


def _content_dir(value, label: str) -> str:
    """校验必须是 /content 下的子目录，用于 work_dir 与 cache_paths。"""
    path = str(value or "").strip().rstrip("/")
    parts = Path(path).parts
    if parts[:2] != ("/", "content") or len(parts) < 3 or ".." in parts:
        raise ValueError(label + " 必须是 /content 下的子目录: " + str(value)[:120])
    return path


def _assert_public_https(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host:
        raise ValueError("只允许 https URL")
    if host in {"localhost", "metadata.google.internal"} or host.endswith(".local"):
        raise ValueError("拒绝主机 " + host)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None and not literal.is_global:
        raise ValueError("拒绝非公网地址 " + host)
    for info in socket.getaddrinfo(host, 443):
        addr = ipaddress.ip_address(info[4][0])
        if not addr.is_global:
            raise ValueError("拒绝解析到非公网地址的域名 " + host)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_public_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _bounded_int(raw, default: int, low: int, high: int) -> int:
    value = default if raw is None else int(raw)
    return max(low, min(value, high))


def normalize_cfg(cfg: dict, gpu: Optional[str] = None) -> dict:
    if not isinstance(cfg, dict):
        raise ValueError("配置必须是对象")
    work = _content_dir(cfg.get("work_dir") or "/content/app", "work_dir")
    cache_paths = [_content_dir(item, "cache_paths") for item in (cfg.get("cache_paths") or [])]
    models = []
    for item in cfg.get("aria2_models") or []:
        chunks = str(item).split("|")
        if len(chunks) != 3:
            raise ValueError("aria2 条目必须是 https直链|目录|文件名: " + str(item)[:120])
        url, dest, out = chunks[0].strip(), _content_dir(chunks[1], "模型目录"), Path(chunks[2].strip()).name
        _assert_public_https(url)
        if not out or out in {".", ".."}:
            raise ValueError("非法模型目标: " + str(item)[:120])
        models.append("%s|%s|%s" % (url, dest, out))
    remote = _port(cfg.get("remote_port"), 7860)
    start = str(cfg.get("start_cmd") or "").strip()
    if not start:
        raise ValueError("缺少 start_cmd")
    cap = float(5.0 if cfg.get("max_cu_cap") is None else cfg.get("max_cu_cap"))
    if cap <= 0:
        raise ValueError("max_cu_cap 必须大于 0")
    expose_mode = normalize_expose_mode(cfg.get("expose_mode") or "vps")
    public_base_url = normalize_public_base_url(cfg.get("public_base_url") or "")
    auto_mount = "/content/vm/boot.sh" not in start and "deepseek-colab" not in work
    raw_mount = cfg.get("mount_drive")
    return {
        "gpu": normalize_gpu(str(gpu or cfg.get("gpu") or "L4")),
        "remote_port": remote,
        "local_port": _port(cfg.get("local_port"), remote),
        "idle_auto_stop": bool(False if cfg.get("idle_auto_stop") is None else cfg.get("idle_auto_stop")),
        "idle_timeout_min": max(1, int(20 if cfg.get("idle_timeout_min") is None else cfg.get("idle_timeout_min"))),
        "max_cu_cap": cap,
        "mount_drive": bool(auto_mount if raw_mount is None else raw_mount),
        "drive_auth_wait_sec": _bounded_int(cfg.get("drive_auth_wait_sec"), 180, 0, 1800),
        "cache_models_to_drive": bool(True if cfg.get("cache_models_to_drive") is None else cfg.get("cache_models_to_drive")),
        "cache_paths": cache_paths,
        "ready_timeout_sec": _bounded_int(cfg.get("ready_timeout_sec"), 300, 30, 3600),
        "work_dir": work,
        "always_cmd": str(cfg.get("always_cmd") or "true").strip() or "true",
        "init_build_cmd": str(cfg.get("init_build_cmd") or ("mkdir -p " + shlex.quote(work))).strip(),
        "aria2_models": models,
        "start_cmd": start,
        "expose_mode": expose_mode,
        "public_base_url": public_base_url,
        "note": str(cfg.get("note") or "").strip()[:240],
    }
