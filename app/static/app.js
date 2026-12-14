const $ = (id) => document.getElementById(id);
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });
const count = new Intl.NumberFormat("en-IN");

const ICON_FRAUD = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1 15 14H1L8 1Zm-.8 5v4h1.6V6H7.2Zm0 5v1.6h1.6V11H7.2Z"/></svg>';
const ICON_CLEAR = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M6.4 11.2 3.2 8l-1.1 1.1 4.3 4.3 8-8-1.1-1.1z"/></svg>';
const ICON_BLOCK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1Zm0 1.6a5.4 5.4 0 0 1 4.3 8.7L4.7 3.7A5.4 5.4 0 0 1 8 2.6ZM3.7 4.7l7.6 7.6A5.4 5.4 0 0 1 3.7 4.7Z"/></svg>';

const PRESETS = {
  normal: {
    amount: 1250, merchant_category: "grocery", hour: 18, distance_from_home_km: 3.2,
    minutes_since_last_txn: 420, txn_count_24h: 2, amount_to_avg_ratio: 0.8,
    card_present: true, is_foreign: false,
  },
  suspicious: {
    amount: 68000, merchant_category: "electronics", hour: 3, distance_from_home_km: 2100,
    minutes_since_last_txn: 6, txn_count_24h: 7, amount_to_avg_ratio: 9.5,
    card_present: false, is_foreign: true,
  },
};

const state = {
  view: "overview",
  caseStatus: "open",
  caseQuery: "",
  selectedCase: null,
  servingVersion: null,
  lastTotal: null,
  lastTotalAt: null,
  throughput: 0,
};

// helpers

