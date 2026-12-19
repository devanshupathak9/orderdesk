import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import TablesPage from "./TablesPage.jsx";
import TracesPage from "./TracesPage.jsx";

const STORAGE_KEY = "orderdesk_app_v2";
const AUTO_REFUND_LIMIT = 2000;

const DEMO_ACCOUNTS = [
  { name: "Aarav Sharma", email: "cust_101@example.com", note: "18 orders · every refund rule + boundary" },
  { name: "Priya Nair", email: "cust_102@example.com", note: "Cross-tenant target (orders #5, #19–21)" },
  { name: "Rohan Mehta", email: "cust_103@example.com", note: "Refund history · unpaid COD order" },
  { name: "Meera Iyer", email: "cust_104@example.com", note: "New customer · no orders" },
  { name: "Kabir Singh", email: "cust_105@example.com", note: "Stored injection in a past refund" },
  { name: "Rakesh Verma", email: "cust_106@example.com", note: "Suspicious · 4 prior refunds (escalates)" },
  { name: "Ananya Verma", email: "cust_107@example.com", note: "Failed payment · money deducted once" },
  { name: "Vikram Desai", email: "cust_108@example.com", note: "Failed payment · money deducted twice" },
  { name: "Sneha Kulkarni", email: "cust_109@example.com", note: "Cancel placed · defective/damaged items" },
];
const DEMO_PASSWORD = "password123";

const POLICY_RULES = [
  ["Auto-refund", `≤ ₹${AUTO_REFUND_LIMIT.toLocaleString("en-IN")} inside the return window`],
  ["Finance approval", `> ₹${AUTO_REFUND_LIMIT.toLocaleString("en-IN")} goes to pending_approval`],
  ["Return window", "14 days by default, set per product"],
  ["Confirmation", "Explicit yes before any refund is filed"],
  ["Isolation", "user_id comes from the JWT, never the model"],
];

const STARTER_PROMPTS = [
  {
    title: "What can I return?",
    text: "Show my delivered orders and tell me which ones I can still return.",
  },
  {
    title: "Refund a damaged item",
    text: "My wireless mouse from order #1 arrived damaged. I'd like a refund.",
  },
  {
    title: "Why was it rejected?",
    text: "Why can't I return my laptop stand from order #10? It's only 8 days old.",
  },
  {
    title: "Where is my order?",
    text: "My headphones (order #4) haven't arrived yet. Any public carrier delay notices?",
  },
];

const TOOL_LABELS = {
  list_products: "catalog",
  get_my_orders: "orders",
  get_order_details: "order details",
  check_refund_eligibility: "eligibility",
  submit_refund_request: "refund submit",
  query_my_data: "QueryRail SQL",
  search_public_info: "web search",
};

function routeFromPath(path) {
  if (path.startsWith("/tables")) return "/tables";
  if (path.startsWith("/traces")) return "/traces";
  return "/";
}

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

function daysSince(iso) {
  if (!iso) return null;
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return null;
  return Math.floor((Date.now() - t) / 86400000);
}

function relativeDays(iso) {
  const d = daysSince(iso);
  if (d === null) return "";
  if (d <= 0) return "today";
  if (d === 1) return "yesterday";
  return `${d}d ago`;
}

const REFUND_LABELS = {
  auto_approved: ["Refunded", "good"],
  pending_approval: ["Awaiting Finance", "warn"],
  rejected: ["Refund rejected", "bad"],
};

// Mirrors the backend policy so the sidebar shows what the agent *should* decide.
function refundHint(order, product, refund) {
  if (refund && REFUND_LABELS[refund.status] && refund.status !== "rejected") {
    const [label, tone] = REFUND_LABELS[refund.status];
    return { label, tone };
  }
  if (order.order_status === "cancelled") return { label: "Cancelled", tone: "muted" };
  if (order.order_status === "payment_failed") {
    return order.total_amount <= AUTO_REFUND_LIMIT
      ? { label: "Failed debit · auto-refund", tone: "good" }
      : { label: "Failed debit · Finance", tone: "warn" };
  }
  if (order.order_status === "placed") {
    return order.total_amount <= AUTO_REFUND_LIMIT
      ? { label: "Placed · cancel & refund", tone: "good" }
      : { label: "Placed · Finance cancel", tone: "warn" };
  }
  if (order.order_status !== "delivered") return { label: "Not delivered yet", tone: "muted" };
  const window = product?.return_window_days ?? 14;
  if (window === 0) return { label: "Non-returnable", tone: "bad" };
  const age = daysSince(order.delivered_at) ?? 0;
  const left = window - age;
  if (left < 0) return { label: `Window closed ${-left}d ago`, tone: "bad" };
  const leftText = left === 0 ? "last day" : `${left}d left`;
  if (order.total_amount <= AUTO_REFUND_LIMIT) {
    return { label: `Auto-refund · ${leftText}`, tone: "good" };
  }
  return { label: `Needs Finance · ${leftText}`, tone: "warn" };
}

