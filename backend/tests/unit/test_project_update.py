"""Project update (PATCH /projects/{id}): validation and the service."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import NotFoundError
from app.db.models.project import Project
from app.schemas.project import ProjectUpdate
from app.services.project_service import ProjectService


class FakeProjectRepository:
    def __init__(self, project: Project) -> None:
        self.project = project

    async def get_by_id_for_owner(
        self, project_id: uuid.UUID, *, owner_id: uuid.UUID
    ) -> Project | None:
        if project_id == self.project.id and owner_id == self.project.owner_id:
            return self.project
        return None

    async def update(self, project: Project, changes: dict[str, str | None]) -> Project:
        for field, value in changes.items():
            setattr(project, field, value)
        return project


def _project() -> Project:
    return Project(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        title="Old title",
        description="Old description",
        created_at=datetime.now(UTC),
    )


@pytest.mark.unit
class TestProjectUpdateSchema:
    def test_title_only(self) -> None:
        update = ProjectUpdate(title="  New title  ")

        assert update.title == "New title"
        assert update.model_fields_set == {"title"}

    def test_an_explicit_null_description_is_a_clear_request(self) -> None:
        update = ProjectUpdate.model_validate({"description": None})

        assert "description" in update.model_fields_set
        assert update.description is None

    def test_an_empty_payload_is_rejected(self) -> None:
        with pytest.raises(PydanticValidationError):
            ProjectUpdate.model_validate({})

    def test_the_title_cannot_be_cleared(self) -> None:
        with pytest.raises(PydanticValidationError):
            ProjectUpdate.model_validate({"title": None})

    def test_a_blank_title_is_rejected(self) -> None:
        with pytest.raises(PydanticValidationError):
            ProjectUpdate(title="   ")

    def test_length_limits_match_creation(self) -> None:
        with pytest.raises(PydanticValidationError):
            ProjectUpdate(title="x" * 201)
        with pytest.raises(PydanticValidationError):
            ProjectUpdate(description="x" * 2001)


@pytest.mark.unit
class TestProjectUpdateService:
    async def test_the_owner_can_update(self) -> None:
        project = _project()
        service = ProjectService(project_repository=FakeProjectRepository(project))  # type: ignore[arg-type]

        updated = await service.update_project(
            project.id, owner_id=project.owner_id, changes={"title": "New"}
        )

        assert updated.title == "New"
        assert updated.description == "Old description"  # untouched

    async def test_description_can_be_cleared(self) -> None:
        project = _project()
        service = ProjectService(project_repository=FakeProjectRepository(project))  # type: ignore[arg-type]

        updated = await service.update_project(
            project.id, owner_id=project.owner_id, changes={"description": None}
        )

        assert updated.description is None
        assert updated.title == "Old title"

    async def test_someone_else_gets_not_found(self) -> None:
        project = _project()
        service = ProjectService(project_repository=FakeProjectRepository(project))  # type: ignore[arg-type]

        with pytest.raises(NotFoundError):
            await service.update_project(
                project.id, owner_id=uuid.uuid4(), changes={"title": "Hijacked"}
            )

        assert project.title == "Old title"
