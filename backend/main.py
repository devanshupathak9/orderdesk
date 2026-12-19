import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()

import models  # noqa: F401, E402 - register ORM models before create_all
from agent.graphs import get_workflow_mermaid, orderdesk_graph  # noqa: F401, E402
from api import (  # noqa: E402
    agent_router,
    auth_router,
    chat_router,
    orders_router,
    products_router,
    refunds_router,
    tables_router,
    traces_router,
)
from database import Base, engine  # noqa: E402
from db_roles import ensure_db_roles  # noqa: E402
from seed import seed_db  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await ensure_db_roles(conn)
    await seed_db()
    yield
    await engine.dispose()


app = FastAPI(title="orderdesk", lifespan=lifespan)

cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(products_router)
app.include_router(orders_router)
app.include_router(refunds_router)
app.include_router(chat_router)
app.include_router(tables_router)
app.include_router(traces_router)
app.include_router(agent_router)


@app.get("/health")
@app.get("/api/health")
async def health_check():
    return {"status": "ok"}


@app.get("/agent/workflow")
async def agent_workflow():
    return {"mermaid": get_workflow_mermaid()}
