from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from .config import Config
from .logger import get_logger, setup_logging
from .runner import QoderRunner
from .session.registry import SessionRegistry
from .task_store import TaskStore
from .artifact_store import ArtifactStore
from .routes import sessions, events, tasks, batches, artifacts


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    registry: SessionRegistry = app.state.registry
    runner: QoderRunner = app.state.runner
    await registry.shutdown()
    await runner.shutdown()


def create_app(config: Config) -> FastAPI:
    logger = setup_logging(config.logging.level, config.logging.dir)

    app = FastAPI(title='QoderServer', lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.server.cors_origins,
        allow_methods=['*'],
        allow_headers=['*'],
    )

    registry = SessionRegistry(config)
    runner = QoderRunner(config)
    task_store = TaskStore()
    artifact_store = ArtifactStore(f'{config.storage.workspace_root}/.artifacts')

    app.state.registry = registry
    app.state.runner = runner
    app.state.config = config
    app.state.task_store = task_store
    app.state.artifact_store = artifact_store

    @app.on_event('startup')
    async def on_startup():
        await registry.initialize()
        try:
            await runner.initialize()
        except Exception as e:
            logger.warning(f'Runner init failed (non-fatal): {e}')
        registry.start_scanners()

    @app.middleware('http')
    async def auth_middleware(request: Request, call_next):
        if request.url.path in ('/healthz', '/readyz'):
            return await call_next(request)
        if config.server.api_key:
            api_key = request.headers.get('x-api-key', '')
            if api_key != config.server.api_key:
                return Response(status_code=401, content='{"error":"Invalid or missing X-API-Key"}', media_type='application/json')
        return await call_next(request)

    sessions.init_routes(registry, runner, config)
    events.init_events_routes(registry)
    tasks.init_task_routes(config, task_store, artifact_store)
    batches.init_batch_routes(task_store)
    artifacts.init_artifact_routes(artifact_store)

    app.include_router(sessions.router)
    app.include_router(events.router)
    app.include_router(tasks.router)
    app.include_router(batches.router)
    app.include_router(artifacts.router)

    @app.get('/healthz')
    async def healthz():
        return {'status': 'ok'}

    @app.get('/readyz')
    async def readyz():
        if registry.active_count >= config.session.max_concurrent:
            return Response(status_code=503, content='{"status":"at_capacity"}', media_type='application/json')
        return {'status': 'ok'}

    return app
