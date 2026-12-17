import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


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
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        primary_key=True,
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
