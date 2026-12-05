# -*- coding: utf-8 -*-
"""模块 1：Notebook (.ipynb) 智能解析转换器。

把 notebook 的 shell 单元静态转换为 CryoColab 应用配置：剥离 Colab 魔法命令、把 pip 改写为
远端可达的 `python3 -m pip`、提取模型直链与工作目录、识别服务启动命令，并按服务类型标注
`expose_mode`。可选再让 LLM 做一次结构化校正，任何 LLM 失败都回退静态结果。

所有网络/LLM 调用只在显式调用函数时发生，导入本模块不产生副作用；配置与安全校验统一复用
`cryo_colab.config`，测试只需 patch `config` 上的同名属性即可覆盖本模块。
"""
from __future__ import annotations

import json
import os
import re
import shlex
import urllib.parse
import urllib.request
from pathlib import Path
from typing import List, Optional

from . import config


def _unwrap_app_dict(parsed: dict, app_name: str = "") -> Optional[dict]:
    """兼容单应用配置 `{start_cmd: ...}` 与外层嵌套 `{"app-name": {start_cmd: ...}}` 两种 JSON 结构。"""
    if not isinstance(parsed, dict) or "cells" in parsed:
        return None
    if "start_cmd" in parsed:
        return parsed
    if app_name and isinstance(parsed.get(app_name), dict) and "start_cmd" in parsed[app_name]:
        return parsed[app_name]
    nested = [val for val in parsed.values() if isinstance(val, dict) and "start_cmd" in val]
    return nested[0] if len(nested) == 1 else None


def fetch_notebook(source: str, app_name: str = "") -> dict:
    """读取本地或远端 .ipynb/.json：本地仅限当前工作目录，远端只走 https 且限制 20MB。"""
    source = source.strip()
    if source.startswith(("http://", "https://")):
        if "github.com" in source and "/blob/" in source:
            source = source.replace("github.com", "raw.githubusercontent.com").replace("/blob/", "/")
        elif "colab.research.google.com/github/" in source:
            source = source.replace("colab.research.google.com/github/", "raw.githubusercontent.com/").replace("/blob/", "/")
        config._assert_public_https(source)
        opener = urllib.request.build_opener(config._SafeRedirect)
        req = urllib.request.Request(source, headers={"User-Agent": "CryoColab"})
        with opener.open(req, timeout=20) as resp:
            data = resp.read(config.NB_MAX_BYTES + 1)
        if len(data) > config.NB_MAX_BYTES:
            raise ValueError("notebook 超过 20MB 上限")
        parsed = json.loads(data.decode("utf-8"))
    elif source.startswith("{"):
        parsed = json.loads(source)
    else:
        path = Path(source).expanduser().resolve()
        cwd = Path.cwd().resolve()
        if path != cwd and cwd not in path.parents:
            raise ValueError("本地路径仅允许位于当前工作目录内")
        if path.suffix.lower() not in {".ipynb", ".json"} or not path.is_file():
            raise ValueError("本地文件必须是存在的 .ipynb 或 .json: " + source)
        parsed = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("不是有效的 JSON 对象")
    unwrapped = _unwrap_app_dict(parsed, app_name)
    if unwrapped is not None:
        return unwrapped
    if "cells" not in parsed:
        raise ValueError("不是带 cells 字段的 notebook JSON 或 start_cmd 应用配置 JSON")
    return parsed


def _split_chain(line: str) -> List[str]:
    """按 && / ; 切链，但不动引号内的分隔符；整行注释直接丢弃。"""
    if line.lstrip().startswith("#"):
        return []
    parts: List[str] = []
    buf: List[str] = []
    quote = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if line.startswith("&&", i) or ch == ";":
            parts.append("".join(buf).strip())
            buf = []
            i += 2 if line.startswith("&&", i) else 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf).strip())
    return [part for part in parts if part and not part.startswith("#")]


def _shell_line(raw: str) -> str:
    """归一化单行：去掉 ! 前缀，把 %pip/pip 改写为 python3 -m pip，其余魔法命令返回空串。"""
    line = raw.strip()
    if line.startswith("!"):
        line = line[1:].strip()
    # %pip / pip install 一律改写为远端可执行的 python3 -m pip；绝不生成 colab install。
    line = re.sub(r"^%pip3?(?=\s+install\b)", "python3 -m pip", line)
    line = re.sub(r"^pip3?(?=\s+install\b)", "python3 -m pip", line)
    if line.startswith("%cd"):
        return "cd" + line[3:]
    if line.startswith("%"):
        return ""
    return line


