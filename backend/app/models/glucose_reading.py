import uuid
from datetime import UTC, datetime
from decimal import Decimal

from app.core.database import Base
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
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
