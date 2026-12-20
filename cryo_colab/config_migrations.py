# -*- coding: utf-8 -*-
"""历史版本 apps.json 坏字段就地迁移逻辑（由 `config.py` 重导出以控制单文件体积）。"""
from __future__ import annotations

import json
from pathlib import Path

LEGACY_EXPOSE_MODES = {"local", "trycloudflare"}


def _num(value, default: float) -> float:
    """宽松数值化：迁移代码要能处理字符串、布尔与缺失值，不因类型脏数据抛异常。"""
    if isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _h3_canonical_start_cmd() -> str:
    asset = Path(__file__).resolve().parent.parent / "assets" / "minimax-h3.json"
    if not asset.is_file():
        return ""
    try:
        return str(json.loads(asset.read_text(encoding="utf-8")).get("start_cmd") or "")
    except Exception:
        return ""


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
        cfg = dict(cfg, init_build_cmd="mkdir -p /content/res /mnt/ram")
        notes.append("init_build_cmd: vm/build.sh -> mkdir -p /content/res /mnt/ram（boot.sh 自行编译）")
    if "CTX=262144" in start:
        cfg = dict(cfg, start_cmd=start.replace("CTX=262144", "CTX=524288"))
        notes.append("start_cmd: CTX=262144 -> CTX=524288（serve.sh -np 2 双槽契约）")
    if "vm/boot.sh" in start and _num(cfg.get("ready_timeout_sec"), 0) < 600:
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
