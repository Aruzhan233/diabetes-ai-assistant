"""Append-only revision history of health-log records (DIP-25).

Every create, update and soft delete of a glucose reading or log entry adds one
row here, in the same transaction as the change itself. Rows are never updated
or deleted: the trigger trg_health_record_revision_append_only refuses both.

This table, not audit_log, is the medical revision store. Snapshots contain
medical values, so they must never be returned by admin endpoints or written
to application logs.
"""

import uuid
from datetime import UTC, datetime

from app.core.database import Base
from sqlalchemy import (
    DDL,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    event,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

RECORD_TYPES = ("glucose_reading", "log_entry")
OPERATIONS = ("create", "update", "delete")


class HealthRecordRevision(Base):
    __tablename__ = "health_record_revision"
    __table_args__ = (
        CheckConstraint(
            "record_type IN ('glucose_reading', 'log_entry')",
            name="ck_health_record_revision_record_type",
        ),
        CheckConstraint(
            "operation IN ('create', 'update', 'delete')",
            name="ck_health_record_revision_operation",
        ),
        # A create has no "before"; an update or a (soft) delete has both.
        CheckConstraint(
            "(operation = 'create' AND before IS NULL AND after IS NOT NULL)"
            " OR (operation IN ('update', 'delete')"
            " AND before IS NOT NULL AND after IS NOT NULL)",
            name="ck_health_record_revision_snapshots",
        ),
        CheckConstraint(
            "(before IS NULL OR jsonb_typeof(before) = 'object')"
            " AND jsonb_typeof(after) = 'object'",
            name="ck_health_record_revision_snapshot_objects",
        ),
        Index(
            "ix_health_record_revision_record",
            "record_type",
            "record_id",
            "at",
        ),
        Index("ix_health_record_revision_profile_at", "profile_id", "at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )

    record_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    # Id of the glucose_reading or log_entry row. No foreign key, because it
    # points into one of two tables; the record rows are never physically
    # deleted, so the reference stays valid.
    record_id: Mapped[uuid.UUID] = mapped_column(
        nullable=False,
    )

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("patient_profile.id", ondelete="RESTRICT"),
        nullable=False,
    )

    operation: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )

    # The authenticated user who made the change. RESTRICT: accounts are
    # anonymised, never hard-deleted (Stage 4), so authorship stays valid.
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    # none_as_null: Python None must be stored as SQL NULL, not as the JSON
    # value null, so that the snapshot checks see a missing "before".
    before: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )

    after: Mapped[dict] = mapped_column(
        JSONB(none_as_null=True),
        nullable=False,
    )

    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


# Same function and trigger as migration a4c7e9b2d1f5. Attached to the table so
# that schemas built with metadata.create_all (the test suite) are protected in
# the same way as migrated databases.
REJECT_REVISION_MUTATION_FUNCTION = """
CREATE FUNCTION reject_health_record_revision_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION
        'health_record_revision is append-only; % is not allowed', TG_OP
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql
"""

REVISION_APPEND_ONLY_TRIGGER = """
CREATE TRIGGER trg_health_record_revision_append_only
BEFORE UPDATE OR DELETE ON health_record_revision
FOR EACH ROW
EXECUTE FUNCTION reject_health_record_revision_mutation()
"""

_table = HealthRecordRevision.__table__
# DDL applies %-formatting, so the literal % placeholder in RAISE is escaped.
event.listen(
    _table,
    "after_create",
    DDL(REJECT_REVISION_MUTATION_FUNCTION.replace("%", "%%")).execute_if(
        dialect="postgresql"
    ),
)
event.listen(
    _table,
    "after_create",
    DDL(REVISION_APPEND_ONLY_TRIGGER).execute_if(dialect="postgresql"),
)
event.listen(
    _table,
    "after_drop",
    DDL("DROP FUNCTION IF EXISTS reject_health_record_revision_mutation()").execute_if(
        dialect="postgresql"
    ),
)
