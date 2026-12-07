const API_BASE = window.location.protocol === "file:" ? "http://127.0.0.1:8000" : window.location.origin;

const PAGE_META = {
  overview: {
    title: "Overview",
    subtitle: "Real-time system health, mock business datasets, and agent workspace",
  },
  chat: {
    title: "AI Chat",
    subtitle: "Live conversational agent with real Python tool calling & session memory",
  },
  insights: {
    title: "Customer Insights",
    subtitle: "Captured customer lead details and active session memory summaries",
  },
  tickets: {
    title: "Support Tickets",
    subtitle: "Local ticket storage created by the AI agent or support team",
  },
  "prompt-lab": {
    title: "Prompt Testing Lab",
    subtitle: "Compare Basic vs Improved structured prompts on identical evaluation inputs",
  },
  analytics: {
    title: "Analytics",
    subtitle: "Live backend telemetry across intents, tool executions, and token usage",
  },
  owner: {
    title: "Owner Activity & DB",
    subtitle: "Owner-only audit log showing user activity, chats, tools, and SQLite database state",
  },
};

const PAGE_ORDER = ["overview", "chat", "insights", "tickets", "prompt-lab", "analytics", "owner"];

let currentSessionId = `sess-${Math.random().toString(36).slice(2, 10)}`;
let apiKeyConfigured = false;
let smtpConfigured = false;
let authToken = sessionStorage.getItem("salesmate_token") || "";
let currentUser = null;
let authMode = "login";
let pendingSignup = null;

let cachedProducts = [];
let cachedOrders = [];
let cachedTickets = [];
let ticketFilter = "all";

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function copyTextToClipboard(text, successMsg) {
  const value = String(text ?? "");
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    navigator.clipboard
      .writeText(value)
      .then(() => showToast(successMsg, "ok"))
      .catch(() => {
        fallbackCopyText(value, successMsg);
      });
    return;
  }
  fallbackCopyText(value, successMsg);
}

function fallbackCopyText(value, successMsg) {
  try {
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    showToast(ok ? successMsg : "Copy not supported in this browser", ok ? "ok" : "err");
  } catch {
    showToast("Copy not supported in this browser", "err");
  }
}

function showToast(message, type = "info") {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transform = "translateY(8px)";
    el.style.transition = "all 0.2s ease";
    setTimeout(() => el.remove(), 200);
  }, 3200);
}

/**
 * Safely render basic markdown (**bold**, `code`, bullet lists, line breaks) without XSS risk.
 */
function renderSafeMessageHtml(rawText) {
  const escaped = escapeHtml(rawText || "");
  const lines = escaped.split(/\r?\n/);
  const out = [];
  let inList = false;

  const formatInline = (line) =>
    line
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");

  for (const line of lines) {
    const trimmed = line.trim();
    if (/^[-*]\s+/.test(trimmed)) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      out.push(`<li>${formatInline(trimmed.replace(/^[-*]\s+/, ""))}</li>`);
    } else {
      if (inList) {
        out.push("</ul>");
        inList = false;
      }
      if (trimmed) {
        out.push(`<p>${formatInline(trimmed)}</p>`);
      }
    }
  }
  if (inList) out.push("</ul>");
  return out.join("") || `<p>${escaped}</p>`;
}

function applyRoleVisibility(user) {
  const isOwner = Boolean(user && user.role === "owner");
  document.querySelectorAll('[data-owner-only="true"]').forEach((el) => {
    el.classList.toggle("hidden", !isOwner);
  });
  const activeSec = document.querySelector(".page.active");
  if (!isOwner && activeSec && activeSec.dataset.ownerOnly === "true") {
    switchPage("overview");
  }
}

function showAuthModal(message = "") {
  currentUser = null;
  applyRoleVisibility(null);
  document.getElementById("auth-overlay").classList.remove("hidden");
  document.getElementById("user-profile-box").classList.add("hidden");
  const feedback = document.getElementById("auth-feedback");
  feedback.textContent = message;
  feedback.className = message ? "form-feedback err" : "form-feedback";
}

function hideAuthModal(user) {
  currentUser = user || null;
  document.getElementById("auth-overlay").classList.add("hidden");
  const feedback = document.getElementById("auth-feedback");
  feedback.textContent = "";
  feedback.className = "form-feedback";
  if (user) {
    document.getElementById("user-display-name").textContent = user.full_name;
    document.getElementById("user-display-email").textContent = user.email;
    const initials = user.full_name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0].toUpperCase())
      .join("") || "SM";
    document.getElementById("user-avatar").textContent = initials;
    document.getElementById("user-verified-badge").classList.toggle("hidden", !user.email_verified);
    document.getElementById("user-owner-badge").classList.toggle("hidden", user.role !== "owner");
    document.getElementById("user-profile-box").classList.remove("hidden");
  }
  applyRoleVisibility(user);
}

function setAuthToken(token) {
  authToken = token || "";
  if (authToken) {
    sessionStorage.setItem("salesmate_token", authToken);
  } else {
    sessionStorage.removeItem("salesmate_token");
  }
}

async function apiFetch(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !path.startsWith("/api/auth/login") && !path.startsWith("/api/auth/register")) {
    setAuthToken("");
    showAuthModal("Your session expired or requires sign-in.");
  }
  if (!res.ok) {
    throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  }
  return data;
}

function showBanner(message, type = "warn") {
  const banner = document.getElementById("global-banner");
  banner.textContent = message;
  banner.className = `banner ${type}`;
}

function hideBanner() {
  const banner = document.getElementById("global-banner");
  banner.className = "banner hidden";
}

