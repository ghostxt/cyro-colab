# -*- coding: utf-8 -*-
"""CryoColab 包入口：聚合导出各子模块公开 API。

`config` 与 `colab_cli` 是本包的基础契约，始终可用；`notebook_parser`、`remote_bootstrap`、
`session_manager`、`web_console`、`cli` 在拆分推进期间可能尚未落盘，因此逐个以
try/except ImportError 安全导入：缺失时对应模块名置为 None，落盘后无需再改本文件即可自动导出。
"""
from __future__ import annotations

from . import colab_cli, config
from .colab_cli import (
    OS_ERROR_EXIT,
    TIMEOUT_EXIT,
    cached_capture,
    capture_colab,
    colab_bin,
    colab_python,
    invalidate_snapshots,
    parse_active_sessions,
    parse_usage,
    run_stream,
    run_visible,
    session_alive,
)
from .config import (
    BOOTSTRAP_TIMEOUT_S,
    CONFIG_LOCK,
    CONFIG_PATH,
    DEFAULT_APPS,
    FALLBACK_RATES_UNVERIFIED,
    LLAMA_PINNED_CUDA,
    LLAMA_PINNED_TAG,
    LLAMA_RELEASES_API,
    MODEL_EXTS,
    NB_MAX_BYTES,
    SSH_DEST,
    STAGE,
    VALID_APP_NAME_RE,
    VALID_EXPOSE_MODES,
    VALID_GPUS,
    VALID_KAGGLE_GPUS,
    VALID_PROVIDERS,
    VENV,
    _assert_public_https,
    _atomic_write_json,
    _die,
    _port,
    _SafeRedirect,
    load_apps,
    normalize_cfg,
    normalize_expose_mode,
    normalize_gpu,
    normalize_provider,
    save_apps,
    validate_app_name,
)

_CONFIG_EXPORTS = (
    "BOOTSTRAP_TIMEOUT_S",
    "CONFIG_LOCK",
    "CONFIG_PATH",
    "DEFAULT_APPS",
    "FALLBACK_RATES_UNVERIFIED",
    "LLAMA_PINNED_CUDA",
    "LLAMA_PINNED_TAG",
    "LLAMA_RELEASES_API",
    "MODEL_EXTS",
    "NB_MAX_BYTES",
    "SSH_DEST",
    "STAGE",
    "VALID_APP_NAME_RE",
    "VALID_EXPOSE_MODES",
    "VALID_GPUS",
    "VALID_KAGGLE_GPUS",
    "VALID_PROVIDERS",
    "VENV",
    "_SafeRedirect",
    "_assert_public_https",
    "_atomic_write_json",
    "_die",
    "_port",
    "load_apps",
    "normalize_cfg",
    "normalize_expose_mode",
    "normalize_gpu",
    "normalize_provider",
    "save_apps",
    "validate_app_name",
)
_COLAB_CLI_EXPORTS = (
    "OS_ERROR_EXIT",
    "TIMEOUT_EXIT",
    "cached_capture",
    "capture_colab",
    "colab_bin",
    "colab_python",
    "invalidate_snapshots",
    "parse_active_sessions",
    "parse_usage",
    "run_stream",
    "run_visible",
    "session_alive",
)

try:
    from . import notebook_parser
    from .notebook_parser import (
        _extract_dl_entry,
        _extract_hf_entry,
        _shell_line,
        _split_chain,
        fetch_notebook,
        parse_ipynb_llm,
        parse_ipynb_static,
    )
except ImportError:  # pragma: no cover - 拆分推进期间下游模块可能尚未落盘
    notebook_parser = None  # type: ignore[assignment]
else:
    _NOTEBOOK_EXPORTS = (
        "_extract_dl_entry",
        "_extract_hf_entry",
        "_shell_line",
        "_split_chain",
        "fetch_notebook",
        "parse_ipynb_llm",
        "parse_ipynb_static",
    )

try:
    from . import remote_bootstrap
    from .remote_bootstrap import (
        _llama_setup_lines,
        _new_heredoc_tag,
        boot_probe_code,
        generate_remote_bootstrap,
        resolve_llamacpp_urls,
    )
except ImportError:  # pragma: no cover - 拆分推进期间下游模块可能尚未落盘
    remote_bootstrap = None  # type: ignore[assignment]
else:
    _REMOTE_BOOTSTRAP_EXPORTS = (
        "_llama_setup_lines",
        "_new_heredoc_tag",
        "boot_probe_code",
        "generate_remote_bootstrap",
        "resolve_llamacpp_urls",
    )

