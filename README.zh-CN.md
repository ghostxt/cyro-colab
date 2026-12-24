# CryoColab

**[English](./README.md)** | 中文

`CryoColab` 是基于 `google-colab-cli 0.7.5` 的模块化 Colab 算力与应用管理工具，提供 **Notebook 一键解析导入**、**远端首次构建与云盘缓存加速**、**SSH 隧道与防烧钱看门狗保活** 以及 **本地 Web 可视化控制台**。

完整架构与核实细节见 [docs/plan.md](./docs/plan.md)，版本变更记录见 [docs/CHANGELOG.md](./docs/CHANGELOG.md)。

---

## 1. 目录结构与模块职责

```text
cryo-colab/
├── pyproject.toml              # 标准包配置与 CLI 入口声明 (cryo-colab = "cryo_colab.cli:main")
├── CryoColab.py                # < 80 行薄入口，重导出公开 API 并支持属性代理
├── README.md                   # English README（快速上手、架构说明与排障归因指南）
├── README.zh-CN.md             # 中文说明（本文件）
├── docs/                       # 设计与历史文档：plan.md、CHANGELOG.md、DESIGN.md、PRODUCT.md
├── Caddyfile.example           # 开源 Caddy 2 自动化 HTTPS 反代模板（兼容机场代理与直连）
├── nginx.conf.example          # Nginx 干净 HTTPS 反代模板（支持根路径与 /cryo/ 子路径，无需 sub_filter）
├── assets/                     # 内置应用配置样例（deepseek-v4.1 / minimax-h3 / qwen3.8-27b / qwen2.5-32b-kaggle / qwen2.5-7b-kaggle）
├── cryo_colab/
│   ├── __init__.py             # 包级公开 API 统一导出
│   ├── config.py               # 常量、DEFAULT_APPS、apps.json 原子读写、provider/GPU/expose_mode/公网 HTTPS 校验
│   ├── config_migrations.py    # 历史版本 apps.json 坏字段就地迁移
│   ├── colab_cli.py            # google-colab-cli 0.7.5 子进程适配、stdin 执行与 sessions/usage 解析
│   ├── kaggle_cli.py           # Kaggle 免费层 CLI 适配、kernel-metadata 生成、容器入口渲染与周配额本地账本
│   ├── kaggle_bridge.py        # Kaggle 反向 WSS 桥接、租约鉴权、OpenSSH ControlMaster 与自毁看门狗
│   ├── notebook_parser.py      # 模块 1：Notebook (.ipynb) 静态正则与可选 LLM 智能解析转换器
│   ├── remote_bootstrap.py     # 模块 2：llama.cpp 资产解析、双层云盘缓存与引导脚本生成
│   ├── session_manager.py      # 模块 3：SSH 隧道、看门狗保活、访问地址、每实例启动日志与会话生命周期管理
│   ├── ssh_tunnel.py           # SSH 隧道原语：ed25519/ecdsa 密钥选择与本地端口探测（进程组装在 session_manager）
│   ├── web_console.py          # 模块 4：FastAPI Web 控制台、RBAC 权限校验、CSRF/Host 守卫与标准库兼容桩
│   ├── drive_mount.py          # 模块 5：无头服务器的 Google Drive 两阶段授权挂载
│   ├── bootstrap_runner.py     # 模块 6：bootstrap 上传、后台启动与阶段化轮询
│   ├── web_page.py             # 模块 7：控制台交互脚本与页面组装（纯 DOM API）
│   ├── web_page_styles.py      # 模块 7a：控制台 CSS、静态 HTML 骨架与动效脚本
│   ├── user_store.py           # 模块 8：SQLite 多用户认证、scrypt 密码哈希、签名会话与会话级 CU 估算账本
│   ├── auth_page.py            # 模块 9：独立登录页与多用户/CU 账本弹窗模板（零 innerHTML）
│   ├── auth_web.py             # 模块 10：登录/改密/用户管理/CU 账单 API 路由
│   └── cli.py                  # CLI 命令行分发 (web / up / down / destroy / drive / status / delete / import / passwd / users)
└── tests/                      # 250+ 项无网络/无真实子进程 Mock 单元测试套件
```