def _extract_dl_entry(line: str, current: str) -> Optional[str]:
    """从 wget/curl/aria2c 行提取 `https直链|绝对目录|文件名`，识别 -d/-P/-o/-O 等落盘参数。"""
    if not re.search(r"\b(?:wget|curl|aria2c)\b", line):
        return None
    ext_pat = "|".join(item.lstrip(".") for item in config.MODEL_EXTS)
    found = re.search(r"(https?://[^\s\"'<>]+?\.(?:" + ext_pat + r")(?:\?[^\s\"'<>]*)?)", line, re.IGNORECASE)
    if not found:
        return None
    url = found.group(1)
    fname = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
    dir_flag = re.search(r"(?:^|\s)(?:-d|-P|--dir)(?:=|\s+)([^\s\"'<>]+)", line)
    out_flag = re.search(r"(?:^|\s)(?:-O|-o|--out(?:put)?)(?:=|\s+)([^\s\"'<>]+)", line)
    dest = current
    if dir_flag:
        raw_dir = dir_flag.group(1).rstrip("/")
        dest = raw_dir if raw_dir.startswith("/") else current.rstrip("/") + "/" + raw_dir
    if out_flag:
        value = out_flag.group(1)
        if "/" in value or value.lower().endswith(config.MODEL_EXTS):
            parent = str(Path(value).parent)
            if parent and parent != ".":
                dest = parent if parent.startswith("/") else current.rstrip("/") + "/" + parent
            fname = Path(value).name
        else:
            fname = value
    if not fname or fname in {".", ".."}:
        return None
    return "%s|%s|%s" % (url, dest, fname)


def _extract_hf_entry(line: str, current: str) -> Optional[str]:
    """从 huggingface-cli / hf download 行提取等价 https 直链条目，选项顺序无关。"""
    if not re.search(r"\b(?:huggingface-cli|hf)\s+download\b", line):
        return None
    try:
        tokens = shlex.split(line)
    except ValueError:
        tokens = line.split()
    if "download" not in tokens:
        return None
    rest = tokens[tokens.index("download") + 1:]
    local_dir = current
    positional: List[str] = []
    i = 0
    while i < len(rest):
        token = rest[i]
        if token == "--local-dir" and i + 1 < len(rest):
            local_dir = rest[i + 1].rstrip("/")
            i += 2
        elif token.startswith("--local-dir="):
            local_dir = token.split("=", 1)[1].rstrip("/")
            i += 1
        elif token in {"--repo-type", "--revision", "--cache-dir", "--token", "--include", "--exclude"} and i + 1 < len(rest):
            i += 2
        elif token.startswith("-"):
            i += 1
        else:
            positional.append(token)
            i += 1
    if len(positional) < 2:
        return None
    repo, fpath = positional[0], positional[1]
    if not local_dir.startswith("/"):
        local_dir = current.rstrip("/") + "/" + local_dir
    return "https://huggingface.co/%s/resolve/main/%s|%s|%s" % (repo, fpath, local_dir, Path(fpath).name)


