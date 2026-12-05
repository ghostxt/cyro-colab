# -*- coding: utf-8 -*-
"""SSH 隧道原语：本机密钥选择与端口探测（隧道进程组装见 `session_manager.spawn_ssh_tunnel`）。"""
from __future__ import annotations

import socket
import subprocess
from pathlib import Path


def ssh_identity() -> Path:
    """返回可用的 ed25519/ecdsa 私钥；缺失时生成 ed25519（Colab 拒收 ssh-rsa）。"""
    ssh_dir = Path.home() / ".ssh"
    ssh_dir.mkdir(mode=0o700, exist_ok=True)
    for name in ("id_ed25519", "id_ecdsa"):
        key = ssh_dir / name
        if key.exists():
            return key
    key = ssh_dir / "id_ed25519"
    print("未发现 ed25519/ecdsa 密钥，正在生成 ~/.ssh/id_ed25519（Colab 服务端拒收 ssh-rsa）。")
    subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-q", "-f", str(key)], check=True)
    return key


def port_free(port: int) -> bool:
    sock = socket.socket()
    try: sock.bind(("127.0.0.1", port)); return True
    except OSError: return False
    finally: sock.close()
