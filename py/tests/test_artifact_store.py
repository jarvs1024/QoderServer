from __future__ import annotations

import os
import pytest
from src.artifact_store import ArtifactStore


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(str(tmp_path / 'artifacts'))


class TestArtifactStore:
    def test_save(self, store):
        aid = store.save('test.log', b'hello world')
        assert aid
        meta = store.get(aid)
        assert meta is not None
        assert meta['filename'] == 'test.log'
        assert meta['size'] == 11

    def test_read_content(self, store):
        aid = store.save('test.log', b'log content here')
        content = store.read_content(aid)
        assert content == 'log content here'

    def test_read_missing(self, store):
        assert store.read_content('nonexistent') is None

    def test_get_missing(self, store):
        assert store.get('nonexistent') is None

    def test_delete(self, store):
        aid = store.save('test.log', b'data')
        assert store.delete(aid) is True
        assert store.get(aid) is None

    def test_delete_missing(self, store):
        assert store.delete('nonexistent') is False

    def test_file_extension_preserved(self, store):
        aid = store.save('case-001.log', b'data')
        meta = store.get(aid)
        assert meta['path'].endswith('.log')

    def test_no_extension(self, store):
        aid = store.save('noext', b'data')
        meta = store.get(aid)
        assert meta['path'].endswith('.txt')

    def test_multiple_saves(self, store):
        ids = [store.save(f'file-{i}.log', f'content-{i}'.encode()) for i in range(5)]
        assert len(set(ids)) == 5
        for aid in ids:
            assert store.get(aid) is not None
