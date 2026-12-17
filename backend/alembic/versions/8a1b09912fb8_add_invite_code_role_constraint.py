"""add invite code role constraint

Revision ID: 8a1b09912fb8
Revises: 50cf32d257eb
Create Date: 2026-12-16 18:50:02.918959

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8a1b09912fb8"
down_revision: str | Sequence[str] | None = "50cf32d257eb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_invite_code_for_role",
        "invite_code",
        "for_role IN ('parent', 'doctor')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_invite_code_for_role",
        "invite_code",
        type_="check",
    )
