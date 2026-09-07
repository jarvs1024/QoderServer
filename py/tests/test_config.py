from __future__ import annotations

import os
import pytest
from src.config import load_config, Config, _expand_env_vars, _to_camel


class TestExpandEnvVars:
    def test_string_with_env_var(self):
        os.environ['TEST_VAR_123'] = 'hello'
        assert _expand_env_vars('${TEST_VAR_123}') == 'hello'
        del os.environ['TEST_VAR_123']

    def test_string_with_missing_var(self):
        assert _expand_env_vars('${NONEXISTENT_VAR_XYZ}') == ''

    def test_nested_dict(self):
        os.environ['TEST_NESTED'] = 'val'
        result = _expand_env_vars({'key': '${TEST_NESTED}', 'nested': {'inner': '${TEST_NESTED}'}})
        assert result == {'key': 'val', 'nested': {'inner': 'val'}}
        del os.environ['TEST_NESTED']

    def test_list(self):
        os.environ['TEST_LIST'] = 'x'
        result = _expand_env_vars(['${TEST_LIST}', 'literal'])
        assert result == ['x', 'literal']
        del os.environ['TEST_LIST']

    def test_non_string_passthrough(self):
        assert _expand_env_vars(42) == 42
        assert _expand_env_vars(True) is True
        assert _expand_env_vars(None) is None


class TestToCamel:
    def test_simple(self):
        assert _to_camel('api_key') == 'apiKey'

    def test_single_word(self):
        assert _to_camel('port') == 'port'

    def test_multiple_words(self):
        assert _to_camel('cors_origins') == 'corsOrigins'

    def test_three_words(self):
        assert _to_camel('max_concurrent_sessions') == 'maxConcurrentSessions'


class TestLoadConfig:
    def test_loads_from_yaml(self):
        config_path = os.path.join(os.path.dirname(__file__), '..', '..', 'test-run', 'config', 'config.yaml')
        if os.path.exists(config_path):
            import yaml
            os.environ['QODER_PERSONAL_ACCESS_TOKEN'] = 'test-token'
            config = load_config(config_path)
            raw = yaml.safe_load(open(config_path))
            assert isinstance(config, Config)
            # 与 yaml 原文对账而非硬编码模板默认值 (远端配置端口/参数是定制的)
            assert config.server.port == raw['server']['port']
            assert config.session.max_turns == raw['session']['max_turns']

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(Exception):
            load_config(str(tmp_path / 'nonexistent.yaml'))
