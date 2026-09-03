from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from ..session.actor import SessionActor
from ..session.registry import SessionRegistry
from ..logger import get_logger

router = APIRouter()
_registry: SessionRegistry | None = None


def init_events_routes(registry: SessionRegistry) -> None:
    global _registry
    _registry = registry


class SSEResponse(Response):
    """Raw ASGI SSE response.

    Bypasses StreamingResponse entirely: every event is sent as its own
    ASGI ``http.response.body`` message, so no Starlette/uvicorn layer can
    batch or buffer chunks. Chrome extension fetch(ReadableStream) requires
    bytes to arrive per-chunk, not coalesced.
    """

    def __init__(self, actor: SessionActor, since: int) -> None:
        self._actor = actor
        self._since = since
        super().__init__(status_code=200, media_type='text/event-stream')

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        actor = self._actor
        logger = get_logger()
        session_id = actor.session_id

        await send({
            'type': 'http.response.start',
            'status': 200,
            'headers': [
                (b'content-type', b'text/event-stream; charset=utf-8'),
                (b'cache-control', b'no-cache'),
                (b'x-accel-buffering', b'no'),
            ],
        })

        # ~4KB padding comment: forces the first chunked-download flush in
        # browsers/proxies that hold small chunks until buffer fills.
        await send({
            'type': 'http.response.body',
            'body': b':' + b'x' * 4096 + b'\n\n',
            'more_body': True,
        })

        last_seq = self._since
        events_sent = 0

        # Watch for client disconnect on `receive` (like StreamingResponse does).
        # Without this, a dead socket keeps the stream loop alive forever.
        disconnect = asyncio.Event()

        async def watch_disconnect() -> None:
            while True:
                msg = await receive()
                if msg['type'] == 'http.disconnect':
                    disconnect.set()
                    return

        watcher = asyncio.create_task(watch_disconnect())
        stream = asyncio.current_task()

        def _cancel_stream() -> None:
            if stream is not None:
                stream.cancel()

        watcher.add_done_callback(lambda _t: _cancel_stream())

        try:
            while True:
                if disconnect.is_set():
                    raise asyncio.CancelledError
                events = await actor.wait_for_events(last_seq, timeout_s=5.0)
                for event in events:
                    body = f'data: {json.dumps(event.to_dict())}\n\n'.encode('utf-8')
                    await send({'type': 'http.response.body', 'body': body, 'more_body': True})
                    last_seq = event.seq
                    events_sent += 1
                if not events:
                    await send({
                        'type': 'http.response.body',
                        'body': b'event: heartbeat\ndata: {}\n\n',
                        'more_body': True,
                    })
        except asyncio.CancelledError:
            logger.info(f'SSE stream closed: session={session_id} last_seq={last_seq} events_sent={events_sent}')
            try:
                await send({'type': 'http.response.body', 'body': b'', 'more_body': False})
            except Exception:
                pass
            raise
        except Exception as e:
            logger.error(f'SSE stream error: session={session_id} error={e}')
            try:
                await send({'type': 'http.response.body', 'body': b'', 'more_body': False})
            except Exception:
                pass
            raise
        finally:
            watcher.cancel()


@router.get('/v1/sessions/{session_id}/events')
async def stream_events(session_id: str, since: int = 0):
    assert _registry is not None
    logger = get_logger()
    actor = _registry.get_session(session_id)
    if not actor:
        logger.warning(f'SSE stream: session not found: {session_id}')
        return Response(status_code=404, content='session not found', media_type='text/plain')

    logger.info(f'SSE stream opened: session={session_id} since={since}')
    return SSEResponse(actor, since)
