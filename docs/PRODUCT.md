# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

深度学习与大模型（LLM / Diffusion / WebUI）开发者与研究者，在本地或无头 VPS 上管理 Google Colab 云端 GPU 实例，希望免去手动打开网页笔记本、手动配置内网穿透与担心闲置烧光 Compute Units (CU) 的繁琐操作。

## Product Purpose

CryoColab 是基于 `google-colab-cli 0.7.5` 的模块化 Colab 算力与应用管理工具。支持将开源 `.ipynb` 笔记本或应用配置 JSON 一键导入为可复用的应用，提供远端首次构建与 Google Drive 双层缓存加速、SSH 隧道/临时公网暴露、闲置与预算看门狗防烧钱保活，以及集中式的本地 Web 控制台。

## Positioning

将一次性的 Colab Notebook 转化为本地可控、按需启停（0 CU 待机）、带云盘缓存恢复与实测 CU 止损看门狗的常驻算力服务，而无需改动上游 Notebook。

## Operating Context

- 运行在本地终端或远端 VPS（默认监听 `0.0.0.0:9000`），通过 `X-Cryo-Token` 与 Host/Origin 守卫保护 API。
- 管理 Google Colab 付费 GPU 规格（T4 / L4 / G4 / A100 / H100）与 Kaggle 免费层双卡规格（`T4x2` 2×16GB 显存，每周约 30h 免费额度，不消耗 CU），统一经 VPS 本机回环 `127.0.0.1:<local_port>` 反向代理暴露。
- 控制台标题区提供双卡叠放切换器，在 Colab 猩红主题与 Kaggle 钴蓝青色主题间切换并隔离展示对应平台的指标与项目编队。
- 依赖 `colab usage` 与 `colab sessions` 采样 CU 余额、每小时消耗速率与活跃会话；支持在无头环境下通过控制台完成 Google Drive 两阶段 OAuth 授权。

## Capabilities and Constraints

- **总状态监控**：实时聚合 Colab 总状态、活跃/启动中任务数、剩余 CU 余额与每小时消耗速率（CU/h）。
- **项目导入**：解析 GitHub/Colab `.ipynb` 链接、本地 `.ipynb`/`.json` 或内联 JSON 配置，支持 GPU 选择、暴露方式（自动推断 / `local` / `trycloudflare`）、可选 AI 辅助解析及项目备注（`note`）。
- **项目列表与生命周期控制**：展示已有项目的名称、状态、状态说明（运行阶段、进度、心跳指标、错误信息或 Google Drive 授权引导）、备注信息、访问方式与地址，以及完备的生命周期操作（启动/关闭、启动中途或异常强制销毁、查看详情、删除项目）。
- **安全与工程约束**：前端页面模板 `cryo_colab/web_page.py` 仅使用 DOM API（`createElement` / `textContent`），严禁使用 `innerHTML`；每个 Python 源文件不超过 350 行；无 Web 依赖时仍可导入并通过全部单元测试。

## Brand Commitments

- **显式视觉定位**：这是自用的娱乐化游戏风格算力指挥站，彻底拒绝常规企业 SaaS / 平庸后台面板。采用高张力动漫与游戏 UI 风格——以 **Persona 5（女神异闻录 5）怪盗团战斗菜单 + Borderlands（无主之地）粗黑墨线漫画网点（Halftone & Comic Ink）** 为核心视觉语言：高饱和怪盗猩红（`#d90429`）、漆黑（`#0b090a`）、漫画纸白（`#f8f5ec`）与警示柠檬黄（`#ffbe0b`），倾斜撕裂式命令菜单、粗黑描边硬阴影、半调网点（Halftone Dots）肌理，将 CU 余额表现为精力槽（SP Gauge）、将冷启动引导与强制销毁表现为战术出击与总攻击（All-Out Attack / Force Abort）。

## Evidence on Hand

- 真实默认应用配置：`deepseek`（G4, local 18080）、`qwen2.5-7b-l4`（L4, local 18081）及仓库根 `deepseek-v4.1.json`。
- 真实阶段与状态机：`idle`、`starting`、`waiting_drive_auth`、`running`、`stopping`、`stopped`、`error`，以及远端引导阶段 `apt → always → drive → cache_restore → build → models → wait_service → cache_save → ready`。

## Product Principles

1. **算力与成本透明**：剩余 CU、每小时消耗速率与活躍实例数一目了然，任何时刻都能看清钱花在哪里。
2. **状态可解释、操作可中断**：冷启动耗时长（可达数分钟至十余分钟），必须清晰呈现当前引导阶段与状态说明，并允许在启动未完成或卡住时随时强制销毁回退到 0 CU。
3. **零 XSS 纯净前端与单文件内聚**：控制台 HTML/CSS/JS 内聚于 `cryo_colab/web_page.py`（≤ 350 行），完全通过安全 DOM API 渲染动态数据。
