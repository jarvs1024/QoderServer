from __future__ import annotations

import json
import logging
import os
import sys
from contextvars import ContextVar
from pathlib import Path
from typing import Any

_ctx_session: ContextVar[str] = ContextVar('session_id', default='')
_ctx_turn: ContextVar[str] = ContextVar('turn_id', default='')

_logger: logging.Logger | None = None
_usage_path: Path | None = None


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.session_id = _ctx_session.get('')
        record.turn_id = _ctx_turn.get('')
        return True


def setup_logging(level: str = 'info', log_dir: str = '/var/log/qoder-server') -> logging.Logger:
    global _logger, _usage_path

    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)
    _usage_path = log_path / 'usage.jsonl'

    logger = logging.getLogger('qoder-server')
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.addFilter(ContextFilter())

    fmt = logging.Formatter('{"time":"%(asctime)s","level":"%(levelname)s","session_id":"%(session_id)s","turn_id":"%(turn_id)s","msg":"%(message)s"}')

    app_handler = logging.FileHandler(log_path / 'app.log')
    app_handler.setFormatter(fmt)
    app_handler.addFilter(ContextFilter())
    logger.addHandler(app_handler)

    err_handler = logging.FileHandler(log_path / 'error.log')
    err_handler.setLevel(logging.ERROR)
    err_handler.setFormatter(fmt)
    err_handler.addFilter(ContextFilter())
    logger.addHandler(err_handler)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
    logger.addHandler(console)

    _logger = logger
    return logger


def get_logger() -> logging.Logger:
    if _logger is None:
        return logging.getLogger('qoder-server')
    return _logger


def set_context(session_id: str = '', turn_id: str = '') -> None:
    if session_id:
        _ctx_session.set(session_id)
    if turn_id:
        _ctx_turn.set(turn_id)


def write_usage(record: dict[str, Any]) -> None:
    if _usage_path is None:
        return
    try:
        import time
        record['ts'] = int(time.time() * 1000)
        with open(_usage_path, 'a') as f:
            f.write(json.dumps(record) + '\n')
    except Exception:
        pass
