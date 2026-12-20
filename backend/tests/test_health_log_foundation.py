"""DIP-25 Phase 1: health-log metadata, soft delete and revision history.

Covers the database layer only (no API yet):

* created_by_id, updated_at, deleted_at and deleted_by_id on glucose_reading
  and log_entry, their foreign keys and the soft-delete pair check;
* health_record_revision: inserts for both record types, its checks, and the
  append-only trigger;
* migration a4c7e9b2d1f5: upgrade keeps existing rows (author stays NULL),
  downgrade refuses when it would lose data, and the migrated schema matches
  the models.

Every test uses a private schema in TEST_DATABASE_URL that is dropped after
the test. No other database is touched.
"""

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import app.models  # noqa: F401
import pytest
import test_database_constraints as tdc
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.core.database import Base
from app.models import (
    GlucoseReading,
    HealthRecordRevision,
    LogEntry,
    PatientProfile,
    User,
)
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

db_session = tdc.db_session
make_user = tdc.make_user

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "a4c7e9b2d1f5_health_log_metadata_and_revisions.py"
)
RECORD_MODELS = [GlucoseReading, LogEntry]


def _profile(db: Session) -> tuple[User, PatientProfile]:
    owner = make_user(db)
    profile = PatientProfile(user_id=owner.id, created_by_id=owner.id)
    db.add(profile)
    db.flush()
    return owner, profile


def _record(model, profile_id, **fields):
    if model is GlucoseReading:
        return GlucoseReading(
            profile_id=profile_id,
            client_uuid=uuid.uuid4(),
            value_mmol=Decimal("5.50"),
            measured_at=datetime.now(UTC),
            **fields,
        )
    return LogEntry(profile_id=profile_id, kind="meal", **fields)


def _revision(record, actor, **fields) -> HealthRecordRevision:
    """A valid "create" revision of ``record`` by ``actor``; ``fields`` override."""
    values = {
        "record_type": record.__tablename__,
        "record_id": record.id,
        "profile_id": record.profile_id,
        "operation": "create",
        "actor_id": actor,
        "after": {"id": str(record.id)},
    }
    values.update(fields)
    return HealthRecordRevision(**values)


def _savepoint_raises(db: Session, error, match: str, change) -> None:
    """Apply ``change(db)`` in a savepoint; flushing it must fail with ``match``.

    The change is made after the savepoint starts, because starting a
    savepoint flushes pending objects.
    """
    savepoint = db.begin_nested()
    with pytest.raises(error, match=match):
        change(db)
        db.flush()
    savepoint.rollback()


def _delete_rule(db: Session, constraint: str) -> str:
    return db.scalar(
        text(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conname = :name AND connamespace = current_schema()::regnamespace"
        ),
        {"name": constraint},
    )


# --- Record metadata ---------------------------------------------------------


@pytest.mark.parametrize("model", RECORD_MODELS, ids=lambda m: m.__tablename__)
def test_metadata_columns_and_user_foreign_keys(db_session: Session, model):
    table = model.__tablename__
    columns = {
        column["name"]: column
        for column in inspect(db_session.connection()).get_columns(table)
    }
    assert columns["created_by_id"]["nullable"] is True
    assert columns["updated_at"]["nullable"] is False
    assert columns["deleted_at"]["nullable"] is True
    assert columns["deleted_by_id"]["nullable"] is True
    # RESTRICT ('r'): an author can never be hard-deleted away.
    assert _delete_rule(db_session, f"{table}_created_by_id_fkey") == "r"
    assert _delete_rule(db_session, f"{table}_deleted_by_id_fkey") == "r"


@pytest.mark.parametrize("model", RECORD_MODELS, ids=lambda m: m.__tablename__)
def test_a_record_without_an_author_stays_valid(db_session: Session, model):
    # Rows created before DIP-25 have no known author and keep NULL.
    _, profile = _profile(db_session)
    record = _record(model, profile.id)
    db_session.add(record)
    db_session.flush()
    db_session.refresh(record)

    assert record.created_by_id is None
    assert record.deleted_at is None and record.deleted_by_id is None
    assert record.updated_at is not None