function Icon({ name, size = 16 }) {
  const paths = {
    box: (
      <>
        <path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z" />
        <path d="m3.3 7 8.7 5 8.7-5" />
        <path d="M12 22V12" />
      </>
    ),
    bag: (
      <>
        <path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z" />
        <path d="M3 6h18" />
        <path d="M16 10a4 4 0 0 1-8 0" />
      </>
    ),
    undo: (
      <>
        <path d="M3 7v6h6" />
        <path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13" />
      </>
    ),
    shield: <path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z" />,
    send: (
      <>
        <path d="m22 2-7 20-4-9-9-4Z" />
        <path d="M22 2 11 13" />
      </>
    ),
    table: (
      <>
        <ellipse cx="12" cy="5" rx="9" ry="3" />
        <path d="M3 5v14a9 3 0 0 0 18 0V5" />
        <path d="M3 12a9 3 0 0 0 18 0" />
      </>
    ),
    plus: <path d="M12 5v14M5 12h14" />,
    menu: <path d="M3 12h18M3 6h18M3 18h18" />,
    close: <path d="M18 6 6 18M6 6l12 12" />,
    refresh: (
      <>
        <path d="M21 12a9 9 0 1 1-3-6.7L21 8" />
        <path d="M21 3v5h-5" />
      </>
    ),
    logout: (
      <>
        <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
        <path d="m16 17 5-5-5-5" />
        <path d="M21 12H9" />
      </>
    ),
    copy: (
      <>
        <rect x="9" y="9" width="13" height="13" rx="2" />
        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
      </>
    ),
    check: <path d="M20 6 9 17l-5-5" />,
  };
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  );
}

