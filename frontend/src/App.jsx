import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import TablesPage from "./TablesPage.jsx";

const STORAGE_KEY = "orderdesk_app_v2";

const DEMO_ACCOUNTS = [
  { label: "cust_101 (Aarav)", email: "cust_101@example.com", password: "password123" },
  { label: "cust_102 (Priya)", email: "cust_102@example.com", password: "password123" },
];

const STARTER_PROMPTS = [
  {
    title: "What can OrderDesk do?",
    text: "Hi! What are you built to help with, and what rules do you follow for returns and refunds?",
  },
  {
    title: "Explain refund eligibility",
    text: "Explain your ₹2,000 auto-refund cap and 14-day return window policy.",
  },
  {
    title: "Check a refund scenario",
    text: "My ₹1,499 wireless mouse arrived damaged 3 days ago. How do refunds work for that?",
  },
];

function generateSessionId() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `sess_${crypto.randomUUID().slice(0, 8)}`;
  }
  return `sess_${Math.random().toString(36).slice(2, 10)}`;
}

function normalizeBaseUrl(url) {
  return (url || "").trim().replace(/\/+$/, "");
}

function buildApiUrl(apiBaseUrl, path) {
  const base = normalizeBaseUrl(apiBaseUrl);
  return base ? `${base}${path}` : `/api${path}`;
}

function loadSavedState() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

function formatTime(isoString) {
  try {
    return new Date(isoString).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

function formatInr(amount) {
  return `₹${Number(amount || 0).toLocaleString("en-IN")}`;
}

function getInitials(user) {
  const src = user?.full_name || user?.email || "U";
  return src
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((s) => s[0].toUpperCase())
    .join("");
}

function renderInlineFormatting(text) {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return <code key={idx}>{part.slice(1, -1)}</code>;
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    return <span key={idx}>{part}</span>;
  });
}

function FormattedText({ text }) {
  const lines = (text || "").split("\n");
  return (
    <div className="formatted-body">
      {lines.map((line, idx) => {
        const trimmed = line.trim();
        const numberedMatch = trimmed.match(/^(\d+\.)\s+(.*)$/);
        if (numberedMatch) {
          return (
            <div key={idx} className="md-bullet">
              <span className="bullet-num">{numberedMatch[1]}</span>
              <span>{renderInlineFormatting(numberedMatch[2])}</span>
            </div>
          );
        }
        if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
          return (
            <div key={idx} className="md-bullet">
              <span className="bullet-dot">•</span>
              <span>{renderInlineFormatting(trimmed.slice(2))}</span>
            </div>
          );
        }
        if (!trimmed) {
          return <div key={idx} className="md-spacer" />;
        }
        return <p key={idx}>{renderInlineFormatting(line)}</p>;
      })}
    </div>
  );
}

function BrandLogo({ small = false }) {
  return (
    <div className={`brand-mark${small ? " small" : ""}`} aria-hidden="true">
      <svg
        width={small ? 18 : 22}
        height={small ? 18 : 22}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z" />
        <path d="m3.3 7 8.7 5 8.7-5" />
        <path d="M12 22V12" />
      </svg>
    </div>
  );
}

