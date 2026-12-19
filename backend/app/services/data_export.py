"""Build a privacy-scoped JSON export for one authenticated user."""

from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.models.alert import Alert
from app.models.alert_delivery import AlertDelivery
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.device_token import DeviceToken
from app.models.glucose_reading import GlucoseReading
from app.models.invite_code import InviteCode
from app.models.log_entry import LogEntry
from app.models.reminder import Reminder
from app.models.risk_prediction import RiskPrediction
from app.models.user import User
from app.services.patient_profiles import get_profile_for_user
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


# Export 1.1: rows owned by a patient carry "patient_id" (kept for clients of
# export 1.0) and "profile_id". Both hold the PatientProfile id, read from the
# row's profile_id column. Export 1.2 adds patient_profile.display_name
# (Stage 6). Claim codes and their hashes are never exported.
_EXPORT_FIELD_SOURCES = {"patient_id": "profile_id"}


def _record(record: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    return {
        field: _json_value(getattr(record, _EXPORT_FIELD_SOURCES.get(field, field)))
        for field in fields
    }


def export_user_data(db: Session, user: User) -> dict[str, Any]:
    """Return the authenticated user's data without exposing related users' records."""
    user_id = user.id
    # Medical records, reminders, links and invites belong to the user's
    # PatientProfile; a user without a profile owns none of them.
    profile = get_profile_for_user(db, user_id)
    profile_id = profile.id if profile is not None else None

    def owns_record(column: Any) -> Any:
        return false() if profile_id is None else column == profile_id

    own_alert_ids = (
        select(Alert.id)
        .join(GlucoseReading, Alert.reading_id == GlucoseReading.id)
        .where(owns_record(GlucoseReading.profile_id))
    )

    glucose_readings = db.scalars(
        select(GlucoseReading).where(owns_record(GlucoseReading.profile_id))
    ).all()
    log_entries = db.scalars(
        select(LogEntry).where(owns_record(LogEntry.profile_id))
    ).all()
    risk_predictions = db.scalars(
        select(RiskPrediction).where(owns_record(RiskPrediction.profile_id))
    ).all()
    alerts = db.scalars(
        select(Alert)
        .join(GlucoseReading, Alert.reading_id == GlucoseReading.id)
        .where(owns_record(GlucoseReading.profile_id))
    ).all()
    alert_deliveries = db.scalars(
        select(AlertDelivery).where(
            or_(
                AlertDelivery.recipient_id == user_id,
                AlertDelivery.alert_id.in_(own_alert_ids),
            )
        )
    ).all()
    reminders = db.scalars(
        select(Reminder).where(owns_record(Reminder.profile_id))
    ).all()
    care_links = db.scalars(
        select(CareLink).where(
            or_(owns_record(CareLink.profile_id), CareLink.member_id == user_id)
        )
    ).all()
    invite_codes = db.scalars(
        select(InviteCode).where(owns_record(InviteCode.profile_id))
    ).all()
    device_tokens = db.scalars(
        select(DeviceToken).where(DeviceToken.user_id == user_id)
    ).all()
    audit_logs = db.scalars(select(AuditLog).where(AuditLog.actor_id == user_id)).all()

    return {
        "export_version": "1.2",
        "exported_at": datetime.now(UTC).isoformat(),
        "user": {
            "id": str(user.id),
            "email": user.email,
            "role": user.role,
            "language": user.language,
            "created_at": _json_value(user.created_at),
        },
        "patient_profile": (
            _record(
                profile,
                (
                    "id",
                    "user_id",
                    "created_by_id",
                    "display_name",
                    "diabetes_type",
                    "treatment_type",
                    "units",
                    "language",
                    "thresholds",
                    "quiet_hours",
                    "carb_ratio",
                    "max_single_dose",
                    "updated_at",
                ),
            )
            if profile is not None
            else None
        ),
        "glucose_readings": [
            _record(
                row,
                (
                    "id",
                    "patient_id",
                    "profile_id",
                    "client_uuid",
                    "value_mmol",
                    "tag",
                    "context",
                    "level",
                    "measured_at",
                    "created_at",
                ),
            )
            for row in glucose_readings
        ],
        "log_entries": [
            _record(
                row,
                (
                    "id",
                    "patient_id",
                    "profile_id",
                    "kind",
                    "value",
                    "details",
                    "at",
                    "created_at",
                ),
            )
            for row in log_entries
        ],
        "risk_predictions": [
            _record(
                row,
                (
                    "id",
                    "patient_id",
                    "profile_id",
                    "night_date",
                    "risk_level",
                    "probability",
                    "top_factors",
                    "model_version",
                    "created_at",
                ),
            )
            for row in risk_predictions
        ],
        "alerts": [
            _record(
                row,
                ("id", "reading_id", "level", "state", "created_at", "acknowledged_at"),
            )
            for row in alerts
        ],
        "alert_deliveries": [
            _record(
                row,
                ("id", "alert_id", "attempts", "status", "delivered_at", "created_at"),
            )
            for row in alert_deliveries
        ],
        "reminders": [
            {
                # "user_id" is kept for clients of export 1.0: the reminder
                # belongs to this user's own profile.
                **_record(row, ("id",)),
                "user_id": str(user_id),
                **_record(row, ("profile_id", "kind", "time", "enabled", "created_at")),
            }
            for row in reminders
        ],
        "care_links": [
            _record(
                row,
                (
                    "id",
                    "patient_id",
                    "profile_id",
                    "member_id",
                    "role",
                    "visibility",
                    "status",
                    "created_at",
                    "revoked_at",
                ),
            )
            for row in care_links
        ],
        "invite_codes": [
            {
                "id": _json_value(row.id),
                "role": row.for_role,
                "expires_at": _json_value(row.expires_at),
                "used": row.used,
                "created_at": _json_value(row.created_at),
            }
            for row in invite_codes
        ],
        "device_tokens": [
            {
                "id": _json_value(row.id),
                "platform": row.platform,
                "created_at": _json_value(row.created_at),
            }
            for row in device_tokens
        ],
        "audit_logs": [
            {
                "id": _json_value(row.id),
                "action": row.action,
                "target_id": _json_value(row.target_id),
                "timestamp": _json_value(row.at),
            }
            for row in audit_logs
        ],
    }
