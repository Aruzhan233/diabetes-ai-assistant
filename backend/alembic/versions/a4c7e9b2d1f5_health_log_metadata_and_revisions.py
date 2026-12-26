"""Health log metadata and revision history (DIP-25, Phase 1).

Revision ID: a4c7e9b2d1f5
Revises: f2b8d4e6a1c3
Create Date: 2026-12-20

What it changes:

* glucose_reading and log_entry each get:
    - created_by_id -> user.id ON DELETE RESTRICT, nullable, indexed. The
      authenticated user who entered the row. Rows that already exist keep
      NULL: their historical author is unknown and is not guessed.
    - updated_at, NOT NULL. Existing rows are backfilled with their
      created_at (they have never been changed through the health-log API).
    - deleted_at and deleted_by_id (-> user.id ON DELETE RESTRICT), both
      nullable, for soft delete; ck_<table>_deleted_pair requires both or
      neither.
    - ix_glucose_reading_profile_measured_at (profile_id, measured_at) and
      ix_log_entry_profile_at (profile_id, at) for per-profile timelines.
  No existing column, constraint or row value is changed or removed; the
  client_uuid uniqueness, the value range check, level and the
  alert.reading_id foreign key are untouched.
* health_record_revision: append-only history of every create, update and
  soft delete of those records, with before/after JSONB snapshots, the acting
  user and the time. profile_id and actor_id use ON DELETE RESTRICT. The
  trigger trg_health_record_revision_append_only (function
  reject_health_record_revision_mutation) refuses UPDATE and DELETE, like the
  audit_log trigger.

RESTRICT on user references does not block account deletion: accounts are
anonymised and the user row is kept (Stage 4, migration d9e4b7a2c6f8).

Downgrade removes all of the above. It refuses, and changes nothing, if any
revision row exists or any glucose_reading or log_entry row has an author or
soft-delete data: dropping those columns would lose who entered or deleted
medical data, and a soft-deleted row would silently become visible again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a4c7e9b2d1f5"
down_revision: str | Sequence[str] | None = "f2b8d4e6a1c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RECORD_TABLES = ("glucose_reading", "log_entry")
TIMELINE_INDEXES = {
    "glucose_reading": ("ix_glucose_reading_profile_measured_at", "measured_at"),
    "log_entry": ("ix_log_entry_profile_at", "at"),
}
REVISION = "health_record_revision"


def upgrade() -> None:
    for table in RECORD_TABLES:
        op.add_column(table, sa.Column("created_by_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"{table}_created_by_id_fkey",
            table,
            "user",
            ["created_by_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(
            op.f(f"ix_{table}_created_by_id"), table, ["created_by_id"], unique=False
        )

        op.add_column(
            table,
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.execute(f"UPDATE {table} SET updated_at = created_at")
        op.alter_column(table, "updated_at", nullable=False)

        op.add_column(
            table,
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.add_column(table, sa.Column("deleted_by_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"{table}_deleted_by_id_fkey",
            table,
            "user",
            ["deleted_by_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_check_constraint(
            f"ck_{table}_deleted_pair",
            table,
            "(deleted_at IS NULL) = (deleted_by_id IS NULL)",
        )

        index_name, time_column = TIMELINE_INDEXES[table]
        op.create_index(index_name, table, ["profile_id", time_column], unique=False)

    op.create_table(
        REVISION,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("record_type", sa.String(length=30), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.String(length=10), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "record_type IN ('glucose_reading', 'log_entry')",
            name="ck_health_record_revision_record_type",
        ),
        sa.CheckConstraint(
            "operation IN ('create', 'update', 'delete')",
            name="ck_health_record_revision_operation",
        ),
        sa.CheckConstraint(
            "(operation = 'create' AND before IS NULL AND after IS NOT NULL)"
            " OR (operation IN ('update', 'delete')"
            " AND before IS NOT NULL AND after IS NOT NULL)",
            name="ck_health_record_revision_snapshots",
        ),
        sa.CheckConstraint(
            "(before IS NULL OR jsonb_typeof(before) = 'object')"
            " AND jsonb_typeof(after) = 'object'",
            name="ck_health_record_revision_snapshot_objects",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"], ["patient_profile.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["user.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f(f"ix_{REVISION}_actor_id"), REVISION, ["actor_id"], unique=False
    )
    op.create_index(
        f"ix_{REVISION}_record",
        REVISION,
        ["record_type", "record_id", "at"],
        unique=False,
    )
    op.create_index(
        f"ix_{REVISION}_profile_at", REVISION, ["profile_id", "at"], unique=False
    )

    op.execute(
        """
        CREATE FUNCTION reject_health_record_revision_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION
                'health_record_revision is append-only; % is not allowed', TG_OP
                USING ERRCODE = '55000';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_health_record_revision_append_only
        BEFORE UPDATE OR DELETE ON health_record_revision
        FOR EACH ROW
        EXECUTE FUNCTION reject_health_record_revision_mutation()
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    revisions = bind.scalar(sa.text(f"SELECT count(*) FROM {REVISION}"))
    if revisions:
        raise RuntimeError(
            f"Refusing to downgrade: {revisions} health record revision(s) "
            "exist and would be lost. Nothing was changed."
        )
    for table in RECORD_TABLES:
        tracked = bind.scalar(
            sa.text(
                f"SELECT count(*) FROM {table} "
                "WHERE created_by_id IS NOT NULL OR deleted_at IS NOT NULL"
            )
        )
        if tracked:
            raise RuntimeError(
                f"Refusing to downgrade: {tracked} {table} row(s) record an "
                "author or a soft delete that would be lost. Nothing was changed."
            )

    op.execute(f"DROP TRIGGER trg_health_record_revision_append_only ON {REVISION}")
    op.execute("DROP FUNCTION reject_health_record_revision_mutation()")
    op.drop_index(f"ix_{REVISION}_profile_at", table_name=REVISION)
    op.drop_index(f"ix_{REVISION}_record", table_name=REVISION)
    op.drop_index(op.f(f"ix_{REVISION}_actor_id"), table_name=REVISION)
    op.drop_table(REVISION)

    for table in reversed(RECORD_TABLES):
        index_name, _ = TIMELINE_INDEXES[table]
        op.drop_index(index_name, table_name=table)
        op.drop_constraint(f"ck_{table}_deleted_pair", table, type_="check")
        op.drop_constraint(f"{table}_deleted_by_id_fkey", table, type_="foreignkey")
        op.drop_column(table, "deleted_by_id")
        op.drop_column(table, "deleted_at")
        op.drop_column(table, "updated_at")
        op.drop_index(op.f(f"ix_{table}_created_by_id"), table_name=table)
        op.drop_constraint(f"{table}_created_by_id_fkey", table, type_="foreignkey")
        op.drop_column(table, "created_by_id")
