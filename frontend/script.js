const API_BASE = window.location.protocol === "file:" ? "http://127.0.0.1:8000" : window.location.origin;

const PAGE_META = {
  overview: {
    title: "Overview",
    subtitle: "Real-time system health, mock business datasets, and agent workspace",
  },
  chat: {
    title: "AI Chat",
    subtitle: "Interactive Claude conversational agent with real Python tool calling & memory",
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
};

let currentSessionId = `sess-${Math.random().toString(36).slice(2, 10)}`;
let apiKeyConfigured = false;
let authToken = sessionStorage.getItem("salesmate_token") || "";
let authMode = "login";

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function showAuthModal(message = "") {
  document.getElementById("auth-overlay").classList.remove("hidden");
  document.getElementById("user-profile-box").classList.add("hidden");
  if (message) {
    document.getElementById("auth-feedback").textContent = message;
  }
}

function hideAuthModal(user) {
  document.getElementById("auth-overlay").classList.add("hidden");
  document.getElementById("auth-feedback").textContent = "";
  if (user) {
    document.getElementById("user-display-name").textContent = user.full_name;
    document.getElementById("user-display-email").textContent = user.email;
    document.getElementById("user-profile-box").classList.remove("hidden");
  }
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

function switchPage(pageId) {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.page === pageId);
  });
  document.querySelectorAll(".page").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `page-${pageId}`);
  });
  const meta = PAGE_META[pageId] || PAGE_META.overview;
  document.getElementById("page-title").textContent = meta.title;
  document.getElementById("page-subtitle").textContent = meta.subtitle;
  document.getElementById("sidebar").classList.remove("open");

  if (pageId === "insights") loadInsights();
  if (pageId === "tickets") loadTickets();
  if (pageId === "analytics") loadAnalytics();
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
    modelMeta.textContent = `Provider: ${providerLabel} | ${health.model}`;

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

    const prodBody = document.getElementById("overview-products-body");
    prodBody.innerHTML = prodRes.products
      .map(
        (p) => `
      <tr>
        <td><code>${escapeHtml(p.id)}</code></td>
        <td><strong>${escapeHtml(p.name)}</strong><br><span class="muted">${escapeHtml(p.category)}</span></td>
        <td>$${Number(p.price).toFixed(2)}</td>
        <td>${
          p.in_stock
            ? `<span class="badge badge-ok">In Stock (${p.stock_count})</span>`
            : `<span class="badge badge-danger">Out of Stock</span>`
        }</td>
      </tr>`
      )
      .join("");

    const ordBody = document.getElementById("overview-orders-body");
    ordBody.innerHTML = ordRes.orders
      .map(
        (o) => `
      <tr>
        <td><code>${escapeHtml(o.order_id)}</code></td>
        <td>${escapeHtml(o.customer_name)}<br><span class="muted">${escapeHtml(o.product_name)}</span></td>
        <td><span class="badge ${o.status === "Delayed" || o.status === "Cancelled" ? "badge-danger" : "badge-ok"}">${escapeHtml(o.status)}</span></td>
        <td>${escapeHtml(o.estimated_delivery || "N/A")}</td>
      </tr>`
      )
      .join("");
  } catch (err) {
    dot.className = "status-indicator err";
    statusText.textContent = "Backend Offline";
    showBanner(`Could not connect to backend API (${err.message}). Start FastAPI with uvicorn backend.main:app --reload.`, "error");
  }
}

function appendChatMessage(role, text) {
  const container = document.getElementById("chat-messages");
  const wrapper = document.createElement("div");
  wrapper.className = `msg msg-${role}`;
  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  bubble.textContent = text;
  wrapper.appendChild(bubble);
  container.appendChild(wrapper);
  container.scrollTop = container.scrollHeight;
  return wrapper;
}

