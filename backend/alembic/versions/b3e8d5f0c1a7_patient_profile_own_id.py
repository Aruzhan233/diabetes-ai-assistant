"""give patient_profile its own id (Stage 1, migration A)

Revision ID: b3e8d5f0c1a7
Revises: a7f3c2d91b45
Create Date: 2026-12-19

patient_profile used user_id as its primary key, so a profile could not exist
without a login account. This migration gives it an independent identity:

- adds patient_profile.id (UUID) and fills it with the row's current user_id,
  so every existing profile keeps the identifier it already had and every
  patient_id stored elsewhere (readings, links, invites, audit targets) still
  matches it. New profiles get random ids; code must not assume
  id == user_id;
- makes id the primary key (constraint name patient_profile_pkey is kept);
- makes user_id nullable and unique (uq_patient_profile_user_id): one profile
  per account, any number of profiles without one;
- adds created_by_id -> user.id ON DELETE SET NULL (+ index), backfilled with
  user_id because every existing profile was created by its own patient at
  registration.

Behaviour is unchanged in this stage: user_id keeps ON DELETE CASCADE, and no
other table references patient_profile yet. No rows are deleted or rewritten
apart from filling the two new columns.

Downgrade restores user_id as the primary key and drops id and created_by_id.
It refuses (raises) if any profile has no user_id, because such a profile
cannot be keyed by user_id; nothing is deleted to make it fit. The id values
of profiles created after the upgrade are discarded by a downgrade; nothing
references them in this stage.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3e8d5f0c1a7"
down_revision: str | Sequence[str] | None = "a7f3c2d91b45"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("patient_profile", sa.Column("id", sa.Uuid(), nullable=True))
    op.execute("UPDATE patient_profile SET id = user_id")
    op.alter_column("patient_profile", "id", existing_type=sa.Uuid(), nullable=False)

    op.drop_constraint("patient_profile_pkey", "patient_profile", type_="primary")
    op.create_primary_key("patient_profile_pkey", "patient_profile", ["id"])

    op.alter_column(
        "patient_profile", "user_id", existing_type=sa.Uuid(), nullable=True
    )
    op.create_unique_constraint(
        "uq_patient_profile_user_id", "patient_profile", ["user_id"]
    )

    op.add_column(
        "patient_profile", sa.Column("created_by_id", sa.Uuid(), nullable=True)
    )
    op.execute("UPDATE patient_profile SET created_by_id = user_id")
    op.create_foreign_key(
        "patient_profile_created_by_id_fkey",
        "patient_profile",
        "user",
        ["created_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_patient_profile_created_by_id",
        "patient_profile",
        ["created_by_id"],
    )


def downgrade() -> None:
    orphaned = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM patient_profile WHERE user_id IS NULL"))
        .scalar_one()
    )
    if orphaned:
        raise RuntimeError(
            f"Cannot downgrade: {orphaned} patient_profile row(s) have no user_id "
            "and cannot be keyed by user_id. Nothing was changed."
        )

    op.drop_index("ix_patient_profile_created_by_id", table_name="patient_profile")
    op.drop_constraint(
        "patient_profile_created_by_id_fkey", "patient_profile", type_="foreignkey"
    )
    op.drop_column("patient_profile", "created_by_id")

    op.drop_constraint("uq_patient_profile_user_id", "patient_profile", type_="unique")
    op.alter_column(
        "patient_profile", "user_id", existing_type=sa.Uuid(), nullable=False
    )

    op.drop_constraint("patient_profile_pkey", "patient_profile", type_="primary")
    op.create_primary_key("patient_profile_pkey", "patient_profile", ["user_id"])
    op.drop_column("patient_profile", "id")
