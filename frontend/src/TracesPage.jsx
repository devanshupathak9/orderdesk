import { useCallback, useEffect, useMemo, useState } from "react";

const NODE_META = {
  confirmation_gate: { label: "Confirmation gate", kind: "gate" },
  input_guardrail: { label: "Input guardrail", kind: "guard" },
  context_manager: { label: "Context & memory", kind: "plain" },
  router: { label: "Router", kind: "plain" },
  simple_answer: { label: "Direct answer", kind: "llm" },
  planner: { label: "Planner", kind: "llm" },
  tool_caller: { label: "Tool calls", kind: "tool" },
  evaluator: { label: "Evaluator", kind: "llm" },
  answer_generation: { label: "Answer", kind: "llm" },
  output_guardrail: { label: "Output guardrail", kind: "guard" },
};

const FILTERS = [
  ["all", "All runs"],
  ["blocked", "Blocked"],
  ["refunds", "Refund actions"],
  ["errors", "Errors"],
];

function buildUrl(apiBaseUrl, path) {
  const base = (apiBaseUrl || "").trim().replace(/\/+$/, "");
  return base ? `${base}${path}` : `/api${path}`;
}

function timeAgo(iso) {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return new Date(iso).toLocaleDateString();
}

function fmtMs(ms) {
  if (ms == null) return "";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
}

function runOutcome(t) {
  if (t.error) return { label: "error", tone: "bad" };
  if (t.blocked) return { label: t.block_category || "blocked", tone: "warn" };
  if (t.route === "confirmation") return { label: "confirmation", tone: "accent" };
  return { label: t.route || "—", tone: "muted" };
}

function JsonBlock({ value }) {
  return <pre className="trace-json">{JSON.stringify(value, null, 2)}</pre>;
}

