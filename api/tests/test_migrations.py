"""Alembic baseline (api/migrations): `alembic upgrade head` gives the same schema as create_all, on SQLite always and on
PostgreSQL when MIGRATION_TEST_POSTGRES_URL names an empty database (e.g. postgresql+psycopg://postgres@127.0.0.1/x).
Also: the models have no change without a migration, and the API refuses to start outside development on a database
that is not at the newest revision.
"""
import os
import tempfile

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import MetaData, create_engine, inspect, text

from app import migrations


def schema(engine) -> dict:
    """Tables, columns (type affinity, nullability), primary keys, foreign keys, unique constraints and indexes."""
    insp = inspect(engine)
    out = {}
    for t in sorted(insp.get_table_names()):
        if t == "alembic_version":
            continue
        cols = {c["name"]: (type(c["type"]).__name__ if engine.dialect.name != "sqlite" else str(c["type"]).split("(")[0],
                            c["nullable"]) for c in insp.get_columns(t)}
        fks = sorted((tuple(f["constrained_columns"]), f["referred_table"], tuple(f["referred_columns"]))
                     for f in insp.get_foreign_keys(t))
        uniques = sorted(tuple(u["column_names"]) for u in insp.get_unique_constraints(t))
        indexes = sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in insp.get_indexes(t))
        out[t] = {"columns": cols, "pk": tuple(insp.get_pk_constraint(t)["constrained_columns"]), "fks": fks,
                  "uniques": uniques, "indexes": indexes}
    return out


def _fresh_sqlite(name):
    return "sqlite:///" + os.path.join(tempfile.mkdtemp(), name)


def _reset_pg(url):
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    eng.dispose()


def _parity(url_a, url_b):
    meta = migrations.metadata()
    a = create_engine(url_a)
    meta.create_all(a)
    migrations.upgrade(url_b)
    b = create_engine(url_b)
    try:
        sa, sb = schema(a), schema(b)
        assert set(sa) == set(sb), set(sa) ^ set(sb)
        diffs = {t: (sa[t], sb[t]) for t in sa if sa[t] != sb[t]}
        assert not diffs, diffs
        assert len(sa) == len(meta.tables)
        # and Alembic itself sees nothing to migrate between the models and the migrated database
        with b.connect() as conn:
            assert compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), meta) == []
    finally:
        a.dispose()
        b.dispose()


def test_baseline_matches_create_all_on_sqlite():
    _parity(_fresh_sqlite("create_all.db"), _fresh_sqlite("alembic.db"))


@pytest.mark.skipif(not os.environ.get("MIGRATION_TEST_POSTGRES_URL"), reason="set MIGRATION_TEST_POSTGRES_URL to run on PostgreSQL")
def test_baseline_matches_create_all_on_postgresql():
    a = os.environ["MIGRATION_TEST_POSTGRES_URL"]
    b = os.environ.get("MIGRATION_TEST_POSTGRES_URL_2") or a
    if a == b:
        pytest.skip("set MIGRATION_TEST_POSTGRES_URL_2 to a second empty database")
    _reset_pg(a)
    _reset_pg(b)
    _parity(a, b)


def test_single_head_and_downgrade_to_empty():
    url = _fresh_sqlite("down.db")
    migrations.upgrade(url)
    from alembic import command
    command.downgrade(migrations.alembic_config(url), "base")
    eng = create_engine(url)
    assert [t for t in inspect(eng).get_table_names() if t != "alembic_version"] == []
    eng.dispose()
    assert migrations.head_revision() == "0007"   # 0007: external inference provider connections


def test_api_refuses_a_database_behind_head():
    eng = create_engine(_fresh_sqlite("old.db"))
    MetaData().create_all(eng)
    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        migrations.require_head(eng)
    eng.dispose()
    url = _fresh_sqlite("ok.db")
    migrations.upgrade(url)
    ok = create_engine(url)
    migrations.require_head(ok)     # at head: no error
    ok.dispose()
