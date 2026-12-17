import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CareLink(Base):
    __tablename__ = "care_link"

    __table_args__ = (
        CheckConstraint(
            "role IN ('parent', 'doctor')",
            name="ck_care_link_role",
        ),
        CheckConstraint(
            "visibility IN ('alerts_only', 'full')",
            name="ck_care_link_visibility",
        ),
        CheckConstraint(
            "status IN ('active', 'revoked')",
            name="ck_care_link_status",
        ),
        UniqueConstraint(
            "patient_id",
            "member_id",
            name="uq_care_link_patient_member",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )

    patient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    visibility: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="full",
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="active",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    legal_representative_consent: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )
