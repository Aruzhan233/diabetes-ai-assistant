import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from app.core.database import Base
from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column


class PatientProfile(Base):
    __tablename__ = "patient_profile"

    __table_args__ = (
        CheckConstraint(
            "carb_ratio IS NULL OR carb_ratio > 0",
            name="ck_patient_profile_carb_ratio_positive",
        ),
        CheckConstraint(
            "max_single_dose IS NULL OR max_single_dose > 0",
            name="ck_patient_profile_max_dose_positive",
        ),
        # One profile per login account; many profiles may have no account.
        UniqueConstraint("user_id", name="uq_patient_profile_user_id"),
        CheckConstraint(
            "display_name IS NULL OR length(btrim(display_name)) > 0",
            name="ck_patient_profile_display_name_not_blank",
        ),
    )

    # The profile has its own identity so it can exist without a login (a
    # child's profile) and outlive the account that owns it. Rows that existed
    # before migration b3e8d5f0c1a7 kept their old user_id as id; never rely
    # on id == user_id in application code.
    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )

    # The login account that owns this profile, if any. Account deletion sets
    # it to NULL and keeps the profile (Stage 4); RESTRICT stops a hard delete
    # of the account from ever removing the profile.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # Who created the profile: the patient themselves, or a parent for a
    # child without an account. Kept for audit: deleted accounts stay as
    # anonymised placeholders, and RESTRICT refuses a hard delete.
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    # Optional label a parent gives a child's profile so linked parents can
    # tell several children apart (Stage 5, decision D2). Personal data: never
    # written to the audit log.
    display_name: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    diabetes_type: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    treatment_type: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    units: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="mmol/L",
    )

    date_of_birth: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    language: Mapped[str] = mapped_column(
        String(5),
        nullable=False,
        default="ru",
    )

    thresholds: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    quiet_hours: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    carb_ratio: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 2),
        nullable=True,
    )

    max_single_dose: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 2),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
