"""SQLAlchemy engine/session for the mock tenant (SQLite)."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import BASE_DIR, get_settings


class Base(DeclarativeBase):
    pass


def _make_engine():
    url = get_settings().app.db_url
    if url.startswith("sqlite:///"):
        path = Path(url.replace("sqlite:///", ""))
        if not path.is_absolute():
            path = BASE_DIR / path
            url = f"sqlite:///{path.as_posix()}"
        path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db(reset: bool = False) -> None:
    from . import models  # noqa: F401  (register tables)

    if reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    _add_missing_columns()


def _add_missing_columns() -> None:
    """Additive upgrade of an existing demo database: new (nullable) fields are added as
    columns, nothing is renamed or dropped - so existing data survives an upgrade."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing:
                    ddl = col.type.compile(engine.dialect)
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))