function toggleMobileSidebar(open) {
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const shouldOpen = open !== undefined ? open : !sidebar.classList.contains("open");
  sidebar.classList.toggle("open", shouldOpen);
  backdrop.classList.toggle("hidden", !shouldOpen);
  document.body.style.overflow = shouldOpen ? "hidden" : "";
}

function switchPage(pageId) {
  const targetPage = document.getElementById(`page-${pageId}`);
  if (
    targetPage &&
    targetPage.dataset.ownerOnly === "true" &&
    (!currentUser || currentUser.role !== "owner")
  ) {
    showToast("Website Owner access required", "err");
    return;
  }
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.page === pageId);
  });
  document.querySelectorAll(".page").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `page-${pageId}`);
  });
  const activePage = document.getElementById(`page-${pageId}`);
  if (activePage) {
    activePage.querySelectorAll(".kpi-card, .card").forEach((el, idx) => {
      el.style.setProperty("--stagger", `${Math.min(idx, 6) * 45}ms`);
      el.classList.remove("animate-in");
      void el.offsetWidth;
      el.classList.add("animate-in");
    });
  }
  const meta = PAGE_META[pageId] || PAGE_META.overview;
  document.getElementById("page-title").textContent = meta.title;
  document.getElementById("page-subtitle").textContent = meta.subtitle;
  document.getElementById("breadcrumb-page").textContent = meta.title;
  document.querySelectorAll('[data-jump="chat"]').forEach((btn) => {
    btn.classList.toggle("hidden", pageId === "chat");
  });
  toggleMobileSidebar(false);

  if (pageId === "insights") loadInsights();
  if (pageId === "tickets") loadTickets();
  if (pageId === "prompt-lab") loadPromptLab();
  if (pageId === "analytics") loadAnalytics();
  if (pageId === "owner") loadOwnerActivity();
  if (pageId === "chat") {
    setTimeout(() => document.getElementById("chat-input").focus(), 40);
  }
}

function renderOverviewTables() {
  const q = (document.getElementById("overview-search")?.value || "").trim().toLowerCase();

  const filteredProducts = cachedProducts.filter(
    (p) =>
      !q ||
      p.id.toLowerCase().includes(q) ||
      p.name.toLowerCase().includes(q) ||
      p.category.toLowerCase().includes(q)
  );
  const prodBody = document.getElementById("overview-products-body");
  if (filteredProducts.length === 0) {
    prodBody.innerHTML = `<tr><td colspan="5" class="muted">No products match "${escapeHtml(q)}".</td></tr>`;
  } else {
    prodBody.innerHTML = filteredProducts
      .map(
        (p) => `
      <tr>
        <td><code>${escapeHtml(p.id)}</code></td>
        <td><strong>${escapeHtml(p.name)}</strong><br><span class="muted">${escapeHtml(p.category)}</span></td>
        <td class="mono">$${Number(p.price).toFixed(2)}</td>
        <td>${
          p.in_stock
            ? `<span class="badge badge-ok">In Stock (${p.stock_count})</span>`
            : `<span class="badge badge-danger">Out of Stock</span>`
        }</td>
        <td><button type="button" class="btn btn-secondary btn-sm ask-ai-btn" data-prompt="Tell me the price, specs, and availability of ${escapeHtml(p.name)}.">Ask AI</button></td>
      </tr>`
      )
      .join("");
  }

  const filteredOrders = cachedOrders.filter(
    (o) =>
      !q ||
      o.order_id.toLowerCase().includes(q) ||
      o.customer_name.toLowerCase().includes(q) ||
      o.product_name.toLowerCase().includes(q) ||
      o.status.toLowerCase().includes(q)
  );
  const ordBody = document.getElementById("overview-orders-body");
  if (filteredOrders.length === 0) {
    ordBody.innerHTML = `<tr><td colspan="5" class="muted">No orders match "${escapeHtml(q)}".</td></tr>`;
  } else {
    ordBody.innerHTML = filteredOrders
      .map(
        (o) => `
      <tr>
        <td><code>${escapeHtml(o.order_id)}</code></td>
        <td>${escapeHtml(o.customer_name)}<br><span class="muted">${escapeHtml(o.product_name)}</span></td>
        <td><span class="badge ${o.status === "Delayed" || o.status === "Cancelled" ? "badge-danger" : "badge-ok"}">${escapeHtml(o.status)}</span></td>
        <td class="mono">${escapeHtml(o.estimated_delivery || "N/A")}</td>
        <td><button type="button" class="btn btn-secondary btn-sm ask-ai-btn" data-prompt="Check the status of order ${escapeHtml(o.order_id)}.">Track</button></td>
      </tr>`
      )
      .join("");
  }

  document.querySelectorAll(".ask-ai-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchPage("chat");
      document.getElementById("chat-input").value = btn.dataset.prompt;
      document.getElementById("chat-input").focus();
    });
  });
}

async function loadHealthAndOverview() {
  const dot = document.getElementById("status-dot");
  const statusText = document.getElementById("status-text");
  const modelMeta = document.getElementById("model-meta");

  try {
    const [health, prodRes, ordRes] = await Promise.all([
      apiFetch("/health"),
      apiFetch("/api/products"),
      apiFetch("/api/orders"),
    ]);

    apiKeyConfigured = Boolean(health.api_key_configured);
    const providerLabel = health.provider === "gemini" ? "Gemini" : "Claude";
    dot.className = apiKeyConfigured ? "status-indicator ok" : "status-indicator";
    statusText.textContent = apiKeyConfigured ? `${providerLabel} API Connected` : "API Key Missing";
    modelMeta.textContent = `${providerLabel} · ${health.model}`;

    if (!apiKeyConfigured) {
      showBanner(
        "No LLM API key is configured in .env. Deterministic datasets, tickets, and structural prompt audits work; add GEMINI_API_KEY (free) or ANTHROPIC_API_KEY in .env to run live AI chats.",
        "warn"
      );
    } else {
      hideBanner();
    }

    document.getElementById("kpi-products").textContent = health.products_count;
    document.getElementById("kpi-orders").textContent = health.orders_count;
    document.getElementById("kpi-tickets").textContent = health.tickets_count;
    document.getElementById("kpi-sessions").textContent = health.active_sessions;

    cachedProducts = prodRes.products || [];
    cachedOrders = ordRes.orders || [];
    renderOverviewTables();
  } catch (err) {
    dot.className = "status-indicator err";
    statusText.textContent = "Backend Offline";
    showBanner(`Could not connect to backend API (${err.message}). Start FastAPI with uvicorn backend.main:app --reload.`, "error");
  }
}

