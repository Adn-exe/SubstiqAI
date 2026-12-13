from typing import AsyncGenerator
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

# Engine setup
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    future=True,
)


# SQLite PRAGMA configuration
@event.listens_for(engine.sync_engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
    finally:
        cursor.close()


async_session = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db() -> None:
    # Ensure models are imported so metadata knows about tables
    import app.db.models  # noqa: F401
    from sqlalchemy import text

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Lightweight additive migrations for existing SQLite databases
        migrations = [
            ("teachers", "recovery_password_hash", "ALTER TABLE teachers ADD COLUMN recovery_password_hash VARCHAR(64)"),
            ("teachers", "role", "ALTER TABLE teachers ADD COLUMN role VARCHAR(64) NOT NULL DEFAULT 'Faculty'"),
            ("teachers", "can_substitute", "ALTER TABLE teachers ADD COLUMN can_substitute BOOLEAN NOT NULL DEFAULT 1"),
            ("master_slots", "subject_code", "ALTER TABLE master_slots ADD COLUMN subject_code VARCHAR(32)"),
            ("master_slots", "room", "ALTER TABLE master_slots ADD COLUMN room VARCHAR(32)"),
            ("master_slots", "slot_type", "ALTER TABLE master_slots ADD COLUMN slot_type VARCHAR(32) NOT NULL DEFAULT 'Theory'"),
            ("master_slots", "is_substitutable", "ALTER TABLE master_slots ADD COLUMN is_substitutable BOOLEAN NOT NULL DEFAULT 1"),
            ("reminder_log", "acknowledged", "ALTER TABLE reminder_log ADD COLUMN acknowledged BOOLEAN NOT NULL DEFAULT 0"),
            ("reminder_log", "follow_up_count", "ALTER TABLE reminder_log ADD COLUMN follow_up_count INTEGER NOT NULL DEFAULT 0"),
        ]
        for table, col, ddl in migrations:
            cols_res = await conn.execute(text(f"PRAGMA table_info({table})"))
            existing_cols = {row[1] for row in cols_res.fetchall()}
            if col not in existing_cols:
                await conn.execute(text(ddl))