@pytest.mark.parametrize("model", RECORD_MODELS, ids=lambda m: m.__tablename__)
def test_author_and_soft_delete_metadata_are_stored(db_session: Session, model):
    owner, profile = _profile(db_session)
    parent = make_user(db_session, role="parent")
    record = _record(model, profile.id, created_by_id=parent.id)
    db_session.add(record)
    db_session.flush()
    created_updated_at = record.updated_at

    deleted_at = datetime.now(UTC) + timedelta(seconds=1)
    record.deleted_at = deleted_at
    record.deleted_by_id = owner.id
    db_session.flush()
    db_session.expire_all()

    stored = db_session.get(model, record.id)
    assert stored.created_by_id == parent.id
    assert stored.deleted_at == deleted_at
    assert stored.deleted_by_id == owner.id
    assert stored.updated_at > created_updated_at
    # Soft delete: the row is still there.
    assert db_session.scalar(select(model.id).where(model.id == record.id))


@pytest.mark.parametrize("model", RECORD_MODELS, ids=lambda m: m.__tablename__)
@pytest.mark.parametrize("missing", ["deleted_at", "deleted_by_id"])
def test_soft_delete_needs_both_time_and_actor(db_session: Session, model, missing):
    owner, profile = _profile(db_session)
    fields = {"deleted_at": datetime.now(UTC), "deleted_by_id": owner.id}
    fields.pop(missing)

    _savepoint_raises(
        db_session,
        IntegrityError,
        f"ck_{model.__tablename__}_deleted_pair",
        lambda db: db.add(_record(model, profile.id, **fields)),
    )


@pytest.mark.parametrize("model", RECORD_MODELS, ids=lambda m: m.__tablename__)
@pytest.mark.parametrize("column", ["created_by_id", "deleted_by_id"])
def test_author_columns_require_an_existing_user(db_session: Session, model, column):
    _, profile = _profile(db_session)
    fields = {column: uuid.uuid4()}
    if column == "deleted_by_id":
        fields["deleted_at"] = datetime.now(UTC)

    _savepoint_raises(
        db_session,
        IntegrityError,
        f"{model.__tablename__}_{column}_fkey",
        lambda db: db.add(_record(model, profile.id, **fields)),
    )


@pytest.mark.parametrize("model", RECORD_MODELS, ids=lambda m: m.__tablename__)
def test_hard_deleting_an_author_is_refused(db_session: Session, model):
    _, profile = _profile(db_session)
    parent = make_user(db_session, role="parent")
    db_session.add(_record(model, profile.id, created_by_id=parent.id))
    db_session.flush()

    savepoint = db_session.begin_nested()
    db_session.delete(parent)
    with pytest.raises(IntegrityError, match=f"{model.__tablename__}_created_by_id"):
        db_session.flush()
    savepoint.rollback()


def test_existing_glucose_rules_are_unchanged(db_session: Session):
    _, profile = _profile(db_session)
    client_uuid = uuid.uuid4()
    first = _record(GlucoseReading, profile.id)
    first.client_uuid = client_uuid
    db_session.add(first)
    db_session.flush()
    assert first.level is None

    duplicate = _record(GlucoseReading, profile.id)
    duplicate.client_uuid = client_uuid
    _savepoint_raises(
        db_session,
        IntegrityError,
        "uq_glucose_reading_profile_client",
        lambda db: db.add(duplicate),
    )

    out_of_range = _record(GlucoseReading, profile.id)
    out_of_range.value_mmol = Decimal("33.40")
    _savepoint_raises(
        db_session,
        IntegrityError,
        "ck_glucose_reading_valid_value",
        lambda db: db.add(out_of_range),
    )

    # alert.reading_id keeps its original ON DELETE CASCADE ('c'); DIP-25 does
    # not alter alert relationships. Readings are only ever soft-deleted.
    assert _delete_rule(db_session, "alert_reading_id_fkey") == "c"


