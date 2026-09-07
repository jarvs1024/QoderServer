from __future__ import annotations

import asyncio
from typing import Any, Callable

from qoder_agent_sdk import query, access_token
from qoder_agent_sdk import QoderAgentOptions

from .config import Config
from .events import ServerEvent, SeqCounter, map_sdk_message
from .errors import should_retry_result, classify_sdk_exception, sleep_ms
from .logger import get_logger


class QoderRunner:
    def __init__(self, config: Config) -> None:
        self._config = config
        self._initialized = False

    async def initialize(self) -> None:
        logger = get_logger()
        logger.info('QoderRunner initialized (no warm pool in Python)')
        self._initialized = True

    def _build_options(self, cwd: str, resume: str | None = None,
                       on_auth_expired: Callable | None = None) -> QoderAgentOptions:
        cfg = self._config
        opts = QoderAgentOptions()
        opts.auth = access_token(cfg.qoder.token)
        # model 原样透传: 配置写 auto / lite / 具体模型ID 就传什么; 空串=不传(CLI 侧默认)
        opts.model = cfg.qoder.model or None
        opts.proxy = cfg.qoder.proxy
        opts.persist_session = False  # simplified for now
        opts.include_partial_messages = True
        opts.max_turns = cfg.session.max_turns
        opts.permission_mode = 'dontAsk'
        opts.disallowed_tools = ['Bash', 'Write', 'Edit']
        opts.cwd = cwd
        if resume:
            opts.resume = resume
            opts.session_id = resume
        if on_auth_expired:
            opts.on_auth_expired = on_auth_expired
        return opts

    async def start_session_query(
        self,
        session_id: str,
        cwd: str,
        initial_text: str,
        on_event: Callable[[ServerEvent], None],
        on_auth_expired: Callable | None = None,
        resume: str | None = None,
        turn_id: str = '',
    ) -> tuple[Any, Callable[[str], None], Callable[[], None]]:
        logger = get_logger()
        options = self._build_options(cwd, resume, on_auth_expired)
        seq = SeqCounter()

        async def _consume() -> None:
            try:
                logger.info(f'SDK query starting: session={session_id} turn={turn_id}')
                msg_count = 0
                async for msg in query(prompt=initial_text, options=options):
                    msg_count += 1
                    cls_name = type(msg).__name__
                    events = map_sdk_message(msg, seq, turn_id)
                    if events:
                        for ev in events:
                            if ev.type.startswith('delta.'):
                                logger.debug(f'Event generated: type={ev.type} seq={ev.seq}')
                            else:
                                logger.info(f'Event generated: type={ev.type} seq={ev.seq}')
                            on_event(ev)
                    else:
                        logger.debug(f'msg#{msg_count} class={cls_name} -> no events')
                    if cls_name == 'ResultMessage':
                        logger.info(f'Result received: subtype={getattr(msg, "subtype", "?")} is_error={getattr(msg, "is_error", "?")}')
                        break
                logger.info(f'Query loop ended, total messages: {msg_count}')
            except Exception as e:
                classified = classify_sdk_exception(e)
                logger.error(f'Session query error: {classified}')
                on_event(ServerEvent(
                    seq=seq.next(), type='error',
                    payload={'message': classified['description']},
                ))

        task = asyncio.create_task(_consume())

        def push_message(text: str) -> None:
            logger.warning('push_message called but multi-turn via streamInput not yet implemented in Python runner')

        def close() -> None:
            task.cancel()

        return task, push_message, close

    async def shutdown(self) -> None:
        logger = get_logger()
        logger.info('QoderRunner shutdown')
