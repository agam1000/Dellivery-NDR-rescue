import os
from pathlib import Path
from typing import Optional
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.db.models import Base


def is_serverless() -> bool:
    return bool(os.getenv("VERCEL")) or os.getenv("SERVERLESS", "").lower() == "true"


def normalize_database_url(url: str) -> str:
    """Normalize postgres:// and postgresql:// URLs to use psycopg v3 driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def get_database_url(database_url: Optional[str] = None) -> str:
    url = database_url or os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
    if url:
        return normalize_database_url(url.strip())

    if is_serverless() or os.getenv("APP_ENV", "development").lower() == "production":
        raise RuntimeError(
            "DATABASE_URL (or POSTGRES_URL) must be configured in production/serverless environments"
        )

    db_path = Path("data/ndr_app.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_path}"


def get_engine(database_url: Optional[str] = None) -> Engine:
    url = get_database_url(database_url)
    connect_args = {}
    engine_kwargs = {"future": True, "pool_pre_ping": True}

    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    elif is_serverless():
        engine_kwargs["poolclass"] = NullPool

    engine = create_engine(url, connect_args=connect_args, **engine_kwargs)

    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def get_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    Base.metadata.create_all(bind=engine)