---

## 2. 环境初始化（本地只需一次）

```bash
# 1. 安装当前包（注册 cryo-colab 命令）及可选 Web 依赖
python3 -m pip install -e ".[web]"

# 2. 安装官方 Colab CLI（要求 Python >= 3.12，支持 Linux / macOS / Windows WSL2）
uv tool install google-colab-cli
which colab

# 3. 触发首次本机 OAuth2 浏览器授权（切勿在无会话时运行隐藏的 colab auth 子命令）
colab usage

# 4. 准备 ed25519 SSH 密钥（Colab SSH 服务端拒收 ssh-rsa）
mkdir -p ~/.ssh && chmod 700 ~/.ssh
[ -f ~/.ssh/id_ed25519.pub ] || [ -f ~/.ssh/id_ecdsa.pub ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
```

> **注意**：
> - `fastapi / uvicorn / pydantic` 为可选依赖：未安装时仍可正常使用 `import` / `up` / `down` CLI 命令并运行全部单元测试。
> - **无头服务器上的 Google Drive**：默认优先复用本机 `colab-cli` 已授权的 `drive.file` 短期 OAuth2 令牌与可用 GCP 配额项目（也可由 `CRYO_GCP_QUOTA_PROJECT` 指定），在远端通过 `rclone mount` 全自动挂载 `/content/drive/MyDrive`，无需额外打开浏览器完成 `dfs_ephemeral` 二次授权。仅在 `rclone` 路径不可用时才回退 `colab drivemount` 两阶段网页授权；授权不可用或超时只降级为无缓存启动，同一进程内确认失败的应用会直接跳过挂载，需重试时执行 `cryo-colab drive NAME` 清除记录。
> - `apps.json` 默认在仓库根；用 `pip install` / `uv tool install` 部署时默认落到 `~/.config/cryo-colab/apps.json`，也可用 `CRYO_CONFIG_PATH` 显式指定。旧版里会让 bootstrap 失败的 `init_build_cmd: bash /content/vm/build.sh` 与 `CTX=262144` 会在读取时自动迁移并落盘。
> - 免费 Colab 账号或 Compute Units (CU) 余额不为正时，平台策略随时可能阻断 SSH 隧道与本地端口转发。

---

## 3. 日常使用说明

安装后可直接使用 `cryo-colab` 命令，或直接运行仓库根目录的 `./CryoColab.py`（两者完全等价）：

### 3.1 导入开源 Notebook (`.ipynb`) 或应用配置 (`.json`)
```bash
# 导入远程或本地 Notebook
cryo-colab import my-app https://github.com/org/repo/blob/main/demo.ipynb L4
./CryoColab.py import my-app ./local_demo.ipynb L4

# 直接导入写好的 CryoColab JSON 配置文件（如内置的 assets/deepseek-v4.1.json）或内联 JSON 字符串
cryo-colab import deepseek-v4.1 ./assets/deepseek-v4.1.json
```
- 导入 `.ipynb` 时自动剥离 `ngrok` / `cloudflared` 等内网穿透命令，将 `pip install` 规范化为远端 `python3 -m pip install`，将 `apt` 归入 `always_cmd`，将权重下载转换为 16 线程 `aria2c` 并发清单并写入 `apps.json`。
- 导入 `.json`（或内联 JSON 字符串）时直接走 `normalize_cfg` 校验并写入 `apps.json`，不强制要求显式传 GPU（默认保留 JSON 内的 `gpu` 字段，如 `deepseek-v4.1.json` 的 `G4`）。

### 3.2 从 0 CU 一键拉起与销毁
```bash
# 一键拉起默认应用（首次自动构建，后续命中 build.stamp 秒级恢复）
cryo-colab up deepseek
cryo-colab up qwen2.5-7b-l4

# 用完按 Ctrl+C，或在另一终端执行 down 立即销毁云端实例退回 0 CU
cryo-colab down deepseek

# 急停：不等保活心跳，立即断隧道并 colab stop（也可在别的机器上清掉遗留会话）
cryo-colab destroy deepseek
```