# --- Revision history --------------------------------------------------------


@pytest.mark.parametrize("model", RECORD_MODELS, ids=lambda m: m.__tablename__)
def test_revisions_store_snapshots_for_each_record_type(db_session: Session, model):
    owner, profile = _profile(db_session)
    record = _record(model, profile.id, created_by_id=owner.id)
    db_session.add(record)
    db_session.flush()

    created = {"id": str(record.id), "note": "first", "nested": {"tags": ["a"]}}
    updated = {"id": str(record.id), "note": "second", "nested": {"tags": ["b"]}}
    deleted = {**updated, "deleted_at": datetime.now(UTC).isoformat()}
    db_session.add_all(
        [
            _revision(record, owner.id, after=created),
            _revision(
                record, owner.id, operation="update", before=created, after=updated
            ),
            _revision(
                record, owner.id, operation="delete", before=updated, after=deleted
            ),
        ]
    )
    db_session.flush()
    db_session.expire_all()

    rows = db_session.scalars(
        select(HealthRecordRevision)
        .where(HealthRecordRevision.record_id == record.id)
        .order_by(HealthRecordRevision.at)
    ).all()
    assert [row.operation for row in rows] == ["create", "update", "delete"]
    assert {row.record_type for row in rows} == {model.__tablename__}
    assert all(
        row.profile_id == profile.id and row.actor_id == owner.id for row in rows
    )
    assert rows[0].before is None and rows[0].after == created
    assert rows[1].before == created and rows[1].after == updated
    assert rows[2].before == updated and rows[2].after == deleted
    assert all(row.at is not None for row in rows)
    assert (
        db_session.scalar(
            text(
                "SELECT pg_typeof(after)::text FROM health_record_revision "
                "WHERE id = :id"
            ),
            {"id": rows[0].id},
        )
        == "jsonb"
    )


def test_an_explicit_none_before_is_stored_as_sql_null(db_session: Session):
    # Python None must reach the database as SQL NULL, not as JSON null,
    # otherwise a "create" revision would fail its snapshot checks.
    owner, profile = _profile(db_session)
    record = _record(GlucoseReading, profile.id)
    db_session.add(record)
    db_session.flush()
    revision = _revision(record, owner.id, before=None)
    db_session.add(revision)
    db_session.flush()

    assert db_session.scalar(
        text("SELECT before IS NULL FROM health_record_revision WHERE id = :id"),
        {"id": revision.id},
    )


@pytest.mark.parametrize(
    ("fields", "constraint"),
    [
        ({"record_type": "risk_prediction"}, "ck_health_record_revision_record_type"),
        ({"operation": "purge"}, "ck_health_record_revision_operation"),
        ({"before": {"id": "x"}}, "ck_health_record_revision_snapshots"),
        ({"operation": "update"}, "ck_health_record_revision_snapshots"),
        (
            {"operation": "delete", "before": {"id": "x"}, "after": None},
            "after",
        ),
        ({"after": ["not", "an", "object"]}, "ck_health_record_revision_snapshot"),
        (
            {"operation": "update", "before": "text", "after": {"id": "x"}},
            "ck_health_record_revision_snapshot_objects",
        ),
    ],
    ids=[
        "record-type",
        "operation",
        "create-with-before",
        "update-without-before",
        "delete-without-after",
        "after-not-object",
        "before-not-object",
    ],
)
def test_revision_checks_reject_invalid_rows(db_session: Session, fields, constraint):
    owner, profile = _profile(db_session)
    record = _record(GlucoseReading, profile.id)
    db_session.add(record)
    db_session.flush()

    _savepoint_raises(
        db_session,
        IntegrityError,
        constraint,
        lambda db: db.add(_revision(record, owner.id, **fields)),
    )


