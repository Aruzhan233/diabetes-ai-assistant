import uuid
from datetime import UTC, datetime
from decimal import Decimal

from app.core.database import Base
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column


class GlucoseReading(Base):
    __tablename__ = "glucose_reading"

    __table_args__ = (
        CheckConstraint(
            "value_mmol >= 1.1 AND value_mmol <= 33.3",
            name="ck_glucose_reading_valid_value",
        ),
        UniqueConstraint(
            "profile_id",
            "client_uuid",
            name="uq_glucose_reading_profile_client",
        ),
        # DIP-25: a soft delete always records who deleted the row.
        CheckConstraint(
            "(deleted_at IS NULL) = (deleted_by_id IS NULL)",
            name="ck_glucose_reading_deleted_pair",
        ),
        Index("ix_glucose_reading_profile_measured_at", "profile_id", "measured_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )

    # The PatientProfile this row belongs to (not a user id). RESTRICT: medical
    # history is never removed by deleting a profile (Stage 4).
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("patient_profile.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    client_uuid: Mapped[uuid.UUID] = mapped_column(
        nullable=False,
    )

    value_mmol: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
    )

    tag: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    context: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    level: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    measured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    # DIP-25 health-log metadata. The author is the authenticated user who
    # entered the row, never a client-supplied id. NULL only for rows that
    # existed before migration a4c7e9b2d1f5, whose author is unknown.
    # RESTRICT: accounts are anonymised, never hard-deleted (Stage 4).
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Soft delete: ordinary API operations never remove the row.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    deleted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=True,
    )
