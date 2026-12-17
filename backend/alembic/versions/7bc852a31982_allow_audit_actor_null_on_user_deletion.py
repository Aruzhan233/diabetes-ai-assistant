"""allow audit actor null on user deletion

Revision ID: 7bc852a31982
Revises: c4d9a7e21f30
Create Date: 2026-12-17 13:27:14.889633

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7bc852a31982"
down_revision: str | Sequence[str] | None = "c4d9a7e21f30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allow audit actor references to be cleared when a user is deleted."""
    op.drop_constraint(
        "audit_log_actor_id_fkey",
        "audit_log",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "audit_log_actor_id_fkey",
        "audit_log",
        "user",
        ["actor_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_audit_log_mutation()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
                AND pg_trigger_depth() > 1
                AND OLD.actor_id IS NOT NULL
                AND NEW.actor_id IS NULL
                AND (to_jsonb(NEW) - 'actor_id')
                    IS NOT DISTINCT FROM (to_jsonb(OLD) - 'actor_id')
                AND NOT EXISTS (
                    SELECT 1
                    FROM "user" AS referenced_user
                    WHERE referenced_user.id = OLD.actor_id
                )
            THEN
                RETURN NEW;
            END IF;

            RAISE EXCEPTION
                'audit_log is append-only; % is not allowed', TG_OP
                USING ERRCODE = '55000';
        END;
        $$ LANGUAGE plpgsql
        """
    )


def downgrade() -> None:
    """Restore strict append-only and RESTRICT behavior."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_audit_log_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION
                'audit_log is append-only; % is not allowed', TG_OP
                USING ERRCODE = '55000';
        END;
        $$ LANGUAGE plpgsql
        """
    )

    op.drop_constraint(
        "audit_log_actor_id_fkey",
        "audit_log",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "audit_log_actor_id_fkey",
        "audit_log",
        "user",
        ["actor_id"],
        ["id"],
        ondelete="RESTRICT",
    )
