import uuid
from datetime import UTC, datetime

from app.core.database import Base
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column


class Alert(Base):
    __tablename__ = "alert"

    __table_args__ = (
        CheckConstraint(
            "level IN ('urgent_low', 'low', 'high', 'urgent_high', 'in_range')",
            name="ck_alert_level",
        ),
        CheckConstraint(
            "state IN ('created', 'suppressed', 'sent', "
            "'not_delivered', 'acknowledged', 'unacknowledged')",
            name="ck_alert_state",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )

    reading_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("glucose_reading.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    level: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    state: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="created",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
