from __future__ import annotations

import asyncio
import json
import time
import uuid

from fastapi import APIRouter, Request, Response

from ..task_store import TaskStore
from ..routes.tasks import _run_task
from ..logger import get_logger

router = APIRouter()
_task_store: TaskStore | None = None

_batches: dict[str, dict] = {}


def init_batch_routes(task_store: TaskStore) -> None:
    global _task_store
    _task_store = task_store


@router.post('/v1/batches')
async def create_batch(request: Request):
    assert _task_store is not None
    body = await request.json()
    items = body.get('items', [])
    if not items:
        return Response(status_code=400, content='{"error":"items is required and must be non-empty"}',
                        media_type='application/json')

    batch_id = str(uuid.uuid4())
    system_prompt = body.get('systemPrompt')
    task_ids = []

    for item in items:
        prompt = item.get('prompt', '')
        artifact_id = item.get('artifactId')
        if not prompt and not artifact_id:
            continue
        task = _task_store.create(
            prompt=prompt,
            batch_id=batch_id,
            system_prompt=system_prompt or item.get('systemPrompt'),
            artifact_id=artifact_id,
        )
        task_ids.append(task.task_id)
        asyncio.create_task(_run_task(task))

    _batches[batch_id] = {
        'batchId': batch_id,
        'taskIds': task_ids,
        'total': len(task_ids),
        'createdAt': time.time(),
    }

    get_logger().info(f'Batch created: {batch_id} with {len(task_ids)} tasks')
    return Response(status_code=202, content=json.dumps({
        'batchId': batch_id,
        'taskIds': task_ids,
        'total': len(task_ids),
    }), media_type='application/json')


@router.get('/v1/batches/{batch_id}')
async def get_batch(batch_id: str):
    assert _task_store is not None
    batch = _batches.get(batch_id)
    if not batch:
        return Response(status_code=404, content='{"error":"Batch not found"}', media_type='application/json')

    task_ids = batch['taskIds']
    tasks = [_task_store.get(tid) for tid in task_ids]
    tasks = [t for t in tasks if t is not None]

    done = sum(1 for t in tasks if t.status == 'done')
    error = sum(1 for t in tasks if t.status == 'error')
    running = sum(1 for t in tasks if t.status == 'running')
    pending = sum(1 for t in tasks if t.status == 'pending')

    return Response(content=json.dumps({
        'batchId': batch_id,
        'total': batch['total'],
        'done': done,
        'error': error,
        'running': running,
        'pending': pending,
        'progress': round((done + error) / max(batch['total'], 1) * 100, 1),
        'createdAt': int(batch['createdAt'] * 1000),
        'tasks': [t.to_dict() for t in tasks],
    }, ensure_ascii=False), media_type='application/json')


@router.delete('/v1/batches/{batch_id}')
async def delete_batch(batch_id: str):
    assert _task_store is not None
    batch = _batches.pop(batch_id, None)
    if not batch:
        return Response(status_code=404, content='{"error":"Batch not found"}', media_type='application/json')
    for tid in batch['taskIds']:
        _task_store.delete(tid)
    get_logger().info(f'Batch deleted: {batch_id} ({len(batch["taskIds"])} tasks)')
    return Response(status_code=204)
