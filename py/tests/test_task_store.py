from __future__ import annotations

import time
import pytest
from src.task_store import TaskStore, TaskRecord


class TestTaskRecord:
    def test_to_dict_pending(self):
        t = TaskRecord(task_id='t1', created_at=1000.0)
        d = t.to_dict()
        assert d['taskId'] == 't1'
        assert d['status'] == 'pending'
        assert 'result' not in d

    def test_to_dict_done(self):
        t = TaskRecord(task_id='t1', status='done', result_text='OK', created_at=1000.0, finished_at=2000.0, duration_ms=500)
        d = t.to_dict()
        assert d['status'] == 'done'
        assert d['result'] == 'OK'
        assert d['durationMs'] == 500

    def test_to_dict_error(self):
        t = TaskRecord(task_id='t1', status='error', error_message='fail', created_at=1000.0)
        d = t.to_dict()
        assert d['status'] == 'error'
        assert d['error'] == 'fail'

    def test_to_dict_with_events(self):
        t = TaskRecord(task_id='t1', created_at=1000.0)
        t.events = [{'type': 'test'}]
        d = t.to_dict(include_events=True)
        assert 'events' in d
        assert len(d['events']) == 1

    def test_to_dict_without_events(self):
        t = TaskRecord(task_id='t1', created_at=1000.0)
        t.events = [{'type': 'test'}]
        d = t.to_dict(include_events=False)
        assert 'events' not in d


class TestTaskStore:
    def test_create(self):
        store = TaskStore()
        task = store.create(prompt='test')
        assert task.task_id
        assert task.status == 'pending'
        assert task.prompt == 'test'

    def test_create_with_batch(self):
        store = TaskStore()
        task = store.create(prompt='test', batch_id='b1')
        assert task.batch_id == 'b1'

    def test_get(self):
        store = TaskStore()
        task = store.create(prompt='test')
        found = store.get(task.task_id)
        assert found is task

    def test_get_missing(self):
        store = TaskStore()
        assert store.get('nonexistent') is None

    def test_list_all(self):
        store = TaskStore()
        store.create(prompt='a')
        store.create(prompt='b')
        store.create(prompt='c')
        tasks = store.list_tasks()
        assert len(tasks) == 3

    def test_list_by_batch(self):
        store = TaskStore()
        store.create(prompt='a', batch_id='b1')
        store.create(prompt='b', batch_id='b1')
        store.create(prompt='c', batch_id='b2')
        tasks = store.list_tasks(batch_id='b1')
        assert len(tasks) == 2

    def test_list_by_status(self):
        store = TaskStore()
        t1 = store.create(prompt='a')
        t2 = store.create(prompt='b')
        t1.status = 'done'
        tasks = store.list_tasks(status='done')
        assert len(tasks) == 1
        assert tasks[0].task_id == t1.task_id

    def test_list_limit_offset(self):
        store = TaskStore()
        for i in range(10):
            store.create(prompt=f'task-{i}')
        tasks = store.list_tasks(limit=3, offset=2)
        assert len(tasks) == 3

    def test_delete(self):
        store = TaskStore()
        task = store.create(prompt='test')
        assert store.delete(task.task_id) is True
        assert store.get(task.task_id) is None

    def test_delete_missing(self):
        store = TaskStore()
        assert store.delete('nonexistent') is False
