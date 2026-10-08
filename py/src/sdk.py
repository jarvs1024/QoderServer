from __future__ import annotations

from importlib import import_module
from typing import Any

# 国内版/国际版 SDK 包名不同但 API 同名,可同时安装,按 qoder.edition 在运行期选择
_EDITIONS = {'cn': 'qodercn_agent_sdk', 'intl': 'qoder_agent_sdk'}

_modules: dict[str, Any] = {}


def load_sdk(edition: str) -> Any:
    mod_name = _EDITIONS.get(edition)
    if mod_name is None:
        raise ValueError(f"unknown qoder.edition: {edition!r} (expected 'cn' or 'intl')")
    if mod_name not in _modules:
        _modules[mod_name] = import_module(mod_name)
    return _modules[mod_name]
