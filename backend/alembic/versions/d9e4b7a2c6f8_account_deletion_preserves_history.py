"""Account deletion keeps medical history (Stage 4).

Revision ID: d9e4b7a2c6f8
Revises: c5f1a9e2d7b3
Create Date: 2026-12-20

What it changes (schema only, no row is rewritten):

* user.deleted_at (new, nullable): set when an account is deleted. The row
  stays as an anonymised placeholder.
* user.password_hash becomes nullable, guarded by the new check constraint
  ck_user_deleted_has_no_credentials: an active account must have a password;
  a deleted account must have no password and the placeholder email
  deleted-<id>@deleted.invalid.
* ON DELETE rules move to RESTRICT, so a hard delete can never remove medical
  history, care-link history, alert-delivery history or audit authorship:
    patient_profile.user_id         CASCADE  -> RESTRICT
    patient_profile.created_by_id   SET NULL -> RESTRICT
    audit_log.actor_id              SET NULL -> RESTRICT
    care_link.member_id             CASCADE  -> RESTRICT
    alert_delivery.recipient_id     CASCADE  -> RESTRICT
    glucose_reading, log_entry, risk_prediction, care_link, invite_code,
    reminder .profile_id            CASCADE  -> RESTRICT
  Unchanged: device_token.user_id (CASCADE, account data), alert.reading_id and
  alert_delivery.alert_id (CASCADE inside one patient's history).

The audit_log append-only trigger and its function are not touched. Its one
exception (the SET NULL cascade of a deleted actor) becomes unreachable,
because an actor can no longer be hard-deleted.

Reversible while no account has been deleted. The downgrade refuses, and
changes nothing, if any deleted account exists: the old schema (NOT NULL
password, CASCADE rules) cannot represent an anonymised placeholder.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d9e4b7a2c6f8"
down_revision: str | Sequence[str] | None = "c5f1a9e2d7b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, referenced table, rule before, rule after)
FK_CHANGES = [
    ("patient_profile", "user_id", "user", "CASCADE", "RESTRICT"),
    ("patient_profile", "created_by_id", "user", "SET NULL", "RESTRICT"),
    ("audit_log", "actor_id", "user", "SET NULL", "RESTRICT"),
    ("care_link", "member_id", "user", "CASCADE", "RESTRICT"),
    ("alert_delivery", "recipient_id", "user", "CASCADE", "RESTRICT"),
    ("glucose_reading", "profile_id", "patient_profile", "CASCADE", "RESTRICT"),
    ("log_entry", "profile_id", "patient_profile", "CASCADE", "RESTRICT"),
    ("risk_prediction", "profile_id", "patient_profile", "CASCADE", "RESTRICT"),
    ("care_link", "profile_id", "patient_profile", "CASCADE", "RESTRICT"),
    ("invite_code", "profile_id", "patient_profile", "CASCADE", "RESTRICT"),
    ("reminder", "profile_id", "patient_profile", "CASCADE", "RESTRICT"),
]

COUNTED_TABLES = [
    "user",
    "patient_profile",
    "glucose_reading",
    "log_entry",
    "risk_prediction",
    "care_link",
    "invite_code",
    "reminder",
    "alert",
    "alert_delivery",
    "device_token",
    "audit_log",
]

CHECK_NAME = "ck_user_deleted_has_no_credentials"
CHECK_SQL = (
    "(deleted_at IS NULL AND password_hash IS NOT NULL) "
    "OR (deleted_at IS NOT NULL AND password_hash IS NULL "
    "AND email = 'deleted-' || id::text || '@deleted.invalid')"
)

_RULE_CODES = {"a": "NO ACTION", "r": "RESTRICT", "c": "CASCADE", "n": "SET NULL"}


def _foreign_key(conn, table: str, column: str, referenced: str) -> tuple[str, str]:
    """Return (name, ON DELETE rule) of the single FK table.column -> referenced."""
    rows = conn.execute(
        sa.text(
            """
            SELECT con.conname, con.confdeltype
            FROM pg_constraint con
            JOIN pg_class rel ON rel.oid = con.conrelid
            JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
            JOIN pg_class ref ON ref.oid = con.confrelid
            JOIN pg_attribute att
              ON att.attrelid = rel.oid AND att.attname = :column
            WHERE con.contype = 'f'
              AND nsp.nspname = current_schema()
              AND rel.relname = :table
              AND ref.relname = :referenced
              AND con.conkey = ARRAY[att.attnum]::int2[]
            """
        ),
        {"table": table, "column": column, "referenced": referenced},
    ).all()
    if len(rows) != 1:
        raise RuntimeError(
            f"Expected one foreign key {table}.{column} -> {referenced}, "
            f"found {len(rows)}. Nothing was changed."
        )
    name, code = rows[0]
    return name, _RULE_CODES[code]


def _counts(conn) -> dict[str, int]:
    return {
        table: conn.execute(sa.text(f'SELECT count(*) FROM "{table}"')).scalar_one()
        for table in COUNTED_TABLES
    }


def _check_rules(conn, which: int, revision_name: str) -> list[str]:
    """Confirm every FK has its expected rule; return the names in FK_CHANGES order."""
    names = []
    for change in FK_CHANGES:
        table, column, referenced = change[:3]
        expected = change[which]
        name, rule = _foreign_key(conn, table, column, referenced)
        if rule != expected:
            raise RuntimeError(
                f"Cannot {revision_name}: {table}.{column} is ON DELETE {rule}, "
                f"expected {expected}. Nothing was changed."
            )
        names.append(name)
    return names


def _replace_foreign_keys(names: list[str], which: int) -> None:
    for name, change in zip(names, FK_CHANGES, strict=True):
        table, column, referenced = change[:3]
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(
            name, table, referenced, [column], ["id"], ondelete=change[which]
        )


def upgrade() -> None:
    conn = op.get_bind()

    # Pre-checks: nothing is altered unless every FK is exactly as expected.
    names = _check_rules(conn, 3, "upgrade d9e4b7a2c6f8")
    if conn.execute(
        sa.text('SELECT count(*) FROM "user" WHERE password_hash IS NULL')
    ).scalar_one():
        raise RuntimeError(
            "Cannot upgrade d9e4b7a2c6f8: an account has no password hash. "
            "Nothing was changed."
        )
    before = _counts(conn)

    op.add_column(
        "user", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.alter_column(
        "user", "password_hash", existing_type=sa.String(255), nullable=True
    )
    op.create_check_constraint(CHECK_NAME, "user", CHECK_SQL)
    _replace_foreign_keys(names, 4)

    # Post-checks inside the same transaction: any mismatch rolls it all back.
    _check_rules(conn, 4, "verify upgrade d9e4b7a2c6f8")
    after = _counts(conn)
    if after != before:
        raise RuntimeError(
            f"Row counts changed during upgrade ({before} -> {after}). Rolled back."
        )


def downgrade() -> None:
    conn = op.get_bind()

    deleted = conn.execute(
        sa.text(
            'SELECT count(*) FROM "user" '
            "WHERE deleted_at IS NOT NULL OR password_hash IS NULL"
        )
    ).scalar_one()
    if deleted:
        raise RuntimeError(
            f"Cannot downgrade d9e4b7a2c6f8: {deleted} deleted account(s) exist. "
            "The previous schema would delete their history (CASCADE) or cannot "
            "store an account without a password. Nothing was changed."
        )
    names = _check_rules(conn, 4, "downgrade d9e4b7a2c6f8")
    before = _counts(conn)

    _replace_foreign_keys(names, 3)
    op.drop_constraint(CHECK_NAME, "user", type_="check")
    op.alter_column(
        "user", "password_hash", existing_type=sa.String(255), nullable=False
    )
    op.drop_column("user", "deleted_at")

    _check_rules(conn, 3, "verify downgrade d9e4b7a2c6f8")
    after = _counts(conn)
    if after != before:
        raise RuntimeError(
            f"Row counts changed during downgrade ({before} -> {after}). Rolled back."
        )
