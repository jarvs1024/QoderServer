from __future__ import annotations

import json

import pytest
from src.events import ServerEvent, SeqCounter, map_sdk_message, _sanitize_json_text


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


class TestSanitizeJsonText:
    def test_valid_json_passthrough(self):
        text = '{"summary":"正常","categories":[],"suggestions":["x"]}'
        fixed, was = _sanitize_json_text(text)
        assert was is False
        assert fixed == text

    def test_resync_missing_comma_before_key(self):
        # HIMA3361 汇总实际 case (2026-09-05): summary 值内丢 `",` 直拼下一个 key
        bad = (
            '{"summary":"9个失败用例按根因分为三类：(1) 前置残留异常FW (2例)；'
            '(2) 烧录进程挂起 (2例)；(3) 安全启动校验 (5例)。签名未使函数受体关}。"categories":['
            '{"name":"前置残留异常FW","count":2,"caseIds":["HIMA3361-14102","HIMA3361-14103"]},'
            '{"name":"烧录进程挂起","count":2,"caseIds":["HIMA3361-14107","HIMA3361-14109"]}'
            '],"suggestions":["d","e","f"]}'
        )
        fixed, was = _sanitize_json_text(bad)
        assert was is True
        obj = json.loads(fixed)
        assert len(obj['categories']) == 2
        assert obj['categories'][0]['caseIds'] == ['HIMA3361-14102', 'HIMA3361-14103']
        assert obj['suggestions'] == ['d', 'e', 'f']

    def test_resync_keeps_escaped_quotes(self):
        bad = ('{"summary":"a}。"categories":[{"name":"x \\"CLI System is run\\" y",'
               '"count":1,"caseIds":["c1"]}],"suggestions":[]}')
        fixed, was = _sanitize_json_text(bad)
        assert was is True
        obj = json.loads(fixed)
        assert obj['categories'][0]['name'] == 'x "CLI System is run" y'

    def test_resync_key_with_leading_whitespace(self):
        # key 前有空白/换行时, 重建的 key 名不得包含空白 (否则 parsed['categories'] 取不到)
        for sep in (' ', '\n', '  '):
            bad = ('{"summary":"a}。"' + sep + '"categories":[{"name":"n",'
                   '"count":1,"caseIds":["c"]}],"suggestions":[]}')
            fixed, was = _sanitize_json_text(bad)
            assert was is True, (sep, fixed)
            obj = json.loads(fixed)
            assert obj['categories'][0]['name'] == 'n', (sep, obj)

    def test_double_close_truncated(self):
        fixed, was = _sanitize_json_text('{"a":{"b":1}}}')
        assert was is True
        assert json.loads(fixed) == {'a': {'b': 1}}

    def test_missing_outer_close_tail_fix(self):
        fixed, was = _sanitize_json_text('{"summary":"x","list":[1,2]')
        assert was is True
        assert json.loads(fixed)['list'] == [1, 2]

    def test_unrepairable_returns_original(self):
        text = '{"summary":"see "a":1 docs","n":1}'
        fixed, was = _sanitize_json_text(text)
        if was:
            json.loads(fixed)  # 修复过至少必须是合法 JSON
        else:
            assert fixed == text
