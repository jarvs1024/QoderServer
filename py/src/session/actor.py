from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from ..events import ServerEvent
from ..config import Config
from ..logger import get_logger


class SessionActor:
    def __init__(self, session_id: str, config: Config, cwd: str) -> None:
        self.session_id = session_id
        self.status: str = 'cold'
        self._events: list[ServerEvent] = []
        self._seq: int = 0
        self._waiters: list[tuple[int, asyncio.Event, list[ServerEvent]]] = []
        self._last_activity: float = time.time()
        self._created_at: float = time.time()
        self._config = config
        self._cwd = cwd
        self._turn_timeouts: dict[str, asyncio.TimerHandle] = {}
        self._query_task: Any = None
        self._push_fn: Callable[[str], None] | None = None
        self._close_fn: Callable[[], None] | None = None
        self._on_auth_expired_cb: Callable | None = None

    @property
    def last_activity(self) -> float:
        return self._last_activity

    @property
    def created_at(self) -> float:
        return self._created_at

    def push_event(self, event: ServerEvent) -> None:
        self._seq += 1
        event.seq = self._seq
        self._events.append(event)
        if len(self._events) > self._config.session.event_buffer_size:
            self._events = self._events[-self._config.session.event_buffer_size:]
        self._last_activity = time.time()

        for waiter_since, evt, result_list in self._waiters[:]:
            if event.seq > waiter_since:
                result_list.append(event)
                evt.set()

    def get_events_since(self, since: int) -> list[ServerEvent]:
        return [e for e in self._events if e.seq > since]

    async def wait_for_events(self, since: int, timeout_s: float = 30.0) -> list[ServerEvent]:
        buffered = self.get_events_since(since)
        if buffered:
            return buffered

        evt = asyncio.Event()
        result: list[ServerEvent] = []
        self._waiters.append((since, evt, result))
        try:
            await asyncio.wait_for(evt.wait(), timeout=timeout_s)
        except asyncio.TimeoutError:
            pass
        self._waiters = [w for w in self._waiters if w[1] is not evt]
        return result

    def set_query(self, task: Any, push_fn: Callable[[str], None], close_fn: Callable[[], None]) -> None:
        self._query_task = task
        self._push_fn = push_fn
        self._close_fn = close_fn
        self.status = 'active'

    def push_user_message(self, text: str, priority: str = 'next') -> None:
        self._last_activity = time.time()
        if self._push_fn:
            self._push_fn(text)
        else:
            raise RuntimeError('No active query stream')

    def start_turn_timeout(self, turn_id: str) -> None:
        loop = asyncio.get_event_loop()
        handle = loop.call_later(
            self._config.session.turn_timeout / 1000.0,
            lambda: self._on_turn_timeout(turn_id),
        )
        self._turn_timeouts[turn_id] = handle

    def _on_turn_timeout(self, turn_id: str) -> None:
        logger = get_logger()
        logger.warning(f'Turn timeout: session={self.session_id} turn={turn_id}')
        self.push_event(ServerEvent(
            turn_id=turn_id, type='turn.error',
            payload={'subtype': 'timeout', 'message': 'Turn exceeded time limit'},
        ))

    def clear_turn_timeout(self, turn_id: str) -> None:
        handle = self._turn_timeouts.pop(turn_id, None)
        if handle:
            handle.cancel()

    def set_on_auth_expired(self, cb: Callable) -> None:
        self._on_auth_expired_cb = cb

    def get_on_auth_expired(self) -> Callable:
        def handler() -> None:
            logger = get_logger()
            logger.warning(f'Auth expired for session {self.session_id}')
            self.push_event(ServerEvent(type='auth.expired', payload={'message': 'Authentication expired'}))
            if self._on_auth_expired_cb:
                self._on_auth_expired_cb()
        return handler

    async def interrupt(self) -> None:
        pass  # TODO: implement via QoderSDKClient

    async def close(self) -> None:
        logger = get_logger()
        logger.info(f'Session closing: {self.session_id} status={self.status}')
        self.status = 'closing'
        for handle in self._turn_timeouts.values():
            handle.cancel()
        self._turn_timeouts.clear()
        if self._close_fn:
            self._close_fn()
        for _, evt, _ in self._waiters:
            evt.set()
        self._waiters.clear()
        self.status = 'cold'
