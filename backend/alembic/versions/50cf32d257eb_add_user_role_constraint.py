"""add user role constraint

Revision ID: 50cf32d257eb
Revises: e1996ef42d20
Create Date: 2026-12-16 18:43:17.237101

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "50cf32d257eb"
down_revision: str | Sequence[str] | None = "e1996ef42d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_user_role",
        "user",
        "role IN ('patient', 'parent', 'doctor', 'admin')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_user_role",
        "user",
        type_="check",
    )
