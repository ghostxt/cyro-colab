# -*- coding: utf-8 -*-
"""模块 6：远端 bootstrap 的上传、后台启动与阶段化轮询。

远端脚本可能在几分钟到十几分钟内才真正就绪（例如 deepseek 要等 gate 打开），因此：
  * 用短 `colab exec` 把脚本 detach 到后台，避免 `--timeout 0` 与内核管道继承导致挂死；
  * 首次 `colab exec` 要顺带启动 Jupyter 内核，实测可超过 120s，因此给足 300s 并允许重试一次；
  * `mkdir /content/.boot_lock` 当互斥锁，重试不会把同一份 bootstrap 起两遍；
  * 之后每次 `colab exec` 跑一个「远端等待式探针」，单次最多阻塞 40s，显著降低子进程次数；
  * 失败时带回阶段名与 `/content/cryo_service.log`、`/content/res/*` 日志尾部。
"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from . import colab_cli, config, remote_bootstrap

KERNEL_BOOT_TIMEOUT_S = 240       # 首次 exec 需等内核就绪，配合 REQUEST_TIMEOUT 放宽握手上限
PROBE_TIMEOUT_S = 180             # 探针单次最多阻塞 40s，留足内核开销
LAUNCH_ATTEMPTS = 3
LAUNCH_BASH = ("mkdir /content/.boot_lock 2>/dev/null || { echo BOOT_ALREADY; exit 0; }; "
               "setsid nohup bash /content/bootstrap.sh >/content/boot.log 2>&1 < /dev/null & "
               "echo BOOT_LAUNCHED")


def _launch_code() -> str:
    """在远端内核里执行的启动语句；用 repr 保证引号在两侧都合法。"""
    return ("import subprocess; print(subprocess.run(['bash', '-c', %r], "
            "capture_output=True, text=True).stdout.strip())" % LAUNCH_BASH)


def _launch(app_name: str, cfg: dict) -> None:
    """上传 bootstrap 并以脱离会话的方式在后端起跑，立即返回。"""
    boot = Path(tempfile.gettempdir()) / ("cryo-boot-" + app_name + ".sh")
    boot.write_text(remote_bootstrap.generate_remote_bootstrap(app_name, cfg), encoding="utf-8")
    colab_cli.run_stream(["upload", "-s", app_name, str(boot), "/content/bootstrap.sh"], timeout=300)
    last = ""
    for attempt in range(LAUNCH_ATTEMPTS):
        code, out = colab_cli.capture_colab(
            ["exec", "-s", app_name, "--timeout", "120"],
            input_text=_launch_code(), timeout=KERNEL_BOOT_TIMEOUT_S)
        if code == 0 and ("BOOT_LAUNCHED" in out or "BOOT_ALREADY" in out):
            return
        last = "exit=" + str(code) + ": " + out[-400:]
        if attempt + 1 < LAUNCH_ATTEMPTS:
            time.sleep(8)
    raise RuntimeError("bootstrap 启动失败 " + last)


def _stage_of(out: str) -> str:
    if "stage=" not in out:
        return ""
    tail = out.split("stage=", 1)[1].strip()
    return tail.split()[0] if tail else ""


def _progress_of(out: str) -> str:
    """取远端 timeline 最后一行，让 `wait_service` 阶段不再是黑盒（如 deepseek 的 pin/engram 进度）。"""
    if " tl=" not in out:
        return ""
    lines = out.split(" tl=", 1)[1].splitlines()
    return lines[0].strip()[:160] if lines else ""


def run(ctx, app_name: str, cfg: dict, ensure_running) -> None:
    """上传并等待就绪；ctx 需要 stage / last_message 两个可写属性，有 log 方法时同步启动日志。"""
    log = getattr(ctx, "log", None)
    if callable(log):
        log("上传并启动远端 bootstrap")
    _launch(app_name, cfg)
    budget = min(config.BOOTSTRAP_TIMEOUT_S, int(cfg["ready_timeout_sec"]) + 300)
    deadline = time.time() + budget
    while True:
        code, out = colab_cli.capture_colab(
            ["exec", "-s", app_name, "--timeout", "60"], input_text=remote_bootstrap.BOOT_PROBE,
            timeout=PROBE_TIMEOUT_S)
        if "BOOT_OK" in out:
            ctx.stage = "ready"
            if callable(log):
                log("远端服务就绪 (BOOT_OK)")
            if "cache=" in out:
                lines = out.split("cache=", 1)[1].splitlines()
                tail = lines[0].strip() if lines else ""
                ctx.cache_state = tail.split()[0] if tail else ""
            return
        if "BOOT_FAILED" in out:
            raise RuntimeError("bootstrap 失败: " + out.split("BOOT_FAILED", 1)[1][-1200:])
        if time.time() >= deadline:
            raise RuntimeError("bootstrap 超时（%ss 内未就绪；阶段 %s）: %s"
                               % (budget, ctx.stage or "-", out[:300]))
        stage, progress = _stage_of(out), _progress_of(out)
        if stage != ctx.stage and callable(log):
            log("引导阶段: " + (ctx.stage or "-") + " -> " + (stage or "等待远端状态"))
        ctx.stage = stage
        ctx.last_message = "引导中: " + (stage or "等待远端状态") + ((" · " + progress) if progress else "")
        ensure_running(ctx, app_name, True)