try:
    from . import session_manager
    from .session_manager import (
        SESSION_LOCK,
        SESSION_REGISTRY,
        STOP_ALL,
        SessionContext,
        _ensure_running,
        destroy_app,
        get_or_create_context,
        keepalive_and_watchdog,
        launch_app,
        port_free,
        request_stop,
        safe_stop_session,
        spawn_ssh_tunnel,
        ssh_identity,
        stop_everything,
        terminate_tunnel,
    )
except ImportError:  # pragma: no cover - 拆分推进期间下游模块可能尚未落盘
    session_manager = None  # type: ignore[assignment]
else:
    _SESSION_MANAGER_EXPORTS = (
        "SESSION_LOCK",
        "SESSION_REGISTRY",
        "STOP_ALL",
        "SessionContext",
        "_ensure_running",
        "destroy_app",
        "get_or_create_context",
        "keepalive_and_watchdog",
        "launch_app",
        "port_free",
        "request_stop",
        "safe_stop_session",
        "spawn_ssh_tunnel",
        "ssh_identity",
        "stop_everything",
        "terminate_tunnel",
    )

try:
    from . import web_console
    from .web_console import (
        CRYO_TOKEN,
        ConfigReq,
        HAVE_WEB_DEPS,
        LOCAL_HOSTS,
        LOCAL_ORIGINS,
        PAGE,
        HTTPException,
        HTMLResponse,
        ImportReq,
        Request,
        _guard,
        api_app_status,
        api_config,
        api_delete,
        api_import,
        api_start,
        api_status,
        api_stop,
        app,
        serve,
        web_ui,
    )
except ImportError:  # pragma: no cover - 拆分推进期间下游模块可能尚未落盘
    web_console = None  # type: ignore[assignment]
else:
    _WEB_CONSOLE_EXPORTS = (
        "CRYO_TOKEN",
        "ConfigReq",
        "HAVE_WEB_DEPS",
        "HTMLResponse",
        "HTTPException",
        "ImportReq",
        "LOCAL_HOSTS",
        "LOCAL_ORIGINS",
        "PAGE",
        "Request",
        "_guard",
        "api_app_status",
        "api_config",
        "api_delete",
        "api_import",
        "api_start",
        "api_status",
        "api_stop",
        "app",
        "serve",
        "web_ui",
    )

try:
    from . import cli
    from .cli import cli_delete, cli_destroy, cli_drive, cli_import, cli_passwd, cli_status, cli_users, main
except ImportError:  # pragma: no cover - 拆分推进期间下游模块可能尚未落盘
    cli = None  # type: ignore[assignment]
else:
    _CLI_EXPORTS = ("cli_delete", "cli_destroy", "cli_drive", "cli_import", "cli_passwd", "cli_status", "cli_users", "main")

<<<<<<< HEAD
from . import auth_page, auth_web, bootstrap_runner, colab_public_api, drive_mount, job_gateway, kaggle_bridge, kaggle_cli, user_store, web_page
=======
from . import auth_page, auth_web, bootstrap_runner, drive_mount, kaggle_bridge, kaggle_cli, user_store, web_page
>>>>>>> parent of f664b5b (feat: 新增异步任务网关、.env 自动加载与可配置 503 重试策略)
from .drive_mount import DriveMount, ensure_drive_mounted, mount_phase, verify_mounted
from .web_page import PAGE as PAGE_TEMPLATE

<<<<<<< HEAD
__all__ = ["colab_cli", "colab_public_api", "config", "env_loader", "load_dotenv", *_CONFIG_EXPORTS, *_COLAB_CLI_EXPORTS,
           "auth_page", "auth_web", "bootstrap_runner", "drive_mount", "job_gateway", "kaggle_bridge", "kaggle_cli", "user_store", "web_page",
=======
__all__ = ["colab_cli", "config", *_CONFIG_EXPORTS, *_COLAB_CLI_EXPORTS,
           "auth_page", "auth_web", "bootstrap_runner", "drive_mount", "kaggle_bridge", "kaggle_cli", "user_store", "web_page",
>>>>>>> parent of f664b5b (feat: 新增异步任务网关、.env 自动加载与可配置 503 重试策略)
           "DriveMount", "ensure_drive_mounted", "mount_phase", "verify_mounted", "PAGE_TEMPLATE"]
if notebook_parser is not None:
    __all__ += ["notebook_parser", *_NOTEBOOK_EXPORTS]
if remote_bootstrap is not None:
    __all__ += ["remote_bootstrap", *_REMOTE_BOOTSTRAP_EXPORTS]
if session_manager is not None:
    __all__ += ["session_manager", *_SESSION_MANAGER_EXPORTS]
if web_console is not None:
    __all__ += ["web_console", *_WEB_CONSOLE_EXPORTS]
if cli is not None:
    __all__ += ["cli", *_CLI_EXPORTS]
