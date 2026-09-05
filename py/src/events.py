from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .logger import get_logger

MAX_TOOL_OUTPUT = 8 * 1024


def _resync_broken_strings(s: str) -> str:
    """修复字符串值内丢失 `",` 导致 key 直接拼接在字符串尾部的破坏.

    实际 case (HIMA3361 汇总, 2026-09-05):
        "summary":"...受体关}。\"categories":[...   ← summary 字符串未正常闭合
    修复为:
        "summary":"...受体关}。","categories":[...
    规则: 维护字符串状态遍历, 两种形态 —
    A. 字符串内遇到 `"` 且其后紧跟 <ident>" 的 key 形态 (收尾引号被 LLM 吞掉):
       在此处闭合字符串 + 补逗号 + 用 group(1) 纯 ident 重建完整 key
       (避免把 key 前空白包进 key 名), 并整体消费掉保持扫描器状态一致。
    B. 字符串内遇到 `"` 且其后 (隔空白) 紧跟另一个 `"` (引号都在但缺逗号,
       形如 "value" "key"): 闭引号 + 补逗号, 不消费后续 (key 开引号还在)。
    仅在直接解析失败后作为无损兜底调用 (合法 JSON 不会走到这里)。
    """
    out: list[str] = []
    in_str = False
    esc = False
    i = 0
    n = len(s)
    key_re = re.compile(r'\s*([A-Za-z_$][\w$]*)\s*"')
    quote_re = re.compile(r'\s*"')
    while i < n:
        ch = s[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue
        if esc:
            out.append(ch)
            esc = False
            i += 1
            continue
        if ch == '\\':
            out.append(ch)
            esc = True
            i += 1
            continue
        if ch == '"':
            m = key_re.match(s, i + 1)
            if m:
                # 形态 A: 字符串在此收尾 + 补逗号 + 重建完整 key
                out.append('"')
                out.append(',')
                out.append('"' + m.group(1) + '"')
                in_str = False
                i = m.end()
                continue
            if quote_re.match(s, i + 1):
                # 形态 B: 引号齐全但缺逗号 — 闭引号 + 补逗号, 后续正常走
                out.append('"')
                out.append(',')
                in_str = False
                i += 1
                continue
            out.append(ch)
            in_str = False
            i += 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _sanitize_json_text(text: str) -> tuple[str, bool]:
    """对 LLM 输出做 JSON 截断处理, 去除多余闭合 / 尾随噪声.

    Returns: (sanitized_text, was_fixed)
    - 已是合法 JSON: 原样返回, was_fixed=False
    - 字符串值内丢 `",` 直拼 key (Per HIMA3361 汇总 2026-09-05): 引号重同步, was_fixed=True
    - 有尾随多余 } 或 }\n噪声: 截断到首个 depth=0 闭合点, was_fixed=True
    - 开头 { 但缺外层 } (Per HIMA3361-13544 实际 case): 末尾补 }, was_fixed=True
    - 截断后非合法 JSON: 返回 ('', False) (调用方走原始文本兜底)
    """
    if not text:
        return text, False
    s = text.strip()
    if not s:
        return text, False
    try:
        json.loads(s)
        return text, False
    except Exception:
        pass
    # 无损修复: 字符串值内丢失 `",` 直拼下一个 key (LLM JSON 高发破坏)
    resynced = _resync_broken_strings(s)
    if resynced != s:
        try:
            json.loads(resynced)
            return resynced, True
        except Exception:
            pass
    # 深度截断: 从首个 { 开始, 扫到首个 depth=0 闭合
    start = s.find('{')
    if start < 0:
        return text, False
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                candidate = s[start:i + 1]
                try:
                    json.loads(candidate)
                    return candidate, True
                except Exception:
                    return text, False
    # 兜底: 开头 { 但找不到 } (LLM 漏掉外层闭合, 末尾是 ] 或 ]])
    # 特征: 从 start 开始 strip 末尾, 末尾是 ], 尝试补 } 修复
    # 兼容 cut=0 (单个 ]) / cut=1 (LLM 多输出一个 ]) / cut=2 (LLM 多输出两个 ])
    candidate_tail = s[start:].rstrip()
    if candidate_tail and candidate_tail.endswith(']'):
        for cut in range(0, 4):
            fixed = candidate_tail[:len(candidate_tail) - cut] + '}'
            try:
                json.loads(fixed)
                return fixed, True
            except Exception:
                continue
    return text, False


@dataclass
class ServerEvent:
    seq: int = 0
    ts: int = field(default_factory=lambda: int(time.time() * 1000))
    turn_id: str = ''
    type: str = ''
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            'seq': self.seq,
            'ts': self.ts,
            'turnId': self.turn_id,
            'type': self.type,
            'payload': self.payload,
        }


class SeqCounter:
    def __init__(self) -> None:
        self._n = 0

    def next(self) -> int:
        self._n += 1
        return self._n


def _ev(seq_fn: Callable[[], int], turn_id: str, etype: str, payload: dict) -> ServerEvent:
    return ServerEvent(seq=seq_fn(), turn_id=turn_id, type=etype, payload=payload)


