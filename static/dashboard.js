const STATUS_STYLE = {
  EMPTY: { label: "Empty", color: "#8B93A1", glow: "rgba(139,147,161,0.25)" },
  UNDER_LOADED: { label: "Under-loaded", color: "#F4B400", glow: "rgba(244,180,0,0.28)" },
  OPTIMAL: { label: "Optimal", color: "#34D399", glow: "rgba(52,211,153,0.28)" },
  OVERLOADED: { label: "Overloaded", color: "#EF4444", glow: "rgba(239,68,68,0.32)" },
};

const RISK_STYLE = {
  LOW: { color: "#34D399", glow: "rgba(52,211,153,0.28)" },
  MEDIUM: { color: "#F4B400", glow: "rgba(244,180,0,0.28)" },
  HIGH: { color: "#FB923C", glow: "rgba(251,146,60,0.28)" },
  CRITICAL: { color: "#EF4444", glow: "rgba(239,68,68,0.32)" },
};

const ALERT_COLOR = { critical: "#EF4444", warn: "#F4B400", info: "#8B93A1", success: "#34D399" };

// NOTE: localStorage is fine here because this app is served by a real
// Flask process to a real browser (python3 app.py). If this JS is ever
// embedded in a sandboxed artifact preview instead, swap to in-memory state
// — artifact sandboxes block localStorage.
let token = localStorage.getItem("prj292_token") || null;
let role = localStorage.getItem("prj292_role") || null;
let username = localStorage.getItem("prj292_username") || null;

let eventSource = null;
let fleetHistory = [];
let canAck = false;
let canReport = false;
let isAdmin = false;
let activeTab = "live";
let lastDumperIds = [];

const loginScreen = document.getElementById("login-screen");
const dashboard = document.getElementById("dashboard");
const loginForm = document.getElementById("login-form");
const loginError = document.getElementById("login-error");
const connIndicator = document.getElementById("conn-indicator");
const roleIndicator = document.getElementById("role-indicator");
const reportBtn = document.getElementById("report-btn");
const csvBtn = document.getElementById("csv-btn");
const adminTabBtn = document.getElementById("admin-tab-btn");

function timeAgo(ts) {
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (s < 2) return "just now";
  return `${s}s ago`;
}

async function apiFetch(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) {
    logout();
    throw new Error("Session expired");
  }
  return res;
}

async function apiJson(path, options = {}) {
  const res = await apiFetch(path, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

async function login(uname, password) {
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: uname, password }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Login failed");
  token = data.token;
  role = data.role;
  username = data.username;
  localStorage.setItem("prj292_token", token);
  localStorage.setItem("prj292_role", role);
  localStorage.setItem("prj292_username", username);
}

function logout() {
  token = null;
  role = null;
  username = null;
  localStorage.removeItem("prj292_token");
  localStorage.removeItem("prj292_role");
  localStorage.removeItem("prj292_username");
  if (eventSource) eventSource.close();
  dashboard.classList.add("hidden");
  loginScreen.classList.remove("hidden");
}

loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  loginError.textContent = "";
  const uname = document.getElementById("username").value;
  const password = document.getElementById("password").value;
  try {
    await login(uname, password);
    enterDashboard();
  } catch (err) {
    loginError.textContent = err.message;
  }
});

document.getElementById("logout-btn").addEventListener("click", logout);

function enterDashboard() {
  loginScreen.classList.add("hidden");
  dashboard.classList.remove("hidden");

  canAck = role === "supervisor" || role === "admin";
  canReport = role === "supervisor" || role === "admin";
  isAdmin = role === "admin";
  roleIndicator.textContent = `👤 ${username} · ${roleLabel(role)}`;
  reportBtn.classList.toggle("hidden", !canReport);
  csvBtn.classList.toggle("hidden", !canReport);
  adminTabBtn.classList.toggle("hidden", !isAdmin);

  connectStream();
  refreshDispatch();
  dispatchTimer = setInterval(refreshDispatch, 4000);

  setupTabs();
  pollTimer = setInterval(pollActiveTab, 5000);
  pollActiveTab();
}

