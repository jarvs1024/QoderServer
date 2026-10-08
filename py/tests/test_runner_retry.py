from __future__ import annotations

import asyncio

from src.config import (
    Config,
    LoggingConfig,
    QoderConfig,
    ServerConfig,
    SessionConfig,
    StorageConfig,
    WarmPoolConfig,
)
from src.events import ServerEvent
from src.runner import QoderRunner

INIT_TIMEOUT_ERR = 'Control request timeout: initialize'


def _cfg() -> Config:
    return Config(
        server=ServerConfig(port=0, host='127.0.0.1', api_key='k'),
        qoder=QoderConfig(token='t', model='auto'),
        session=SessionConfig(),
        warm_pool=WarmPoolConfig(),
        logging=LoggingConfig(dir='/tmp/qoder-test-logs'),
        storage=StorageConfig(workspace_root='/tmp/qoder-test-ws'),
    )


class SystemMessage:
    """类名命中 runner 的 cls_name 分派; init 子系统消息映射为 session.ready."""

    def __init__(self) -> None:
        self.subtype = 'init'
        self.data = {'session_id': 's1', 'model': 'auto'}


class ResultMessage:
    """类名命中 runner 的 cls_name 分派; 结果消息终止查询."""

    subtype = 'success'
    is_error = False


def _fake_map(msg, seq, turn_id):
    if type(msg).__name__ == 'SystemMessage':
        return [ServerEvent(seq=seq.next(), type='session.ready', payload={})]
    if type(msg).__name__ == 'ResultMessage':
        return [ServerEvent(seq=seq.next(), type='turn.done', payload={})]
    return None


def _install(monkeypatch, behaviors):
    """behaviors: 每次 query() 调用依序消费一个 async generator 函数."""
    calls = {'n': 0}

    async def fake_query(prompt, options):
        idx = calls['n']
        calls['n'] += 1
        behavior = behaviors[min(idx, len(behaviors) - 1)]
        async for item in behavior():
            yield item

    from src.sdk import load_sdk
    monkeypatch.setattr(load_sdk('cn'), 'query', fake_query)
    monkeypatch.setattr('src.runner.map_sdk_message', _fake_map)
    return calls


async def _run(runner: QoderRunner) -> list[ServerEvent]:
    events: list[ServerEvent] = []
    task, _push, _close = await runner.start_session_query(
        's1', '/tmp', 'hi', events.append, turn_id='t1',
    )
    await asyncio.wait_for(task, timeout=5)
    return events


async def test_retry_on_initialize_timeout_then_success(monkeypatch):
    # 第一次 initialize 卡死(未产出事件) → 重开 CLI 重试 → 第二次成功
    async def fail():
        raise Exception(INIT_TIMEOUT_ERR)
        yield  # pragma: no cover - 使其成为 async generator

    async def ok():
        yield ResultMessage()

    calls = _install(monkeypatch, [fail, ok])
    runner = QoderRunner(_cfg())
    events = await _run(runner)

    assert calls['n'] == 2
    assert [e.type for e in events] == ['turn.done']
    assert not any(e.type == 'error' for e in events)


async def test_no_retry_after_events_emitted(monkeypatch):
    # 已产出 session.ready 后才炸 → 不能重试(事件流已发出), 直接报错
    async def ready_then_fail():
        yield SystemMessage()
        raise Exception(INIT_TIMEOUT_ERR)

    calls = _install(monkeypatch, [ready_then_fail])
    runner = QoderRunner(_cfg())
    events = await _run(runner)

    assert calls['n'] == 1
    assert [e.type for e in events] == ['session.ready', 'error']


async def test_gives_up_after_max_attempts(monkeypatch):
    # 两次都 initialize 卡死 → 重试一次后放弃, 只报一次 error
    async def fail():
        raise Exception(INIT_TIMEOUT_ERR)
        yield  # pragma: no cover

    calls = _install(monkeypatch, [fail, fail])
    runner = QoderRunner(_cfg())
    events = await _run(runner)

    assert calls['n'] == 2
    assert [e.type for e in events] == ['error']


async def test_other_error_no_retry(monkeypatch):
    # 非 initialize 超时的错误不重试
    async def boom():
        raise Exception('CLI error: something else')
        yield  # pragma: no cover

    calls = _install(monkeypatch, [boom])
    runner = QoderRunner(_cfg())
    events = await _run(runner)

    assert calls['n'] == 1
    assert [e.type for e in events] == ['error']
    assert 'something else' in events[0].payload['message']
