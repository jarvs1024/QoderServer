from __future__ import annotations

import json

from fastapi import APIRouter, UploadFile, File, Response

from ..artifact_store import ArtifactStore

router = APIRouter()
_artifact_store: ArtifactStore | None = None


def init_artifact_routes(artifact_store: ArtifactStore) -> None:
    global _artifact_store
    _artifact_store = artifact_store


@router.post('/v1/artifacts')
async def upload_artifact(file: UploadFile = File(...)):
    assert _artifact_store is not None
    content = await file.read()
    if not content:
        return Response(status_code=400, content='{"error":"Empty file"}', media_type='application/json')

    artifact_id = _artifact_store.save(file.filename or 'upload.txt', content)
    return Response(status_code=201, content=json.dumps({
        'artifactId': artifact_id,
        'filename': file.filename,
        'size': len(content),
    }), media_type='application/json')


@router.get('/v1/artifacts/{artifact_id}')
async def get_artifact(artifact_id: str):
    assert _artifact_store is not None
    meta = _artifact_store.get(artifact_id)
    if not meta:
        return Response(status_code=404, content='{"error":"Artifact not found"}', media_type='application/json')
    return Response(content=json.dumps({
        'artifactId': meta['artifactId'],
        'filename': meta['filename'],
        'size': meta['size'],
        'createdAt': int(meta['createdAt'] * 1000),
    }), media_type='application/json')


@router.delete('/v1/artifacts/{artifact_id}')
async def delete_artifact(artifact_id: str):
    assert _artifact_store is not None
    deleted = _artifact_store.delete(artifact_id)
    if not deleted:
        return Response(status_code=404, content='{"error":"Artifact not found"}', media_type='application/json')
    return Response(status_code=204)