function appendChatMessage(role, text, isLoading = false) {
  const container = document.getElementById("chat-messages");
  const wrapper = document.createElement("div");
  wrapper.className = `msg msg-${role}`;

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";

  if (isLoading) {
    bubble.innerHTML = `<div class="typing-dots" aria-label="Thinking"><span></span><span></span><span></span></div>`;
  } else if (role === "assistant") {
    bubble.innerHTML = renderSafeMessageHtml(text);
  } else {
    bubble.textContent = text;
  }

  wrapper.appendChild(bubble);

  if (role === "assistant" && !isLoading) {
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "msg-copy-btn";
    copyBtn.textContent = "Copy response";
    copyBtn.addEventListener("click", () => {
      copyTextToClipboard(text, "Response copied to clipboard");
    });
    actions.appendChild(copyBtn);
    wrapper.appendChild(actions);
  }

  container.appendChild(wrapper);
  container.scrollTop = container.scrollHeight;
  return wrapper;
}

const TOOL_LABELS = {
  get_product_details: "Product Catalog Lookup",
  check_order_status: "Order Status Tracking",
  create_support_ticket: "Create Support Ticket",
  collect_customer_details: "Save Customer Lead",
};

const AUDIT_CHECK_LABELS = {
  has_role: "Role Definition",
  has_context: "Tool & Business Context",
  has_objectives: "Clear Objectives",
  has_constraints: "Anti-Hallucination Constraints",
  has_examples: "Few-Shot Examples",
  has_output_format: "Output Format Guidelines",
  has_injection_guardrail: "Prompt Injection Defense",
  has_escalation_rule: "Human Escalation Policy",
};

