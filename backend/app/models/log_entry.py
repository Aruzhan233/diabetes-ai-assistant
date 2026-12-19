import uuid
from datetime import UTC, datetime

from app.core.database import Base
from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column


class LogEntry(Base):
    __tablename__ = "log_entry"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('meal', 'insulin', 'medication', 'activity', 'symptom')",
            name="ck_log_entry_kind",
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

    kind: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    value: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    details: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
