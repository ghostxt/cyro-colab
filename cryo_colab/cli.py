# -*- coding: utf-8 -*-
"""命令行入口：`import` / `up` / `down` / `status` / `delete` / `drive` / `web` 的薄分发层。

解析与持久化分别委托给 `notebook_parser` 与 `config`，会话动作委托给 `session_manager`，
Web 启动委托给 `web_console`；本模块只保留参数数量校验与退出码约定。
访问地址与 Drive 授权链接只在 Web 控制台展示，终端不打印任何 URL。
"""
from __future__ import annotations

import getpass
import json
import sys

from . import colab_cli, config, drive_mount, notebook_parser, session_manager, user_store, web_console


def cli_import(name: str, source: str, gpu: str = "") -> None:
    raw = notebook_parser.fetch_notebook(source, name)
    effective_gpu = gpu or (str(raw.get("gpu") or "L4") if "cells" not in raw else "L4")
    cfg = notebook_parser.parse_ipynb_static(raw, effective_gpu)
    apps = config.load_apps()
    apps[config.validate_app_name(name)] = cfg
    config.save_apps(apps)
    print(json.dumps(cfg, indent=2, ensure_ascii=False))


def cli_status(name: str = "") -> None:
    usage = colab_cli.cached_capture(["usage"], ttl=web_console.SNAPSHOT_TTL, timeout=60)[1]
    active = colab_cli.parse_active_sessions(colab_cli.cached_capture(["sessions"], ttl=web_console.SNAPSHOT_TTL)[1])
    apps = config.load_apps()
    if name:
        name = config.validate_app_name(name)
        if name not in apps:
            config._die("未找到应用 " + name, 1)
        ctx = session_manager.SESSION_REGISTRY.get(name)
        ep = web_console._endpoint_payload(apps[name], ctx)
        if name in active and ep["status"] in {"idle", "stopped"}:
            ep["status"] = "running"
        print(json.dumps({"app_name": name, "session_alive": name in active,
                          "status": ep["status"], "stage": ep["stage"],
                          "last_message": ep["last_message"], "expose_mode": ep["expose_mode"],
                          "has_drive_auth": bool(ep["drive_auth_url"]),
                          "usage": usage.strip()}, indent=2, ensure_ascii=False))
        return
    print(json.dumps({"active_sessions": active, "apps": list(apps.keys()),
                      "usage": usage.strip()}, indent=2, ensure_ascii=False))


def cli_drive(name: str) -> None:
    """放行等待中的 Drive 授权；无等待中的挂载时清掉失败记忆，让下次启动重试。"""
    name = config.validate_app_name(name)
    if drive_mount.get(name) is None:
        drive_mount.UNCONSENTED.discard(name)
        print("[" + name + "] 已清除 Drive 授权失败记录，下次启动会重新尝试；链接只会在 Web 控制台展示。")
        return
    session_manager.get_or_create_context(name).drive_go.set()
    print("已通知 [" + name + "] 继续挂载；未完成授权时请到 Web 控制台点开链接完成授权。")


def cli_delete(name: str) -> None:
    name = config.validate_app_name(name)
    apps = config.load_apps()
    if name not in apps:
        config._die("未找到应用 " + name, 1)
    if colab_cli.session_alive(name):
        session_manager.request_stop(name)
    apps.pop(name, None)
    config.save_apps(apps)
    print("已删除应用 " + name)


def cli_destroy(name: str) -> None:
    """强制销毁：同步等 `colab stop` 完成，立刻回到 0 CU。"""
    name = config.validate_app_name(name)
    session_manager.destroy_app(name, wait=True)
    print("[" + name + "] 已强制销毁；云端会话与保活均已结束。")


def cli_passwd(username: str = "admin") -> None:
    """交互式或从标准输入读取新密码，创建或重置用户并使历史会话失效（不回显密码值）。"""
    uname = user_store.validate_username(username or "admin")
    if getattr(sys.stdin, "isatty", lambda: False)():
        first = getpass.getpass("输入 [" + uname + "] 的新密码 (至少 8 位): ")
        second = getpass.getpass("再次确认新密码: ")
        if first != second:
            config._die("两次输入的密码不一致", 1)
        pwd = first
    else:
        pwd = sys.stdin.readline().rstrip("\r\n")
    try:
        info = user_store.upsert_cli_password(uname, pwd)
    except ValueError as exc:
        config._die(str(exc), 1)
    print("账号 [" + info["username"] + "] (角色: " + info["role"] + ") 密码已更新，历史登录会话已失效。")


def cli_users() -> None:
    """列出所有用户与累计 CU 消耗摘要（不含密码哈希）。"""
    print(json.dumps(user_store.list_users(), indent=2, ensure_ascii=False))


def main() -> None:
    argv = sys.argv[1:]
    command = argv[0] if argv else "web"
    if command == "web":
        web_console.serve(int(argv[1]) if len(argv) >= 2 and argv[1].isdigit() else 0)
    elif command == "up" and len(argv) >= 2:
        session_manager.launch_app(argv[1])
    elif command in {"down", "stop"} and len(argv) >= 2:
        session_manager.request_stop(argv[1])
    elif command in {"destroy", "kill"} and len(argv) >= 2:
        cli_destroy(argv[1])
    elif command == "drive" and len(argv) >= 2:
        cli_drive(argv[1])
    elif command == "status":
        cli_status(argv[1] if len(argv) >= 2 else "")
    elif command in {"delete", "rm"} and len(argv) >= 2:
        cli_delete(argv[1])
    elif command == "import" and len(argv) >= 3:
        cli_import(argv[1], argv[2], argv[3] if len(argv) > 3 else "")
    elif command in {"passwd", "reset-password"}:
        cli_passwd(argv[1] if len(argv) >= 2 else "admin")
    elif command == "users":
        cli_users()
    else:
        config._die("用法: CryoColab.py [web [PORT]|up NAME|down NAME|destroy NAME|drive NAME|status [NAME]|"
                    "delete NAME|import NAME SOURCE [GPU]|passwd [USER]|users]", 2)