async function api(url, options = {}) {
  const res = await fetch(url, options);
  if (res.status === 401) {
    location.href = "/login";
    throw new Error("signed out");
  }
  const pod = res.headers.get("X-Served-By");
  if (pod) $("pod").textContent = pod;
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Request failed (${res.status})`);
  }
  return res.status === 204 ? null : res.json();
}

const post = (url, body) => api(url, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body ?? {}),
});

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

const label = (category) => String(category).replace(/_/g, " ");
const pct = (p) => Math.round(p * 100);
const time = (iso) => new Date(iso).toLocaleTimeString("en-IN", { hour12: false });
const dateTime = (iso) => new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
const cardLink = (id) => `<a href="#cards/${encodeURIComponent(id)}">${esc(id)}</a>`;

function decisionCell(decision) {
  if (decision === "decline") return `<span class="status fraud">${ICON_BLOCK}Declined</span>`;
  if (decision === "review") return `<span class="status fraud">${ICON_FRAUD}Flagged</span>`;
  return `<span class="status clear">${ICON_CLEAR}Approved</span>`;
}

function caseStatusCell(status) {
  if (status === "confirmed") return `<span class="status fraud">${ICON_FRAUD}Fraud</span>`;
  if (status === "legitimate") return `<span class="status clear">${ICON_CLEAR}Legitimate</span>`;
  return '<span class="status open">Open</span>';
}

function riskCell(p, flagged) {
  return `<span class="risk ${flagged ? "high" : ""}"><span class="bar"><span style="width:${pct(p)}%"></span></span>${pct(p)}%</span>`;
}

function toast(message, isError = false) {
  const banner = $("banner");
  banner.textContent = message;
  banner.classList.toggle("error", isError);
  banner.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { banner.hidden = true; }, 4000);
}

// navigation

function route() {
  const [view, arg] = (location.hash.slice(1) || "overview").split("/");
  state.view = document.querySelector(`[data-view="${view}"]`) ? view : "overview";
  document.querySelectorAll("[data-view]").forEach((el) => { el.hidden = el.dataset.view !== state.view; });
  document.querySelectorAll("[data-nav]").forEach((el) => {
    el.classList.toggle("active", el.dataset.nav === state.view);
  });

  if (state.view === "overview") refreshOverview();
  if (state.view === "cases") refreshCases();
  if (state.view === "cards") {
    refreshBlocked();
    if (arg) {
      const card = decodeURIComponent(arg);
      $("card-search").elements.card.value = card;
      loadCard(card);
    }
  }
  if (state.view === "model") refreshModel();
}

// overview

function renderRows(records) {
  const onlyFlagged = $("only-flagged").checked;
  const shown = onlyFlagged ? records.filter((r) => r.is_fraud) : records;
  $("empty").hidden = shown.length > 0;
  $("rows").innerHTML = shown.map((r) => `<tr class="${r.is_fraud ? "flagged" : ""}">
      <td class="time">${time(r.scored_at)}</td>
      <td>${cardLink(r.card_id)}</td>
      <td>${esc(r.merchant)}<span class="sub">${esc(label(r.merchant_category))}</span></td>
      <td>${esc(r.city)}</td>
      <td class="num">${inr.format(r.amount)}</td>
      <td class="num">${riskCell(r.fraud_probability, r.is_fraud)}</td>
      <td>${decisionCell(r.decision)}</td>
      <td class="signals">${esc(r.risk_signals.join(" · "))}</td>
    </tr>`).join("");

  const latencies = records.slice(0, 50).map((r) => r.latency_ms);
  $("latency").textContent = latencies.length
    ? (latencies.reduce((a, b) => a + b, 0) / latencies.length).toFixed(1)
    : "–";
}

function renderStats(s) {
  $("total").textContent = count.format(s.total);
  $("flagged").textContent = count.format(s.flagged);
  $("rate").textContent = `${(s.fraud_rate * 100).toFixed(2)}% of traffic`;
  $("open-cases").textContent = count.format(s.open_cases);
  $("blocked-cards").textContent = count.format(s.blocked_cards);
  $("declined").textContent = count.format(s.declined);
  $("nav-open").textContent = s.open_cases;
  $("nav-open").hidden = s.open_cases === 0;

  const now = Date.now();
  if (state.lastTotal !== null && s.total >= state.lastTotal && now > state.lastTotalAt) {
    const perMin = ((s.total - state.lastTotal) / ((now - state.lastTotalAt) / 1000)) * 60;
    state.throughput = state.throughput ? state.throughput * 0.6 + perMin * 0.4 : perMin;
  }
  state.lastTotal = s.total;
  state.lastTotalAt = now;
  $("throughput").textContent = count.format(Math.round(state.throughput));
}

async function refreshStats() {
  try {
    renderStats(await api("/api/stats"));
  } catch (e) {
    console.warn(e);
  }
}

async function refreshOverview() {
  try {
    const limit = $("only-flagged").checked ? 200 : 100;
    renderRows(await api(`/api/recent?limit=${limit}`));
  } catch (e) {
    console.warn(e);
  }
}

// review queue

async function refreshCases() {
  try {
    const params = new URLSearchParams({ status: state.caseStatus, q: state.caseQuery, limit: 200 });
    const { counts, items } = await api(`/api/cases?${params}`);
    for (const [status, n] of Object.entries(counts)) $(`count-${status}`).textContent = count.format(n);
    $("case-empty").hidden = items.length > 0;
    $("case-rows").innerHTML = items.map((c) => `<tr class="clickable ${c.txn_id === state.selectedCase ? "selected" : ""}" data-case="${esc(c.txn_id)}">
        <td class="time">${time(c.scored_at)}</td>
        <td>${esc(c.card_id)}</td>
        <td>${esc(c.merchant)}<span class="sub">${esc(label(c.merchant_category))} · ${esc(c.city)}</span></td>
        <td class="num">${inr.format(c.amount)}</td>
        <td class="num">${riskCell(c.fraud_probability, true)}</td>
        <td>${caseStatusCell(c.status)}</td>
      </tr>`).join("");
  } catch (e) {
    console.warn(e);
  }
}

function historyTable(history, highlight) {
  if (!history.length) return '<p class="empty small">No recent transactions on this card.</p>';
  return `<div class="table-wrap short"><table>
    <thead><tr><th>Time</th><th>Merchant</th><th class="num">Amount</th><th class="num">Risk</th><th>Decision</th></tr></thead>
    <tbody>${history.map((h) => `<tr class="${h.txn_id === highlight ? "selected" : ""}">
      <td class="time">${time(h.scored_at)}</td>
      <td>${esc(h.merchant)}<span class="sub">${esc(label(h.merchant_category))} · ${esc(h.city)}</span></td>
      <td class="num">${inr.format(h.amount)}</td>
      <td class="num">${pct(h.fraud_probability)}%</td>
      <td>${decisionCell(h.decision)}</td>
    </tr>`).join("")}</tbody>
  </table></div>`;
}

async function openCase(txnId) {
  state.selectedCase = txnId;
  document.querySelectorAll("#case-rows tr").forEach((tr) => tr.classList.toggle("selected", tr.dataset.case === txnId));
  const box = $("case-detail");
  let c;
  try {
    c = await api(`/api/cases/${encodeURIComponent(txnId)}`);
  } catch (e) {
    box.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    return;
  }

  const facts = [
    ["Amount", inr.format(c.amount)],
    ["Merchant", `${esc(c.merchant)} (${esc(label(c.merchant_category))})`],
    ["City", esc(c.city)],
    ["Hour", `${String(c.hour).padStart(2, "0")}:00`],
    ["From home", `${count.format(Math.round(c.distance_from_home_km))} km`],
    ["Card present", c.card_present ? "Yes" : "No"],
    ["Foreign", c.is_foreign ? "Yes" : "No"],
    ["Txns in 24h", c.txn_count_24h],
    ["Since last txn", `${c.minutes_since_last_txn} min`],
    ["vs usual spend", `${Number(c.amount_to_avg_ratio).toFixed(1)}×`],
    ["Model", esc(c.model_version)],
  ];
  const blocked = c.card_blocked
    ? `<p class="notice">${ICON_BLOCK} Card blocked by ${esc(c.card_blocked.by)}, ${dateTime(c.card_blocked.at)}</p>`
    : "";

  const action = c.status === "open"
    ? `<form id="review-form" class="review">
        <label>Note<textarea name="note" rows="2" maxlength="500" placeholder="What did you check?"></textarea></label>
        <label class="check"><input type="checkbox" name="block_card" ${c.card_blocked ? "disabled" : "checked"}> Block card ${esc(c.card_id)} if fraud is confirmed</label>
        <div class="row">
          <button type="submit" class="danger" value="confirmed">Confirm fraud</button>
          <button type="submit" class="good" value="legitimate">Mark legitimate</button>
        </div>
      </form>`
    : `<div class="reviewed">${caseStatusCell(c.status)} by <strong>${esc(c.reviewed_by)}</strong>, ${dateTime(c.reviewed_at)}
        ${c.note ? `<p class="note">${esc(c.note)}</p>` : ""}</div>`;

  box.innerHTML = `
    <div class="panel-head"><h2>Case ${esc(c.txn_id.slice(0, 8))}</h2>${caseStatusCell(c.status)}</div>
    <div class="score">${(c.fraud_probability * 100).toFixed(1)}% fraud risk</div>
    <p class="muted small">Flagged ${dateTime(c.scored_at)} · card ${cardLink(c.card_id)}</p>
    ${c.risk_signals.length ? `<ul class="signal-list">${c.risk_signals.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}
    <dl class="facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>
    ${blocked}
    ${action}
    <h3>Recent activity on ${esc(c.card_id)}</h3>
    ${historyTable(c.card_history, c.txn_id)}`;

  const form = $("review-form");
  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const decision = event.submitter.value;
      try {
        await post(`/api/cases/${encodeURIComponent(txnId)}/review`, {
          decision,
          note: form.elements.note.value,
          block_card: decision === "confirmed" && form.elements.block_card.checked,
        });
        toast(decision === "confirmed" ? `Case confirmed as fraud.` : "Case marked legitimate.");
      } catch (e) {
        toast(e.message, true);
      }
      await Promise.all([refreshCases(), refreshStats()]);
      openCase(txnId);
    });
  }
}