function roleLabel(r) {
  return { shovel_operator: "Shovel Operator", supervisor: "Supervisor", admin: "Administrator" }[r] || r;
}

let dispatchTimer = null;
let pollTimer = null;

function connectStream() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource(`/api/stream?token=${encodeURIComponent(token)}`);

  eventSource.onopen = () => {
    connIndicator.textContent = "● Live stream connected";
    connIndicator.className = "pill pill-good";
  };

  eventSource.onmessage = (e) => {
    const payload = JSON.parse(e.data);
    lastDumperIds = payload.dumpers.map((d) => d.dumper_id);
    renderSummary(payload.dumpers);
    renderDumpers(payload.dumpers);
    renderAlerts(payload.alerts);
    updateFleetHistory(payload.dumpers);
    drawTrend();
  };

  eventSource.onerror = () => {
    connIndicator.textContent = "● Reconnecting…";
    connIndicator.className = "pill pill-bad";
  };
}

async function refreshDispatch() {
  try {
    const rec = await apiJson("/api/dispatch/recommend");
    renderDispatch(rec);
  } catch (err) {
    /* stream indicator already reflects connectivity issues */
  }
}

function renderDispatch(rec) {
  const el = document.getElementById("dispatch-panel");
  const chips = (ids, empty) =>
    ids && ids.length ? ids.map((id) => `<span class="chip">${id}</span>`).join("") : `<span class="chip-empty">${empty}</span>`;

  el.innerHTML = `
    <div class="dispatch-row">
      <div class="dispatch-label">🚀 Next to dispatch</div>
      <div class="dispatch-value">${rec.next_to_dispatch ? `<span class="chip chip-primary">${rec.next_to_dispatch}</span>` : `<span class="chip-empty">none ready</span>`}</div>
    </div>
    <div class="dispatch-row">
      <div class="dispatch-label">⏳ Approaching optimal</div>
      <div class="dispatch-value">${chips(rec.approaching_optimal, "none")}</div>
    </div>
    <div class="dispatch-row">
      <div class="dispatch-label">🛑 Hold for correction</div>
      <div class="dispatch-value">${chips(rec.hold_for_correction, "none")}</div>
    </div>
  `;
}

function renderSummary(dumpers) {
  const connected = dumpers.filter((d) => d.connected);
  const avgFill = connected.length
    ? connected.reduce((s, d) => s + d.fill_percent, 0) / connected.length
    : 0;
  const overloaded = dumpers.filter((d) => d.connected && d.status === "OVERLOADED").length;
  const optimal = dumpers.filter((d) => d.connected && d.status === "OPTIMAL").length;

  const cards = [
    { label: "Fleet online", value: `${connected.length} / ${dumpers.length}` },
    { label: "Avg. fill", value: `${Math.round(avgFill)}%` },
    { label: "Optimal loads", value: optimal },
    { label: "Overloaded", value: overloaded, danger: overloaded > 0 },
  ];

  document.getElementById("summary-strip").innerHTML = cards
    .map(
      (c) => `
      <div class="summary-card ${c.danger ? "danger" : ""}">
        <div class="summary-label">${c.label}</div>
        <div class="summary-value ${c.danger ? "danger" : ""}">${c.value}</div>
      </div>`
    )
    .join("");
}

function renderDumpers(dumpers) {
  document.getElementById("dumper-grid").innerHTML = dumpers
    .map((d) => {
      const connected = !!d.connected;
      const style = STATUS_STYLE[d.status] || STATUS_STYLE.EMPTY;
      const fillPct = Math.max(0, Math.min(100, d.fill_percent));
      const overCap = d.fill_percent > 100;

      return `
      <div class="dumper-card ${d.status === "OVERLOADED" ? "overloaded" : ""} ${!connected ? "offline" : ""}">
        <div class="dumper-card-head">
          <div>
            <div class="dumper-id">${d.dumper_id}</div>
            <div class="dumper-phase">${connected ? statusPhaseLabel(d) : "offline"}</div>
          </div>
          ${
            connected
              ? `<span class="status-badge" style="color:${style.color}; background:${style.glow}">${style.label}</span>`
              : `<span style="color:#EF4444; font-size:16px;">⚠</span>`
          }
        </div>
        <div class="dumper-body">
          <div class="gauge">
            <div class="gauge-fill" style="height:${fillPct}%; background:${connected ? style.color : "#3A3F49"}"></div>
            ${overCap ? '<div class="gauge-overcap"></div>' : ""}
          </div>
          <div class="dumper-stats">
            <div class="dumper-pct">${Math.round(fillPct)}<span>%</span></div>
            <div class="dumper-weight">${Math.round(d.weight_kg).toLocaleString()} kg</div>
            <div class="dumper-time">🕐 ${timeAgo(d.ts)} · conf ${(d.confidence * 100).toFixed(0)}%</div>
          </div>
        </div>
      </div>`;
    })
    .join("");
}

