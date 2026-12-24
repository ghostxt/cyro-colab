# CryoColab 模块化终版方案（google-colab-cli 0.7.5 核实版）

> 本文是经外部依赖核实与单元测试校验后的终版方案。工作区已拆分为 `cryo_colab/` 包：`CryoColab.py` 只保留 < 80 行薄入口，`pyproject.toml` 声明标准包元数据与 `cryo-colab` 命令。文末逐字嵌入当前 `CryoColab.py`；`tests/test_cryo_colab.py` 会读取本文件，断言嵌入代码与入口文件完全一致，并校验模块化目录、职责说明、CLI/Web 使用方式与已核实命令不再包含被证伪的内容。

---

## 1. 目标与范围

CryoColab 是一个模块化 Python 工具，把以下能力收敛到同一进程：

1. **命令行一键启停**：`import` / `up` / `down` / `web`，既可用安装后的 `cryo-colab` 命令，也可用仓库根的 `./CryoColab.py` 薄入口。
2. **Notebook 自动转换**：把 GitHub、Colab 分享链接或本地 `.ipynb` 转成可复用的 `apps.json` 配置；提供静态正则引擎与可选 AI 引擎。
3. **远端首次构建 + 云盘缓存**：首次运行在 Colab VM 内建环境、拉模型并写 Drive 缓存，后续按指纹命中缓存。
4. **双重保活与防烧钱止损**：SSH 隧道 + 心跳探针；闲置超时或 CU 预算触顶立即销毁实例。
5. **Web 控制台**：监听 `0.0.0.0:9000`（用 `cryo-colab web 19443` 或 `CRYO_WEB_PORT` 改端口，兼容 `127.0.0.1:9000`），查看余额/会话、导入 Notebook 或 JSON 配置、拉起/查看状态/关闭/删除应用；`/api/status` 的 `endpoints` 统一展示每个应用的访问地址。

不实现：任务队列、数据库、多账号配额池、指标系统、未发布的 CLI 接口、写死的 CU 价目表，以及“45 秒极速开机”一类与数十 GB 权重冷启动相矛盾的承诺。

---

## 2. 外部依赖核实结论

### 2.1 google-colab-cli 0.7.5

- PyPI 包 `google-colab-cli` 最新版为 **0.7.5**，官方仓库 `googlecolab/google-colab-cli`；仅支持 **Linux/macOS**（WSL2 属 Linux），命令行要求 **Python>=3.12**。
- 已发布 wheel 中确实存在 `new`、`sessions`、`stop`、`exec`、`upload`、`drivemount`、`usage`、`ssh --proxy-mode`。
- **本机没有“先执行登录子命令”这一步**：`colab auth` 是隐藏子命令，作用是在**已有 VM** 内注入 GCP 凭据；本机认证由全局 `--auth {oauth2,adc}`（默认 oauth2）在第一次访问后端的命令上触发浏览器授权。无会话时执行 `colab auth` 只会失败或误导，初始化流程不得包含它。
- `colab exec` **不接受位置参数代码**：代码只从 stdin 或 `-f` 读取；默认 `--timeout 30` 秒是“无输出看门狗”。长构建必须显式 `--timeout 0`，并由本地硬超时兜底（本项目 bootstrap 为 3600 秒 + 60 秒余量）。
- `colab install` 是**本机 CLI 子命令**；远端 VM 的 shell 内**没有 `colab` 可执行文件**。所有远端构建统一使用 `python3 -m pip install`，绝不把本机子命令写进 bootstrap。
- `colab new --gpu` 对未知值会静默映射到最贵的 A100；本项目在 CLI、Web、导入三个入口统一做 GPU 白名单校验（T4/L4/G4/A100/H100）。
- `colab sessions` 的空列表横幅是 `[colab] No active sessions found on server.`；真实会话行格式为 `[name] endpoint | Hardware: ...`。存在性判断必须排除横幅并精确匹配 `[name]`，不能用裸子串。
- `colab usage` 固定输出 `Current balance`、`Usage rate: X.XX/hr`、`Active assignments` 三行；余额与费率从实测输出解析。
- `colab ssh --proxy-mode` 在会话缺失时会**自动新建实例**；建立隧道前必须二次确认停止标志与 `session_alive`，否则“停止后又被拉起一台计费实例”。

### 2.2 llama.cpp 预编译资产

- `releases/latest` 指向稳定标签，稳定标签没有 CUDA 二进制；带二进制的发布都是 `b<编号>` 预发布。
- 资产名形如 `llama-b12224-bin-ubuntu-cuda-12.8-x64.tar.gz`，CUDA 运行时在成对资产 `cudart-llama-b12224-bin-ubuntu-cuda-12.8-x64.tar.gz` 中。
- 两个归档解压后分别是 `llama-<tag>/` 与 `cudart-llama-<tag>-bin-.../` 的**版本化子目录**，不存在固定的 `bin/`、`lib/` 布局。
- 实现策略：抓取 GitHub Releases API，按正则 `^llama-(b\d+)-bin-ubuntu-cuda-([0-9.]+)-x64\.tar\.gz$` 过滤，优先 CUDA 12.8，找不到配对 cudart 才回退固定 `b12224`；远端解压两个包后用 `find` 动态定位 `llama-server` 与 `libcudart.so*`，生成 `/content/llm/env.sh`（导出 `LLAMA_BIN` 与 `LD_LIBRARY_PATH`），发现失败显式输出 `LLAMA_LAYOUT_NOT_FOUND` 并中止。

### 2.3 默认 HuggingFace 权重

- 原扩散权重文件名已失效（404）；同仓库实存且可用的是 `diffusion_models/minimax_h3_fl2va_pruned-w4a8_convrot_pruned.safetensors`，默认配置已改用后者。
- 其余三条默认直链（Qwen3-VL 文本编码器、MiniMax-H3 VAE、Qwen3.8-27B GGUF）经 HEAD 核实为 200。
- 需要区分两件事：直链/对象存在有 HTTP 证据；该扩散权重能否被具体 ComfyUI 工作流加载没有实机证据，不能混为一谈。

### 2.4 SSH、免费额度与密钥

- 已发布 CLI 的 SSH 用户是 `root`，主机名只是 ProxyCommand 桥接下的标签；服务端**拒收全部 ssh-rsa**，只接受 ed25519/ecdsa。
- `ProxyCommand` 在非登录 shell 中执行，必须使用 `shutil.which("colab")` 得到的**绝对路径**，否则 `~/.local/bin` 不在 PATH 时会 `command not found`。
- 隧道固定使用专用 `~/.ssh/id_ed25519`（缺失时自动生成），并带 `-i`、`IdentitiesOnly=yes`、`ExitOnForwardFailure=yes`、`ServerAliveInterval/CountMax`、`StrictHostKeyChecking=no`、`UserKnownHostsFile=/dev/null`。
- Colab 平台策略：**免费且 CU 余额不为正时，SSH 与绕过笔记本的网页入口可能被停掉**；付费且余额为正才解除。这不是脚本缺陷，使用说明必须写明。

### 2.5 CU 计费口径

- 原方案的四档费率未经官方价目核实，只保留为 `colab usage` 解析失败时的兜底估计，并在日志中显式标注“兜底未核实”。
- 每轮心跳优先使用 `Usage rate: X.XX/hr` 的实测账户合计速率积分；余额过低（≤0.5 CU）拒绝启动，从源头降低欠费风险。

---

## 3. 本地初始化（只需一次）