def parse_ipynb_static(nb_json: dict, gpu: str = "L4") -> dict:
    """纯静态解析：若已是直传应用配置 dict（含外层包裹）则直接归一化，否则遍历 code 单元提取配置。"""
    direct = _unwrap_app_dict(nb_json)
    if direct is not None:
        return config.normalize_cfg(direct, gpu or direct.get("gpu"))
    gpu = config.normalize_gpu(gpu)
    init: List[str] = []
    always: List[str] = []
    models: List[str] = []
    start_cmd, work_dir, current = "", "/content/app", "/content"
    port = 7860
    tunnel_re = re.compile(r"(cloudflared|localtunnel|ngrok|pinggy|bore\.pub|gradio\.live)")
    cd_re = re.compile(r"^cd\s+(\"[^\"]*\"|'[^']*'|\S+)(?:\s*(?:&&|;)\s*(.*))?$")
    port_re = re.compile(r"(?:--port|--listen-port|-p)\s*=?\s*(\d{2,5})")
    server_re = re.compile(r"(?:python3?\s+\S*(?:main\.py|app\.py|webui\.py|launch\.py)|llama-server|vllm\s+serve)\b")
    for cell in nb_json.get("cells", []):
        if cell.get("cell_type") != "code":
            continue
        source_obj = cell.get("source", [])
        raw_text = "".join(source_obj) if isinstance(source_obj, list) else str(source_obj)
        merged = re.sub(r"\\\s*\r?\n", " ", raw_text)
        for raw_line in merged.splitlines():
            line = _shell_line(raw_line)
            if not line or line.startswith(("#", "from google.colab", "drive.mount")):
                continue
            queue = _split_chain(line)
            while queue:
                part = queue.pop(0)
                if not part or tunnel_re.search(part):
                    continue
                matched = cd_re.match(part)
                if matched:
                    dest = matched.group(1).strip("'\"")
                    current = dest if dest.startswith("/") else current.rstrip("/") + "/" + dest
                    current = current.rstrip("/")
                    if current.startswith("/content/"):
                        work_dir = current
                    init.append("mkdir -p %s && cd %s" % (shlex.quote(current), shlex.quote(current)))
                    tail = (matched.group(2) or "").strip()
                    if tail:
                        queue = _split_chain(tail) + queue
                    continue
                aria = _extract_dl_entry(part, current)
                if aria:
                    models.append(aria)
                    continue
                hf_entry = _extract_hf_entry(part, current)
                if hf_entry:
                    models.append(hf_entry)
                    continue
                if server_re.search(part):
                    found_port = port_re.search(part)
                    if found_port:
                        port = int(found_port.group(1))
                    elif "main.py" in part and "--port" not in part:
                        port = 8188
                        part = part + " --port " + str(port)
                    start_cmd = "cd " + shlex.quote(current) + " && " + part
                    continue
                if re.match(r"^(sudo\s+)?apt(-get)?\s+", part):
                    always.append(part)
                    continue
                if re.match(r"^(python3?\s+)?pip3?\s+install\b", part):
                    part = re.sub(r"^(python3?\s+)?pip3?\s+install\b", "python3 -m pip install", part)
                if any(token in part for token in ("git clone", "pip install", "apt-get", "apt ", "uv pip", "mkdir ", "cp ", "mv ", "sed ")):
                    init.append(part)
    start = start_cmd or ("cd " + shlex.quote(work_dir) + " && python3 main.py --port " + str(port))
    cfg = {
        "gpu": gpu,
        "remote_port": port,
        "local_port": port,
        "idle_timeout_min": 20,
        "max_cu_cap": 5.0,
        "work_dir": work_dir,
        "always_cmd": " && ".join(always) if always else "true",
        "init_build_cmd": " && ".join(init) if init else "mkdir -p " + shlex.quote(work_dir),
        "aria2_models": list(dict.fromkeys(models)),
        "start_cmd": start,
        # 服务类型决定访问方式：llama-server/vllm 只映射端口，WebUI 入口脚本才追加公网隧道。
        "expose_mode": config._infer_expose_mode(start),
    }
    return config.normalize_cfg(cfg, gpu)


def parse_ipynb_llm(nb_json: dict, gpu: str = "L4") -> dict:
    """在静态结果之上询问 OpenAI 兼容接口；直传 JSON、无 key、网络或格式失败都回退静态结果。"""
    direct = _unwrap_app_dict(nb_json)
    if direct is not None:
        return config.normalize_cfg(direct, gpu or direct.get("gpu"))
    gpu = config.normalize_gpu(gpu)
    fallback = parse_ipynb_static(nb_json, gpu)
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return fallback
    api_base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    cells = ["".join(cell.get("source", [])) if isinstance(cell.get("source"), list) else str(cell.get("source", ""))
             for cell in nb_json.get("cells", []) if cell.get("cell_type") == "code"]
    prompt = (
        "只输出一个 JSON 对象，不要 Markdown。字段：gpu, remote_port, local_port, idle_timeout_min, "
        "max_cu_cap, work_dir, always_cmd, init_build_cmd, aria2_models, start_cmd。"
        "aria2_models 元素为 https直链|绝对目录|文件名。去掉隧道。不要写 colab install，构建用 pip。"
        "apt 行放 always_cmd。\n" + "\n---\n".join(cells)[:12000]
    )
    try:
        config._assert_public_https(api_base + "/chat/completions")
        req = urllib.request.Request(
            api_base + "/chat/completions",
            data=json.dumps({"model": model, "temperature": 0,
                             "messages": [{"role": "user", "content": prompt}]}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            content = json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"]
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.IGNORECASE)
        matched = re.search(r"\{[\s\S]*\}", content)
        parsed = json.loads(matched.group(0) if matched else content)
        for key, value in fallback.items():
            parsed.setdefault(key, value)
        parsed["gpu"] = config.normalize_gpu(str(parsed.get("gpu", gpu)))
        # 以合并后的 start_cmd 重新识别服务类型，避免 LLM 改写启动命令后暴露方式失真。
        parsed["expose_mode"] = config._infer_expose_mode(str(parsed.get("start_cmd") or ""))
        return config.normalize_cfg(parsed, gpu)
    except Exception as exc:
        print("⚠️ AI 解析失败，回退静态引擎: " + str(exc))
        return fallback