### 3.3 启动 Web 控制台、多用户管理与 HTTPS（抗机场代理）
```bash
# 首次初始化或忘记密码时重置管理员密码（终端无回显，写入 ~/.config/cryo-colab/auth.db）
cryo-colab passwd admin

# 查看已注册用户与累计估算 CU 消耗
cryo-colab users

# 启动 Web 控制台
cryo-colab web
```
- **登录与密码生命周期**：未登录访问 `/` 只返回不含敏感令牌的登录页；支持环境变量 `CRYO_ADMIN_PASSWORD` 首次自动播种管理员密码（立即以 `scrypt` 加盐哈希存入 `~/.config/cryo-colab/auth.db`，权限 `0600`，可用 `CRYO_AUTH_DB` 覆盖路径）。所有已登录用户可在右上角「改密码」在线修改密码；忘记密码可在服务器执行 `cryo-colab passwd <用户名>` 重置，管理员也可在网页「用户与账本」面板直接创建成员、设配额或重置密码（每次改密/重置均自增 `token_version`，旧设备 Cookie 立即失效）。
- **角色与会话级 CU 估算账本**：`admin` 可管理用户、导入/编辑/删除项目配置并停止任意实例；`user`（普通成员）仅可查看面板、启停本人拉起的应用与修改个人密码。CU 账本按“谁点击启动”归属积分（多实例并发时按 GPU 档位基准权重分摊 `colab usage` 实测总速率；多人共用同一已启动端口时计入启动人名下），支持设置个人 `cu_limit` 配额上限（超额禁止启动，运行中超额自动由看门狗回收至 0 CU）。
- **公网 HTTPS、Nginx 子路径反代与机场代理兼容（`nginx.conf.example` / `Caddyfile.example`）**：前端所有请求统一使用相对路径（如 `api/status`），并支持通过 `CRYO_ROOT_PATH=/cryo`（或反代头 `X-Forwarded-Prefix: /cryo`）同时兼容 Nginx 剥离前缀（`proxy_pass http://127.0.0.1:9000/;`）与原样透传（`proxy_pass http://127.0.0.1:9000;`）两种干净反代写法，无需任何 `sub_filter` 文本替换。监听地址可用 `CRYO_BIND_HOST=127.0.0.1` 收敛至本机回环，并设 `CRYO_ALLOWED_HOSTS=example.com`。登录 Cookie 采用不绑客户端 IP 的 HMAC 签名与按用户名计数防爆破，机场 `url-test` 切换出口节点不会掉线或误锁同节点他人。
- 控制台默认监听 `http://0.0.0.0:9000`；换端口用 `cryo-colab web 19443` 或 `CRYO_WEB_PORT=19443`（手工运行 `uvicorn` 时同步设 `CRYO_WEB_PORT`）。系统自动化与部署脚本仍可通过请求头 `X-Cryo-Token`（`CRYO_API_TOKEN`）完成探活。启动时自动按 `CRYO_ENV_FILE`、项目根目录 `.env`、`~/.config/cryo-colab/.env` 顺序加载环境文件（进程已有环境变量优先，模板见 `.env.example`）。
- 支持实时查看 `colab usage` 余额与费率、查看活跃会话、在线导入 Notebook / JSON 配置，以及对每个应用执行 **拉起**、**销毁**、**查看状态**、**关闭**、**删除**。
- **每个实例的启动日志可直接在控制台查看**：卡片右侧「日志」按钮打开日志弹窗，3s 轮询 `/api/logs/{name}`（登录用户均可读），覆盖 `[1/4]` 余额与余额闸门、`colab new` 实时输出、Drive 挂载、bootstrap 阶段迁移、SSH 隧道建立、就绪/销毁与报错全文；缓冲区有界 400 行，重启实例自动清空重记，实例销毁后仍可回看本次启动全过程。
- **销毁**是强制动作：置位停止事件让保活立即退出（不等 90s 心跳），同步断掉本地 SSH 隧道，后台线程跑 `colab stop -s`，状态先 `stopping` 后 `stopped`；即使当前进程没有该应用的上下文（别的机器或上一次进程遗留的会话）也能清掉。CLI 等价命令 `cryo-colab destroy NAME`。
- 所有应用访问地址统一收敛在控制台：`/api/status` 的 `endpoints` 字段与页面卡片展示每个应用的 `expose_mode`、`local_url`、`public_url`、`access_url`、运行状态、当前阶段（`stage`）与 Drive 授权链接；终端不会打印任何访问 URL。卡片会把 `0.0.0.0` 自动换成当前浏览器的主机名。
- 状态轮询靠带 30s TTL 的 `colab sessions` / `colab usage` 快照，启动过程中不额外拉子进程，前端每 60s 刷新一次；不再因全局 `colab` 锁把 HTTP 请求卡到超时。

