import uuid
from datetime import UTC, datetime
from datetime import time as time_type

from app.core.database import Base
from sqlalchemy import Boolean, DateTime, ForeignKey, String, Time
from sqlalchemy.orm import Mapped, mapped_column


class Reminder(Base):
    __tablename__ = "reminder"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )

    # The PatientProfile whose treatment the reminder is about. Who gets
    # notified is decided at send time (owner's devices, linked parents).
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("patient_profile.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    kind: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    time: Mapped[time_type] = mapped_column(
        Time(timezone=False),
        nullable=False,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