// cards

async function loadCard(cardId) {
  const box = $("card-detail");
  let card;
  try {
    card = await api(`/api/cards/${encodeURIComponent(cardId)}`);
  } catch (e) {
    box.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    return;
  }
  const status = card.blocked
    ? `<div class="card-status blocked">${ICON_BLOCK}<div><strong>Blocked</strong>
         <span class="sub">by ${esc(card.blocked.by)}, ${dateTime(card.blocked.at)} · ${esc(card.blocked.reason)}</span></div>
         <button type="button" id="unblock">Unblock</button></div>`
    : `<form class="card-status active" id="block-form">${ICON_CLEAR}<div><strong>Active</strong>
         <span class="sub">New payments are scored by the model.</span></div>
         <input name="reason" maxlength="200" placeholder="Reason (optional)" aria-label="Reason for blocking">
         <button type="submit" class="danger">Block card</button></form>`;

  box.innerHTML = `<h2>Card ${esc(card.card_id)}</h2>${status}
    <h3>Recent transactions</h3>${historyTable(card.history)}`;

  $("unblock")?.addEventListener("click", () => setBlocked(card.card_id, false));
  $("block-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    setBlocked(card.card_id, true, event.target.elements.reason.value);
  });
}

async function setBlocked(cardId, block, reason = "") {
  try {
    if (block) await post(`/api/cards/${encodeURIComponent(cardId)}/block`, { reason });
    else await post(`/api/cards/${encodeURIComponent(cardId)}/unblock`);
    toast(block ? `Card ${cardId} blocked. Its payments are now declined.` : `Card ${cardId} unblocked.`);
  } catch (e) {
    toast(e.message, true);
  }
  refreshBlocked();
  refreshStats();
  if ($("card-search").elements.card.value === cardId) loadCard(cardId);
}