### 3.4 访问地址暴露模式（`expose_mode`）
- 当前版本只保留 **`vps`** 一种暴露方式：通过 SSH 把远端 `remote_port` 绑定映射到控制面所在主机的 `127.0.0.1:<local_port>`（不回绑 `0.0.0.0`，不直接对公网开放），再由控制面所在 VPS 上的 Nginx / Caddy 反代对外提供 HTTPS 访问。
- 应用配置里的 `public_base_url`（如 `https://app.example.com`，须为纯净的 HTTPS 入口，不允许路径、查询、片段或账号信息）决定控制台展示的访问地址；未配置时回退展示 `http://127.0.0.1:<local_port>`。
- 历史的 `local` / `trycloudflare` 配置在读取时自动迁移为 `vps` 并落盘，不再在 Colab 实例上运行 `cloudflared`。
- 所有访问地址只在 Web 控制台（`/api/status` 的 `endpoints` 与卡片）展示，不打印到本地终端。

### 3.5 双层云盘缓存与就绪闸门（全部在 Colab VM 侧发生）
- **模型层**：Colab VM 先看 `/content/drive/MyDrive/ColabCache/<app>/models/<file>`，命中（`MODEL_CACHE_HIT_<n>`）直接复制/软链到位；未命中才用 aria2c 下载，完成后先回写 Drive 再复制到运行目录。Drive 剩余空间不足 5GB 时自动降级为本地下载。
- **工作区层**：`workspace.tar.zst` + `build.stamp`（绑定 `work_dir`、展开后 `init_build_cmd`、模型清单、`cache_paths`、是否缓存模型）；命中直接 `CACHE_HIT_RESTORE`，损坏则 `CACHE_CORRUPT_REBUILD`。包内排除权重后缀，并可额外带上 `cache_paths` 声明的目录。
- **哪些应用真能提速**：权重能放 Drive 的常规模型（如 `qwen2.5-7b-l4` 的 4.4GB GGUF）命中后能从分钟级降到秒级；`deepseek` 这类把 250GB 权重直推 tmpfs、每次重建 `bin` 的应用拿不到任何收益，所以默认 `mount_drive: false`，避免白花一轮内核启动与授权等待。
- **就绪闸门**：服务真正监听 `remote_port` 后才写 `/content/.boot_done`；超时输出 `SERVICE_NOT_READY` 并回传 `timeline.txt` 末几行与 `/content/cryo_service.log` 尾部。启动慢的应用把 `ready_timeout_sec` 调大（`deepseek` 默认 1200，旧配置会被自动抬到 1200）。
- **阶段可观测**：`/content/.boot_stage` 与 `/api/status` 的 `stage` 字段展示 `apt → always → drive → cache_restore → build → models → wait_service → cache_save → ready`；`last_message` 还会带上远端 `timeline.txt` 最后一行（如 `pin:`/`engram`），`wait_service` 阶段不再是黑盒。

