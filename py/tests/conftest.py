from __future__ import annotations

import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

os.environ['QODER_PERSONAL_ACCESS_TOKEN'] = 'test-token-for-unit-tests'

from src.config import load_config, Config


@pytest.fixture
def config() -> Config:
    return load_config(os.path.join(os.path.dirname(__file__), '..', '..', 'test-run', 'config', 'config.yaml'))


@pytest.fixture
def test_config() -> Config:
    from src.config import Config, ServerConfig, QoderConfig, SessionConfig, WarmPoolConfig, LoggingConfig, StorageConfig
    return Config(
        server=ServerConfig(port=0, host='127.0.0.1', api_key='test-key'),
        qoder=QoderConfig(token='test-token'),
        session=SessionConfig(),
        warm_pool=WarmPoolConfig(),
        logging=LoggingConfig(dir='/tmp/qoder-test-logs'),
        storage=StorageConfig(workspace_root='/tmp/qoder-test-workspaces'),
    )
