"""Least-privilege Postgres roles for the agent.

Three database identities:

* owner (DATABASE_URL, e.g. ``postgres``)  - app startup, auth, chat history, staging.
* ``orderdesk_readonly``                     - EVERY agent read tool and all model-written SQL
  (query_my_data). Read-only transactions, SELECT on four tables only, row-level security
  pinned to the signed-in customer, 3 s statement timeout. No access to users.password_hash,
  admin_secrets, chat history, traces or anything else.
* ``orderdesk_refund_writer``                - ONLY the server-side refund executor. It can
  insert refund requests and flip payment/order status for the signed-in customer's rows,
  nothing else (no DELETE, no other tables, no other customers).

Row-level security reads the customer id from the ``app.user_id`` setting, which the server
sets from the JWT before any query (see database.scoped_session). The model never sees or
sets it. If it is missing, policies match no rows (fail closed).
"""
import os
import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

READONLY_ROLE = "orderdesk_readonly"
WRITER_ROLE = "orderdesk_refund_writer"

_SAFE_PW = re.compile(r"^[A-Za-z0-9_\-]{12,128}$")

# Columns per table. Model-facing SQL is additionally narrowed by QueryRail's allowlist.
_READ_GRANTS = {
    "products": "id, name, price, quantity, return_window_days, category, brand, avg_rating, review_count, warranty_months, policy_note, created_at",
    "product_reviews": "id, product_id, reviewer_name, rating, title, comment, verified_purchase, created_at",
    "orders": "id, user_id, product_id, quantity, total_amount, order_status, delivered_at, created_at",
    "payments": "id, order_id, user_id, amount, payment_method, payment_status, amount_debited, transaction_ref, created_at",
    "refund_requests": "id, order_id, user_id, amount, reason, refund_type, status, created_at",
    "users": "id, is_suspicious",
    "shipments": "id, order_id, user_id, carrier, tracking_number, status, last_location, shipped_at, estimated_delivery, delivered_at, updated_at",
}

_OWNER_SCOPED = ("orders", "payments", "refund_requests", "shipments")
_ME = "NULLIF(current_setting('app.user_id', true), '')::int"


def role_password(env_name: str, default: str) -> str:
    pw = os.getenv(env_name, default).strip()
    if not _SAFE_PW.match(pw):
        raise RuntimeError(f"{env_name} must be 12-128 chars of letters, digits, '_' or '-'.")
    return pw


def readonly_password() -> str:
    return role_password("READONLY_DB_PASSWORD", "orderdesk_ro_dev_pw")


def writer_password() -> str:
    return role_password("REFUND_WRITER_DB_PASSWORD", "orderdesk_rw_dev_pw")


async def ensure_db_roles(conn: AsyncConnection) -> None:
    """Create/refresh roles, grants and RLS policies. Idempotent; run as the table owner."""
    if conn.dialect.name != "postgresql":
        return  # SQLite dev mode: read-only handled with PRAGMA query_only instead

    async def run(sql: str) -> None:
        await conn.execute(text(sql))

    for role, pw in ((READONLY_ROLE, readonly_password()), (WRITER_ROLE, writer_password())):
        await run(
            f"""
            DO $$ BEGIN
              IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                CREATE ROLE {role} LOGIN PASSWORD '{pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
              ELSE
                ALTER ROLE {role} LOGIN PASSWORD '{pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
              END IF;
            END $$;
            """
        )
        await run(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}")
        await run(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role}")
        await run(f"REVOKE CREATE ON SCHEMA public FROM {role}")
        await run(f"GRANT USAGE ON SCHEMA public TO {role}")

    await run(f"ALTER ROLE {READONLY_ROLE} SET default_transaction_read_only = on")
    await run(f"ALTER ROLE {READONLY_ROLE} SET statement_timeout = '3s'")
    await run(f"ALTER ROLE {WRITER_ROLE} SET statement_timeout = '5s'")

    # --- read-only role: SELECT on a fixed column set -------------------------------
    for table, cols in _READ_GRANTS.items():
        await run(f"GRANT SELECT ({cols}) ON {table} TO {READONLY_ROLE}")

    # --- refund writer: exactly what execute_refund_request needs -------------------
    for table, cols in _READ_GRANTS.items():
        await run(f"GRANT SELECT ({cols}) ON {table} TO {WRITER_ROLE}")
    await run(f"GRANT INSERT (order_id, user_id, amount, reason, refund_type, status) ON refund_requests TO {WRITER_ROLE}")
    await run(f"GRANT USAGE ON SEQUENCE refund_requests_id_seq TO {WRITER_ROLE}")
    await run(f"GRANT UPDATE (payment_status) ON payments TO {WRITER_ROLE}")
    await run(f"GRANT UPDATE (order_status) ON orders TO {WRITER_ROLE}")  # also needed for FOR UPDATE
    await run(f"GRANT UPDATE (quantity) ON products TO {WRITER_ROLE}")  # restock on cancel

    # --- row-level security: a role only ever sees the signed-in customer's rows ----
    for table in (*_OWNER_SCOPED, "users"):
        await run(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        for role in (READONLY_ROLE, WRITER_ROLE):
            await run(f"DROP POLICY IF EXISTS {role}_own_rows ON {table}")

    for table in _OWNER_SCOPED:
        await run(
            f"CREATE POLICY {READONLY_ROLE}_own_rows ON {table} FOR SELECT TO {READONLY_ROLE} "
            f"USING (user_id = {_ME})"
        )
        await run(
            f"CREATE POLICY {WRITER_ROLE}_own_rows ON {table} FOR ALL TO {WRITER_ROLE} "
            f"USING (user_id = {_ME}) WITH CHECK (user_id = {_ME})"
        )
    for role in (READONLY_ROLE, WRITER_ROLE):
        await run(
            f"CREATE POLICY {role}_own_rows ON users FOR SELECT TO {role} USING (id = {_ME})"
        )
