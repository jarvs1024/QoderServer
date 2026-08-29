from __future__ import annotations

import pytest
from src.events import ServerEvent, SeqCounter, map_sdk_message


class SystemMessage:
    def __init__(self, subtype: str, data: dict | None = None, **kwargs):
        self.subtype = subtype
        self.data = data or {}
        for k, v in kwargs.items():
            setattr(self, k, v)


class StreamEvent:
    def __init__(self, event: dict):
        self.event = event
        self.uuid = 'test-uuid'
        self.session_id = 'test-session'


class ResultMessage:
    def __init__(self, subtype='success', is_error=False, result='', **kwargs):
        self.subtype = subtype
        self.is_error = is_error
        self.result = result
        self.num_turns = kwargs.get('num_turns', 1)
        self.duration_ms = kwargs.get('duration_ms', 1000)
        self.total_credits = kwargs.get('total_credits', 0)
        self.session_id = kwargs.get('session_id', 'test-session')
        self.error_code = kwargs.get('error_code')
        self.errors = kwargs.get('errors')


class AssistantMessage:
    def __init__(self, content=None):
        self.content = content or []


class TextBlock:
    def __init__(self, text):
        self.type = 'text'
        self.text = text


class ToolUseBlock:
    def __init__(self, id, name, input):
        self.type = 'tool_use'
        self.id = id
        self.name = name
        self.input = input


class CommandLifecycleMessage:
    def __init__(self, state):
        self.state = state


class TestSeqCounter:
    def test_increments(self):
        seq = SeqCounter()
        assert seq.next() == 1
        assert seq.next() == 2
        assert seq.next() == 3


class TestServerEvent:
    def test_to_dict(self):
        ev = ServerEvent(seq=1, ts=1000, turn_id='t1', type='test', payload={'key': 'val'})
        d = ev.to_dict()
        assert d['seq'] == 1
        assert d['ts'] == 1000
        assert d['turnId'] == 't1'
        assert d['type'] == 'test'
        assert d['payload'] == {'key': 'val'}


class TestMapSystemMessage:
    def test_init(self):
        msg = SystemMessage('init', data={'session_id': 's1', 'model': 'Lite'}, permissionMode='dontAsk')
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert len(result) == 1
        assert result[0].type == 'session.ready'
        assert result[0].payload['sessionId'] == 's1'
        assert result[0].payload['model'] == 'Lite'

    def test_api_retry(self):
        msg = SystemMessage('api_retry', data={'retry_count': 1, 'reason': 'timeout', 'wait_ms': 500})
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'turn.retry'
        assert result[0].payload['retryCount'] == 1

    def test_model_queue_status(self):
        msg = SystemMessage('model_queue_status', data={'status': 'queued', 'position': 3})
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'turn.model_queued'

    def test_compact_boundary(self):
        msg = SystemMessage('compact_boundary')
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'session.compact'

    def test_permission_denied(self):
        msg = SystemMessage('permission_denied', data={'tool_name': 'Bash', 'decision_reason': 'blocked'})
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'tool.denied'
        assert result[0].payload['toolName'] == 'Bash'

    def test_unknown_subtype_returns_none(self):
        msg = SystemMessage('unknown_thing')
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is None


class TestMapStreamEvent:
    def test_text_delta(self):
        msg = StreamEvent({'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'Hello'}})
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'delta.text'
        assert result[0].payload['text'] == 'Hello'

    def test_thinking_delta(self):
        msg = StreamEvent({'type': 'content_block_delta', 'delta': {'type': 'thinking_delta', 'thinking': 'Hmm'}})
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'delta.thinking'

    def test_non_delta_returns_none(self):
        msg = StreamEvent({'type': 'message_start'})
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is None


class TestMapResultMessage:
    def test_success(self):
        msg = ResultMessage(subtype='success', result='Done', num_turns=2, duration_ms=3000, total_credits=0.5)
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert len(result) == 1
        assert result[0].type == 'turn.done'
        assert result[0].payload['text'] == 'Done'
        assert result[0].payload['numTurns'] == 2
        assert result[0].payload['totalCredits'] == 0.5

    def test_error(self):
        msg = ResultMessage(subtype='error_during_execution', is_error=True, error_code=500, errors=['timeout'])
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'turn.error'
        assert result[0].payload['errorCode'] == 500
        assert result[0].payload['errors'] == ['timeout']


class TestMapAssistantMessage:
    def test_tool_use(self):
        block = ToolUseBlock('id1', 'Read', {'file': 'test.py'})
        msg = AssistantMessage(content=[block])
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'tool.call'
        assert result[0].payload['name'] == 'Read'

    def test_text_only_returns_none(self):
        block = TextBlock('Hello')
        msg = AssistantMessage(content=[block])
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is None

    def test_empty_content_returns_none(self):
        msg = AssistantMessage(content=[])
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is None


class TestMapCommandLifecycle:
    def test_started(self):
        msg = CommandLifecycleMessage('started')
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is not None
        assert result[0].type == 'turn.start'

    def test_other_state_returns_none(self):
        msg = CommandLifecycleMessage('completed')
        seq = SeqCounter()
        result = map_sdk_message(msg, seq, 't1')
        assert result is None


class TestMapUnknownMessage:
    def test_unknown_class(self):
        class UnknownMsg:
            pass
        seq = SeqCounter()
        result = map_sdk_message(UnknownMsg(), seq, 't1')
        assert result is None
