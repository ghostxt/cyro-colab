# Changelog

本项目重要变更按时间倒序记录。

## [Unreleased] - 2026-11-24

### Added（新增）
- **多用户认证与会话级 CU 估算账本（`cryo_colab/user_store.py`、`cryo_colab/auth_web.py`、`cryo_colab/auth_page.py`）**：
  - 基于标准库 SQLite WAL（`~/.config/cryo-colab/auth.db`，权限 `0600`，可用 `CRYO_AUTH_DB` 覆盖）与 `hashlib.scrypt` 加盐哈希实现轻量用户管理。
  - 支持 `admin` / `user` 两级角色：管理员可创建/启禁用/删除账号、重置成员密码、设置或清零个人 `cu_limit` 配额并导入/编辑/删除项目；普通成员仅可启停本人拉起的实例、查看个人账单与在线修改密码。
  - 支持环境变量 `CRYO_ADMIN_PASSWORD` 首次自动播种管理员，并提供宿主机无回显 CLI 命令 `cryo-colab passwd [用户名]` 与 `cryo-colab users`。
  - 启动实例时记录启动人并校验个人 CU 配额；看门狗按 `colab usage` 实测费率积分入账（多实例并发按 GPU 权重比例分摊总速率），运行中触达个人配额上限或账号被禁用时自动回收实例至 `0 CU`。
- **前端相对路径与 `CRYO_ROOT_PATH` 子路径反代支持**：
  - 控制台与登录页全部 API 请求改为相对路径（如 `api/status`、`api/auth/login`），内置无尾斜杠自动补齐逻辑。
  - 新增 `RootPathMiddleware` ASGI 中间件与 `CRYO_ROOT_PATH` / `X-Forwarded-Prefix` 适配，同时兼容 Nginx 剥离前缀与原样透传两种干净反代写法（无需 `sub_filter`）。
- **反向代理配置模板**：新增 [nginx.conf.example](../nginx.conf.example)（含防点击劫持安全头、HSTS 与按 IP 登录限速）与 [Caddyfile.example](../Caddyfile.example)（针对机场代理优化的标准 443 直签证书与关闭 UDP `h3` 配置）。
- **新增测试套件**：新增 [tests/test_user_store.py](../tests/test_user_store.py)、[tests/test_auth_web_and_cli.py](../tests/test_auth_web_and_cli.py)、[tests/test_launch_resilience.py](../tests/test_launch_resilience.py)。

- **Web 控制台布局与交互优化（`web_page.py`、`web_page_styles.py`、`auth_page.py`）**：
  - 保留漫画战术视觉风格，压缩顶栏字号与账号胶囊实现桌面单行排布，首屏可见项目提升至 2 张以上；移动端 `<=680px` 取消斜切/旋转并补齐 `min-width: 0` 消除窄屏溢出。
  - 「+ 添加项目」收进模态弹窗（普通成员自动隐藏），项目列表默认享满宽；标题栏新增 `全部 / 运行中 / 启动中 / 异常` 分段筛选、代号/备注实时搜索与活跃状态置顶排序。
  - 卡片操作分级：主操作外显并按状态高亮「查看日志」，低频管理项（编辑/查看/清理残余/删除）收敛至 `更多 ▾` 下拉菜单；内部区块改色块 + 左侧粗色条降噪并去除重复状态文案。
  - **服务就绪前隐藏访问入口**：非运行态（待机/引导/待授权/异常/销毁中）不渲染服务访问 URL；仅就绪运行后展示去重后的公网/本地入口并附一键复制；启动日志弹窗新增复制日志、立即刷新与滚底状态指示；命令条增加显式复制徽标；登录页标题与 `ACCESS GATE` 同行对齐。
  - 拆出 `cryo_colab/web_page_styles.py` 承载样式、HTML 骨架与动效脚本，维持各源码文件 `<= 350` 行预算。
- **每实例启动日志可视化（`session_manager.py`、`web_console.py`、`web_page.py`、`bootstrap_runner.py`）**：
  - `SessionContext` 新增有界 400 行启动日志缓冲与 `ctx.log()`（打印 + 落缓冲）；覆盖启动四步、`colab new` 实时输出、bootstrap 阶段迁移、隧道建立/重连、探针失败、销毁原因与报错全文。
  - Web 控制台卡片新增「日志」按钮与弹窗，3s 轮询新增的 `GET /api/logs/{app_name}`（登录用户可读），自动滚底跟随；实例销毁后日志仍可回看，下次启动自动清空重记。
