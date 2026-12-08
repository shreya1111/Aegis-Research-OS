"""Keeps the original uploaded file so a failed document can be retried.
144441
Before this, the file's bytes lived only inside the background task's closure, so
a failed or interrupted document could only be recovered by uploading it again.

Files are stored as ``<data_dir>/documents/<project_id>/<document_id>``. Both
path components are server-generated UUIDs, never client input, so there is no
traversal surface. Storage is best-effort: a write failure is logged and the
document is still processed from memory; it just cannot be retried.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from uuid import UUID

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class DocumentStorage:
    """Local-disk store for original uploads."""

    def __init__(self, base_dir: Path) -> None:
        self._root = base_dir / "documents"

    @classmethod
    def from_settings(cls, settings: Settings) -> DocumentStorage:
        return cls(Path(settings.data_dir))

    def _path(self, project_id: UUID, document_id: UUID) -> Path:
        return self._root / str(project_id) / str(document_id)

    async def save(self, project_id: UUID, document_id: UUID, content: bytes) -> bool:
        """Write the original bytes. Returns ``False`` (and logs) on failure."""

        def write() -> None:
            path = self._path(project_id, document_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

        try:
            await asyncio.to_thread(write)
        except OSError:
            logger.warning(
                "documents.storage.save_failed",
                extra={"event": "documents.storage.save_failed", "document_id": str(document_id)},
                exc_info=True,
            )
            return False
        return True

    async def load(self, project_id: UUID, document_id: UUID) -> bytes | None:
        """Read the original bytes, or ``None`` if they are not stored."""
        path = self._path(project_id, document_id)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError:
            return None
        except OSError:
            logger.warning(
                "documents.storage.load_failed",
                extra={"event": "documents.storage.load_failed", "document_id": str(document_id)},
                exc_info=True,
            )
            return None

    async def delete(self, project_id: UUID, document_id: UUID) -> None:
        """Remove one stored file. Missing files are fine."""
        path = self._path(project_id, document_id)
        await asyncio.to_thread(path.unlink, True)

    async def delete_project(self, project_id: UUID) -> None:
        """Remove every stored file of a project (called when it is deleted)."""
        directory = self._root / str(project_id)
        await asyncio.to_thread(shutil.rmtree, directory, True)
