# backend/models/base.py
"""Shared DeclarativeBase and Common Mixins for SupremeAI ORM."""

from __future__ import annotations

# বাংলা (dual-import guard — #1754 defect 1): Base-এর identity অপরিহার্য —
# দুটি instance মানে দুটি DeclarativeBase/metadata, টেবিল বিভক্ত হয়ে যায়।
# models/__init__-এর eager alias-এর উপর নির্ভর না করে এখানেই self-alias।
import sys as _sys
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

_sys.modules.setdefault("models.base", _sys.modules[__name__])
_sys.modules.setdefault("core.models.base", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("models") or _sys.modules.get("core.models")
if _parent_pkg is not None:
    _sys.modules.setdefault("models", _parent_pkg)
    _sys.modules.setdefault("core.models", _parent_pkg)


class Base(DeclarativeBase):
    """Shared DeclarativeBase for all SQLAlchemy models in SupremeAI."""

    pass


class TimestampMixin:
    """Enriches models with automatic UTC created_at and updated_at timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class SoftDeleteMixin:
    """Provides soft-delete capability with is_deleted flag and timestamp."""

    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    def soft_delete(self) -> None:
        self.is_deleted = True
        self.deleted_at = datetime.now(UTC)