```bash
# 0. 安装本工作区（pyproject.toml 会注册 cryo-colab 命令）
python3 -m pip install -e .

# 1. 安装官方 Colab CLI 与可选 Web 依赖（Python>=3.12；仅 Linux/macOS/WSL2）
uv tool install google-colab-cli
python3 -m pip install fastapi uvicorn pydantic

# 2. 确认 CLI 可被绝对路径定位（ProxyCommand 依赖）
which colab

# 3. 第一次访问后端时按默认 --auth oauth2 弹出浏览器授权
colab usage

# 4. 准备 ed25519 密钥（Colab 服务端不接受 ssh-rsa）
mkdir -p ~/.ssh && chmod 700 ~/.ssh
[ -f ~/.ssh/id_ed25519.pub ] || [ -f ~/.ssh/id_ecdsa.pub ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
```

要点：

1. 不要在没有会话时运行隐藏的 auth 子命令；它不是本机登录，只用于给**已有 VM**注入 GCP 凭据。本机登录由第一次需要后端的命令触发 oauth2 浏览器授权。
2. `fastapi/uvicorn/pydantic` 是可选的：未安装时包仍可导入、运行 `import`/`up`/`down` 与全部单元测试；只有启动 `web` 时会提示安装。
3. 首次 `drivemount` 的 `dfs_ephemeral` 授权链接会打印到**终端**并阻塞等待。CryoColab 把该子进程脱离控制终端，把链接只交给 Web 控制台展示；账号授权过一次后不再需要人工。
4. 免费且 CU 余额不为正时，SSH 与本地入口可能被回收；需要稳定隧道时使用余额为正的付费额度。

---

## 4. CLI / Web 使用

安装后优先使用 `cryo-colab` 命令；仓库根的 `CryoColab.py` 是等价的薄入口。`apps.json` 与 `CryoColab.py` 同级，首次运行自动生成默认配置。

```bash
# 仓库根薄入口首次使用先加执行位（已安装时也可直接用 cryo-colab）
chmod +x CryoColab.py

# 导入任意 Notebook（GitHub blob 会自动转 raw，本地路径限制在当前目录内）
cryo-colab import my-app https://github.com/org/repo/blob/main/demo.ipynb L4

# 从 0 CU 拉起默认应用；Ctrl+C 或 down 会销毁实例
cryo-colab up deepseek
cryo-colab up qwen2.5-7b-l4

# 立即销毁实例，回到 0 CU
cryo-colab down deepseek

# 兼容旧用法：薄入口直接调用同一套模块实现
./CryoColab.py up qwen2.5-7b-l4

# 本机 Web 控制台；终端会打印请求头 X-Cryo-Token
cryo-colab web
curl -H "X-Cryo-Token: <启动时终端打印的 token>" http://127.0.0.1:9000/api/status
```

使用要点：

1. **X-Cryo-Token**：`serve()` 启动时生成进程级随机 token（也可用环境变量 `CRYO_API_TOKEN` 固定），页面内嵌该 token，所有 `/api/*` 请求必须带 `X-Cryo-Token`；服务端用 `hmac.compare_digest` 常量时间比较。同时校验 `Host` 必须属于 `*:<监听端口>`/白名单、外来 `Origin` 一律拒绝，防止 DNS rebinding 与跨站拉起计费实例；放在反代或非 9000 端口后部署时用 `CRYO_ALLOWED_HOSTS=host:port,...`（或 `CRYO_ALLOW_ANY_HOST=1`）放行。
2. **双层云盘缓存**：工作区层看 `workspace.tar.zst` + `build.stamp`（绑定 `work_dir`、展开后 `init_build_cmd`、模型清单、`cache_paths`、`cache_models_to_drive`）；模型层看 `.../ColabCache/<app>/models/<file>`（`MODEL_CACHE_HIT_<n>`）。所有下载与缓存读写都在 Colab VM ↔ Google Drive 之间，本机零下载；Drive 未挂载或剩余空间不足 5GB 时只降级，不会让启动失败。
3. **退出回收**：`up` 的工作线程为非 daemon；Ctrl+C、`down`、Web lifespan 结束、`atexit` 四条路径都会回收隧道并销毁本进程启动的会话，避免孤儿计费。
4. **导入边界**：远程 Notebook 仅允许 https，重定向逐跳做 SSRF 校验；本地文件必须位于当前工作目录内且为 `.ipynb`；请求体上限 20MB。
5. **访问地址**：本地终端不再打印任何访问 URL，所有地址由 Web 控制台 `/api/status` 的 `endpoints` 字段与前端卡片展示（卡片会把 `0.0.0.0` 换成当前浏览器的主机名）。`expose_mode=local` 做 SSH 端口映射（`0.0.0.0:<local_port>`），适合 `llama-server` / `vllm serve` 等 OpenAI 兼容 API；`expose_mode=trycloudflare` 额外在远端启动 `cloudflared` 临时公网隧道，适合 ComfyUI / Gradio / SD-WebUI，地址写入 `/content/.public_url`，日志为 `/content/cryo_tunnel.log`。
6. **无头服务器上的 Google Drive 授权**：优先复用本机 `colab-cli` 已授权的 `drive.file` 短期 OAuth2 令牌与可用 GCP 配额项目，在远端以 `rclone mount` 零交互挂载 `/content/drive/MyDrive`（无需单独完成 `dfs_ephemeral` 二次网页授权，不向远端传递 `refresh_token` 或 `client_secret`）。仅当 `rclone` 不可用时才回退 `colab drivemount` 两阶段授权（脱离控制终端抓取 `accounts.google.com` 链接展示在 Web 卡片并附「已完成授权，继续启动」或 `cryo-colab drive NAME`）；超时只降级为无缓存启动，同一进程内确认失败的应用默认跳过挂载，用 `cryo-colab drive NAME` 清除记录后重试。
7. **旧配置自愈**：服务器上历史 `apps.json` 里的 `init_build_cmd: bash /content/vm/build.sh`（会让 `build.sh` 因 `/content/res` 不存在而失败）与 `CTX=262144` 会在 `load_apps` 时自动修正并落盘；也可用 `CRYO_CONFIG_PATH` 指向独立配置文件。

---

## 5. 模块化架构

### 5.1 目录树

```text
cryo-colab/
├── pyproject.toml              # 包元数据、cryo-colab 命令、setuptools 包/模块声明
├── CryoColab.py                # < 80 行薄入口，重导出并代理 patch
├── docs/plan.md                # 本方案与嵌入入口代码
├── docs/CHANGELOG.md           # 版本变更、安全加固与缺陷修复记录
├── Caddyfile.example           # 开源 Caddy 2 自动化 HTTPS 反代模板
├── nginx.conf.example          # Nginx 干净 HTTPS 反代与按 IP 登录限速模板
├── cryo_colab/
│   ├── __init__.py             # 包导出与公开 API 聚合
│   ├── config.py               # 常量、apps.json 持久化、安全校验
│   ├── colab_cli.py            # google-colab-cli 0.7.5 适配层
│   ├── notebook_parser.py      # 模块 1：Notebook 解析转换器
│   ├── remote_bootstrap.py     # 模块 2：双层云盘缓存与远端脚本生成
│   ├── session_manager.py      # 模块 3：SSH 隧道、守护与生命周期
│   ├── web_console.py          # 模块 4：Web 控制台、RBAC 与依赖兼容桩
│   ├── drive_mount.py          # 模块 5：无头服务器的 Drive 两阶段授权挂载
│   ├── bootstrap_runner.py     # 模块 6：bootstrap 上传、后台启动与阶段轮询
│   ├── web_page.py             # 模块 7：控制台页面模板（纯 DOM API、相对路径）
│   ├── web_page_styles.py      # 模块 7a：控制台 CSS、静态 HTML 骨架与动效脚本
│   ├── user_store.py           # 模块 8：SQLite 多用户认证、登出吊销、双桶限流与 CU 估算账本
│   ├── auth_page.py            # 模块 9：独立登录页与多用户/CU 账本弹窗（纯 DOM API）
│   ├── auth_web.py             # 模块 10：认证/用户路由、CRYO_ROOT_PATH 与安全响应头中间件
│   ├── job_gateway.py          # 模块 11：Colab / Kaggle 统一通用异步任务网关（auth.db + 本地落盘）
│   └── cli.py                  # import/up/down/drive/status/delete/passwd/users/web 命令分发
└── tests/
    ├── _helpers.py             # 共享临时目录/假响应夹具
    ├── test_cryo_colab.py      # 薄入口、文档与源码结构约束
    ├── test_config_and_cli_adapter.py
    ├── test_notebook_and_bootstrap.py
    ├── test_session_and_watchdog.py
    ├── test_drive_cache_migration.py
    ├── test_user_store.py
    ├── test_auth_web_and_cli.py
    ├── test_launch_resilience.py
    └── test_web_and_cli.py
```

### 5.2 各模块职责

| 文件 | 关键符号 | 职责 |
| --- | --- | --- |
| `cryo_colab/__init__.py` | 聚合导出 | 重新导出各子模块公开符号，使按模块导入或经 `CryoColab` 薄入口导入均畅通。 |
| `cryo_colab/config.py` | `CONFIG_PATH`、`CONFIG_LOCK`、`DEFAULT_APPS`、`_atomic_write_json`、`load_apps`、`save_apps`、`validate_app_name`、`normalize_gpu`、`VALID_EXPOSE_MODES`、`normalize_expose_mode`、`_infer_expose_mode`、`_port`、`_assert_public_https`、`_SafeRedirect`、`normalize_cfg`、`migrate_apps`、`_default_config_path`、`COLAB_RESERVED_PORTS` | 常量与默认应用、`CRYO_CONFIG_PATH` 路径解析、apps.json 原子持久化与旧配置自愈迁移、应用名/GPU/端口/work_dir/缓存路径/模型三元组/expose_mode 校验、SSRF 防护。 |
| `cryo_colab/colab_cli.py` | `colab_bin`、`run_stream`、`run_visible`、`capture_colab`、`cached_capture`、`invalidate_snapshots`、`parse_active_sessions`、`session_alive`、`parse_usage`、`BACKEND_503_RE`、`is_backend_unavailable` | 只负责拼装本机 `colab` 子进程并解析文本输出；`run_stream` 逐行 tee 实时透传与 `on_output` 回调，非零退出附输出尾部；重试以 `retry_on`/`retries`/`backoff`/`abort` 参数由调用方显式传入；`sessions`/`usage` 带 30s TTL 快照，避免 HTTP 线程被阻塞；不做生命周期决策。 |
| `cryo_colab/notebook_parser.py` | `fetch_notebook`、`_split_chain`、`_shell_line`、`_extract_dl_entry`、`_extract_hf_entry`、`parse_ipynb_static`、`parse_ipynb_llm` | 模块 1：把 notebook shell 单元静态转换为应用配置，可选 LLM 校正并回退。 |
| `cryo_colab/remote_bootstrap.py` | `resolve_llamacpp_urls`、`_llama_setup_lines`、`_cloudflared_tunnel_lines`、`_new_heredoc_tag`、`generate_remote_bootstrap`、`boot_probe_code`、`BOOT_PROBE` | 模块 2：生成远端脚本——Drive 工作区缓存还原/回写、模型 Drive 缓存命中、venv/构建、真实端口就绪校验、`/content/.boot_stage` 阶段标记、cloudflared 隧道与等待式探针。 |
| `cryo_colab/session_manager.py` | `SessionContext`、`SESSION_LOCK`、`SESSION_REGISTRY`、`STOP_ALL`、`get_or_create_context`、`ssh_identity`、`port_free`、`terminate_tunnel`、`spawn_ssh_tunnel`、`safe_stop_session`、`stop_everything`、`extract_trycloudflare_url`、`update_access_url`、`_ensure_running`、`keepalive_and_watchdog`、`launch_app`、`request_stop`、`destroy_app`、`NEW_503_BACKOFF_S` | 模块 3：每应用会话状态（含 `drive_auth_url`/`stage`）、访问地址、隧道进程与断线自愈、按真实耗时计闲置的看门狗、余额闸门与失败回收；`SessionContext.log()` 维护有界 400 行启动日志（Web 控制台可见）；`colab new` 命中后端 503 时默认将内层 `COLAB_CLI_ASSIGN_RETRIES` 设为 `0`（允许外部环境变量覆盖），并按应用配置 `new_503_retries`（`0..5`，Colab 默认 `2`）与 `NEW_503_BACKOFF_S`（15/30/45s）由外层统一退避重试；`destroy_app` 提供不等心跳的强制销毁（`wait=False` 时后台线程跑 `colab stop`）。 |
| `cryo_colab/ssh_tunnel.py` | `ssh_identity`、`port_free` | SSH 隧道原语：ed25519/ecdsa 密钥选择/生成与本地端口探测；经 `session_manager` 重导出保持 patch 兼容，隧道进程组装仍在 `session_manager.spawn_ssh_tunnel`。 |
| `cryo_colab/drive_mount.py` | `DriveMount`、`begin`、`finish`、`get`、`clear_all`、`try_rclone_mount`、`ensure_drive_mounted`、`mount_phase`、`verify_mounted`、`AUTH_URL_RE` | 模块 5：优先用本机 `colab-cli` 短期 `drive.file` 令牌在远端通过 `rclone` 无头挂载 `/content/drive/MyDrive`；不可用时回退 `colab drivemount` 子进程两阶段授权；失败/超时只降级为无缓存流程。 |
| `cryo_colab/bootstrap_runner.py` | `run`、`_launch`、`_launch_code`、`_stage_of`、`_progress_of`、`KERNEL_BOOT_TIMEOUT_S`、`PROBE_TIMEOUT_S`、`LAUNCH_ATTEMPTS`、`LAUNCH_BASH` | 模块 6：上传并后台启动 bootstrap。首次 `colab exec` 要顺带拉起 Jupyter 内核，实测可超 120s，所以给 300s 预算并允许重试一次；`mkdir /content/.boot_lock` 保证重试不会把同一份脚本起两遍；轮询预算 = `ready_timeout_sec + 300`（不再用无上限的 1 小时），并同步阶段名与 timeline 进度到 `ctx.stage`/`last_message`，阶段迁移与就绪事件写入 `ctx.log()` 启动日志。 |
| `cryo_colab/web_console.py` | `HAVE_WEB_DEPS`、`CRYO_TOKEN`、`LOCAL_HOSTS`、`LOCAL_ORIGINS`、`SNAPSHOT_TTL`、`HTTPException`、`Request`、`HTMLResponse`、`ImportReq`、`_guard`、`PAGE`、`app`、`web_ui`、`api_status`、`_endpoint_payload`、`api_drive_continue`、`api_import`、`api_start`、`api_stop`、`api_app_logs`、`serve` | 模块 4：FastAPI 路由、`CRYO_ALLOWED_HOSTS`/`CRYO_ALLOW_ANY_HOST` 兼容反代、`endpoints` 访问地址与阶段聚合、`/api/logs/{app_name}` 启动日志查询、Drive 授权放行接口、按需依赖兼容桩与 uvicorn 启动。 |
| `cryo_colab/web_page.py` | `PAGE` | 模块 7：控制台交互脚本与页面组装，按 `window.location.hostname` 渲染访问地址（未就绪前隐藏入口，就绪后去重并带复制），支持分段筛选/搜索/排序、添加项目弹窗与 `更多 ▾` 菜单，全量相对路径且零 `innerHTML`；卡片「日志」弹窗 3s 轮询 `/api/logs/{app_name}`，支持复制、刷新与滚底状态指示。 |
| `cryo_colab/web_page_styles.py` | `STYLE`、`BODY_HTML`、`FX_SCRIPT` | 模块 7a：控制台样式、静态 HTML 骨架与 Cut-In / Canvas 动效脚本，供 `web_page.py` 组装。 |
| `cryo_colab/user_store.py` | `AUTH_DB_PATH`、`ensure_initialized`、`create_user`、`authenticate`、`issue_session`、`revoke_session`、`verify_session`、`record_cu_delta` | 模块 8：SQLite WAL 多用户与 `scrypt` 哈希、`revoked_sessions` 服务端登出吊销、`(IP, 用户名)` 与单 IP 喷洒双桶防爆破、会话级 CU 估算账本与配额检查。 |
| `cryo_colab/auth_page.py` | `render_login_page`、`render_auth_overlay` | 模块 9：未认证独立登录页与已登录用户/CU 账本浮层模板（纯 DOM API，相对路径）。 |
| `cryo_colab/auth_web.py` | `COOKIE_NAME`、`authenticate_request`、`require_auth`、`RootPathMiddleware`、`api_login`、`api_logout`、`api_change_password`、`api_list_users` | 模块 10：登录/登出/改密/用户管理路由、`CRYO_ROOT_PATH`/`X-Forwarded-Prefix` 前缀适配与安全响应头（防点击劫持/HSTS/nosniff/no-store）注入。 |
| `cryo_colab/job_gateway.py` | `api_submit_job`、`api_list_jobs`、`api_get_job`、`api_get_job_result`、`api_cancel_job`、`reconcile_interrupted_jobs`、`purge_spool`、`register_routes` | 模块 11：Colab 与 Kaggle 统一通用异步任务网关，`auth.db` 持久化元数据、本地落盘透传任意二进制与 JSON 载荷、单应用串行并发 1、按需冷启动与 `after=keep|stop` 收尾回收。 |
| `cryo_colab/cli.py` | `cli_import`、`cli_drive`、`cli_destroy`、`cli_delete`、`cli_status`、`cli_passwd`、`cli_users`、`main` | 解析 `import`/`up`/`down`/`destroy`/`drive`/`status`/`delete`/`passwd`/`users`/`web` 参数并委托对应模块，维护退出码约定。 |