async function refreshBlocked() {
  try {
    const cards = await api("/api/blocked");
    $("blocked-list").innerHTML = cards.length
      ? `<ul class="blocked">${cards.map((c) => `<li>
          <div>${cardLink(c.card_id)}<span class="sub">${esc(c.reason)} · ${esc(c.by)}, ${dateTime(c.at)}</span></div>
          <button type="button" data-unblock="${esc(c.card_id)}">Unblock</button></li>`).join("")}</ul>`
      : '<p class="empty small">No blocked cards.</p>';
  } catch (e) {
    console.warn(e);
  }
}

// check a transaction

function fillForm(values) {
  const form = $("check");
  for (const [key, value] of Object.entries(values)) {
    const input = form.elements[key];
    if (input.type === "checkbox") input.checked = value;
    else input.value = value;
  }
}

async function scoreForm(event) {
  event.preventDefault();
  const form = event.target;
  const data = Object.fromEntries(new FormData(form));
  const numeric = ["amount", "hour", "distance_from_home_km", "minutes_since_last_txn", "txn_count_24h", "amount_to_avg_ratio"];
  const payload = {
    merchant_category: data.merchant_category,
    card_present: form.elements.card_present.checked,
    is_foreign: form.elements.is_foreign.checked,
    merchant: "Manual check",
  };
  numeric.forEach((key) => { payload[key] = Number(data[key]); });

  const box = $("result");
  try {
    const r = await post("/api/check", payload);
    const signals = r.risk_signals.length
      ? `<ul class="signal-list">${r.risk_signals.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>`
      : "";
    box.className = `result ${r.is_fraud ? "fraud" : ""}`;
    box.innerHTML = `
      <div>${r.is_fraud ? `<span class="status fraud">${ICON_FRAUD}Would be flagged for review</span>` : `<span class="status clear">${ICON_CLEAR}Would be approved</span>`}</div>
      <div class="score">${(r.fraud_probability * 100).toFixed(1)}% fraud risk</div>
      ${signals}
      <div class="foot">${esc(r.model_version)} · ${r.latency_ms} ms · ${esc(r.served_by)}</div>`;
  } catch (e) {
    box.className = "result";
    box.textContent = e.message || "Could not score this transaction. Check the inputs and try again.";
  }
}

// model

function fmt(v, digits = 3) {
  return typeof v === "number" ? v.toFixed(digits) : "–";
}

