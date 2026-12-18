# FastAPI + Async SQLAlchemy 2.0 Lookup Notes

A practical cheat sheet for building APIs, modeling data, running ORM queries/transactions, and managing migrations.

---

## 1. Creating APIs (Parameters, Bodies, Requests, Responses, Dependencies)

### Path & Query Parameters
```python
from typing import Annotated
from fastapi import APIRouter, Path, Query

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("/{order_id}")
async def get_order(
    order_id: Annotated[int, Path(gt=0, description="Order ID")],
    include_items: Annotated[bool, Query()] = False,
    q: Annotated[str | None, Query(min_length=2, max_length=50)] = None,
):
    return {"order_id": order_id, "include_items": include_items, "q": q}
```
* **Path params** come from the URL segment (`/{order_id}`).
* **Query params** come after `?` (`?include_items=true&q=book`). Use `Query()` for validation/defaults.

### Request Body (Pydantic v2) & `response_model`
```python
from decimal import Decimal
from fastapi import status
from pydantic import BaseModel, ConfigDict, Field


class OrderCreate(BaseModel):
    item_name: str = Field(min_length=1, max_length=150)
    quantity: int = Field(gt=0, default=1)
    total_amount: Decimal = Field(gt=0)


class OrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    item_name: str
    quantity: int
    total_amount: Decimal


@router.post("/", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(payload: OrderCreate):
    ...
```
* `response_model` validates output and strips secrets (e.g., `password_hash`).
* `from_attributes=True` lets Pydantic read SQLAlchemy ORM objects.

### Raw `Request`, Headers, Cookies & `JSONResponse`
```python
from fastapi import Cookie, Header, Request
from fastapi.responses import JSONResponse


@router.post("/webhook")
async def webhook(
    request: Request,
    x_signature: Annotated[str | None, Header()] = None,
    session_id: Annotated[str | None, Cookie()] = None,
):
    raw_bytes = await request.body()
    client_ip = request.client.host if request.client else None

    return JSONResponse(
        status_code=200,
        content={
            "received_bytes": len(raw_bytes),
            "ip": client_ip,
            "has_signature": bool(x_signature),
            "session_id": session_id,
        },
        headers={"X-Processed": "true"},
    )
```
* Prefer Pydantic models for normal JSON bodies; use `Request` when you need raw bytes, custom headers, or client metadata.

### DB Session Dependency (`Annotated` + `Depends`)
```python
from typing import Annotated
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db

DBSession = Annotated[AsyncSession, Depends(get_db)]
```
* One `AsyncSession` per request; never share across concurrent `asyncio.gather` tasks.

### Important API Extras
* **Auth / Current User:** `Depends(get_current_user)` using `OAuth2PasswordBearer`.
* **Errors:** `raise HTTPException(status_code=404, detail="Not found")`.
* **Status codes:** `201` (created), `204` (no content), `401` (unauthorized), `404` (not found), `409` (conflict).
* **Router wiring (`app/main.py`):** Keep `main.py` minimal and mount routers with `app.include_router(...)`.

---

## 2. Database Models (`app/models.py`)

Use SQLAlchemy 2.0 `Mapped` and `mapped_column` with `expire_on_commit=False` on your `async_sessionmaker`.

```python
from datetime import datetime
from decimal import Decimal
from sqlalchemy import DateTime, ForeignKey, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    orders: Mapped[list["Order"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    quantity: Mapped[int] = mapped_column(nullable=False, default=1)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")

    user: Mapped["User"] = relationship(back_populates="orders")
```
* Use `Numeric` for money (avoid `float`).
* Index foreign keys explicitly.
* For relationships in async queries, prefer explicit loading (`selectinload` / `joinedload`) over implicit lazy loading.

---

## 3. Working with the ORM (Execute, Create, Delete, Transactions)

### Mental Model
```text
db.add(obj)      -> stage in memory (no SQL yet)
await db.flush() -> send SQL inside tx (DB defaults like id are populated)
await db.commit()-> end tx & make permanent
await db.rollback()-> undo uncommitted changes in current tx
```

### Read (`execute` + `select`)
```python
from sqlalchemy import select
from sqlalchemy.orm import selectinload

# Single row or None
res = await db.execute(select(User).where(User.email == "a@example.com"))
user = res.scalar_one_or_none()

# Multiple rows + eager-loaded relationship
res = await db.execute(
    select(Order)
    .options(selectinload(Order.user))
    .where(Order.user_id == user_id)
    .order_by(Order.id.desc())
)
orders = res.scalars().all()
```

### Create
```python
order = Order(user_id=1, item_name="Keyboard", quantity=1, total_amount=Decimal("99.00"))
db.add(order)
await db.commit()
await db.refresh(order)
```

### Update
```python
from sqlalchemy import update

# ORM object update
order.status = "paid"
await db.commit()

# Bulk update
await db.execute(
    update(Order)
    .where(Order.id == 10, Order.user_id == 1)
    .values(status="cancelled")
)
await db.commit()
```

### Delete
```python
from sqlalchemy import delete

# ORM delete (triggers ORM cascades)
await db.delete(order)
await db.commit()

# Bulk delete (faster, skips ORM cascade hooks)
await db.execute(delete(Order).where(Order.id == 10, Order.user_id == 1))
await db.commit()
```

### Multi-Query Transaction (All-or-Nothing)
```python
from sqlalchemy.exc import SQLAlchemyError

try:
    user = User(email="new@example.com", password_hash="...")
    db.add(user)
    await db.flush()  # populates user.id before inserting child rows

    order1 = Order(user_id=user.id, item_name="Mouse", quantity=1, total_amount=Decimal("25.00"))
    order2 = Order(user_id=user.id, item_name="Desk Mat", quantity=1, total_amount=Decimal("15.00"))
    db.add_all([order1, order2])

    await db.commit()
except SQLAlchemyError:
    await db.rollback()
    raise
```
* Avoid mixing manual `commit()` with `async with db.begin():` on the same session.

---

## 4. Migrations with Alembic

### Setup & Commands
```bash
pip install alembic
alembic init -t async alembic
```

1. **Configure `alembic/env.py`:**
   * Import `Base` from `app.database` and import `app.models` so all tables are registered.
   * Set `target_metadata = Base.metadata`.
   * Load async `DATABASE_URL` from env/config so CLI and app match.
2. **Generate a migration:**
   ```bash
   alembic revision --autogenerate -m "create users and orders tables"
   ```
3. **Review** the generated script in `alembic/versions/` (check constraints, indexes, and data backfills).
4. **Apply / Roll back:**
   ```bash
   alembic upgrade head      # apply all pending migrations
   alembic downgrade -1      # undo last migration
   alembic current           # check current revision
   ```