@pytest.mark.parametrize("column", ["actor_id", "profile_id"])
def test_revision_references_must_exist(db_session: Session, column):
    owner, profile = _profile(db_session)
    record = _record(GlucoseReading, profile.id)
    db_session.add(record)
    db_session.flush()

    _savepoint_raises(
        db_session,
        IntegrityError,
        f"health_record_revision_{column}_fkey",
        lambda db: db.add(_revision(record, owner.id, **{column: uuid.uuid4()})),
    )
    assert _delete_rule(db_session, f"health_record_revision_{column}_fkey") == "r"


def test_revisions_are_append_only(db_session: Session):
    owner, profile = _profile(db_session)
    record = _record(LogEntry, profile.id)
    db_session.add(record)
    db_session.flush()
    revision = _revision(record, owner.id)
    db_session.add(revision)
    db_session.flush()

    for statement in (
        text(
            "UPDATE health_record_revision SET after = '{}'::jsonb WHERE id = :id"
        ).bindparams(id=revision.id),
        text("DELETE FROM health_record_revision WHERE id = :id").bindparams(
            id=revision.id
        ),
        text("DELETE FROM health_record_revision"),
    ):
        _savepoint_raises(
            db_session,
            DBAPIError,
            "append-only",
            lambda db, statement=statement: db.execute(statement),
        )

    # The ORM path is refused in the same way.
    def tamper(db: Session) -> None:
        revision.after = {"tampered": True}

    _savepoint_raises(db_session, DBAPIError, "append-only", tamper)
    db_session.expire_all()
    assert db_session.get(HealthRecordRevision, revision.id).after == {
        "id": str(record.id)
    }