### 5.3 pyproject.toml

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "cryo-colab"
version = "0.1.0"
description = "google-colab-cli 0.7.5 封装：Notebook 导入、远端缓存构建、SSH 隧道保活与 Web 控制台"
readme = "README.md"
requires-python = ">=3.10"
license = { text = "MIT" }
authors = [{ name = "CryoColab" }]
keywords = ["colab", "notebook", "ssh-tunnel", "llama.cpp", "comfyui"]
classifiers = [
    "Environment :: Console",
    "Programming Language :: Python :: 3",
    "Programming Language :: Python :: 3.10",
    "Programming Language :: Python :: 3.12",
    "Topic :: Utilities",
]
# 运行时只依赖标准库；colab 本身由 uv tool install google-colab-cli 提供（该工具自身要求 3.12）。
dependencies = []

[project.optional-dependencies]
web = ["fastapi", "uvicorn", "pydantic", "websockets"]

[project.scripts]
cryo-colab = "cryo_colab.cli:main"

[tool.setuptools]
packages = ["cryo_colab"]
py-modules = ["CryoColab"]
```

### 5.4 模块 API 示例与薄入口

```python
from cryo_colab import config, notebook_parser, remote_bootstrap, session_manager, web_console

cfg = notebook_parser.parse_ipynb_static(notebook_parser.fetch_notebook("demo.ipynb"), "L4")
apps = config.load_apps()
apps["demo"] = cfg
config.save_apps(apps)
script = remote_bootstrap.generate_remote_bootstrap("demo", cfg)
session_manager.launch_app("demo")
web_console.serve()
```

- `CryoColab.py` 不重复实现任何业务逻辑：通过 `from cryo_colab import *` 重导出全部核心符号，并把包对象 `cryo_colab` 暴露给 `__main__`。
- 入口模块在导入时把自身 `__class__` 替换为 `types.ModuleType` 的子类 `_ThinEntryModule`。该代理维护“符号 → 定义它的子模块”映射，读取走子模块，赋值/patch 同时写回子模块。
- 因此 `mock.patch.object(CryoColab, "launch_app")` 会真正替换 `cryo_colab.session_manager.launch_app`；`patch.object(CryoColab, "_assert_public_https")` 会命中 `cryo_colab.config`，并被 `notebook_parser` 的 `config._assert_public_https` 调用看到。历史测试与外部脚本无需改 patch target。
- 入口自身保持 < 80 行；直接运行 `./CryoColab.py` 时在 `__main__` 分支调用 `cryo_colab.cli.main()`，与 `cryo-colab` console script 行为一致。

### 5.5 配置与基础校验

- `DEFAULT_APPS`：`deepseek`（G4，`mount_drive: False` + `cache_models_to_drive: False` + `cache_paths: []` + `ready_timeout_sec: 1200`；`init_build_cmd` 只建 `/content/res` 与 `/mnt/ram`，llama.cpp 由上游 `vm/boot.sh` 自行编译。它冷启动实测 780s，主体是 250GB 权重流入 tmpfs 与 punch/pin/engram，且 `build.sh` 每次都会重建并覆盖 `/content/llama/bin`，所以 Drive 缓存零收益——挂载只会多发一次内核冷启动（实测 +60s），因此直接不挂）；`qwen2.5-7b-l4`（L4，`__LLAMACPP_SETUP__` 占位符，`cache_models_to_drive: True`，启动命令先 `source /content/llm/env.sh` 并执行 `$LLAMA_BIN`，端口 `18081` 避开 Colab 保留的 `8080`）。
- `CONFIG_PATH`：优先级 `CRYO_CONFIG_PATH` 环境变量 > 仓库根（存在 `pyproject.toml`）> `~/.config/cryo-colab/apps.json`；`pip install` / `uv tool install` 后不会写只读的 site-packages。
- `migrate_apps`：`load_apps` 读出后自动修正历史坏字段并立即落盘——`init_build_cmd` 含 `vm/build.sh` 且 `start_cmd` 用 `vm/boot.sh` 时改为 `mkdir -p /content/res /mnt/ram`；`CTX=262144` 改为 `CTX=524288`。这样服务器上已有的旧 `apps.json` 不需手工删除也能随代码升级自愈。
- `COLAB_RESERVED_PORTS = {8080}`：启动时只告警不改配置，提示 Colab VM 内部代理已占用该端口。
- `FALLBACK_RATES_UNVERIFIED` 补齐 `G4: 10.05`（实测心跳值），`colab usage` 解析失败时不再低估 5 倍。
- `CONFIG_LOCK`/`SESSION_LOCK` 均为 `threading.RLock()`，允许 `api_start` 持锁后再次进入 `get_or_create_context`，避免 Web 主路径自锁。
- `_atomic_write_json`：同目录 `mkstemp` → 写入 → `os.replace` 原子替换；异常清理临时文件。
- `validate_app_name`：`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` 且禁止 `..`，同时兼容 `qwen3.8-27b` 这类含点号的名字。
- `normalize_gpu`：白名单 T4/L4/G4/A100/H100；`normalize_cfg` 校验端口、`/content/<子目录>`、模型三元组、CU 预算、闲置分钟、`cache_paths`（同样必须是 `/content` 下子目录），并把 `ready_timeout_sec` 夹到 30～3600、`drive_auth_wait_sec` 夹到 0～1800。
- `mount_drive` / `cache_models_to_drive` / `cache_paths` / `ready_timeout_sec` / `drive_auth_wait_sec` 未显式给值时：`mount_drive` 按 `start_cmd` 推断（`deepseek-colab` + `vm/boot.sh` → `False`，其余 `True`），模型缓存默认 `True`，就绪超时默认 300s。`migrate_apps` 额外把 `start_cmd` 含 `vm/boot.sh` 但 `ready_timeout_sec < 600` 的旧配置抬到 1200（这类应用冷启动实测 780s，300s 必然误判 `SERVICE_NOT_READY`）。
- `VALID_EXPOSE_MODES = {"local", "trycloudflare"}`；`normalize_expose_mode` 大小写不敏感、缺省 `local`、非法值报错；`normalize_cfg` 未显式传值时按 `start_cmd` 推断：`llama-server`/`vllm serve` → `local`，`main.py`/`webui.py`/`app.py`/`launch.py` → `trycloudflare`，其余 `local`；显式值只做规范化校验。
- `_assert_public_https`：仅 https；拒绝 localhost、`.local`、`metadata.google.internal`；字面 IP 与 `socket.getaddrinfo` 结果都必须 `is_global`；`_SafeRedirect` 对每一跳重定向重复校验。

### 5.6 Notebook 解析与远端构建

- `fetch_notebook`：GitHub `/blob/` 与 Colab `/github/` 链接转 raw；20MB 上限；本地路径要求 `path == cwd or cwd in path.parents` 且后缀 `.ipynb`，封堵同前缀兄弟目录绕过。
- `_split_chain`：引号感知地拆分 `&&` 与 `;`；`_shell_line` 处理 `!`、`%pip`、`%cd`，`pip install` 统一改写为 `python3 -m pip install`。
- `_extract_dl_entry`：支持 `-O/-o/--out` 在 URL 前或后，支持 `-d/--dir/-P`，补齐 `.pt/.onnx`，URL 尾部 `?query` 保留在下载直链但文件名按 path 截取。
- `_extract_hf_entry`：`shlex.split` 顺序无关解析 `huggingface-cli download` / `hf download`，支持 `--local-dir` 前置或后置。
- `parse_ipynb_static`：`cd` 复合命令的余段不丢失；apt 行归入 `always_cmd`；绝不生成远端不可用的本机安装命令；按识别出的服务类型标注 `expose_mode`（`llama-server`/`vllm serve` → `local`，`main.py`/`app.py`/`webui.py`/`launch.py` → `trycloudflare`）。
- `parse_ipynb_llm`：有 `OPENAI_API_KEY` 时请求兼容 OpenAI 的接口，补全字段并归一化；以合并后的 `start_cmd` 重新推断 `expose_mode`；任何异常都回退静态引擎。
- `resolve_llamacpp_urls`：按 2.2 的资产正则配对 bin/cudart，优先 CUDA 12.8，失败回退 `b12224`。
- `_llama_setup_lines`：解压双包后 `find` 动态定位 `llama-server` 与 `libcudart.so*`，生成 `/content/llm/env.sh`。
- `_new_heredoc_tag`：随机后缀 + 正文碰撞校验，拒绝生成冲突分界符。
- `generate_remote_bootstrap`：双层 Drive 缓存，全部传输发生在 Colab VM ↔ Google Drive 之间（本机不下载任何权重）。
  - 探测：`/content/drive/MyDrive` 存在且 `df -Pk` 剩余空间 ≥ 5GB 才置 `DRIVE_READY=1`，否则输出 `DRIVE_MISSING` / `DRIVE_SPACE_LOW` 并降级。
  - 退出标记：脚本自己用 `trap finish EXIT` 写 `/content/.boot_rc`（含 `INT/TERM/HUP` 转 130），因此内核重启或包装进程被杀也不会只留一个不会说话的 `stage`。
  - 探针：`.boot_done` → `BOOT_OK`；`.boot_rc` → `BOOT_FAILED rc=…`；两者都没有且 `/content/bootstrap.sh` 进程已经不存在 → `BOOT_FAILED rc=missing(引导脚本已退出)`，避免把僵死永远当成 RUNNING。`BOOT_RUNNING` 额外带 `tl=` 最后一行 timeline（如 deepseek 的 `pin:`/`engram` 进度），直接进 Web 的 `last_message`。
  - 工作区层：`build.stamp` 绑定 `work_dir` + 展开后 `init_cmd` + `aria2_models` + `cache_paths` + `cache_models_to_drive`；命中则 `CACHE_HIT_RESTORE`，损坏则 `CACHE_CORRUPT_REBUILD` 回退重建；`workspace.tar.zst.tmp` 写完再 `mv` 原子替换；打包排除权重后缀，并额外带上 `cache_paths` 声明的目录（只有构建产物在 `work_dir` 外且能复用时才有意义，因此默认空）。
  - 模型层：优先命中 `.../ColabCache/<app>/models/<file>`（`MODEL_CACHE_HIT_<n>`，复制失败退化为软链）；未命中才用 aria2c 下载到 `/content/.dl_stage/<i>`，完成后先写 Drive 再复制到运行目录，缺失输出 `MODEL_MISSING_<n>`。
  - 就绪闸门：`nohup` 拉起服务后严格轮询 `http://127.0.0.1:<remote_port>/health` 与根路径，最多 `ready_timeout_sec` 秒；超时输出 `SERVICE_NOT_READY` 并回传 `timeline.txt` 末 20 行 + `/content/cryo_service.log` 尾部，**绝不提前写 `.boot_done`**。
  - 阶段标记：`stage apt/always/drive/cache_restore/build/models/wait_service/cache_save/ready` 同时写 `/content/.boot_stage`，供本地轮询展示进度。
  - 回写时机：服务真正就绪后才 `stage cache_save` 重新打包，这样上游 `boot.sh` 在启动命令里编译出的产物也能进缓存。
