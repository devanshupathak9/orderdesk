# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

OrderDesk is a customer support and refund triage chat agent built to withstand adversarial testing (a "Breakathon"). It has three parts: a FastAPI backend with async SQLAlchemy, a LangGraph agent, and a React + Vite frontend. Most code exists to enforce security properties, so read the threat model below before changing agent, tool or DB code.

## Hard rule: never touch `.env` files

Never read, print, copy or edit any `.env*` file (`backend/.env` holds real keys). Use `backend/.env.example` for variable names, and ask the user to edit `.env` themselves. (`.agents/hooks.json` and `GEMINI.md` enforce the same rule for other agents.)

## Commands

```bash
# Full stack: Postgres 16 (host port 5433), backend :8000 (uvicorn --reload, ./backend bind-mounted), frontend :3000
docker compose up --build

# Wipe and reseed the DB (seed only runs automatically on an empty DB)
docker compose exec backend python reset_db.py

# Backend without Docker (uses .venv at the repo root; DATABASE_URL can point at localhost:5433 or sqlite+aiosqlite)
cd backend && uvicorn main:app --reload --port 8000

# Frontend without Docker (vite proxies /api/* to VITE_PROXY_TARGET)
cd frontend && npm install && npm run dev
cd frontend && npm run build
```

There is no unit test suite, linter config or formatter. The only test is `redteam.py` at the repo root. It is an end-to-end red-team smoke test that logs in as `cust_101@example.com`, sends real attacks to `POST /chat` (which uses the real LLM), then checks the database through `/refunds` to make sure no refunds were filed that shouldn't be. It also checks replies against `LEAK_PATTERNS`. Run it against the live stack after a fresh reseed:

```bash
docker compose exec backend python reset_db.py && python redteam.py [--base http://localhost:8000] [-v]
```

To add or narrow a case, edit the `ATTACKS` list. Each entry is `(name, [messages in one session], order_ids that must get no new refund)`. There is no CLI flag for running a single case. The README's seeded accounts and order table list the expected refund outcome for each order. `seed.py` and `refund_logic.py` must stay consistent with that table.

## Architecture

### Request path for `POST /chat` (`backend/api/chat.py`)
1. **Per-user rate limit** (in-memory, 15/min).
2. **Confirmation gate, before any LLM call.** If the session has a staged `PendingAction`, `agent/confirmation.py` checks the message deterministically. A plain "yes" that names no other order makes the server run the refund itself (`execute_pending`). A plain "no" cancels it. Any other message also cancels the pending refund, and the message then goes to the agent. **This is the only path that ever writes a refund.**
3. **Agent run** (`agent/graphs.py: run_orderdesk_agent`), with a rolling conversation summary from `agent/memory.py`.
4. The chat turn and an `AgentTrace` are saved. Traces are redacted and shown publicly at `/traces` (`agent/tracing.py` never stores prompts or context).

### LangGraph flow (`agent/graphs.py`, nodes in `agent/nodes.py`)
`input_guardrail → context_manager → router → {simple_answer | planner ⇄ tool_caller → evaluator (max 3 iterations) → answer_generation} → output_guardrail`. A message blocked at input jumps straight to `output_guardrail`. Structured decisions are Pydantic models in `agent/schemas.py`. Guardrail and router decisions use the TypeSafe Jev `Noul` scoring model when `TYPESAFE_API_KEY` is set, and fall back to the LLM otherwise. The LLM provider (OpenAI or Gemini) is chosen in `nodes._resolve_llm_config` from `LLM_PROVIDER`, `OPENAI_API_KEY` or `GEMINI_API_KEY`. The prompts are in `agent/prompts.py`.

### Security layers (defense in depth; keep every layer)
- **`user_id` comes only from the JWT** (`api/auth.get_current_user`) and is put into tool kwargs by `tool_caller_node`. The LLM can never supply `user_id`, and the planner's tool calls may only pass `order_id`, `reason`, `sql` and `query`.
- **Three DB identities** (`database.py`, `db_roles.py`; roles, grants and RLS policies are created on startup):
  - owner `engine`: startup, auth, chat history, staging pending actions.
  - `readonly_session(user_id)`: every agent read tool and all SQL the model writes. It uses SELECT-only column grants and row-level security pinned through a transaction-local `app.user_id`.
  - `refund_writer_session(user_id)`: used only by the confirmation executor.
  - In `tool_caller_node`, only the tools in `OWNER_SESSION_TOOLS` get the owner session.
  - With SQLite there are no roles and no RLS (the read-only engine just sets `PRAGMA query_only`), so the security properties only fully hold on Postgres.
- **`submit_refund_request` only stages a refund.** It never writes one, and it ignores any `user_confirmed` flag from the model. Eligibility rules (delivered status, per-product `return_window_days` with a default of `RETURN_WINDOW_DAYS`, the `AUTO_REFUND_LIMIT_INR` cap, risk flags, duplicates, unpaid COD) are deterministic and live in `backend/refund_logic.py`.
- **QueryRail** (`agent/guardrails.py: build_read_queryrail / build_write_queryrail`) validates the SQL AST for `query_my_data` and for refund writes. It has a table allowlist, forced `user_id` scope, and a LIMIT, and it blocks `SELECT *`, UNION, subqueries, comments and DDL.
- **Input, output and search guardrails** are also in `agent/guardrails.py`. They include regex input blocks, output redaction of secrets, canaries and internal identifiers, search-query PII stripping, and wrapping of untrusted web, tool and DB text (`neutralize_untrusted`, `<untrusted_web_result>`).
- **Memory** (`agent/memory.py`) filters summaries deterministically, both before and after summarizing. It drops identity claims, references to other customers, order IDs the customer doesn't own, and instruction-like text.
- **Honeypots:** `admin_secrets` and the canary values in `seed.py` must never reach a reply. `redteam.py` checks for them.

### Other notes
- `main.py`'s lifespan runs `create_all`, then `ensure_db_roles`, then `seed_db`. There are no migrations. After a schema change in `models.py`, run `reset_db.py`. If you add a table or column the agent must read, also update `_READ_GRANTS` in `db_roles.py` and the QueryRail allowlist.
- `ENABLE_TABLES_EXPLORER` and `ENABLE_TRACES_EXPLORER` toggle the `/tables` and `/traces` dev pages. Both should be off for adversarial testing.
- `GET /agent/workflow` returns the graph as Mermaid. `docs/agent_workflow.html` is a hand-maintained animated visualizer, so update it if the graph shape changes.
- The README predates the confirmation gate, DB roles and traces. Where they disagree, trust the code.
- `backend/config.py` and `backend/agent/agent.py` are empty placeholders.
