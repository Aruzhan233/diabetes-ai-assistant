"""add doctor verification status

Revision ID: a7f3c2d91b45
Revises: d24c8f1a6b02
Create Date: 2026-12-19

Adds user.doctor_verification_status. Every existing doctor is backfilled to
PENDING_VERIFICATION (all existing doctor accounts are test accounts), which
removes their patient-data access until an admin verifies them. Non-doctor
rows stay NULL. No rows are deleted.

Downgrade drops the constraint and column; only the status values are lost.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7f3c2d91b45"
down_revision: str | Sequence[str] | None = "d24c8f1a6b02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("doctor_verification_status", sa.String(length=30), nullable=True),
    )
    op.execute(
        "UPDATE \"user\" SET doctor_verification_status = 'PENDING_VERIFICATION' "
        "WHERE role = 'doctor'"
    )
    op.create_check_constraint(
        "ck_user_doctor_verification_status",
        "user",
        "(role = 'doctor' AND doctor_verification_status IS NOT NULL "
        "AND doctor_verification_status IN "
        "('PENDING_VERIFICATION', 'VERIFIED', 'REJECTED')) "
        "OR (role <> 'doctor' AND doctor_verification_status IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_user_doctor_verification_status", "user", type_="check")
    op.drop_column("user", "doctor_verification_status")
