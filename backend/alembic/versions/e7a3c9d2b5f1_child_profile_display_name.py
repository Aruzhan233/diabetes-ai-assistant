"""Child profiles: optional display name (Stage 5).

Revision ID: e7a3c9d2b5f1
Revises: d9e4b7a2c6f8
Create Date: 2026-12-20

What it changes (schema only, no row is rewritten):

* patient_profile.display_name (new, nullable, at most 50 characters): an
  optional label a parent gives a child's profile so linked parents can tell
  several children apart (decision D2).
* check constraint ck_patient_profile_display_name_not_blank: a display name is
  either NULL or contains at least one non-space character.

Every existing row gets display_name NULL. No other table, constraint, foreign
key or trigger is touched.

Reversible while no profile has a display name. The downgrade refuses, and
changes nothing, if any profile has one: dropping the column would silently
lose names parents entered.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a3c9d2b5f1"
down_revision: str | Sequence[str] | None = "d9e4b7a2c6f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_NAME = "ck_patient_profile_display_name_not_blank"


def upgrade() -> None:
    op.add_column(
        "patient_profile",
        sa.Column("display_name", sa.String(length=50), nullable=True),
    )
    op.create_check_constraint(
        CHECK_NAME,
        "patient_profile",
        "display_name IS NULL OR length(btrim(display_name)) > 0",
    )


def downgrade() -> None:
    named = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM patient_profile WHERE display_name IS NOT NULL")
    )
    if named:
        raise RuntimeError(
            f"Refusing to downgrade: {named} patient profile(s) have a display "
            "name that the previous schema cannot store. Nothing was changed."
        )
    op.drop_constraint(CHECK_NAME, "patient_profile", type_="check")
    op.drop_column("patient_profile", "display_name")
