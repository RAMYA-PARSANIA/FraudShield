const $ = (id) => document.getElementById(id);
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });
const count = new Intl.NumberFormat("en-IN");

const ICON_FRAUD = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1 15 14H1L8 1Zm-.8 5v4h1.6V6H7.2Zm0 5v1.6h1.6V11H7.2Z"/></svg>';
const ICON_CLEAR = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M6.4 11.2 3.2 8l-1.1 1.1 4.3 4.3 8-8-1.1-1.1z"/></svg>';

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

let servingVersion = null;
let lastTotal = null;
let lastTotalAt = null;
let throughput = 0;

async function getJSON(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) throw new Error(`${url}: ${res.status}`);
  const pod = res.headers.get("X-Served-By");
  if (pod) $("pod").textContent = pod;
  return res.json();
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

function label(category) {
  return category.replace(/_/g, " ");
}

function statusCell(isFraud) {
  return isFraud
    ? `<span class="status fraud">${ICON_FRAUD}Flagged</span>`
    : `<span class="status clear">${ICON_CLEAR}Clear</span>`;
}

function renderRows(records) {
  const onlyFlagged = $("only-flagged").checked;
  const shown = onlyFlagged ? records.filter((r) => r.is_fraud) : records;
  $("empty").hidden = shown.length > 0;
  $("rows").innerHTML = shown.map((r) => {
    const pct = Math.round(r.fraud_probability * 100);
    const time = new Date(r.scored_at).toLocaleTimeString("en-IN", { hour12: false });
    return `<tr class="${r.is_fraud ? "flagged" : ""}">
      <td class="time">${time}</td>
      <td>${escapeHtml(r.card_id)}</td>
      <td>${escapeHtml(r.merchant)}<span class="sub">${escapeHtml(label(r.merchant_category))}</span></td>
      <td>${escapeHtml(r.city)}</td>
      <td class="num">${inr.format(r.amount)}</td>
      <td class="num"><span class="risk"><span class="bar"><span style="width:${pct}%"></span></span>${pct}%</span></td>
      <td>${statusCell(r.is_fraud)}</td>
      <td class="signals">${escapeHtml(r.risk_signals.join(" · "))}</td>
    </tr>`;
  }).join("");

  const latencies = records.slice(0, 50).map((r) => r.latency_ms);
  $("latency").textContent = latencies.length
    ? (latencies.reduce((a, b) => a + b, 0) / latencies.length).toFixed(1)
    : "–";
}

function renderStats(s) {
  $("total").textContent = count.format(s.total);
  $("flagged").textContent = count.format(s.flagged);
  $("rate").textContent = `${(s.fraud_rate * 100).toFixed(2)}%`;

  const now = Date.now();
  if (lastTotal !== null && s.total >= lastTotal) {
    const perMin = ((s.total - lastTotal) / ((now - lastTotalAt) / 1000)) * 60;
    throughput = throughput ? throughput * 0.6 + perMin * 0.4 : perMin;
  }
  lastTotal = s.total;
  lastTotalAt = now;
  $("throughput").textContent = count.format(Math.round(throughput));
}

function renderModel(info) {
  $("model-version").textContent = info.version;
  $("app-version").textContent = info.app_version;
  $("m-type").textContent = label(info.model_type);
  $("m-precision").textContent = info.test_metrics.precision.toFixed(3);
  $("m-recall").textContent = info.test_metrics.recall.toFixed(3);
  $("m-auc").textContent = info.test_metrics.roc_auc.toFixed(3);
  $("m-threshold").textContent = info.threshold.toFixed(3);
  $("m-trained").textContent = new Date(info.trained_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });

  if (servingVersion && servingVersion !== info.version) {
    $("banner").textContent = `Now serving model ${info.version} (was ${servingVersion}). Updated without downtime.`;
    $("banner").hidden = false;
  }
  servingVersion = info.version;
}

async function refresh() {
  try {
    const limit = $("only-flagged").checked ? 200 : 100;
    const [records, stats] = await Promise.all([getJSON(`/api/recent?limit=${limit}`), getJSON("/api/stats")]);
    renderRows(records);
    renderStats(stats);
  } catch (e) {
    console.warn(e);
  }
}

async function refreshModel() {
  try {
    renderModel(await getJSON("/model-info"));
  } catch (e) {
    console.warn(e);
  }
}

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
  const payload = {
    merchant_category: data.merchant_category,
    amount: Number(data.amount),
    hour: Number(data.hour),
    distance_from_home_km: Number(data.distance_from_home_km),
    minutes_since_last_txn: Number(data.minutes_since_last_txn),
    txn_count_24h: Number(data.txn_count_24h),
    amount_to_avg_ratio: Number(data.amount_to_avg_ratio),
    card_present: form.elements.card_present.checked,
    is_foreign: form.elements.is_foreign.checked,
    merchant: "Manual check",
    city: data.is_foreign ? "Abroad" : "Home city",
  };

  const box = $("result");
  try {
    const r = await getJSON("/api/predict", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const signals = r.risk_signals.length
      ? `<ul>${r.risk_signals.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>`
      : "";
    box.className = `result ${r.is_fraud ? "fraud" : ""}`;
    box.innerHTML = `
      <div>${statusCell(r.is_fraud)}</div>
      <div class="score">${(r.fraud_probability * 100).toFixed(1)}% fraud risk</div>
      ${signals}
      <div class="foot">${escapeHtml(r.model_version)} · ${r.latency_ms} ms · ${escapeHtml(r.served_by)}</div>`;
  } catch (e) {
    box.className = "result";
    box.textContent = "Could not score this transaction. Check the inputs and try again.";
  }
  box.hidden = false;
}

document.querySelectorAll("[data-preset]").forEach((btn) =>
  btn.addEventListener("click", () => fillForm(PRESETS[btn.dataset.preset])),
);
$("check").addEventListener("submit", scoreForm);
$("only-flagged").addEventListener("change", refresh);

fillForm(PRESETS.normal);
refresh();
refreshModel();
setInterval(refresh, 2000);
setInterval(refreshModel, 5000);