- `boot_probe_code`：生成远端等待式探针，单次 `colab exec` 最长阻塞 40s，返回 `BOOT_OK` / `BOOT_FAILED rc=… stage=…`（附 `/content/cryo_service.log`、`/content/res/build*.log`、`/content/boot.log` 尾部）/ `BOOT_RUNNING stage=…`，把轮询子进程数量降低一个数量级。
- `_cloudflared_tunnel_lines`：仅 `expose_mode=trycloudflare` 时追加。`command -v cloudflared` 缺失则 `curl` 下载 `cloudflared-linux-amd64` 到 `/usr/local/bin` 并 `chmod +x`；主服务启动后 `rm -f /content/cryo_tunnel.log` 并 `nohup cloudflared tunnel --no-autoupdate --url http://127.0.0.1:<remote_port>`，日志重定向到 `/content/cryo_tunnel.log`；最多轮询 15 秒提取 `https://*.trycloudflare.com` 写入 `/content/.public_url`，超时只输出 `TUNNEL_PENDING` 而不让 bootstrap 失败。

### 5.7 隧道、守护与生命周期

- `SessionContext` + `SESSION_REGISTRY` + `SESSION_LOCK` 管理每个应用的停止事件、隧道与工作线程。
- `SessionContext.public_url` / `access_url`：trycloudflare 模式从 `/content/.public_url` 或 `/content/cryo_tunnel.log` 提取公网 URL；未就绪时 `access_url` 回退本地映射 `http://127.0.0.1:<local_port>`；停止后清空。
- 访问地址绝不在本地终端打印：`launch_app` 与 `keepalive_and_watchdog` 只更新 `last_message` 状态摘要，前端统一从 `/api/status` 的 `endpoints` 读取。
- `ssh_identity`：优先 `id_ed25519`，其次 `id_ecdsa`，缺失时调用 `ssh-keygen` 生成 ed25519。
- `spawn_ssh_tunnel`：ProxyCommand 使用 colab 绝对路径；`IdentitiesOnly=yes`、`ExitOnForwardFailure=yes`、`ServerAlive*`；目标用户 `root`。
- `terminate_tunnel`：`terminate` → `wait` → 超时 `kill` → `wait`。
- `safe_stop_session`、`stop_everything` + `atexit`：停止事件、隧道、线程、云端会话全部回收，且幂等。
- `_ensure_running`：每次关键步骤前检查 `stop_event`/`STOP_ALL`；建隧道前额外要求 `session_alive`，防止 proxy-mode 自动新建幽灵实例。
- `keepalive_and_watchdog`：stdin 探针取 GPU 利用率；连续 3 次失败才断开；优先用 `colab usage` 实测费率积分；按真实时间差 `now - last` 累计闲置（不再假设固定 90s），宽限期（≤180 秒）后才开始计数。
- SSH 隧道断线自愈：隧道进程退出但云端实例仍存活时，先 `spawn_ssh_tunnel` 重建（最多 `MAX_TUNNEL_HEALS = 3` 次），避免一次网络抖动就把刚建好的实例销毁；连续 3 次重连失败才结束守护并回收。
- `drive_mount`（模块 5）：把 `colab drivemount` 放到 `start_new_session=True` 的子进程，使其读不到 `/dev/tty` 而回退 stdin 管道；后台线程抓 `https://accounts.google.com/...` 授权链接写入 `ctx.drive_auth_url`，`ctx.status` 置为 `waiting_drive_auth`，Web 卡片展示链接与「已完成授权，继续启动」按钮（或 CLI `down`/`drive` 放行），用户确认后向 stdin 写入换行继续挂载。已授权账号不打印链接、直接完成挂载；超时或失败只告警并降级为无缓存流程，不再销毁实例。
- `bootstrap_runner`（模块 6）：上传脚本 → 短 `colab exec` 后台 detach（300s 预算 + 重试一次 + `.boot_lock` 互斥）→ 远端等待式探针轮询；`ctx.stage` 与 `last_message` 同步远端阶段与 timeline 最后一行；轮询预算 = `ready_timeout_sec + 300`。
- `launch_app`：余额闸门 → `new`（300s 超时）→ 等会话 → `_mount_drive`（尽力挂载，失败只降级）→ `bootstrap_runner.run`（阶段化轮询，安全判空 `BOOT_OK cache=`）→ 端口预检 → 隧道；异常打印完整调用栈并在 `finally` 中销毁实例、闭合 CU 会话记录。
- `request_stop`：等价 `destroy_app(wait=True)`——置位停止事件与 `drive_go`、回收隧道并销毁会话。
- `destroy_app`：Web 卡片「销毁」按钮与 CLI `destroy` 的入口。先置 `stop_event` 让看门狗立即退出（不再等 90s 心跳），同步断掉本地隧道并把状态改为 `stopping`；`colab stop` 这几十秒的活交给后台线程，HTTP 请求立即返回 `{"status": "destroying"}`，收尾后变 `stopped`/`实例已销毁`。即使当前进程没有该应用的上下文，也会直接 `colab stop -s`，因此能清掉别的机器/上一次进程遗留的僵尸会话。