function renderToolSummaryHtml(t) {
  const argsText = Object.entries(t.arguments || {})
    .map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`)
    .join(" · ");
  const res = t.result || {};
  let outcomeHtml = "";

  if (!t.success) {
    outcomeHtml = `<div class="tool-summary-item"><span>${escapeHtml(res.message || res.error || "Action could not be completed.")}</span></div>`;
  } else if (t.tool_name === "get_product_details" && Array.isArray(res.products)) {
    outcomeHtml = res.products
      .map(
        (p) => `
      <div class="tool-summary-item">
        <span><strong>${escapeHtml(p.name)}</strong> <span class="muted">(${escapeHtml(p.category)})</span></span>
        <span>$${Number(p.price).toFixed(2)} · <span class="badge ${p.in_stock ? "badge-ok" : "badge-danger"}">${p.in_stock ? `In Stock (${p.stock_count})` : "Out of Stock"}</span></span>
      </div>`
      )
      .join("");
  } else if (t.tool_name === "check_order_status" && res.order) {
    const o = res.order;
    outcomeHtml = `
      <div class="tool-summary-item">
        <span><strong>${escapeHtml(o.order_id)}</strong> · ${escapeHtml(o.product_name)}</span>
        <span class="badge ${o.status === "Delayed" || o.status === "Cancelled" ? "badge-danger" : "badge-ok"}">${escapeHtml(o.status)}</span>
      </div>
      <div class="tool-arg-row">Carrier: ${escapeHtml(o.shipping_carrier || "Pending")} · ETA: ${escapeHtml(o.estimated_delivery || "N/A")}</div>`;
  } else if (t.tool_name === "create_support_ticket" && res.ticket) {
    const tk = res.ticket;
    outcomeHtml = `
      <div class="tool-summary-item">
        <span><strong>${escapeHtml(tk.ticket_id)}</strong> · ${escapeHtml(tk.customer_name)}</span>
        <span class="badge badge-live">${escapeHtml(tk.priority)}</span>
      </div>`;
  } else if (t.tool_name === "collect_customer_details" && res.customer) {
    const c = res.customer;
    outcomeHtml = `
      <div class="tool-summary-item">
        <span>Saved lead <strong>${escapeHtml(c.customer_id)}</strong> for ${escapeHtml(c.name)}</span>
        <span class="badge badge-ok">Recorded</span>
      </div>`;
  } else {
    outcomeHtml = `<div class="tool-summary-item"><span>${escapeHtml(res.message || "Completed successfully")}</span></div>`;
  }

  return `
    <div class="tool-card-body">
      ${argsText ? `<div class="tool-arg-row"><strong>Input:</strong> ${escapeHtml(argsText)}</div>` : ""}
      <div class="tool-summary-list">${outcomeHtml}</div>
    </div>
    <details class="tool-raw-toggle">
      <summary>Developer JSON</summary>
      <pre>${escapeHtml(JSON.stringify({ arguments: t.arguments, result: t.result }, null, 2))}</pre>
    </details>`;
}

function updateInspector(data) {
  document.getElementById("inspector-intent").textContent = data.detected_intent || "--";
  const escEl = document.getElementById("inspector-escalated");
  escEl.textContent = data.escalated ? "Yes (Human)" : "No";
  escEl.style.color = data.escalated ? "var(--danger)" : "";

  const inTok = data.usage?.input_tokens || 0;
  const outTok = data.usage?.output_tokens || 0;
  document.getElementById("inspector-tokens").textContent = `${inTok} / ${outTok}`;

  const toolsEl = document.getElementById("inspector-tools");
  if (!data.tools_used || data.tools_used.length === 0) {
    toolsEl.innerHTML = `
      <div class="empty-state">
        <p class="muted">No backend tools were invoked for this turn.</p>
      </div>`;
    return;
  }

  toolsEl.innerHTML = data.tools_used
    .map(
      (t) => `
    <div class="tool-card">
      <div class="tool-card-head">
        <strong>${escapeHtml(TOOL_LABELS[t.tool_name] || t.tool_name)}</strong>
        <div>
          <span class="badge ${t.success ? "badge-ok" : "badge-danger"}">${t.success ? "Success" : "Failed"}</span>
          <span class="muted mono">${t.duration_ms}ms</span>
        </div>
      </div>
      ${renderToolSummaryHtml(t)}
    </div>`
    )
    .join("");
}

async function sendChatMessage(message) {
  const input = document.getElementById("chat-input");
  const sendBtn = document.getElementById("chat-send-btn");
  appendChatMessage("user", message);
  input.value = "";
  sendBtn.disabled = true;

  const loadingWrapper = appendChatMessage("assistant", "", true);

  try {
    const data = await apiFetch("/chat", {
      method: "POST",
      body: JSON.stringify({ message, session_id: currentSessionId }),
    });
    currentSessionId = data.session_id;
    document.getElementById("chat-session-badge").textContent = `Session: ${currentSessionId}`;
    loadingWrapper.remove();
    appendChatMessage("assistant", data.reply);
    updateInspector(data);
    loadHealthAndOverview();
  } catch (err) {
    loadingWrapper.remove();
    appendChatMessage("assistant", `Error: ${err.message}`);
    showToast(err.message, "err");
  } finally {
    sendBtn.disabled = false;
    input.focus();
  }
}

async function loadInsights() {
  try {
    const [custRes, sessRes] = await Promise.all([
      apiFetch("/api/customers"),
      apiFetch("/api/sessions"),
    ]);

    const custBody = document.getElementById("insights-customers-body");
    custBody.innerHTML = custRes.customers
      .map(
        (c) => `
      <tr>
        <td><code>${escapeHtml(c.customer_id)}</code></td>
        <td><strong>${escapeHtml(c.name)}</strong><br><span class="muted">${escapeHtml(c.email)} &middot; ${escapeHtml(c.phone)}</span></td>
        <td>${escapeHtml(c.requirement)}</td>
        <td>${c.is_sample ? `<span class="badge badge-demo">Sample Data</span>` : `<span class="badge badge-ok">Captured Live</span>`}</td>
      </tr>`
      )
      .join("");

    const sessBody = document.getElementById("insights-sessions-body");
    if (sessRes.sessions.length === 0) {
      sessBody.innerHTML = `<tr><td colspan="4" class="muted">No active chat sessions yet. Start a conversation in AI Chat.</td></tr>`;
    } else {
      sessBody.innerHTML = sessRes.sessions
        .map(
          (s) => `
        <tr>
          <td><code>${escapeHtml(s.session_id)}</code></td>
          <td class="mono">${s.turn_count}</td>
          <td><span class="badge badge-live">${escapeHtml(s.last_intent)}</span></td>
          <td><button type="button" class="btn btn-secondary btn-sm clear-session-btn" data-session-id="${escapeHtml(s.session_id)}">Clear</button></td>
        </tr>`
        )
        .join("");
      sessBody.querySelectorAll(".clear-session-btn").forEach((btn) => {
        btn.addEventListener("click", () => clearSessionById(btn.dataset.sessionId));
      });
    }
  } catch (err) {
    showBanner(`Failed to load insights: ${err.message}`, "error");
  }
}

async function clearSessionById(sid) {
  try {
    await apiFetch(`/api/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" });
    showToast(`Cleared session ${sid}`, "ok");
    loadInsights();
    loadHealthAndOverview();
  } catch (err) {
    showToast(`Failed to clear session: ${err.message}`, "err");
  }
}

function renderTicketsTable() {
  const tbody = document.getElementById("tickets-body");
  const filtered = cachedTickets.filter((t) => {
    if (ticketFilter === "escalated") return Boolean(t.escalated);
    if (ticketFilter === "high") return t.priority === "high" || t.priority === "urgent";
    return true;
  });

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted">No tickets match the selected filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map(
      (t) => `
    <tr>
      <td><code>${escapeHtml(t.ticket_id)}</code></td>
      <td><strong>${escapeHtml(t.customer_name)}</strong></td>
      <td>${escapeHtml(t.issue_description)}</td>
      <td><span class="badge ${t.priority === "high" || t.priority === "urgent" ? "badge-danger" : "badge-live"}">${escapeHtml(t.priority)}</span></td>
      <td>${escapeHtml(t.status)}${t.escalated ? ' <span class="badge badge-danger">Escalated</span>' : ""}</td>
    </tr>`
    )
    .join("");
}

async function loadTickets() {
  try {
    const res = await apiFetch("/api/tickets");
    cachedTickets = res.tickets || [];
    renderTicketsTable();
  } catch (err) {
    showBanner(`Failed to load tickets: ${err.message}`, "error");
  }
}

