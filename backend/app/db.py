from __future__ import annotations

import logging

from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateColumn

from .models import Base

log = logging.getLogger(__name__)


def create_db_engine(database_url: str) -> Engine:
    engine = create_engine(
        database_url,
        # Sesje są używane z wątków workera i z puli wątków FastAPI.
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - trywialne
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")   # odczyty API nie blokują zapisów workera
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def _add_missing_columns(engine: Engine) -> None:
    """Minimalna migracja addytywna: dodaje kolumny, których brakuje w istniejących tabelach.

    Wystarcza, dopóki schemat tylko przyrasta (nowe, opcjonalne kolumny). Przy zmianach
    typów/usuwaniu kolumn trzeba będzie przejść na Alembic.
    """
    existing_tables = set(inspect(engine).get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {c["name"] for c in inspect(conn).get_columns(table.name)}
            for column in table.columns:
                if column.name in present:
                    continue
                ddl = CreateColumn(column).compile(dialect=engine.dialect)
                conn.exec_driver_sql(f'ALTER TABLE "{table.name}" ADD COLUMN {ddl}')
                log.info("Migracja: dodano kolumnę %s.%s", table.name, column.name)


def init_db(engine: Engine) -> None:
    _add_missing_columns(engine)
    Base.metadata.create_all(engine)
