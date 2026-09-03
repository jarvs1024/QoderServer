from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter
from starlette.responses import StreamingResponse

from ..session.registry import SessionRegistry
from ..logger import get_logger

router = APIRouter()
_registry: SessionRegistry | None = None


async def _empty_gen():
    yield b''


def init_events_routes(registry: SessionRegistry) -> None:
    global _registry
    _registry = registry


@router.get('/v1/sessions/{session_id}/events')
async def stream_events(session_id: str, since: int = 0):
    assert _registry is not None
    logger = get_logger()
    actor = _registry.get_session(session_id)
    if not actor:
        logger.warning(f'SSE stream: session not found: {session_id}')
        return StreamingResponse(_empty_gen(), status_code=404, media_type='text/plain')

    logger.info(f'SSE stream opened: session={session_id} since={since}')

    async def event_generator():
        last_seq = since
        events_sent = 0
        try:
            while True:
                events = await actor.wait_for_events(last_seq, timeout_s=15.0)
                for event in events:
                    data = f'data: {json.dumps(event.to_dict())}\n\n'
                    yield data.encode('utf-8')
                    last_seq = event.seq
                    events_sent += 1
                if not events:
                    yield b'event: heartbeat\ndata: {}\n\n'
        except asyncio.CancelledError:
            logger.info(f'SSE stream closed: session={session_id} last_seq={last_seq} events_sent={events_sent}')
            raise
        except Exception as e:
            logger.error(f'SSE stream error: session={session_id} error={e}')
            raise

    return StreamingResponse(
        event_generator(),
        media_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
        },
    )
