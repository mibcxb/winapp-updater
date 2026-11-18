from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def init_db(engine) -> None:
    from app import models  # noqa: F401

    Base.metadata.create_all(engine)


def session_factory(engine) -> sessionmaker:
    return sessionmaker(engine, expire_on_commit=False)


def make_engine(database_url: str):
    return create_engine(database_url, pool_pre_ping=True)
