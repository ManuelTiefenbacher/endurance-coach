"use strict";

const PW_KEY = "endurance-coach-pw";
const SPORT_COLORS = { run: "#ff7a45", bike: "#3fb6ff", swim: "#36d6c3", strength: "#b78bff", other: "#8b98a5" };
const charts = {};

// ------------------------------------------------------------------ helpers
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const b64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const fmtMin = (m) => (m == null ? "–" : m >= 60 ? `${Math.floor(m / 60)}h${String(Math.round(m % 60)).padStart(2, "0")}` : `${Math.round(m)}′`);
const fmtPace = (p) => { if (p == null) return "–"; const m = Math.floor(p); return `${m}:${String(Math.round((p - m) * 60)).padStart(2, "0")}`; };
const fmtSec = (s) => { if (s == null) return "–"; const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = Math.round(s % 60); return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`; };
const shortDate = (iso) => new Date(iso + "T00:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
const statusColor = { green: "var(--green)", amber: "var(--amber)", red: "var(--red)" };

async function decrypt(envelope, password) {
  const enc = new TextEncoder();
  const material = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey(
    { name: "PBKDF2", salt: b64(envelope.salt), iterations: envelope.iter, hash: "SHA-256" },
    material, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(envelope.iv) }, key, b64(envelope.ct));
  return JSON.parse(new TextDecoder().decode(plain));
}

// ------------------------------------------------------------------ unlock
async function unlock(password, remember) {
  const res = await fetch(`store.enc?t=${Date.now()}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Could not load data (${res.status}). Has the workflow run yet?`);
  const envelope = await res.json();
  let data;
  try { data = await decrypt(envelope, password); }
  catch { throw new Error("Wrong password."); }
  if (remember) localStorage.setItem(PW_KEY, password);
  $("#lock").hidden = true;
  $("#app").hidden = false;
  render(data);
}

$("#unlock-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = $("#lock-error");
  err.hidden = true;
  try { await unlock($("#password").value, $("#remember").checked); }
  catch (ex) { err.textContent = ex.message; err.hidden = false; }
});

$("#lock-btn").addEventListener("click", () => { localStorage.removeItem(PW_KEY); location.reload(); });

window.addEventListener("DOMContentLoaded", () => {
  const saved = localStorage.getItem(PW_KEY);
  if (saved) unlock(saved, true).catch(() => localStorage.removeItem(PW_KEY));
  // Link to the GitHub workflow (works for https://<user>.github.io/<repo>/)
  const m = location.hostname.match(/^([^.]+)\.github\.io$/);
  const repo = location.pathname.split("/").filter(Boolean)[0];
  const link = $("#log-feeling");
  if (m && repo) link.href = `https://github.com/${m[1]}/${repo}/actions/workflows/daily.yml`;
  else link.hidden = true;
});

// ------------------------------------------------------------------ render
function render(data) {
  const s = data.summary || {};
  const coach = data.coach || {};
  $("#updated").textContent = `Updated ${new Date(data.updated_at).toLocaleString()} · coach: ${coach.source || "–"}`;
  renderEvents(s.events || []);
  renderCoach(coach);
  renderPlan(coach.plan || []);
  renderKpis(s, data);
  renderTips(coach.health_tips || []);
  renderOutlook(coach.race_outlook || []);
  renderActivities(Object.values(data.activities || {}));
  renderHistory(data.coach_history || {});
  if (window.Chart) renderCharts(s, data.daily || {});
  else window.addEventListener("load", () => renderCharts(s, data.daily || {}));
}

function renderEvents(events) {
  $("#events").innerHTML = events.filter((e) => e.days_out >= -14).map((e) => `
    <article class="card event">
      <h2>${esc(e.priority)} race</h2>
      <h3>${esc(e.name)}</h3>
      <div class="countdown">${e.days_out >= 0 ? `${e.days_out} days` : "Done 🎉"}</div>
      <div class="muted">${shortDate(e.date)} · ${e.weeks_out} weeks</div>
      <div style="margin-top:.5rem">
        <span class="pill">Phase: ${esc(e.phase)}</span>
        ${e.goal_time ? `<span class="pill">Goal ${esc(e.goal_time)}</span>` : ""}
        ${e.goal_pace_per_km ? `<span class="pill">${esc(e.goal_pace_per_km)}/km</span>` : ""}
      </div>
    </article>`).join("");
}

function workoutHtml(w, big = false) {
  if (!w) return "<p class='muted'>No workout.</p>";
  return `
    <div class="workout">
      <span class="sport ${esc(w.sport)}">${esc(w.sport)}</span> · <span class="muted">${esc(w.intensity)} · ${fmtMin(w.duration_min)}</span>
      <div class="title">${esc(w.title)}</div>
      ${big ? `<pre>${esc(w.structure)}</pre><p class="muted">${esc(w.purpose)}</p>` : ""}
    </div>`;
}