- **`colab new` 命中 `503 Service Unavailable` 自动重试 3 次（`colab_cli.py`、`session_manager.py`）**：`run_stream` 改为逐行 tee（实时透传终端 + `on_output` 回调入启动日志），非零退出抛出的 RuntimeError 附输出尾部（最多 600 字符，503 不再隐没）；新增 `BACKEND_503_RE`/`is_backend_unavailable` 判定与 `retry_on/retries/backoff/abort` 参数化重试，启动策略（重试 3 次、15/30/45s 退避、停止事件可取消）由 `launch_app` 显式传入。
- **拆出 `cryo_colab/ssh_tunnel.py`**：`ssh_identity`/`port_free` 迁入新模块并经 `session_manager` 重导出（保持既有 patch 兼容面），为启动日志能力腾出 350 行模块预算。

### Security（安全加固）
- **未登录零令牌泄露**：未认证访问 `GET /` 仅返回独立登录页，不再内嵌 `CRYO_TOKEN`；浏览器登录后改为 `HttpOnly; SameSite=Lax` 签名 Cookie（HTTPS 反代自动附 `Secure`，不绑定客户端出口 IP 以兼容机场节点切换）+ 会话级 CSRF 令牌。
- **服务端登出即刻吊销**：新增 SQLite `revoked_sessions` 表（存 Cookie SHA-256 摘要并自动清理过期项），调用 `/api/auth/logout` 后重放旧 Cookie 立即返回 `401`。
- **双维度防爆破限流与抗刷表淘汰**：按 `(client_ip, username)`（5 次/5 分钟）与 `client_ip` 全局喷洒上限（20 次/5 分钟）双桶限流，防止攻击者锁死合法 `admin` 或跨用户名喷洒密码；超 2048 条时按过期时间精准淘汰而非整表清空；无 `X-Real-IP` 时取 `X-Forwarded-For` 最右一项防伪造。
- **安全响应头注入**：ASGI 中间件与 Nginx 模板双层注入 `X-Frame-Options: DENY`、`Content-Security-Policy: frame-ancestors 'none'`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: same-origin`、HTTPS 下 `Strict-Transport-Security` 及 `/api/*` 的 `Cache-Control: no-store`。
- **移除主 Token 明文打印**：`serve()` 不再向标准输出/日志打印 `CRYO_TOKEN`。

### Fixed（修复）
- **修复 503 外层重试不触发（`colab_cli.py`）**：colab-cli 的 `ColabRequestError` 只带 HTTP reason 短语 `Service Unavailable`（响应文本不含数字 `503`），旧 `BACKEND_503_RE` 字面匹配永不命中，`colab new` 失败后从未进入外层重试；现匹配可选 `503` 前缀的 reason 短语（502/504 不误判），并用生产实据文本锁定回归。
- **修复缓存命中就绪时 `IndexError: list index out of range`（`bootstrap_runner.py`）**：当应用关闭模型缓存且命中工作区 Drive 缓存时 `/content/.cache_state` 未创建，探针返回 `BOOT_OK cache=` 导致 `splitlines()[0]` 越界并误销毁已就绪实例；现已判空安全解析，并同步加固看门狗 `CACHE_STATE:` / `GPU_UTIL:` 空值解析。
- **修复深色弹窗内密码输入框白底白字（`web_page.py`、`auth_page.py`）**：将 `input[type="password"]` 与 `input:-webkit-autofill` 纳入统一纸白底墨黑字样式，并为 `.auth-dialog input/select` 显式锁定配色。
- **提升启动排障与高峰期容错（`session_manager.py`）**：`launch_app` 异常捕获追加 `traceback.print_exc(file=sys.stdout)` 输出完整调用栈；`colab new` 超时由 `180s` 放宽至 `300s`。
- **部署脚本兼容加固（`deploy.sh`）**：`rsync` 排除 `*.db` / `*.db-wal` / `*.db-shm` / `Caddyfile`，多域名 `CRYO_ALLOWED_HOSTS` 验收时自动截取首个域名作为 `Host` 头。
