# -*- coding: utf-8 -*-
"""模块 2：远端缓存构建与启动脚本生成（云盘缓存还原 -> 构建 -> 模型落位 -> 端口就绪即放行 -> 后台异步回写缓存）。"""
from __future__ import annotations

import hashlib, json, re, secrets, shlex, urllib.request
from typing import List

from . import config

DRIVE_MIN_FREE_KB = 5 * 1024 * 1024  # Drive 剩余空间低于 5GB 时不做模型缓存，避免写满报错
TAR_EXCLUDES = ("*.safetensors", "*.gguf", "*.ckpt", "*.pth", "*.pt", "*.bin", "*.onnx", "*.tar.gz")
PUBLIC_URL_PROBE = ("from pathlib import Path\n"
                    "for p in ('/content/.public_url', '/content/cryo_tunnel.log'):\n"
                    "    if Path(p).exists(): print(Path(p).read_text(errors='replace')[-8192:])\n")


def boot_probe_code(wait_sec: int = 40) -> str:
    """远端等待式探针：最多阻塞 wait_sec 秒，返回 BOOT_OK / BOOT_FAILED / BOOT_RUNNING+阶段（脚本僵死亦报失败）。"""
    return (
        "import os, pathlib, subprocess, time\n"
        "def _t(p, n=1500):\n"
        " try: return pathlib.Path(p).read_text(errors='replace')[-n:]\n"
        " except OSError: return ''\n"
        "def _tl():\n"
        " a = _t('/content/res/timeline.txt', 4000).strip().splitlines()[-1:]\n"
        " try:\n"
        "  if os.path.getmtime('/content/res/fetch.log') > (os.path.getmtime('/content/res/timeline.txt') if a else 0) + 2:\n"
        "   a += _t('/content/res/fetch.log', 600).strip().splitlines()[-1:]\n"
        " except OSError: pass\n"
        " return ' · '.join(a)\n"
        "def _alive():\n"
        " try: return subprocess.run(['pgrep','-f','/content/bootstrap.sh'], capture_output=True).returncode == 0\n"
        " except OSError: return True\n"
        "def _fail(reason):\n"
        " print('BOOT_FAILED ' + reason); print('stage=' + _t('/content/.boot_stage', 40).strip())\n"
        " for _p in ('/content/boot.log','/content/cryo_service.log','/content/res/timeline.txt','/content/res/fetch.log',\n"
        "            '/content/res/server.log','/content/res/build.txt','/content/res/build_cmake.log','/content/res/build_make.log'):\n"
        "  if os.path.exists(_p): print('--- ' + _p); print(_t(_p))\n"
        "end = time.time() + " + str(int(wait_sec)) + "\n"
        "while True:\n"
        " if os.path.exists('/content/.boot_done'): print('BOOT_OK cache=' + _t('/content/.cache_state', 16).strip()); break\n"
        " if os.path.exists('/content/.boot_rc'): _fail('rc=' + _t('/content/.boot_rc', 8).strip()); break\n"
        " if not _alive(): _fail('rc=missing(引导脚本已退出，未留下 .boot_rc)'); break\n"
        " if time.time() >= end:\n"
        "  print('BOOT_RUNNING stage=' + _t('/content/.boot_stage', 40).strip() + ' tl=' + _tl()); break\n"
        " time.sleep(2)\n")


BOOT_PROBE = boot_probe_code()


