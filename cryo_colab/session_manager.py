# -*- coding: utf-8 -*-
"""模块 3：SSH 隧道、保活看门狗与会话生命周期管理。"""
from __future__ import annotations

import atexit, collections, re, shlex, subprocess, sys, threading, time, traceback
from typing import Dict, Optional

from . import bootstrap_runner, colab_cli, colab_public_api, config, drive_mount, kaggle_bridge, remote_bootstrap, user_store
from .ssh_tunnel import port_free, ssh_identity

SESSION_LOCK = threading.RLock()
SESSION_REGISTRY: Dict[str, "SessionContext"] = {}
STOP_ALL = threading.Event()
_STOPPING = False
BOOT_PROBE = remote_bootstrap.BOOT_PROBE
WATCHDOG_PROBE_PY = (
    "import os, pathlib, subprocess\n"
    "raw = subprocess.run(['nvidia-smi', '--query-gpu=utilization.gpu', '--format=csv,noheader,nounits'], capture_output=True, text=True).stdout\n"
    "vals = [int(x) for x in raw.split() if x.strip().isdigit()]\n"
    "try:\n os.replace('/tmp/.gpu_peak', '/tmp/.gpu_peak.r'); pk = pathlib.Path('/tmp/.gpu_peak.r').read_text(errors='ignore').strip()\n"
    " if pk.isdigit(): vals.append(int(pk))\nexcept OSError: pass\n"
    "p = pathlib.Path('/content/.cache_state')\n"
    "print('CACHE_STATE:' + (p.read_text(errors='ignore').strip() if p.exists() else ''))\n"
    "print('GPU_UTIL:' + (str(max(vals)) if vals else 'NA'))\n")
MAX_TUNNEL_HEALS = 3
NEW_503_BACKOFF_S = (15, 30, 45)  # colab new 命中后端 503 时的重试退避（最多 3 次）


class SessionContext:
    """单个应用的运行时状态：停止事件、隧道进程、工作线程、访问地址、状态消息与启动日志。"""

    def __init__(self, app_name: str):
        self.app_name, self.status, self.last_message = app_name, "idle", ""
        self.public_url, self.access_url, self.drive_auth_url, self.stage, self.cache_state = "", "", "", "", ""
<<<<<<< HEAD
        self.started_by, self.gpu, self.cu_session_id, self.burned_cu, self.end_reason, self.runtime_id = "", "L4", 0, 0.0, "", ""
        self.idle_auto_stop: Optional[bool] = None; self.idle_timeout_min: Optional[int] = None; self.active_jobs: int = 0
=======
        self.started_by, self.gpu, self.cu_session_id, self.burned_cu, self.end_reason = "", "L4", 0, 0.0, ""
        self.idle_auto_stop: Optional[bool] = None; self.idle_timeout_min: Optional[int] = None
>>>>>>> parent of f664b5b (feat: 新增异步任务网关、.env 自动加载与可配置 503 重试策略)
        self.stop_event, self.drive_go = threading.Event(), threading.Event()
        self.tunnel: Optional[subprocess.Popen] = None
        self.thread: Optional[threading.Thread] = None
        self.logs: "collections.deque" = collections.deque(maxlen=400)

    def log(self, message: str, echo: bool = True) -> None:
        """带时间戳写入启动日志（Web 控制台可见）并按需同步打印；多行消息自动拆分。"""
        for line in (str(message).rstrip().splitlines() or [""]):
            self.logs.append(time.strftime("%H:%M:%S ") + line)
            if echo: print(self.logs[-1], flush=True)


def update_access_url(ctx: SessionContext, cfg: dict) -> None:
    """刷新访问地址：仅取应用配置的 public_base_url（无远端 exec 探测），留空回退 127.0.0.1 转发地址。"""
    base = config.normalize_public_base_url(cfg.get("public_base_url") or "")
    ctx.public_url = base
    ctx.access_url = base or ("http://127.0.0.1:" + str(cfg["local_port"]))


