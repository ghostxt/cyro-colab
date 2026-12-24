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