def resolve_llamacpp_urls() -> tuple:
    """本地预解析 b* 预发布资产对（优先 CUDA 12.8），失败回退固定构建。"""

    def build(tag: str, cuda: str) -> tuple:
        base = "https://github.com/ggml-org/llama.cpp/releases/download/" + tag + "/"
        return (base + "llama-" + tag + "-bin-ubuntu-cuda-" + cuda + "-x64.tar.gz",
                base + "cudart-llama-" + tag + "-bin-ubuntu-cuda-" + cuda + "-x64.tar.gz")

    try:
        req = urllib.request.Request(config.LLAMA_RELEASES_API, headers={
            "User-Agent": "CryoColab", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
        bin_re = re.compile(r"^llama-(b\d+)-bin-ubuntu-cuda-([0-9.]+)-x64\.tar\.gz$")
        candidates = {}
        for release in releases:
            names = {asset.get("name", "") for asset in release.get("assets", [])}
            for name in names:
                matched = bin_re.match(name)
                if not matched:
                    continue
                tag, cuda = matched.group(1), matched.group(2)
                cudart = "cudart-llama-" + tag + "-bin-ubuntu-cuda-" + cuda + "-x64.tar.gz"
                if cudart in names and cuda not in candidates:
                    candidates[cuda] = tag
        if candidates:
            cuda = config.LLAMA_PINNED_CUDA if config.LLAMA_PINNED_CUDA in candidates else sorted(candidates)[0]
            return build(candidates[cuda], cuda)
    except Exception as exc:
        print("⚠️ 解析 llama.cpp release 失败，回退 " + config.LLAMA_PINNED_TAG + ": " + str(exc))
    return build(config.LLAMA_PINNED_TAG, config.LLAMA_PINNED_CUDA)


def _llama_setup_lines() -> List[str]:
    """下载 bin/cudart 成对资产，动态发现解压后的版本化目录并导出 env.sh。"""
    bin_url, cudart_url = resolve_llamacpp_urls()
    return [
        "mkdir -p /content/llm",
        "curl -fsSL --retry 3 -o /tmp/llama-bin.tar.gz " + shlex.quote(bin_url),
        "curl -fsSL --retry 3 -o /tmp/llama-cudart.tar.gz " + shlex.quote(cudart_url),
        "tar -xzf /tmp/llama-bin.tar.gz -C /content/llm",
        "tar -xzf /tmp/llama-cudart.tar.gz -C /content/llm",
        "LLAMA_SERVER=$(find /content/llm -type f -name llama-server | head -n 1)",
        "CUDART_SO=$(find /content/llm -type f -name 'libcudart.so*' | head -n 1)",
        "CUDART_LIB=$(dirname \"$CUDART_SO\")",
        "[ -n \"$LLAMA_SERVER\" ] && [ -n \"$CUDART_SO\" ] || { echo LLAMA_LAYOUT_NOT_FOUND; exit 1; }",
        "chmod +x \"$LLAMA_SERVER\"",
        "printf 'export LLAMA_BIN=%s\\nexport LD_LIBRARY_PATH=%s:%s/../lib:${LD_LIBRARY_PATH:-}\\n' "
        "\"$LLAMA_SERVER\" \"$CUDART_LIB\" \"$(dirname \"$LLAMA_SERVER\")\" > /content/llm/env.sh",
    ]


def _new_heredoc_tag(prefix: str, body: str) -> str:
    """生成随机 heredoc 分界符；碰撞时拒绝生成，避免启动命令被截断。"""
    tag = prefix + "_" + secrets.token_hex(8)
    if tag in body:
        raise ValueError("heredoc 分界符碰撞，拒绝生成")
    return tag


def _cloudflared_tunnel_lines(remote_port: int) -> List[str]:
    """补齐 cloudflared、拉起临时公网隧道并轮询日志；约 15s 未拿到地址只记待定，不中断引导。"""
    return [
        "if ! command -v cloudflared > /dev/null 2>&1; then",
        "  curl -fsSL --retry 3 -o /usr/local/bin/cloudflared "
        "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 "
        "&& chmod +x /usr/local/bin/cloudflared || echo CLOUDFLARED_INSTALL_FAILED",
        "fi",
        "rm -f /content/.public_url",
        "rm -f /content/cryo_tunnel.log && nohup cloudflared tunnel --no-autoupdate --url "
        + shlex.quote("http://127.0.0.1:" + str(remote_port)) + " > /content/cryo_tunnel.log 2>&1 < /dev/null &",
        "PUBLIC_URL=",
        "for _ in $(seq 1 15); do",
        "  PUBLIC_URL=$(grep -Eo 'https://[a-zA-Z0-9-]+\\.trycloudflare\\.com' "
        "/content/cryo_tunnel.log 2>/dev/null | head -n 1 || true)",
        "  if [ -n \"$PUBLIC_URL\" ]; then break; fi",
        "  sleep 1",
        "done",
        "if [ -n \"$PUBLIC_URL\" ]; then",
        "  printf '%s\\n' \"$PUBLIC_URL\" > /content/.public_url",
        "  echo TUNNEL_READY",
        "else",
        "  echo TUNNEL_PENDING",
        "fi",
    ]


def _drive_lines(cache_dir: str, cache_models: bool) -> List[str]:
    """探测 Drive 与剩余空间；空间不足时只降级（DECIDED），不中断引导。"""
    return [
        "DRIVE_READY=0",
        "MODEL_CACHE=0",
        "if [ -d /content/drive/MyDrive ]; then",
        "  mkdir -p \"$MODELCACHE\" && rm -f \"$CACHE/workspace.tar.zst.tmp\" \"$MODELCACHE\"/*.tmp 2>/dev/null || true",
        "  FREE_KB=$(df -Pk " + shlex.quote(cache_dir) + " 2>/dev/null | awk 'NR==2{print $4}')",
        "  if [ \"${FREE_KB:-0}\" -ge " + str(DRIVE_MIN_FREE_KB) + " ]; then",
        "    DRIVE_READY=1",
        "    MODEL_CACHE=" + ("1" if cache_models else "0"),
        "    echo DRIVE_READY",
        "  else",
        "    echo \"DRIVE_SPACE_LOW free_kb=${FREE_KB:-0}\"",
        "  fi",
        "else",
        "  echo DRIVE_MISSING",
        "fi",
    ]


def _model_lines(index: int, url: str, dest: str, out: str) -> List[str]:
    """单个模型的三段式处理：命中 Drive 缓存直接落位，否则登记到 aria2c 输入清单。"""
    stage_dir = config.STAGE + "/" + str(index)
    cached = "\"$MODELCACHE\"/" + out
    target = shlex.quote(dest + "/" + out)
    return [
        "mkdir -p " + shlex.quote(dest),
        "if [ \"$MODEL_CACHE\" = 1 ] && [ -s " + cached + " ]; then",
        "  echo MODEL_CACHE_HIT_" + str(index),
        "  cp -f " + cached + " " + target + " 2>/dev/null || ln -sf " + cached + " " + target,
        "else",
        "  mkdir -p " + shlex.quote(stage_dir),
        "  printf '%s\\n  dir=%s\\n  out=%s\\n' " + shlex.quote(url) + " "
        + shlex.quote(stage_dir) + " " + shlex.quote(out) + " >> /tmp/cryo_models.txt",
        "fi",
    ]


def _model_move_lines(index: int, dest: str, out: str) -> List[str]:
    """下载结束后先移入本地目标目录放行启动，开启缓存时登记到就绪后后台异步回写队列。"""
    staged = shlex.quote(config.STAGE + "/" + str(index) + "/" + out)
    cached = "\"$MODELCACHE\"/" + out
    target = shlex.quote(dest + "/" + out)
    return [
        "if [ -f " + staged + " ]; then",
        "  mv -f " + staged + " " + target,
        "  if [ \"$MODEL_CACHE\" = 1 ]; then",
        "    NEED_MODEL_SAVE=1",
        "    cat >> /content/cryo_cache_save.sh << 'CRYO_MSAVE_" + str(index) + "'",
        "rm -f " + cached + ".tmp && cp -f " + target + " " + cached + ".tmp && mv -f "
        + cached + ".tmp " + cached + " || { rm -f " + cached + ".tmp; CACHE_OK=0; }",
        "CRYO_MSAVE_" + str(index),
        "  fi",
        "elif [ ! -s " + target + " ]; then",
        "  echo MODEL_MISSING_" + str(index) + "; exit 1",
        "fi",
    ]


def _cache_tar_lines(work_dir: str, cache_paths: List[str], indent: str = "") -> List[str]:
    """把工作区、venv、新增 pip 包与 cache_paths 打成 zstd 缓存包（排除权重后缀）。"""
    raw_members = [work_dir, "/content/cryo-venv", *cache_paths]
    members = list(dict.fromkeys("content/" + p.strip("/").split("/", 1)[1] for p in raw_members))
    excludes = " ".join("--exclude=" + shlex.quote(item) for item in TAR_EXCLUDES)
    return [
        indent + "rm -f \"$CACHE/workspace.tar.zst.tmp\"",
        indent + "if { tar -I 'zstd -3' --warning=no-file-changed " + excludes + " -cf \"$CACHE/workspace.tar.zst.tmp\" -C / "
        + " ".join(members) + " -T /tmp/cryo_new_pkgs.txt 2>/tmp/cryo_tar_err.log || [ $? -eq 1 ]; } "
        "&& rm -f \"$CACHE/build.stamp\" && mv -f \"$CACHE/workspace.tar.zst.tmp\" \"$CACHE/workspace.tar.zst\" "
        "&& printf '%s' \"$STAMP\" > \"$CACHE/build.stamp\"; then",
        indent + "  echo CACHE_DONE",
        indent + "else",
        indent + "  echo TAR_WARN_IGNORED; head -n 3 /tmp/cryo_tar_err.log || true; rm -f \"$CACHE/workspace.tar.zst.tmp\"; CACHE_OK=0",
        indent + "fi"]


def generate_remote_bootstrap(app_name: str, cfg: dict) -> str:
    """生成幂等的远端引导脚本：Drive 缓存还原 -> 构建 -> 模型缓存/下载 -> 就绪校验 -> 回写缓存。"""
    cfg = config.normalize_cfg(cfg)
    app_name = config.validate_app_name(app_name)
    cache_dir = "/content/drive/MyDrive/ColabCache/" + app_name
    work_dir = cfg["work_dir"]
    init_cmd = cfg["init_build_cmd"]
    if "__LLAMACPP_SETUP__" in init_cmd:
        init_cmd = init_cmd.replace("__LLAMACPP_SETUP__", "\n".join(_llama_setup_lines()))
    intent = "|".join([work_dir, init_cmd, "\n".join(cfg["aria2_models"]),
                       "\n".join(cfg["cache_paths"]), str(cfg["cache_models_to_drive"])])
    stamp = hashlib.sha256(intent.encode("utf-8")).hexdigest()[:16]
    port = int(cfg["remote_port"])
    lines: List[str] = []
    add = lines.append
    add("#!/bin/bash")
    add("set -e")
    add("export DEBIAN_FRONTEND=noninteractive")
    add("CACHE=" + shlex.quote(cache_dir))
    add("MODELCACHE=\"$CACHE/models\"")
    add("WORK=" + shlex.quote(work_dir))
    add("VENV=" + shlex.quote(config.VENV))
    add("STAGE=" + shlex.quote(config.STAGE))
    add("STAMP=" + shlex.quote(stamp))
    add("stage() { echo \"STAGE:$1\"; printf '%s' \"$1\" > /content/.boot_stage; }")
    # 脚本自己保证退出时一定留下 .boot_rc：内核重启 / SIGHUP 杀掉外层包装时也能被探针看到。
    add("rm -f /content/.boot_done /content/.boot_stage /content/.boot_rc /content/.cache_state")
    add("finish() { _rc=$?; printf '%s' \"$_rc\" > /content/.boot_rc; exit \"$_rc\"; }")
    add("trap finish EXIT")
    add("trap 'exit 130' INT TERM HUP")
    add("stage apt")
    add("apt-get update -qq && apt-get install -y -qq aria2 zstd curl python3-venv > /dev/null")
    add("stage always")
    add(cfg["always_cmd"])
    add("stage drive")
    lines.extend(_drive_lines(cache_dir, bool(cfg["cache_models_to_drive"])))
    add("RESTORED=0")
    add("if [ \"$DRIVE_READY\" = 1 ] && [ -s \"$CACHE/workspace.tar.zst\" ] "
        "&& [ \"$(cat \"$CACHE/build.stamp\" 2>/dev/null || true)\" = \"$STAMP\" ]; then")
    add("  stage cache_restore")
    add("  echo CACHE_HIT_RESTORE")
    add("  if tar -I zstd -xf \"$CACHE/workspace.tar.zst\" -C /; then")
    add("    RESTORED=1")
    add("  else")
    add("    echo CACHE_CORRUPT_REBUILD")
    add("    rm -f \"$CACHE/workspace.tar.zst\" \"$CACHE/build.stamp\"")
    add("  fi")
    add("fi")
    add("if [ \"$RESTORED\" = 0 ]; then")
    add("  stage build")
    add("  echo FIRST_RUN_BUILD")
    add("  python3 -m venv --system-site-packages \"$VENV\" "
        "|| python3 -m venv --system-site-packages --without-pip \"$VENV\"")
    add("  export PATH=\"$VENV/bin:$PATH\"")
    add("  touch /tmp/cryo_pip_marker")
    add("  sleep 1")
    for line in init_cmd.splitlines():
        add(line)
    add("  find /usr/local/lib/python3*/dist-packages \\( -type f -o -type l \\) -cnewer /tmp/cryo_pip_marker "
        "2>/dev/null | sed 's#^/##' > /tmp/cryo_new_pkgs.txt || true")
    add("fi")
    add("stage models")
    add("rm -rf \"$STAGE\" && mkdir -p \"$STAGE\"")
    add(": > /tmp/cryo_models.txt")
    for index, item in enumerate(cfg["aria2_models"]):
        url, dest, out = item.split("|", 2)
        lines.extend(_model_lines(index, url, dest, out))
    add("DL_PID=")
    add("if [ -s /tmp/cryo_models.txt ]; then")
    add("  echo ARIA2_START")
    add("  aria2c -i /tmp/cryo_models.txt -x 16 -s 16 -k 1M --continue=true --allow-overwrite=true "
        "--auto-file-renaming=false --conditional-get=true --console-log-level=warn &")
    add("  DL_PID=$!")
    add("fi")
    add("if [ -n \"${DL_PID:-}\" ]; then echo WAIT_MODELS; wait \"$DL_PID\"; fi")
    add("NEED_MODEL_SAVE=0")
    add("printf '#!/bin/bash\\nCACHE=%s\\nMODELCACHE=\"$CACHE/models\"\\nSTAMP=%s\\nCACHE_OK=1\\n' "
        + shlex.quote(cache_dir) + " " + shlex.quote(stamp) + " > /content/cryo_cache_save.sh")
    for index, item in enumerate(cfg["aria2_models"]):
        _, dest, out = item.split("|", 2)
        lines.extend(_model_move_lines(index, dest, out))
    add("rm -rf \"$STAGE\"")
    start_tag = _new_heredoc_tag("CRYO_START_EOF", cfg["start_cmd"])
    add("cat > /content/cryo_start.sh << '" + start_tag + "'")
    add("#!/bin/bash")
    add("set -e")
    add("cd " + shlex.quote(work_dir))
    add("export PATH=" + shlex.quote(config.VENV + "/bin") + ":$PATH")
    add(cfg["start_cmd"])
    add(start_tag)
    add("chmod +x /content/cryo_start.sh")
    add("nohup bash /content/cryo_start.sh > /content/cryo_service.log 2>&1 < /dev/null &")
    add("SVC_PID=$!")
    add("stage wait_service")
    add("sleep 3")
    add("if ! kill -0 \"$SVC_PID\" 2>/dev/null; then")
    add("  echo SERVICE_EXITED")
    add("  tail -n 50 /content/cryo_service.log || true")
    add("  exit 1")
    add("fi")
    add("READY_OK=0")
    add("for _ in $(seq 1 " + str(max(1, int(cfg["ready_timeout_sec"]) // 2)) + "); do")
    health = shlex.quote("http://127.0.0.1:" + str(port) + "/health")
    root = shlex.quote("http://127.0.0.1:" + str(port))
    add("  if curl -fsS " + health + " >/dev/null 2>&1 || curl -fsS " + root + " >/dev/null 2>&1; then"
        " READY_OK=1; break; fi")
    add("  kill -0 \"$SVC_PID\" 2>/dev/null || { echo SERVICE_EXITED; tail -n 50 "
        "/content/cryo_service.log || true; exit 1; }")
    add("  sleep 2")
    add("done")
    add("if [ \"$READY_OK\" != 1 ]; then")
    add("  echo \"SERVICE_NOT_READY timeout=" + str(int(cfg["ready_timeout_sec"])) + "s\"")
    add("  tail -n 20 /content/res/timeline.txt 2>/dev/null || true")
    add("  tail -n 80 /content/cryo_service.log || true")
    add("  exit 1")
    add("fi")
    if cfg["expose_mode"] == "trycloudflare":
        lines.extend(_cloudflared_tunnel_lines(port))
    add("if [ \"$DRIVE_READY\" = 1 ] && { [ \"$RESTORED\" = 0 ] || [ \"$NEED_MODEL_SAVE\" = 1 ]; }; then")
    add("  if [ \"$RESTORED\" = 0 ]; then cat >> /content/cryo_cache_save.sh << 'CRYO_WSAVE_EOF'")
    add("echo STAGE:cache_save")
    lines.extend(_cache_tar_lines(work_dir, cfg["cache_paths"]))
    add("CRYO_WSAVE_EOF\n  fi")
    add("  echo 'printf \"%s\" \"$([ \"$CACHE_OK\" = 1 ] && echo done || echo failed)\" > /content/.cache_state'"
        " >> /content/cryo_cache_save.sh")
    add("  printf 'saving' > /content/.cache_state")
    add("  setsid nohup bash /content/cryo_cache_save.sh >/content/cryo_cache.log 2>&1 < /dev/null &")
    add("fi")
    add("stage ready")
    add("touch /content/.boot_done")
    add("echo BOOTSTRAP_DONE")
    return "\n".join(lines) + "\n"
