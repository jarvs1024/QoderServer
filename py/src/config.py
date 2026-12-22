from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


def _to_camel(s: str) -> str:
    parts = s.split('_')
    return parts[0] + ''.join(w.capitalize() for w in parts[1:])


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=_to_camel, populate_by_name=True)


def _expand_env_vars(obj: Any) -> Any:
    if isinstance(obj, str):
        return re.sub(r'\$\{([^}]+)\}', lambda m: os.environ.get(m.group(1), ''), obj)
    if isinstance(obj, dict):
        return {k: _expand_env_vars(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand_env_vars(v) for v in obj]
    return obj


def _load_dotenv() -> None:
    for path in ['.env', '../.env']:
        p = Path(path)
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' not in line:
                continue
            key, _, value = line.partition('=')
            key, value = key.strip(), value.strip()
            if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                value = value[1:-1]
            if key not in os.environ:
                os.environ[key] = value
        break


class ServerConfig(CamelModel):
    port: int = 8080
    host: str = '0.0.0.0'
    api_key: str = ''
    body_limit: str = '8mb'
    cors_origins: list[str] = ['http://localhost:3000']


class QoderConfig(CamelModel):
    edition: Literal['cn', 'intl'] = 'cn'
    token: str = Field(min_length=1)
    config_dir: str = 'test-run/data/qoder'
    model: str = 'auto'
    vpc_endpoint: str | None = None
    proxy: str | None = None
    profile: str = 'readonly'
    system_prompt: str | None = None
    persist_session: bool = True


class SessionConfig(CamelModel):
    max_concurrent: int = 8
    queue_max: int = 32
    idle_ttl: int = 600_000
    max_lifetime: int = 7_200_000
    turn_timeout: int = 600_000
    max_turns: int = 30
    event_buffer_size: int = 2000


class WarmPoolConfig(CamelModel):
    size: int = 2
    idle_ttl: int = 300_000


class LoggingConfig(CamelModel):
    level: str = 'info'
    dir: str = 'test-run/logs'
    retention_days: int = 14
    log_tool_input: bool = False


class StorageConfig(CamelModel):
    workspace_root: str = 'test-run/data/workspaces'
    workspace_ttl: int = 604_800_000


class Config(CamelModel):
    server: ServerConfig
    qoder: QoderConfig
    session: SessionConfig
    warm_pool: WarmPoolConfig
    logging: LoggingConfig
    storage: StorageConfig


def load_config(config_path: str | None = None) -> Config:
    _load_dotenv()

    path = config_path or os.environ.get('QODER_CONFIG_PATH', '/etc/qoder-server/config.yaml')
    raw: dict = {}
    try:
        with open(path) as f:
            raw = yaml.safe_load(f) or {}
    except FileNotFoundError:
        pass

    expanded = _expand_env_vars(raw)
    return Config.model_validate(expanded)