function renderCoach(c) {
  const r = c.readiness || {};
  $("#coach-card").innerHTML = `
    <h2>Coach</h2>
    <div class="headline">${esc(c.headline)}</div>
    <div class="readiness">
      <div class="gauge" style="--pct:${r.score ?? 0};--col:${statusColor[r.status] || "var(--amber)"}"><span>${r.score ?? "–"}</span></div>
      <div>${esc(r.summary)}</div>
    </div>
    ${c.weekly_focus ? `<p><b>This week:</b> ${esc(c.weekly_focus)}</p>` : ""}
    ${(c.warnings || []).map((w) => `<div class="warn">⚠️ ${esc(w)}</div>`).join("")}`;
  $("#today-card").innerHTML = `<h2>Today</h2>${workoutHtml(c.today, true)}`;
}

function renderPlan(plan) {
  $("#plan").innerHTML = plan.length ? plan.map((w) => `
    <div class="day">
      <div class="muted">${shortDate(w.date)}</div>
      ${workoutHtml(w)}
      <details><summary>Details</summary><pre>${esc(w.structure)}</pre><p class="muted">${esc(w.purpose)}</p></details>
    </div>`).join("") : "<p class='muted'>No plan available (AI coach disabled or failed).</p>";
}

function kpi(label, value, sub = "", cls = "") {
  return `<div class="card kpi"><h2>${label}</h2><div class="value ${cls}">${value ?? "–"}</div><div class="sub">${sub}</div></div>`;
}

function renderKpis(s, data) {
  const f = (s.fitness || {}).current || {};
  const m = ((s.recovery || {}).metrics) || {};
  const trend = (k, higherIsBetter = true) => {
    const x = m[k] || {};
    if (x.d7 == null || x.d28 == null) return ["", ""];
    const diff = x.d7 - x.d28;
    const good = higherIsBetter ? diff >= 0 : diff <= 0;
    return [`${diff >= 0 ? "▲" : "▼"} ${Math.abs(diff).toFixed(1)} vs 28d (${x.d28})`, good ? "up" : "down"];
  };
  const [hrvSub, hrvCls] = trend("hrv");
  const [rhrSub, rhrCls] = trend("rhr", false);
  const [slSub, slCls] = trend("sleep_h");
  const p = data.race_predictions || {};
  const tsbCls = f.tsb < -25 ? "down" : f.tsb > 5 ? "up" : "";
  $("#kpis").innerHTML = [
    kpi("Fitness (CTL)", f.ctl, "42-day load"),
    kpi("Fatigue (ATL)", f.atl, "7-day load"),
    kpi("Form (TSB)", f.tsb, "fresh > 0 > tired", tsbCls),
    kpi("HRV 7d", m.hrv?.d7, hrvSub, hrvCls),
    kpi("Resting HR 7d", m.rhr?.d7, rhrSub, rhrCls),
    kpi("Sleep 7d (h)", m.sleep_h?.d7, slSub, slCls),
    kpi("VO₂max run / bike", `${s.latest_vo2max?.run ?? "–"} / ${s.latest_vo2max?.bike ?? "–"}`, "Garmin estimate"),
    kpi("Marathon prediction", fmtSec(p.marathon_s), `Half ${fmtSec(p.half_s)} · 10k ${fmtSec(p["10k_s"])}`),
  ].join("");
}

function renderTips(tips) {
  $("#tips").innerHTML = tips.map((t) => `<li><b>${esc(t.category)}:</b> ${esc(t.tip)}</li>`).join("") || "<li class='muted'>No tips.</li>";
}

function renderOutlook(items) {
  $("#outlook").innerHTML = items.map((o) => `
    <div class="outlook-item"><b>${esc(o.event)}</b> <span class="pill">${esc(o.on_track)}</span>
    <div>${esc(o.assessment)}</div><div class="muted">Focus: ${esc(o.key_focus)}</div></div>`).join("") || "<p class='muted'>–</p>";
}

function renderActivities(acts) {
  acts.sort((a, b) => (b.start || "").localeCompare(a.start || ""));
  const paceStr = (a) => a.pace == null ? "–" : a.sport === "bike" ? `${a.pace} km/h` : a.sport === "swim" ? `${fmtPace(a.pace)}/100m` : `${fmtPace(a.pace)}/km`;
  $("#activities").innerHTML = `
    <tr><th>Date</th><th>Sport</th><th>Name</th><th>Dist</th><th>Time</th><th>Pace/Speed</th><th>Avg HR</th><th>Power</th><th>Load</th><th>Effect</th></tr>
    ${acts.slice(0, 25).map((a) => `<tr>
      <td>${shortDate(a.date)}</td><td><span class="sport ${esc(a.sport)}">${esc(a.sport)}</span></td><td>${esc(a.name)}</td>
      <td>${a.distance_km != null ? a.distance_km.toFixed(1) + " km" : "–"}</td><td>${fmtMin(a.duration_min)}</td>
      <td>${paceStr(a)}</td><td>${a.avg_hr ?? "–"}</td><td>${a.norm_power ?? a.avg_power ?? "–"}</td>
      <td>${a.training_load != null ? Math.round(a.training_load) : "–"}</td><td>${esc((a.te_label || "").replace(/_/g, " ").toLowerCase())}</td>
    </tr>`).join("")}`;
}

function renderHistory(history) {
  const dates = Object.keys(history).sort().reverse();
  const sel = $("#history-select");
  sel.innerHTML = dates.map((d) => `<option value="${d}">${shortDate(d)}</option>`).join("");
  const show = () => {
    const c = history[sel.value] || {};
    $("#history").innerHTML = `<p class="headline">${esc(c.headline)}</p><p class="muted">${esc(c.readiness?.summary)}</p>${workoutHtml(c.today, true)}`;
  };
  sel.onchange = show;
  if (dates.length) show();
}

// ------------------------------------------------------------------ charts
function chart(id, config) {
  charts[id]?.destroy();
  Chart.defaults.color = "#8b98a5";
  Chart.defaults.borderColor = "#263240";
  charts[id] = new Chart(document.getElementById(id), config);
}

function lastDays(daily, n, endIso) {
  const out = [];
  const end = endIso ? new Date(endIso + "T12:00:00") : new Date();
  for (let i = n - 1; i >= 0; i--) {
    const d = new Date(end); d.setDate(end.getDate() - i);
    const iso = d.toLocaleDateString("sv-SE");
    out.push({ date: iso, ...(daily[iso] || {}) });
  }
  return out;
}

function renderCharts(s, daily) {
  const series = (s.fitness?.series || []).slice(-120);
  chart("chart-fitness", {
    data: {
      labels: series.map((x) => x.date.slice(5)),
      datasets: [
        { type: "bar", label: "Daily load", data: series.map((x) => x.load), backgroundColor: "rgba(139,152,165,.35)", yAxisID: "y1" },
        { type: "line", label: "Fitness (CTL)", data: series.map((x) => x.ctl), borderColor: "#3fb6ff", pointRadius: 0, tension: .3, yAxisID: "y" },
        { type: "line", label: "Fatigue (ATL)", data: series.map((x) => x.atl), borderColor: "#ff7a45", pointRadius: 0, tension: .3, yAxisID: "y" },
        { type: "line", label: "Form (TSB)", data: series.map((x) => x.tsb), borderColor: "#3fd37d", pointRadius: 0, tension: .3, borderDash: [4, 3], yAxisID: "y" },
      ],
    },
    options: { interaction: { mode: "index", intersect: false }, scales: { y: { position: "left" }, y1: { position: "right", grid: { display: false }, title: { display: true, text: "daily load" } } } },
  });

  const weeks = s.weekly_volume || [];
  chart("chart-volume", {
    type: "bar",
    data: {
      labels: weeks.map((w) => w.week.slice(5)),
      datasets: ["run", "bike", "swim", "strength", "other"].map((sp) => ({
        label: sp, data: weeks.map((w) => w[sp]?.hours ?? 0), backgroundColor: SPORT_COLORS[sp],
      })),
    },
    options: { scales: { x: { stacked: true }, y: { stacked: true } }, interaction: { mode: "index", intersect: false } },
  });

  const d60 = lastDays(daily, 60, s.today);
  chart("chart-hrv", {
    type: "line",
    data: {
      labels: d60.map((x) => x.date.slice(5)),
      datasets: [
        { label: "HRV (ms)", data: d60.map((x) => x.hrv ?? null), borderColor: "#36d6c3", spanGaps: true, pointRadius: 2, tension: .3, yAxisID: "y" },
        { label: "Resting HR (bpm)", data: d60.map((x) => x.rhr ?? null), borderColor: "#ff5d5d", spanGaps: true, pointRadius: 2, tension: .3, yAxisID: "y1" },
      ],
    },
    options: { interaction: { mode: "index", intersect: false }, scales: { y: { position: "left", title: { display: true, text: "ms" } }, y1: { position: "right", grid: { display: false }, title: { display: true, text: "bpm" } } } },
  });

  const d30 = lastDays(daily, 30, s.today);
  const light = (x) => x.sleep_light_h ?? (x.sleep_h != null ? Math.max(0, x.sleep_h - (x.sleep_deep_h || 0) - (x.sleep_rem_h || 0)) : null);
  chart("chart-sleep", {
    data: {
      labels: d30.map((x) => x.date.slice(5)),
      datasets: [
        { type: "bar", label: "Deep", data: d30.map((x) => x.sleep_deep_h ?? null), backgroundColor: "#2a5cff", stack: "s", yAxisID: "y" },
        { type: "bar", label: "REM", data: d30.map((x) => x.sleep_rem_h ?? null), backgroundColor: "#b78bff", stack: "s", yAxisID: "y" },
        { type: "bar", label: "Light", data: d30.map(light), backgroundColor: "#3fb6ff88", stack: "s", yAxisID: "y" },
        { type: "line", label: "Sleep score", data: d30.map((x) => x.sleep_score ?? null), borderColor: "#f5b942", yAxisID: "y1", spanGaps: true, pointRadius: 2 },
      ],
    },
    options: { interaction: { mode: "index", intersect: false }, scales: { x: { stacked: true }, y: { stacked: true, title: { display: true, text: "hours" } }, y1: { position: "right", min: 0, max: 100, grid: { display: false } } } },
  });
}
