"""log_entry.details becomes JSONB (DIP-25, Phase 4).

Revision ID: b6d2f8a1c9e4
Revises: a4c7e9b2d1f5
Create Date: 2026-12-21

What it changes:

* log_entry.details: JSON -> JSONB (``USING details::jsonb``). The column now
  holds the category-specific fields of meals, insulin, activity, symptoms and
  medication, validated per kind by the API. JSONB matches
  glucose_reading.context and the revision snapshots, supports equality and
  indexing, and keeps one canonical form of each value.

Every existing value is kept: each JSON document is converted to the same
JSONB document (NULL stays NULL; a stored JSON null stays a JSON null). JSONB
does not keep insignificant whitespace, key order or duplicate keys (the last
duplicate wins); the content of the data does not change.

Nothing else is touched: the kind check, author and soft-delete columns,
indexes and every other table stay as they are. ``at`` keeps NOT NULL without
a server default; the API requires the client to send it.

Downgrade converts the column back to JSON (``USING details::json``); it never
loses data, only JSONB's normalised formatting remains.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b6d2f8a1c9e4"
down_revision: str | Sequence[str] | None = "a4c7e9b2d1f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "log_entry",
        "details",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        existing_nullable=True,
        postgresql_using="details::jsonb",
    )


def downgrade() -> None:
    op.alter_column(
        "log_entry",
        "details",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        existing_nullable=True,
        postgresql_using="details::json",
    )