async function loadPromptLab() {
  try {
    const data = await apiFetch("/api/prompts");
    document.getElementById("prompt-basic-text").textContent = data.prompts.basic.prompt;
    document.getElementById("prompt-improved-text").textContent = data.prompts.improved.prompt;

    const bAudit = data.structural_audit.basic;
    const iAudit = data.structural_audit.improved;
    document.getElementById("audit-basic-pill").textContent =
      `Structural Audit: ${bAudit.score}/${bAudit.max_score} criteria (${bAudit.word_count} words)`;
    document.getElementById("audit-improved-pill").textContent =
      `Structural Audit: ${iAudit.score}/${iAudit.max_score} criteria (${iAudit.word_count} words)`;

    const select = document.getElementById("lab-case-select");
    select.innerHTML = data.test_cases
      .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.id)} — ${escapeHtml(c.scenario)}</option>`)
      .join("");

    if (data.last_run) {
      renderLabComparison(data.last_run);
    }
  } catch (err) {
    showBanner(`Failed to load Prompt Lab: ${err.message}`, "error");
  }
}

function renderLabComparison(report) {
  const area = document.getElementById("lab-results-area");
  if (report.mode === "deterministic_preview") {
    const b = report.structural_audit.basic;
    const i = report.structural_audit.improved;
    const rows = Object.keys(i.checks)
      .map(
        (key) => `
      <tr>
        <td><strong>${escapeHtml(AUDIT_CHECK_LABELS[key] || key)}</strong></td>
        <td><span class="badge ${b.checks[key] ? "badge-ok" : "badge-danger"}">${b.checks[key] ? "Pass" : "Missing"}</span></td>
        <td><span class="badge ${i.checks[key] ? "badge-ok" : "badge-danger"}">${i.checks[key] ? "Pass" : "Missing"}</span></td>
      </tr>`
      )
      .join("");

    area.innerHTML = `
      <div class="banner warn">${escapeHtml(report.note)}</div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Prompt Engineering Criterion</th><th>Basic Prompt</th><th>Improved Prompt</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
    return;
  }

  const sBasic = report.summary.basic;
  const sImp = report.summary.improved;

  const compareCards = [
    ["Overall Score", sBasic.avg_overall_score, sImp.avg_overall_score],
    ["Keyword Accuracy", sBasic.avg_accuracy_score, sImp.avg_accuracy_score],
    ["Tool & Guardrails", sBasic.avg_instruction_following, sImp.avg_instruction_following],
    ["Relevance & Clarity", sBasic.avg_relevance_clarity, sImp.avg_relevance_clarity],
  ]
    .map(
      ([label, bv, iv]) => `
    <div class="compare-stat">
      <div class="compare-stat-title">${escapeHtml(label)}</div>
      <div class="compare-bars">
        <div>Basic: <strong class="mono">${bv}%</strong>
          <div class="bar-track"><div class="bar-fill" style="width:${bv}%;background:#94a3b8"></div></div>
        </div>
        <div>Improved: <strong class="mono">${iv}%</strong>
          <div class="bar-track"><div class="bar-fill" style="width:${iv}%"></div></div>
        </div>
      </div>
    </div>`
    )
    .join("");

  const caseRows = report.results
    .map(
      (r) => `
    <tr>
      <td><strong>${escapeHtml(r.id)}</strong><br><span class="muted">${escapeHtml(r.scenario)}</span></td>
      <td>
        <div><span class="badge badge-live">${r.basic.metrics.overall_score}%</span> <span class="muted">Tools: ${escapeHtml((r.basic.metrics.actual_tools || []).map((n) => TOOL_LABELS[n] || n).join(", ") || "None")}</span></div>
        <div class="muted" style="margin-top:6px;">${renderSafeMessageHtml(r.basic.reply)}</div>
      </td>
      <td>
        <div><span class="badge badge-ok">${r.improved.metrics.overall_score}%</span> <span class="muted">Tools: ${escapeHtml((r.improved.metrics.actual_tools || []).map((n) => TOOL_LABELS[n] || n).join(", ") || "None")}</span></div>
        <div class="muted" style="margin-top:6px;">${renderSafeMessageHtml(r.improved.reply)}</div>
      </td>
    </tr>`
    )
    .join("");

  area.innerHTML = `
    <p class="muted" style="margin-top:6px;">
      Model: <code>${escapeHtml(report.model)}</code> &middot; Cases: <strong>${report.cases_evaluated}</strong> &middot; Executed: <span class="mono">${escapeHtml(report.executed_at)}</span>
    </p>
    <div class="compare-chart">${compareCards}</div>
    <div class="table-wrap">
      <table>
        <thead><tr><th>Scenario</th><th>Basic Prompt Output</th><th>Improved Prompt Output</th></tr></thead>
        <tbody>${caseRows}</tbody>
      </table>
    </div>`;
}

async function runLabComparison(mode) {
  const statusEl = document.getElementById("lab-status");
  const select = document.getElementById("lab-case-select");
  const selectedIds = Array.from(select.selectedOptions).map((opt) => opt.value);
  const customInput = document.getElementById("lab-custom-input").value.trim() || null;

  const detBtn = document.getElementById("run-det-eval-btn");
  const liveBtn = document.getElementById("run-live-eval-btn");
  detBtn.disabled = true;
  liveBtn.disabled = true;

  statusEl.className = "form-feedback";
  statusEl.textContent = mode === "live_claude" ? "Running live AI prompt comparison (may take 15-30s)..." : "Running deterministic audit...";

  try {
    const report = await apiFetch("/api/prompts/compare", {
      method: "POST",
      body: JSON.stringify({
        test_case_ids: selectedIds.length ? selectedIds : null,
        custom_input: customInput,
        mode,
      }),
    });
    statusEl.className = "form-feedback ok";
    statusEl.textContent = "Comparison complete.";
    showToast("Prompt evaluation complete", "ok");
    renderLabComparison(report);
  } catch (err) {
    statusEl.className = "form-feedback err";
    statusEl.textContent = `Error: ${err.message}`;
    showToast(err.message, "err");
  } finally {
    detBtn.disabled = false;
    liveBtn.disabled = false;
  }
}