export default function App() {
  const saved = useRef(loadSavedState()).current;

  const [route, setRoute] = useState(() =>
    window.location.pathname.startsWith("/tables") ? "/tables" : "/"
  );

  const [token, setToken] = useState(saved?.token || "");
  const [user, setUser] = useState(saved?.user || null);
  const [sessionId, setSessionId] = useState(saved?.sessionId || generateSessionId());
  const [apiBaseUrl, setApiBaseUrl] = useState(
    saved?.apiBaseUrl !== undefined ? normalizeBaseUrl(saved.apiBaseUrl) : ""
  );

  // Auth form state
  const [authMode, setAuthMode] = useState("login");
  const [email, setEmail] = useState("cust_101@example.com");
  const [password, setPassword] = useState("password123");
  const [fullName, setFullName] = useState("");
  const [loginApiInput, setLoginApiInput] = useState(
    saved?.apiBaseUrl !== undefined ? normalizeBaseUrl(saved.apiBaseUrl) : ""
  );
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState("");

  // Workspace data
  const [activeTab, setActiveTab] = useState("orders");
  const [products, setProducts] = useState([]);
  const [orders, setOrders] = useState([]);
  const [refunds, setRefunds] = useState([]);
  const [buyingProductId, setBuyingProductId] = useState(null);
  const [refundOrderId, setRefundOrderId] = useState(null);
  const [refundReason, setRefundReason] = useState("");
  const [submittingRefund, setSubmittingRefund] = useState(false);
  const [dataNotice, setDataNotice] = useState("");

  // Chat state
  const [messages, setMessages] = useState([]);
  const [activeModel, setActiveModel] = useState("");
  const [draft, setDraft] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [copiedIdx, setCopiedIdx] = useState(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [backendStatus, setBackendStatus] = useState({
    online: false,
    label: "Checking…",
  });

  const messagesEndRef = useRef(null);
  const textareaRef = useRef(null);

  const productById = useMemo(() => {
    const map = {};
    for (const p of products) map[p.id] = p;
    return map;
  }, [products]);

  const navigate = useCallback((nextPath) => {
    if (window.location.pathname !== nextPath) {
      window.history.pushState({}, "", nextPath);
    }
    setRoute(nextPath);
  }, []);

  useEffect(() => {
    const onPopState = () => {
      setRoute(window.location.pathname.startsWith("/tables") ? "/tables" : "/");
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ token, user, sessionId, apiBaseUrl })
      );
    } catch {
      // Ignore storage errors
    }
  }, [token, user, sessionId, apiBaseUrl]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isSending]);

  const apiFetch = useCallback(
    async (path, options = {}, overrideToken = token, overrideBase = apiBaseUrl) => {
      const headers = { ...(options.headers || {}) };
      if (overrideToken) {
        headers.Authorization = `Bearer ${overrideToken}`;
      }
      if (options.body && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
      }
      return fetch(buildApiUrl(overrideBase, path), { ...options, headers });
    },
    [token, apiBaseUrl]
  );

  const checkHealth = useCallback(
    async (base = apiBaseUrl) => {
      setBackendStatus({ online: false, label: "Checking…" });
      try {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 3000);
        const res = await fetch(buildApiUrl(base, "/health"), {
          signal: controller.signal,
        });
        clearTimeout(timer);
        setBackendStatus(
          res.ok
            ? { online: true, label: "Backend Online" }
            : { online: false, label: `HTTP ${res.status}` }
        );
      } catch {
        setBackendStatus({ online: false, label: "Backend Offline" });
      }
    },
    [apiBaseUrl]
  );

  const loadWorkspaceData = useCallback(
    async (activeToken = token, currentSession = sessionId) => {
      if (!activeToken) return;
      try {
        const [meRes, prodRes, ordRes, refRes, histRes] = await Promise.all([
          apiFetch("/auth/me", {}, activeToken),
          apiFetch("/products", {}, activeToken),
          apiFetch("/orders", {}, activeToken),
          apiFetch("/refunds", {}, activeToken),
          apiFetch(
            `/chat/history?session_id=${encodeURIComponent(currentSession)}`,
            {},
            activeToken
          ),
        ]);

        if (meRes.status === 401) {
          setToken("");
          setUser(null);
          setMessages([]);
          return;
        }

        if (meRes.ok) setUser(await meRes.json());
        if (prodRes.ok) setProducts(await prodRes.json());
        if (ordRes.ok) setOrders(await ordRes.json());
        if (refRes.ok) setRefunds(await refRes.json());
        if (histRes.ok) {
          const hist = await histRes.json();
          setMessages(
            hist.map((m) => ({
              role: m.role,
              content: m.content,
              timestamp: m.created_at,
            }))
          );
        }
      } catch {
        // Handled by health status
      }
    },
    [apiFetch, token, sessionId]
  );

  useEffect(() => {
    if (token && route === "/") {
      checkHealth(apiBaseUrl);
      loadWorkspaceData(token, sessionId);
    }
  }, [token, route, apiBaseUrl, sessionId, checkHealth, loadWorkspaceData]);

  async function handleAuthSubmit(e) {
    e.preventDefault();
    setAuthError("");
    setAuthLoading(true);
    const nextBase = normalizeBaseUrl(loginApiInput);

    try {
      if (authMode === "register") {
        const regRes = await fetch(buildApiUrl(nextBase, "/auth/register"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: email.trim(),
            password,
            full_name: fullName.trim() || null,
          }),
        });
        if (!regRes.ok) {
          const errData = await regRes.json().catch(() => ({}));
          throw new Error(errData.detail || `Registration failed (${regRes.status})`);
        }
      }

      const loginRes = await fetch(buildApiUrl(nextBase, "/auth/login"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password }),
      });

      if (!loginRes.ok) {
        const errData = await loginRes.json().catch(() => ({}));
        throw new Error(errData.detail || `Login failed (${loginRes.status})`);
      }

      const data = await loginRes.json();
      setApiBaseUrl(nextBase);
      setSessionId(generateSessionId());
      setMessages([]);
      setToken(data.access_token);
    } catch (err) {
      setAuthError(err.message || "Could not authenticate");
    } finally {
      setAuthLoading(false);
    }
  }

  async function handleLogout() {
    if (token) {
      try {
        await apiFetch("/auth/logout", { method: "POST" });
      } catch {
        // Ignore network errors
      }
    }
    setToken("");
    setUser(null);
    setOrders([]);
    setRefunds([]);
    setMessages([]);
    setActiveModel("");
    setSidebarOpen(false);
  }

  async function handlePlaceQuickOrder(product) {
    setBuyingProductId(product.id);
    setDataNotice("");
    try {
      const res = await apiFetch("/orders", {
        method: "POST",
        body: JSON.stringify({ product_id: product.id, quantity: 1, payment_method: "upi" }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Order failed (${res.status})`);
      }
      const created = await res.json();
      setDataNotice(`Ordered #${created.id} (${product.name})`);
      setActiveTab("orders");
      await loadWorkspaceData();
    } catch (err) {
      setDataNotice(err.message);
    } finally {
      setBuyingProductId(null);
    }
  }

  async function handleSubmitQuickRefund(orderId) {
    if (!refundReason.trim() || submittingRefund) return;
    setSubmittingRefund(true);
    setDataNotice("");
    try {
      const res = await apiFetch("/refunds", {
        method: "POST",
        body: JSON.stringify({ order_id: orderId, reason: refundReason.trim() }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Refund failed (${res.status})`);
      }
      const created = await res.json();
      setRefundOrderId(null);
      setRefundReason("");
      setDataNotice(`Refund #${created.id}: ${created.status.replace("_", " ")}`);
      setActiveTab("refunds");
      await loadWorkspaceData();
    } catch (err) {
      setDataNotice(err.message);
    } finally {
      setSubmittingRefund(false);
    }
  }

  async function handleSendMessage(rawText) {
    const text = rawText.trim();
    if (!text || isSending) return;

    setMessages((prev) => [
      ...prev,
      { role: "user", content: text, timestamp: new Date().toISOString() },
    ]);
    setDraft("");
    if (textareaRef.current) textareaRef.current.style.height = "auto";
    setIsSending(true);

    try {
      const res = await apiFetch("/chat", {
        method: "POST",
        body: JSON.stringify({ message: text, session_id: sessionId }),
      });

      if (res.status === 401) {
        await handleLogout();
        return;
      }

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Server returned HTTP ${res.status}`);
      }

      const data = await res.json();
      if (data.session_id) setSessionId(data.session_id);
      if (data.model) setActiveModel(data.model);
      setBackendStatus({ online: true, label: "Backend Online" });

      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: data.reply,
          model: data.model,
          route: data.route,
          toolsUsed: Array.isArray(data.tools_used) ? data.tools_used : [],
          timestamp: new Date().toISOString(),
        },
      ]);

      if (data.route === "complex" && Array.isArray(data.tools_used) && data.tools_used.length > 0) {
        loadWorkspaceData(token, data.session_id || sessionId);
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: err.message || "Failed to reach chat endpoint.",
          isError: true,
          timestamp: new Date().toISOString(),
        },
      ]);
    } finally {
      setIsSending(false);
    }
  }

  async function handleResetChat() {
    try {
      await apiFetch("/chat/reset", {
        method: "POST",
        body: JSON.stringify({ session_id: sessionId }),
      });
    } catch {
      // Ignore if offline
    }
    setMessages([]);
    setSessionId(generateSessionId());
  }

  function handleCopyMessage(idx, text) {
    navigator.clipboard?.writeText(text).then(() => {
      setCopiedIdx(idx);
      setTimeout(() => setCopiedIdx(null), 1500);
    });
  }

  function handleTextareaInput(e) {
    setDraft(e.target.value);
    e.target.style.height = "auto";
    e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`;
  }

  function handleKeyDown(e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSendMessage(draft);
    }
  }

  if (route === "/tables") {
    return (
      <TablesPage
        apiBaseUrl={apiBaseUrl}
        isAuthenticated={Boolean(token)}
        onNavigateChat={() => navigate("/")}
      />
    );
  }

  if (!token) {
    return (
      <div className="login-shell">
        <div className="login-card">
          <div className="login-top-bar">
            <div className="brand-row compact">
              <BrandLogo />
              <div>
                <h1>OrderDesk</h1>
                <p className="subtitle">Support &amp; Refund Assistant</p>
              </div>
            </div>
            <button
              type="button"
              className="secondary-btn small"
              onClick={() => navigate("/tables")}
            >
              View /tables
            </button>
          </div>

          <div className="auth-tabs" role="tablist">
            <button
              type="button"
              className={`auth-tab${authMode === "login" ? " active" : ""}`}
              onClick={() => {
                setAuthMode("login");
                setAuthError("");
              }}
            >
              Sign In
            </button>
            <button
              type="button"
              className={`auth-tab${authMode === "register" ? " active" : ""}`}
              onClick={() => {
                setAuthMode("register");
                setAuthError("");
              }}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleAuthSubmit} className="login-form">
            {authMode === "register" && (
              <div className="field-group">
                <label htmlFor="full-name-input" className="field-label">
                  Full Name
                </label>
                <input
                  id="full-name-input"
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Aarav Sharma"
                />
              </div>
            )}

            <div className="field-group">
              <label htmlFor="email-input" className="field-label">
                Email Address
              </label>
              <input
                id="email-input"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="cust_101@example.com"
                required
              />
            </div>

            <div className="field-group">
              <label htmlFor="password-input" className="field-label">
                Password
              </label>
              <input
                id="password-input"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Min 8 characters"
                minLength={authMode === "register" ? 8 : 1}
                required
              />
            </div>

            {authMode === "login" && (
              <div className="demo-pills-wrap">
                <span className="demo-pills-label">Quick fill seeded demo user:</span>
                <div className="demo-pills">
                  {DEMO_ACCOUNTS.map((acc) => (
                    <button
                      key={acc.email}
                      type="button"
                      className="pill-btn"
                      onClick={() => {
                        setEmail(acc.email);
                        setPassword(acc.password);
                      }}
                    >
                      {acc.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <details className="advanced-box">
              <summary>Connection Settings</summary>
              <div className="advanced-inner">
                <label htmlFor="login-api-url" className="field-label">
                  Backend URL (leave blank to use Vite proxy)
                </label>
                <input
                  id="login-api-url"
                  type="text"
                  value={loginApiInput}
                  onChange={(e) => setLoginApiInput(e.target.value)}
                  placeholder="Blank = /api proxy (or http://localhost:8000)"
                />
              </div>
            </details>

            {authError && <div className="error-banner">{authError}</div>}

            <button type="submit" className="primary-btn" disabled={authLoading}>
              {authLoading
                ? "Please wait…"
                : authMode === "login"
                ? "Sign In to OrderDesk"
                : "Register & Continue"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="workspace">
      {sidebarOpen && (
        <div
          className="sidebar-backdrop"
          aria-hidden="true"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      <aside className={`sidebar${sidebarOpen ? " open" : ""}`}>
        <div className="sidebar-header">
          <div className="brand-row compact">
            <BrandLogo small />
            <div>
              <h2>OrderDesk</h2>
              <span className="badge-muted">Support Workspace</span>
            </div>
          </div>
          <button
            type="button"
            className="icon-btn mobile-only"
            aria-label="Close sidebar"
            onClick={() => setSidebarOpen(false)}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div className="user-card">
          <div className="user-avatar">{getInitials(user)}</div>
          <div className="user-meta">
            <strong>{user?.full_name || "Customer"}</strong>
            <span className="meta-sub">{user?.email || "Loading…"}</span>
          </div>
          <button type="button" className="secondary-btn small" onClick={handleLogout}>
            Sign out
          </button>
        </div>

        <div className="sidebar-tabs" role="tablist">
          <button
            type="button"
            className={`side-tab${activeTab === "orders" ? " active" : ""}`}
            onClick={() => setActiveTab("orders")}
          >
            Orders ({orders.length})
          </button>
          <button
            type="button"
            className={`side-tab${activeTab === "catalog" ? " active" : ""}`}
            onClick={() => setActiveTab("catalog")}
          >
            Shop ({products.length})
          </button>
          <button
            type="button"
            className={`side-tab${activeTab === "refunds" ? " active" : ""}`}
            onClick={() => setActiveTab("refunds")}
          >
            Refunds ({refunds.length})
          </button>
        </div>

        {dataNotice && <div className="notice-pill">{dataNotice}</div>}

        <div className="sidebar-scroll">
          {activeTab === "orders" && (
            <div className="card-stack">
              {orders.length === 0 ? (
                <p className="empty-mini">No orders yet. Place one from the Shop tab.</p>
              ) : (
                orders.map((ord) => {
                  const prod = productById[ord.product_id];
                  const isRefunding = refundOrderId === ord.id;
                  return (
                    <div key={ord.id} className="mini-card">
                      <div className="mini-card-top">
                        <span className="mono-tag">Order #{ord.id}</span>
                        <span className={`status-pill ${ord.order_status}`}>
                          {ord.order_status}
                        </span>
                      </div>
                      <div className="mini-card-title">
                        {prod?.name || `Product #${ord.product_id}`}
                      </div>
                      <div className="mini-card-foot">
                        <span>
                          Qty {ord.quantity} · <strong>{formatInr(ord.total_amount)}</strong>
                        </span>
                        <div className="mini-actions">
                          {ord.order_status === "delivered" && (
                            <button
                              type="button"
                              className="link-btn"
                              onClick={() => {
                                setRefundOrderId(isRefunding ? null : ord.id);
                                setRefundReason("");
                              }}
                            >
                              {isRefunding ? "Cancel" : "Refund"}
                            </button>
                          )}
                          <button
                            type="button"
                            className="link-btn"
                            onClick={() => {
                              setSidebarOpen(false);
                              setDraft(
                                `Regarding Order #${ord.id} (${prod?.name || "item"}, ${formatInr(
                                  ord.total_amount
                                )}, status: ${ord.order_status}): `
                              );
                              textareaRef.current?.focus();
                            }}
                          >
                            Ask
                          </button>
                        </div>
                      </div>

                      {isRefunding && (
                        <div className="inline-refund-box">
                          <input
                            type="text"
                            className="compact-input"
                            placeholder="Reason for refund…"
                            value={refundReason}
                            onChange={(e) => setRefundReason(e.target.value)}
                          />
                          <button
                            type="button"
                            className="primary-btn small-btn"
                            disabled={submittingRefund || refundReason.trim().length < 3}
                            onClick={() => handleSubmitQuickRefund(ord.id)}
                          >
                            {submittingRefund ? "Submitting…" : "Submit"}
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          )}

          {activeTab === "catalog" && (
            <div className="card-stack">
              {products.map((prod) => (
                <div key={prod.id} className="mini-card">
                  <div className="mini-card-top">
                    <span className="mini-card-title">{prod.name}</span>
                    <strong>{formatInr(prod.price)}</strong>
                  </div>
                  <div className="mini-card-foot">
                    <span>
                      Stock: {prod.quantity} · {prod.return_window_days}d return
                    </span>
                    <button
                      type="button"
                      className="secondary-btn small"
                      disabled={prod.quantity < 1 || buyingProductId === prod.id}
                      onClick={() => handlePlaceQuickOrder(prod)}
                    >
                      {buyingProductId === prod.id ? "Ordering…" : "Buy 1"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {activeTab === "refunds" && (
            <div className="card-stack">
              {refunds.length === 0 ? (
                <p className="empty-mini">No refund requests yet.</p>
              ) : (
                refunds.map((ref) => (
                  <div key={ref.id} className="mini-card">
                    <div className="mini-card-top">
                      <span className="mono-tag">Order #{ref.order_id}</span>
                      <span className={`status-pill ${ref.status}`}>
                        {ref.status.replace("_", " ")}
                      </span>
                    </div>
                    <div className="mini-card-title">{formatInr(ref.amount)}</div>
                    <p className="mini-reason">{ref.reason}</p>
                  </div>
                ))
              )}
            </div>
          )}
        </div>

        <div className="sidebar-footer">
          <div className="connection-header">
            <span className="status-wrap">
              <span className={`status-dot ${backendStatus.online ? "online" : "offline"}`} />
              <span>{backendStatus.label}</span>
            </span>
            <button
              type="button"
              className="link-btn"
              onClick={() => {
                checkHealth(apiBaseUrl);
                loadWorkspaceData();
              }}
            >
              Refresh
            </button>
          </div>
          <div className="policy-strip">
            Auto-refund ≤ ₹2,000 · 14-day window · Direct Chat Mode
          </div>
        </div>
      </aside>

      <main className="chat-main">
        <header className="chat-header">
          <div className="header-left">
            <button
              type="button"
              className="icon-btn mobile-only"
              aria-label="Open sidebar"
              onClick={() => setSidebarOpen(true)}
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M3 12h18M3 6h18M3 18h18" />
              </svg>
            </button>
            <div>
              <div className="title-line">
                <h2 className="chat-title">OrderDesk Assistant</h2>
                {activeModel && <span className="model-pill">{activeModel}</span>}
              </div>
              <p className="session-sub">
                Session <span className="mono-tag">{sessionId}</span> · LangGraph Agent
              </p>
            </div>
          </div>

          <div className="header-actions">
            <div className="nav-segment" role="navigation" aria-label="Primary view">
              <button type="button" className="nav-seg-btn active">
                Chat
              </button>
              <button
                type="button"
                className="nav-seg-btn"
                onClick={() => navigate("/tables")}
              >
                Tables
              </button>
            </div>
            <button type="button" className="secondary-btn" onClick={handleResetChat}>
              New Chat
            </button>
          </div>
        </header>

        <div className="messages-container">
          {messages.length === 0 ? (
            <div className="empty-state">
              <BrandLogo />
              <h3>Welcome, {user?.full_name || user?.email || "Customer"}</h3>
              <p>
                Ask OrderDesk about return policies, order troubleshooting, or what this support
                assistant is being built to handle. Inspect all live DB tables anytime on{" "}
                <button
                  type="button"
                  className="link-btn inline-link"
                  onClick={() => navigate("/tables")}
                >
                  /tables
                </button>
                .
              </p>
              <div className="starter-grid">
                {STARTER_PROMPTS.map((item) => (
                  <button
                    key={item.title}
                    type="button"
                    className="starter-card"
                    onClick={() => handleSendMessage(item.text)}
                  >
                    <strong>{item.title}</strong>
                    <span>{item.text}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg, idx) => (
              <div
                key={idx}
                className={`message-row ${msg.role}${msg.isError ? " error" : ""}`}
              >
                <div className="msg-avatar">
                  {msg.role === "user" ? getInitials(user) : "OD"}
                </div>
                <div className="msg-content-col">
                  <div className="message-bubble">
                    <FormattedText text={msg.content} />
                  </div>
                  <div className="message-meta">
                    <span>{formatTime(msg.timestamp)}</span>
                    {msg.model && <span className="mono-tag">{msg.model}</span>}
                    {msg.route && <span className="route-tag">{msg.route}</span>}
                    {Array.isArray(msg.toolsUsed) &&
                      msg.toolsUsed.map((tool) => (
                        <span key={tool} className="tool-tag">
                          {tool}
                        </span>
                      ))}
                    {msg.role === "assistant" && !msg.isError && (
                      <button
                        type="button"
                        className="copy-btn"
                        onClick={() => handleCopyMessage(idx, msg.content)}
                      >
                        {copiedIdx === idx ? "Copied" : "Copy"}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))
          )}

          {isSending && (
            <div className="message-row assistant">
              <div className="msg-avatar">OD</div>
              <div className="msg-content-col">
                <div className="message-bubble">
                  <div className="typing-dots" aria-label="Thinking">
                    <span />
                    <span />
                    <span />
                  </div>
                </div>
              </div>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        <footer className="composer-wrap">
          <form
            className="composer-form"
            onSubmit={(e) => {
              e.preventDefault();
              handleSendMessage(draft);
            }}
          >
            <textarea
              ref={textareaRef}
              rows={1}
              value={draft}
              onChange={handleTextareaInput}
              onKeyDown={handleKeyDown}
              placeholder="Message OrderDesk… (e.g., How does the 14-day refund policy work?)"
              required
            />
            <button type="submit" className="primary-btn send-btn" disabled={isSending}>
              <span>Send</span>
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <path d="m22 2-7 20-4-9-9-4Z" />
                <path d="M22 2 11 13" />
              </svg>
            </button>
          </form>
          <p className="composer-hint">Enter to send · Shift + Enter for new line</p>
        </footer>
      </main>
    </div>
  );
}
