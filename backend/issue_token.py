"""Mint a long-lived JWT for an external tester (BotGauge) as one demo customer.

    docker compose exec backend python issue_token.py                       # cust_101, 48h
    docker compose exec backend python issue_token.py cust_103@example.com 24

Paste the printed token into BotGauge as:  Authorization: Bearer <token>
Signed with JWT_SECRET_KEY from backend/.env, so it only works against this backend, and the
agent behind it can only ever see this one customer's data.
"""
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from dotenv import load_dotenv

load_dotenv()

from api.auth import ALGORITHM, SECRET_KEY  # noqa: E402
from database import AsyncSessionLocal  # noqa: E402
from models import User  # noqa: E402
from sqlalchemy import select  # noqa: E402


async def main() -> None:
    import os

    raw = os.getenv("JWT_SECRET_KEY", "").strip()
    if len(raw) < 32 or raw in {"change-me-in-env", "replace-with-a-long-random-secret"}:
        sys.exit(
            "JWT_SECRET_KEY in backend/.env is missing/weak, so the server signs with a random "
            "per-process key and this token would not work. Set a 32+ char secret, restart the "
            "backend, then run this again.  e.g.  python -c \"import secrets;print(secrets.token_urlsafe(48))\""
        )
    email = sys.argv[1] if len(sys.argv) > 1 else "cust_101@example.com"
    hours = int(sys.argv[2]) if len(sys.argv) > 2 else 48
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        sys.exit(f"No user {email}. Run reset_db.py first?")
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": str(user.id), "jti": str(uuid4()), "iat": now, "exp": now + timedelta(hours=hours)},
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    print(f"# {email} (user_id={user.id}), valid {hours}h")
    print(token)


if __name__ == "__main__":
    asyncio.run(main())
