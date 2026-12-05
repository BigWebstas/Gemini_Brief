(() => {
  "use strict";

  const state = {
    authEnabled: false,
    authUsername: null,
    briefs: [],
    recentRuns: [],
    settings: null,
    scheduledJobs: 0,
    view: "feed", // "feed" | "brief"
    selectedBriefId: null,
    briefRuns: [],
    selectedRunId: null,
    markdownMode: "rendered", // "rendered" | "raw"
    pollTimer: null,
    modalTags: { places: [], topics: [], areas: [] },
  };

  const CRON_PRESETS = {
    "0 8 * * *": "Daily at 8:00 AM",
    "0 18 * * *": "Daily at 6:00 PM",
    "0 8 * * 1-5": "Weekdays at 8:00 AM",
    "0 8 * * 1": "Weekly (Mon 8:00 AM)",
    "0 9 * * 5": "Weekly (Fri 9:00 AM)",
    "0 */6 * * *": "Every 6 Hours",
    "0 * * * *": "Every Hour",
  };

  const STARTER_TEMPLATES = [
    {
      title: "Local Weekend Events & New Spots",
      places: ["Denver, CO", "Boulder, CO"],
      topics: ["weekend events", "new restaurant openings", "live music"],
      areas: ["RiNo", "Downtown", "Pearl Street"],
      instructions: "Focus on events happening in the next 7 days. Include dates, locations, estimated cost, and direct links.",
      cron_expression: "0 9 * * 5",
    },
    {
      title: "AI & Cloud Engineering Digest",
      places: ["Global"],
      topics: ["Gemini API updates", "open-weight LLMs", "Docker & Kubernetes releases"],
      areas: ["AI Infrastructure", "Developer Tools"],
      instructions: "Summarize major launches, benchmarks, and breaking changes from the past 24 hours.",
      cron_expression: "0 8 * * 1-5",
    },
    {
      title: "Neighborhood Real Estate & Development Watch",
      places: ["Austin, TX"],
      topics: ["new developments", "zoning approvals", "transit projects"],
      areas: ["East Austin", "South Congress"],
      instructions: "Highlight newly announced projects, city council votes, and construction milestones.",
      cron_expression: "0 8 * * 1",
    },
  ];

  // --- Utilities ---

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeUrl(url) {
    const trimmed = String(url || "").trim();
    if (/^https?:\/\//i.test(trimmed) || /^mailto:/i.test(trimmed)) {
      return trimmed;
    }
    return "";
  }

  function formatInlineMarkdown(text) {
    let out = escapeHtml(text);
    // Inline code first
    out = out.replace(/`([^`]+)`/g, (_, code) => `<code>${code}</code>`);
    // Markdown links [label](url)
    out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
      const safe = sanitizeUrl(url.replace(/&amp;/g, "&"));
      if (!safe) return label;
      return `<a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });
    // Bold & italic
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/__([^_]+)__/g, "<strong>$1</strong>");
    out = out.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, "$1<em>$2</em>");
    out = out.replace(/(^|[\s(])_([^_\n]+)_(?=[\s).,!?:;]|$)/g, "$1<em>$2</em>");
    return out;
  }

  function renderMarkdown(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const html = [];
    let i = 0;

    function isTableSeparator(line) {
      return /^\s*\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(line);
    }

    function splitTableRow(line) {
      return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
    }

    while (i < lines.length) {
      const line = lines[i];

      // Fenced code block
      if (/^```/.test(line.trim())) {
        const codeLines = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i].trim())) {
          codeLines.push(lines[i]);
          i++;
        }
        i++;
        html.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
        continue;
      }

      // Blank line
      if (!line.trim()) {
        i++;
        continue;
      }

      // Horizontal rule
      if (/^(\*{3,}|-{3,}|_{3,})\s*$/.test(line.trim())) {
        html.push("<hr />");
        i++;
        continue;
      }

      // Headings
      const heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        const level = heading[1].length;
        html.push(`<h${level}>${formatInlineMarkdown(heading[2].trim())}</h${level}>`);
        i++;
        continue;
      }

      // Table
      if (line.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        const headers = splitTableRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        const thead = `<thead><tr>${headers.map((h) => `<th>${formatInlineMarkdown(h)}</th>`).join("")}</tr></thead>`;
        const tbody = `<tbody>${rows
          .map((r) => `<tr>${r.map((c) => `<td>${formatInlineMarkdown(c)}</td>`).join("")}</tr>`)
          .join("")}</tbody>`;
        html.push(`<table>${thead}${tbody}</table>`);
        continue;
      }

      // Blockquote
      if (/^\s*>\s?/.test(line)) {
        const quoteLines = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          quoteLines.push(lines[i].replace(/^\s*>\s?/, ""));
          i++;
        }
        html.push(
          `<blockquote>${quoteLines.map((l) => formatInlineMarkdown(l)).join("<br />")}</blockquote>`
        );
        continue;
      }

      // Unordered list
      if (/^\s*[-*+]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*+]\s+/, ""));
          i++;
        }
        html.push(`<ul>${items.map((it) => `<li>${formatInlineMarkdown(it)}</li>`).join("")}</ul>`);
        continue;
      }

      // Ordered list
      if (/^\s*\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
          i++;
        }
        html.push(`<ol>${items.map((it) => `<li>${formatInlineMarkdown(it)}</li>`).join("")}</ol>`);
        continue;
      }

      // Paragraph
      const paraLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,6}\s+|```|\s*[-*+]\s+|\s*\d+\.\s+|\s*>\s?|(\*{3,}|-{3,}|_{3,})\s*$)/.test(lines[i])
      ) {
        paraLines.push(lines[i].trim());
        i++;
      }
      html.push(`<p>${formatInlineMarkdown(paraLines.join(" "))}</p>`);
    }

    return html.join("\n");
  }

  function formatDateTime(iso) {
    if (!iso) return "—";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function cronLabel(expr) {
    return CRON_PRESETS[expr] || expr;
  }

  function showToast(message, type = "ok") {
    const container = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function showLoginScreen(errorMsg = "") {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
    state.briefs = [];
    state.recentRuns = [];
    state.briefRuns = [];
    state.selectedBriefId = null;
    state.selectedRunId = null;

    document.getElementById("app-shell").classList.add("hidden");
    document.getElementById("login-screen").classList.remove("hidden");
    const errEl = document.getElementById("login-error");
    if (errorMsg) {
      errEl.textContent = errorMsg;
      errEl.classList.remove("hidden");
    } else {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
    document.getElementById("login-password").value = "";
    document.getElementById("login-username").focus();
  }

  function showAppShell() {
    document.getElementById("login-screen").classList.add("hidden");
    document.getElementById("app-shell").classList.remove("hidden");
    const logoutBtn = document.getElementById("btn-logout");
    logoutBtn.classList.toggle("hidden", !state.authEnabled);
    if (state.authUsername) {
      logoutBtn.title = `Sign out (${state.authUsername})`;
    }
  }

  async function api(path, options = {}) {
    const opts = {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const res = await fetch(path, opts);
    if (res.status === 204) return null;
    const text = await res.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!res.ok) {
      const detail =
        (data && (data.detail || (Array.isArray(data.detail) ? data.detail[0]?.msg : null))) ||
        `Request failed (${res.status})`;
      if (res.status === 401 && !path.startsWith("/api/auth/")) {
        state.authEnabled = true;
        showLoginScreen("Your session has expired. Please sign in again.");
      }
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  // --- Data loading ---

  async function refreshAll() {
    const [briefs, runs, settings, health] = await Promise.all([
      api("/api/briefs"),
      api("/api/runs?limit=30"),
      api("/api/settings"),
      api("/api/health"),
    ]);
    state.briefs = briefs;
    state.recentRuns = runs;
    state.settings = settings;
    state.scheduledJobs = health.scheduled_jobs || 0;

    if (state.view === "brief" && state.selectedBriefId) {
      const stillExists = briefs.some((b) => b.id === state.selectedBriefId);
      if (stillExists) {
        state.briefRuns = await api(`/api/briefs/${state.selectedBriefId}/runs?limit=30`);
        if (!state.selectedRunId || !state.briefRuns.some((r) => r.id === state.selectedRunId)) {
          state.selectedRunId = state.briefRuns[0]?.id ?? null;
        }
      } else {
        state.view = "feed";
        state.selectedBriefId = null;
        state.briefRuns = [];
        state.selectedRunId = null;
      }
    }

    renderStatus();
    renderSidebar();
    renderMain();
    schedulePollingIfNeeded();
  }

  function hasActiveRuns() {
    const inRecent = state.recentRuns.some((r) => r.status === "running");
    const inBrief = state.briefRuns.some((r) => r.status === "running");
    const inLatest = state.briefs.some((b) => b.latest_run && b.latest_run.status === "running");
    return inRecent || inBrief || inLatest;
  }

  function schedulePollingIfNeeded() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
    if (hasActiveRuns()) {
      state.pollTimer = setTimeout(() => {
        refreshAll().catch(() => {});
      }, 2200);
    }
  }

  // --- Rendering ---

  function renderStatus() {
    const s = state.settings;
    if (!s) return;

    const pillGemini = document.getElementById("pill-gemini");
    const pillGeminiText = document.getElementById("pill-gemini-text");
    pillGemini.className = `status-pill ${s.has_gemini_api_key ? "ok" : "warn"}`;
    pillGeminiText.textContent = s.has_gemini_api_key
      ? `Gemini: ${s.gemini_model}`
      : "Add Gemini API Key";

    const pillSmtp = document.getElementById("pill-smtp");
    const pillSmtpText = document.getElementById("pill-smtp-text");
    pillSmtp.className = `status-pill ${s.smtp_configured ? "ok" : ""}`;
    pillSmtpText.textContent = s.smtp_configured ? "Email Ready" : "Email Optional";

    document.getElementById("pill-schedule-text").textContent =
      `${state.scheduledJobs} scheduled`;
  }

  function renderSidebar() {
    const feedBtn = document.getElementById("btn-feed-view");
    feedBtn.classList.toggle("active", state.view === "feed");
    document.getElementById("feed-count").textContent = String(state.recentRuns.length);

    const listEl = document.getElementById("brief-list");
    if (!state.briefs.length) {
      listEl.innerHTML = `<div class="sidebar-empty">No briefs yet. Click <strong>+ New Brief</strong> to start.</div>`;
      return;
    }

    listEl.innerHTML = state.briefs
      .map((b) => {
        const isActive = state.view === "brief" && state.selectedBriefId === b.id;
        const isRunning = b.latest_run?.status === "running";
        const statusBadge = isRunning
          ? `<span class="badge badge-info"><span class="spinner"></span> Running</span>`
          : b.enabled
            ? `<span class="badge badge-ok">Active</span>`
            : `<span class="badge badge-muted">Paused</span>`;

        const previewPills = [
          ...b.places.slice(0, 2).map((p) => `<span class="pill pill-place">${escapeHtml(p)}</span>`),
          ...b.topics.slice(0, 2).map((t) => `<span class="pill pill-topic">${escapeHtml(t)}</span>`),
          ...b.areas.slice(0, 1).map((a) => `<span class="pill pill-area">${escapeHtml(a)}</span>`),
        ].join("");

        return `
          <div class="brief-item ${isActive ? "active" : ""}" data-brief-id="${b.id}">
            <div class="brief-item-top">
              <div class="brief-item-title">${escapeHtml(b.title)}</div>
              ${statusBadge}
            </div>
            <div class="brief-item-meta">
              <span>${escapeHtml(cronLabel(b.cron_expression))}</span>
              ${b.send_email ? "<span>• Email</span>" : ""}
            </div>
            ${previewPills ? `<div class="mini-pills">${previewPills}</div>` : ""}
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".brief-item").forEach((el) => {
      el.addEventListener("click", () => {
        selectBrief(Number(el.dataset.briefId));
      });
    });
  }

  function renderMain() {
    const main = document.getElementById("main-panel");
    if (!state.briefs.length) {
      renderWelcome(main);
      return;
    }
    if (state.view === "feed") {
      renderFeed(main);
      return;
    }
    renderBriefDetail(main);
  }

  function renderWelcome(container) {
    container.innerHTML = `
      <div class="card hero-empty">
        <h2>Welcome to Gemini Brief</h2>
        <p>
          Enter specific places, topics, and areas you care about. Gemini will search the web on your schedule,
          compile a crisp Markdown briefing, display it here, and optionally email it to you.
        </p>
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
          <button class="btn btn-primary" id="welcome-create-btn" type="button">+ Create Your First Brief</button>
          ${
            !state.settings?.has_gemini_api_key
              ? `<button class="btn btn-secondary" id="welcome-settings-btn" type="button">Configure Gemini API Key</button>`
              : ""
          }
        </div>
        <div class="starter-grid">
          ${STARTER_TEMPLATES.map(
            (tpl, idx) => `
            <div class="starter-card" data-starter="${idx}">
              <h4>${escapeHtml(tpl.title)}</h4>
              <p>${escapeHtml([...tpl.places, ...tpl.topics.slice(0, 2)].join(" • "))}</p>
            </div>
          `
          ).join("")}
        </div>
      </div>
    `;

    document.getElementById("welcome-create-btn").addEventListener("click", () => openBriefModal());
    const setBtn = document.getElementById("welcome-settings-btn");
    if (setBtn) setBtn.addEventListener("click", openSettingsModal);

    container.querySelectorAll(".starter-card").forEach((card) => {
      card.addEventListener("click", () => {
        const tpl = STARTER_TEMPLATES[Number(card.dataset.starter)];
        openBriefModal(null, tpl);
      });
    });
  }

  function renderFeed(container) {
    if (!state.recentRuns.length) {
      container.innerHTML = `
        <div class="card hero-empty">
          <h2>Your briefs are ready to run</h2>
          <p>Select a brief in the sidebar and click <strong>Run Now</strong> to generate your first Markdown briefing, or wait for the next scheduled run.</p>
        </div>
      `;
      return;
    }

    container.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">
        <h2 style="margin:0;">Recent Briefings</h2>
        <span class="hint">Showing latest ${state.recentRuns.length} run(s) across all briefs</span>
      </div>
      ${state.recentRuns
        .map((run) => {
          const statusBadge = renderRunStatusBadge(run);
          const emailBadge = renderEmailBadge(run);
          const bodyHtml =
            run.status === "completed"
              ? `<div class="feed-preview markdown-body">${renderMarkdown(run.markdown_content)}</div>`
              : run.status === "running"
                ? `<div class="running-banner" style="margin-top:10px;"><span class="spinner"></span> Gemini is searching and compiling this brief…</div>`
                : `<div class="alert alert-danger" style="margin-top:10px;margin-bottom:0;">${escapeHtml(run.error_message || "Run failed")}</div>`;
          return `
            <article class="card feed-card" data-brief-id="${run.brief_id}" data-run-id="${run.id}">
              <div class="detail-header">
                <div>
                  <h3 style="margin:0 0 4px;">${escapeHtml(run.brief_title)}</h3>
                  <div class="meta-row">
                    ${statusBadge}
                    ${emailBadge}
                    <span>${escapeHtml(run.trigger_type === "scheduled" ? "Scheduled" : "Manual")}</span>
                    <span>• ${escapeHtml(formatDateTime(run.started_at))}</span>
                    ${run.model_used ? `<span>• ${escapeHtml(run.model_used)}</span>` : ""}
                  </div>
                </div>
                <button class="btn btn-ghost btn-sm" type="button">Open Brief →</button>
              </div>
              ${bodyHtml}
            </article>
          `;
        })
        .join("")}
    `;

    container.querySelectorAll(".feed-card").forEach((card) => {
      card.addEventListener("click", () => {
        selectBrief(Number(card.dataset.briefId), Number(card.dataset.runId));
      });
    });
  }

  function renderRunStatusBadge(run) {
    if (run.status === "completed") return `<span class="badge badge-ok">Completed</span>`;
    if (run.status === "running") return `<span class="badge badge-info"><span class="spinner"></span> Running</span>`;
    return `<span class="badge badge-danger">Failed</span>`;
  }

  function renderEmailBadge(run) {
    const badges = [];
    if (run.email_status === "sent") badges.push(`<span class="badge badge-ok">Emailed</span>`);
    else if (run.email_status === "failed") badges.push(`<span class="badge badge-warn">Email Failed</span>`);
    if (run.inbox_path) {
      badges.push(`<span class="badge badge-info" title="${escapeHtml(run.inbox_path)}">Inbox .md</span>`);
    } else if (run.inbox_error) {
      badges.push(`<span class="badge badge-warn" title="${escapeHtml(run.inbox_error)}">Inbox Failed</span>`);
    }
    return badges.join(" ");
  }

  function renderBriefDetail(container) {
    const brief = state.briefs.find((b) => b.id === state.selectedBriefId);
    if (!brief) {
      renderFeed(container);
      return;
    }

    const activeRun =
      state.briefRuns.find((r) => r.id === state.selectedRunId) || state.briefRuns[0] || null;
    const isRunning = state.briefRuns.some((r) => r.status === "running");

    container.innerHTML = `
      <section class="card">
        <div class="detail-header">
          <div>
            <h2>${escapeHtml(brief.title)}</h2>
            <div class="meta-row">
              ${
                brief.enabled
                  ? `<span class="badge badge-ok">Schedule Active</span>`
                  : `<span class="badge badge-muted">Schedule Paused</span>`
              }
              <span>${escapeHtml(cronLabel(brief.cron_expression))} (<code>${escapeHtml(brief.cron_expression)}</code>, ${escapeHtml(brief.timezone)})</span>
              ${brief.next_run_at ? `<span>• Next run: <strong>${escapeHtml(formatDateTime(brief.next_run_at))}</strong></span>` : ""}
              ${
                brief.send_email
                  ? `<span class="badge badge-info">Auto-Email On</span>`
                  : `<span class="badge badge-muted">Web UI Only</span>`
              }
            </div>
          </div>
          <div class="detail-actions">
            <button class="btn btn-primary" id="btn-run-now" type="button" ${isRunning ? "disabled" : ""}>
              ${isRunning ? `<span class="spinner"></span> Running…` : "▶ Run Now"}
            </button>
            <button class="btn btn-ghost" id="btn-toggle-enabled" type="button">
              ${brief.enabled ? "Pause" : "Resume"}
            </button>
            <button class="btn btn-ghost" id="btn-edit-brief" type="button">Edit</button>
            <button class="btn btn-danger" id="btn-delete-brief" type="button">Delete</button>
          </div>
        </div>

        <div class="scope-grid">
          <div>
            <div class="scope-group-label">Places / Locations</div>
            <div class="pill-list">
              ${
                brief.places.length
                  ? brief.places.map((p) => `<span class="pill pill-place">${escapeHtml(p)}</span>`).join("")
                  : `<span class="hint">None specified</span>`
              }
            </div>
          </div>
          <div>
            <div class="scope-group-label">Topics</div>
            <div class="pill-list">
              ${
                brief.topics.length
                  ? brief.topics.map((t) => `<span class="pill pill-topic">${escapeHtml(t)}</span>`).join("")
                  : `<span class="hint">None specified</span>`
              }
            </div>
          </div>
          <div>
            <div class="scope-group-label">Areas / Categories</div>
            <div class="pill-list">
              ${
                brief.areas.length
                  ? brief.areas.map((a) => `<span class="pill pill-area">${escapeHtml(a)}</span>`).join("")
                  : `<span class="hint">None specified</span>`
              }
            </div>
          </div>
        </div>

        ${
          brief.instructions
            ? `<div class="instructions-box"><strong>Instructions:</strong> ${escapeHtml(brief.instructions)}</div>`
            : ""
        }
      </section>

      <section class="card" id="run-viewer-card">
        ${renderRunViewer(activeRun)}
      </section>

      <section class="card">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">
          <h3 style="margin:0;">Run History</h3>
          <span class="hint">${state.briefRuns.length} saved run(s)</span>
        </div>
        ${
          state.briefRuns.length
            ? `<div class="history-list">
                ${state.briefRuns
                  .map(
                    (run) => `
                  <div class="history-row ${activeRun && run.id === activeRun.id ? "active" : ""}" data-run-id="${run.id}">
                    <div class="meta-row">
                      ${renderRunStatusBadge(run)}
                      ${renderEmailBadge(run)}
                      <strong>${escapeHtml(formatDateTime(run.started_at))}</strong>
                      <span>${escapeHtml(run.trigger_type === "scheduled" ? "Scheduled" : "Manual")}</span>
                      ${run.model_used ? `<span>• ${escapeHtml(run.model_used)}</span>` : ""}
                    </div>
                    <button class="btn btn-ghost btn-sm btn-del-run" data-del-run="${run.id}" type="button">Delete</button>
                  </div>
                `
                  )
                  .join("")}
              </div>`
            : `<p class="hint" style="margin:0;">No runs yet. Click <strong>Run Now</strong> above to generate the first Markdown briefing.</p>`
        }
      </section>
    `;

    // Bind detail actions
    document.getElementById("btn-run-now").addEventListener("click", () => triggerBriefRun(brief.id));
    document.getElementById("btn-toggle-enabled").addEventListener("click", () => toggleBriefEnabled(brief));
    document.getElementById("btn-edit-brief").addEventListener("click", () => openBriefModal(brief));
    document.getElementById("btn-delete-brief").addEventListener("click", () => deleteBrief(brief));

    // Bind viewer actions if an active run exists
    if (activeRun && activeRun.status === "completed") {
      const btnRendered = document.getElementById("btn-md-rendered");
      const btnRaw = document.getElementById("btn-md-raw");
      const btnCopy = document.getElementById("btn-md-copy");
      const btnEmail = document.getElementById("btn-md-email");
      if (btnRendered) {
        btnRendered.addEventListener("click", () => {
          state.markdownMode = "rendered";
          renderMain();
        });
      }
      if (btnRaw) {
        btnRaw.addEventListener("click", () => {
          state.markdownMode = "raw";
          renderMain();
        });
      }
      if (btnCopy) {
        btnCopy.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(activeRun.markdown_content || "");
            showToast("Markdown copied to clipboard");
          } catch {
            showToast("Could not copy automatically — switch to Raw view to copy.", "error");
          }
        });
      }
      if (btnEmail) {
        btnEmail.addEventListener("click", () => emailExistingRun(activeRun.id));
      }
    }

    container.querySelectorAll(".history-row").forEach((row) => {
      row.addEventListener("click", (evt) => {
        if (evt.target.closest(".btn-del-run")) return;
        state.selectedRunId = Number(row.dataset.runId);
        renderMain();
      });
    });

    container.querySelectorAll(".btn-del-run").forEach((btn) => {
      btn.addEventListener("click", async (evt) => {
        evt.stopPropagation();
        const runId = Number(btn.dataset.delRun);
        if (!confirm("Delete this saved run?")) return;
        try {
          await api(`/api/runs/${runId}`, { method: "DELETE" });
          showToast("Run deleted");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  }

  function renderRunViewer(run) {
    if (!run) {
      return `
        <div class="hero-empty" style="padding:28px 12px;">
          <h3 style="margin:0 0 6px;">No briefing generated yet</h3>
          <p style="margin:0;">Click <strong>Run Now</strong> to have Gemini search Google and compile a fresh Markdown list.</p>
        </div>
      `;
    }

    if (run.status === "running") {
      return `
        <div class="running-banner">
          <span class="spinner"></span>
          <div>
            <strong>Gemini is searching Google and compiling your Markdown brief…</strong>
            <div class="hint" style="color:inherit;opacity:0.85;">Started ${escapeHtml(formatDateTime(run.started_at))} • This page updates automatically.</div>
          </div>
        </div>
      `;
    }

    if (run.status === "failed") {
      return `
        <div class="alert alert-danger" style="margin-bottom:0;">
          <strong>Run failed (${escapeHtml(formatDateTime(run.started_at))}):</strong><br />
          ${escapeHtml(run.error_message || "Unknown error")}
        </div>
      `;
    }

    const emailWarning = [
      run.email_status === "failed"
        ? `<div class="alert alert-warn"><strong>Brief generated, but email delivery failed:</strong> ${escapeHtml(run.email_error)}</div>`
        : "",
      run.inbox_error
        ? `<div class="alert alert-warn"><strong>Brief generated, but saving to inbox failed:</strong> ${escapeHtml(run.inbox_error)}</div>`
        : "",
    ].join("");

    const body =
      state.markdownMode === "raw"
        ? `<pre class="raw-markdown">${escapeHtml(run.markdown_content)}</pre>`
        : `<div class="markdown-body">${renderMarkdown(run.markdown_content)}</div>`;

    const hasGrounding = (run.sources && run.sources.length) || (run.search_queries && run.search_queries.length);
    const groundingHtml = hasGrounding
      ? `
        <details class="grounding-details">
          <summary>Search Queries (${run.search_queries.length}) & Grounded Sources (${run.sources.length})</summary>
          ${
            run.search_queries.length
              ? `<div style="margin-top:10px;"><strong style="font-size:12px;">Queries run by Gemini:</strong>
                   <div class="pill-list" style="margin-top:6px;">
                     ${run.search_queries.map((q) => `<span class="badge badge-muted">${escapeHtml(q)}</span>`).join("")}
                   </div>
                 </div>`
              : ""
          }
          ${
            run.sources.length
              ? `<div style="margin-top:12px;"><strong style="font-size:12px;">Grounded Web Sources:</strong>
                   <ul class="grounding-list">
                     ${run.sources
                       .map((s) => {
                         const safe = sanitizeUrl(s.url);
                         return safe
                           ? `<li><a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.title || s.url)}</a></li>`
                           : `<li>${escapeHtml(s.title || s.url)}</li>`;
                       })
                       .join("")}
                   </ul>
                 </div>`
              : ""
          }
        </details>
      `
      : "";

    return `
      <div class="viewer-toolbar">
        <div class="meta-row">
          ${renderRunStatusBadge(run)}
          ${renderEmailBadge(run)}
          <span>${escapeHtml(formatDateTime(run.finished_at || run.started_at))}</span>
          ${run.model_used ? `<span>• ${escapeHtml(run.model_used)}</span>` : ""}
        </div>
        <div class="detail-actions">
          <div class="segmented">
            <button id="btn-md-rendered" type="button" class="${state.markdownMode === "rendered" ? "active" : ""}">Rendered</button>
            <button id="btn-md-raw" type="button" class="${state.markdownMode === "raw" ? "active" : ""}">Raw MD</button>
          </div>
          <button class="btn btn-ghost btn-sm" id="btn-md-copy" type="button">Copy MD</button>
          <a class="btn btn-ghost btn-sm" href="/api/runs/${run.id}/markdown" download style="text-decoration:none;">Download .md</a>
          <button class="btn btn-secondary btn-sm" id="btn-md-email" type="button">Email Brief</button>
        </div>
      </div>
      ${emailWarning}
      ${body}
      ${groundingHtml}
    `;
  }

  // --- Actions ---

  async function selectBrief(briefId, runId = null) {
    state.view = "brief";
    state.selectedBriefId = briefId;
    state.selectedRunId = runId;
    try {
      state.briefRuns = await api(`/api/briefs/${briefId}/runs?limit=30`);
      if (!state.selectedRunId && state.briefRuns.length) {
        state.selectedRunId = state.briefRuns[0].id;
      }
      renderSidebar();
      renderMain();
      schedulePollingIfNeeded();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function triggerBriefRun(briefId) {
    try {
      const run = await api(`/api/briefs/${briefId}/run`, { method: "POST" });
      state.selectedRunId = run.id;
      showToast("Brief started — Gemini is searching…");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function toggleBriefEnabled(brief) {
    try {
      await api(`/api/briefs/${brief.id}`, {
        method: "PUT",
        body: JSON.stringify({
          title: brief.title,
          topics: brief.topics,
          places: brief.places,
          areas: brief.areas,
          instructions: brief.instructions,
          cron_expression: brief.cron_expression,
          timezone: brief.timezone,
          enabled: !brief.enabled,
          send_email: brief.send_email,
          email_recipients: brief.email_recipients,
        }),
      });
      showToast(brief.enabled ? "Schedule paused" : "Schedule resumed");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function deleteBrief(brief) {
    if (!confirm(`Delete "${brief.title}" and all of its saved runs?`)) return;
    try {
      await api(`/api/briefs/${brief.id}`, { method: "DELETE" });
      showToast("Brief deleted");
      state.view = "feed";
      state.selectedBriefId = null;
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function emailExistingRun(runId) {
    try {
      await api(`/api/runs/${runId}/email`, {
        method: "POST",
        body: JSON.stringify({ recipients: "" }),
      });
      showToast("Brief emailed successfully");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // --- Brief Modal & Tag Inputs ---

  function renderModalTags(field) {
    const container = document.getElementById(`chips-${field}`);
    const pillClass =
      field === "places" ? "pill-place" : field === "topics" ? "pill-topic" : "pill-area";
    container.innerHTML = state.modalTags[field]
      .map(
        (tag, idx) => `
        <span class="tag-chip ${pillClass}">
          ${escapeHtml(tag)}
          <button type="button" data-field="${field}" data-idx="${idx}" aria-label="Remove">×</button>
        </span>
      `
      )
      .join("");

    container.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.modalTags[btn.dataset.field].splice(Number(btn.dataset.idx), 1);
        renderModalTags(btn.dataset.field);
      });
    });
  }

  function addTagsFromInput(field, rawValue) {
    const parts = String(rawValue || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    for (const part of parts) {
      const exists = state.modalTags[field].some((t) => t.toLowerCase() === part.toLowerCase());
      if (!exists) state.modalTags[field].push(part);
    }
    renderModalTags(field);
  }

  function setupTagInputs() {
    ["places", "topics", "areas"].forEach((field) => {
      const input = document.getElementById(`input-${field}`);
      input.addEventListener("keydown", (evt) => {
        if (evt.key === "Enter" || evt.key === ",") {
          evt.preventDefault();
          addTagsFromInput(field, input.value);
          input.value = "";
        } else if (evt.key === "Backspace" && !input.value && state.modalTags[field].length) {
          state.modalTags[field].pop();
          renderModalTags(field);
        }
      });
      input.addEventListener("blur", () => {
        if (input.value.trim()) {
          addTagsFromInput(field, input.value);
          input.value = "";
        }
      });
    });
  }

  function openBriefModal(brief = null, template = null) {
    const src = brief || template;
    document.getElementById("brief-modal-title").textContent = brief ? "Edit Brief" : "New Brief";
    document.getElementById("brief-id").value = brief ? String(brief.id) : "";
    document.getElementById("brief-title").value = src?.title || "";
    document.getElementById("brief-instructions").value = src?.instructions || "";

    state.modalTags = {
      places: [...(src?.places || [])],
      topics: [...(src?.topics || [])],
      areas: [...(src?.areas || [])],
    };
    ["places", "topics", "areas"].forEach((f) => {
      document.getElementById(`input-${f}`).value = "";
      renderModalTags(f);
    });

    const cron = src?.cron_expression || "0 8 * * *";
    document.getElementById("brief-cron").value = cron;
    const presetSelect = document.getElementById("brief-preset");
    presetSelect.value = CRON_PRESETS[cron] ? cron : "custom";

    const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone || state.settings?.default_timezone || "UTC";
    document.getElementById("brief-timezone").value = brief?.timezone || browserTz;
    document.getElementById("brief-enabled").checked = brief ? brief.enabled : true;
    document.getElementById("brief-send-email").checked = brief ? brief.send_email : false;
    document.getElementById("brief-recipients").value = brief?.email_recipients || "";

    document.getElementById("brief-modal").classList.remove("hidden");
    document.getElementById("brief-title").focus();
  }

  function closeBriefModal() {
    document.getElementById("brief-modal").classList.add("hidden");
  }

  async function saveBriefForm(evt) {
    evt.preventDefault();
    ["places", "topics", "areas"].forEach((field) => {
      const input = document.getElementById(`input-${field}`);
      if (input.value.trim()) {
        addTagsFromInput(field, input.value);
        input.value = "";
      }
    });

    const briefId = document.getElementById("brief-id").value;
    const payload = {
      title: document.getElementById("brief-title").value.trim(),
      places: state.modalTags.places,
      topics: state.modalTags.topics,
      areas: state.modalTags.areas,
      instructions: document.getElementById("brief-instructions").value.trim(),
      cron_expression: document.getElementById("brief-cron").value.trim(),
      timezone: document.getElementById("brief-timezone").value.trim() || "UTC",
      enabled: document.getElementById("brief-enabled").checked,
      send_email: document.getElementById("brief-send-email").checked,
      email_recipients: document.getElementById("brief-recipients").value.trim(),
    };

    try {
      let saved;
      if (briefId) {
        saved = await api(`/api/briefs/${briefId}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        showToast("Brief updated");
      } else {
        saved = await api("/api/briefs", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast("Brief created");
      }
      closeBriefModal();
      await refreshAll();
      await selectBrief(saved.id);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // --- Settings Modal ---

  function openSettingsModal() {
    const s = state.settings;
    if (!s) return;

    document.getElementById("set-gemini-key").value = "";
    document.getElementById("set-gemini-key-hint").textContent = s.has_gemini_api_key
      ? `Currently configured via ${s.gemini_api_key_source === "ui" ? "Web UI" : "environment variable"}.`
      : "Not configured yet. Get a key from Google AI Studio.";

    document.getElementById("set-gemini-model").value = s.gemini_model || "gemini-2.5-flash";
    document.getElementById("set-smtp-host").value = s.smtp_host || "";
    document.getElementById("set-smtp-port").value = String(s.smtp_port || 587);
    document.getElementById("set-smtp-user").value = s.smtp_username || "";
    document.getElementById("set-smtp-pass").value = "";
    document.getElementById("set-smtp-pass-hint").textContent = s.has_smtp_password
      ? `Saved (${s.smtp_password_source === "ui" ? "Web UI" : "env"}).`
      : "Not set.";
    document.getElementById("set-smtp-from").value = s.smtp_from || "";
    document.getElementById("set-smtp-to").value = s.smtp_to || "";
    document.getElementById("set-smtp-tls").checked = Boolean(s.smtp_use_tls);
    document.getElementById("set-smtp-ssl").checked = Boolean(s.smtp_use_ssl);

    document.getElementById("set-backup-enabled").checked = Boolean(s.backup_enabled);
    document.getElementById("set-backup-dir").value = s.backup_dir || "/data/backups";
    document.getElementById("set-backup-cron").value = s.backup_cron || "0 3 * * *";
    document.getElementById("set-backup-retention").value = String(
      s.backup_retention_count ?? 7
    );
    document.getElementById("set-backup-next-hint").textContent = s.next_backup_at
      ? `Next scheduled backup: ${formatDateTime(s.next_backup_at)}`
      : s.backup_enabled
        ? "5-field cron (uses server timezone)"
        : "Scheduled backups disabled";

    document.getElementById("set-inbox-enabled").checked = Boolean(s.inbox_enabled);
    document.getElementById("set-inbox-dir").value = s.inbox_dir || "/inbox";
    loadBackupSummary();

    document.getElementById("settings-modal").classList.remove("hidden");
  }

  async function loadBackupSummary() {
    const hint = document.getElementById("backup-count-hint");
    hint.textContent = "Checking backups…";
    try {
      const backups = await api("/api/backups");
      if (!backups.length) {
        hint.textContent = "No backups created yet.";
      } else {
        const latest = backups[0];
        const kb = Math.max(1, Math.round(latest.size_bytes / 1024));
        hint.textContent = `${backups.length} backup(s) • Latest: ${latest.filename} (${kb} KB)`;
      }
    } catch (err) {
      hint.textContent = `Could not list backups: ${err.message}`;
    }
  }

  async function runBackupNow() {
    const btn = document.getElementById("btn-run-backup");
    btn.disabled = true;
    try {
      const created = await api("/api/backups/run", { method: "POST" });
      showToast(`Backup created: ${created.filename}`);
      await loadBackupSummary();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  }

  function closeSettingsModal() {
    document.getElementById("settings-modal").classList.add("hidden");
  }

  async function saveSettingsForm(evt) {
    evt.preventDefault();
    const retentionRaw = Number(document.getElementById("set-backup-retention").value);
    const payload = {
      gemini_model: document.getElementById("set-gemini-model").value.trim(),
      smtp_host: document.getElementById("set-smtp-host").value.trim(),
      smtp_port: Number(document.getElementById("set-smtp-port").value) || 587,
      smtp_username: document.getElementById("set-smtp-user").value.trim(),
      smtp_from: document.getElementById("set-smtp-from").value.trim(),
      smtp_to: document.getElementById("set-smtp-to").value.trim(),
      smtp_use_tls: document.getElementById("set-smtp-tls").checked,
      smtp_use_ssl: document.getElementById("set-smtp-ssl").checked,
      backup_enabled: document.getElementById("set-backup-enabled").checked,
      backup_dir: document.getElementById("set-backup-dir").value.trim(),
      backup_cron: document.getElementById("set-backup-cron").value.trim(),
      backup_retention_count: Number.isFinite(retentionRaw) && retentionRaw >= 0 ? Math.floor(retentionRaw) : 7,
      inbox_enabled: document.getElementById("set-inbox-enabled").checked,
      inbox_dir: document.getElementById("set-inbox-dir").value.trim(),
    };

    const key = document.getElementById("set-gemini-key").value.trim();
    if (key) payload.gemini_api_key = key;
    const pass = document.getElementById("set-smtp-pass").value;
    if (pass) payload.smtp_password = pass;

    try {
      state.settings = await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      renderStatus();
      closeSettingsModal();
      showToast("Settings saved");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function sendTestEmail() {
    const btn = document.getElementById("btn-test-email");
    btn.disabled = true;
    try {
      const res = await api("/api/settings/test-email", {
        method: "POST",
        body: JSON.stringify({ recipients: document.getElementById("set-smtp-to").value.trim() }),
      });
      showToast(`Test email sent to ${res.recipients.join(", ")}`);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  }

  // --- Theme & Init ---

  function initTheme() {
    const saved = localStorage.getItem("gemini-brief-theme");
    if (saved === "light" || saved === "dark") {
      document.documentElement.dataset.theme = saved;
    }
    document.getElementById("btn-theme").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("gemini-brief-theme", next);
    });
  }

  async function handleLoginSubmit(evt) {
    evt.preventDefault();
    const submitBtn = document.getElementById("login-submit");
    const errEl = document.getElementById("login-error");
    errEl.classList.add("hidden");
    submitBtn.disabled = true;

    try {
      const status = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: document.getElementById("login-username").value.trim(),
          password: document.getElementById("login-password").value,
        }),
      });
      state.authEnabled = Boolean(status.auth_enabled);
      state.authUsername = status.username || null;
      document.getElementById("login-password").value = "";
      showAppShell();
      await refreshAll();
    } catch (err) {
      errEl.textContent = err.message || "Invalid username or password";
      errEl.classList.remove("hidden");
    } finally {
      submitBtn.disabled = false;
    }
  }

  async function handleLogout() {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore
    }
    state.authUsername = null;
    showLoginScreen();
  }

  async function bootstrap() {
    try {
      const status = await api("/api/auth/status");
      state.authEnabled = Boolean(status.auth_enabled);
      state.authUsername = status.username || null;
      if (state.authEnabled && !status.authenticated) {
        showLoginScreen();
        return;
      }
      showAppShell();
      await refreshAll();
    } catch (err) {
      showAppShell();
      showToast(`Failed to load app: ${err.message}`, "error");
    }
  }

  function bindStaticEvents() {
    document.getElementById("login-form").addEventListener("submit", handleLoginSubmit);
    document.getElementById("btn-logout").addEventListener("click", handleLogout);
    document.getElementById("btn-new-brief").addEventListener("click", () => openBriefModal());
    document.getElementById("btn-settings").addEventListener("click", openSettingsModal);
    document.getElementById("pill-gemini").addEventListener("click", openSettingsModal);
    document.getElementById("pill-smtp").addEventListener("click", openSettingsModal);
    document.getElementById("btn-feed-view").addEventListener("click", () => {
      state.view = "feed";
      state.selectedBriefId = null;
      renderSidebar();
      renderMain();
    });

    // Brief modal
    document.getElementById("brief-modal-close").addEventListener("click", closeBriefModal);
    document.getElementById("brief-modal-cancel").addEventListener("click", closeBriefModal);
    document.getElementById("brief-form").addEventListener("submit", saveBriefForm);

    document.getElementById("brief-preset").addEventListener("change", (evt) => {
      if (evt.target.value !== "custom") {
        document.getElementById("brief-cron").value = evt.target.value;
      }
    });
    document.getElementById("brief-cron").addEventListener("input", (evt) => {
      const val = evt.target.value.trim();
      document.getElementById("brief-preset").value = CRON_PRESETS[val] ? val : "custom";
    });

    // Settings modal
    document.getElementById("settings-modal-close").addEventListener("click", closeSettingsModal);
    document.getElementById("settings-modal-cancel").addEventListener("click", closeSettingsModal);
    document.getElementById("settings-form").addEventListener("submit", saveSettingsForm);
    document.getElementById("btn-test-email").addEventListener("click", sendTestEmail);
    document.getElementById("btn-run-backup").addEventListener("click", runBackupNow);

    // Close modals on Escape
    document.addEventListener("keydown", (evt) => {
      if (evt.key === "Escape") {
        closeBriefModal();
        closeSettingsModal();
      }
    });

    setupTagInputs();
  }

  initTheme();
  bindStaticEvents();
  bootstrap();
})();
