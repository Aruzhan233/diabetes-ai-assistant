"""patient data references patient_profile (Stage 3)

Revision ID: c5f1a9e2d7b3
Revises: b3e8d5f0c1a7
Create Date: 2026-12-20

Moves the ownership key of six tables from the patient's user id to the
patient's PatientProfile id:

    glucose_reading.patient_id  -> glucose_reading.profile_id
    log_entry.patient_id        -> log_entry.profile_id
    risk_prediction.patient_id  -> risk_prediction.profile_id
    care_link.patient_id        -> care_link.profile_id   (member_id unchanged)
    invite_code.patient_id      -> invite_code.profile_id
    reminder.user_id            -> reminder.profile_id

Mapping: each row gets the id of the profile whose user_id equals the row's
old value. patient_profile.user_id is unique, so every row maps to exactly one
profile; no row is merged, split or deleted. Profiles migrated by
b3e8d5f0c1a7 have id == user_id, but the mapping is done through the join and
is also correct for profiles whose id differs.

The new foreign keys reference patient_profile.id ON DELETE CASCADE, which
keeps today's account-deletion behaviour (user -> profile -> rows) until
Stage 4. Uniqueness rules move to the new column:
uq_glucose_reading_profile_client (profile_id, client_uuid) and
uq_care_link_profile_member (profile_id, member_id).

Not touched: audit_log (rows and append-only trigger), alert and
alert_delivery (alert.reading_id still references glucose_reading.id),
care_link.member_id, patient_profile, user.

Upgrade refuses, before changing anything, if any row has no profile owned by
its user or a referenced profile's owner is missing or is not a patient.
After the move it verifies that every row maps to the profile of its old
owner and that row counts and alert links are unchanged.

Downgrade restores the original columns, constraints and index names from
patient_profile.user_id. It refuses, without changing anything, if any row
belongs to a profile that has no user_id, because that row cannot be mapped
back to a user id.

The whole migration runs in one transaction (PostgreSQL transactional DDL):
any failure leaves the schema and data as they were.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import sqlalchemy as sa
from alembic import op

revision: str = "c5f1a9e2d7b3"
down_revision: str | Sequence[str] | None = "b3e8d5f0c1a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


@dataclass(frozen=True)
class Move:
    table: str
    old_column: str
    old_unique: str | None = None
    new_unique: str | None = None
    unique_with: str | None = None  # second column of the unique constraint

    @property
    def old_fk(self) -> str:
        return f"{self.table}_{self.old_column}_fkey"

    @property
    def old_index(self) -> str:
        return f"ix_{self.table}_{self.old_column}"

    @property
    def new_fk(self) -> str:
        return f"{self.table}_profile_id_fkey"

    @property
    def new_index(self) -> str:
        return f"ix_{self.table}_profile_id"


MOVES = (
    Move(
        "glucose_reading",
        "patient_id",
        old_unique="uq_glucose_reading_patient_client",
        new_unique="uq_glucose_reading_profile_client",
        unique_with="client_uuid",
    ),
    Move("log_entry", "patient_id"),
    Move("risk_prediction", "patient_id"),
    Move(
        "care_link",
        "patient_id",
        old_unique="uq_care_link_patient_member",
        new_unique="uq_care_link_profile_member",
        unique_with="member_id",
    ),
    Move("invite_code", "patient_id"),
    Move("reminder", "user_id"),
)


def _scalar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar_one()


def _row_counts() -> dict[str, int]:
    counts = {m.table: _scalar(f"SELECT count(*) FROM {m.table}") for m in MOVES}
    counts["alert"] = _scalar("SELECT count(*) FROM alert")
    counts["alert_with_reading"] = _scalar(
        "SELECT count(*) FROM alert a JOIN glucose_reading g ON g.id = a.reading_id"
    )
    return counts


def _refuse(direction: str, problems: list[str]) -> None:
    if problems:
        raise RuntimeError(
            f"Cannot {direction} c5f1a9e2d7b3: "
            + "; ".join(problems)
            + ". Nothing was changed."
        )


def upgrade() -> None:
    problems = []
    for m in MOVES:
        orphans = _scalar(
            f"SELECT count(*) FROM {m.table} t WHERE NOT EXISTS "
            f"(SELECT 1 FROM patient_profile p WHERE p.user_id = t.{m.old_column})"
        )
        if orphans:
            problems.append(
                f"{orphans} {m.table} row(s) whose {m.old_column} has no patient profile"
            )
    bad_owners = _scalar(
        'SELECT count(*) FROM patient_profile p LEFT JOIN "user" u ON u.id = p.user_id '
        "WHERE p.user_id IS NOT NULL AND (u.id IS NULL OR u.role <> 'patient')"
    )
    if bad_owners:
        problems.append(
            f"{bad_owners} profile(s) whose owner is missing or is not a patient"
        )
    _refuse("upgrade", problems)

    before = _row_counts()

    for m in MOVES:
        op.add_column(m.table, sa.Column("profile_id", sa.Uuid(), nullable=True))
        op.execute(
            f"UPDATE {m.table} AS t SET profile_id = p.id FROM patient_profile p "
            f"WHERE p.user_id = t.{m.old_column}"
        )
        mapped = _scalar(
            f"SELECT count(*) FROM {m.table} t JOIN patient_profile p "
            f"ON p.id = t.profile_id WHERE p.user_id = t.{m.old_column}"
        )
        if mapped != before[m.table]:
            raise RuntimeError(
                f"{m.table}: {mapped} of {before[m.table]} rows mapped to the "
                "profile of their old owner. Nothing was changed."
            )
        op.alter_column(m.table, "profile_id", existing_type=sa.Uuid(), nullable=False)
        op.create_foreign_key(
            m.new_fk,
            m.table,
            "patient_profile",
            ["profile_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(m.new_index, m.table, ["profile_id"])
        if m.new_unique:
            op.create_unique_constraint(
                m.new_unique, m.table, ["profile_id", m.unique_with]
            )
            op.drop_constraint(m.old_unique, m.table, type_="unique")
        op.drop_constraint(m.old_fk, m.table, type_="foreignkey")
        op.drop_index(m.old_index, table_name=m.table)
        op.drop_column(m.table, m.old_column)

    after = _row_counts()
    if after != before:
        raise RuntimeError(
            f"Row counts changed during upgrade ({before} -> {after}). "
            "Nothing was changed."
        )


def downgrade() -> None:
    problems = []
    for m in MOVES:
        unmappable = _scalar(
            f"SELECT count(*) FROM {m.table} t JOIN patient_profile p "
            "ON p.id = t.profile_id WHERE p.user_id IS NULL"
        )
        if unmappable:
            problems.append(
                f"{unmappable} {m.table} row(s) belong to a profile without a "
                "user account and cannot be mapped back to a user id"
            )
    _refuse("downgrade", problems)

    before = _row_counts()

    for m in MOVES:
        op.add_column(m.table, sa.Column(m.old_column, sa.Uuid(), nullable=True))
        op.execute(
            f"UPDATE {m.table} AS t SET {m.old_column} = p.user_id "
            "FROM patient_profile p WHERE p.id = t.profile_id"
        )
        mapped = _scalar(
            f"SELECT count(*) FROM {m.table} t JOIN patient_profile p "
            f"ON p.id = t.profile_id WHERE p.user_id = t.{m.old_column}"
        )
        if mapped != before[m.table]:
            raise RuntimeError(
                f"{m.table}: {mapped} of {before[m.table]} rows mapped back to a "
                "user id. Nothing was changed."
            )
        op.alter_column(m.table, m.old_column, existing_type=sa.Uuid(), nullable=False)
        op.create_foreign_key(
            m.old_fk, m.table, "user", [m.old_column], ["id"], ondelete="CASCADE"
        )
        op.create_index(m.old_index, m.table, [m.old_column])
        if m.old_unique:
            op.create_unique_constraint(
                m.old_unique, m.table, [m.old_column, m.unique_with]
            )
            op.drop_constraint(m.new_unique, m.table, type_="unique")
        op.drop_constraint(m.new_fk, m.table, type_="foreignkey")
        op.drop_index(m.new_index, table_name=m.table)
        op.drop_column(m.table, "profile_id")

    after = _row_counts()
    if after != before:
        raise RuntimeError(
            f"Row counts changed during downgrade ({before} -> {after}). "
            "Nothing was changed."
        )
