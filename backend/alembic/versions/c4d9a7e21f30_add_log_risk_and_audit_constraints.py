"""add log and risk value checks and append-only audit log

Revision ID: c4d9a7e21f30
Revises: 8a1b09912fb8
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c4d9a7e21f30"
down_revision: str | Sequence[str] | None = "8a1b09912fb8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Validate log entry kinds.
    op.create_check_constraint(
        "ck_log_entry_kind",
        "log_entry",
        "kind IN ('meal', 'insulin', 'medication', 'activity', 'symptom')",
    )

    # Validate risk prediction levels.
    op.create_check_constraint(
        "ck_risk_prediction_level",
        "risk_prediction",
        "risk_level IN ('low', 'medium', 'high', 'not_enough_data')",
    )

    # Probability must be between 0 and 1, or NULL.
    op.create_check_constraint(
        "ck_risk_prediction_probability",
        "risk_prediction",
        "probability IS NULL OR (probability >= 0 AND probability <= 1)",
    )

    # Preserve audit actor references when users are deleted.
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

    # Create append-only protection.
    op.execute(
        """
        CREATE FUNCTION reject_audit_log_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION
                'audit_log is append-only; % is not allowed', TG_OP
                USING ERRCODE = '55000';
        END;
        $$ LANGUAGE plpgsql
        """
    )

    op.execute(
        """
        CREATE TRIGGER trg_audit_log_append_only
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW
        EXECUTE FUNCTION reject_audit_log_mutation()
        """
    )


def downgrade() -> None:
    # Remove append-only protection.
    op.execute("DROP TRIGGER trg_audit_log_append_only ON audit_log")

    op.execute("DROP FUNCTION reject_audit_log_mutation()")

    # Restore the original foreign key behavior.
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

    # Remove added checks.
    op.drop_constraint(
        "ck_risk_prediction_probability",
        "risk_prediction",
        type_="check",
    )

    op.drop_constraint(
        "ck_risk_prediction_level",
        "risk_prediction",
        type_="check",
    )

    op.drop_constraint(
        "ck_log_entry_kind",
        "log_entry",
        type_="check",
    )
