"""Pydantic v2 wire contracts.

Deliberately separate from ``app.db.models`` so a request/response change is not
automatically a database change.
"""

from app.schemas.paper import (
    PaperArtifactCreate,
    PaperArtifactRead,
    PaperArtifactUpdate,
    PaperCreate,
    PaperInputSourceCreate,
    PaperInputSourceRead,
    PaperJobCreate,
    PaperJobRead,
    PaperJobUpdate,
    PaperRead,
    PaperReferenceCreate,
    PaperReferenceRead,
    PaperReferenceUpdate,
    PaperUpdate,
    PaperVersionCreate,
    PaperVersionRead,
    PaperVersionUpdate,
    PaperWithRelations,
)

__all__ = [
    "PaperArtifactCreate",
    "PaperArtifactRead",
    "PaperArtifactUpdate",
    "PaperCreate",
    "PaperInputSourceCreate",
    "PaperInputSourceRead",
    "PaperJobCreate",
    "PaperJobRead",
    "PaperJobUpdate",
    "PaperRead",
    "PaperReferenceCreate",
    "PaperReferenceRead",
    "PaperReferenceUpdate",
    "PaperUpdate",
    "PaperVersionCreate",
    "PaperVersionRead",
    "PaperVersionUpdate",
    "PaperWithRelations",
]
