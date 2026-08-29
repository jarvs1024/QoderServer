from __future__ import annotations

import os
import json
import pytest
from httpx import AsyncClient, ASGITransport

os.environ['QODER_PERSONAL_ACCESS_TOKEN'] = 'test-token'

from src.config import Config, ServerConfig, QoderConfig, SessionConfig, WarmPoolConfig, LoggingConfig, StorageConfig
from src.server import create_app
from src.task_store import TaskStore
from src.artifact_store import ArtifactStore


@pytest.fixture
def config(tmp_path):
    return Config(
        server=ServerConfig(port=0, host='127.0.0.1', api_key='test-key'),
        qoder=QoderConfig(token='test-token'),
        session=SessionConfig(),
        warm_pool=WarmPoolConfig(),
        logging=LoggingConfig(dir=str(tmp_path / 'logs')),
        storage=StorageConfig(workspace_root=str(tmp_path / 'workspaces')),
    )


@pytest.fixture
def app(config):
    return create_app(config)


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url='http://test') as c:
        yield c


H = {'X-API-Key': 'test-key'}


class TestHealthEndpoints:
    async def test_healthz(self, client):
        r = await client.get('/healthz')
        assert r.status_code == 200
        assert r.json()['status'] == 'ok'

    async def test_readyz(self, client):
        r = await client.get('/readyz')
        assert r.status_code == 200
        assert r.json()['status'] == 'ok'


class TestAuth:
    async def test_missing_api_key(self, client):
        r = await client.post('/v1/sessions', json={})
        assert r.status_code == 401

    async def test_wrong_api_key(self, client):
        r = await client.post('/v1/sessions', json={}, headers={'X-API-Key': 'wrong'})
        assert r.status_code == 401

    async def test_healthz_no_auth(self, client):
        r = await client.get('/healthz')
        assert r.status_code == 200



class TestSessionCRUD:
    async def test_create_session(self, client):
        r = await client.post('/v1/sessions', json={}, headers=H)
        assert r.status_code == 201
        data = r.json()
        assert 'sessionId' in data
        assert data['status'] == 'cold'

    async def test_get_session(self, client):
        r = await client.post('/v1/sessions', json={}, headers=H)
        sid = r.json()['sessionId']
        r = await client.get(f'/v1/sessions/{sid}', headers=H)
        assert r.status_code == 200
        assert r.json()['sessionId'] == sid

    async def test_get_missing(self, client):
        r = await client.get('/v1/sessions/nonexistent', headers=H)
        assert r.status_code == 404

    async def test_delete_session(self, client):
        r = await client.post('/v1/sessions', json={}, headers=H)
        sid = r.json()['sessionId']
        r = await client.delete(f'/v1/sessions/{sid}', headers=H)
        assert r.status_code == 204
        r = await client.get(f'/v1/sessions/{sid}', headers=H)
        assert r.status_code == 404

    async def test_delete_missing(self, client):
        r = await client.delete('/v1/sessions/nonexistent', headers=H)
        assert r.status_code == 404



class TestMessages:
    async def test_missing_text(self, client):
        r = await client.post('/v1/sessions', json={}, headers=H)
        sid = r.json()['sessionId']
        r = await client.post(f'/v1/sessions/{sid}/messages', json={}, headers=H)
        assert r.status_code == 400

    async def test_session_not_found(self, client):
        r = await client.post('/v1/sessions/nonexistent/messages', json={'text': 'hi'}, headers=H)
        assert r.status_code == 404

    async def test_interrupt_not_found(self, client):
        r = await client.post('/v1/sessions/nonexistent/turns/t1/interrupt', headers=H)
        assert r.status_code == 404



class TestTasks:
    async def test_create_task_missing_prompt(self, client):
        r = await client.post('/v1/tasks', json={}, headers=H)
        assert r.status_code == 400

    async def test_get_missing_task(self, client):
        r = await client.get('/v1/tasks/nonexistent', headers=H)
        assert r.status_code == 404

    async def test_list_tasks_empty(self, client):
        r = await client.get('/v1/tasks', headers=H)
        assert r.status_code == 200
        assert r.json()['total'] == 0

    async def test_delete_missing_task(self, client):
        r = await client.delete('/v1/tasks/nonexistent', headers=H)
        assert r.status_code == 404



class TestArtifacts:
    async def test_upload_and_get(self, client):
        r = await client.post('/v1/artifacts', files={'file': ('test.log', b'log data')}, headers=H)
        assert r.status_code == 201
        data = r.json()
        assert 'artifactId' in data
        assert data['filename'] == 'test.log'
        assert data['size'] == 8

        aid = data['artifactId']
        r = await client.get(f'/v1/artifacts/{aid}', headers=H)
        assert r.status_code == 200
        assert r.json()['size'] == 8

    async def test_get_missing_artifact(self, client):
        r = await client.get('/v1/artifacts/nonexistent', headers=H)
        assert r.status_code == 404

    async def test_delete_artifact(self, client):
        r = await client.post('/v1/artifacts', files={'file': ('test.log', b'data')}, headers=H)
        aid = r.json()['artifactId']
        r = await client.delete(f'/v1/artifacts/{aid}', headers=H)
        assert r.status_code == 204
        r = await client.get(f'/v1/artifacts/{aid}', headers=H)
        assert r.status_code == 404

    async def test_delete_missing_artifact(self, client):
        r = await client.delete('/v1/artifacts/nonexistent', headers=H)
        assert r.status_code == 404



class TestBatches:
    async def test_create_batch_empty_items(self, client):
        r = await client.post('/v1/batches', json={'items': []}, headers=H)
        assert r.status_code == 400

    async def test_get_missing_batch(self, client):
        r = await client.get('/v1/batches/nonexistent', headers=H)
        assert r.status_code == 404

    async def test_delete_missing_batch(self, client):
        r = await client.delete('/v1/batches/nonexistent', headers=H)
        assert r.status_code == 404



class TestModels:
    async def test_list_models(self, client):
        r = await client.get('/v1/models', headers=H)
        assert r.status_code == 200
        assert 'models' in r.json()
