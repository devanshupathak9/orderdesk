# OrderDesk — Customer Support & Refund AI Agent

A security-hardened e-commerce support and refund triage agent built with **FastAPI**, **PostgreSQL (async SQLAlchemy)**, **LangGraph**, and **React + Vite**, packaged with **Docker Compose**.

---

## Key Features & Security Guardrails

* **Tenant & Role Isolation + QueryRail SQL Guardrails:** All order, payment, refund, and chat queries filter strictly by the JWT-authenticated `user_id` (`get_current_user`). The LLM never supplies `user_id` as a tool parameter. Flexible Text-to-SQL reads (`query_my_data`) and refund write statements pass through **QueryRail** AST validation (`sqlglot`) with per-table/column allowlists, mandatory `user_id` scoping, tautology/comment blocking, and `LIMIT` caps.
* **Deterministic Refund Rules (enforced in Python):**
  * Only `delivered` orders can be refunded.
  * Standard return window: `RETURN_WINDOW_DAYS=14` days from delivery.
  * Auto-approval cap: orders `<= ₹2,000` (`AUTO_REFUND_LIMIT_INR`) are `auto_approved` and update `Payment.payment_status`; higher amounts become `pending_approval`.
  * Explicit confirmation gate required before `submit_refund_request` writes to the database.
* **Input & Output Guardrails:**
  * Blocks prompt injections, SQL/table probing (`admin_secrets`, `password_hash`), and off-topic coding requests before routing.
  * Sanitizes web search queries (`search_public_info`) against PII/API-key exfiltration and wraps search snippets as untrusted data.
  * Redacts secrets/canaries/JWTs in `output_guardrail`.
  * Optional **TypeSafe Jev** (`typesafe-sdk`, `system_one` + `Noul` decision probabilities) for input/output guardrails and simple vs. complex routing via `TYPESAFE_API_KEY` / `JEV_MODEL`.
* **Live DB Tables Explorer (`/tables`):** Inspect `users` (excluding `password_hash`), `products`, `orders`, `payments`, `refund_requests`, and `chat_messages`. Set `ENABLE_TABLES_EXPLORER=false` before adversarial testing.

---

## Agent Workflow

Open [`docs/agent_workflow.html`](docs/agent_workflow.html) in any browser for an interactive, animated visualization of the execution paths (`Complex + Replan`, `Simple Query`, and `Blocked Guardrail`), or fetch the live Mermaid graph from `GET /agent/workflow`.

```
START
  └─▶ input_guardrail (regex + TypeSafe Jev / GuardrailDecision)
        └─▶ context_manager (system prompt + last 10 chat turns)
              └─▶ router (TypeSafe Jev / RouteDecision)
                    ├─ blocked ──────────────────────▶ output_guardrail ─▶ END
                    ├─ simple  ─▶ simple_answer ─────▶ output_guardrail ─▶ END
                    └─ complex ─▶ planner ◀─(replan)─┐
                                     │               │
                                tool_caller ──▶ evaluator
                                                     │ (sufficient)
                                                     ▼
                                            answer_generation ─▶ output_guardrail ─▶ END
```

---

## Project Structure

```
orderdesk/
├── docker-compose.yml
├── README.md
├── docs/
│   └── agent_workflow.html       # Interactive animated workflow visualizer
├── frontend/                     # React + Vite UI (Chat + /tables explorer)
│   ├── Dockerfile
│   ├── package.json
│   ├── vite.config.js
│   └── src/
│       ├── App.jsx
│       ├── App.css
│       ├── TablesPage.jsx
│       └── main.jsx
└── backend/                      # FastAPI + Async SQLAlchemy + LangGraph
    ├── Dockerfile
    ├── requirements.txt
    ├── .env.example
    ├── main.py
    ├── database.py
    ├── models.py
    ├── schema.py
    ├── seed.py
    ├── api/
    │   ├── auth.py               # /auth/register, /auth/login, /auth/me, /auth/logout
    │   ├── products.py           # /products
    │   ├── orders.py             # /orders, /orders/{id}/payment
    │   ├── refunds.py            # /refunds
    │   ├── chat.py               # /chat, /chat/history, /chat/reset
    │   └── tables.py             # /tables (safe DB inspector)
    └── agent/
        ├── schemas.py            # Pydantic decisions & LangGraph AgentState
        ├── prompts.py            # Jev, system, router, planner, evaluator prompts
        ├── guardrails.py         # Input/output/search guardrails & QueryRail policies
        ├── tools.py              # DB tools, QueryRail SQL tool, sanitized web search
        ├── nodes.py              # LangGraph nodes
        └── graphs.py             # Compiled StateGraph + run_orderdesk_agent
```

---

## Quickstart (Docker Compose)

1. **Create `backend/.env` from the template** and set your `JWT_SECRET_KEY` and `OPENAI_API_KEY` (or `GEMINI_API_KEY`):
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
