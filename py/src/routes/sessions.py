from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response

from ..config import Config
from ..session.registry import SessionRegistry
from ..runner import QoderRunner
from ..logger import get_logger

router = APIRouter()

_registry: SessionRegistry | None = None
_runner: QoderRunner | None = None
_config: Config | None = None


def init_routes(registry: SessionRegistry, runner: QoderRunner, config: Config) -> None:
    global _registry, _runner, _config
    _registry = registry
    _runner = runner
    _config = config


@router.post('/v1/sessions')
async def create_session(request: Request):
    assert _registry is not None
    body = await request.json() if request.headers.get('content-type', '').startswith('application/json') else {}
    session_id = body.get('sessionId') or str(uuid.uuid4())
    if _registry.has_session(session_id):
        return Response(status_code=409, content='{"error":"Session already exists"}', media_type='application/json')
    actor = _registry.create_session(session_id)
    return Response(status_code=201, content=f'{{"sessionId":"{session_id}","status":"{actor.status}"}}', media_type='application/json')


@router.get('/v1/sessions/{session_id}')
async def get_session(session_id: str):
    assert _registry is not None
    actor = _registry.get_session(session_id)
    if not actor:
        return Response(status_code=404, content='{"error":"Session not found"}', media_type='application/json')
    import json
    return Response(content=json.dumps({
        'sessionId': actor.session_id, 'status': actor.status,
        'createdAt': int(actor.created_at * 1000), 'lastActivity': int(actor.last_activity * 1000),
    }), media_type='application/json')


@router.delete('/v1/sessions/{session_id}')
async def delete_session(session_id: str):
    assert _registry is not None
    deleted = await _registry.delete_session(session_id)
    if not deleted:
        return Response(status_code=404, content='{"error":"Session not found"}', media_type='application/json')
    return Response(status_code=204)


@router.post('/v1/sessions/{session_id}/messages')
async def send_message(session_id: str, request: Request):
    assert _registry is not None
    assert _runner is not None
    logger = get_logger()
    body = await request.json()
    text = body.get('text')
    if not text:
        return Response(status_code=400, content='{"error":"text is required"}', media_type='application/json')

    actor = _registry.get_session(session_id)
    if not actor:
        return Response(status_code=404, content='{"error":"Session not found"}', media_type='application/json')
    if actor.status == 'closing':
        return Response(status_code=409, content='{"error":"Session is closing"}', media_type='application/json')

    turn_id = str(uuid.uuid4())
    try:
        if actor.status == 'cold':
            task, push_fn, close_fn = await _runner.start_session_query(
                actor.session_id, actor._cwd, text,
                lambda ev: actor.push_event(ev),
                actor.get_on_auth_expired(),
            )
            actor.set_query(task, push_fn, close_fn)
        else:
            actor.push_user_message(text, body.get('priority', 'next'))

        actor.start_turn_timeout(turn_id)
        logger.info(f'Message submitted: session={session_id} turn={turn_id}')
        import json
        return Response(status_code=202, content=json.dumps({'turnId': turn_id}), media_type='application/json')
    except Exception as e:
        logger.error(f'Failed to submit message: {e}')
        return Response(status_code=500, content='{"error":"Failed to process message"}', media_type='application/json')


@router.post('/v1/sessions/{session_id}/turns/{turn_id}/interrupt')
async def interrupt_turn(session_id: str, turn_id: str):
    assert _registry is not None
    actor = _registry.get_session(session_id)
    if not actor:
        return Response(status_code=404, content='{"error":"Session not found"}', media_type='application/json')
    await actor.interrupt()
    actor.clear_turn_timeout(turn_id)
    return '{"ok":true}'


@router.get('/debug/sessions/{session_id}/events')
async def debug_events(session_id: str):
    assert _registry is not None
    actor = _registry.get_session(session_id)
    if not actor:
        return Response(status_code=404, content='{"error":"Session not found"}', media_type='application/json')
    import json
    events = actor.get_events_since(0)
    return Response(content=json.dumps({
        'count': len(events),
        'status': actor.status,
        'events': [e.to_dict() for e in events],
    }, ensure_ascii=False), media_type='application/json')


@router.get('/v1/models')
async def list_models():
    assert _config is not None
    import json
    return json.dumps({'models': [_config.qoder.model]})