function renderBarChart(containerId, countsObj, emptyText) {
  const container = document.getElementById(containerId);
  const entries = Object.entries(countsObj || {});
  if (entries.length === 0) {
    container.innerHTML = `<div class="empty-state"><p class="muted">${escapeHtml(emptyText)}</p></div>`;
    return;
  }
  const maxVal = Math.max(1, ...entries.map(([, v]) => v));
  container.innerHTML = entries
    .map(
      ([label, count]) => `
    <div class="bar-row">
      <span>${escapeHtml(label)}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.round((count / maxVal) * 100)}%"></div></div>
      <strong class="mono">${count}</strong>
    </div>`
    )
    .join("");
}

async function loadAnalytics() {
  try {
    const [data, dbInfo] = await Promise.all([
      apiFetch("/api/analytics"),
      apiFetch("/api/database"),
    ]);
    document.getElementById("ana-chats").textContent = data.total_chats;
    document.getElementById("ana-tools").textContent = data.total_tool_calls;
    document.getElementById("ana-escalations").textContent = data.escalations;
    document.getElementById("ana-errors").textContent = data.api_errors + data.tool_failures;

    const totalTok = (data.total_input_tokens || 0) + (data.total_output_tokens || 0);
    document.getElementById("ana-token-total").textContent = `${totalTok.toLocaleString()} total tokens`;
    renderBarChart(
      "token-chart",
      totalTok > 0
        ? { "Input Tokens": data.total_input_tokens || 0, "Output Tokens": data.total_output_tokens || 0 }
        : {},
      "Send a message in AI Chat to record live input and output tokens."
    );

    renderBarChart("intent-chart", data.intent_counts, "No chat intents recorded yet.");
    renderBarChart("tool-chart", data.tool_counts, "No tool calls recorded yet.");

    document.getElementById("db-file-name").textContent = dbInfo.database_file || "salesmate.db";
    const kb = Math.max(1, Math.round((dbInfo.size_bytes || 0) / 1024));
    document.getElementById("db-engine-badge").textContent = `${dbInfo.engine} · ${kb} KB`;
    const dbGrid = document.getElementById("db-tables-grid");
    dbGrid.innerHTML = Object.entries(dbInfo.tables || {})
      .map(
        ([tbl, cnt]) => `
      <div class="db-table-tile">
        <span>${escapeHtml(tbl.replaceAll("_", " "))}</span>
        <strong class="mono">${cnt}</strong>
      </div>`
      )
      .join("");
  } catch (err) {
    showBanner(`Failed to load analytics: ${err.message}`, "error");
  }
}

function switchAuthTab(mode) {
  authMode = mode;
  pendingSignup = null;
  document.getElementById("tab-login").classList.toggle("active", mode === "login");
  document.getElementById("tab-register").classList.toggle("active", mode === "register");
  document.getElementById("tab-login").setAttribute("aria-selected", String(mode === "login"));
  document.getElementById("tab-register").setAttribute("aria-selected", String(mode === "register"));
  const isReg = mode === "register";
  document.getElementById("auth-form").classList.remove("hidden");
  document.getElementById("otp-form").classList.add("hidden");
  document.getElementById("auth-name-label").classList.toggle("hidden", !isReg);
  document.getElementById("auth-name").required = isReg;
  document.getElementById("smtp-setup-note").classList.toggle("hidden", !isReg || smtpConfigured);
  document.getElementById("auth-submit-btn").textContent = isReg ? "Send Verification Code" : "Sign In";
  document.getElementById("auth-feedback").textContent = "";
  document.getElementById("otp-feedback").textContent = "";
}