def map_sdk_message(msg: Any, seq: SeqCounter, turn_id: str) -> list[ServerEvent] | None:
    logger = get_logger()
    cls_name = type(msg).__name__

    if cls_name == 'SystemMessage':
        return _map_system(msg, seq, turn_id, logger)
    elif cls_name == 'AssistantMessage':
        return _map_assistant(msg, seq, turn_id)
    elif cls_name == 'StreamEvent':
        return _map_stream(msg, seq, turn_id)
    elif cls_name == 'ResultMessage':
        return [_map_result(msg, seq, turn_id, logger)]
    elif cls_name == 'CommandLifecycleMessage':
        return _map_command_lifecycle(msg, seq, turn_id, logger)
    else:
        logger.debug(f'unmapped SDK message class={cls_name}')
        return None


def _map_system(msg: Any, seq: SeqCounter, turn_id: str, logger: Any) -> list[ServerEvent] | None:
    subtype = msg.subtype

    if subtype == 'init':
        data = msg.data or {}
        return [_ev(seq.next, turn_id, 'session.ready', {
            'sessionId': data.get('session_id'), 'model': data.get('model'),
            'permissionMode': getattr(msg, 'permissionMode', data.get('permissionMode')),
        })]

    if subtype == 'api_retry':
        data = msg.data or {}
        return [_ev(seq.next, turn_id, 'turn.retry', {
            'retryCount': data.get('retry_count'), 'reason': data.get('reason'), 'waitMs': data.get('wait_ms'),
        })]

    if subtype == 'model_queue_status':
        data = msg.data or {}
        return [_ev(seq.next, turn_id, 'turn.model_queued', {
            'status': data.get('status'), 'position': data.get('position'),
        })]

    if subtype == 'compact_boundary':
        return [_ev(seq.next, turn_id, 'session.compact', {})]

    if subtype == 'permission_denied':
        data = msg.data or {}
        return [_ev(seq.next, turn_id, 'tool.denied', {
            'toolName': data.get('tool_name'), 'reason': data.get('decision_reason'),
            'reasonType': data.get('decision_reason_type'),
        })]

    logger.debug(f'SDK system subtype={subtype}')
    return None


def _map_assistant(msg: Any, seq: SeqCounter, turn_id: str) -> list[ServerEvent] | None:
    events: list[ServerEvent] = []
    content = getattr(msg, 'content', None) or []

    for block in content:
        btype = getattr(block, 'type', None)
        if btype == 'tool_use':
            events.append(_ev(seq.next, turn_id, 'tool.call', {
                'id': getattr(block, 'id', ''), 'name': getattr(block, 'name', ''),
                'input': getattr(block, 'input', {}),
            }))
        # skip text blocks when include_partial_messages is on

    return events if events else None


def _map_stream(msg: Any, seq: SeqCounter, turn_id: str) -> list[ServerEvent] | None:
    event = getattr(msg, 'event', None)
    if not event or not isinstance(event, dict):
        return None
    if event.get('type') != 'content_block_delta':
        return None

    delta = event.get('delta')
    if not delta:
        return None
    dtype = delta.get('type')

    if dtype == 'text_delta':
        return [_ev(seq.next, turn_id, 'delta.text', {'text': delta.get('text', '')})]
    if dtype == 'thinking_delta':
        return [_ev(seq.next, turn_id, 'delta.thinking', {'thinking': delta.get('thinking', '')})]
    return None


def _map_result(msg: Any, seq: SeqCounter, turn_id: str, logger: Any = None) -> ServerEvent:
    is_error = getattr(msg, 'is_error', False)
    subtype = getattr(msg, 'subtype', 'unknown')

    if is_error:
        return _ev(seq.next, turn_id, 'turn.error', {
            'subtype': subtype,
            'errorCode': getattr(msg, 'error_code', None),
            'message': '; '.join(getattr(msg, 'errors', None) or []) or subtype,
            'errors': getattr(msg, 'errors', None),
        })

    raw = getattr(msg, 'result', '') or ''
    sanitized, was_fixed = _sanitize_json_text(raw)
    payload = {
        'text': sanitized,
        'numTurns': getattr(msg, 'num_turns', None),
        'durationMs': getattr(msg, 'duration_ms', None),
        'totalCredits': getattr(msg, 'total_credits', None),
        'sessionId': getattr(msg, 'session_id', None),
    }
    if was_fixed:
        # LLM 输出有尾随多余 } 或噪声, 后端已截断修复 (截断前预留 200 字符供前端 debug)
        payload['_jsonSanitized'] = True
        payload['_rawBefore'] = raw[:600]
        logger.warning(f'JSON sanitized for turn done (was fixed), original_len={len(raw)}, sanitized_len={len(sanitized)}')
    return _ev(seq.next, turn_id, 'turn.done', payload)


def _map_command_lifecycle(msg: Any, seq: SeqCounter, turn_id: str, logger: Any) -> list[ServerEvent] | None:
    state = getattr(msg, 'state', None)
    if state == 'started':
        return [_ev(seq.next, turn_id, 'turn.start', {'turnId': turn_id})]
    logger.debug(f'command_lifecycle state={state}')
    return None
