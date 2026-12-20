import uuid
from datetime import UTC, datetime

from app.core.database import Base
from sqlalchemy import CheckConstraint, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

DOCTOR_PENDING_VERIFICATION = "PENDING_VERIFICATION"
DOCTOR_VERIFIED = "VERIFIED"
DOCTOR_REJECTED = "REJECTED"
DOCTOR_VERIFICATION_STATUSES = (
    DOCTOR_PENDING_VERIFICATION,
    DOCTOR_VERIFIED,
    DOCTOR_REJECTED,
)

DELETED_EMAIL_DOMAIN = "deleted.invalid"


def deleted_account_email(user_id: uuid.UUID) -> str:
    """The placeholder email of a deleted account (unique, not deliverable)."""
    return f"deleted-{user_id}@{DELETED_EMAIL_DOMAIN}"


def _default_doctor_verification_status(context) -> str | None:
    """Every new doctor starts unverified, whichever code path creates it."""
    role = context.get_current_parameters().get("role")
    return DOCTOR_PENDING_VERIFICATION if role == "doctor" else None


class User(Base):
    __tablename__ = "user"

    __table_args__ = (
        CheckConstraint(
            "role IN ('patient', 'parent', 'doctor', 'admin')",
            name="ck_user_role",
        ),
        CheckConstraint(
            "(role = 'doctor' AND doctor_verification_status IS NOT NULL "
            "AND doctor_verification_status IN "
            "('PENDING_VERIFICATION', 'VERIFIED', 'REJECTED')) "
            "OR (role <> 'doctor' AND doctor_verification_status IS NULL)",
            name="ck_user_doctor_verification_status",
        ),
        # An active account has a password; a deleted account is an anonymised
        # placeholder with no credentials and a placeholder email (Stage 4).
        CheckConstraint(
            "(deleted_at IS NULL AND password_hash IS NOT NULL) "
            "OR (deleted_at IS NOT NULL AND password_hash IS NULL "
            "AND email = 'deleted-' || id::text || '@deleted.invalid')",
            name="ck_user_deleted_has_no_credentials",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )

    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
        index=True,
    )

    # NULL only for a deleted account (see ck_user_deleted_has_no_credentials).
    password_hash: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    # Only doctors carry a verification status; it gates patient-data access.
    doctor_verification_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
        default=_default_doctor_verification_status,
    )

    language: Mapped[str] = mapped_column(
        String(5),
        nullable=False,
        default="ru",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    # Set when the account is deleted. The row stays as an anonymised
    # placeholder so audit authorship, care-link and alert-delivery history
    # keep a valid reference; it can never sign in again.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