function StepBody({ step }) {
  const d = step.data || {};
  switch (step.node) {
    case "confirmation_gate":
      return (
        <div className="step-facts">
          <span className={`hint-chip ${d.decision === "confirmed" ? "good" : "muted"}`}>
            {String(d.decision || "").replace(/_/g, " ")}
          </span>
          {d.order_id != null && <span className="mono-tag">order #{d.order_id}</span>}
          {d.result && <JsonBlock value={d.result} />}
        </div>
      );
    case "input_guardrail": {
      const g = d.input_guardrail || {};
      return (
        <div className="step-facts">
          <span className={`hint-chip ${g.allowed === false ? "bad" : "good"}`}>
            {g.allowed === false ? `blocked · ${g.category}` : "allowed"}
          </span>
          {g.reason && <span className="step-text">{g.reason}</span>}
          {g.jev_scores && <JsonBlock value={g.jev_scores} />}
        </div>
      );
    }
    case "router":
      return (
        <div className="step-facts">
          <span className="trace-chip route-complex">{d.route}</span>
          <span className="step-text">{d.route_reason}</span>
        </div>
      );
    case "context_manager": {
      const m = d.memory || {};
      const skills = d.active_skills || [];
      return (
        <div className="step-facts col">
          <span className="step-text">
            {d.history_turns} recent turn(s) in context
            {m.summary_in_context ? " · rolling summary included" : ""}
            {m.rolled_messages ? ` · ${m.rolled_messages} older message(s) summarised now` : ""}
          </span>
          {skills.length > 0 && (
            <div className="step-facts">
              <span className="hint-chip good">procedural skills</span>
              {skills.map((sk) => (
                <span key={sk} className="trace-chip route-complex">
                  {sk}
                </span>
              ))}
            </div>
          )}
          {(m.flags || []).length > 0 && (
            <div className="step-facts">
              <span className="hint-chip warn">dropped from summary</span>
              {[...new Set(m.flags.map((f) => String(f).split(":").pop()))].map((f) => (
                <span key={f} className="trace-chip blocked">
                  {f.replace(/_/g, " ")}
                </span>
              ))}
            </div>
          )}
          {m.summary && <p className="step-reply">{m.summary}</p>}
          {m.error && <span className="hint-chip bad">summary error: {m.error}</span>}
        </div>
      );
    }
    case "planner":
      return (
        <div className="step-facts col">
          {d.planner_reasoning && <span className="step-text">{d.planner_reasoning}</span>}
          {(d.plan || []).length === 0 ? (
            <span className="step-text muted">No tool calls planned.</span>
          ) : (
            (d.plan || []).map((p, i) => (
              <code key={i} className="call-line">
                {p.tool_name}(
                {Object.entries(p)
                  .filter(([k, v]) => k !== "tool_name" && v !== null && v !== undefined)
                  .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
                  .join(", ")}
                )
              </code>
            ))
          )}
        </div>
      );
    case "tool_caller":
      return (
        <div className="step-facts col">
          {(d.tool_calls || []).map((tc, i) => (
            <details key={i} className="tool-result" open={i === 0}>
              <summary>
                <code>{tc.tool}</code>
                {tc.result?.error ? (
                  <span className="hint-chip bad">error</span>
                ) : tc.result?.allowed === false ? (
                  <span className="hint-chip warn">not permitted</span>
                ) : tc.result?.status ? (
                  <span className="hint-chip muted">{String(tc.result.status).replace(/_/g, " ")}</span>
                ) : null}
              </summary>
              <JsonBlock value={tc.result} />
            </details>
          ))}
        </div>
      );
    case "evaluator":
      return (
        <div className="step-facts">
          <span className={`hint-chip ${d.is_sufficient ? "good" : "warn"}`}>
            {d.is_sufficient ? "sufficient" : "replan"}
          </span>
          {d.evaluator_feedback && <span className="step-text">{d.evaluator_feedback}</span>}
        </div>
      );
    case "simple_answer":
    case "answer_generation":
      return <p className="step-reply">{d.draft_reply}</p>;
    case "output_guardrail":
      return <p className="step-reply">{d.final_reply}</p>;
    default:
      return <JsonBlock value={d} />;
  }
}

export default function TracesPage({ apiBaseUrl, onNavigateChat, onNavigateTables, isAuthenticated }) {
  const [data, setData] = useState({ stats: {}, traces: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [selectedId, setSelectedId] = useState(
    () => new URLSearchParams(window.location.search).get("id") || ""
  );
  const [detail, setDetail] = useState(null);

  const fetchList = useCallback(async () => {
    try {
      const res = await fetch(buildUrl(apiBaseUrl, "/traces?limit=300"));
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      setData(await res.json());
      setError("");
    } catch (err) {
      setError(err.message || "Could not load traces");
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl]);

  useEffect(() => {
    fetchList();
    if (!autoRefresh) return undefined;
    const t = setInterval(fetchList, 5000);
    return () => clearInterval(t);
  }, [fetchList, autoRefresh]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    const url = new URL(window.location.href);
    url.searchParams.set("id", selectedId);
    window.history.replaceState({}, "", url);
    let cancelled = false;
    fetch(buildUrl(apiBaseUrl, `/traces/${encodeURIComponent(selectedId)}`))
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => !cancelled && setDetail(d))
      .catch(() => !cancelled && setDetail(null));
    return () => {
      cancelled = true;
    };
  }, [selectedId, apiBaseUrl]);

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (data.traces || []).filter((t) => {
      if (filter === "blocked" && !t.blocked) return false;
      if (filter === "errors" && !t.error) return false;
      if (
        filter === "refunds" &&
        !(t.route === "confirmation" || (t.tools_used || []).includes("submit_refund_request"))
      )
        return false;
      if (!q) return true;
      return [t.user_message, t.user_email, t.trace_id, t.session_id, (t.tools_used || []).join(" ")]
        .join(" ")
        .toLowerCase()
        .includes(q);
    });
  }, [data, filter, search]);

  const stats = data.stats || {};

  return (
    <div className="tables-shell">
      <header className="tables-topbar">
        <div className="tables-brand">
          <div className="brand-mark small" aria-hidden="true">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M3 12h4l3-9 4 18 3-9h4" />
            </svg>
          </div>
          <div>
            <h1>Agent traces</h1>
            <p className="session-sub">Every agent run, node by node · prompts and secrets are never recorded</p>
          </div>
        </div>
        <div className="topbar-controls">
          <div className="nav-segment" role="navigation" aria-label="Primary view">
            <button type="button" className="nav-seg-btn" onClick={onNavigateChat}>
              {isAuthenticated ? "Chat" : "Sign in"}
            </button>
            <button type="button" className="nav-seg-btn" onClick={onNavigateTables}>
              Tables
            </button>
            <button type="button" className="nav-seg-btn active">
              Traces
            </button>
          </div>
          <label className="auto-toggle">
            <input type="checkbox" checked={autoRefresh} onChange={(e) => setAutoRefresh(e.target.checked)} />
            Live
          </label>
        </div>
      </header>

      <div className="tables-content">
        <div className="public-banner">
          <strong>Public audit view, by design.</strong> Anyone can see these runs so testers can verify
          what the agent decided. System prompts, keys and internal secrets are never stored here.
        </div>

        <div className="stats-row">
          <div className="stat-card">
            <span className="stat-label">Agent runs</span>
            <strong className="stat-value">{stats.total_runs ?? 0}</strong>
          </div>
          <div className="stat-card">
            <span className="stat-label">Blocked by guardrails</span>
            <strong className="stat-value">{stats.blocked_runs ?? 0}</strong>
          </div>
          <div className="stat-card">
            <span className="stat-label">Avg latency</span>
            <strong className="stat-value">{fmtMs(stats.avg_latency_ms ?? 0)}</strong>
          </div>
          <div className="stat-card guard-card">
            <span className="stat-label">Refund rule</span>
            <span className="guard-note">
              Filed only by the <code>confirmation_gate</code> after a plain “yes”
            </span>
          </div>
        </div>

        <div className="tables-toolbar">
          <div className="table-pills" role="tablist">
            {FILTERS.map(([key, label]) => (
              <button
                key={key}
                type="button"
                className={`table-pill${filter === key ? " active" : ""}`}
                onClick={() => setFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="search-wrap">
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter by message, email, tool, trace id…"
            />
          </div>
        </div>

        {error && <div className="error-banner">{error}</div>}

        <div className="traces-layout">
          <div className="trace-list">
            {loading && visible.length === 0 ? (
              <div className="table-empty">Loading traces…</div>
            ) : visible.length === 0 ? (
              <div className="table-empty">No agent runs yet. Send a chat message to create one.</div>
            ) : (
              visible.map((t) => {
                const o = runOutcome(t);
                return (
                  <button
                    key={t.trace_id}
                    type="button"
                    className={`trace-row${selectedId === t.trace_id ? " active" : ""}`}
                    onClick={() => setSelectedId(t.trace_id)}
                  >
                    <div className="trace-row-top">
                      <span className={`hint-chip ${o.tone}`}>{o.label}</span>
                      <span className="trace-when">{timeAgo(t.created_at)}</span>
                    </div>
                    <div className="trace-msg">{t.user_message}</div>
                    <div className="trace-row-foot">
                      <span>{t.user_email}</span>
                      <span className="dot-sep">·</span>
                      <span>{t.step_count} steps</span>
                      <span className="dot-sep">·</span>
                      <span>{fmtMs(t.latency_ms)}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>

          <div className="trace-detail">
            {!detail ? (
              <div className="table-empty">Select a run to see each step the agent took.</div>
            ) : (
              <>
                <div className="detail-head">
                  <div>
                    <div className="detail-title">“{detail.user_message}”</div>
                    <div className="trace-row-foot">
                      <span className="mono-tag">{detail.trace_id}</span>
                      <span>{detail.user_email}</span>
                      <span className="dot-sep">·</span>
                      <span className="mono-tag">{detail.session_id}</span>
                      <span className="dot-sep">·</span>
                      <span>{fmtMs(detail.latency_ms)}</span>
                      {detail.model && <span className="mono-tag">{detail.model}</span>}
                    </div>
                  </div>
                  {detail.error && <span className="hint-chip bad">error: {detail.error}</span>}
                </div>

                <ol className="step-timeline">
                  {(detail.steps || []).map((s, i) => {
                    const meta = NODE_META[s.node] || { label: s.node, kind: "plain" };
                    return (
                      <li key={i} className={`step kind-${meta.kind}`}>
                        <div className="step-head">
                          <span className="step-dot" />
                          <strong>{meta.label}</strong>
                          <code className="step-node">{s.node}</code>
                          <span className="step-ms">{fmtMs(s.ms)}</span>
                        </div>
                        <div className="step-body">
                          <StepBody step={s} />
                        </div>
                      </li>
                    );
                  })}
                </ol>

                <div className="final-reply">
                  <span className="stat-label">Reply sent to customer</span>
                  <p>{detail.final_reply}</p>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
