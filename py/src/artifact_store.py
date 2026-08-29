from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from typing import Any

from .logger import get_logger


class ArtifactStore:
    def __init__(self, root: str) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._meta: dict[str, dict[str, Any]] = {}

    def save(self, filename: str, content: bytes) -> str:
        artifact_id = str(uuid.uuid4())
        ext = Path(filename).suffix or '.txt'
        file_path = self._root / f'{artifact_id}{ext}'
        file_path.write_bytes(content)
        self._meta[artifact_id] = {
            'artifactId': artifact_id,
            'filename': filename,
            'size': len(content),
            'path': str(file_path),
            'createdAt': time.time(),
        }
        get_logger().info(f'Artifact saved: {artifact_id} ({filename}, {len(content)} bytes)')
        return artifact_id

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        return self._meta.get(artifact_id)

    def read_content(self, artifact_id: str) -> str | None:
        meta = self._meta.get(artifact_id)
        if not meta:
            return None
        try:
            return Path(meta['path']).read_text(errors='replace')
        except Exception:
            return None

    def delete(self, artifact_id: str) -> bool:
        meta = self._meta.pop(artifact_id, None)
        if not meta:
            return False
        try:
            Path(meta['path']).unlink(missing_ok=True)
        except Exception:
            pass
        return True
