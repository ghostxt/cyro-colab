# CryoColab

English | **[中文](./README.zh-CN.md)**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-%E2%89%A53.10-blue.svg)](./pyproject.toml)

**CryoColab** is a modular compute & app manager for Google Colab, built on top of `google-colab-cli 0.7.5`. It provides **one-click Notebook import**, **remote first-build with a two-layer Drive cache**, **SSH tunneling with a cost-watchdog** (always scale back to 0 CU when idle), and a **multi-user web console** designed to sit behind an HTTPS reverse proxy on your own VPS.

Full architecture notes live in [docs/plan.md](./docs/plan.md); release history lives in [docs/CHANGELOG.md](./docs/CHANGELOG.md).

---

## Table of Contents

- [Why CryoColab](#why-cryocolab)
- [Repository Layout](#repository-layout)
- [Prerequisites & Installation](#prerequisites--installation)
- [Daily Usage](#daily-usage)
  - [Import a Notebook or JSON config](#31-import-a-notebook-or-json-config)
  - [Launch and destroy apps (0-CU lifecycle)](#32-launch-and-destroy-apps-0-cu-lifecycle)
  - [Web console, multi-user management & HTTPS](#33-web-console-multi-user-management--https)
  - [Exposure mode (`expose_mode`)](#34-exposure-mode-expose_mode)
  - [Two-layer Drive cache & readiness gate](#35-two-layer-drive-cache--readiness-gate)
  - [Deploying to a remote host](#36-deploying-to-a-remote-host)
- [Troubleshooting](#troubleshooting)
- [License](#license)

---

## Why CryoColab

- **Pay only for what you run.** Apps boot from 0 Compute Units (CU) on demand, and a watchdog tears the Colab instance down the moment you stop it — or the moment a user's quota is exceeded.
- **Fast cold starts.** The first remote build is archived into Google Drive (`workspace.tar.zst` + `build.stamp`, plus an optional per-model cache); subsequent launches restore in seconds instead of minutes.
- **Headless-server friendly.** Google Drive is mounted on the Colab VM through an `rclone` path that reuses existing OAuth credentials — no browser dance required on machines without a display.
- **Production-grade console.** Multi-user auth with scrypt-hashed passwords, role-based permissions (`admin`/`user`), per-user CU budget ledger, CSRF/Host guards, security headers, and clean reverse-proxy support (including sub-path mounting) for Nginx or Caddy.

---

## Repository Layout

```text
cryo-colab/
├── pyproject.toml              # Package config & CLI entry point (cryo-colab = "cryo_colab.cli:main")
├── CryoColab.py                # < 80-line thin entry: re-exports the public API
├── README.md                   # This file
├── README.zh-CN.md             # 中文说明
├── docs/                       # Design & history docs: plan.md, CHANGELOG.md, DESIGN.md, PRODUCT.md
├── Caddyfile.example           # Caddy 2 automatic-HTTPS reverse proxy template
├── nginx.conf.example          # Nginx HTTPS reverse proxy template (root or /cryo/ sub-path, no sub_filter)
├── assets/                     # Built-in app config samples (deepseek-v4.1 / minimax-h3 / qwen3.8-27b)
├── cryo_colab/
│   ├── __init__.py             # Package-level public API exports
│   ├── config.py               # Constants, DEFAULT_APPS, atomic apps.json I/O, name/GPU/expose_mode/HTTPS validation
│   ├── colab_cli.py            # google-colab-cli 0.7.5 subprocess adapter, stdin exec, sessions/usage parsing
│   ├── notebook_parser.py      # Module 1: Notebook (.ipynb) static-regex + optional LLM-assisted conversion
│   ├── remote_bootstrap.py     # Module 2: llama.cpp asset resolution, two-layer Drive cache, bootstrap script generation
│   ├── session_manager.py      # Module 3: SSH tunnel, keep-alive watchdog, access URLs, per-instance launch log, lifecycle
│   ├── ssh_tunnel.py           # SSH tunnel primitives: ed25519/ecdsa key selection & local port probing
│   ├── web_console.py          # Module 4: FastAPI web console, RBAC, CSRF/Host guards, stdlib fallback shim
│   ├── drive_mount.py          # Module 5: two-phase Google Drive auth & mounting for headless servers
│   ├── bootstrap_runner.py     # Module 6: bootstrap upload, background start, staged polling
│   ├── web_page.py             # Module 7: console interaction scripts & page assembly (pure DOM API)
│   ├── web_page_styles.py      # Module 7a: console CSS, static HTML skeleton, animation scripts
│   ├── user_store.py           # Module 8: SQLite multi-user auth, scrypt hashing, signed sessions, per-user CU ledger
│   ├── auth_page.py            # Module 9: standalone login page & user/CU-ledger dialog templates (zero innerHTML)
│   ├── auth_web.py             # Module 10: login/password/user-management/CU-billing API routes
│   └── cli.py                  # CLI dispatch (web / up / down / destroy / drive / status / delete / import / passwd / users)
└── tests/                      # 250+ unit tests, no network, no real subprocesses (fully mocked)
```

---

## Prerequisites & Installation

```bash
# 1. Install this package (registers the cryo-colab command) with optional web deps
python3 -m pip install -e ".[web]"

# 2. Install the official Colab CLI (requires Python >= 3.12; Linux / macOS / Windows WSL2)
uv tool install google-colab-cli
which colab

# 3. Trigger the first local OAuth2 browser authorization
#    (never run the hidden `colab auth` subcommand with no sessions)
colab usage

# 4. Prepare an ed25519 SSH key (Colab's SSH server rejects ssh-rsa)
mkdir -p ~/.ssh && chmod 700 ~/.ssh
[ -f ~/.ssh/id_ed25519.pub ] || [ -f ~/.ssh/id_ecdsa.pub ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
```

> **Notes**
> - `fastapi / uvicorn / pydantic` are **optional**: without them the `import` / `up` / `down` CLI commands and the entire unit-test suite still work.
> - **Google Drive on headless servers**: CryoColab first tries to reuse the short-lived `drive.file` OAuth token already authorized by `colab-cli` (plus a usable GCP quota project, or one pinned via `CRYO_GCP_QUOTA_PROJECT`) and mounts `/content/drive/MyDrive` on the remote VM through `rclone mount` — fully automatic, no extra browser authorization. Only when the rclone path is unavailable does it fall back to the interactive two-phase `colab drivemount` flow. A failed or timed-out authorization merely degrades the launch to a no-cache run; within the same process the app is then skipped for mounting until you clear the record with `cryo-colab drive NAME`.
> - **Colab Public API provisioning**: Setting `CRYO_GCP_QUOTA_PROJECT=<gcp-project-id>` enables Public API runtime creation (`POST /v1beta/runtimes`) under the default `CRYO_COLAB_CREATE_BACKEND=auto` mode, resolves the real `endpoint` from `/tun/m/assignments`, and writes `sessions.json` so subsequent `exec` / `ssh` / tunnel calls remain on `colab-cli`'s default mode (without `--public-api`). Set `CRYO_COLAB_CREATE_BACKEND=legacy` to force `colab new`, or `CRYO_COLAB_DELETE_VIA_PUBLIC_API=1` to prefer `DELETE /v1beta/runtimes/{id}` on stop.
> - `apps.json` defaults to the repository root; when installed via `pip install` / `uv tool install` it lands in `~/.config/cryo-colab/apps.json`, overridable with `CRYO_CONFIG_PATH`. Legacy configs that break bootstrap (`init_build_cmd: bash /content/vm/build.sh`, `CTX=262144`) are migrated automatically on read.
> - Free Colab accounts — or accounts whose Compute Unit balance is not positive — may have SSH tunneling and GPU allocation blocked by the platform at any time.

---

## Daily Usage

After installation you can use the `cryo-colab` command, or run `./CryoColab.py` in the repository root — the two are exactly equivalent.

### 3.1 Import a Notebook or JSON config

```bash
# Import a remote or local Notebook
cryo-colab import my-app https://github.com/org/repo/blob/main/demo.ipynb L4
./CryoColab.py import my-app ./local_demo.ipynb L4

# Import a ready-made CryoColab JSON config (e.g. the bundled assets/deepseek-v4.1.json) or an inline JSON string
cryo-colab import deepseek-v4.1 ./assets/deepseek-v4.1.json
```

- Importing `.ipynb` strips tunneling commands such as `ngrok` / `cloudflared`, normalizes `pip install` into remote `python3 -m pip install`, collects `apt` lines into `always_cmd`, and converts weight downloads into a 16-thread `aria2c` manifest in `apps.json`.
- Importing `.json` (or an inline JSON string) goes straight through `normalize_cfg` validation; passing a GPU explicitly is optional — the `gpu` field inside the JSON is preserved by default (e.g. `G4` in `deepseek-v4.1.json`).

### 3.2 Launch and destroy apps (0-CU lifecycle)

```bash
# One-click launch (first run builds; later runs hit build.stamp and restore in seconds)
cryo-colab up deepseek
cryo-colab up qwen2.5-7b-l4

# Press Ctrl+C when done, or run `down` in another terminal to destroy the instance back to 0 CU
cryo-colab down deepseek

# Emergency stop: drop the tunnel immediately without waiting for the keep-alive heartbeat,
# then `colab stop` (also cleans up sessions left behind on other machines)
cryo-colab destroy deepseek
```

### 3.3 Web console, multi-user management & HTTPS

```bash
# Seed or reset the admin password (no terminal echo; stored in ~/.config/cryo-colab/auth.db)
cryo-colab passwd admin

# List registered users and their accumulated estimated CU consumption
cryo-colab users

# Start the web console
cryo-colab web
```

- **Login & password lifecycle**: unauthenticated `GET /` returns only a login page with no sensitive tokens embedded. `CRYO_ADMIN_PASSWORD` can seed the very first admin password (immediately scrypt-hashed into `~/.config/cryo-colab/auth.db`, mode `0600`, path overridable via `CRYO_AUTH_DB`). Logged-in users can change their password from the top-right menu; a forgotten password can be reset server-side with `cryo-colab passwd <user>`, and admins can create members, set quotas, or reset passwords directly in the web panel (every change increments `token_version`, instantly invalidating cookies on old devices).
- **Roles & per-user CU ledger**: `admin` manages users, imports/edits/deletes project configs and stops any instance; `user` can view the dashboard, start/stop apps launched by themselves, and change their own password. CU consumption is attributed to whoever clicked launch (concurrent instances split the measured `colab usage` rate proportionally by GPU tier; sharing an already-running instance bills the original launcher). A per-user `cu_limit` quota blocks new launches when exceeded, and the watchdog automatically reclaims running instances back to 0 CU when the quota is hit mid-run.
- **Public HTTPS, Nginx sub-path proxying & proxy-client compatibility** (`nginx.conf.example` / `Caddyfile.example`): all frontend requests use relative paths (e.g. `api/status`) and `CRYO_ROOT_PATH=/cryo` (or the `X-Forwarded-Prefix: /cryo` header) supports both prefix-stripping (`proxy_pass http://127.0.0.1:9000/;`) and pass-through (`proxy_pass http://127.0.0.1:9000;`) proxy styles — no `sub_filter` rewriting needed. Bind to loopback with `CRYO_BIND_HOST=127.0.0.1` and pin hostnames with `CRYO_ALLOWED_HOSTS=example.com`. Login cookies use HMAC signatures not bound to client IP, with per-username rate limiting, so switching egress nodes on a proxy client neither drops the session nor locks out other users on the same node.
- The console listens on `http://0.0.0.0:9000` by default; use `cryo-colab web 19443` or `CRYO_WEB_PORT=19443` to change the port (set `CRYO_WEB_PORT` as well when running `uvicorn` manually). Automation and deployment scripts can still probe with the `X-Cryo-Token` header (`CRYO_API_TOKEN`).
- The console shows live `colab usage` balance & burn rate, active sessions, online Notebook/JSON import, and per-app actions: **launch**, **destroy**, **status**, **close**, **delete**.
- **Per-instance launch logs in the console**: the "Logs" button on each card opens a dialog polling `/api/logs/{name}` every 3 s (readable by any logged-in user), covering the `[1/4]` balance gate, live `colab new` output, Drive mounting, bootstrap stage transitions, SSH tunnel establishment, ready/destroy events and full error text. The buffer is bounded at 400 lines, cleared on relaunch, and remains reviewable after the instance is destroyed.
- **Destroy is a forced action**: it sets the stop event so the keep-alive exits immediately (no 90 s heartbeat wait), tears down the local SSH tunnel, and runs `colab stop -s` in a background thread — status goes `stopping` then `stopped`. It works even when the current process has no context for that app (e.g. sessions left by another machine or a previous process). CLI equivalent: `cryo-colab destroy NAME`.
- All access URLs live in the console only: `/api/status`'s `endpoints` field and the app cards show `expose_mode`, `local_url`, `public_url`, `access_url`, run state, current `stage`, and Drive auth links. Nothing is printed to the terminal; cards automatically replace `0.0.0.0` with the browser's hostname.
- Status polling relies on 30-second-TTL snapshots of `colab sessions` / `colab usage`; no extra subprocesses are spawned during launch, and the frontend refreshes every 60 s — HTTP requests are never blocked to timeout by a global `colab` lock.

### 3.4 Exposure mode (`expose_mode`)

- The current version keeps a single mode: **`vps`**. The remote `remote_port` is forwarded over SSH to `127.0.0.1:<local_port>` on the host running the console (never re-bound to `0.0.0.0`, never exposed directly to the internet); HTTPS access is then terminated by Nginx or Caddy on that VPS.
- The per-app `public_base_url` (e.g. `https://app.example.com` — must be a clean HTTPS origin, no path/query/fragment/credentials) determines the access URL shown in the console; without it, the display falls back to `http://127.0.0.1:<local_port>`.
- Legacy `local` / `trycloudflare` values are automatically migrated to `vps` on read; `cloudflared` is no longer run on Colab instances.
- Access URLs are only ever displayed in the web console, never printed to the terminal.

### 3.5 Two-layer Drive cache & readiness gate

Everything below happens on the Colab VM side:

- **Model layer**: the VM first checks `/content/drive/MyDrive/ColabCache/<app>/models/<file>`; hits (`MODEL_CACHE_HIT_<n>`) are copied/symlinked into place, misses are downloaded with aria2c and written back to Drive before use. Less than 5 GB free on Drive degrades gracefully to local download.
- **Workspace layer**: `workspace.tar.zst` + `build.stamp` (bound to `work_dir`, the expanded `init_build_cmd`, the model manifest, `cache_paths`, and whether models are cached). A hit yields `CACHE_HIT_RESTORE`; corruption yields `CACHE_CORRUPT_REBUILD`. Weight-file suffixes are excluded from the archive; extra directories can be included via `cache_paths`.
- **Which apps actually benefit**: regular models whose weights fit on Drive (e.g. `qwen2.5-7b-l4`'s 4.4 GB GGUF) drop from minutes to seconds. Apps like `deepseek`, which push ~250 GB of weights straight into tmpfs and rebuild `bin` every time, gain nothing — hence `mount_drive: false` by default, avoiding a wasted kernel start and auth wait.
- **Readiness gate**: `/content/.boot_done` is written only after the service actually listens on `remote_port`. On timeout, `SERVICE_NOT_READY` is emitted with the tail of `timeline.txt` and `/content/cryo_service.log`. For slow-starting apps, raise `ready_timeout_sec` (`deepseek` defaults to 1200; older configs are raised automatically).
- **Stage observability**: `/content/.boot_stage` and the `stage` field of `/api/status` expose `apt → always → drive → cache_restore → build → models → wait_service → cache_save → ready`; `last_message` also carries the last line of the remote `timeline.txt` (e.g. `pin:`/`engram`), so `wait_service` is no longer a black box.

### 3.6 Deploying to a remote host

A deployment helper script (kept on the operator's machine, not committed) does exactly four things: `rsync` the source (preserving the remote `apps.json`) → compare source hashes → install dependencies and restart the systemd user unit → verify `/api/status` with `X-Cryo-Token` and print the balance. A hash mismatch fails hard with exit code 3 — no more "rsync succeeded but the remote still runs old code". All parameters are overridable via `CRYO_DEPLOY_HOST` / `CRYO_DEPLOY_DIR` / `CRYO_DEPLOY_SERVICE` / `CRYO_DEPLOY_PORT` / `CRYO_PUBLIC_HOST` / `CRYO_DEPLOY_KEY`.

---

## Troubleshooting

When something breaks on a real machine or during feature development, classify the root cause into one of four categories — `[Implementation Bug]`, `[Design Flaw]`, `[Environment Config]`, `[External Dependency Limit]` — before touching code.

### Verify module contracts with the test suite first

```bash
python3 -B -W error -m unittest discover -s tests -p "test_*.py" -v
```

- **`[Implementation Bug]`**: the code deviates from the module contracts declared in [docs/plan.md §5](./docs/plan.md), and you can write a failing unit test against the existing functions.
  - *Example*: a specially formatted `wget` line isn't extracted by `_extract_dl_entry`.
  - *Action*: add a reproducing test in `tests/`, then fix the submodule implementation.
- **`[Design Flaw]`**: code and tests match the documented contract 100%, but the architecture, state machine, or concurrency protocol is inconsistent under real-world conditions.
  - *Example*: running multiple apps on a single Colab VM behind one multiplexed SSH tunnel — the current `1 app_name = 1 colab session` model cannot support it.
  - *Action*: update the architecture contract in `docs/plan.md` first, then sync the modules and tests.

### Diagnostic markers cheat sheet

| Marker / error | Category | Meaning & action |
| --- | --- | --- |
| `colab not found` / `local port already in use` / `insufficient CU balance` | **`[Environment Config]`** | Local PATH, SSH keys, port conflict, or balance. Re-check the installation steps. |
| Status `waiting_drive_auth` with an `accounts.google.com` link on the card | **One-time manual step** | First Drive mount on a headless server. Complete authorization in the browser, then click "authorization done, continue" (or run `cryo-colab drive NAME`). Later launches mount silently. |
| `bootstrap launch failed exit=124 ... >120s` | **Fixed legacy bug** | First `colab exec` also spins up the Jupyter kernel and can exceed 120 s. Now budgeted at 240 s with 3 retries, mutex via `mkdir /content/.boot_lock`. |
| `BOOT_OK cache=` raising `list index out of range` | **Fixed legacy bug** | `.cache_state` was empty when the workspace cache hit with model caching off; the old `splitlines()[0]` overflowed and killed a ready instance. Now parsed null-safely, `launch_app` prints full tracebacks, and `colab new` timeout is 300 s. |
| `DRIVE_MISSING` / `DRIVE_SPACE_LOW free_kb=…` | **Expected degradation** | Drive unmounted or < 5 GB free: this run uses local download; launch continues. |
| `SERVICE_NOT_READY timeout=…s` | **Depends on the service** | Genuinely slow start (`deepseek` takes ~780 s in practice) → use current code (auto-1200 s for `vm/boot.sh`-style apps); if logs show parameter/path errors, classify as **`[Implementation Bug]`**. |
| `BOOT_FAILED rc=missing (bootstrap script exited)` | **Self-healing check** | Bootstrap died without writing `.boot_rc` (kernel restart / wrapper killed). Now detected via `pgrep /content/bootstrap.sh` instead of burning CU as "still booting". |
| SSH tunnel drops right after creation on a free account, or `colab new` quota refused | **`[External Dependency Limit]`** | Google Colab restricts SSH and GPU allocation for free/0-CU accounts. The watchdog and `finally` blocks clean up automatically. |
| `colab new` fails with `…/assign?...: Service Unavailable` (HTTP 503 reason phrase, no numeric code) | **`[External Dependency Limit]`** | Colab backend capacity exhaustion at peak hours. colab-cli retries internally with 10/20/40 s backoff (covering 502/503/504); CryoColab retries 3 more times at 15/30/45 s (cancellable via force-destroy). Only then does the app enter error state; output tail and retry history are in the card's Logs dialog. |
| `LLAMA_LAYOUT_NOT_FOUND` / `MODEL_MISSING_<n>` / weight URL 404 | **`[External Dependency Limit]`** | Upstream GitHub Release layout or HuggingFace repo paths changed. Update `config.py` or `remote_bootstrap.py`. |
| `CACHE_CORRUPT_REBUILD` | **Normal self-healing** | Last Drive cache archive was incomplete or corrupt; fragments are deleted and the app rebuilds via `FIRST_RUN_BUILD`. |
| `SERVICE_EXITED` (with the last 50 lines of `/content/cryo_service.log`) | **Depends on log content** | Path/quoting/env-assembly errors → **`[Implementation Bug]`**; cloud-side CUDA driver incompatibility with prebuilt binaries → **`[External Dependency Limit]`**. |

---

## License

MIT — see [LICENSE](./LICENSE).
