from __future__ import annotations

from src.config import (
    Config,
    LoggingConfig,
    QoderConfig,
    ServerConfig,
    SessionConfig,
    StorageConfig,
    WarmPoolConfig,
)
from src.routes import tasks as tasks_routes
from src.runner import QoderRunner


def _cfg_with(model: str, vpc_endpoint: str | None = None) -> Config:
    return Config(
        server=ServerConfig(port=0, host='127.0.0.1', api_key='k'),
        qoder=QoderConfig(token='t', model=model, vpc_endpoint=vpc_endpoint),
        session=SessionConfig(),
        warm_pool=WarmPoolConfig(),
        logging=LoggingConfig(dir='/tmp/qoder-test-logs'),
        storage=StorageConfig(workspace_root='/tmp/qoder-test-ws'),
    )


class TestModelPassthrough:
    """qoder.model 原样透传给 SDK (2026-09-07).

    之前 auto 被特判成 None (不传模型), 实际模型由 CLI 侧默认决定
    (ci-runner 的 /root/.qoder/settings.json pin 了 lite)。现在配置写什么
    就传什么; 只有空字符串表示"不传", 由 CLI 侧默认兜底。
    """

    @staticmethod
    def _runner_model(model: str):
        runner = QoderRunner(_cfg_with(model))
        return runner._build_options('/tmp').model

    def test_auto_is_passed_through(self):
        assert self._runner_model('auto') == 'auto'

    def test_lite_is_passed_through(self):
        assert self._runner_model('lite') == 'lite'

    def test_full_model_id_is_passed_through(self):
        assert self._runner_model('qoder-sonnet-4-5') == 'qoder-sonnet-4-5'

    def test_empty_means_unset(self):
        assert self._runner_model('') is None

    def test_tasks_builder_passthrough(self):
        cfg = _cfg_with('auto')
        tasks_routes.init_task_routes(cfg, None, None)
        opts = tasks_routes._build_options()
        assert opts.model == 'auto'


class TestVpcEndpointPassthrough:
    def test_runner_vpc_endpoint_default_none(self):
        runner = QoderRunner(_cfg_with('GLM-5.3-Flash'))
        assert runner._build_options('/tmp').vpc_endpoint is None

    def test_runner_vpc_endpoint_passed_through(self):
        runner = QoderRunner(_cfg_with('GLM-5.3-Flash', vpc_endpoint='vpc.example.com'))
        assert runner._build_options('/tmp').vpc_endpoint == 'vpc.example.com'

    def test_tasks_builder_vpc_endpoint_passed_through(self):
        cfg = _cfg_with('GLM-5.3-Flash', vpc_endpoint='vpc.example.com')
        tasks_routes.init_task_routes(cfg, None, None)
        opts = tasks_routes._build_options()
        assert opts.vpc_endpoint == 'vpc.example.com'