def get_or_create_context(app_name: str) -> SessionContext:
    with SESSION_LOCK:
        ctx = SESSION_REGISTRY.get(app_name)
        if ctx is None:
            ctx = SessionContext(app_name)
            SESSION_REGISTRY[app_name] = ctx
        return ctx


def set_idle_policy(app_name: str, auto_stop: bool, timeout_min: Optional[int] = None) -> None:
    """运行期/启动期热更新闲置自动关机开关与阈值（立即生效，无需重启实例）。"""
    with SESSION_LOCK:
        ctx = SESSION_REGISTRY.get(app_name)
    if ctx is None: return
    ctx.idle_auto_stop = bool(auto_stop)
    if timeout_min is not None: ctx.idle_timeout_min = max(1, int(timeout_min))
    ctx.log(("闲置自动关机已开启（阈值 %sm）" % (ctx.idle_timeout_min or "?")) if ctx.idle_auto_stop else "闲置自动关机已关闭（预算上限仍生效）")


def terminate_tunnel(ctx: SessionContext) -> None:
    proc, ctx.tunnel = ctx.tunnel, None
    if proc is None: return
    try:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=2)
    except Exception: pass


def spawn_ssh_tunnel(app_name: str, cfg: dict) -> subprocess.Popen:
    """用 root 用户与 colab 绝对路径的 ProxyCommand 建立本地端口转发。"""
    proxy = "%s ssh -s %s --proxy-mode" % (shlex.quote(colab_cli.colab_bin()), shlex.quote(app_name))
    opts = ["-o", "ProxyCommand=" + proxy, "-i", str(ssh_identity()), "-o", "IdentitiesOnly=yes",
            "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR"]
    forward = "127.0.0.1:%d:127.0.0.1:%d" % (int(cfg["local_port"]), int(cfg["remote_port"]))
    return subprocess.Popen(["ssh", "-N", "-L", forward, *opts, config.SSH_DEST])


def safe_stop_session(session_name: str) -> None:
    """停止本地隧道并销毁远端实例（Colab 走 colab stop，Kaggle 走租约撤销与自毁）。"""
    session_name = config.validate_app_name(session_name)
    with SESSION_LOCK:
        ctx = SESSION_REGISTRY.get(session_name)
    if kaggle_bridge.has_lease(session_name) or (config.load_apps().get(session_name) or {}).get("provider") == "kaggle":
        kaggle_bridge.stop_kaggle_session(session_name, ctx); return
    log = ctx.log if ctx is not None else print
    runtime_id = getattr(ctx, "runtime_id", "") if ctx is not None else ""
    if ctx is not None:
        ctx.stop_event.set(); terminate_tunnel(ctx)
    if not colab_public_api.try_stop_via_public_api(session_name, runtime_id, log):
        code, out = colab_cli.capture_colab(["stop", "-s", session_name], timeout=90)
        colab_cli.invalidate_snapshots()
        if code != 0:
            log("colab stop 返回 %s: %s" % (code, out[:200]))
    for _ in range(3):
        if not colab_cli.session_alive(session_name):
            log("实例 [%s] 已停止，回到 0 CU。" % session_name)
            if ctx is not None:
                if ctx.status != "error":
                    ctx.status, ctx.last_message = "stopped", "实例已销毁"
                ctx.public_url, ctx.access_url, ctx.drive_auth_url, ctx.stage, ctx.cache_state, ctx.idle_auto_stop, ctx.runtime_id = "", "", "", "", "", False, ""
            return
        time.sleep(3)
    colab_cli.capture_colab(["stop", "-s", session_name], timeout=90)
    if colab_cli.session_alive(session_name):
        log("警告: [%s] 可能仍在运行，请手动 colab stop -s %s" % (session_name, session_name))


