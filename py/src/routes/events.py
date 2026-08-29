from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter
from starlette.responses import StreamingResponse

from ..session.registry import SessionRegistry

router = APIRouter()
_registry: SessionRegistry | None = None


def init_events_routes(registry: SessionRegistry) -> None:
    global _registry
    _registry = registry


@router.get('/v1/sessions/{session_id}/events')
async def stream_events(session_id: str, since: int = 0):
    assert _registry is not None
    actor = _registry.get_session(session_id)
    if not actor:
        return StreamingResponse(_empty(), status_code=404, media_type='text/plain')

    async def _empty():
        yield b''

    async def event_generator():
        last_seq = since
        while True:
            events = await actor.wait_for_events(last_seq, timeout_s=15.0)
            for event in events:
                data = f'data: {json.dumps(event.to_dict())}\n\n'
                yield data.encode('utf-8')
                last_seq = event.seq
            if not events:
                yield b': heartbeat\n\n'

    return StreamingResponse(
        event_generator(),
        media_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
        },
    )
