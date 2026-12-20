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
)
from sqlalchemy.orm import Mapped, mapped_column


class RiskPrediction(Base):
    __tablename__ = "risk_prediction"

    __table_args__ = (
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high', 'not_enough_data')",
            name="ck_risk_prediction_level",
        ),
        CheckConstraint(
            "probability IS NULL OR (probability >= 0 AND probability <= 1)",
            name="ck_risk_prediction_probability",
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

    night_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    risk_level: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    probability: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4),
        nullable=True,
    )

    top_factors: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    model_version: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