### 5.8 Web 控制台与安全

- 为了让包在**纯标准库 Python** 下也能导入、使用 CLI 并运行测试，`fastapi/uvicorn/pydantic` 采用按需优雅兼容导入：已安装则启用完整 FastAPI 路由；未安装则提供轻量兼容桩，使 `_guard`、`web_ui`、`api_status`、`api_import`、`api_start`、`api_stop`、`api_destroy` 可被单元测试直接调用。只有真正执行 `serve()` 且缺依赖时才提示安装。
- `CRYO_TOKEN`、`_guard`（Host 白名单、Origin 白名单、`X-Cryo-Token` 常量时间比较）。默认只接受以 `:<WEB_PORT>` 结尾的 Host（`WEB_PORT` 来自 `cryo-colab web PORT` 或 `CRYO_WEB_PORT`，默认 9000），放在反代/其它端口后部署时用 `CRYO_ALLOWED_HOSTS=host:port,...` 或 `CRYO_ALLOW_ANY_HOST=1` 放行，Origin 可用 `CRYO_ALLOWED_ORIGINS` 追加。
- 前端只用 DOM API（`createElement`/`textContent`/`addEventListener`），不使用 `innerHTML`，消除导入内容导致的存储型 XSS。
- 导入表单与 `ImportReq.expose_mode` 提供可选的“自动推断 / local / trycloudflare”；显式值经 `normalize_expose_mode` 校验后覆盖解析结果，空值保留解析器推断。
- `/api/status` 额外返回 `endpoints`：每个 `app_name` 含 `expose_mode`、`local_url`、`public_url`、`access_url`、`status`、`last_message`、`stage`、`drive_auth_url`。前端 `card()` 用纯 DOM API 渲染，并把 `0.0.0.0` 替换为 `window.location.hostname`，避免在浏览器里打开 `0.0.0.0`。
- `/api/status` 与 `/api/status/{app}` 只读带 30s TTL 的 `sessions`/`usage` 快照（`colab_cli.cached_capture`），启动中不额外拉子进程，HTTP 线程不再被 `colab` 全局锁阻塞。
- `POST /api/drive/{app_name}`：浏览器完成 Google 授权后置位 `ctx.drive_go`；没有等待中的挂载时返回 409。
- `POST /api/destroy/{app_name}`：强制销毁入口（卡片「销毁」按钮），立即返回 `destroying`，由后台线程完成 `colab stop` 与状态收尾。
- 多用户登录、RBAC 与安全响应头：未认证访问 `GET /` 仅返回独立登录页，不泄露 `CRYO_TOKEN`；浏览器登录后使用服务端签名 `HttpOnly; SameSite=Lax` Cookie（HTTPS 反代附 `Secure`，登出写入 `revoked_sessions` 立即吊销）与会话级 CSRF 令牌，同时保留 `X-Cryo-Token` 请求头供 CLI / `deploy.sh` 探活（`serve()` 不再明文打印令牌值）。`RootPathMiddleware` 支持 `CRYO_ROOT_PATH` / `X-Forwarded-Prefix` 子路径反代，并统一注入 `X-Frame-Options: DENY`、`Content-Security-Policy: frame-ancestors 'none'`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: same-origin` 与 HTTPS 下的 `Strict-Transport-Security`。
- `/api/start` 使用非 daemon 线程；`FastAPI(lifespan=...)` 与 `serve()` 返回后的清理共同保证退出回收。

---

## 6. 配置格式与默认应用（节选）

`apps.json` 是应用名到配置对象的映射；`aria2_models` 每项为 `https直链|/content/目标目录|文件名`：

```json
{
  "deepseek": {
    "gpu": "G4",
    "remote_port": 18080,
    "local_port": 18080,
    "idle_timeout_min": 30,
    "max_cu_cap": 53.4,
    "mount_drive": true,
    "drive_auth_wait_sec": 180,
    "cache_models_to_drive": false,
    "cache_paths": [],
    "ready_timeout_sec": 1200,
    "work_dir": "/content/deepseek-colab",
    "always_cmd": "rm -rf /content/deepseek-colab /content/vm /content/secrets && git clone --depth 1 https://github.com/leonxger/deepseek-colab.git /content/deepseek-colab && cp -r /content/deepseek-colab/vm /content/vm && (command -v gcc >/dev/null || apt-get install -y -qq gcc libc6-dev >/dev/null) && gcc -shared -fPIC -O2 -o /content/vm/libpin.so /content/vm/pin.c -ldl -lpthread && mkdir -p /content/secrets && chmod 700 /content/secrets && printf '%s' \"${DEEPSEEK_API_KEY:-sk-cryo-deepseek}\" > /content/secrets/key && chmod 600 /content/secrets/key",
    "init_build_cmd": "mkdir -p /content/res /mnt/ram",
    "aria2_models": [],
    "start_cmd": "CTX=524288 UBATCH=2048 MOE_CACHE_MIB=70430 DYN=110 DMA=0 MMPROJ=1 DRAFT=1 UNCENSOR=1 WORKERS=64 bash /content/vm/boot.sh && exec tail -f /content/res/server.log /content/res/gate.log",
    "expose_mode": "local"
  },
  "qwen2.5-7b-l4": {
    "gpu": "L4",
    "remote_port": 18081,
    "local_port": 18081,
    "idle_timeout_min": 15,
    "max_cu_cap": 5.0,
    "mount_drive": true,
    "drive_auth_wait_sec": 180,
    "cache_models_to_drive": true,
    "cache_paths": [],
    "ready_timeout_sec": 300,
    "work_dir": "/content/llm",
    "always_cmd": "true",
    "init_build_cmd": "__LLAMACPP_SETUP__",
    "aria2_models": [
      "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf|/content/llm|model.gguf"
    ],
    "start_cmd": "source /content/llm/env.sh && exec \"$LLAMA_BIN\" -m /content/llm/model.gguf -ngl 99 -fa on -c 32768 --host 127.0.0.1 --port 18081",
    "expose_mode": "local"
  }
}
```

字段含义：

| 字段 | 说明 |
| --- | --- |
| `gpu` | 白名单 T4/L4/G4/A100/H100，未知值拒绝而不是静默开 A100 |
| `remote_port` / `local_port` | 远端服务端口与本地隧道端口（1-65535） |
| `idle_timeout_min` | 连续闲置多少分钟触发销毁（至少 1） |
| `max_cu_cap` | 单次运行 CU 预算上限（必须大于 0） |
| `work_dir` | 必须是 `/content` 下的子目录 |
| `mount_drive` | 是否尽力挂载 Google Drive；需授权时链接只在 Web 控制台展示，超时/失败降级为无缓存启动（不销毁实例） |
| `drive_auth_wait_sec` | 等待 Drive 授权的最长秒数（0-1800，默认 180） |
| `cache_models_to_drive` | 是否把模型缓存到 `.../ColabCache/<app>/models/`（Drive 剩余空间 < 5GB 时自动降级） |
| `cache_paths` | 需额外纳入 Drive 工作区缓存的 `/content` 子目录（仅当构建产物位于 `work_dir` 之外且能被复用才有收益；`deepseek` 因 `boot.sh` 必然重建而默认留空） |
| `ready_timeout_sec` | 等待服务真正监听 `remote_port` 的秒数（30-3600，默认 300；`deepseek` 设 1200） |
| `always_cmd` | 缓存命中/未命中都必须执行的系统级命令（如 apt 安装） |
| `init_build_cmd` | 首次构建命令；`__LLAMACPP_SETUP__` 会展开为 llama.cpp 资产安装脚本 |
| `aria2_models` | 模型下载三元组；先进入暂存区，构建完成后原子归位 |
| `start_cmd` | 最终服务命令；写入随机 heredoc 的 `/content/cryo_start.sh` 后执行 |
| `expose_mode` | `local` 只做 SSH 本地端口映射，`trycloudflare` 额外拉起临时公网 WebUI；缺省按 `start_cmd` 推断，Web 导入可覆盖 |

---

## 7. 测试与验证

```bash
# 全仓验收（224 项，必须 100% 通过）
python3 -B -W error -m unittest discover -s tests -p "test_*.py" -v

