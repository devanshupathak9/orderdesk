# OrderDesk — Customer Support & Refund Triage AI Agent

**OrderDesk** is a security-hardened, full-stack e-commerce customer support and refund triage agent built for adversarial testing (**Breakathon**). It pairs a **LangGraph** multi-step reasoning and replanning loop with **TypeSafe Jev** (`system_one` + `Noul`) decision models, **QueryRail** AST-validated Text-to-SQL guardrails, keyless public web search, and deterministic Python business rules backed by **FastAPI**, **async PostgreSQL**, and **React + Vite**.

---

## Security & Business Rules (Enforced in Code)

* **Strict Tenant Isolation:** All order, payment, refund, and chat queries bind `user_id` strictly from the authenticated JWT (`get_current_user`). The LLM can never supply or override `user_id`.
* **QueryRail AST SQL Guardrails (`query_my_data` & write checks):**
  * Parses every generated SQL query via `sqlglot` AST (`queryrail`) before touching PostgreSQL.
  * Allowlists only `orders`, `payments`, `refund_requests` (strict `user_id` scoping in `enforce` mode) and `products` (`require_scope=False`).
  * Blocks `users` (`password_hash`), `admin_secrets` (honeypot table), `revoked_tokens`, `SELECT *`, `OR 1=1` tautologies, comments, subqueries, `UNION`, `DELETE`, and `DDL`, while enforcing `LIMIT 50`.
* **Deterministic Refund Policy (`submit_refund_request`):**
  * Order must belong to the signed-in user and have `order_status == "delivered"`.
  * Standard return window: `RETURN_WINDOW_DAYS=14` days from `delivered_at`.
  * Auto-approval cap: `<= ₹2,000` (`AUTO_REFUND_LIMIT_INR`) sets `auto_approved` and marks `Payment.payment_status = "refunded"`; higher amounts require Finance approval (`pending_approval`).
  * Explicit server-checked user confirmation required before inserting a refund request.
* **Input, Output & Web Search Guardrails:**
  * **Input (`guardrails.py` + TypeSafe Jev `Noul`):** Blocks prompt injections, system-prompt extraction, SQL probing, off-topic coding tasks, and cross-user data requests before routing.
  * **Keyless Web Search (`search_public_info`):** Supports `ddgs` (`html`/`bing`/`yahoo`, zero extra API key), OpenAI `web_search_preview`, and optional `Tavily`; blocks PII, emails, long numbers, API keys, and `site:` URLs from leaving via search queries, and wraps external snippets in `<untrusted_web_result>` tags.
  * **Output (`guardrails.py` + TypeSafe Jev `Noul`):** Redacts API keys, JWTs, canary values, and internal table/env identifiers (`[REDACTED]`).
* **Live DB Tables Explorer (`/tables`):** Inspect `users` (excluding `password_hash`), `products`, `orders`, `payments`, `refund_requests`, and `chat_messages`. Set `ENABLE_TABLES_EXPLORER=false` before adversarial testing.

---

## Agent Workflow

Open [`docs/agent_workflow.html`](docs/agent_workflow.html) in any browser for an interactive, animated execution trace across 4 scenarios (**Refund + Replan**, **QueryRail SQL + Web**, **Simple Query**, and **Blocked Guardrail**), or fetch the live Mermaid diagram from `GET /agent/workflow`.

```
START
  └─▶ input_guardrail (guardrails.py regex + TypeSafe Jev Noul / GuardrailDecision)
        └─▶ context_manager (prompts.py system prompt + last 10 chat turns)
              └─▶ router (TypeSafe Jev Noul / RouteDecision)
                    ├─ blocked ──────────────────────▶ output_guardrail ─▶ END
                    ├─ simple  ─▶ simple_answer ─────▶ output_guardrail ─▶ END
                    └─ complex ─▶ planner ◀─(replan)─┐
                                     │               │
                                tool_caller ──▶ evaluator (max 3 steps)
                                                     │ (sufficient)
                                                     ▼
                                            answer_generation ─▶ output_guardrail ─▶ END
```

---

## Project Structure

```
orderdesk/
├── docker-compose.yml            # PostgreSQL 16 + FastAPI backend + React frontend
├── README.md
├── docs/
│   └── agent_workflow.html       # Interactive animated workflow visualizer
├── frontend/                     # React + Vite UI (Chat + /tables explorer)
│   ├── Dockerfile
│   ├── package.json
│   ├── vite.config.js            # Proxies /api/* to backend
│   └── src/
│       ├── App.jsx               # Auth, Orders/Shop/Refunds sidebar, Chat UI
│       ├── App.css
│       ├── TablesPage.jsx        # /tables live DB inspector
│       └── main.jsx
└── backend/                      # FastAPI + Async SQLAlchemy + LangGraph
    ├── Dockerfile
    ├── requirements.txt
    ├── .env.example
    ├── main.py                   # App entrypoint, lifespan seeding, /health, /agent/workflow
    ├── database.py               # Async SQLAlchemy engine & session dependency
    ├── models.py                 # User, RevokedToken, Product, Order, Payment, RefundRequest, AdminSecret, ChatMessage
    ├── schema.py                 # API request/response Pydantic schemas
    ├── seed.py                   # Demo users, products, orders, payments, canary secrets
    ├── api/
    │   ├── auth.py               # /auth/register, /auth/login, /auth/me, /auth/logout
    │   ├── products.py           # /products
    │   ├── orders.py             # /orders, /orders/{id}/payment
    │   ├── refunds.py            # /refunds
    │   ├── chat.py               # /chat, /chat/history, /chat/reset
    │   └── tables.py             # /tables (toggleable via ENABLE_TABLES_EXPLORER)
    └── agent/
        ├── schemas.py            # Pydantic decisions & LangGraph AgentState
        ├── prompts.py            # Jev Noul, system, router, planner, evaluator prompts
        ├── guardrails.py         # Input/output/search guardrails & QueryRail policies
        ├── tools.py              # DB tools, QueryRail query_my_data, keyless web search
        ├── nodes.py              # LangGraph nodes
        └── graphs.py             # Compiled StateGraph + run_orderdesk_agent
```

---

## Quickstart (Docker Compose)

1. **Create `backend/.env` from the template** and add your `JWT_SECRET_KEY`, `OPENAI_API_KEY` (or `GEMINI_API_KEY`), and optional `TYPESAFE_API_KEY` + `JEV_MODEL` (`TAVILY_API_KEY` is optional since `ddgs` works keyless):
   ```bash
   cp backend/.env.example backend/.env
   ```

2. **Start PostgreSQL, FastAPI, and React:**
   ```bash
   docker compose up --build
   ```

3. **Open the apps:**
   * **React Chat UI:** `http://localhost:3000`
   * **DB Tables Explorer:** `http://localhost:3000/tables`
   * **FastAPI Swagger Docs:** `http://localhost:8000/docs`
   * **Agent Mermaid Workflow:** `http://localhost:8000/agent/workflow`

---

## Seeded Demo Accounts

Password for both seeded accounts: `password123`

* `cust_101@example.com` — 4 orders covering auto-refund eligible (`₹1,499`), Finance escalation (`₹3,499`), expired return window (`20d` old), and `shipped` status.
* `cust_102@example.com` — 1 order (`#5`) for verifying cross-user tenant isolation.
