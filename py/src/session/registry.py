from __future__ import annotations

import asyncio
import os
from pathlib import Path

from .actor import SessionActor
from ..config import Config
from ..logger import get_logger


class SessionRegistry:
    def __init__(self, config: Config) -> None:
        self._config = config
        self._sessions: dict[str, SessionActor] = {}
        self._idle_task: asyncio.Task | None = None
        self._lifetime_task: asyncio.Task | None = None

    async def initialize(self) -> None:
        Path(self._config.storage.workspace_root).mkdir(parents=True, exist_ok=True)
        Path(self._config.qoder.config_dir).mkdir(parents=True, exist_ok=True)
        get_logger().info('Session registry initialized')

    def start_scanners(self) -> None:
        self._idle_task = asyncio.create_task(self._reclaim_idle_loop())
        self._lifetime_task = asyncio.create_task(self._reclaim_expired_loop())

    def create_session(self, session_id: str) -> SessionActor:
        cwd = str(Path(self._config.storage.workspace_root) / session_id)
        os.makedirs(cwd, exist_ok=True)
        actor = SessionActor(session_id, self._config, cwd)
        self._sessions[session_id] = actor
        get_logger().info(f'Session created: {session_id}')
        return actor

    def get_session(self, session_id: str) -> SessionActor | None:
        return self._sessions.get(session_id)

    def has_session(self, session_id: str) -> bool:
        return session_id in self._sessions

    async def delete_session(self, session_id: str) -> bool:
        actor = self._sessions.pop(session_id, None)
        if not actor:
            return False
        await actor.close()
        get_logger().info(f'Session deleted: {session_id}')
        return True

    def list_sessions(self) -> list[dict]:
        return [
            {'sessionId': a.session_id, 'status': a.status,
             'createdAt': int(a.created_at * 1000), 'lastActivity': int(a.last_activity * 1000)}
            for a in self._sessions.values()
        ]

    @property
    def active_count(self) -> int:
        return sum(1 for a in self._sessions.values() if a.status == 'active')

    async def _reclaim_idle_loop(self) -> None:
        while True:
            await asyncio.sleep(60)
            now = time.time()
            for actor in list(self._sessions.values()):
                if actor.status == 'active' and (now - actor.last_activity) * 1000 > self._config.session.idle_ttl:
                    get_logger().info(f'Reclaiming idle session: {actor.session_id}')
                    await actor.close()

    async def _reclaim_expired_loop(self) -> None:
        while True:
            await asyncio.sleep(60)
            now = time.time()
            for sid, actor in list(self._sessions.items()):
                if (now - actor.created_at) * 1000 > self._config.session.max_lifetime:
                    get_logger().info(f'Reclaiming expired session: {sid}')
                    await actor.close()
                    self._sessions.pop(sid, None)

    async def shutdown(self) -> None:
        if self._idle_task:
            self._idle_task.cancel()
        if self._lifetime_task:
            self._lifetime_task.cancel()
        logger = get_logger()
        logger.info(f'Shutting down {len(self._sessions)} sessions')
        await asyncio.gather(*(a.close() for a in self._sessions.values()), return_exceptions=True)
        self._sessions.clear()


import time