function statusPhaseLabel(d) {
  if (d.status === "EMPTY") return "loading";
  if (d.status === "OVERLOADED") return "overloaded";
  return "active";
}

function renderAlerts(alerts) {
  const list = document.getElementById("alerts-list");
  if (!alerts.length) {
    list.innerHTML = `<div class="alerts-empty">No alerts yet — monitoring fleet telemetry.</div>`;
    return;
  }
  list.innerHTML = alerts
    .map((a) => {
      const ackBtn =
        canAck && !a.acknowledged
          ? `<button class="ack-btn" data-id="${a.id}">Acknowledge</button>`
          : a.acknowledged
          ? `<span class="ack-tag">✓ acked by ${a.acknowledged_by}</span>`
          : "";
      return `
      <div class="alert-row">
        <div class="alert-dot" style="background:${ALERT_COLOR[a.level] || "#8B93A1"}"></div>
        <div class="alert-body">
          <div class="alert-msg">${a.message}</div>
          <div class="alert-time">${timeAgo(a.ts)}</div>
          ${ackBtn}
        </div>
      </div>`;
    })
    .join("");

  list.querySelectorAll(".ack-btn").forEach((btn) => {
    btn.addEventListener("click", () => acknowledgeAlert(btn.dataset.id));
  });
}

async function acknowledgeAlert(alertId) {
  try {
    await apiFetch(`/api/alerts/${alertId}/ack`, { method: "PATCH" });
  } catch (err) {
    /* ignore — next SSE tick will resync state */
  }
}

function updateFleetHistory(dumpers) {
  const connected = dumpers.filter((d) => d.connected);
  const avg = connected.length
    ? connected.reduce((s, d) => s + d.fill_percent, 0) / connected.length
    : 0;
  fleetHistory.push(avg);
  if (fleetHistory.length > 40) fleetHistory.shift();
}

function drawTrend() {
  const canvas = document.getElementById("trend-canvas");
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  if (fleetHistory.length < 2) return;

  const max = 100;
  const stepX = w / (fleetHistory.length - 1);

  ctx.beginPath();
  ctx.moveTo(0, h);
  fleetHistory.forEach((v, i) => {
    const x = i * stepX;
    const y = h - (v / max) * h;
    ctx.lineTo(x, y);
  });
  ctx.lineTo(w, h);
  ctx.closePath();
  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, "rgba(244,180,0,0.35)");
  grad.addColorStop(1, "rgba(244,180,0,0)");
  ctx.fillStyle = grad;
  ctx.fill();

  ctx.beginPath();
  fleetHistory.forEach((v, i) => {
    const x = i * stepX;
    const y = h - (v / max) * h;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = "#F4B400";
  ctx.lineWidth = 2;
  ctx.stroke();
}

reportBtn.addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/reports/shift.pdf?hours=8");
    if (!res.ok) throw new Error("Report generation failed");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "prj292_shift_report.pdf";
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    alert("Could not generate report: " + err.message);
  }
});

csvBtn.addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/reports/shift.csv?hours=8");
    if (!res.ok) throw new Error("CSV export failed");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "prj292_shift_report.csv";
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    alert("Could not export CSV: " + err.message);
  }
});

// ===========================================================================
// Tabs
// ===========================================================================

function setupTabs() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.classList.contains("hidden")) return;
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.tab;
      activeTab = tab;
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
      document.getElementById(`tab-${tab}`).classList.remove("hidden");
      pollActiveTab();
    });
  });
}

