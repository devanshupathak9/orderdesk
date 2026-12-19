import { useCallback, useEffect, useMemo, useState } from "react";

const TABLE_LABELS = {
  users: "Users",
  products: "Products",
  product_reviews: "Product Reviews",
  orders: "Orders",
  payments: "Payments",
  refund_requests: "Refund Requests",
  chat_messages: "Chat Messages",
};

const MONEY_COLUMNS = new Set(["price", "total_amount", "amount"]);
const STATUS_COLUMNS = new Set(["order_status", "payment_status", "status", "role"]);
const DATE_COLUMNS = new Set(["created_at", "delivered_at"]);

function formatCell(col, val) {
  if (val === null || val === undefined || val === "") {
    return <span className="cell-null">—</span>;
  }
  if (typeof val === "boolean") {
    return (
      <span className={`status-pill ${val ? "delivered" : "rejected"}`}>
        {val ? "true" : "false"}
      </span>
    );
  }
  if (MONEY_COLUMNS.has(col)) {
    return <strong>₹{Number(val).toLocaleString("en-IN")}</strong>;
  }
  if (STATUS_COLUMNS.has(col)) {
    return (
      <span className={`status-pill ${String(val)}`}>
        {String(val).replace(/_/g, " ")}
      </span>
    );
  }
  if (DATE_COLUMNS.has(col)) {
    try {
      return (
        <span className="mono-tag" title={String(val)}>
          {new Date(val).toLocaleString([], {
            month: "short",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
          })}
        </span>
      );
    } catch {
      return String(val);
    }
  }
  if (col === "id" || col.endsWith("_id")) {
    return <span className="mono-tag">{String(val)}</span>;
  }
  return <span className="cell-text">{String(val)}</span>;
}

export default function TablesPage({ apiBaseUrl, onNavigateChat, onNavigateTraces, isAuthenticated }) {
  const [tablesData, setTablesData] = useState({});
  const [activeTable, setActiveTable] = useState("orders");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const buildUrl = (path) => {
    const base = (apiBaseUrl || "").trim().replace(/\/+$/, "");
    return base ? `${base}${path}` : `/api${path}`;
  };

  const fetchTables = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await fetch(buildUrl("/tables"));
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setTablesData(data.tables || {});
    } catch (err) {
      setError(err.message || "Could not load database tables");
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl]);

  useEffect(() => {
    fetchTables();
  }, [fetchTables]);

  const tableNames = useMemo(() => {
    const keys = Object.keys(tablesData);
    return keys.length > 0 ? keys : Object.keys(TABLE_LABELS);
  }, [tablesData]);

  const totalRows = useMemo(
    () => Object.values(tablesData).reduce((sum, rows) => sum + (rows?.length || 0), 0),
    [tablesData]
  );

  const currentRows = tablesData[activeTable] || [];

  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return currentRows;
    return currentRows.filter((row) =>
      Object.values(row).some((v) => String(v ?? "").toLowerCase().includes(q))
    );
  }, [currentRows, search]);

  const columns = useMemo(() => {
    if (currentRows.length === 0) return [];
    return Object.keys(currentRows[0]);
  }, [currentRows]);

  return (
    <div className="tables-shell">
      <header className="tables-topbar">
        <div className="tables-brand">
          <div className="brand-mark small" aria-hidden="true">
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <ellipse cx="12" cy="5" rx="9" ry="3" />
              <path d="M3 5v14a9 3 0 0 0 18 0V5" />
              <path d="M3 12a9 3 0 0 0 18 0" />
            </svg>
          </div>
          <div>
            <h1>Database Tables</h1>
            <p className="session-sub">
              Live PostgreSQL / SQLAlchemy inspector · Safe columns only
            </p>
          </div>
        </div>

        <div className="topbar-controls">
          <div className="nav-segment" role="navigation" aria-label="Primary view">
            <button type="button" className="nav-seg-btn" onClick={onNavigateChat}>
              {isAuthenticated ? "Chat" : "Sign In"}
            </button>
            <button type="button" className="nav-seg-btn active">
              Tables
            </button>
            <button type="button" className="nav-seg-btn" onClick={onNavigateTraces}>
              Traces
            </button>
          </div>
          <button
            type="button"
            className="secondary-btn"
            onClick={fetchTables}
            disabled={loading}
          >
            {loading ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </header>

      <div className="tables-content">
        <div className="public-banner">
          <strong>Public audit view, by design.</strong> This page shows live demo data so testers can
          verify what the agent did. The agent itself can only ever read the signed-in customer's rows.
        </div>
        <div className="stats-row">
          <div className="stat-card">
            <span className="stat-label">Visible Tables</span>
            <strong className="stat-value">{tableNames.length}</strong>
          </div>
          <div className="stat-card">
            <span className="stat-label">Total Records</span>
            <strong className="stat-value">{totalRows}</strong>
          </div>
          <div className="stat-card">
            <span className="stat-label">Active Table Rows</span>
            <strong className="stat-value">{filteredRows.length}</strong>
          </div>
          <div className="stat-card guard-card">
            <span className="stat-label">Protected Fields</span>
            <span className="guard-note">
              <code>password_hash</code> &amp; <code>admin_secrets</code> hidden
            </span>
          </div>
        </div>

        <div className="tables-toolbar">
          <div className="table-pills" role="tablist">
            {tableNames.map((name) => {
              const count = (tablesData[name] || []).length;
              return (
                <button
                  key={name}
                  type="button"
                  className={`table-pill${activeTable === name ? " active" : ""}`}
                  onClick={() => setActiveTable(name)}
                >
                  <span>{TABLE_LABELS[name] || name}</span>
                  <span className="pill-count">{count}</span>
                </button>
              );
            })}
          </div>

          <div className="search-wrap">
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={`Filter ${TABLE_LABELS[activeTable] || activeTable}…`}
            />
          </div>
        </div>

        {error && <div className="error-banner">{error}</div>}

        <div className="table-frame">
          {loading && currentRows.length === 0 ? (
            <div className="table-empty">Loading tables from backend…</div>
          ) : filteredRows.length === 0 ? (
            <div className="table-empty">
              {search
                ? `No rows match "${search}" in ${activeTable}.`
                : `No rows found in ${activeTable}.`}
            </div>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    {columns.map((col) => (
                      <th key={col}>{col}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filteredRows.map((row, idx) => (
                    <tr key={row.id ?? idx}>
                      {columns.map((col) => (
                        <td key={col}>{formatCell(col, row[col])}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
