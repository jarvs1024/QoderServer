from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .logger import get_logger


@dataclass
class TaskRecord:
    task_id: str
    batch_id: str | None = None
    status: str = 'pending'          # pending | running | done | error
    prompt: str = ''
    system_prompt: str | None = None
    artifact_id: str | None = None
    result_text: str = ''
    error_message: str = ''
    events: list[dict] = field(default_factory=list)
    created_at: float = 0
    started_at: float = 0
    finished_at: float = 0
    model: str | None = None
    num_turns: int = 0
    duration_ms: int = 0
    total_credits: float = 0

    def to_dict(self, include_events: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            'taskId': self.task_id,
            'batchId': self.batch_id,
            'status': self.status,
            'createdAt': int(self.created_at * 1000),
        }
        if self.started_at:
            d['startedAt'] = int(self.started_at * 1000)
        if self.finished_at:
            d['finishedAt'] = int(self.finished_at * 1000)
            d['durationMs'] = self.duration_ms
        if self.model:
            d['model'] = self.model
        if self.num_turns:
            d['numTurns'] = self.num_turns
        if self.total_credits:
            d['totalCredits'] = self.total_credits
        if self.status == 'done':
            d['result'] = self.result_text
        if self.status == 'error':
            d['error'] = self.error_message
        if include_events and self.events:
            d['events'] = self.events
        return d


class TaskStore:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskRecord] = {}

    def create(self, prompt: str, batch_id: str | None = None,
               system_prompt: str | None = None, artifact_id: str | None = None) -> TaskRecord:
        task = TaskRecord(
            task_id=str(uuid.uuid4()),
            batch_id=batch_id,
            prompt=prompt,
            system_prompt=system_prompt,
            artifact_id=artifact_id,
            created_at=time.time(),
        )
        self._tasks[task.task_id] = task
        return task

    def get(self, task_id: str) -> TaskRecord | None:
        return self._tasks.get(task_id)

    def list_tasks(self, batch_id: str | None = None, status: str | None = None,
                   limit: int = 50, offset: int = 0) -> list[TaskRecord]:
        tasks = list(self._tasks.values())
        if batch_id:
            tasks = [t for t in tasks if t.batch_id == batch_id]
        if status:
            tasks = [t for t in tasks if t.status == status]
        tasks.sort(key=lambda t: t.created_at, reverse=True)
        return tasks[offset:offset + limit]

    def delete(self, task_id: str) -> bool:
        return self._tasks.pop(task_id, None) is not None
