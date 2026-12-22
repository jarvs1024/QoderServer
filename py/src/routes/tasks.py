from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, Request, Response
from starlette.responses import StreamingResponse

from ..config import Config
from ..sdk import load_sdk
from ..events import SeqCounter, map_sdk_message
from ..task_store import TaskStore
from ..artifact_store import ArtifactStore
from ..logger import get_logger

router = APIRouter()
_config: Config | None = None
_task_store: TaskStore | None = None
_artifact_store: ArtifactStore | None = None


def init_task_routes(config: Config, task_store: TaskStore, artifact_store: ArtifactStore) -> None:
    global _config, _task_store, _artifact_store
    _config = config
    _task_store = task_store
    _artifact_store = artifact_store


def _build_options(system_prompt: str | None = None) -> Any:
    assert _config is not None
    sdk = load_sdk(_config.qoder.edition)
    opts = sdk.QoderAgentOptions()
    opts.auth = sdk.access_token(_config.qoder.token)
    # model 原样透传: 配置写 auto / lite / 具体模型ID 就传什么; 空串=不传(CLI 侧默认)
    opts.model = _config.qoder.model or None
    opts.vpc_endpoint = _config.qoder.vpc_endpoint
    opts.permission_mode = 'dontAsk'
    opts.disallowed_tools = ['Bash', 'Write', 'Edit']
    opts.include_partial_messages = True
    opts.max_turns = _config.session.max_turns
    opts.persist_session = False
    opts.cwd = _config.storage.workspace_root
    if system_prompt:
        opts.system_prompt = system_prompt
    return opts


async def _run_task(task: 'TaskRecord') -> None:
    assert _config is not None
    assert _artifact_store is not None
    logger = get_logger()
    import time

    task.status = 'running'
    task.started_at = time.time()
    logger.info(f'Task started: {task.task_id} batch={task.batch_id or "-"}')

    prompt = task.prompt
    if task.artifact_id:
        content = _artifact_store.read_content(task.artifact_id)
        if content:
            prompt = f'{prompt}\n\n---\n{content}' if prompt else content

    seq = SeqCounter()
    opts = _build_options(task.system_prompt)
    sdk = load_sdk(_config.qoder.edition)

    try:
        async for msg in sdk.query(prompt=prompt, options=opts):
            events = map_sdk_message(msg, seq, task.task_id)
            if events:
                for ev in events:
                    task.events.append(ev.to_dict())

            cls_name = type(msg).__name__
            if cls_name == 'ResultMessage':
                task.result_text = getattr(msg, 'result', '') or ''
                task.num_turns = getattr(msg, 'num_turns', 0) or 0
                task.duration_ms = getattr(msg, 'duration_ms', 0) or 0
                task.total_credits = getattr(msg, 'total_credits', 0) or 0
                if getattr(msg, 'is_error', False):
                    task.status = 'error'
                    task.error_message = '; '.join(getattr(msg, 'errors', None) or []) or getattr(msg, 'subtype', 'unknown')
                else:
                    task.status = 'done'
                break
            if cls_name == 'SystemMessage' and getattr(msg, 'subtype', '') == 'init':
                data = getattr(msg, 'data', {}) or {}
                task.model = data.get('model')

        if task.status == 'running':
            task.status = 'done'
        task.finished_at = time.time()
        if task.duration_ms == 0:
            task.duration_ms = int((task.finished_at - task.started_at) * 1000)
        logger.info(f'Task completed: {task.task_id} status={task.status} duration={task.duration_ms}ms')

    except Exception as e:
        logger.error(f'Task {task.task_id} error: {e}')
        task.status = 'error'
        task.error_message = str(e)
        task.finished_at = time.time()


@router.post('/v1/tasks')
async def create_task(request: Request):
    assert _task_store is not None
    body = await request.json()
    prompt = body.get('prompt', '')
    if not prompt and not body.get('artifactId'):
        return Response(status_code=400, content='{"error":"prompt or artifactId is required"}',
                        media_type='application/json')

    task = _task_store.create(
        prompt=prompt,
        system_prompt=body.get('systemPrompt'),
        artifact_id=body.get('artifactId'),
    )
    logger = get_logger()
    logger.info(f'Task created: {task.task_id} sync={body.get("sync", False)}')

    if body.get('sync'):
        await _run_task(task)
        return Response(content=json.dumps(task.to_dict()), media_type='application/json')

    asyncio.create_task(_run_task(task))
    return Response(status_code=202, content=json.dumps({
        'taskId': task.task_id, 'status': task.status,
    }), media_type='application/json')


@router.post('/v1/tasks/stream')
async def create_task_stream(request: Request):
    assert _config is not None
    assert _artifact_store is not None
    logger = get_logger()
    body = await request.json()
    prompt = body.get('prompt', '')
    if not prompt and not body.get('artifactId'):
        return Response(status_code=400, content='{"error":"prompt or artifactId is required"}',
                        media_type='application/json')

    if body.get('artifactId'):
        content = _artifact_store.read_content(body['artifactId'])
        if content:
            prompt = f'{prompt}\n\n---\n{content}' if prompt else content

    turn_id = str(uuid.uuid4())
    opts = _build_options(body.get('systemPrompt'))
    logger.info(f'Task stream started: turn={turn_id}')

    async def task_stream():
        seq = SeqCounter()
        sdk = load_sdk(_config.qoder.edition)
        try:
            async for msg in sdk.query(prompt=prompt, options=opts):
                events = map_sdk_message(msg, seq, turn_id)
                if events:
                    for ev in events:
                        yield f'data: {json.dumps(ev.to_dict())}\n\n'
                if type(msg).__name__ == 'ResultMessage':
                    break
        except Exception as e:
            logger.error(f'Task stream error: {e}')
            err = {'seq': seq.next(), 'ts': 0, 'turnId': turn_id, 'type': 'error', 'payload': {'message': str(e)}}
            yield f'data: {json.dumps(err)}\n\n'

    return StreamingResponse(task_stream(), media_type='text/event-stream', headers={
        'Cache-Control': 'no-cache', 'Connection': 'keep-alive', 'X-Accel-Buffering': 'no',
    })


@router.get('/v1/tasks/{task_id}')
async def get_task(task_id: str):
    assert _task_store is not None
    task = _task_store.get(task_id)
    if not task:
        return Response(status_code=404, content='{"error":"Task not found"}', media_type='application/json')
    return Response(content=json.dumps(task.to_dict()), media_type='application/json')


@router.get('/v1/tasks')
async def list_tasks(batchId: str | None = None, status: str | None = None,
                     limit: int = 50, offset: int = 0):
    assert _task_store is not None
    tasks = _task_store.list_tasks(batch_id=batchId, status=status, limit=limit, offset=offset)
    return Response(content=json.dumps({
        'tasks': [t.to_dict() for t in tasks],
        'total': len(tasks),
    }), media_type='application/json')


@router.delete('/v1/tasks/{task_id}')
async def delete_task(task_id: str):
    assert _task_store is not None
    deleted = _task_store.delete(task_id)
    if not deleted:
        return Response(status_code=404, content='{"error":"Task not found"}', media_type='application/json')
    return Response(status_code=204)