### 3.6 部署到远端
- 仓库内的部署脚本（`deploy.sh`，本机运维专用、不入库）只做四件事：`rsync` 同步源码（保留远端 `apps.json` 与 `.env`）→ 比对源码哈希 → 装依赖并重启 systemd user 单元 → 用 `X-Cryo-Token` 调 `/api/status` 验收并打印余额。
- 脚本不在部署时改远端源码或 `sed -i` 单元文件；缺 `CRYO_ALLOWED_HOSTS`、`CRYO_BIND_PORT` 与实际监听不一致只提示，不偷偷改。
- 所有参数可用环境变量覆盖：`CRYO_DEPLOY_HOST` / `CRYO_DEPLOY_DIR`（默认远端 `$HOME/cryo-colab`）/ `CRYO_DEPLOY_SERVICE` / `CRYO_DEPLOY_PORT` / `CRYO_PUBLIC_HOST` / `CRYO_DEPLOY_KEY`。
- 哈希不一致直接以退出码 3 失败，杜绝“rsync 成功、远端跑的还是旧代码”。

### 3.7 通用异步任务网关 API（Colab / Kaggle 统一）
- 适用于音频合成、图像生成、模型推理等长耗时远程调用。无论应用配置为 `provider="colab"` 还是 `provider="kaggle"`，实例未启动时自动后台拉起，已热态运行时直接复用 `127.0.0.1:<local_port>`，单应用严格串行消费（并发度 `1`）。
- 请求体与上游响应字节流原样透传（支持 `application/json`、`multipart/form-data`、`audio/wav`、`image/png` 等任意内容类型），元数据持久化于 `auth.db` 的 `async_jobs` 表，载荷文件落盘至 `~/.config/cryo-colab/job_spool`（可用 `CRYO_JOB_SPOOL_DIR`、`CRYO_JOB_TTL_SEC`、`CRYO_JOB_MAX_REQ_BYTES`、`CRYO_JOB_MAX_RES_BYTES`、`CRYO_JOB_MAX_SPOOL_BYTES` 覆盖）。
```bash
# 1. 提交异步任务（支持 after=keep 复用热实例，或 after=stop 队列排空后自动销毁）
curl -X POST "https://example.com/colab/api/jobs/my-tts?path=/v1/audio/speech&after=stop" \
  -H "X-Cryo-Token: $CRYO_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"input":"hello","voice":"default"}'

# 2. 轮询状态（queued -> booting -> running -> succeeded/failed/canceled）
curl -H "X-Cryo-Token: $CRYO_API_TOKEN" \
  "https://example.com/colab/api/jobs/<job_id>"

# 3. 按上游原始 Content-Type 下载结果（音频/图片/JSON 等）
curl -H "X-Cryo-Token: $CRYO_API_TOKEN" \
  -o output.wav "https://example.com/colab/api/jobs/<job_id>/result"
```

---

## 4. 故障排查：如何判断是“设计问题”还是“实现问题”？

后续在实机运行或扩展功能时遇到问题，按以下四类判据定性归因（`[实现 Bug]`、`[设计缺陷]`、`[环境配置]`、`[外部依赖限制]`）：

### 4.1 先跑自动化测试套件验证模块契约
```bash
python3 -B -W error -m unittest discover -s tests -p "test_*.py" -v
```
- **判为 `[实现 Bug]`**：代码行为偏离了 [docs/plan.md 第 5 节](./docs/plan.md) 已声明的模块契约，能够直接针对现有函数写出一个失败的单元测试用例。
  - *示例*：某特殊格式的 `wget` 行未被 `_extract_dl_entry` 提取；某异常分支未触发 `safe_stop_session`。
  - *处理*：在 `tests/` 中新增复现单测，修改对应子模块实现使其通过。
- **判为 `[设计缺陷]`**：代码与单测 100% 符合文档契约，但现有架构、状态机或并发协议在真实场景下不自洽或存在未覆盖的模型边界。
  - *示例*：若未来需要“单台 Colab VM 同时运行多个不同应用并在单个 SSH 隧道复用多端口”，当前 `1 app_name = 1 colab session` 的 1:1 模型无法支撑。
  - *处理*：先修改 `docs/plan.md` 的架构契约与数据模型，再同步修改子模块与测试。

### 4.2 远端与本地诊断埋点速查表

