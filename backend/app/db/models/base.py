"""Shared declarative base and column mixins (design §6.6, §7.2).

Every table gets a UUID primary key generated application-side (so an object can
be referenced before flush) and a timezone-aware ``created_at``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import Enum as PyEnum

from sqlalchemy import DateTime, Enum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class UUIDPrimaryKeyMixin:
    """Application-generated UUID primary key."""

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )


class CreatedAtMixin:
    """Timezone-aware creation timestamp, set by the application clock."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )


def str_enum(enum_class: type[PyEnum], length: int) -> Enum:
    """A VARCHAR column whose values load back as `enum_class` members.

    A model that annotates a column as an enum but declares it as a plain `String`
    gets bare strings when a row is *loaded* (members are only kept on objects built in
    memory), so `row.kind.value` raises `AttributeError` against a real database while
    passing every in-memory test. This stores exactly what `String(length)` stored, so no
    migration is needed, and returns the enum.
    """
    return Enum(
        enum_class,
        native_enum=False,
        create_constraint=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )
