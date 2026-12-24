"""Database engine and session helpers for the new Wraith backend."""

from __future__ import annotations

import os
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def database_url(explicit: Optional[str] = None) -> str:
    return (
        explicit
        or os.getenv("WRAITH_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "postgresql+psycopg://wraith:wraith@postgres:5432/wraith"
    )


def create_engine_for(url: Optional[str] = None):
    target = database_url(url)
    kwargs = {"future": True, "pool_pre_ping": True}
    if target.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if target in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    return create_engine(target, **kwargs)


def create_session_factory(engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