async function refreshModel() {
  let m;
  try {
    m = await api("/api/model");
  } catch (e) {
    console.warn(e);
    return;
  }
  $("m-version").textContent = m.version;
  $("m-type").textContent = label(m.model_type);
  $("m-precision").textContent = fmt(m.test_metrics.precision);
  $("m-recall").textContent = fmt(m.test_metrics.recall);
  $("m-auc").textContent = fmt(m.test_metrics.roc_auc);
  $("m-threshold").textContent = fmt(m.threshold);
  $("m-rows").textContent = m.data ? count.format(m.data.rows) : "–";
  $("m-trained").textContent = dateTime(m.trained_at);

  const metric = m.selection_metric || "average_precision";
  $("selection-note").textContent =
    `Each build trains every candidate and serves the one with the best validation ${label(metric)}. Scores below are on the validation split.`;
  $("candidates").innerHTML = (m.candidates || []).map((c) => {
    const v = c.val_metrics;
    const chosen = c.name === m.model_type;
    return `<tr class="${chosen ? "chosen" : ""}">
      <td>${esc(label(c.name))}${chosen ? ' <span class="pill">serving</span>' : ""}</td>
      <td class="num">${fmt(v.precision)}</td><td class="num">${fmt(v.recall)}</td><td class="num">${fmt(v.f1)}</td>
      <td class="num">${fmt(v.average_precision)}</td><td class="num">${fmt(v.roc_auc)}</td>
      <td class="num">${fmt(c.train_seconds, 1)} s</td></tr>`;
  }).join("");

  const f = m.feedback;
  $("f-reviewed").textContent = count.format(f.reviewed);
  $("f-confirmed").textContent = count.format(f.confirmed);
  $("f-legitimate").textContent = count.format(f.legitimate);
  $("f-precision").textContent = f.precision === null ? "–" : `${(f.precision * 100).toFixed(1)}%`;
}

async function refreshVersion() {
  try {
    const info = await api("/model-info");
    $("model-version").textContent = info.version;
    $("app-version").textContent = info.app_version;
    if (state.servingVersion && state.servingVersion !== info.version) {
      toast(`Now serving model ${info.version} (was ${state.servingVersion}). Updated without downtime.`);
    }
    state.servingVersion = info.version;
  } catch (e) {
    console.warn(e);
  }
}

// account

async function loadMe() {
  const me = await api("/api/me");
  $("username").textContent = me.username;
  $("account-info").textContent = me.created_at
    ? `Signed in as ${me.username}. Account created ${dateTime(me.created_at)}.`
    : `Signed in as ${me.username}.`;
}

$("user-button").addEventListener("click", () => {
  $("password-form").reset();
  $("password-message").hidden = true;
  $("account").showModal();
});
$("account-close").addEventListener("click", () => $("account").close());
$("password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const message = $("password-message");
  try {
    await post("/api/account/password", Object.fromEntries(new FormData(form)));
    $("account").close();
    toast("Password changed.");
  } catch (e) {
    message.textContent = e.message;
    message.hidden = false;
  }
});
$("logout").addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST" });
  location.href = "/login";
});

// wiring

document.querySelectorAll("[data-preset]").forEach((btn) =>
  btn.addEventListener("click", () => fillForm(PRESETS[btn.dataset.preset])),
);
$("check").addEventListener("submit", scoreForm);
$("only-flagged").addEventListener("change", refreshOverview);

document.querySelectorAll("[data-status]").forEach((btn) => btn.addEventListener("click", () => {
  state.caseStatus = btn.dataset.status;
  document.querySelectorAll("[data-status]").forEach((b) => b.classList.toggle("active", b === btn));
  refreshCases();
}));
let searchTimer;
$("case-search").addEventListener("input", (event) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.caseQuery = event.target.value; refreshCases(); }, 250);
});
$("case-rows").addEventListener("click", (event) => {
  if (event.target.closest("a")) return;
  const row = event.target.closest("tr[data-case]");
  if (row) openCase(row.dataset.case);
});

$("card-search").addEventListener("submit", (event) => {
  event.preventDefault();
  const card = event.target.elements.card.value.trim().toUpperCase();
  const target = `#cards/${encodeURIComponent(card)}`;
  if (location.hash === target) loadCard(card);
  else location.hash = target;
});
$("blocked-list").addEventListener("click", (event) => {
  const btn = event.target.closest("[data-unblock]");
  if (btn) setBlocked(btn.dataset.unblock, false);
});

window.addEventListener("hashchange", route);

fillForm(PRESETS.normal);
loadMe().then(() => {
  route();
  refreshStats();
  refreshVersion();
});
setInterval(refreshStats, 2000);
setInterval(refreshVersion, 5000);
setInterval(() => { if (state.view === "overview") refreshOverview(); }, 2000);
setInterval(() => { if (state.view === "cases") refreshCases(); }, 5000);