function updateInspector(data) {
  document.getElementById("inspector-intent").textContent = data.detected_intent || "--";
  document.getElementById("inspector-escalated").textContent = data.escalated ? "Yes (Human Handoff)" : "No";
  const inTok = data.usage?.input_tokens || 0;
  const outTok = data.usage?.output_tokens || 0;
  document.getElementById("inspector-tokens").textContent = `${inTok} / ${outTok}`;

  const toolsEl = document.getElementById("inspector-tools");
  if (!data.tools_used || data.tools_used.length === 0) {
    toolsEl.innerHTML = `<p class="muted">No backend tools were invoked for this turn.</p>`;
    return;
  }

  toolsEl.innerHTML = data.tools_used
    .map(
      (t) => `
    <div class="tool-card">
      <div>
        <strong>${escapeHtml(t.tool_name)}</strong>
        <span class="badge ${t.success ? "badge-ok" : "badge-danger"}">${t.success ? "Success" : "Failed"}</span>
        <span class="muted">(${t.duration_ms} ms)</span>
      </div>
      <pre>${escapeHtml(JSON.stringify({ arguments: t.arguments, result: t.result }, null, 2))}</pre>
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

  const loadingBubble = appendChatMessage("assistant", "SalesMate is thinking...");

  try {
    const data = await apiFetch("/chat", {
      method: "POST",
      body: JSON.stringify({ message, session_id: currentSessionId }),
    });
    currentSessionId = data.session_id;
    document.getElementById("chat-session-badge").textContent = `Session: ${currentSessionId}`;
    loadingBubble.querySelector(".msg-bubble").textContent = data.reply;
    updateInspector(data);
    loadHealthAndOverview();
  } catch (err) {
    loadingBubble.querySelector(".msg-bubble").textContent = `Error: ${err.message}`;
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
        <td><strong>${escapeHtml(c.name)}</strong><br><span class="muted">${escapeHtml(c.email)} | ${escapeHtml(c.phone)}</span></td>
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
          <td>${s.turn_count}</td>
          <td>${escapeHtml(s.last_intent)}</td>
          <td><button class="btn btn-secondary btn-sm clear-session-btn" data-session-id="${escapeHtml(s.session_id)}">Clear</button></td>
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
  await apiFetch(`/api/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" });
  loadInsights();
  loadHealthAndOverview();
}

async function loadTickets() {
  try {
    const res = await apiFetch("/api/tickets");
    const tbody = document.getElementById("tickets-body");
    tbody.innerHTML = res.tickets
      .map(
        (t) => `
      <tr>
        <td><code>${escapeHtml(t.ticket_id)}</code></td>
        <td>${escapeHtml(t.customer_name)}</td>
        <td>${escapeHtml(t.issue_description)}</td>
        <td><span class="badge ${t.priority === "high" || t.priority === "urgent" ? "badge-danger" : "badge-live"}">${escapeHtml(t.priority)}</span></td>
        <td>${escapeHtml(t.status)}${t.escalated ? ' <span class="badge badge-danger">Escalated</span>' : ""}</td>
      </tr>`
      )
      .join("");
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
        <td><code>${escapeHtml(key)}</code></td>
        <td>${b.checks[key] ? "Pass" : "Missing"}</td>
        <td>${i.checks[key] ? "Pass" : "Missing"}</td>
      </tr>`
      )
      .join("");

    area.innerHTML = `
      <div class="banner warn">${escapeHtml(report.note)}</div>
      <h4>Deterministic Prompt Structure Comparison</h4>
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

  const caseRows = report.results
    .map(
      (r) => `
    <tr>
      <td><strong>${escapeHtml(r.id)}</strong><br><span class="muted">${escapeHtml(r.scenario)}</span></td>
      <td>
        <div><strong>Score: ${r.basic.metrics.overall_score}%</strong> | Tools: ${escapeHtml((r.basic.metrics.actual_tools || []).join(", ") || "None")} | Risk: ${escapeHtml(r.basic.metrics.hallucination_risk)}</div>
        <div class="muted">${escapeHtml(r.basic.reply)}</div>
      </td>
      <td>
        <div><strong>Score: ${r.improved.metrics.overall_score}%</strong> | Tools: ${escapeHtml((r.improved.metrics.actual_tools || []).join(", ") || "None")} | Risk: ${escapeHtml(r.improved.metrics.hallucination_risk)}</div>
        <div class="muted">${escapeHtml(r.improved.reply)}</div>
      </td>
    </tr>`
    )
    .join("");

  area.innerHTML = `
    <p class="muted" style="margin-bottom:10px;">
      Model: <code>${escapeHtml(report.model)}</code> | Cases: ${report.cases_evaluated} | Executed: ${escapeHtml(report.executed_at)}
    </p>
    <div class="table-wrap" style="margin-bottom:14px;">
      <table>
        <thead>
          <tr><th>Metric</th><th>Basic Prompt</th><th>Improved Prompt</th></tr>
        </thead>
        <tbody>
          <tr><td>Average Overall Score</td><td>${sBasic.avg_overall_score}%</td><td><strong>${sImp.avg_overall_score}%</strong></td></tr>
          <tr><td>Objective Keyword Accuracy</td><td>${sBasic.avg_accuracy_score}%</td><td><strong>${sImp.avg_accuracy_score}%</strong></td></tr>
          <tr><td>Instruction &amp; Tool Following</td><td>${sBasic.avg_instruction_following}%</td><td><strong>${sImp.avg_instruction_following}%</strong></td></tr>
          <tr><td>Relevance &amp; Clarity</td><td>${sBasic.avg_relevance_clarity}%</td><td><strong>${sImp.avg_relevance_clarity}%</strong></td></tr>
          <tr><td>High Hallucination Cases</td><td>${sBasic.high_hallucination_cases}</td><td>${sImp.high_hallucination_cases}</td></tr>
        </tbody>
      </table>
    </div>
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

  statusEl.textContent = mode === "live_claude" ? "Running live AI prompt comparison..." : "Running deterministic audit...";

  try {
    const report = await apiFetch("/api/prompts/compare", {
      method: "POST",
      body: JSON.stringify({
        test_case_ids: selectedIds.length ? selectedIds : null,
        custom_input: customInput,
        mode,
      }),
    });
    statusEl.textContent = "Comparison complete.";
    renderLabComparison(report);
  } catch (err) {
    statusEl.textContent = `Error: ${err.message}`;
  }
}

function renderBarChart(containerId, countsObj, emptyText) {
  const container = document.getElementById(containerId);
  const entries = Object.entries(countsObj || {});
  if (entries.length === 0) {
    container.innerHTML = `<p class="muted">${escapeHtml(emptyText)}</p>`;
    return;
  }
  const maxVal = Math.max(1, ...entries.map(([, v]) => v));
  container.innerHTML = entries
    .map(
      ([label, count]) => `
    <div class="bar-row">
      <span>${escapeHtml(label)}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.round((count / maxVal) * 100)}%"></div></div>
      <strong>${count}</strong>
    </div>`
    )
    .join("");
}

async function loadAnalytics() {
  try {
    const data = await apiFetch("/api/analytics");
    document.getElementById("ana-chats").textContent = data.total_chats;
    document.getElementById("ana-tools").textContent = data.total_tool_calls;
    document.getElementById("ana-escalations").textContent = data.escalations;
    document.getElementById("ana-errors").textContent = data.api_errors + data.tool_failures;

    renderBarChart("intent-chart", data.intent_counts, "No chat intents recorded yet.");
    renderBarChart("tool-chart", data.tool_counts, "No tool calls recorded yet.");
  } catch (err) {
    showBanner(`Failed to load analytics: ${err.message}`, "error");
  }
}

function switchAuthTab(mode) {
  authMode = mode;
  document.getElementById("tab-login").classList.toggle("active", mode === "login");
  document.getElementById("tab-register").classList.toggle("active", mode === "register");
  const isReg = mode === "register";
  document.getElementById("auth-name-label").classList.toggle("hidden", !isReg);
  document.getElementById("auth-name").required = isReg;
  document.getElementById("auth-submit-btn").textContent = isReg ? "Create Account" : "Sign In";
  document.getElementById("auth-feedback").textContent = "";
}

async function initializeAppSession() {
  try {
    const health = await apiFetch("/health");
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

function loadAllDashboardData() {
  loadHealthAndOverview();
  loadTickets();
  loadPromptLab();
  loadAnalytics();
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
    feedback.textContent = "Authenticating...";
    try {
      const email = document.getElementById("auth-email").value.trim();
      const password = document.getElementById("auth-password").value;
      const endpoint = authMode === "register" ? "/api/auth/register" : "/api/auth/login";
      const body =
        authMode === "register"
          ? { full_name: document.getElementById("auth-name").value.trim(), email, password }
          : { email, password };

      const res = await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify(body),
      });
      setAuthToken(res.access_token);
      hideAuthModal(res.user);
      e.target.reset();
      loadAllDashboardData();
    } catch (err) {
      feedback.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("fill-demo-btn").addEventListener("click", () => {
    switchAuthTab("login");
    document.getElementById("auth-email").value = "demo.reviewer@gmail.com";
    document.getElementById("auth-password").value = "SalesMate#2026";
    document.getElementById("auth-form").requestSubmit();
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    setAuthToken("");
    showAuthModal("Signed out safely.");
  });

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchPage(btn.dataset.page));
  });

  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchPage(btn.dataset.jump));
  });

  document.getElementById("mobile-menu-btn").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("open");
  });

  document.getElementById("refresh-all-btn").addEventListener("click", () => {
    loadHealthAndOverview();
    loadTickets();
    loadInsights();
    loadAnalytics();
  });

  document.getElementById("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const val = document.getElementById("chat-input").value.trim();
    if (val) sendChatMessage(val);
  });

  document.querySelectorAll(".chip").forEach((chip) => {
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
        <div class="msg-bubble">New session started. How can I assist you?</div>
      </div>`;
    updateInspector({ detected_intent: "--", escalated: false, usage: {}, tools_used: [] });
    loadHealthAndOverview();
  });

  document.getElementById("ticket-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const feedback = document.getElementById("ticket-feedback");
    try {
      const res = await apiFetch("/api/tickets", {
        method: "POST",
        body: JSON.stringify({
          customer_name: document.getElementById("ticket-name").value.trim(),
          priority: document.getElementById("ticket-priority").value,
          issue_description: document.getElementById("ticket-desc").value.trim(),
        }),
      });
      feedback.textContent = `Created ticket ${res.ticket.ticket_id} successfully.`;
      e.target.reset();
      loadTickets();
      loadHealthAndOverview();
    } catch (err) {
      feedback.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("run-det-eval-btn").addEventListener("click", () => runLabComparison("deterministic_preview"));
  document.getElementById("run-live-eval-btn").addEventListener("click", () => runLabComparison("live_claude"));

  initializeAppSession();
});