| 埋点标记 / 报错信息 | 归因分类 | 判断依据与处理方式 |
| --- | --- | --- |
| `未找到 colab` / `本地端口已被占用` / `CU 余额不足` | **`[环境配置]`** | 本机 PATH、SSH 密钥、端口冲突或余额不足。按第 2 节初始化步骤排查。 |
| 状态 `waiting_drive_auth` + 卡片上的 `accounts.google.com` 链接 | **需人工一次** | 无头服务器首次挂载 Drive。在浏览器完成授权后点「已完成授权，继续启动」（或 `cryo-colab drive NAME`）；后续自动静默挂载。同一进程内再次启动会直接跳过挂载（`Drive 未挂载，无缓存继续引导`），要重试先 `cryo-colab drive NAME` 清记录。 |
| `bootstrap 启动失败 exit=124 ... >120s` | **已修复的旧 Bug** | 首次 `colab exec` 要顺带拉起 Jupyter 内核，实测可超 120s。现给 240s 预算并重试 3 次，以 `mkdir /content/.boot_lock` 做互斥，不会重复启动。 |
| `BOOT_OK cache=` 报 `list index out of range` | **已修复的旧 Bug** | 命中工作区缓存且未开启模型缓存时 `/content/.cache_state` 为空，旧版 `splitlines()[0]` 越界导致就绪瞬间误销毁。现已判空安全解析，且 `launch_app` 异常会打印完整 traceback，`colab new` 超时已放宽至 300s。 |
| `DRIVE_MISSING` / `DRIVE_SPACE_LOW free_kb=…` | **预期降级** | 未挂载 Drive 或剩余空间不足 5GB，本次走本地下载流程，不中断启动。 |
| `SERVICE_NOT_READY timeout=…s` | **视服务定性** | 启动本来就慢（`deepseek` 实测约 780s）→ 用新代码（`vm/boot.sh` 类应用自动 1200s）；若日志报参数/路径错误则归为 **`[实现 Bug]`**。 |
| `BOOT_FAILED rc=missing(引导脚本已退出)` | **自愈判定** | 引导脚本已死却没留 `.boot_rc`（内核重启 / 包装进程被杀）。现由 `pgrep /content/bootstrap.sh` 判定，不再当成“还在引导”白烧 CU。 |
| 免费账号下 SSH 隧道刚建好即断开、或 `colab new` 配额被拒 | **`[外部依赖限制]`** | Google Colab 平台对免费/0 CU 账号限制 SSH 与 GPU 分配。看门狗与 `finally` 会自动清理退出。 |
| `colab new` 报 `…/assign?...: Service Unavailable` 或 `HTTP 503` | **`[外部依赖限制]`** | 高峰期 Colab 后端容量不足，实例分配失败。CryoColab 默认将 `colab-cli` 内层重试设为 `COLAB_CLI_ASSIGN_RETRIES=0`（允许外部环境变量覆盖），改由外层按应用配置项 `new_503_retries`（`0..5`，Colab 默认 `2`，可在 Web 编辑弹窗调整）执行 15/30/45s 退避重试（期间「强行中断销毁」可立即取消，避免双层叠加放大请求触发风控），仍失败才进入 error；命令输出尾部与重试记录见卡片「日志」弹窗。 |
| `LLAMA_LAYOUT_NOT_FOUND` / `MODEL_MISSING_<n>` / 权重链接 404 | **`[外部依赖限制]`** | 上游 GitHub Release 产物结构或 HuggingFace 仓库文件路径变更。更新 `config.py` 或 `remote_bootstrap.py`。 |
| `CACHE_CORRUPT_REBUILD` | **正常自愈** | 检测到上次云盘缓存包未写完或损坏，自动删除残片并回退 `FIRST_RUN_BUILD` 重建。 |
| `SERVICE_EXITED`（附 `/content/cryo_service.log` 末尾 50 行） | **视日志内容定性** | 若日志报路径/引号/环境变量拼接错误归为 **`[实现 Bug]`**；若报云端底层 CUDA Driver 与预编译包不兼容归为 **`[外部依赖限制]`**。 |

---

## 许可证

MIT，见 [LICENSE](./LICENSE)。
