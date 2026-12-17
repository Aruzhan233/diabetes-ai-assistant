"""add consent and age fields for DIP-24

Revision ID: d24c8f1a6b02
Revises: 7bc852a31982
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d24c8f1a6b02"
down_revision: str | Sequence[str] | None = "7bc852a31982"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "patient_profile", sa.Column("date_of_birth", sa.Date(), nullable=True)
    )
    op.add_column(
        "care_link",
        sa.Column(
            "legal_representative_consent",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.alter_column("care_link", "legal_representative_consent", server_default=None)


def downgrade() -> None:
    op.drop_column("care_link", "legal_representative_consent")
    op.drop_column("patient_profile", "date_of_birth")