function pollActiveTab() {
  if (activeTab === "maintenance") loadMaintenance();
  else if (activeTab === "analytics") loadAnalytics();
  else if (activeTab === "map") loadMap();
  else if (activeTab === "notifications") loadNotifications();
  else if (activeTab === "admin") loadAdmin();
}

// ===========================================================================
// Maintenance tab
// ===========================================================================

async function loadMaintenance() {
  try {
    const rows = await apiJson("/api/maintenance");
    renderHealthGrid(rows);
  } catch (err) {
    /* ignore transient errors, next poll will retry */
  }
}

function renderHealthGrid(rows) {
  const grid = document.getElementById("health-grid");
  if (!rows.length) {
    grid.innerHTML = `<div class="alerts-empty">No telemetry yet — waiting on the sensor simulator.</div>`;
    return;
  }
  grid.innerHTML = rows
    .map((r) => {
      const style = RISK_STYLE[r.risk_level] || RISK_STYLE.LOW;
      const pct = Math.round(r.risk_score * 100);
      return `
      <div class="health-card risk-${r.risk_level.toLowerCase()}">
        <div class="health-card-head">
          <div class="health-id">${r.dumper_id}</div>
          <span class="risk-badge" style="color:${style.color}; background:${style.glow}">${r.risk_level}</span>
        </div>
        <div class="risk-bar-track"><div class="risk-bar-fill" style="width:${pct}%; background:${style.color}"></div></div>
        <div class="health-metrics">
          <div>Risk score <b>${pct}%</b></div>
          <div>Engine hrs <b>${Math.round(r.engine_hours).toLocaleString()}</b></div>
          <div>Vibration <b>${r.vibration_mm_s.toFixed(2)} mm/s</b></div>
          <div>Oil temp <b>${r.oil_temp_c.toFixed(1)}°C</b></div>
          <div>Brake wear <b>${r.brake_wear_percent.toFixed(1)}%</b></div>
          <div>Updated <b>${timeAgo(r.ts)}</b></div>
        </div>
        <div class="health-action">💡 ${r.recommended_action}</div>
      </div>`;
    })
    .join("");
}

// ===========================================================================
// Analytics tab
// ===========================================================================

document.getElementById("analytics-window").addEventListener("change", () => loadAnalytics());

async function loadAnalytics() {
  const hours = document.getElementById("analytics-window").value;
  try {
    const data = await apiJson(`/api/analytics/fleet?hours=${hours}`);
    renderAnalytics(data);
  } catch (err) {
    /* ignore transient errors */
  }
}

function renderAnalytics(data) {
  const cards = [
    { label: "Fleet avg. efficiency", value: `${data.fleet_avg_efficiency}` },
    { label: "Fleet avg. utilization", value: `${data.fleet_avg_utilization}%` },
    { label: "Total haul cycles", value: data.fleet_total_cycles },
    { label: "Window", value: `${data.window_hours}h` },
  ];
  document.getElementById("analytics-summary-strip").innerHTML = cards
    .map(
      (c) => `
    <div class="summary-card">
      <div class="summary-label">${c.label}</div>
      <div class="summary-value">${c.value}</div>
    </div>`
    )
    .join("");

  const tbody = document.querySelector("#analytics-table tbody");
  if (!data.dumpers.length) {
    tbody.innerHTML = `<tr><td colspan="6">No readings recorded in this window yet.</td></tr>`;
  } else {
    tbody.innerHTML = data.dumpers
      .map(
        (d) => `
      <tr>
        <td>${d.dumper_id}</td>
        <td>${d.cycles}</td>
        <td>${d.utilization_percent}%</td>
        <td>${d.avg_fill_percent}%</td>
        <td>${d.overload_rate_percent}%</td>
        <td>${d.efficiency_score}</td>
      </tr>`
      )
      .join("");
  }

  drawEfficiencyChart(data.dumpers);
}