def test_a_failed_change_leaves_no_revision(db_session: Session):
    # A record change and its revision share one transaction: if the change
    # fails, the revision is rolled back with it.
    owner, profile = _profile(db_session)
    record = _record(GlucoseReading, profile.id)
    db_session.add(record)
    db_session.flush()

    savepoint = db_session.begin_nested()
    record.deleted_at = datetime.now(UTC)  # deleted_by_id missing: invalid
    db_session.add(
        _revision(
            record,
            owner.id,
            operation="delete",
            before={"deleted_at": None},
            after={"deleted_at": "now"},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    savepoint.rollback()

    assert db_session.scalar(select(HealthRecordRevision.id)) is None
    assert db_session.get(GlucoseReading, record.id).deleted_at is None


# --- Migration a4c7e9b2d1f5 --------------------------------------------------


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "migration_a4c7e9b2d1f5", MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def migration_connection():
    """A connection whose default schema is a fresh, model-built schema.

    The schema is set as a connection option, so the dialect's default schema
    (used by reflection and Alembic's comparison) is the private schema.
    """
    schema = f"test_health_migration_{uuid.uuid4().hex}"
    admin = create_engine(tdc._test_database_url())
    with admin.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.commit()
    engine = create_engine(
        tdc._test_database_url(),
        connect_args={"options": f"-csearch_path={schema}"},
    )
    try:
        with engine.connect() as connection:
            Base.metadata.create_all(connection)
            connection.commit()
            yield connection
            connection.rollback()
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            connection.commit()
        admin.dispose()


def _run(connection, step: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, step)()


def _columns(connection, table: str) -> set[str]:
    return {column["name"] for column in inspect(connection).get_columns(table)}


def _function_definition(connection) -> str:
    """The trigger function's definition, whitespace-normalised."""
    definition = connection.scalar(
        text(
            "SELECT pg_get_functiondef("
            "'reject_health_record_revision_mutation'::regproc)"
        )
    )
    return " ".join(definition.split())


NEW_COLUMNS = {"created_by_id", "updated_at", "deleted_at", "deleted_by_id"}


def test_migration_keeps_existing_records_and_leaves_authors_unknown(
    migration_connection,
):
    connection = migration_connection
    model_function = _function_definition(connection)

    _run(connection, "downgrade")
    assert not inspect(connection).has_table("health_record_revision")
    for table in ("glucose_reading", "log_entry"):
        assert not NEW_COLUMNS & _columns(connection, table)

    # Rows as they exist in a database at f2b8d4e6a1c3.
    owner_id, profile_id = uuid.uuid4(), uuid.uuid4()
    created = datetime(2026, 11, 1, 8, 30, tzinfo=UTC)
    connection.execute(
        text(
            'INSERT INTO "user" (id, email, password_hash, role, language, created_at)'
            " VALUES (:id, :email, 'x', 'patient', 'ru', :at)"
        ),
        {"id": owner_id, "email": f"{owner_id}@example.test", "at": created},
    )
    connection.execute(
        text(
            "INSERT INTO patient_profile (id, user_id, units, language, updated_at)"
            " VALUES (:id, :user, 'mmol/L', 'ru', :at)"
        ),
        {"id": profile_id, "user": owner_id, "at": created},
    )
    reading_id, entry_id = uuid.uuid4(), uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO glucose_reading"
            " (id, profile_id, client_uuid, value_mmol, tag, measured_at, created_at)"
            " VALUES (:id, :profile, :client, 6.40, 'before_meal', :at, :at)"
        ),
        {
            "id": reading_id,
            "profile": profile_id,
            "client": uuid.uuid4(),
            "at": created,
        },
    )
    connection.execute(
        text(
            "INSERT INTO log_entry (id, profile_id, kind, value, at, created_at)"
            " VALUES (:id, :profile, 'insulin', '4', :at, :at)"
        ),
        {"id": entry_id, "profile": profile_id, "at": created},
    )

    def rows():
        return {
            table: connection.execute(
                text(f"SELECT to_jsonb(t) FROM {table} t ORDER BY id")
            )
            .scalars()
            .all()
            for table in ("glucose_reading", "log_entry")
        }

    before = rows()
    _run(connection, "upgrade")
    after = rows()

    for table in ("glucose_reading", "log_entry"):
        assert NEW_COLUMNS <= _columns(connection, table)
        for old, new in zip(before[table], after[table], strict=True):
            # Every original value is unchanged.
            assert {key: new[key] for key in old} == old
            assert new["created_by_id"] is None
            assert new["deleted_at"] is None and new["deleted_by_id"] is None
            assert new["updated_at"] == old["created_at"]

    # The migrated trigger is the one the models install, and it works.
    assert _function_definition(connection) == model_function
    connection.execute(
        text(
            "INSERT INTO health_record_revision"
            " (id, record_type, record_id, profile_id, operation, actor_id, after, at)"
            " VALUES (:id, 'glucose_reading', :record, :profile, 'create', :actor,"
            " '{}'::jsonb, now())"
        ),
        {
            "id": uuid.uuid4(),
            "record": reading_id,
            "profile": profile_id,
            "actor": owner_id,
        },
    )
    with pytest.raises(DBAPIError, match="append-only"), connection.begin_nested():
        connection.execute(text("DELETE FROM health_record_revision"))


def test_migrated_schema_matches_the_models(migration_connection):
    connection = migration_connection
    _run(connection, "downgrade")
    _run(connection, "upgrade")

    context = MigrationContext.configure(connection, opts={"compare_type": True})
    assert compare_metadata(context, Base.metadata) == []


@pytest.mark.parametrize("blocker", ["revision", "author", "soft_delete"])
def test_downgrade_refuses_to_lose_health_metadata(migration_connection, blocker):
    connection = migration_connection
    db = Session(bind=connection)
    owner, profile = _profile(db)
    record = _record(GlucoseReading, profile.id)
    if blocker == "author":
        record.created_by_id = owner.id
    if blocker == "soft_delete":
        record.deleted_at = datetime.now(UTC)
        record.deleted_by_id = owner.id
    db.add(record)
    db.flush()
    if blocker == "revision":
        db.add(_revision(record, owner.id))
        db.flush()

    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        _run(connection, "downgrade")

    # Nothing was changed.
    assert inspect(connection).has_table("health_record_revision")
    assert NEW_COLUMNS <= _columns(connection, "glucose_reading")
    db.close()
