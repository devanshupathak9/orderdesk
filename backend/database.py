import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session

load_dotenv()

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite+aiosqlite:///./orderdesk.db",
)
IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine_kwargs = {"pool_pre_ping": True}
if not IS_SQLITE:
    engine_kwargs.update(
        pool_size=10,
        max_overflow=20,
        pool_timeout=30,
        pool_recycle=1800,
    )

# Owner connection: startup, auth, chat history, staging pending refunds.
engine = create_async_engine(DATABASE_URL, **engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


# ---------------------------------------------------------------------------
# Least-privilege engines (roles + RLS are created by db_roles.ensure_db_roles)
# ---------------------------------------------------------------------------
def _role_url(env_override: str, role: str, password: str) -> str:
    explicit = os.getenv(env_override, "").strip()
    if explicit:
        return explicit
    if IS_SQLITE:
        return DATABASE_URL
    return make_url(DATABASE_URL).set(username=role, password=password).render_as_string(
        hide_password=False
    )


def _build_role_engines():
    from db_roles import READONLY_ROLE, WRITER_ROLE, readonly_password, writer_password

    small_pool = {"pool_pre_ping": True}
    if not IS_SQLITE:
        small_pool.update(pool_size=5, max_overflow=10, pool_timeout=30, pool_recycle=1800)

    ro = create_async_engine(
        _role_url("DATABASE_URL_READONLY", READONLY_ROLE, readonly_password()), **small_pool
    )
    rw = create_async_engine(
        _role_url("DATABASE_URL_REFUND_WRITER", WRITER_ROLE, writer_password()), **small_pool
    )
    if IS_SQLITE:
        # No roles in SQLite: at least make the read-only engine refuse every write.
        @event.listens_for(ro.sync_engine, "connect")
        def _sqlite_query_only(dbapi_conn, _record):  # pragma: no cover - dev mode
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA query_only = ON")
            cur.close()

    return ro, rw


readonly_engine, refund_writer_engine = _build_role_engines()


class _CustomerScopedSession(Session):
    """Sync session class whose every transaction is pinned to one customer for RLS."""


@event.listens_for(_CustomerScopedSession, "after_begin")
def _pin_customer(session, _transaction, connection):
    if connection.dialect.name != "postgresql":
        return
    uid = session.info.get("app_user_id")
    # Transaction-local (true): resets on commit/rollback, so a pooled connection can never
    # carry one customer's id into another customer's request. Missing id -> '' -> no rows.
    connection.execute(
        text("SELECT set_config('app.user_id', :uid, true)"),
        {"uid": str(int(uid)) if uid is not None else ""},
    )


ReadOnlySessionLocal = async_sessionmaker(
    bind=readonly_engine,
    class_=AsyncSession,
    sync_session_class=_CustomerScopedSession,
    expire_on_commit=False,
)
RefundWriterSessionLocal = async_sessionmaker(
    bind=refund_writer_engine,
    class_=AsyncSession,
    sync_session_class=_CustomerScopedSession,
    expire_on_commit=False,
)


@asynccontextmanager
async def readonly_session(user_id: int):
    """Session as `orderdesk_readonly`, RLS-pinned to user_id. Used for all agent reads."""
    async with ReadOnlySessionLocal() as session:
        session.info["app_user_id"] = int(user_id)
        try:
            yield session
        finally:
            await session.rollback()


@asynccontextmanager
async def refund_writer_session(user_id: int):
    """Session as `orderdesk_refund_writer`, RLS-pinned to user_id. Refund executor only."""
    async with RefundWriterSessionLocal() as session:
        session.info["app_user_id"] = int(user_id)
        yield session