function drawEfficiencyChart(dumpers) {
  const canvas = document.getElementById("efficiency-canvas");
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  if (!dumpers.length) return;

  const barGap = 18;
  const barWidth = (w - barGap * (dumpers.length + 1)) / dumpers.length;
  const maxVal = 100;

  dumpers.forEach((d, i) => {
    const barHeight = (d.efficiency_score / maxVal) * (h - 30);
    const x = barGap + i * (barWidth + barGap);
    const y = h - barHeight - 20;

    ctx.fillStyle = d.efficiency_score >= 60 ? "#34D399" : d.efficiency_score >= 30 ? "#F4B400" : "#EF4444";
    ctx.fillRect(x, y, barWidth, barHeight);

    ctx.fillStyle = "#E7EAEE";
    ctx.font = "11px 'IBM Plex Mono', monospace";
    ctx.textAlign = "center";
    ctx.fillText(d.efficiency_score, x + barWidth / 2, y - 6);
    ctx.fillStyle = "#8B93A1";
    ctx.fillText(d.dumper_id.replace("DMP-", ""), x + barWidth / 2, h - 6);
  });
}

// ===========================================================================
// Fleet map tab
// ===========================================================================

async function loadMap() {
  try {
    const data = await apiJson("/api/positions");
    renderFleetMap(data);
  } catch (err) {
    /* ignore transient errors */
  }
}

function renderFleetMap(data) {
  const svg = document.getElementById("fleet-map-svg");
  const { lat_min, lat_max, lon_min, lon_max } = data.site_bounds;
  const W = 800, H = 460, PAD = 40;

  const project = (lat, lon) => {
    const x = PAD + ((lon - lon_min) / (lon_max - lon_min)) * (W - PAD * 2);
    // lat increases northward; flip so higher lat draws higher on screen
    const y = H - PAD - ((lat - lat_min) / (lat_max - lat_min)) * (H - PAD * 2);
    return [x, y];
  };

  let statusByDumper = {};
  document.querySelectorAll("#dumper-grid .dumper-card").forEach((card) => {
    const idEl = card.querySelector(".dumper-id");
    if (idEl) statusByDumper[idEl.textContent] = card.classList.contains("overloaded") ? "OVERLOADED" : null;
  });

  const markers = data.positions
    .map((p) => {
      const [x, y] = project(p.lat, p.lon);
      const color = statusByDumper[p.dumper_id] === "OVERLOADED" ? STATUS_STYLE.OVERLOADED.color : "#F4B400";
      return `
      <g transform="translate(${x},${y})">
        <circle r="9" fill="${color}" opacity="0.25"><animate attributeName="r" values="9;15;9" dur="2.4s" repeatCount="indefinite" /></circle>
        <circle r="6" fill="${color}" stroke="#0F1216" stroke-width="1.5" />
        <text class="map-dumper-label" x="10" y="4">${p.dumper_id}</text>
      </g>`;
    })
    .join("");

  const gridLines = [];
  for (let i = 1; i < 6; i++) {
    const gx = PAD + (i * (W - PAD * 2)) / 6;
    gridLines.push(`<line x1="${gx}" y1="${PAD}" x2="${gx}" y2="${H - PAD}" stroke="#1F232A" stroke-width="1" />`);
  }
  for (let i = 1; i < 4; i++) {
    const gy = PAD + (i * (H - PAD * 2)) / 4;
    gridLines.push(`<line x1="${PAD}" y1="${gy}" x2="${W - PAD}" y2="${gy}" stroke="#1F232A" stroke-width="1" />`);
  }

  svg.innerHTML = `
    <rect x="${PAD}" y="${PAD}" width="${W - PAD * 2}" height="${H - PAD * 2}" fill="none" stroke="#2C313A" stroke-width="1.5" rx="6" />
    ${gridLines.join("")}
    <text x="${PAD + 6}" y="${PAD - 12}" class="map-dumper-label" fill="#5C6370">⛏ Loading zone (west)</text>
    <text x="${W - PAD - 6}" y="${PAD - 12}" class="map-dumper-label" fill="#5C6370" text-anchor="end">🏗 Dump zone (east)</text>
    ${markers}
  `;
}

// ===========================================================================
// Notifications tab
// ===========================================================================