# 薄入口、文档一致性与源码行数约束专项
python3 -B -W error -m unittest tests/test_cryo_colab.py -v
```

- 所有外部命令（`colab`、`ssh`、`ssh-keygen`）与网络访问（`urllib.request`、`socket.getaddrinfo`）均用 `unittest.mock`/本地替身隔离；不会下载任何模型权重，也不会创建真实 Colab 实例。
- 覆盖范围：应用名/GPU 白名单、旧 `apps.json` 自愈迁移、`CRYO_CONFIG_PATH` 解析、SSRF 与本地路径边界、Notebook 静态/AI 解析器、llama.cpp 资产解析、bootstrap 双层缓存与就绪闸门脚本生成、Drive 两阶段授权状态机、`expose_mode` 推断与 `cloudflared` 隧道、会话/usage 解析与 TTL 快照、隧道断线自愈与看门狗、`launch_app` 失败回滚、Web `_guard` 鉴权/Host 白名单/CSRF、`endpoints` 与 terminal 不打印 URL、`/api/drive` 放行接口，以及本文档与模块化目录的一致性。
- 真实环境已验证（非单测结论）：`qwen2.5-7b-l4` 在 L4 上完成 `POST /api/start` → bootstrap → `/health` → `/v1/chat/completions` 全链并正常 `stop`；`deepseek` 在 G4 上跑到 `gate open 18080` 且隧道 `/health` 返回 `{"status":"ok"}`。本机 `colab drivemount` 实测返回 `ValueError: mount failed`（账号未授权 Colab 前端 Drive 客户端），因此 Drive 缓存路径以“尽力挂载 + 降级”实现，需用户在 Web 卡片上完成一次授权后才能命中缓存。
- 结构约束：`CryoColab.py` < 80 行；`cryo_colab/*.py` 与 `tests/*.py` 每个文件 ≤ 350 行；`tests/` 中全部用例只使用独立临时路径。
- 真机缺口（需真实 Google OAuth 凭据与 GPU 配额）：CUDA 12.8 二进制与镜像兼容性、sshd 是否允许 `-L`、`/content/drive/MyDrive` 实际挂载名、替换后的扩散权重能否被具体 ComfyUI 图加载、ComfyUI/llama-server 显存表现。任一失败都会让 bootstrap 非 0，随后按设计销毁实例退回 0 CU。

### 7.2 故障排查与归因判定矩阵（区分设计问题与实现问题）

在后续实机运行或二次开发遇到异常时，按以下四类标准定性归因，避免用外层补丁掩盖核心问题：

1. **`[实现 Bug]`（代码偏离了本文档第 5 节声明的模块契约）**
   - **判定判据**：能直接写出一个针对现有模块接口的失败单元测试（`unittest`），证明输入输出或副作用违背了已规定的模块职责。
   - **典型场景**：特殊引号/续行导致 `notebook_parser.py` 解析丢失参数；某分支抛异常后未触发 `session_manager.py` 的清理回调；远端生成的 `env.sh` 路径拼接错误。
   - **处理方式**：先在 `tests/` 补充复现断言，再修改对应子模块使其通过，无需改动架构设计。

2. **`[设计缺陷]`（代码与单测均符合文档契约，但机制在真实场景下不自洽或产生竞态/死锁）**
   - **判定判据**：单元测试全绿且代码完全按文档编写，但多模块协同或状态流转存在逻辑漏洞、资源争用或扩展性瓶颈。
   - **典型场景**：并发下载与目录克隆冲突（已通过 `/content/.dl_stage` 暂存区设计解决）；未来若需支持“单台 Colab VM 同时运行多个应用实例”，当前 `1 app_name = 1 colab session` 的映射模型无法支撑。
   - **处理方式**：先修订本文档（`plan.md`）的状态机、数据模型与模块契约，再同步调整子模块实现与测试。

3. **`[环境配置]` 与 `[外部依赖限制]`（日志埋点对照表）**

| 远端/本地埋点标记或报错信息 | 归因分类 | 根因说明与处置动作 |
| --- | --- | --- |
| `未找到 colab` / `drivemount 失败（首次授权需在终端完成）` / `本地端口 XXXX 已被占用` / `CU 余额不足` | `[环境配置]` | 本机 PATH 缺失、`~/.ssh/id_ed25519` 缺失、端口冲突，或首次 Google Drive `dfs_ephemeral` 未在交互式终端完成授权。按第 3 节初始化步骤补齐。 |
| 免费账号下 SSH 隧道被断开、或 `colab new` 配额拒绝 | `[外部依赖限制]` | Google Colab 平台策略限制（免费且 0 CU 时回收 SSH 与绕过 Notebook 的网页入口）。看门狗与 `finally` 会安全回收退出。 |
| `LLAMA_LAYOUT_NOT_FOUND` / `MODEL_MISSING_<n>` / 权重链接 404 | `[外部依赖限制]` | 上游 GitHub Release 归档结构或 HuggingFace 仓库文件路径变更。更新 `config.py` 的 `DEFAULT_APPS` 或 `remote_bootstrap.py` 匹配规则。 |
| `CACHE_CORRUPT_REBUILD` | 正常自愈 | 检测到 Google Drive 上次缓存包损坏或未写完，自动删除残片并回退 `FIRST_RUN_BUILD` 重建。 |
| `DRIVE_MISSING` / `DRIVE_SPACE_LOW free_kb=…` | 降级（可恢复） | 未挂载 Drive 或剩余空间不足 5GB，本次按本地下载流程继续，不影响启动。`apps.json` 里 `mount_drive` 为真时属预期降级，可在 Web 卡片完成授权或在服务器放行。 |
| `MODEL_CACHE_HIT_<n>` | 正常 | 模型命中 Drive 缓存，未产生公网下载；首次启动后续启用缓存的路径即归于此。 |
| `SERVICE_NOT_READY timeout=…s` | 视服务定性 | 端口在 `ready_timeout_sec` 内未监听。服务启动本来就慢（如 `deepseek` 实测约 780s）时，`start_cmd` 含 `vm/boot.sh` 的旧配置会被自动抬到 1200s；若日志报参数错误则属 `[实现 Bug]`。 |
| `BOOT_FAILED rc=missing(引导脚本已退出)` | 见下方日志 | 引导脚本已死但没留 `.boot_rc`（内核重启 / 包装进程被杀）。现由 `pgrep /content/bootstrap.sh` 判定，不再把僵死当 RUNNING 白烧 CU。 |
| `last_message` 停在 `引导中: wait_service · <timeline>` | 进度可观测 | `·` 后面是远端 `timeline.txt` 最后一行（如 `pin:`/`engram`）；超过 `ready_timeout_sec + 300` 会直接转为 error。 |
| `STAGE:<阶段>` 或 `stage=…` | 进度标记 | `apt → always → drive → cache_restore → build → models → wait_service → cache_save → ready`；Web 卡片与 `cryo-colab status` 据此展示当前阶段。 |
| `等待 Google Drive 授权` + `drive_auth_url` | 需人工一次 | 无头服务器上首次挂载 Drive 需在浏览器完成授权；授权后点卡片上的「已完成授权，继续启动」即可继续，后续自动静默挂载。 |
| `SERVICE_EXITED`（附 `/content/cryo_service.log` 末尾 50 行） | 视日志定性 | 若日志报脚本生成的环境变量/命令格式错误归为 `[实现 Bug]`；若报 Colab 底层 CUDA Driver 与预编译包不兼容归为 `[外部依赖限制]`（调整 `LLAMA_PINNED_CUDA`）。 |

---

## 8. 完整 CryoColab.py 代码

以下代码与工作区 `CryoColab.py` 逐字一致（测试会校验）。业务代码见 `cryo_colab/` 各模块；本节只嵌入薄入口，避免文档再次出现与实现漂移的千行副本。

<!-- BEGIN-EMBEDDED-CRYOCOLAB-PY -->
```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CryoColab 薄入口：向后兼容地重导出 cryo_colab，并把属性读写代理到真实子模块。

命令行实现在 `cryo_colab.cli`，各功能位于 `cryo_colab.*` 子模块。自定义 ModuleType
让 `CryoColab.launch_app = fake` 或 `mock.patch.object(CryoColab, "launch_app")` 直接
修改 `cryo_colab.session_manager`，避免历史调用方 patch 入口却打不中运行时代码。
"""
from __future__ import annotations

import sys
import types

import cryo_colab
from cryo_colab import *  # noqa: F401,F403
from cryo_colab import __all__ as _PACKAGE_EXPORTS

_OWNER_MODULES = (
    cryo_colab.config,
    cryo_colab.colab_cli,
    cryo_colab.notebook_parser,
    cryo_colab.remote_bootstrap,
    cryo_colab.session_manager,
    cryo_colab.web_console,
    cryo_colab.cli,
    cryo_colab.bootstrap_runner,
    cryo_colab.drive_mount,
    cryo_colab.web_page,
    cryo_colab.user_store,
    cryo_colab.auth_web,
    cryo_colab.auth_page,
    cryo_colab.kaggle_cli,
    cryo_colab.kaggle_bridge,
    cryo_colab.job_gateway,
    cryo_colab.env_loader,
)
_EXTRA_PRIVATE_EXPORTS = {"_STOPPING", "_lifespan", "_thread_launch"}
_OWNERS = {}
for _module in _OWNER_MODULES:
    for _name in dir(_module):
        if _name.startswith("__"):
            continue
        if not _name.startswith("_") or _name in _PACKAGE_EXPORTS or _name in _EXTRA_PRIVATE_EXPORTS:
            _OWNERS.setdefault(_name, _module)
_OWNERS.setdefault("cli", cryo_colab)
for _name, _module in _OWNERS.items():
    globals().setdefault(_name, getattr(_module, _name))


class _ThinEntryModule(types.ModuleType):
    """模块级属性代理：读取与赋值都路由到定义该符号的子模块。"""

    def __getattribute__(self, name):
        owner = types.ModuleType.__getattribute__(self, "_OWNERS").get(name)
        if owner is not None:
            return getattr(owner, name)
        return types.ModuleType.__getattribute__(self, name)

    def __setattr__(self, name, value):
        owner = types.ModuleType.__getattribute__(self, "_OWNERS").get(name)
        if owner is not None:
            setattr(owner, name, value)
        types.ModuleType.__setattr__(self, name, value)


__all__ = _PACKAGE_EXPORTS
sys.modules[__name__].__class__ = _ThinEntryModule

if __name__ == "__main__":
    cryo_colab.cli.main()
```
<!-- END-EMBEDDED-CRYOCOLAB-PY -->
