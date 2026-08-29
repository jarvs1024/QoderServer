#!/usr/bin/env python3
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import uvicorn

from src.config import load_config
from src.server import create_app


def main() -> None:
    config = load_config()
    app = create_app(config)
    uvicorn.run(app, host=config.server.host, port=config.server.port, log_level='info')


if __name__ == '__main__':
    main()
