import uuid
from datetime import UTC, datetime

from app.core.database import Base
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column


class ProfileClaimCode(Base):
    """A one-time code that lets a child claim their parent-created profile (Stage 6).

    Only the SHA-256 hash of the code is stored; the plaintext is shown once to
    the issuing parent. A used row records who claimed which profile and is
    kept as claim history.
    """

    __tablename__ = "profile_claim_code"

    __table_args__ = (
        CheckConstraint(
            "(used_at IS NULL) = (used_by_id IS NULL)",
            name="ck_profile_claim_code_used_pair",
        ),
        CheckConstraint(
            "used_at IS NULL OR revoked_at IS NULL",
            name="ck_profile_claim_code_not_used_and_revoked",
        ),
        # At most one active (unused, unrevoked) code per profile. Expiry is
        # time-based and checked by the application.
        Index(
            "uq_profile_claim_code_one_active",
            "profile_id",
            unique=True,
            postgresql_where=text("used_at IS NULL AND revoked_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)

    # RESTRICT, as for every reference to a profile or account since Stage 4:
    # claim history is never removed by a hard delete.
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("patient_profile.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    # SHA-256 hex digest of the code; never the code itself.
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    issued_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    used_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=True,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