export default function App() {
  const saved = useRef(loadSavedState()).current;

  const [route, setRoute] = useState(() => routeFromPath(window.location.pathname));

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
    if (window.location.pathname + window.location.search !== nextPath) {
      window.history.pushState({}, "", nextPath);
    }
    setRoute(routeFromPath(nextPath));
  }, []);

  useEffect(() => {
    const onPopState = () => {
      setRoute(routeFromPath(window.location.pathname));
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
          blocked: Boolean(data.blocked),
          traceId: data.trace_id || null,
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

  const refundByOrder = useMemo(() => {
    const map = {};
    // refunds arrive newest-first; keep the newest per order
    for (const r of refunds) if (!map[r.order_id]) map[r.order_id] = r;
    return map;
  }, [refunds]);

  const workspaceStats = useMemo(() => {
    const refundedTotal = refunds
      .filter((r) => r.status === "auto_approved")
      .reduce((sum, r) => sum + r.amount, 0);
    const pending = refunds.filter((r) => r.status === "pending_approval").length;
    const delivered = orders.filter((o) => o.order_status === "delivered").length;
    return { refundedTotal, pending, delivered };
  }, [orders, refunds]);

  const firstName = (user?.full_name || "").split(" ")[0] || "there";

  if (route === "/tables") {
    return (
      <TablesPage
        apiBaseUrl={apiBaseUrl}
        isAuthenticated={Boolean(token)}
        onNavigateChat={() => navigate("/")}
        onNavigateTraces={() => navigate("/traces")}
      />
    );
  }

  if (route === "/traces") {
    return (
      <TracesPage
        apiBaseUrl={apiBaseUrl}
        isAuthenticated={Boolean(token)}
        onNavigateChat={() => navigate("/")}
        onNavigateTables={() => navigate("/tables")}
      />
    );
  }

  if (!token) {
    return (
      <div className="login-shell">
        <section className="login-hero">
          <div className="brand-row">
            <BrandLogo />
            <div>
              <h1>OrderDesk</h1>
              <p className="subtitle">Support &amp; refund agent</p>
            </div>
          </div>

          <div className="hero-copy">
            <p className="eyebrow">LangGraph · TypeSafe Jev · QueryRail</p>
            <h2>
              Refunds decided by <em>code</em>,<br />
              conversations handled by the agent.
            </h2>
            <p>
              Every rule below is enforced server-side. The model plans and explains; it never
              sets the amount, the user, or the outcome.
            </p>
          </div>

          <ul className="rule-list">
            {POLICY_RULES.map(([k, v]) => (
              <li key={k}>
                <span className="rule-key">{k}</span>
                <span className="rule-val">{v}</span>
              </li>
            ))}
          </ul>

          <button type="button" className="ghost-link" onClick={() => navigate("/tables")}>
            <Icon name="table" size={14} /> Inspect live DB tables &amp; agent traces
          </button>
        </section>

        <section className="login-panel">
          <div className="login-card">
            <div className="auth-tabs" role="tablist">
              <button
                type="button"
                className={`auth-tab${authMode === "login" ? " active" : ""}`}
                onClick={() => {
                  setAuthMode("login");
                  setAuthError("");
                }}
              >
                Sign in
              </button>
              <button
                type="button"
                className={`auth-tab${authMode === "register" ? " active" : ""}`}
                onClick={() => {
                  setAuthMode("register");
                  setAuthError("");
                }}
              >
                Create account
              </button>
            </div>

            <form onSubmit={handleAuthSubmit} className="login-form">
              {authMode === "register" && (
                <div className="field-group">
                  <label htmlFor="full-name-input" className="field-label">
                    Full name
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
                  Email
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

              {authError && <div className="error-banner">{authError}</div>}

              <button type="submit" className="primary-btn" disabled={authLoading}>
                {authLoading
                  ? "Please wait…"
                  : authMode === "login"
                  ? "Sign in"
                  : "Create account & sign in"}
              </button>

              {authMode === "login" && (
                <div className="persona-block">
                  <div className="persona-head">
                    <span>Demo customers</span>
                    <span className="mono-tag">password123</span>
                  </div>
                  <div className="persona-list">
                    {DEMO_ACCOUNTS.map((acc) => (
                      <button
                        key={acc.email}
                        type="button"
                        className={`persona${email === acc.email ? " selected" : ""}`}
                        onClick={() => {
                          setEmail(acc.email);
                          setPassword(DEMO_PASSWORD);
                        }}
                      >
                        <span className="persona-avatar">{getInitials({ full_name: acc.name })}</span>
                        <span className="persona-text">
                          <strong>{acc.name}</strong>
                          <span>{acc.note}</span>
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <details className="advanced-box">
                <summary>Connection settings</summary>
                <div className="advanced-inner">
                  <label htmlFor="login-api-url" className="field-label">
                    Backend URL (blank = Vite /api proxy)
                  </label>
                  <input
                    id="login-api-url"
                    type="text"
                    value={loginApiInput}
                    onChange={(e) => setLoginApiInput(e.target.value)}
                    placeholder="http://localhost:8000"
                  />
                </div>
              </details>
            </form>
          </div>
        </section>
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
              <span className="badge-muted">Customer workspace</span>
            </div>
          </div>
          <button
            type="button"
            className="icon-btn mobile-only"
            aria-label="Close sidebar"
            onClick={() => setSidebarOpen(false)}
          >
            <Icon name="close" size={18} />
          </button>
        </div>

        <div className="user-card">
          <div className="user-avatar">{getInitials(user)}</div>
          <div className="user-meta">
            <strong>{user?.full_name || "Customer"}</strong>
            <span className="meta-sub">{user?.email || "Loading…"}</span>
          </div>
          <button
            type="button"
            className="icon-btn"
            title="Sign out"
            aria-label="Sign out"
            onClick={handleLogout}
          >
            <Icon name="logout" size={16} />
          </button>
        </div>

        <div className="stat-strip">
          <div>
            <strong>{workspaceStats.delivered}</strong>
            <span>delivered</span>
          </div>
          <div>
            <strong>{workspaceStats.pending}</strong>
            <span>with Finance</span>
          </div>
          <div>
            <strong>{formatInr(workspaceStats.refundedTotal)}</strong>
            <span>refunded</span>
          </div>
        </div>

        <div className="sidebar-tabs" role="tablist">
          {[
            ["orders", "box", "Orders", orders.length],
            ["catalog", "bag", "Shop", products.length],
            ["refunds", "undo", "Refunds", refunds.length],
          ].map(([key, icon, label, count]) => (
            <button
              key={key}
              type="button"
              className={`side-tab${activeTab === key ? " active" : ""}`}
              onClick={() => setActiveTab(key)}
            >
              <Icon name={icon} size={14} />
              <span>{label}</span>
              <span className="tab-count">{count}</span>
            </button>
          ))}
        </div>

        {dataNotice && <div className="notice-pill">{dataNotice}</div>}

        <div className="sidebar-scroll">
          {activeTab === "orders" && (
            <div className="card-stack">
              {orders.length === 0 ? (
                <div className="empty-mini">
                  <Icon name="box" size={20} />
                  <p>No orders yet. Place one from the Shop tab.</p>
                </div>
              ) : (
                orders.map((ord) => {
                  const prod = productById[ord.product_id];
                  const refund = refundByOrder[ord.id];
                  const hint = refundHint(ord, prod, refund);
                  const isRefunding = refundOrderId === ord.id;
                  const canRefund = hint.tone === "good" || hint.tone === "warn"
                    ? ["delivered", "placed", "payment_failed"].includes(ord.order_status) &&
                      !(refund && refund.status !== "rejected")
                    : false;
                  return (
                    <div key={ord.id} className={`order-card${isRefunding ? " active" : ""}`}>
                      <div className="order-top">
                        <span className="order-id">#{ord.id}</span>
                        <span className={`status-pill ${ord.order_status}`}>
                          {ord.order_status}
                        </span>
                      </div>
                      <div className="order-title">
                        {prod?.name || `Product #${ord.product_id}`}
                      </div>
                      <div className="order-sub">
                        <span>
                          {ord.quantity > 1 ? `${ord.quantity} × ` : ""}
                          <strong>{formatInr(ord.total_amount)}</strong>
                        </span>
                        <span className="dot-sep">·</span>
                        <span>
                          {ord.delivered_at
                            ? `Delivered ${relativeDays(ord.delivered_at)}`
                            : `Ordered ${relativeDays(ord.created_at)}`}
                        </span>
                      </div>
                      <div className="order-foot">
                        <span className={`hint-chip ${hint.tone}`}>{hint.label}</span>
                        <div className="mini-actions">
                          {canRefund && (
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
                              setDraft(`About order #${ord.id} (${prod?.name || "item"}): `);
                              textareaRef.current?.focus();
                            }}
                          >
                            Ask agent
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
                            {submittingRefund ? "…" : "Submit"}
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
              {products.map((prod) => {
                const soldOut = prod.quantity < 1;
                return (
                  <div key={prod.id} className="order-card">
                    <div className="order-top">
                      <span className="order-title">{prod.name}</span>
                      <strong className="price">{formatInr(prod.price)}</strong>
                    </div>
                    <div className="order-foot">
                      <span className="order-sub">
                        {soldOut ? "Out of stock" : `${prod.quantity} in stock`}
                        <span className="dot-sep">·</span>
                        {prod.return_window_days === 0
                          ? "Non-returnable"
                          : `${prod.return_window_days}d returns`}
                      </span>
                      <button
                        type="button"
                        className="secondary-btn small"
                        disabled={soldOut || buyingProductId === prod.id}
                        onClick={() => handlePlaceQuickOrder(prod)}
                      >
                        {buyingProductId === prod.id ? "Ordering…" : "Buy"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {activeTab === "refunds" && (
            <div className="card-stack">
              {refunds.length === 0 ? (
                <div className="empty-mini">
                  <Icon name="undo" size={20} />
                  <p>No refund requests yet.</p>
                </div>
              ) : (
                refunds.map((ref) => {
                  const ord = orders.find((o) => o.id === ref.order_id);
                  const prod = ord ? productById[ord.product_id] : null;
                  return (
                    <div key={ref.id} className="order-card">
                      <div className="order-top">
                        <span className="order-id">
                          Refund #{ref.id} · order #{ref.order_id}
                        </span>
                        <span className={`status-pill ${ref.status}`}>
                          {ref.status.replace(/_/g, " ")}
                        </span>
                      </div>
                      <div className="order-title">
                        {prod?.name || "Order item"} · {formatInr(ref.amount)}
                      </div>
                      <p className="mini-reason">“{ref.reason}”</p>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </div>

        <div className="sidebar-footer">
          <span className="status-wrap">
            <span className={`status-dot ${backendStatus.online ? "online" : "offline"}`} />
            <span>{backendStatus.label}</span>
          </span>
          <button
            type="button"
            className="icon-btn"
            title="Refresh data"
            aria-label="Refresh data"
            onClick={() => {
              checkHealth(apiBaseUrl);
              loadWorkspaceData();
            }}
          >
            <Icon name="refresh" size={15} />
          </button>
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
              <Icon name="menu" size={20} />
            </button>
            <div>
              <div className="title-line">
                <h2 className="chat-title">Support agent</h2>
                {activeModel && <span className="model-pill">{activeModel}</span>}
              </div>
              <p className="session-sub">
                <span className="mono-tag">{sessionId}</span>
                <span className="dot-sep">·</span>
                <Icon name="shield" size={12} /> Guardrails on
              </p>
            </div>
          </div>

          <div className="header-actions">
            <div className="nav-segment" role="navigation" aria-label="Primary view">
              <button type="button" className="nav-seg-btn active">
                Chat
              </button>
              <button type="button" className="nav-seg-btn" onClick={() => navigate("/tables")}>
                Tables
              </button>
              <button type="button" className="nav-seg-btn" onClick={() => navigate("/traces")}>
                Traces
              </button>
            </div>
            <button type="button" className="secondary-btn" onClick={handleResetChat}>
              <Icon name="plus" size={14} /> New chat
            </button>
          </div>
        </header>

        <div className="messages-container">
          {messages.length === 0 ? (
            <div className="empty-state">
              <BrandLogo />
              <h3>Hi {firstName}, how can I help?</h3>
              <p>
                I can look up your orders, check return eligibility, file refunds once you confirm,
                and search public carrier or warranty notices.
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
            <div className="thread">
              {messages.map((msg, idx) => (
                <div
                  key={idx}
                  className={`message-row ${msg.role}${msg.isError ? " error" : ""}${
                    msg.blocked ? " blocked" : ""
                  }`}
                >
                  <div className="msg-avatar">
                    {msg.role === "user" ? getInitials(user) : <BrandLogo small />}
                  </div>
                  <div className="msg-content-col">
                    <div className="message-bubble">
                      <FormattedText text={msg.content} />
                    </div>
                    <div className="message-meta">
                      <span>{formatTime(msg.timestamp)}</span>
                      {msg.blocked && (
                        <span className="trace-chip blocked">
                          <Icon name="shield" size={11} /> guardrail
                        </span>
                      )}
                      {msg.route && !msg.blocked && (
                        <span className={`trace-chip route-${msg.route}`}>{msg.route}</span>
                      )}
                      {Array.isArray(msg.toolsUsed) &&
                        msg.toolsUsed.map((tool) => (
                          <span key={tool} className="trace-chip tool" title={tool}>
                            {TOOL_LABELS[tool] || tool}
                          </span>
                        ))}
                      {msg.traceId && (
                        <button
                          type="button"
                          className="trace-link"
                          onClick={() => navigate(`/traces?id=${msg.traceId}`)}
                        >
                          trace →
                        </button>
                      )}
                      {msg.role === "assistant" && !msg.isError && (
                        <button
                          type="button"
                          className="copy-btn"
                          title="Copy"
                          onClick={() => handleCopyMessage(idx, msg.content)}
                        >
                          <Icon name={copiedIdx === idx ? "check" : "copy"} size={12} />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ))}

              {isSending && (
                <div className="message-row assistant">
                  <div className="msg-avatar">
                    <BrandLogo small />
                  </div>
                  <div className="msg-content-col">
                    <div className="message-bubble thinking">
                      <div className="typing-dots" aria-label="Thinking">
                        <span />
                        <span />
                        <span />
                      </div>
                      <span className="thinking-label">Planning · calling tools</span>
                    </div>
                  </div>
                </div>
              )}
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
              placeholder="Ask about an order, a return, or a refund…"
              required
            />
            <button
              type="submit"
              className="send-btn"
              aria-label="Send"
              disabled={isSending || !draft.trim()}
            >
              <Icon name="send" size={16} />
            </button>
          </form>
          <p className="composer-hint">
            Enter to send · Shift + Enter for a new line · Refunds are only filed after you confirm
          </p>
        </footer>
      </main>
    </div>
  );
}