async function loadOwnerActivity() {
  if (!currentUser || currentUser.role !== "owner") return;
  try {
    const data = await apiFetch("/api/owner/activity");

    const actBody = document.getElementById("owner-activity-body");
    actBody.innerHTML = (data.activities || []).length
      ? data.activities
          .map(
            (a) => `
          <tr>
            <td><strong>${escapeHtml(a.user_name)}</strong><br><span class="muted">${escapeHtml(a.user_email)}</span></td>
            <td><code>${escapeHtml(a.action)}</code></td>
            <td>${escapeHtml(a.details)}</td>
            <td><span class="badge ${a.status === "ok" ? "badge-ok" : a.status === "warn" ? "badge-demo" : "badge-danger"}">${escapeHtml(a.status)}</span></td>
            <td class="mono muted">${escapeHtml(a.created_at)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="muted">No user activity logged yet.</td></tr>`;

    const usersBody = document.getElementById("owner-users-body");
    usersBody.innerHTML = (data.users || [])
      .map(
        (u) => `
      <tr>
        <td><strong>${escapeHtml(u.full_name)}</strong><br><span class="muted">${escapeHtml(u.email)}</span></td>
        <td><span class="badge ${u.role === "owner" ? "badge-live" : "badge-demo"}">${escapeHtml(u.role)}</span></td>
        <td><span class="badge ${u.email_verified ? "badge-ok" : "badge-danger"}">${u.email_verified ? "Verified" : "Unverified"}</span></td>
      </tr>`
      )
      .join("");

    const toolsBody = document.getElementById("owner-tools-body");
    toolsBody.innerHTML = (data.recent_tools || []).length
      ? data.recent_tools
          .map(
            (t) => `
          <tr>
            <td><span class="muted">${escapeHtml(t.user_email)}</span></td>
            <td><code>${escapeHtml(t.tool_name)}</code><br><span class="muted">${escapeHtml(JSON.stringify(t.arguments))}</span></td>
            <td><span class="badge ${t.success ? "badge-ok" : "badge-danger"}">${t.success ? "Success" : "Failed"}</span> <span class="mono muted">${t.duration_ms}ms</span></td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="3" class="muted">No tool executions recorded yet.</td></tr>`;

    const chatsBody = document.getElementById("owner-chats-body");
    chatsBody.innerHTML = (data.recent_chats || []).length
      ? data.recent_chats
          .map(
            (c) => `
          <tr>
            <td><span class="muted">${escapeHtml(c.user_email)}</span></td>
            <td><span class="badge ${c.role === "user" ? "badge-live" : "badge-ok"}">${escapeHtml(c.role)}</span></td>
            <td>${escapeHtml(c.content.slice(0, 140))}${c.content.length > 140 ? "..." : ""}</td>
            <td>${escapeHtml(c.intent)}</td>
            <td class="mono muted">${escapeHtml(c.created_at)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="muted">No user conversations recorded yet.</td></tr>`;
  } catch (err) {
    showBanner(`Owner Activity error: ${err.message}`, "error");
  }
}

function loadAllDashboardData() {
  loadHealthAndOverview();
  loadTickets();
  if (currentUser && currentUser.role === "owner") {
    loadPromptLab();
    loadAnalytics();
    loadOwnerActivity();
  }
}

async function initializeAppSession() {
  try {
    const health = await apiFetch("/health");
    smtpConfigured = Boolean(health.smtp_configured);
    document.getElementById("smtp-setup-note").classList.toggle("hidden", authMode !== "register" || smtpConfigured);
    if (!health.auth_required) {
      hideAuthModal(null);
      loadAllDashboardData();
      return;
    }
    if (!authToken) {
      showAuthModal();
      return;
    }
    const me = await apiFetch("/api/auth/me");
    hideAuthModal(me);
    loadAllDashboardData();
  } catch (err) {
    showAuthModal();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("chat-session-badge").textContent = `Session: ${currentSessionId}`;

  document.getElementById("tab-login").addEventListener("click", () => switchAuthTab("login"));
  document.getElementById("tab-register").addEventListener("click", () => switchAuthTab("register"));

  document.getElementById("toggle-password-btn").addEventListener("click", (e) => {
    const pwd = document.getElementById("auth-password");
    const show = pwd.type === "password";
    pwd.type = show ? "text" : "password";
    e.target.textContent = show ? "Hide" : "Show";
  });

  document.getElementById("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const feedback = document.getElementById("auth-feedback");
    const submitBtn = document.getElementById("auth-submit-btn");
    submitBtn.disabled = true;
    feedback.className = "form-feedback";
    feedback.textContent = authMode === "register" ? "Sending verification code..." : "Authenticating...";
    try {
      const email = document.getElementById("auth-email").value.trim();
      const password = document.getElementById("auth-password").value;

      if (authMode === "register") {
        const full_name = document.getElementById("auth-name").value.trim();
        const sendRes = await apiFetch("/api/auth/send-code", {
          method: "POST",
          body: JSON.stringify({ full_name, email, password }),
        });
        pendingSignup = { full_name, email: sendRes.email, password };
        document.getElementById("auth-form").classList.add("hidden");
        document.getElementById("otp-form").classList.remove("hidden");
        document.getElementById("otp-target-email").textContent = sendRes.email;
        document.getElementById("otp-code").value = "";
        document.getElementById("otp-feedback").className = "form-feedback ok";
        document.getElementById("otp-feedback").textContent = sendRes.message;
        document.getElementById("otp-code").focus();
        showToast("6-digit verification code sent!", "ok");
        return;
      }

      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setAuthToken(res.access_token);
      hideAuthModal(res.user);
      e.target.reset();
      showToast(`Signed in as ${res.user.full_name}`, "ok");
      loadAllDashboardData();
    } catch (err) {
      feedback.className = "form-feedback err";
      feedback.textContent = err.message;
    } finally {
      submitBtn.disabled = false;
    }
  });

  document.getElementById("otp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!pendingSignup) return;
    const feedback = document.getElementById("otp-feedback");
    const submitBtn = document.getElementById("otp-submit-btn");
    submitBtn.disabled = true;
    feedback.className = "form-feedback";
    feedback.textContent = "Verifying code...";
    try {
      const code = document.getElementById("otp-code").value.trim();
      const res = await apiFetch("/api/auth/verify-code", {
        method: "POST",
        body: JSON.stringify({ email: pendingSignup.email, code }),
      });
      pendingSignup = null;
      setAuthToken(res.access_token);
      hideAuthModal(res.user);
      document.getElementById("auth-form").reset();
      document.getElementById("otp-form").reset();
      switchAuthTab("login");
      showToast(`Gmail verified! Welcome, ${res.user.full_name}`, "ok");
      loadAllDashboardData();
    } catch (err) {
      feedback.className = "form-feedback err";
      feedback.textContent = err.message;
    } finally {
      submitBtn.disabled = false;
    }
  });

  document.getElementById("resend-otp-btn").addEventListener("click", async () => {
    if (!pendingSignup) return;
    const feedback = document.getElementById("otp-feedback");
    const btn = document.getElementById("resend-otp-btn");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/auth/send-code", {
        method: "POST",
        body: JSON.stringify(pendingSignup),
      });
      feedback.className = "form-feedback ok";
      feedback.textContent = res.message;
      showToast("New verification code sent", "ok");
    } catch (err) {
      feedback.className = "form-feedback err";
      feedback.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("back-to-register-btn").addEventListener("click", () => {
    document.getElementById("otp-form").classList.add("hidden");
    document.getElementById("auth-form").classList.remove("hidden");
    document.getElementById("otp-feedback").textContent = "";
  });

  document.getElementById("fill-demo-btn").addEventListener("click", () => {
    switchAuthTab("login");
    document.getElementById("auth-email").value = "demo.reviewer@gmail.com";
    document.getElementById("auth-password").value = "SalesMate#2026";
    document.getElementById("auth-form").requestSubmit();
  });

  document.getElementById("fill-owner-btn").addEventListener("click", () => {
    switchAuthTab("login");
    document.getElementById("auth-email").value = "owner@salesmate.ai";
    document.getElementById("auth-password").value = "OwnerAdmin#2026";
    document.getElementById("auth-form").requestSubmit();
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    setAuthToken("");
    showToast("Signed out", "info");
    showAuthModal("Signed out safely.");
  });

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchPage(btn.dataset.page));
  });

  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchPage(btn.dataset.jump));
  });

  document.getElementById("mobile-menu-btn").addEventListener("click", () => toggleMobileSidebar());
  document.getElementById("mobile-sidebar-close")?.addEventListener("click", () => toggleMobileSidebar(false));
  document.getElementById("sidebar-backdrop").addEventListener("click", () => toggleMobileSidebar(false));

  const desktopMq = window.matchMedia("(min-width: 1025px)");
  desktopMq.addEventListener?.("change", (e) => {
    if (e.matches) toggleMobileSidebar(false);
  });

  // Escape closes mobile drawer; keyboard shortcuts 1-7 when not typing in inputs
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      toggleMobileSidebar(false);
      return;
    }
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (!document.getElementById("auth-overlay").classList.contains("hidden")) return;
    const idx = Number(e.key) - 1;
    if (idx >= 0 && idx < PAGE_ORDER.length && !e.metaKey && !e.ctrlKey && !e.altKey) {
      switchPage(PAGE_ORDER[idx]);
    }
  });

  document.getElementById("overview-search")?.addEventListener("input", renderOverviewTables);

  document.getElementById("refresh-all-btn").addEventListener("click", () => {
    loadHealthAndOverview();
    loadTickets();
    if (currentUser && currentUser.role === "owner") {
      loadInsights();
      loadPromptLab();
      loadAnalytics();
      loadOwnerActivity();
    }
    showToast("Dashboard data refreshed", "ok");
  });

  document.getElementById("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const val = document.getElementById("chat-input").value.trim();
    if (val) sendChatMessage(val);
  });

  document.querySelectorAll(".quick-prompts .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.getElementById("chat-input").value = chip.dataset.prompt;
      document.getElementById("chat-input").focus();
    });
  });

  document.getElementById("new-session-btn").addEventListener("click", async () => {
    await apiFetch(`/api/sessions/${encodeURIComponent(currentSessionId)}`, { method: "DELETE" }).catch(() => {});
    currentSessionId = `sess-${Math.random().toString(36).slice(2, 10)}`;
    document.getElementById("chat-session-badge").textContent = `Session: ${currentSessionId}`;
    document.getElementById("chat-messages").innerHTML = `
      <div class="msg msg-assistant">
        <div class="msg-bubble"><p>New session started. How can I assist you today?</p></div>
      </div>`;
    updateInspector({ detected_intent: "--", escalated: false, usage: {}, tools_used: [] });
    loadHealthAndOverview();
    showToast("Started a fresh conversation session", "info");
  });

  document.querySelectorAll(".filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      ticketFilter = btn.dataset.ticketFilter;
      document.querySelectorAll(".filter-pill").forEach((b) => b.classList.toggle("active", b === btn));
      renderTicketsTable();
    });
  });

  document.getElementById("ticket-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const feedback = document.getElementById("ticket-feedback");
    const submitBtn = document.getElementById("ticket-submit-btn");
    submitBtn.disabled = true;
    try {
      const res = await apiFetch("/api/tickets", {
        method: "POST",
        body: JSON.stringify({
          customer_name: document.getElementById("ticket-name").value.trim(),
          priority: document.getElementById("ticket-priority").value,
          issue_description: document.getElementById("ticket-desc").value.trim(),
        }),
      });
      feedback.className = "form-feedback ok";
      feedback.textContent = `Created ticket ${res.ticket.ticket_id} successfully.`;
      showToast(`Ticket ${res.ticket.ticket_id} created`, "ok");
      e.target.reset();
      loadTickets();
      loadHealthAndOverview();
    } catch (err) {
      feedback.className = "form-feedback err";
      feedback.textContent = `Error: ${err.message}`;
      showToast(err.message, "err");
    } finally {
      submitBtn.disabled = false;
    }
  });

  document.querySelectorAll(".copy-prompt-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const text = document.getElementById(btn.dataset.target)?.textContent || "";
      copyTextToClipboard(text, "Prompt copied to clipboard");
    });
  });

  document.querySelectorAll(".preset-bar .chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ids = new Set((btn.dataset.preset || "").split(",").filter(Boolean));
      const select = document.getElementById("lab-case-select");
      Array.from(select.options).forEach((opt) => {
        opt.selected = ids.has(opt.value);
      });
      showToast(ids.size ? `Selected ${ids.size} preset cases` : "Cleared selection (defaults to Core 3)", "info");
    });
  });

  document.getElementById("run-det-eval-btn").addEventListener("click", () => runLabComparison("deterministic_preview"));
  document.getElementById("run-live-eval-btn").addEventListener("click", () => runLabComparison("live_claude"));

  initializeAppSession();
});
