"""Database schema through Alembic (api/alembic.ini, api/migrations).

- `metadata()` imports every table (core models and each product package) and returns the declarative metadata;
  Alembic's env.py and the parity test use it.
- `upgrade(url)` runs the migrations to head (the pre-sync Job runs `alembic upgrade head`, which does the same).
- `require_head(engine)` is what the API does at start-up outside development: it refuses to start unless the database
  is at the newest migration, so a pod never runs against an old schema.

`create_all` is used only with AUTH_MODE=mock (development and tests; config.DB_CREATE_ALL).
"""
import pathlib

API_DIR = pathlib.Path(__file__).resolve().parent.parent
ALEMBIC_INI = API_DIR / "alembic.ini"


def metadata():
    from . import models, products  # noqa: F401  (registers the core tables)
    from .db import Base
    products.packages()                # each product package's tables
    return Base.metadata


def alembic_config(url: str | None = None):
    from alembic.config import Config
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(API_DIR / "migrations"))
    if url:
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def upgrade(url: str, revision: str = "head") -> None:
    from alembic import command
    command.upgrade(alembic_config(url), revision)


def head_revision() -> str:
    from alembic.script import ScriptDirectory
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def require_head(engine) -> None:
    from alembic.runtime.migration import MigrationContext
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    head = head_revision()
    if current != head:
        raise RuntimeError(f"database schema is at {current or 'no revision'}, expected {head}: "
                           "run `alembic upgrade head` (the console-db-migrate pre-sync Job) first")
