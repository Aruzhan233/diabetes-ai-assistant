"""Patient account claiming: profile_claim_code (Stage 6).

Revision ID: f2b8d4e6a1c3
Revises: e7a3c9d2b5f1
Create Date: 2026-12-20

What it changes (one new table, no existing row or object is touched):

* profile_claim_code: one-time codes a parent issues so a child can register
  their own account and claim the existing PatientProfile. Only the SHA-256
  hash of a code is stored (code_hash, unique).
    - profile_id   -> patient_profile.id  ON DELETE RESTRICT
    - issued_by_id -> user.id             ON DELETE RESTRICT
    - used_by_id   -> user.id             ON DELETE RESTRICT (nullable)
* ck_profile_claim_code_used_pair: used_at and used_by_id are both set or both
  NULL.
* ck_profile_claim_code_not_used_and_revoked: a code is never both used and
  revoked.
* uq_profile_claim_code_one_active: partial unique index, at most one unused
  and unrevoked code per profile.

Downgrade drops the table. It refuses, and changes nothing, if any code has
been used: those rows are the record of who claimed which profile.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2b8d4e6a1c3"
down_revision: str | Sequence[str] | None = "e7a3c9d2b5f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "profile_claim_code"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("issued_by_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by_id", sa.Uuid(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(used_at IS NULL) = (used_by_id IS NULL)",
            name="ck_profile_claim_code_used_pair",
        ),
        sa.CheckConstraint(
            "used_at IS NULL OR revoked_at IS NULL",
            name="ck_profile_claim_code_not_used_and_revoked",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"], ["patient_profile.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["issued_by_id"], ["user.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["used_by_id"], ["user.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_hash"),
    )
    op.create_index(
        op.f("ix_profile_claim_code_profile_id"), TABLE, ["profile_id"], unique=False
    )
    op.create_index(
        op.f("ix_profile_claim_code_issued_by_id"),
        TABLE,
        ["issued_by_id"],
        unique=False,
    )
    op.create_index(
        "uq_profile_claim_code_one_active",
        TABLE,
        ["profile_id"],
        unique=True,
        postgresql_where=sa.text("used_at IS NULL AND revoked_at IS NULL"),
    )


def downgrade() -> None:
    used = op.get_bind().scalar(
        sa.text(f"SELECT count(*) FROM {TABLE} WHERE used_at IS NOT NULL")
    )
    if used:
        raise RuntimeError(
            f"Refusing to downgrade: {used} claim code(s) have been used and "
            "record who claimed which profile. Nothing was changed."
        )
    op.drop_index("uq_profile_claim_code_one_active", table_name=TABLE)
    op.drop_index(op.f("ix_profile_claim_code_issued_by_id"), table_name=TABLE)
    op.drop_index(op.f("ix_profile_claim_code_profile_id"), table_name=TABLE)
    op.drop_table(TABLE)