def stop_everything() -> None:
    """退出清理：幂等停止所有已知会话；由 atexit 与 Web lifespan 共同调用。"""
    global _STOPPING
    if _STOPPING: return
    _STOPPING = True
    STOP_ALL.set(); drive_mount.clear_all()
    with SESSION_LOCK: items = list(SESSION_REGISTRY.items())
    for name, ctx in items:
        ctx.stop_event.set(); terminate_tunnel(ctx)
        if ctx.thread is not None and ctx.thread.is_alive() and ctx.thread is not threading.current_thread():
            ctx.thread.join(timeout=5)
        if ctx.status in {"starting", "running", "waiting_drive_auth"} or colab_cli.session_alive(name):
            try: safe_stop_session(name)
            except Exception as exc: print("退出清理失败 [" + name + "]: " + str(exc))


atexit.register(stop_everything)


def _ensure_running(ctx: SessionContext, name: str, check_session: bool = False) -> None:
    if ctx.stop_event.is_set() or STOP_ALL.is_set():
        raise RuntimeError("启动已被停止请求取消")
    if check_session and not colab_cli.session_alive(name):
        raise RuntimeError("会话已不存在，拒绝继续 SSH（--proxy-mode 会自动新建计费实例）")


def keepalive_and_watchdog(ctx: SessionContext, cfg: dict) -> None:
    """每 90 秒读取窗口 GPU 峰值并累计实测 CU；闲置超时或预算触顶时返回触发销毁。"""
    fallback_rate = config.FALLBACK_RATES_UNVERIFIED.get(cfg["gpu"], 2.0)
    idle_seconds, burned, failures, heals = 0.0, 0.0, 0, 0
    started = last = time.time()
    init_auto = cfg.get("idle_auto_stop", False) if ctx.idle_auto_stop is None else bool(ctx.idle_auto_stop)
    init_min = int(cfg["idle_timeout_min"]) if ctx.idle_timeout_min is None else max(1, int(ctx.idle_timeout_min))
    ctx.log("守护启动: 闲置断电 %s | 预算 %s CU" % (("%sm" % init_min) if init_auto else "已关", cfg["max_cu_cap"]))
    while not ctx.stop_event.wait(20 if getattr(ctx, "cache_state", "") == "saving" else 90) and not STOP_ALL.is_set():
        if ctx.tunnel is not None and ctx.tunnel.poll() is not None:
            heals += 1
            if heals > MAX_TUNNEL_HEALS:
                ctx.log("SSH 隧道连续重连 %s 次失败，结束守护。" % MAX_TUNNEL_HEALS)
                return
            ctx.log("SSH 隧道已退出，尝试第 %s 次重连（实例仍在运行，不销毁）。" % heals)
            terminate_tunnel(ctx)
            ctx.tunnel = spawn_ssh_tunnel(ctx.app_name, cfg)
            time.sleep(2)
            if ctx.tunnel.poll() is not None:
                continue
        update_access_url(ctx, cfg)
        code, out = colab_cli.capture_colab(
            ["exec", "-s", ctx.app_name, "--timeout", "45"], input_text=WATCHDOG_PROBE_PY, timeout=120)
        if "GPU_UTIL:" not in out:
            failures += 1
            ctx.log("探针失败 %s/3: %s" % (failures, out[:160]))
            if failures >= 3:
                return
            continue
        failures, heals = 0, 0
        if "CACHE_STATE:" in out:
            ctx.cache_state = (out.split("CACHE_STATE:", 1)[1].splitlines() or [""])[0].strip()
        value = (out.split("GPU_UTIL:", 1)[1].split() or ["0"])[0]
        try: util = int(float(value))
        except ValueError: util = 0
        now = time.time()
        delta = max(0.0, now - last)
        live_rate = colab_cli.parse_usage(colab_cli.capture_colab(["usage"], timeout=60)[1])["rate"]
        active_gpus = [c.gpu for c in SESSION_REGISTRY.values() if c.status == "running" and c is not ctx] + [cfg["gpu"]]
        rate = user_store.compute_app_rate(cfg["gpu"], live_rate, active_gpus) if live_rate else fallback_rate
        step_cu = delta / 3600.0 * rate
        burned += step_cu
        ctx.burned_cu = burned
        last = now
        auto_stop = cfg.get("idle_auto_stop", False) if ctx.idle_auto_stop is None else bool(ctx.idle_auto_stop)
        timeout_min = int(cfg["idle_timeout_min"]) if ctx.idle_timeout_min is None else max(1, int(ctx.idle_timeout_min))
        grace = min(180, timeout_min * 60)
        if not auto_stop: idle_seconds = 0.0
        elif now - started > grace: idle_seconds = idle_seconds + delta if util < 1 else 0
        idle_txt = ("闲置 %sm/%sm" % (int(idle_seconds) // 60, timeout_min)) if auto_stop else "闲置关机已关"
        message = "GPU %s%% | %s | 约耗 %.2f CU (%.2f/h %s)" % (util, idle_txt, burned, rate, "实测" if live_rate else "兜底未核实")
        ctx.status, ctx.last_message = "running", message
        print("心跳 [%s] %s" % (ctx.app_name, message))
        if ctx.cu_session_id > 0:
            snap = user_store.record_cu_delta(ctx.cu_session_id, step_cu, now=now)
            if snap and (snap["disabled"] or snap["over_quota"]):
                ctx.end_reason = "account_disabled" if snap["disabled"] else "user_quota"
                ctx.log("达到个人 CU 配额上限或账号已停用，销毁实例。")
                return
        if auto_stop and idle_seconds >= timeout_min * 60:
            ctx.end_reason = "idle_timeout"
            ctx.log("闲置超时，销毁实例。")
            return
        if burned >= cfg["max_cu_cap"]:
            ctx.end_reason = "app_cu_cap"
            ctx.log("达到 CU 预算上限，销毁实例。")
            return


def _trim(text: str, limit: int = 700) -> str:
    """错误信息保头保尾：开头给结论，结尾给最新日志，中间省略。"""
    text = (text or "").strip()
    return text if len(text) <= limit else text[:180] + "\n...\n" + text[-(limit - 185):]


def _mount_drive(ctx: SessionContext, cfg: dict, name: str) -> None:
    """尽力挂载 Drive：需要授权时把链接交给 Web 控制台，超时只降级为无缓存流程。"""
    if not cfg["mount_drive"]:
        ctx.log("[2/4] 跳过 Google Drive 挂载 (mount_drive=False)")
        return
    ctx.log("[2/4] 挂载 Google Drive（首次授权在 Web 控制台完成，最长等待 %ss）" % cfg["drive_auth_wait_sec"])
    drive_mount.mount_phase(ctx, cfg, name, lambda: _ensure_running(ctx, name, True))


def launch_app(app_name: str, started_by: str = "") -> None:
    """余额闸门 → new → Drive → bootstrap → 隧道；任何失败都在 finally 回收实例。"""
    app_name = config.validate_app_name(app_name)
    apps = config.load_apps()
    if app_name not in apps:
        print("未找到应用 " + app_name)
        return
    cfg = config.normalize_cfg(apps[app_name])
    ctx = get_or_create_context(app_name)
    if started_by: ctx.started_by = started_by
    if cfg.get("provider") == "kaggle":
        ctx.gpu, ctx.burned_cu, ctx.end_reason = cfg["gpu"], 0.0, ""
        ctx.idle_auto_stop, ctx.idle_timeout_min = False, int(cfg["idle_timeout_min"])
        ctx.stop_event.clear(); ctx.drive_go.clear()
        ctx.status, ctx.last_message, ctx.public_url, ctx.access_url, ctx.cache_state = "starting", "正在推送 Kaggle 免费实例", "", "", ""
        ctx.logs.clear()
        ctx.log("==== 启动 [%s] PROVIDER=kaggle GPU=%s 操作人=%s ====" % (app_name, cfg["gpu"], ctx.started_by or "cli"))
        kaggle_bridge.run_kaggle_lifecycle(ctx, app_name, cfg, _ensure_running, WATCHDOG_PROBE_PY)
        return
    ctx.gpu, ctx.burned_cu, ctx.end_reason, ctx.runtime_id = cfg["gpu"], 0.0, "", ""
    ctx.idle_auto_stop, ctx.idle_timeout_min = False, int(cfg["idle_timeout_min"])
    if ctx.started_by and ctx.cu_session_id <= 0:
        ctx.cu_session_id = user_store.begin_cu_session(app_name, ctx.started_by, cfg["gpu"])
    ctx.stop_event.clear(); ctx.drive_go.clear()
    ctx.status, ctx.last_message, ctx.public_url, ctx.access_url, ctx.cache_state = "starting", "正在分配云端实例", "", "", ""
    ctx.logs.clear()
    ctx.log("==== 启动 [%s] GPU=%s 操作人=%s ====" % (app_name, cfg["gpu"], ctx.started_by or "cli"))
    if cfg["remote_port"] in config.COLAB_RESERVED_PORTS:
        ctx.log("⚠️ 远端端口 %s 是 Colab 保留端口（内部代理已占用），建议改到 18081 之类空闲端口。" % cfg["remote_port"])
    tunnel, created = None, False
    try:
        _ensure_running(ctx, app_name)
        ctx.log("提醒: 免费且 CU 余额不为正时，Colab 可停掉 SSH 与绕过笔记本的网页入口。")
        usage = colab_cli.parse_usage(colab_cli.capture_colab(["usage"], timeout=60)[1])
<<<<<<< HEAD
        if usage["balance"] is not None and usage["balance"] <= 0.5: raise RuntimeError("CU 余额不足（" + str(usage["balance"]) + "），拒绝启动")
        if colab_cli.session_alive(app_name): raise RuntimeError("会话 [" + app_name + "] 已存在，先 down 再启动")
        backend, quota_project = colab_public_api.resolve_create_backend()
        if backend == "public_api":
            ctx.log("[1/4] 通过 Public API 拉起 " + cfg["gpu"] + " 实例: " + app_name)
            ctx.runtime_id = colab_public_api.create_runtime(app_name, cfg["gpu"], quota_project, timeout=300, retries=cfg["new_503_retries"], backoff=NEW_503_BACKOFF_S, abort=ctx.stop_event, on_output=lambda line: ctx.log(line, echo=False)).get("runtime_id", "")
        else:
            ctx.log("[1/4] 拉起 " + cfg["gpu"] + " 实例: " + app_name)
            new_env = {"COLAB_CLI_ASSIGN_RETRIES": os.environ.get("COLAB_CLI_ASSIGN_RETRIES") or NEW_INNER_ASSIGN_RETRIES}
            colab_cli.run_stream(["new", "-s", app_name, "--gpu", cfg["gpu"]], timeout=300, on_output=lambda line: ctx.log(line, echo=False), retry_on=colab_cli.BACKEND_503_RE, retries=cfg["new_503_retries"], backoff=NEW_503_BACKOFF_S, abort=ctx.stop_event, env=new_env)
=======
        if usage["balance"] is not None and usage["balance"] <= 0.5:
            raise RuntimeError("CU 余额不足（" + str(usage["balance"]) + "），拒绝启动")
        if colab_cli.session_alive(app_name):
            raise RuntimeError("会话 [" + app_name + "] 已存在，先 down 再启动")
        ctx.log("[1/4] 拉起 " + cfg["gpu"] + " 实例: " + app_name)
        colab_cli.run_stream(["new", "-s", app_name, "--gpu", cfg["gpu"]], timeout=300,
                             on_output=lambda line: ctx.log(line, echo=False),
                             retry_on=colab_cli.BACKEND_503_RE, retries=3, backoff=NEW_503_BACKOFF_S,
                             abort=ctx.stop_event)
>>>>>>> parent of f664b5b (feat: 新增异步任务网关、.env 自动加载与可配置 503 重试策略)
        colab_cli.invalidate_snapshots()
        for _ in range(6):
            if colab_cli.session_alive(app_name): break
            time.sleep(5)
        else: raise RuntimeError("会话未建立（配额/登录问题），中止")
        created = True
        _ensure_running(ctx, app_name, True)
        _mount_drive(ctx, cfg, app_name)
        _ensure_running(ctx, app_name, True)
        ctx.log("[3/4] 生成并执行 bootstrap（本地超时 %ss，就绪超时 %ss）" % (config.BOOTSTRAP_TIMEOUT_S, cfg["ready_timeout_sec"]))
        bootstrap_runner.run(ctx, app_name, cfg, _ensure_running)
        _ensure_running(ctx, app_name, True)
        if not port_free(cfg["local_port"]): raise RuntimeError("本地端口 " + str(cfg["local_port"]) + " 已被占用")
        ctx.log("[4/4] 建立 SSH 端口转发（本地端口 %s -> 远端端口 %s）" % (cfg["local_port"], cfg["remote_port"]))
        tunnel = spawn_ssh_tunnel(app_name, cfg); ctx.tunnel = tunnel; time.sleep(3)
        if tunnel.poll() is not None: raise RuntimeError("SSH 隧道建立失败 exit=" + str(tunnel.returncode))
        ctx.status, ctx.last_message = "running", "服务运行中"
        update_access_url(ctx, cfg)
        ctx.log("隧道已建立，服务运行中（访问地址见 Web 控制台）")
        keepalive_and_watchdog(ctx, cfg)
        if not ctx.stop_event.is_set() and not STOP_ALL.is_set(): flush_app_sync(app_name)
    except KeyboardInterrupt: print("\n收到中断，清理并销毁云端实例。")
    except Exception as exc:
        ctx.status, ctx.last_message = "error", _trim(str(exc))
        ctx.log("启动/运行失败 [" + app_name + "]: " + str(exc))
        traceback.print_exc(file=sys.stdout)
    finally:
        if tunnel is not None: ctx.tunnel = tunnel
        terminate_tunnel(ctx); drive_mount.finish(app_name)
        if ctx.cu_session_id > 0:
            user_store.end_cu_session(ctx.cu_session_id, ctx.end_reason or ctx.status or "stopped"); ctx.cu_session_id = 0
        try:
            if created or colab_cli.session_alive(app_name): safe_stop_session(app_name)
        except Exception as exc: print("清理失败: " + str(exc))
        with SESSION_LOCK:
            if SESSION_REGISTRY.get(app_name) is ctx: ctx.thread = None

def flush_app_sync(app_name: str) -> None:
    """正常关闭或闲置/配额自动关机前，尽力触发远端 h3_drive_sync.py --once 刷盘（不阻塞强行销毁）。"""
    cfg = config.load_apps().get(app_name)
    if not isinstance(cfg, dict) or cfg.get("provider") == "kaggle" or "h3_drive_sync.py" not in str(cfg.get("start_cmd") or ""): return
    if not colab_cli.session_alive(app_name): return
    ctx = SESSION_REGISTRY.get(app_name)
    if ctx is not None: ctx.log("停机前同步应用产物至 Google Drive...")
    colab_cli.capture_colab(
        ["exec", "-s", app_name, "--timeout", "35"],
        input_text="import os, subprocess\nif os.path.isfile('/content/h3_drive_sync.py'): subprocess.run(['python3', '/content/h3_drive_sync.py', '/content', '--once'], timeout=30)\n",
        timeout=45)

def request_stop(app_name: str) -> None:
    """优雅停止：先执行应用停机前同步刷盘，再销毁隧道与云端会话。"""
    flush_app_sync(config.validate_app_name(app_name))
    destroy_app(app_name, wait=True)

def destroy_app(app_name: str, wait: bool = False) -> None:
    """强制销毁：置位停止事件终止保活，立刻断隧道并 `colab stop`，不计心跳间隔。"""
    app_name = config.validate_app_name(app_name)
    ctx = SESSION_REGISTRY.get(app_name)
    if ctx is not None:
        ctx.stop_event.set(); ctx.drive_go.set(); terminate_tunnel(ctx)
        ctx.status, ctx.last_message = "stopping", "正在销毁实例"
    def worker():
        safe_stop_session(app_name)
        if ctx is not None and ctx.status not in {"error", "stopped"}: ctx.status, ctx.last_message = "stopped", "实例已销毁"
    if wait: worker(); return
    threading.Thread(target=worker, name="cryo-destroy-" + app_name, daemon=True).start()