async function loadNotifications() {
  try {
    const rows = await apiJson("/api/notifications");
    renderNotifications(rows);
  } catch (err) {
    document.getElementById("notifications-list").innerHTML =
      `<div class="notifications-empty">Requires supervisor access or higher.</div>`;
  }
}

function renderNotifications(rows) {
  const el = document.getElementById("notifications-list");
  if (!rows.length) {
    el.innerHTML = `<div class="notifications-empty">No notifications dispatched yet.</div>`;
    return;
  }
  el.innerHTML = rows
    .map(
      (n) => `
    <div class="notification-row">
      <span class="notification-channel">${n.channel}</span>
      <div class="notification-body">
        <div class="notification-msg">${n.message}</div>
        <div class="notification-time">${timeAgo(n.ts)} · dumper ${n.dumper_id || "—"}</div>
      </div>
    </div>`
    )
    .join("");
}

// ===========================================================================
// Admin tab
// ===========================================================================

async function loadAdmin() {
  try {
    const [users, assignments] = await Promise.all([
      apiJson("/api/users"),
      apiJson("/api/assignments"),
    ]);
    renderUsers(users);
    renderAssignments(assignments);
    populateDumperSelect();
  } catch (err) {
    /* likely not admin, tab is hidden anyway */
  }
}

function renderUsers(users) {
  const el = document.getElementById("users-list");
  el.innerHTML = users
    .map(
      (u) => `
    <div class="user-row">
      <div>
        <span class="user-row-name">${u.username}</span>
        <span class="user-row-role"> · ${roleLabel(u.role)}</span>
      </div>
      <div class="user-row-actions">
        ${u.username !== username ? `<button data-action="delete" data-username="${u.username}">Delete</button>` : ""}
      </div>
    </div>`
    )
    .join("");

  el.querySelectorAll('[data-action="delete"]').forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm(`Delete user '${btn.dataset.username}'?`)) return;
      try {
        await apiJson(`/api/users/${btn.dataset.username}`, { method: "DELETE" });
        loadAdmin();
      } catch (err) {
        alert(err.message);
      }
    });
  });
}

function renderAssignments(assignments) {
  const el = document.getElementById("assignments-list");
  if (!assignments.length) {
    el.innerHTML = `<div class="notifications-empty">No active shift assignments.</div>`;
    return;
  }
  el.innerHTML = assignments
    .map(
      (a) => `
    <div class="user-row">
      <div>
        <span class="user-row-name">${a.dumper_id}</span>
        <span class="user-row-role"> → ${a.operator_username} · ${a.shift_label}</span>
      </div>
    </div>`
    )
    .join("");
}

function populateDumperSelect() {
  const select = document.getElementById("assign-dumper");
  if (!select.options.length && lastDumperIds.length) {
    select.innerHTML = lastDumperIds.map((id) => `<option value="${id}">${id}</option>`).join("");
  }
}

document.getElementById("create-user-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = document.getElementById("admin-user-error");
  errEl.textContent = "";
  const usernameVal = document.getElementById("new-username").value.trim();
  const passwordVal = document.getElementById("new-password").value;
  const roleVal = document.getElementById("new-role").value;
  try {
    await apiJson("/api/users", {
      method: "POST",
      body: JSON.stringify({ username: usernameVal, password: passwordVal, role: roleVal }),
    });
    e.target.reset();
    loadAdmin();
  } catch (err) {
    errEl.textContent = err.message;
  }
});

document.getElementById("create-assignment-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = document.getElementById("admin-assign-error");
  errEl.textContent = "";
  const dumperId = document.getElementById("assign-dumper").value;
  const operatorUsername = document.getElementById("assign-operator").value.trim();
  const shiftLabel = document.getElementById("assign-shift").value.trim() || "Day Shift";
  try {
    await apiJson("/api/assignments", {
      method: "POST",
      body: JSON.stringify({ dumper_id: dumperId, operator_username: operatorUsername, shift_label: shiftLabel }),
    });
    document.getElementById("assign-operator").value = "";
    loadAdmin();
  } catch (err) {
    errEl.textContent = err.message;
  }
});

if (token) {
  enterDashboard();
}
