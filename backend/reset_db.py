"""Drop every table, recreate the schema, and re-run the demo seed.

Usage (Docker):  docker compose exec backend python reset_db.py
Usage (local):   cd backend && python reset_db.py
"""
import asyncio

from dotenv import load_dotenv

load_dotenv()

import models  # noqa: F401,E402 - register ORM models
from database import Base, engine  # noqa: E402
from db_roles import ensure_db_roles  # noqa: E402
from seed import seed_db  # noqa: E402


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        await ensure_db_roles(conn)
    await seed_db()
    await engine.dispose()
    print("OrderDesk database reset and reseeded.")


if __name__ == "__main__":
    asyncio.run(main())
