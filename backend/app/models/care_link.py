import uuid
from datetime import UTC, datetime

from app.core.database import Base
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column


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
            "profile_id",
            "member_id",
            name="uq_care_link_profile_member",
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

    # Account deletion revokes the link and keeps the row; RESTRICT refuses a
    # hard delete of the member's account.
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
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
