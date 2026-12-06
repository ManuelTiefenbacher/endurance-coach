"use strict";

const PW_KEY = "endurance-coach-pw";
const COLORS = { run: "#ff7a45", bike: "#4cc2ff", swim: "#34d1bf", strength: "#b58cff", other: "#7d8a98", green: "#3ecf7a", amber: "#f0b445", red: "#ff6262", muted: "#7d8a98" };
const charts = {};

// ------------------------------------------------------------------ helpers
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const b64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const num = (v, d = 0) => (v == null || Number.isNaN(v) ? "–" : Number(v).toFixed(d));
const fmtMin = (m) => (m == null ? "–" : m >= 60 ? `${Math.floor(m / 60)}:${String(Math.round(m % 60)).padStart(2, "0")}h` : `${Math.round(m)}′`);
const fmtPace = (p) => { if (p == null) return "–"; const m = Math.floor(p); return `${m}:${String(Math.round((p - m) * 60)).padStart(2, "0")}`; };
const fmtSec = (s) => { if (s == null) return "–"; const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = Math.round(s % 60); return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`; };
const parseHms = (t) => (t ? String(t).split(":").reduce((a, p) => a * 60 + Number(p), 0) : null);
const dayLabel = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric" });
const dateLabel = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" });
const statusColor = { green: COLORS.green, amber: COLORS.amber, red: COLORS.red };
const humanize = (s) => String(s ?? "").replace(/_\d+$/, "").replace(/_/g, " ").toLowerCase();

// ------------------------------------------------------------------ glossary (ⓘ icons)
const GLOSSARY = {
  readiness: ["Training Readiness (Garmin, 0-100): combines sleep, recovery time, HRV status, acute load and stress history into one score for how ready you are for a hard session.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/physiological-measurements/training-readiness/"],
  coach: ["Coach readiness (0-100): the AI's overall verdict from HRV, resting HR, sleep, load and form. Green = train as planned, amber = reduce intensity, red = recover.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/physiological-measurements/training-readiness/"],
  hrv: ["Heart rate variability: variation in time between heartbeats (overnight rMSSD, ms). Higher than your own baseline = well recovered; a sustained drop signals fatigue, illness or stress. Compare only with yourself.",
    "https://www.garmin.com/en-US/garmin-technology/health-science/hrv-status/"],
  hrvScience: ["Heart rate variability: in-depth physiology, measurement methods and research.", "https://en.wikipedia.org/wiki/Heart_rate_variability"],
  rhr: ["Resting heart rate (bpm): lowest sustained HR during sleep/rest. Falls as aerobic fitness rises; +5 bpm above your baseline often means fatigue, illness, heat, alcohol or poor sleep.",
    "https://my.clevelandclinic.org/health/diagnostics/heart-rate"],
  sleep: ["Sleep duration and Garmin sleep score (0-100, based on duration, stages, stress and restlessness). Endurance athletes typically need 7.5-9 h.",
    "https://www.garmin.com/en-US/garmin-technology/health-science/sleep-tracking/"],
  sleepStages: ["Sleep stages: deep sleep drives physical recovery and growth hormone release, REM supports memory and mood, light sleep is the transition.",
    "https://www.sleepfoundation.org/stages-of-sleep"],
  bodyBattery: ["Body Battery (Garmin, 0-100): energy reserve estimated from HRV, stress, sleep and activity. The morning peak shows how well you recharged overnight.",
    "https://www.garmin.com/en-US/garmin-technology/health-science/body-battery/"],
  stress: ["Stress level (Garmin, 0-100): derived from HRV while you are not exercising. 0-25 rest, 26-50 low, 51-75 medium, 76-100 high.",
    "https://www.garmin.com/en-US/garmin-technology/health-science/stress-tracking/"],
  ctl: ["CTL - Chronic Training Load (\"Fitness\"): 42-day exponentially weighted average of daily training load. Rises slowly as you build fitness.",
    "https://help.trainingpeaks.com/hc/en-us/articles/204071884-Fitness-CTL"],
  atl: ["ATL - Acute Training Load (\"Fatigue\"): 7-day exponentially weighted average of daily training load. Reacts quickly to recent hard days.",
    "https://help.trainingpeaks.com/hc/en-us/articles/204071874-Fatigue-ATL"],
  tsb: ["TSB - Training Stress Balance (\"Form\") = yesterday's CTL - ATL. Negative = carrying fatigue (-10 to -25 productive, below -25 overreaching), positive = fresh. Aim for about +5 to +15 on race day.",
    "https://help.trainingpeaks.com/hc/en-us/articles/204071764-Form-TSB"],
  pmc: ["Performance Management Chart: fitness (CTL), fatigue (ATL) and form (TSB) built from daily training load (TSS-like). The standard model for planning build and taper.",
    "https://www.trainingpeaks.com/learn/articles/what-is-the-performance-management-chart/"],
  acwr: ["Acute:chronic workload ratio = ATL / CTL. 0.8-1.3 is the 'sweet spot'; above 1.5 load is rising faster than your body has adapted, raising injury risk (Gabbett 2016).",
    "https://doi.org/10.1136/bjsports-2015-095788"],
  load: ["Training load per session: Garmin's EPOC-based load (falls back to Banister TRIMP from heart rate). Plays the same role as TrainingPeaks' TSS (Training Stress Score, 100 = one hour at threshold) in the fitness/fatigue model.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/physiological-measurements/training-load/"],
  tss: ["Training Stress Score (TSS): load of a session relative to one hour at threshold (= 100). Daily load feeds CTL, ATL and TSB.",
    "https://help.trainingpeaks.com/hc/en-us/articles/204071944-Training-Stress-Scores-TSS-Explained"],
  te: ["Aerobic Training Effect (0-5): impact of a session on aerobic fitness. 1 minor, 2 maintaining, 3 improving, 4 highly improving, 5 overreaching. The label shows the primary benefit.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/physiological-measurements/training-effect/"],
  np: ["Watts: Normalized Power (or average power if unavailable). NP weights hard surges more heavily, so it reflects the true physiological cost of a variable ride.",
    "https://www.trainingpeaks.com/learn/articles/what-is-normalized-power/"],
  vo2max: ["VO2max (ml/kg/min): maximum rate of oxygen uptake, the ceiling of aerobic performance. Garmin estimates it from pace or power versus heart rate.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/physiological-measurements/vo2-max/"],
  racePred: ["Garmin race predictions from your VO2max and training history. Assumes proper training for the distance; marathon predictions are optimistic without enough long runs.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/physiological-measurements/race-time-prediction/"],
  phase: ["Training phase (periodization): base (aerobic volume), build (threshold and specific work), peak/race-specific, taper (cut volume, keep intensity), recovery.",
    "https://en.wikipedia.org/wiki/Sports_periodization"],
};
const info = (key) => {
  const g = GLOSSARY[key];
  return g ? `<a class="info" href="${g[1]}" target="_blank" rel="noopener noreferrer" title="${esc(g[0])}\n\nClick for a detailed explanation." aria-label="What is this?">i</a>` : "";
};
const hydrateInfo = (root = document) => root.querySelectorAll("[data-term]").forEach((el) => { el.outerHTML = info(el.dataset.term); });

async function decrypt(envelope, password) {
  const material = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey(
    { name: "PBKDF2", salt: b64(envelope.salt), iterations: envelope.iter, hash: "SHA-256" },
    material, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(envelope.iv) }, key, b64(envelope.ct));
  return JSON.parse(new TextDecoder().decode(plain));
}

function spark(values, color = COLORS.muted, { fill = true } = {}) {
  const pts = values.map((v, i) => [i, v]).filter(([, v]) => v != null && !Number.isNaN(v));
  if (pts.length < 2) return "<svg></svg>";
  const ys = pts.map(([, v]) => v);
  const min = Math.min(...ys), max = Math.max(...ys), span = max - min || 1, n = values.length - 1 || 1;
  const xy = pts.map(([i, v]) => `${((i / n) * 100).toFixed(2)},${(22 - ((v - min) / span) * 19 - 1.5).toFixed(2)}`);
  const area = fill ? `<polygon points="${xy[0].split(",")[0]},24 ${xy.join(" ")} ${xy.at(-1).split(",")[0]},24" fill="${color}" opacity=".12"/>` : "";
  return `<svg viewBox="0 0 100 24" preserveAspectRatio="none">${area}<polyline points="${xy.join(" ")}" fill="none" stroke="${color}" stroke-width="1.4" vector-effect="non-scaling-stroke"/></svg>`;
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
  const daily = data.daily || {};
  const acts = Object.values(data.activities || {}).sort((a, b) => (b.start || "").localeCompare(a.start || ""));
  $("#updated").textContent = `${new Date(data.updated_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })} · ${coach.source === "fallback" ? "rule-based" : coach.source || "–"}`;
  renderRaces(s.events || []);
  renderCoach(coach);
  renderPlan(coach.plan || []);
  renderKpis(s, daily, data);
  renderOutlook(coach.race_outlook || [], s.events || [], data.race_predictions || {});
  renderTips(coach.health_tips || []);
  renderActivities(acts);
  renderHistory(data.coach_history || {});
  hydrateInfo();
  const draw = () => renderCharts(s, daily);
  window.Chart ? draw() : window.addEventListener("load", draw);
}

function renderRaces(events) {
  $("#races").innerHTML = events.filter((e) => e.days_out >= -14).map((e) => `
    <div class="race" title="${esc(e.name)} · ${esc(e.date)} · phase: ${esc(e.phase)}">
      <span class="d">${e.days_out >= 0 ? `${e.days_out}d` : "✓"}</span>
      <span class="n">${esc(e.name)}</span>
      <span class="x">${dateLabel(e.date)} · ${esc(e.phase)} ${info("phase")}${e.goal_time ? ` · goal ${esc(e.goal_time)}` : ""}${e.goal_pace_per_km ? ` (${esc(e.goal_pace_per_km)}/km)` : ""}</span>
    </div>`).join("");
}

function workoutMeta(w) {
  return `<div class="w-meta"><span class="tag s-${esc(w.sport)}">${esc(w.sport)}</span><span class="tag i-${esc(w.intensity)}">${esc(w.intensity)}</span><span class="muted">${fmtMin(w.duration_min)} · ${dayLabel(w.date)}</span></div>`;
}

function renderCoach(c) {
  const r = c.readiness || {};
  $("#coach-card").innerHTML = `
    <h2>Coach ${info("coach")}</h2>
    <div class="coach-head">
      <div class="gauge" style="--pct:${r.score ?? 0};--col:${statusColor[r.status] || COLORS.amber}"><span>${r.score ?? "–"}</span></div>
      <div><div class="headline">${esc(c.headline)}</div><div class="small">${esc(r.summary)}</div></div>
    </div>
    ${c.weekly_focus ? `<div class="focus"><span class="muted">Week focus ·</span> ${esc(c.weekly_focus)}</div>` : ""}
    ${(c.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("")}`;
  const w = c.today;
  $("#today-card").innerHTML = w ? `
    <h2>Today</h2>${workoutMeta(w)}
    <div class="w-title">${esc(w.title)}</div>
    <pre class="w-struct">${esc(w.structure)}</pre>
    <div class="small">${esc(w.purpose)}</div>` : "<h2>Today</h2><p class='muted'>–</p>";
}

function renderPlan(plan) {
  $("#plan").innerHTML = plan.length ? plan.map((w) => `
    <details>
      <summary>
        <span class="muted">${dayLabel(w.date)}</span>
        <span class="tag s-${esc(w.sport)}">${esc(w.sport)}</span>
        <span class="t">${esc(w.title)}</span>
        <span class="dur">${w.duration_min ? fmtMin(w.duration_min) : ""}</span>
        <span class="int i-${esc(w.intensity)}">${esc(w.intensity)}</span>
      </summary>
      <div class="body"><pre class="w-struct">${esc(w.structure)}</pre><div class="small">${esc(w.purpose)}</div></div>
    </details>`).join("") : "<p class='muted'>Plan is generated by the AI coach. Add GEMINI_API_KEY or ANTHROPIC_API_KEY to enable it.</p>";
}

// ------------------------------------------------------------------ KPIs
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

const latest = (rows, key) => { for (let i = rows.length - 1; i >= 0; i--) if (rows[i][key] != null) return rows[i][key]; return null; };

function delta(cur, base, higherIsBetter, digits = 1) {
  if (cur == null || base == null) return ["", ""];
  const d = cur - base;
  const cls = Math.abs(d) < 0.05 * Math.abs(base || 1) * 0.2 ? "" : (d >= 0) === higherIsBetter ? "good" : "bad";
  return [`${d >= 0 ? "▲" : "▼"}${Math.abs(d).toFixed(digits)} vs 28d`, cls];
}

function kpi({ label, term, value, unit = "", sub = "", cls = "", subCls = "", values = [], color }) {
  return `<div class="kpi">
    <div class="l"><span>${label}</span>${info(term)}</div>
    <div class="v ${cls}">${value ?? "–"}${unit ? `<small>${unit}</small>` : ""}</div>
    <div class="s ${subCls}">${sub || "&nbsp;"}</div>
    ${spark(values, color)}
  </div>`;
}

function renderKpis(s, daily, data) {
  const d28 = lastDays(daily, 28, s.today);
  const m = s.recovery?.metrics || {};
  const series = (s.fitness?.series || []).slice(-42);
  const f = s.fitness?.current || {};
  const weeks = s.weekly_volume || [];
  const thisW = weeks.at(-1) || {}, lastW = weeks.at(-2) || {};
  const acwr = f.ctl ? f.atl / f.ctl : null;
  const col = (k) => d28.map((x) => x[k] ?? null);

  const [hrvSub, hrvCls] = delta(m.hrv?.d7, m.hrv?.d28, true);
  const [rhrSub, rhrCls] = delta(m.rhr?.d7, m.rhr?.d28, false);
  const [slSub, slCls] = delta(m.sleep_h?.d7, m.sleep_h?.d28, true);
  const [stSub, stCls] = delta(m.stress_avg?.d7, m.stress_avg?.d28, false, 0);
  const [bbSub, bbCls] = delta(m.bb_high?.d7, m.bb_high?.d28, true, 0);
  const readiness = latest(d28, "readiness");
  const hrvStatus = latest(d28, "hrv_status");
  const weight = latest(lastDays(daily, 60, s.today), "weight_kg");

  const tiles = [
    { label: "Readiness", term: "readiness", value: readiness, sub: humanize(latest(d28, "readiness_feedback")) || "Garmin", values: col("readiness"), color: COLORS.green,
      cls: readiness == null ? "" : readiness >= 60 ? "good" : readiness >= 35 ? "warn-c" : "bad" },
    { label: "HRV 7d", term: "hrv", value: num(m.hrv?.d7), unit: "ms", sub: `${hrvSub} ${hrvStatus ? "· " + humanize(hrvStatus) : ""}`, subCls: hrvCls, values: col("hrv"), color: COLORS.swim },
    { label: "Resting HR 7d", term: "rhr", value: num(m.rhr?.d7), unit: "bpm", sub: rhrSub, subCls: rhrCls, values: col("rhr"), color: COLORS.red },
    { label: "Sleep 7d", term: "sleep", value: num(m.sleep_h?.d7, 1), unit: "h", sub: `${slSub} · score ${num(m.sleep_score?.d7)}`, subCls: slCls, values: col("sleep_h"), color: "#8f7bff" },
    { label: "Body battery max", term: "bodyBattery", value: num(m.bb_high?.d7), sub: bbSub, subCls: bbCls, values: col("bb_high"), color: COLORS.green },
    { label: "Stress avg", term: "stress", value: num(m.stress_avg?.d7), sub: stSub, subCls: stCls, values: col("stress_avg"), color: COLORS.amber },
    { label: "Fitness CTL", term: "ctl", value: num(f.ctl), sub: `fatigue ATL ${num(f.atl)} ${info("atl")}`, values: series.map((x) => x.ctl), color: COLORS.bike },
    { label: "Form TSB", term: "tsb", value: num(f.tsb), sub: f.tsb < -25 ? "overreaching" : f.tsb < -10 ? "productive" : f.tsb > 5 ? "fresh" : "neutral",
      cls: f.tsb < -25 ? "bad" : f.tsb > 5 ? "good" : "", values: series.map((x) => x.tsb), color: COLORS.green },
    { label: "Load ratio", term: "acwr", value: acwr == null ? "–" : acwr.toFixed(2), sub: "ATL / CTL · sweet spot 0.8–1.3",
      cls: acwr == null ? "" : acwr > 1.5 ? "bad" : acwr > 1.3 ? "warn-c" : acwr >= 0.8 ? "good" : "", values: series.map((x) => (x.ctl ? x.atl / x.ctl : null)), color: COLORS.amber },
    { label: "This week", value: num(thisW.total_hours, 1), unit: "h", sub: `last week ${num(lastW.total_hours, 1)} h`, values: weeks.map((w) => w.total_hours), color: COLORS.bike },
    { label: "Run this week", value: num(thisW.run?.km, 0), unit: "km", sub: `last ${num(lastW.run?.km, 0)} · bike ${num(thisW.bike?.km, 0)} · swim ${num(thisW.swim?.km, 1)}`, values: weeks.map((w) => w.run?.km), color: COLORS.run },
    { label: "VO₂max", term: "vo2max", value: s.latest_vo2max?.run ?? "–", sub: `bike ${s.latest_vo2max?.bike ?? "–"}${weight ? ` · ${weight} kg` : ""}`, values: lastDays(daily, 90, s.today).map((x) => x.vo2max_run ?? null), color: COLORS.run },
  ];
  $("#kpis").innerHTML = tiles.map(kpi).join("");
}

// ------------------------------------------------------------------ side panels
function renderOutlook(items, events, preds) {
  const marathon = events.find((e) => e.distance === "marathon" && e.days_out >= 0);
  const goal = parseHms(marathon?.goal_time);
  const gap = goal && preds.marathon_s ? preds.marathon_s - goal : null;
  const predHtml = preds.marathon_s ? `
    <div class="pred-h muted">Garmin race predictions ${info("racePred")}</div>
    <div class="pred">
      <div><b>${fmtSec(preds["5k_s"])}</b><span>5k</span></div>
      <div><b>${fmtSec(preds["10k_s"])}</b><span>10k</span></div>
      <div><b>${fmtSec(preds.half_s)}</b><span>Half</span></div>
      <div><b class="${gap == null ? "" : gap <= 0 ? "good" : "bad"}">${fmtSec(preds.marathon_s)}</b><span>Marathon${gap != null ? ` ${gap <= 0 ? "−" : "+"}${fmtSec(Math.abs(gap))}` : ""}</span></div>
    </div>` : "";
  $("#outlook").innerHTML = (items.map((o) => `
    <div class="ol">
      <div class="ol-head"><span>${esc(o.event)}</span><span class="tag ${o.on_track === "behind" ? "bad" : o.on_track === "too early to tell" ? "" : "good"}">${esc(o.on_track)}</span></div>
      <div class="small">${esc(o.assessment)}</div>
      <div class="small"><span class="muted">Focus ·</span> ${esc(o.key_focus)}</div>
    </div>`).join("") || "<div class='small'>AI race assessment appears once the coach is enabled.</div>") + predHtml;
}

function renderTips(tips) {
  $("#tips").innerHTML = tips.map((t) => `<li><span class="c">${esc(t.category)}</span><span>${esc(t.tip)}</span></li>`).join("") || "<li class='muted'>–</li>";
}

function renderActivities(acts) {
  const recent = acts.slice(0, 60);
  $("#act-count").textContent = `last ${recent.length} of ${acts.length}`;
  const pace = (a) => a.pace == null ? "–" : a.sport === "bike" ? `${a.pace} km/h` : a.sport === "swim" ? `${fmtPace(a.pace)}/100m` : `${fmtPace(a.pace)}/km`;
  $("#activities").innerHTML = `
    <thead><tr><th>Date</th><th>Activity</th><th class="num">Dist</th><th class="num">Time</th><th class="num">Pace</th><th class="num">HR</th><th class="num">W ${info("np")}</th><th class="num">Load ${info("load")}</th><th class="num">TE ${info("te")}</th><th>Effect</th></tr></thead>
    <tbody>${recent.map((a) => `<tr>
      <td class="muted">${dayLabel(a.date)} ${dateLabel(a.date).replace(/^\d+\.?\s*/, "")}</td>
      <td><span class="dot" style="background:${COLORS[a.sport] || COLORS.other}"></span>${esc(a.name)}</td>
      <td class="num">${a.distance_km != null ? a.distance_km.toFixed(a.sport === "swim" ? 2 : 1) : "–"}</td>
      <td class="num">${fmtMin(a.duration_min)}</td>
      <td class="num">${pace(a)}</td>
      <td class="num">${a.avg_hr ?? "–"}</td>
      <td class="num">${a.norm_power ?? a.avg_power ?? "–"}</td>
      <td class="num">${a.training_load != null ? Math.round(a.training_load) : "–"}</td>
      <td class="num">${a.aerobic_te != null ? `<span class="te">${a.aerobic_te}</span>` : "–"}</td>
      <td class="muted">${esc(humanize(a.te_label))}</td>
    </tr>`).join("")}</tbody>`;
}

function renderHistory(history) {
  const dates = Object.keys(history).sort().reverse();
  const sel = $("#history-select");
  sel.innerHTML = dates.map((d) => `<option value="${d}">${dateLabel(d)}</option>`).join("");
  const show = () => {
    const c = history[sel.value] || {};
    $("#history").innerHTML = `<div class="headline">${esc(c.headline)}</div>${c.today ? `${workoutMeta(c.today)}<div><b>${esc(c.today.title)}</b></div>` : ""}`;
  };
  sel.onchange = show;
  if (dates.length) show();
}

// ------------------------------------------------------------------ charts
function chart(id, config) {
  charts[id]?.destroy();
  Object.assign(Chart.defaults, { color: "#7d8a98", borderColor: "#1c2530", maintainAspectRatio: false });
  Chart.defaults.font.size = 10;
  Chart.defaults.plugins.legend.labels.boxWidth = 8;
  Chart.defaults.plugins.legend.labels.boxHeight = 8;
  Chart.defaults.plugins.legend.position = "bottom";
  Chart.defaults.elements.point.radius = 0;
  Chart.defaults.elements.line.borderWidth = 1.6;
  Chart.defaults.interaction = { mode: "index", intersect: false };
  config.options = { ...(config.options || {}), maintainAspectRatio: false };
  charts[id] = new Chart(document.getElementById(id), config);
}

const ticks = { maxRotation: 0, autoSkipPadding: 12 };

function renderCharts(s, daily) {
  const series = (s.fitness?.series || []).slice(-120);
  chart("chart-fitness", {
    data: {
      labels: series.map((x) => dateLabel(x.date)),
      datasets: [
        { type: "bar", label: "Load", data: series.map((x) => x.load), backgroundColor: "rgba(125,138,152,.28)", yAxisID: "y1", order: 3 },
        { type: "line", label: "CTL", data: series.map((x) => x.ctl), borderColor: COLORS.bike, yAxisID: "y", tension: .3 },
        { type: "line", label: "ATL", data: series.map((x) => x.atl), borderColor: COLORS.run, yAxisID: "y", tension: .3 },
        { type: "line", label: "TSB", data: series.map((x) => x.tsb), borderColor: COLORS.green, yAxisID: "y", tension: .3, borderDash: [3, 3] },
      ],
    },
    options: { scales: { x: { ticks }, y: { position: "left" }, y1: { position: "right", grid: { display: false } } } },
  });

  const weeks = s.weekly_volume || [];
  chart("chart-volume", {
    type: "bar",
    data: {
      labels: weeks.map((w) => dateLabel(w.week)),
      datasets: ["run", "bike", "swim", "strength", "other"].map((sp) => ({ label: sp, data: weeks.map((w) => w[sp]?.hours ?? 0), backgroundColor: COLORS[sp], borderRadius: 2 })),
    },
    options: { scales: { x: { stacked: true, ticks }, y: { stacked: true } } },
  });

  const d60 = lastDays(daily, 60, s.today);
  chart("chart-hrv", {
    type: "line",
    data: {
      labels: d60.map((x) => dateLabel(x.date)),
      datasets: [
        { label: "HRV ms", data: d60.map((x) => x.hrv ?? null), borderColor: COLORS.swim, spanGaps: true, tension: .3, yAxisID: "y" },
        { label: "HRV 7d", data: d60.map((x) => x.hrv_weekly ?? null), borderColor: COLORS.swim, borderDash: [3, 3], spanGaps: true, tension: .3, yAxisID: "y" },
        { label: "RHR bpm", data: d60.map((x) => x.rhr ?? null), borderColor: COLORS.red, spanGaps: true, tension: .3, yAxisID: "y1" },
      ],
    },
    options: { scales: { x: { ticks }, y: { position: "left" }, y1: { position: "right", grid: { display: false } } } },
  });

  const d30 = lastDays(daily, 30, s.today);
  const light = (x) => x.sleep_light_h ?? (x.sleep_h != null ? Math.max(0, x.sleep_h - (x.sleep_deep_h || 0) - (x.sleep_rem_h || 0)) : null);
  chart("chart-sleep", {
    data: {
      labels: d30.map((x) => dateLabel(x.date)),
      datasets: [
        { type: "bar", label: "Deep", data: d30.map((x) => x.sleep_deep_h ?? null), backgroundColor: "#3557ff", stack: "s", yAxisID: "y" },
        { type: "bar", label: "REM", data: d30.map((x) => x.sleep_rem_h ?? null), backgroundColor: "#8f7bff", stack: "s", yAxisID: "y" },
        { type: "bar", label: "Light", data: d30.map(light), backgroundColor: "rgba(76,194,255,.45)", stack: "s", yAxisID: "y" },
        { type: "line", label: "Score", data: d30.map((x) => x.sleep_score ?? null), borderColor: COLORS.amber, yAxisID: "y1", spanGaps: true },
      ],
    },
    options: { scales: { x: { stacked: true, ticks }, y: { stacked: true }, y1: { position: "right", min: 0, max: 100, grid: { display: false } } } },
  });
}
