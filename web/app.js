"use strict";

const PW_KEY = "endurance-coach-pw";
const COLORS = { run: "#ff7a45", bike: "#4cc2ff", swim: "#34d1bf", strength: "#b58cff", other: "#7d8a98", green: "#3ecf7a", amber: "#f0b445", red: "#ff6262", muted: "#7d8a98" };
const charts = {};
const configs = {};  // raw chart configs, reused by the enlarge dialog
const MOOD_EMOJI = ["", "😫", "😕", "😐", "🙂", "😄"];
const FUEL_META = { nothing: ["Nothing", 1], too_little: ["Too little", 3], right: ["Felt right", 5], too_much: ["Too much", 3], unhealthy: ["Nothing healthy", 2] };
const fuelScore = (v) => FUEL_META[v]?.[1] ?? null;  // for charts: 5 = felt right, lower = further off
const MOOD_COLORS = { 1: "#ff6262", 2: "#ff9a52", 3: "#f0b445", 4: "#8fd16a", 5: "#3ecf7a" };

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
  technique: ["Technique compares this session with your comparable sessions of the last 90 days (runs at similar pace when possible): cadence (steps/min), ground contact time (ms, lower = more elastic), vertical ratio (bounce vs stride, lower = more economical), stride length, left/right balance, bike cadence and swim SWOLF. Only clear positives and watch-outs are shown. Running dynamics need a compatible watch or HRM/running pod.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/running-dynamics/"],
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
  predictor: ["Finish time with your fitness today: the median of independent estimates – your best recent hard run scaled with the Riegel formula, your threshold pace and Garmin's race prediction. Marathons get a penalty if long runs or weekly distance are still short. 70.3 = swim from critical swim speed + bike from FTP (physics model) + half marathon off the bike + transitions. Race day = today's time minus the typical progress of the weeks left (about 0.35 % per week for 12 weeks, then 0.15 %, max 7 %); long-run and volume penalties are assumed built away with 8+ weeks left. Perfect training (every session as planned, recovery on point) ≈ 0.55 % per week, then 0.25 %, max 11 % – the realistic ceiling. The on track / behind verdict (also on the race cards) uses race day with typical progress: within ±2 % of the goal = on track.",
    "https://en.wikipedia.org/wiki/Peter_Riegel"],
  injury: ["Script checks for common causes of running overuse injuries: weekly running distance rising > 30 %, load ratio (ATL/CTL) > 1.3, one long run taking > 40 % of the week, a long run growing > 20 %, and shoes past ~800 km.",
    "https://doi.org/10.1136/bjsports-2015-095788"],
  css: ["Critical swim speed (CSS): the pace you can hold for about 30 min, the swim threshold. Test: 400 m and 200 m all out; CSS = (400 m time − 200 m time) ÷ 2 per 100 m. SWOLF = time + strokes per length (lower = more efficient).",
    "https://www.swimsmooth.com/training/critical-swim-speed"],
  brick: ["A brick is a ride followed straight away by a run – it teaches the legs to run after cycling. 'Run off the bike' compares the brick run pace with your normal runs at the same heart rate.",
    "https://www.trainingpeaks.com/blog/brick-workouts-for-triathletes/"],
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
  racePred: ["Garmin's estimate of what you could run TODAY with your current fitness (VO2max and training history) – not a forecast for race day. Fitness still improves over the remaining weeks; see the AI's race-day projection. Marathon predictions are optimistic without enough long runs.",
    "https://www.garmin.com/en-US/garmin-technology/running-science/physiological-measurements/race-time-prediction/"],
  phase: ["Training phase (periodization): base (aerobic volume), build (threshold and specific work), peak/race-specific, taper (cut volume, keep intensity), recovery.",
    "https://en.wikipedia.org/wiki/Sports_periodization"],
};
const info = (key) => {
  const g = GLOSSARY[key];
  return g ? `<a class="info" href="${g[1]}" data-info="${key}" target="_blank" rel="noopener noreferrer" title="${esc(g[0])}" aria-label="What is this?">i</a>` : "";
};

// Clicking (i) opens the explanation in a popover (the external link is optional inside it) instead of leaving the page.
function closeInfo() { document.getElementById("info-pop")?.remove(); }
function openInfo(a) {
  const g = GLOSSARY[a.dataset.info];
  if (!g) return;
  closeInfo();
  const pop = document.createElement("div");
  pop.id = "info-pop";
  pop.className = "info-pop";
  pop.setAttribute("role", "dialog");
  pop.innerHTML = `<button type="button" class="ip-x" aria-label="Close">✕</button><p>${esc(g[0])}</p>
    <a href="${g[1]}" target="_blank" rel="noopener noreferrer">Read more ↗</a>`;
  document.body.appendChild(pop);
  const r = a.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
  const left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
  const top = r.bottom + 8 + h < window.innerHeight ? r.bottom + 8 : Math.max(8, r.top - h - 8);
  pop.style.left = `${left}px`;
  pop.style.top = `${top}px`;
}
document.addEventListener("click", (e) => {
  const a = e.target.closest?.("a.info[data-info]");
  if (a) {
    e.preventDefault();
    e.stopPropagation();  // e.g. do not toggle a section or follow a clickable tile
    if (document.getElementById("info-pop")?.dataset.for === a.dataset.info) return closeInfo();
    openInfo(a);
    document.getElementById("info-pop").dataset.for = a.dataset.info;
    return;
  }
  if (e.target.closest?.(".ip-x") || !e.target.closest?.("#info-pop")) closeInfo();
}, true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeInfo(); });
window.addEventListener("scroll", closeInfo, { passive: true });
window.addEventListener("resize", closeInfo);
const hydrateInfo = (root = document) => root.querySelectorAll("[data-term]").forEach((el) => { el.outerHTML = info(el.dataset.term); });

// ------------------------------------------------------------------ data-source badges
const SOURCES = {
  garmin: ["Garmin", "Garmin: measured or estimated by your watch / Garmin Connect (only averaged or summed here)."],
  ai: ["AI", "AI: generated by the AI coach from your data."],
  script: ["Script", "Script: calculated by the coach script with fixed formulas or rules (no AI)."],
};
let aiKind = "ai";  // becomes "script" when the rule-based fallback produced the coaching
const src = (kind, { mini = false, raw = false } = {}) => {
  const k = kind === "ai" && !raw ? aiKind : kind;
  const [label, title] = SOURCES[k];
  return `<span class="src src-${k}${mini ? " mini" : ""}" title="${esc(title)}">${mini ? label[0] : label}</span>`;
};
const hydrateSrc = (root = document) => root.querySelectorAll("[data-src]").forEach((el) => { el.outerHTML = src(el.dataset.src); });

async function decrypt(envelope, password) {
  const material = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey(
    { name: "PBKDF2", salt: b64(envelope.salt), iterations: envelope.iter, hash: "SHA-256" },
    material, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(envelope.iv) }, key, b64(envelope.ct));
  return JSON.parse(new TextDecoder().decode(plain));
}

function spark(values, color = COLORS.muted, { dates = [], digits = 0, unit = "", fill = true } = {}) {
  const pts = values.map((v, i) => [i, v]).filter(([, v]) => v != null && !Number.isNaN(v));
  if (pts.length < 2) return `<div class="spark"></div>`;
  const ys = pts.map(([, v]) => v);
  const min = Math.min(...ys), max = Math.max(...ys), span = max - min || 1, n = values.length - 1 || 1;
  const avg = ys.reduce((a, b) => a + b, 0) / ys.length;
  const y = (v) => (28 - ((v - min) / span) * 24 - 2).toFixed(2);
  const f = (v) => Number(v).toFixed(digits);
  const xy = pts.map(([i, v]) => `${((i / n) * 100).toFixed(2)},${y(v)}`);
  const area = fill ? `<polygon points="${xy[0].split(",")[0]},30 ${xy.join(" ")} ${xy.at(-1).split(",")[0]},30" fill="${color}" opacity=".12"/>` : "";
  const hover = values.map((v, i) => (v == null || Number.isNaN(v) ? "" :
    `<rect x="${(((i - 0.5) / n) * 100).toFixed(2)}" y="0" width="${(100 / n).toFixed(2)}" height="30"><title>${esc(dates[i] || "")}: ${f(v)}${unit ? " " + unit : ""}</title></rect>`)).join("");
  return `<div class="spark">
    <svg viewBox="0 0 100 30" preserveAspectRatio="none">${area}
      <line x1="0" x2="100" y1="${y(avg)}" y2="${y(avg)}" stroke="${color}" stroke-dasharray="2 2" opacity=".45" vector-effect="non-scaling-stroke"/>
      <polyline points="${xy.join(" ")}" fill="none" stroke="${color}" stroke-width="1.4" vector-effect="non-scaling-stroke"/>${hover}</svg>
    <span class="mx">${f(max)}</span><span class="mn">${f(min)}</span><span class="av">Ø ${f(avg)} · ${values.length}${dates.length && String(dates[0]).startsWith("wk") ? "w" : "d"}</span>
  </div>`;
}

// ------------------------------------------------------------------ unlock
const USER_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;
const userUrl = (file) => `u/${encodeURIComponent(session.user)}/${file}?t=${Date.now()}`;

async function unlock(user, password, remember) {
  user = String(user || "").trim().toLowerCase();
  if (!USER_RE.test(user)) throw new Error("Unknown login name or wrong password.");
  session.user = user;
  const res = await fetch(userUrl("store.enc"), { cache: "no-store" });
  if (res.status === 404) throw new Error("Unknown login name or wrong password.");
  if (!res.ok) throw new Error(`Could not load data (${res.status}). Has the workflow run yet?`);
  const envelope = await res.json();
  let data;
  try { data = await decrypt(envelope, password); }
  catch { throw new Error("Unknown login name or wrong password."); }
  if (remember) localStorage.setItem(PW_KEY, JSON.stringify({ user, password }));
  session.password = password;
  $("#who").textContent = `👤 ${user}`;
  $("#lock").hidden = true;
  $("#app").hidden = false;
  render(data);
  await setupFeel(password);
  if (needsOnboarding(data)) openAccount();
}

$("#unlock-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = $("#lock-error");
  err.hidden = true;
  try { await unlock($("#user").value, $("#password").value, $("#remember").checked); }
  catch (ex) { err.textContent = ex.message; err.hidden = false; }
});

$("#lock-btn").addEventListener("click", () => { localStorage.removeItem(PW_KEY); location.reload(); });

window.addEventListener("DOMContentLoaded", () => {
  setupDialogs();
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(PW_KEY)); } catch { /* pre-login-name format */ }
  if (saved?.user) unlock(saved.user, saved.password, true).catch(() => localStorage.removeItem(PW_KEY));
  else localStorage.removeItem(PW_KEY);
  // Charts in collapsed sections are drawn when the section is opened (Chart.js needs a visible canvas).
  document.querySelectorAll("details.sec").forEach((d) => d.addEventListener("toggle", () => {
    if (d.open && window.Chart) lazy[d.id]?.();
  }));
});

// ------------------------------------------------------------------ feeling -> workflow dispatch
const session = { user: null, password: null, updatedAt: null, data: null };
let dispatch = null;  // {token, repo} from dispatch.enc
const runKey = () => `endurance-coach-run:${session.user}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function encrypt(obj, password, iter = 600000) {
  const salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12));
  const material = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey({ name: "PBKDF2", salt, iterations: iter, hash: "SHA-256" },
    material, { name: "AES-GCM", length: 256 }, false, ["encrypt"]);
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, new TextEncoder().encode(JSON.stringify(obj)));
  const enc = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
  return { v: 1, kdf: "PBKDF2-SHA256", iter, salt: enc(salt), iv: enc(iv), ct: enc(ct) };
}

const gh = (path, opt = {}) => fetch(`https://api.github.com/repos/${dispatch.repo}${path}`, {
  ...opt, cache: "no-store",
  headers: { Authorization: `Bearer ${dispatch.token}`, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28" },
});

const RUN_MAX_MS = 50 * 60000;  // the workflow is killed after 45 min, so older jobs are stale
// Dashboard runs are titled "Coach · <user>[ · <request id>]"; the scheduled run ("Daily sync & coach") covers every user.
const runForMe = (run) => !/^Coach · /.test(run.display_title || "") || (run.display_title + " · ").startsWith(`Coach · ${session.user} · `);
let unloading = false;
window.addEventListener("pagehide", () => { unloading = true; });
window.addEventListener("beforeunload", () => { unloading = true; });

const loadJob = () => { try { return JSON.parse(localStorage.getItem(runKey())); } catch { return null; } };
const saveJob = (job) => localStorage.setItem(runKey(), JSON.stringify(job));
const clearJob = () => localStorage.removeItem(runKey());
const dispatchOk = () => Boolean(dispatch && dispatch.token && dispatch.repo);

// GitHub API GET with retries: a reload, flaky Wi-Fi or a GitHub hiccup must not lose the running job.
async function ghJson(path, job) {
  for (let wait = 3000; ; wait = Math.min(wait * 2, 30000)) {
    let res = null, err = null;
    try { res = await gh(path); } catch (ex) { err = ex; }
    if (unloading) throw Object.assign(new Error("page unloading"), { silent: true });
    if (res && res.ok) return res.json();
    if (res && [401, 403, 404].includes(res.status)) throw new Error(`GitHub refused the request (${res.status}). Is the DISPATCH_TOKEN still valid?`);
    if (!job) throw err || new Error(`GitHub API error ${res.status}`);
    if (Date.now() - job.sentAt > RUN_MAX_MS) throw new Error(`Lost the connection to GitHub (${err ? err.message : res.status}).`);
    $(`#${job.kind === "chat" ? "cp" : "fp"}-step`).textContent = "Connection problem – retrying…";
    await sleep(wait);
  }
}

async function setupFeel(password) {
  if (dispatch === null) {
    try {
      const r = await fetch(userUrl("dispatch.enc"), { cache: "no-store" });
      dispatch = r.ok ? await decrypt(await r.json(), password) : false;
    } catch { dispatch = false; }
  }
  const enabled = dispatchOk();
  $("#feel-text").hidden = $("#feel-send").hidden = $("#mood").hidden = !enabled;
  document.querySelectorAll("#feel .fuel").forEach((x) => { x.hidden = !enabled; });
  const link = $("#feel-link");
  const m = location.hostname.match(/^([^.]+)\.github\.io$/);
  const repo = location.pathname.split("/").filter(Boolean)[0];
  link.hidden = enabled || !(m && repo);
  if (!link.hidden) { link.href = `https://github.com/${m[1]}/${repo}/actions/workflows/daily.yml`; link.textContent = "Log feeling / sync on GitHub"; }
  $("#chat-off").hidden = enabled;
  setBusy(false);
  if (!enabled) return;
  let job = loadJob();
  if (job && Date.now() - job.sentAt > RUN_MAX_MS) { clearJob(); job = null; }
  if (!job) {  // a run started elsewhere (schedule, other tab, GitHub UI): follow it as well
    try {
      const r = await ghJson("/actions/workflows/daily.yml/runs?per_page=5");
      const run = (r.workflow_runs || []).find((x) => x.status !== "completed" && runForMe(x) && Date.now() - new Date(x.created_at).getTime() < RUN_MAX_MS);
      if (run) { job = { sentAt: new Date(run.created_at).getTime(), runId: run.id, kind: "auto" }; saveJob(job); }
    } catch (ex) { console.warn("could not check for running workflows", ex); }
  }
  if (!job && autoSyncDue(session.data)) {
    try {
      setBusy(true);
      progress(2, "Fetching your latest Garmin data…", "", "feel");
      job = await startRun({ no_ai: "true" }, { kind: "sync" });
    } catch (ex) { feelError(ex, { kind: "sync" }); return; }
  }
  if (job) runJob(job);
}

async function startRun(inputs, extra) {
  // Self-service accounts have no password secret: every run gets it sealed for the workflow only.
  if (session.data?.account?.locked && !inputs.session_enc) inputs = { ...inputs, session_enc: await seal({ user: session.user, password: session.password }) };
  const sentAt = Date.now();
  const request = Math.random().toString(36).slice(2, 10);  // run title "Coach · user · id": other runs are never mistaken for this one
  const r = await gh("/actions/workflows/daily.yml/dispatches", { method: "POST", body: JSON.stringify({ ref: "main", inputs: { ...inputs, user: session.user, request } }) });
  if (r.status !== 204) throw new Error(`GitHub refused the request (${r.status}). Is the DISPATCH_TOKEN still valid?`);
  const job = { sentAt, runId: null, request, ...extra };
  saveJob(job);
  return job;
}

$("#feel").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!dispatch || $("#feel-send").disabled) return;
  const note = $("#feel-text").value.trim();
  const mood = Number($("#mood .on")?.dataset.mood) || null;
  const food = $('#feel .fuel[data-k="food"] .on')?.dataset.v || null;
  const drink = $('#feel .fuel[data-k="drink"] .on')?.dataset.v || null;
  setBusy(true);
  progress(2, "Sending to the coach…", "", "feel");
  try {
    const inputs = note || mood || food || drink ? { note_enc: JSON.stringify(await encrypt({ note, mood, food, drink }, session.password)) } : {};
    runJob(await startRun(inputs, { kind: "feel" }));
  } catch (ex) { feelError(ex, { kind: "feel" }); }
});

$("#mood").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-mood]");
  if (!b || $("#feel-send").disabled) return;
  const on = !b.classList.contains("on");
  $("#mood").querySelectorAll("button").forEach((x) => x.classList.remove("on"));
  b.classList.toggle("on", on);
});

document.querySelectorAll("#feel .fuel").forEach((g) => g.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]");
  if (!b || $("#feel-send").disabled) return;
  const on = !b.classList.contains("on");
  g.querySelectorAll("button").forEach((x) => x.classList.remove("on"));
  b.classList.toggle("on", on);
}));

function setBusy(busy) {
  const off = busy || !dispatchOk();
  $("#feel-send").disabled = $("#feel-text").disabled = busy;
  $("#chat-send").disabled = $("#chat-text").disabled = off;
  $("#chat").classList.toggle("busy", busy);
  document.body.classList.toggle("run-busy", busy);
  $("#mood").classList.toggle("busy", busy);
  document.querySelectorAll("#feel .fuel").forEach((x) => x.classList.toggle("busy", busy));
  document.querySelectorAll(".ai-gen").forEach((x) => { x.disabled = off; });
  if ($("#account").open) acButtons();
  if (!busy) return;
  $("#feel-progress").hidden = false;
}

function progress(pct, label, cls = "", kind = "feel") {
  const p = kind === "chat" ? "cp" : "fp";
  const el = $(`#${kind === "chat" ? "chat" : "feel"}-progress`);
  el.hidden = false;
  el.className = `feel-progress ${cls}`;
  el.querySelector("i").style.width = `${Math.max(2, Math.min(100, pct)).toFixed(1)}%`;
  $(`#${p}-step`).innerHTML = label;
}

function feelError(ex, job) {
  if (ex?.silent || unloading) return;  // reload/navigation: the job stays stored and is resumed
  clearJob();
  const kind = job?.kind === "chat" ? "chat" : "feel";
  progress(100, `⚠ ${ex.message || esc(ex)}`, "err", kind);
  $(`#${kind === "chat" ? "cp" : "fp"}-time`).textContent = "";
  setBusy(false);
  if (kind === "chat") renderChat(session.data || {});
  if (job?.kind === "garmin" && session.data) render(session.data);
}

const STEP_LABELS = [[/sync garmin/i, "Syncing Garmin & asking the AI coach…"], [/commit/i, "Saving encrypted data…"],
  [/pages|artifact/i, "Building the dashboard…"], [/deploy/i, "Publishing…"]];

function runJob(job) {
  trackRun(job).catch((ex) => feelError(ex, job));
}

async function trackRun(job) {
  const kind = job.kind === "chat" ? "chat" : "feel";
  const show = (pct, label, cls = "") => progress(pct, label, cls, kind);
  setBusy(true);
  if (kind === "chat") { $("#feel-progress").hidden = true; openChat(); renderChat(session.data || {}); }
  const t0 = job.sentAt;
  const tick = setInterval(() => {
    const s = Math.round((Date.now() - t0) / 1000);
    $(`#${kind === "chat" ? "cp" : "fp"}-time`).textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }, 1000);
  try {
    while (!job.runId) {  // the dispatch API returns no id: find the run created right after sending
      if (Date.now() - t0 > 180000) throw new Error("The workflow run did not start.");
      show(4, "Waiting for GitHub to start the run…");
      const r = await ghJson("/actions/workflows/daily.yml/runs?event=workflow_dispatch&per_page=20", job);
      const title = job.request ? `Coach · ${session.user} · ${job.request}` : `Coach · ${session.user}`;
      const run = (r.workflow_runs || []).find((x) => new Date(x.created_at).getTime() >= t0 - 20000 && x.display_title === title);
      if (run) { job.runId = run.id; saveJob(job); } else await sleep(4000);
    }
    let run;
    for (;;) {
      run = await ghJson(`/actions/runs/${job.runId}`, job);
      if (run.status === "completed") break;
      const jobs = (await ghJson(`/actions/runs/${job.runId}/jobs`, job)).jobs || [];
      const [pct, label] = runProgress(run, jobs, job);
      show(pct, label);
      await sleep(8000);
    }
    if (run.conclusion !== "success") throw new Error(`The run ended with “${esc(run.conclusion)}”. <a href="${esc(run.html_url)}" target="_blank" rel="noopener">Details</a>`);
    show(97, "Loading the new results…");
    let data = null;
    for (let i = 0; i < 15; i++) {  // Pages may need a moment to serve the new store.enc
      const res = await fetch(userUrl("store.enc"), { cache: "no-store" }).catch(() => null);
      if (unloading) return;
      let d = null;
      if (res && res.ok) {
        const env = await res.json();
        for (const pw of [pendingPassword, session.password].filter(Boolean)) {
          try { d = await decrypt(env, pw); if (pw !== session.password) adoptPassword(pw); break; } catch { /* try the other one */ }
        }
      }
      const mine = job.kind === "chat" ? (d?.chat || []).some((c) => c.id === job.chatId)
        : job.kind === "garmin" ? (d?.garmin_push || {})[job.key]?.id === job.pushId
        : job.kind === "push" ? d?.push?.last?.id === job.pushId : true;
      if (d && d.updated_at !== session.updatedAt && mine) { data = d; break; }
      await sleep(10000);
    }
    if (!data) throw new Error("The run finished, but the new results are not online yet. Reload the page in a minute.");
    clearJob();
    render(data);
    setBusy(false);
    if (job.kind === "garmin") {
      const g = (data.garmin_push || {})[job.key] || {};
      if (g.error) show(100, `⚠ Could not send “${esc(g.title)}” to Garmin: ${esc(g.error)}`, "err");
      else if ((g.workout_ids || []).length > 1) { show(100, `✓ “${esc(g.title)}” + 2nd session are in your Garmin calendar as ${g.workout_ids.length} workouts on ${dayLabel(g.date)} – sync your watch to get them.`, "ok"); setTimeout(() => { $("#feel-progress").hidden = true; }, 8000); }
      else { show(100, `✓ “${esc(g.title)}” is in your Garmin calendar on ${dayLabel(g.date)} – sync your watch to get it.`, "ok"); setTimeout(() => { $("#feel-progress").hidden = true; }, 8000); }
      return;
    }
    if (job.kind === "push") {
      const l = data.push?.last || {};
      show(100, `${l.ok ? "✓" : "⚠"} ${esc(l.message || "Done")}`, l.ok ? "ok" : "err");
      if (l.ok) setTimeout(() => { $("#feel-progress").hidden = true; }, 8000);
      return;
    }
    if (kind === "chat") {
      const entry = (data.chat || []).find((c) => c.id === job.chatId);
      if (entry?.error) show(100, `⚠ The coach could not answer: ${esc(entry.error)}`, "err");
      else { show(100, "✓ The coach answered", "ok"); setTimeout(() => { $("#chat-progress").hidden = true; }, 4000); }
      return;
    }
    pendingPassword = null;
    if (job.kind === "account") { accountDone(data, job, show); return; }
    const c = data.coach || {};
    const g = data.account?.garmin;
    if (job.kind === "sync") {
      if (g?.status === "error") show(100, `⚠ ${esc(g.message)}`, "err");
      else { show(100, "✓ Garmin data updated", "ok"); setTimeout(() => { $("#feel-progress").hidden = true; }, 4000); }
      return;
    }
    if (job.kind === "settings") {
      if (job.ai && c.source === "fallback") show(100, `⚠ Settings saved, but the AI coach failed: ${esc(c.ai_error || "unknown error")} Press “Generate AI” later.`, "err");
      else { show(100, job.ai ? "✓ Settings saved – the coach replanned with them" : "✓ Settings saved – the plan uses them from the next AI update", "ok"); setTimeout(() => { $("#feel-progress").hidden = true; }, 8000); }
      return;
    }
    if (c.source === "fallback") {
      show(100, `⚠ Data updated, but the AI coach failed: ${esc(c.ai_error || c.headline || "unknown error")} The advice shown is rule-based.`, "err");
    } else {
      show(100, "✓ Coach updated", "ok");
      setTimeout(() => { $("#feel-progress").hidden = true; }, 4000);
    }
    if (job.kind === "feel") $("#feel-text").value = "";
  } finally {
    clearInterval(tick);
  }
}

function runProgress(run, jobs, job = {}) {
  if (run.status !== "in_progress" || !jobs.length) return [5, "Queued – waiting for a runner…"];
  const build = jobs.find((j) => /build/i.test(j.name)) || jobs[0];
  const deploy = jobs.find((j) => /deploy/i.test(j.name));
  if (deploy && deploy.status !== "queued") return [93, "Publishing…"];
  const steps = build.steps || [];
  const main = steps.findIndex((s) => /sync garmin/i.test(s.name));
  const cur = steps.find((s) => s.status === "in_progress") || steps.filter((s) => s.status === "completed").at(-1);
  const idx = steps.indexOf(cur);
  let label = (STEP_LABELS.find(([re]) => re.test(cur?.name || "")) || [, "Preparing…"])[1];
  if (job.kind === "chat" && /sync garmin/i.test(cur?.name || "")) label = "The coach is thinking about your question…";
  if (job.kind === "garmin" && /sync garmin/i.test(cur?.name || "")) label = "Creating the workout in Garmin Connect…";
  if (job.label && /sync garmin/i.test(cur?.name || "")) label = job.label;
  if (job.kind === "sync" && /sync garmin/i.test(cur?.name || "")) label = "Fetching your latest Garmin data…";
  if (main < 0 || idx < main) return [6 + 9 * (Math.max(idx, 0) / Math.max(main, 1)), label];
  if (idx === main && cur.status === "in_progress") {
    const secs = (Date.now() - new Date(cur.started_at).getTime()) / 1000;
    return [15 + 65 * (1 - Math.exp(-secs / 200)), label];  // AI time varies: approach 80 % asymptotically
  }
  return [80 + 12 * ((idx - main) / Math.max(steps.length - 1 - main, 1)), label];
}

// ------------------------------------------------------------------ render
function render(data) {
  const s = data.summary || {};
  const coach = data.coach || {};
  const daily = data.daily || {};
  const acts = Object.values(data.activities || {}).sort((a, b) => (b.start || "").localeCompare(a.start || ""));
  aiKind = coach.source === "fallback" ? "script" : "ai";
  if (aiKind === "ai") SOURCES.ai[1] = `AI: generated by the AI coach (${coach.source || "model"}) from your data.`;
  $("#updated").textContent = `${new Date(data.updated_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })} · ${coach.source === "fallback" ? "rule-based" : coach.source || "–"}`;
  $("#legend").innerHTML = `<span class="muted">Source</span>${src("garmin")}${src("ai", { raw: true })}${src("script")}`;
  // Each panel renders independently so one bad value cannot blank the rest of the dashboard.
  const safe = (name, fn) => { try { fn(); } catch (err) { console.error(`render ${name} failed`, err); } };
  session.updatedAt = data.updated_at;
  session.data = data;
  const todayMood = (data.mood || {})[s.today];
  if (todayMood && !$("#mood .on")) $(`#mood [data-mood="${todayMood}"]`)?.classList.add("on");
  const todayFuel = (data.fuel || {})[s.today] || {};
  ["food", "drink"].forEach((k) => {
    const g = $(`#feel .fuel[data-k="${k}"]`);
    if (todayFuel[k] && g && !g.querySelector(".on")) g.querySelector(`[data-v="${todayFuel[k]}"]`)?.classList.add("on");
  });
  safe("illness", () => renderIllness(s.illness));
  safe("injury", () => renderInjury(s.injury));
  safe("predictor", () => renderPredictor(s.predictor));
  safe("projection", () => renderProjection(s.projection));
  safe("swim", () => renderSwim(s.swim));
  safe("bricks", () => renderBricks(s.bricks));
  safe("adherence", () => renderAdherence(s.adherence, s.today));
  safe("zones", () => renderZones(s.zones));
  safe("focus", () => renderFocus(coach));
  safe("feedback", () => renderFeedback(coach.feedback));
  safe("ai warning", () => renderAiWarn(coach, data.ai_failure));
  safe("chat", () => renderChat(data));
  safe("section summaries", () => renderSummaries(s, coach, acts, data.mood || {}, data.fuel || {}));
  safe("spotlight", () => renderSpotlight(s.events || [], coach.race_outlook || [], s.today));
  safe("coach", () => renderCoach(coach));
  safe("form", () => renderForm(s, coach));
  safe("plan", () => renderPlan(coach.plan || []));
  safe("kpis", () => renderKpis(s, daily, data));
  safe("calendar", () => renderCalendar(acts, [coach.today, ...(coach.plan || [])].filter(Boolean), s.today));
  safe("patterns", () => renderPatterns(coach.patterns || [], s.patterns || {}));
  safe("outlook", () => renderOutlook(coach.race_outlook || [], s.events || [], data.race_predictions || {}));
  safe("tips", () => renderTips(coach.health_tips || []));
  safe("activities", () => renderActivities(acts));
  safe("history", () => renderHistory(data.coach_history || {}));
  hydrateInfo();
  hydrateSrc();
  const trend = () => safe("outlook trend", () => renderOutlookTrend(data));
  $("#ol-more")?.addEventListener("toggle", (e) => { if (e.target.open && window.Chart) trend(); });
  lazy["sec-coach"] = () => safe("form chart", () => renderFormChart(s));
  lazy["sec-data"] = () => safe("charts", () => renderCharts(s, daily, data));
  lazy["sec-event"] = () => { safe("projection chart", () => renderProjectionChart(s)); safe("predictor charts", () => renderPredictorCharts(s.predictor)); safe("prediction trend", () => renderPredTrend(data)); safe("season chart", () => renderSeason(s.season)); if ($("#ol-more")?.open) trend(); };
  const draw = () => Object.entries(lazy).forEach(([id, fn]) => $(`#${id}`)?.open && fn());
  window.Chart ? draw() : window.addEventListener("load", draw);
}

const lazy = {};

function renderSummaries(s, coach, acts, moods, fuel = {}) {
  const r = coach.readiness || {};
  const pill = (t, cls = "") => `<span class="sx ${cls}">${t}</span>`;
  $("#x-coach").innerHTML = pill(`${r.score ?? "–"}`, `st-${esc(r.status || "")}`) + `<span class="sx-t">${esc(coach.headline || "")}</span>`
    + (s.form ? pill(`form · ${esc((FORM_META[s.form.state] || [s.form.state])[0])}`, `fm-${esc(s.form.state)}`) : "")
    + (coach.today ? pill(`${esc(coach.today.sport)} · ${fmtMin(coach.today.duration_min)}`) : "")
    + (s.adherence?.rate != null ? pill(`plan done <b>${s.adherence.rate}%</b>`, s.adherence.rate >= 80 ? "ad-good" : s.adherence.rate >= 60 ? "ad-warn" : "ad-bad") : "")
    + (s.illness && s.illness.level !== "low" ? pill(`🤒 illness signs · ${esc(s.illness.level)}`, "ad-bad") : "")
    + (s.injury && s.injury.level !== "low" ? pill(`🦵 injury risk · ${s.injury.level === "high" ? "high" : "raised"}`, s.injury.level === "high" ? "ad-bad" : "ad-warn") : "");
  const pats = coach.patterns || [], tips = coach.health_tips || [];
  $("#x-health").innerHTML = pill(`${pats.length} patterns`) + pill(`${tips.length} tips`) + `<span class="sx-t">${esc(pats[0]?.finding || tips[0]?.tip || "")}</span>`;
  const outlook = coach.race_outlook || [];
  $("#x-event").innerHTML = (s.events || []).filter((e) => e.days_out >= 0).map((e) => {
    const o = outlook.find((x) => String(x.event || "").toLowerCase().slice(0, 6) === e.name.toLowerCase().slice(0, 6));
    const pr = (s.predictor || []).find((x) => x.event === e.name);
    return pill(`${esc(e.name)} · <b>${e.days_out} d</b> · ${esc((PHASE_META[e.phase] || [e.phase])[0])}${pr ? ` · ⏱ ${esc(pr.predicted)}` : ""}${o ? ` · ${esc(o.on_track)}` : ""}`);
  }).join("");
  const m = s.recovery?.metrics || {}, f = s.fitness?.current || {};
  const mood7 = lastDays({}, 7, s.today).map((x) => moods[x.date]).filter((v) => v != null);
  const moodAvg = mood7.length ? mood7.reduce((a, b) => a + b, 0) / mood7.length : null;
  const right7 = (k) => { const v = lastDays({}, 7, s.today).map((x) => fuel[x.date]?.[k]).filter((x) => FUEL_META[x]); return v.length ? `${v.filter((x) => x === "right").length}/${v.length}` : null; };
  $("#x-data").innerHTML = [["HRV", m.hrv?.d7, "ms"], ["RHR", m.rhr?.d7, ""], ["Sleep", m.sleep_h?.d7, "h", 1], ["CTL", f.ctl, ""], ["TSB", f.tsb, ""], ["Mood", moodAvg, MOOD_EMOJI[Math.round(moodAvg)] || "", 1], ["Ate right", right7("food"), "days"], ["Drank right", right7("drink"), "days"]]
    .filter(([, v]) => v != null).map(([k, v, u, d]) => pill(`${k} <b>${typeof v === "string" ? v : num(v, d || 0)}</b>${u ? " " + u : ""}`)).join("");
  const wk = (s.weekly_volume || []).at(-1) || {};
  const last = acts[0];
  $("#x-acts").innerHTML = pill(`this week <b>${num(wk.total_hours, 1)} h</b>`)
    + (last ? `<span class="sx-t">last: ${esc(last.name)} · ${dayLabel(last.date)} · ${fmtMin(last.duration_min)}</span>` : "");
}

// ------------------------------------------------------------------ event spotlight
const PHASE_META = {
  base: ["Base", "#2f6fdb"], build: ["Build", "#4cc2ff"], "race-specific / peak": ["Peak", "#ff8a3d"],
  taper: ["Taper", "#f0b445"], race: ["Race", "#ff4d4d"], "post-race recovery": ["Recovery", "#2fa866"],
};
const addDays = (iso, n) => { const d = new Date(iso + "T12:00:00"); d.setDate(d.getDate() + n); return isoDay(d); };
const daysBetween = (a, b) => Math.round((new Date(b + "T12:00:00") - new Date(a + "T12:00:00")) / 864e5);

function renderSpotlight(events, outlook, todayIso) {
  const today = todayIso || isoDay(new Date());
  const list = events.filter((e) => e.days_out >= -14 && e.phase_timeline && (e.priority || "A") === "A");
  const el = $("#spotlight");
  el.hidden = !list.length;
  const norm = (x) => String(x || "").toLowerCase().replace(/[^a-z0-9]/g, "");
  el.innerHTML = list.map((e) => {
    const tl = e.phase_timeline;
    // window: 8 weeks of base before the build (or 2 weeks before today, if earlier) until end of recovery
    const buildStart = tl.find((p) => p.phase === "build").start;
    const start = [addDays(today, -14), addDays(buildStart, -56)].sort()[0];
    const end = tl.at(-1).end, total = daysBetween(start, end);
    const pos = (d) => Math.max(0, Math.min(100, (daysBetween(start, d) / total) * 100));
    const segs = tl.map((p) => {
      const [label, col] = PHASE_META[p.phase] || [p.phase, "#56616d"];
      const a = pos(p.start || start), b = pos(p.end), cur = p.phase === e.phase;
      return `<div class="sp-seg${cur ? " cur" : ""}" style="left:${a}%;width:${Math.max(b - a, 0.6)}%;--c:${col}" title="${esc(label)}: ${p.start ? dateLabel(p.start) : "…"} – ${dateLabel(p.end)}"><span>${b - a > 7 ? esc(label) : ""}</span></div>`;
    }).join("");
    const g = e.phase_guide || {};
    const key = norm(e.name);
    const ai = outlook.find((o) => { const k = norm(o.event); return k && (k.includes(key.slice(0, 8)) || key.includes(k.slice(0, 8))); });
    const aiFocus = ai?.phase_focus || [];
    const [pl, pc] = PHASE_META[e.phase] || [e.phase, "#56616d"];
    const nx = e.next_phase;
    const tag = ai ? `<span class="tag ${ai.on_track === "behind" ? "bad" : ai.on_track === "too early to tell" ? "" : "good"}">${esc(ai.on_track)}</span>` : "";
    const ul = (items) => `<ul class="sp-f">${items.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>`;
    return `<article class="panel sp" style="--pc:${pc}">
      <div class="sp-head">
        <div class="sp-cd"><b>${e.days_out >= 0 ? e.days_out : "✓"}</b><span>${e.days_out >= 0 ? "days" : "done"}</span></div>
        <div class="sp-t">
          <div class="sp-n">${esc(e.name)} ${tag}</div>
          <div class="small muted">${dateLabel(e.date)} · ${e.days_out >= 0 ? `${e.weeks_out} weeks` : "past"}${e.goal_time ? ` · goal <b>${esc(e.goal_time)}</b>` : ""}${e.goal_pace_per_km ? ` (${esc(e.goal_pace_per_km)}/km)` : ""}${ai?.projected ? ` · race-day projection <b>${esc(ai.projected)}</b>` : ""}</div>
        </div>
        <div class="sp-ph"><span class="muted">Phase ${info("phase")}</span><b>${esc(pl)}</b>${nx ? `<span class="small muted">${esc((PHASE_META[nx.phase] || [nx.phase])[0])} in ${nx.days} d</span>` : ""}</div>
      </div>
      <div class="sp-bar">${segs}<i class="sp-now" style="left:${pos(today)}%" title="Today"></i></div>
      <div class="sp-x"><span>${dateLabel(start)}</span><span class="sp-tl" style="left:${pos(today)}%">▲ today</span><span>${dateLabel(end)}</span></div>
      <div class="sp-body">
        <div><div class="ph">Why this phase ${src("script", { mini: true })}</div>
          <div class="sp-goal">${esc(g.goal || "")}</div><div class="small">${esc(g.benefit || "")}</div></div>
        <div><div class="ph">Focus beyond pace &amp; HR ${src(aiFocus.length ? "ai" : "script", { mini: true })}</div>
          ${ul(aiFocus.length ? aiFocus : g.focus || [])}
          ${aiFocus.length && g.focus?.length ? `<details class="sp-more"><summary>General ${esc(pl.toLowerCase())}-phase checklist ${src("script", { mini: true })}</summary>${ul(g.focus)}</details>` : ""}
        </div>
      </div>
    </article>`;
  }).join("");
}

// Optional second, independent session on the same day (e.g. strength after the run)
function secondHtml(w) {
  const s = w?.second;
  if (!s) return "";
  return `<div class="w-2nd"><div class="w-2nd-h"><span class="muted">2nd session ·</span> <span class="tag s-${esc(s.sport)}">${esc(s.sport)}</span>
    <b>${esc(s.title)}</b> <span class="muted">${fmtMin(s.duration_min)} · ${esc(s.intensity)}</span></div>
    ${s.structure ? `<pre class="w-struct">${esc(s.structure)}</pre>` : ""}</div>`;
}
const durLabel = (w) => (w.second ? `${fmtMin(w.duration_min)} + ${fmtMin(w.second.duration_min)}` : w.duration_min ? fmtMin(w.duration_min) : "");

function workoutMeta(w) {
  return `<div class="w-meta"><span class="tag s-${esc(w.sport)}">${esc(w.sport)}</span><span class="tag i-${esc(w.intensity)}">${esc(w.intensity)}</span><span class="muted">${fmtMin(w.duration_min)} · ${dayLabel(w.date)}</span></div>`;
}

function renderFocus(c) {
  const f = c.today_focus;
  const el = $("#focus");
  el.hidden = !f;
  if (!f) return;
  el.innerHTML = `
    <div class="f-main">
      <div class="f-k">Today's #1 priority ${src("ai")}</div>
      <div class="f-t">${esc(f.title)}</div>
      <div class="f-w">${esc(f.why)}</div>
    </div>
    <ol class="f-a">${(f.actions || []).map((a) => `<li>${esc(a)}</li>`).join("")}</ol>`;
}

const FEEDBACK_META = {
  strong: ["💪", "Strong", "var(--green)"], good: ["✅", "Good", "var(--green)"], mixed: ["➖", "Mixed", "var(--amber)"],
  too_hard: ["🔥", "Too hard", "var(--red)"], too_easy: ["🐢", "Too easy", "var(--amber)"], unplanned: ["➕", "Unplanned", "var(--accent)"],
};

function renderFeedback(f) {
  const el = $("#feedback-card");
  el.hidden = !f;
  if (!f) return;
  const [icon, label, col] = FEEDBACK_META[f.rating] || ["💬", f.rating || "", "var(--accent)"];
  el.style.setProperty("--fbc", col);
  el.hidden = !(f.comment || f.well_done || f.to_improve || f.technique_good || f.technique_watch);
  if (el.hidden) return;
  const sc = f.execution_score;
  const scCol = sc >= 8 ? "var(--green)" : sc >= 5 ? "var(--amber)" : "var(--red)";
  el.innerHTML = `
    <h2>Feedback on your last session ${src("ai")}</h2>
    <div class="fb-head"><span class="fb-ic">${icon}</span><b>${esc(f.about)}</b><span class="fb-r">${esc(label)}</span>
      ${sc ? `<span class="fb-sc" style="--scc:${scCol}" title="Execution quality vs the plan: duration, zones, structure, pacing">Execution <b>${sc}</b>/10</span>` : ""}</div>
    ${f.comment ? `<p class="fb-c">${esc(f.comment)}</p>` : ""}
    ${f.well_done ? `<div class="fb-l fb-good"><span>✓ Done well</span><p>${esc(f.well_done)}</p></div>` : ""}
    ${f.to_improve ? `<div class="fb-l fb-imp"><span>↗ To improve</span><p>${esc(f.to_improve)}</p></div>` : ""}
    ${f.technique_good || f.technique_watch ? `<div class="fb-l fb-tech"><span>⚙ Technique ${info("technique")}</span><div>
      ${f.technique_good ? `<p class="fb-tg">✓ ${esc(f.technique_good)}</p>` : ""}
      ${f.technique_watch ? `<p class="fb-tw">⚠ ${esc(f.technique_watch)}</p>` : ""}</div></div>` : ""}
    ${f.takeaway ? `<div class="fb-t"><span class="muted">Takeaway ·</span> ${esc(f.takeaway)}</div>` : ""}`;
}

function renderCoach(c) {
  const r = c.readiness || {};
  $("#coach-card").innerHTML = `
    <h2>Coach ${info("coach")} ${src("ai")}</h2>
    <div class="coach-head">
      <div class="gauge" style="--pct:${r.score ?? 0};--col:${statusColor[r.status] || COLORS.amber}"><span>${r.score ?? "–"}</span></div>
      <div><div class="headline">${esc(c.headline)}</div><div class="small">${esc(r.summary)}</div></div>
    </div>
    ${c.weekly_focus ? `<div class="focus"><span class="muted">Week focus ·</span> ${esc(c.weekly_focus)}</div>` : ""}
    ${(c.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("")}`;
  const w = c.today, alt = c.today_alternative;
  const altHtml = alt ? `
    <details class="alt"${w?.sport === "rest" ? "" : " open"}>
      <summary><span class="muted">Alternative ·</span> <span class="tag s-${esc(alt.sport)}">${esc(alt.sport)}</span> <b>${esc(alt.title)}</b> <span class="muted">${fmtMin(alt.duration_min)} · ${esc(alt.intensity)}</span></summary>
      <pre class="w-struct">${esc(alt.structure)}</pre>${secondHtml(alt)}<div class="small">${esc(alt.purpose)}</div>${gBtn(alt)}
    </details>` : "";
  $("#today-card").innerHTML = w ? `
    <h2>Today ${src("ai")}</h2>${workoutMeta(w)}
    <div class="w-title">${esc(w.title)}</div>
    <pre class="w-struct">${esc(w.structure)}</pre>${secondHtml(w)}
    <div class="small">${esc(w.purpose)}</div>${gBtn(w)}${altHtml}` : `<h2>Today ${src("ai")}</h2><p class='muted'>–</p>`;
}

function renderPlan(plan) {
  $("#plan").innerHTML = plan.length ? plan.map((w) => `
    <details>
      <summary>
        <span class="muted">${dayLabel(w.date)}</span>
        <span class="tag s-${esc(w.sport)}">${esc(w.sport)}</span>
        <span class="t">${esc(w.title)}${w.second ? ` <span class="muted">+</span> <span class="tag s-${esc(w.second.sport)}">${esc(w.second.sport)}</span>` : ""}</span>
        <span class="dur">${durLabel(w)}</span>
        <span class="int i-${esc(w.intensity)}">${esc(w.intensity)}</span>
      </summary>
      <div class="body"><pre class="w-struct">${esc(w.structure)}</pre>${secondHtml(w)}<div class="small">${esc(w.purpose)}</div>${gBtn(w)}</div>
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

function kpi({ label, term, source = "garmin", value, unit = "", sub = "", cls = "", subCls = "", values = [], dates = [], digits = 0, color }) {
  return `<div class="kpi">
    <div class="l"><span>${label}</span>${info(term)}${src(source, { mini: true })}</div>
    <div class="v ${cls}">${value ?? "–"}${unit ? `<small>${unit}</small>` : ""}</div>
    <div class="s ${subCls}">${sub || "&nbsp;"}</div>
    ${spark(values, color, { dates, digits, unit })}
  </div>`;
}

function renderKpis(s, daily, data) {
  const d28 = lastDays(daily, 28, s.today);
  const d28dates = d28.map((x) => dayLabel(x.date) + " " + dateLabel(x.date));
  const m = s.recovery?.metrics || {};
  const series = (s.fitness?.series || []).slice(-42);
  const sDates = series.map((x) => dayLabel(x.date) + " " + dateLabel(x.date));
  const f = s.fitness?.current || {};
  const weeks = s.weekly_volume || [];
  const wDates = weeks.map((w) => `wk ${dateLabel(w.week)}`);
  const thisW = weeks.at(-1) || {}, lastW = weeks.at(-2) || {};
  const acwr = f.ctl ? f.atl / f.ctl : null;
  const col = (k) => d28.map((x) => x[k] ?? null);
  const d90 = lastDays(daily, 90, s.today);

  const [hrvSub, hrvCls] = delta(m.hrv?.d7, m.hrv?.d28, true);
  const [rhrSub, rhrCls] = delta(m.rhr?.d7, m.rhr?.d28, false);
  const [slSub, slCls] = delta(m.sleep_h?.d7, m.sleep_h?.d28, true);
  const [stSub, stCls] = delta(m.stress_avg?.d7, m.stress_avg?.d28, false, 0);
  const [bbSub, bbCls] = delta(m.bb_high?.d7, m.bb_high?.d28, true, 0);
  const readiness = latest(d28, "readiness");
  const hrvStatus = latest(d28, "hrv_status");
  const weight = latest(lastDays(daily, 60, s.today), "weight_kg");

  const tiles = [
    { label: "Readiness", term: "readiness", value: readiness, sub: humanize(latest(d28, "readiness_feedback")) || "Garmin", values: col("readiness"), dates: d28dates, color: COLORS.green,
      cls: readiness == null ? "" : readiness >= 60 ? "good" : readiness >= 35 ? "warn-c" : "bad" },
    { label: "HRV 7d", term: "hrv", value: num(m.hrv?.d7), unit: "ms", sub: `${hrvSub} ${hrvStatus ? "· " + humanize(hrvStatus) : ""}`, subCls: hrvCls, values: col("hrv"), dates: d28dates, color: COLORS.swim },
    { label: "Resting HR 7d", term: "rhr", value: num(m.rhr?.d7), unit: "bpm", sub: rhrSub, subCls: rhrCls, values: col("rhr"), dates: d28dates, color: COLORS.red },
    { label: "Sleep 7d", term: "sleep", value: num(m.sleep_h?.d7, 1), unit: "h", sub: `${slSub} · score ${num(m.sleep_score?.d7)}`, subCls: slCls, values: col("sleep_h"), dates: d28dates, digits: 1, color: "#8f7bff" },
    { label: "Body battery max", term: "bodyBattery", value: num(m.bb_high?.d7), sub: bbSub, subCls: bbCls, values: col("bb_high"), dates: d28dates, color: COLORS.green },
    { label: "Stress avg", term: "stress", value: num(m.stress_avg?.d7), sub: stSub, subCls: stCls, values: col("stress_avg"), dates: d28dates, color: COLORS.amber },
    { label: "Fitness CTL", term: "ctl", source: "script", value: num(f.ctl), sub: `fatigue ATL ${num(f.atl)} ${info("atl")}`, values: series.map((x) => x.ctl), dates: sDates, color: COLORS.bike },
    { label: "Form TSB", term: "tsb", source: "script", value: num(f.tsb), sub: f.tsb < -25 ? "overreaching" : f.tsb < -10 ? "productive" : f.tsb > 5 ? "fresh" : "neutral",
      cls: f.tsb < -25 ? "bad" : f.tsb > 5 ? "good" : "", values: series.map((x) => x.tsb), dates: sDates, color: COLORS.green },
    { label: "Load ratio", term: "acwr", source: "script", value: acwr == null ? "–" : acwr.toFixed(2), sub: "ATL / CTL · sweet spot 0.8–1.3", digits: 2,
      cls: acwr == null ? "" : acwr > 1.5 ? "bad" : acwr > 1.3 ? "warn-c" : acwr >= 0.8 ? "good" : "", values: series.map((x) => (x.ctl ? x.atl / x.ctl : null)), dates: sDates, color: COLORS.amber },
    { label: "This week", value: num(thisW.total_hours, 1), unit: "h", sub: `last week ${num(lastW.total_hours, 1)} h`, values: weeks.map((w) => w.total_hours), dates: wDates, digits: 1, color: COLORS.bike },
    { label: "Run this week", value: num(thisW.run?.km, 0), unit: "km", sub: `last ${num(lastW.run?.km, 0)} · bike ${num(thisW.bike?.km, 0)} · swim ${num(thisW.swim?.km, 1)}`, values: weeks.map((w) => w.run?.km), dates: wDates, color: COLORS.run },
    { label: "VO₂max", term: "vo2max", value: s.latest_vo2max?.run ?? "–", sub: `bike ${s.latest_vo2max?.bike ?? "–"}${weight ? ` · ${weight} kg` : ""}`, values: d90.map((x) => x.vo2max_run ?? null),
      dates: d90.map((x) => dateLabel(x.date)), digits: 1, color: COLORS.run },
  ];
  $("#kpis").innerHTML = tiles.map(kpi).join("");
}

// ------------------------------------------------------------------ calendar
const CAL_WEEKS = 10;
const isoDay = (d) => d.toLocaleDateString("sv-SE");

function renderCalendar(acts, planned, todayIso) {
  const today = new Date((todayIso || isoDay(new Date())) + "T12:00:00");
  const start = new Date(today);
  start.setDate(today.getDate() - ((today.getDay() + 6) % 7) - 7 * (CAL_WEEKS - 1));
  const byDay = {};
  acts.forEach((a) => (byDay[a.date] ||= []).push(a));
  const planByDay = {};
  planned.forEach((w) => { if (w.sport !== "rest") (planByDay[w.date] ||= []).push(w); });
  const tIso = isoDay(today);
  const chip = (a) => {
    const km = a.distance_km ? ` · ${a.distance_km.toFixed(a.sport === "swim" ? 1 : 0)}k` : "";
    const tip = [a.name, fmtMin(a.duration_min), a.distance_km ? `${a.distance_km} km` : "", a.training_load != null ? `load ${Math.round(a.training_load)}` : "", a.avg_hr ? `${a.avg_hr} bpm` : ""].filter(Boolean).join(" · ");
    return `<div class="ca" style="--c:${COLORS[a.sport] || COLORS.other}" title="${esc(tip)}">${fmtMin(a.duration_min)}${km}</div>`;
  };
  const planChip = (w) => `<div class="ca plan-c" style="--c:${COLORS[w.sport] || COLORS.other}" title="Planned (${aiKind === "ai" ? "AI" : "script"}): ${esc(w.title)} · ${fmtMin(w.duration_min)} · ${esc(w.intensity)}">${fmtMin(w.duration_min)} ${esc(w.intensity)}</div>`;

  let html = `<div class="cal-h">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => `<div>${d}</div>`).join("")}<div>Week</div></div>`;
  for (let w = 0; w < CAL_WEEKS; w++) {
    let hours = 0, load = 0, runKm = 0, cells = "";
    for (let i = 0; i < 7; i++) {
      const d = new Date(start); d.setDate(start.getDate() + w * 7 + i);
      const iso = isoDay(d);
      const list = byDay[iso] || [];
      const dayLoad = list.reduce((a, x) => a + (x.training_load || 0), 0);
      hours += list.reduce((a, x) => a + (x.duration_min || 0), 0) / 60;
      load += dayLoad;
      runKm += list.filter((x) => x.sport === "run").reduce((a, x) => a + (x.distance_km || 0), 0);
      const future = iso > tIso;
      const label = d.getDate() === 1 || (w === 0 && i === 0) ? `${d.getDate()} ${d.toLocaleDateString(undefined, { month: "short" })}` : d.getDate();
      cells += `<div class="cd${iso === tIso ? " today" : ""}${future ? " future" : ""}" style="--ld:${Math.min(0.35, dayLoad / 500).toFixed(3)}">
        <div class="cn"><span>${label}</span>${dayLoad ? `<span class="cl">${Math.round(dayLoad)}</span>` : ""}</div>
        ${list.map(chip).join("")}${iso >= tIso && !list.length ? (planByDay[iso] || []).map(planChip).join("") : ""}</div>`;
    }
    html += `<div class="cal-r">${cells}<div class="cw"><b>${hours.toFixed(1)}h</b><span>load ${Math.round(load)}</span><span>run ${runKm.toFixed(0)} km</span></div></div>`;
  }
  $("#calendar").innerHTML = html;
}

// ------------------------------------------------------------------ patterns
const PATTERN_ROWS = [  // key, label, digits, higher is better, notable deviation
  ["sleep_h", "Sleep h", 1, true, 0.5], ["sleep_score", "Sleep score", 0, true, 6], ["hrv", "HRV ms", 0, true, 4],
  ["rhr", "Resting HR", 0, false, 2.5], ["stress_avg", "Stress", 0, false, 6], ["bb_high", "Body batt.", 0, true, 8],
];
const bedMin = (t) => { if (!t) return null; const [h, m] = t.split(":").map(Number); return ((h + 12) % 24) * 60 + m; };
const stressColor = (v) => v == null ? "transparent" : v <= 25 ? "#2f6fdb" : v <= 50 ? "#f0b445" : v <= 75 ? "#ff8a3d" : "#ff4d4d";

function renderPatterns(aiPatterns, p) {
  const findings = aiPatterns.map((x) => `
    <div class="pt"><span class="tag">${esc(x.area)}</span><div><div>${esc(x.finding)}</div><div class="small">${esc(x.suggestion)}</div></div></div>`).join("")
    || "<div class='small'>No clear recurring patterns yet.</div>";
  const wd = p.weekday || {}, ov = p.overall || {};
  const days = p.weekdays || ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const cell = (v, base, digits, hib, thr) => {
    if (v == null) return `<td class="num muted">–</td>`;
    const dev = base == null ? 0 : (hib ? v - base : base - v);
    const cls = dev <= -thr ? "pbad" : dev >= thr ? "pgood" : "";
    return `<td class="num ${cls}">${Number(v).toFixed(digits)}</td>`;
  };
  const rows = PATTERN_ROWS.filter(([k]) => (wd[k] || []).some((v) => v != null)).map(([k, label, dg, hib, thr]) =>
    `<tr><th>${label}</th>${(wd[k] || []).map((v) => cell(v, ov[k], dg, hib, thr)).join("")}<td class="num muted">${ov[k] == null ? "–" : Number(ov[k]).toFixed(dg)}</td></tr>`).join("");
  const bed = (wd.bedtime || []).some(Boolean) ? `<tr><th>Bedtime</th>${wd.bedtime.map((t) => {
    const late = t && ov.bedtime ? bedMin(t) - bedMin(ov.bedtime) : 0;
    return `<td class="num ${late >= 30 ? "pbad" : late <= -30 ? "pgood" : ""}">${t || "–"}</td>`;
  }).join("")}<td class="num muted">${ov.bedtime || "–"}</td></tr>` : "";
  const sh = p.stress_by_hour || [];
  const strip = p.stress_hour_days ? `
    <div class="ph">Stress by hour of day <span class="hint">${p.stress_hour_days} days</span> ${info("stress")}</div>
    <div class="hours">${sh.map((v, h) => `<div style="background:${stressColor(v)};opacity:${v == null ? 1 : 0.35 + Math.min(v, 80) / 120}" title="${String(h).padStart(2, "0")}:00-${String(h + 1).padStart(2, "0")}:00 · ${v == null ? "no data" : "avg stress " + Math.round(v)}"></div>`).join("")}</div>
    <div class="hours-x"><span>0</span><span>6</span><span>12</span><span>18</span><span>24</span></div>`
    : `<div class="small ph">Stress by hour of day: collected from the next Garmin sync on.</div>`;
  $("#patterns").innerHTML = `
    <div class="ph">Findings ${src("ai")}</div>${findings}
    <div class="ph">Weekday averages <span class="hint">last ${p.days || 56} d · sleep = night before</span> ${src("script")}</div>
    <div class="table-wrap"><table class="wd"><thead><tr><th></th>${days.map((d) => `<th class="num">${d}</th>`).join("")}<th class="num">Ø</th></tr></thead><tbody>${rows}${bed}</tbody></table></div>
    ${strip}`;
}

// ------------------------------------------------------------------ side panels
function renderOutlook(items, events, preds) {
  const marathon = events.find((e) => e.distance === "marathon" && e.days_out >= 0);
  const goal = parseHms(marathon?.goal_time);
  const gap = goal && preds.marathon_s ? preds.marathon_s - goal : null;
  const predHtml = preds.marathon_s ? `
    <div class="pred-h muted">If you raced today · Garmin prediction ${info("racePred")} ${src("garmin", { mini: true })}</div>
    <div class="pred">
      <div><b>${fmtSec(preds["5k_s"])}</b><span>5k</span></div>
      <div><b>${fmtSec(preds["10k_s"])}</b><span>10k</span></div>
      <div><b>${fmtSec(preds.half_s)}</b><span>Half</span></div>
      <div><b class="${gap == null ? "" : gap <= 0 ? "good" : "bad"}">${fmtSec(preds.marathon_s)}</b><span>Marathon${gap != null ? ` ${gap <= 0 ? "−" : "+"}${fmtSec(Math.abs(gap))} vs goal` : ""}</span></div>
    </div>
    <div class="small muted">Current fitness, not a race-day forecast – fitness still builds until race day.</div>` : "";
  $("#outlook").innerHTML = (items.map((o) => `
    <div class="ol">
      <div class="ol-head"><span>${esc(o.event)}</span><span class="tag ${o.on_track === "behind" ? "bad" : o.on_track === "too early to tell" ? "" : "good"}">${esc(o.on_track)}</span></div>
      ${o.projected ? `<div class="ol-proj"><span class="muted">Race-day projection</span> <b>${esc(o.projected)}</b> ${src("script", { mini: true })}</div>` : ""}
      <div class="small">${esc(o.assessment)}</div>
      <div class="small"><span class="muted">Focus ·</span> ${esc(o.key_focus)}</div>
    </div>`).join("") || "<div class='small'>AI race assessment appears once the coach is enabled.</div>") + predHtml + `
    <div class="ph">Garmin "race today" predictions · last 120 days ${info("racePred")} ${src("garmin", { mini: true })}</div>
    <div class="chart sm"><canvas id="chart-pred"></canvas></div>
    <details class="ol-more" id="ol-more">
      <summary>More outlook trends · fitness drivers &amp; AI verdicts</summary>
      <div class="ph">Fitness drivers <span class="hint">VO₂max · CTL</span> ${src("garmin", { mini: true })}${src("script", { mini: true })}</div>
      <div class="chart sm"><canvas id="chart-drivers"></canvas></div>
      <div class="ph">AI verdict per day ${src("ai", { mini: true, raw: true })}</div>
      <div id="ontrack" class="ontrack"></div>
    </details>`;
}

const OT_COLORS = { ahead: COLORS.green, "on track": "#2fa866", behind: COLORS.red, "too early to tell": "#56616d" };

function renderPredTrend(data) {
  const s = data.summary || {};
  const days = lastDays({}, 120, s.today).map((x) => x.date);
  const labels = days.map(dateLabel);
  const ph = data.race_prediction_history || {};
  const marathon = (s.events || []).find((e) => e.distance === "marathon" && e.days_out >= 0);
  const goal = parseHms(marathon?.goal_time);
  const pick = (k) => days.map((d) => ph[d]?.[k] ?? null);
  const timeTicks = { callback: (v) => fmtSec(v) };
  chart("chart-pred", {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Marathon", data: pick("marathon_s"), borderColor: COLORS.run, spanGaps: true, tension: .3, yAxisID: "y" },
        ...(goal ? [{ label: `Goal ${marathon.goal_time}`, data: days.map(() => goal), borderColor: COLORS.green, borderDash: [4, 3], borderWidth: 1.2, yAxisID: "y", noLabel: true }] : []),
        { label: "Half", data: pick("half_s"), borderColor: COLORS.bike, spanGaps: true, tension: .3, yAxisID: "y1" },
      ],
    },
    options: {
      scales: { x: { ticks }, y: { ticks: { ...timeTicks, stepSize: 300 } }, y1: { position: "right", grid: { display: false }, ticks: { ...timeTicks, stepSize: 180 } } },
      plugins: { valueLabels: { fmt: (v) => fmtSec(v) }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtSec(c.parsed.y)}${c.dataset.label === "Marathon" && goal ? ` (${c.parsed.y > goal ? "+" : "−"}${fmtSec(Math.abs(c.parsed.y - goal))} vs goal)` : ""}` } } },
    },
  });
}

function renderOutlookTrend(data) {
  const s = data.summary || {};
  const days = lastDays({}, 120, s.today).map((x) => x.date);
  const labels = days.map(dateLabel);
  const daily = data.daily || {};
  const fit = Object.fromEntries((s.fitness?.series || []).map((x) => [x.date, x]));
  chart("chart-drivers", {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "VO₂max run", data: days.map((d) => daily[d]?.vo2max_run ?? null), borderColor: COLORS.run, spanGaps: true, yAxisID: "y" },
        { label: "VO₂max bike", data: days.map((d) => daily[d]?.vo2max_bike ?? null), borderColor: COLORS.bike, spanGaps: true, yAxisID: "y" },
        { label: "CTL", data: days.map((d) => fit[d]?.ctl ?? null), borderColor: COLORS.green, borderDash: [3, 3], spanGaps: true, tension: .3, yAxisID: "y1" },
      ],
    },
    options: { scales: { x: { ticks }, y: {}, y1: { position: "right", grid: { display: false } } } },
  });

  const oh = data.outlook_history || {};
  const events = [...new Set(days.flatMap((d) => (oh[d] || []).map((o) => o.event)))];
  $("#ontrack").innerHTML = events.length ? events.map((ev) => `
    <div class="ot-row"><span class="ot-n" title="${esc(ev)}">${esc(ev)}</span><div class="ot-cells">${days.map((d) => {
      const o = (oh[d] || []).find((x) => x.event === ev);
      return `<i style="background:${o ? OT_COLORS[o.on_track] || COLORS.muted : "transparent"}" title="${dateLabel(d)}: ${esc(o?.on_track || "no AI verdict")}"></i>`;
    }).join("")}</div></div>`).join("") + `<div class="ot-legend">${Object.entries(OT_COLORS).map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("")}</div>`
    : "<div class='small'>Collected from each AI coach run.</div>";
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
  config.options = { maintainAspectRatio: false, layout: { padding: { top: 12 } }, ...(config.options || {}) };
  configs[id] = config;
  const canvas = document.getElementById(id);
  charts[id] = new Chart(canvas, { ...config, plugins: [valueLabels] });
  if (!canvas.closest("dialog") && !canvas.parentElement.querySelector(".zoom-btn")) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "zoom-btn"; b.title = "Enlarge"; b.textContent = "⤢";
    b.addEventListener("click", () => openZoom(id));
    canvas.parentElement.appendChild(b);
  }
}

// Prints absolute values on the chart: latest value at the end of each line, totals on stacked bars.
const valueLabels = {
  id: "valueLabels",
  afterDatasetsDraw(c) {
    const opt = c.config.options?.plugins?.valueLabels || {};  // raw config: Chart.js would call fmt as a scriptable option
    if (opt.off) return;
    const fmt = opt.fmt || ((v) => (Math.abs(v) >= 100 ? Math.round(v) : Math.round(v * 10) / 10));
    const { ctx, chartArea } = c;
    ctx.save();
    ctx.font = "600 10px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    const stacks = {}, tags = [];
    c.data.datasets.forEach((ds, i) => {
      const meta = c.getDatasetMeta(i);
      if (meta.hidden || ds.noLabel) return;
      const type = meta.type || c.config.type;
      if (type === "line") {
        for (let j = ds.data.length - 1; j >= 0; j--) {
          const v = ds.data[j] == null ? null : Number(ds.data[j]);
          if (v == null || Number.isNaN(v)) continue;
          tags.push({ text: String(fmt(v, ds)), x: meta.data[j].x, y: meta.data[j].y, color: ds.borderColor });
          break;
        }
      } else if (type === "bar" && opt.barTotals) {
        meta.data.forEach((el, j) => {
          const v = Number(ds.data[j]);
          if (!v) return;
          const s = (stacks[j] ||= { sum: 0, top: Infinity, x: el.x });
          s.sum += v; s.top = Math.min(s.top, el.y);
        });
      }
    });
    // latest-value pills inside the plot, pushed apart vertically so they never overlap
    tags.sort((a, b) => a.y - b.y);
    tags.forEach((g, k) => { g.y = Math.max(g.y, chartArea.top + 7, k ? tags[k - 1].y + 13 : -Infinity); });
    for (let k = tags.length - 1; k >= 0; k--) tags[k].y = Math.min(tags[k].y, chartArea.bottom - 7 - (tags.length - 1 - k) * 13);
    ctx.textAlign = "right";
    tags.forEach((g) => {
      const w = ctx.measureText(g.text).width + 6, x = Math.min(g.x, chartArea.right) - 4;
      ctx.fillStyle = "rgba(14,19,26,.85)";
      ctx.fillRect(x - w + 3, g.y - 6, w, 12);
      ctx.fillStyle = g.color;
      ctx.fillText(g.text, x, g.y);
    });
    ctx.fillStyle = "#c9d3dd";
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    const idx = Object.keys(stacks).map(Number);
    const every = Math.max(1, Math.ceil(idx.length / (opt.barTotals === "last" ? 1e9 : 20)));
    idx.forEach((j, k) => {
      if (opt.barTotals === "last" ? k !== idx.length - 1 : (idx.length - 1 - k) % every) return;
      ctx.fillText(fmt(stacks[j].sum), stacks[j].x, stacks[j].top - 2);
    });
    ctx.restore();
  },
};

const ticks = { maxRotation: 0, autoSkipPadding: 12 };

function renderCharts(s, daily, data = {}) {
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
    options: { scales: { x: { ticks }, y: { position: "left", title: { display: true, text: "CTL / ATL / TSB" } }, y1: { position: "right", grid: { display: false }, title: { display: true, text: "daily load" } } } },
  });

  const weeks = s.weekly_volume || [];
  chart("chart-volume", {
    type: "bar",
    data: {
      labels: weeks.map((w) => dateLabel(w.week)),
      datasets: ["run", "bike", "swim", "strength", "other"].map((sp) => ({ label: sp, data: weeks.map((w) => w[sp]?.hours ?? 0), backgroundColor: COLORS[sp], borderRadius: 2 })),
    },
    options: { scales: { x: { stacked: true, ticks }, y: { stacked: true, title: { display: true, text: "hours" } } }, plugins: { valueLabels: { barTotals: true, fmt: (v) => v.toFixed(1) } } },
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
    options: { scales: { x: { ticks }, y: { position: "left", title: { display: true, text: "HRV ms" } }, y1: { position: "right", grid: { display: false }, title: { display: true, text: "RHR bpm" } } } },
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
    options: { scales: { x: { stacked: true, ticks }, y: { stacked: true, title: { display: true, text: "hours" } }, y1: { position: "right", min: 0, max: 100, grid: { display: false }, title: { display: true, text: "score" } } },
      plugins: { valueLabels: { barTotals: true, fmt: (v) => (Math.round(v * 10) / 10).toString() } } },
  });

  const moods = data.mood || {}, notes = data.notes || {}, fuel = data.fuel || {};
  chart("chart-mood", {
    data: {
      labels: d60.map((x) => dateLabel(x.date)),
      datasets: [
        { type: "bar", label: "Mood", data: d60.map((x) => moods[x.date] ?? null), backgroundColor: d60.map((x) => MOOD_COLORS[moods[x.date]] || "transparent"), borderRadius: 2, yAxisID: "y", order: 3 },
        { type: "line", label: "Ate", fuelKey: "food", data: d60.map((x) => fuelScore(fuel[x.date]?.food)), borderColor: "#e58bd8", spanGaps: true, tension: .3, yAxisID: "y", pointRadius: 2 },
        { type: "line", label: "Drank", fuelKey: "drink", data: d60.map((x) => fuelScore(fuel[x.date]?.drink)), borderColor: "#5fd4d0", spanGaps: true, tension: .3, yAxisID: "y", pointRadius: 2 },
        { type: "line", label: "Body Battery high", data: d60.map((x) => x.bb_high ?? null), borderColor: COLORS.bike, spanGaps: true, tension: .3, yAxisID: "y1" },
        { type: "line", label: "Stress avg", data: d60.map((x) => x.stress_avg ?? null), borderColor: COLORS.amber, spanGaps: true, tension: .3, yAxisID: "y1" },
      ],
    },
    options: {
      scales: { x: { ticks }, y: { min: 0, max: 5, ticks: { stepSize: 1, callback: (v) => MOOD_EMOJI[v] || "" }, title: { display: true, text: "mood" } },
        y1: { position: "right", min: 0, max: 100, grid: { display: false }, title: { display: true, text: "score" } } },
      plugins: { tooltip: { callbacks: {
        label: (c) => c.dataset.label === "Mood" ? `Mood: ${c.parsed.y} ${MOOD_EMOJI[c.parsed.y] || ""}`
          : c.dataset.fuelKey ? `${c.dataset.label}: ${FUEL_META[fuel[d60[c.dataIndex].date]?.[c.dataset.fuelKey]]?.[0] || "–"}` : `${c.dataset.label}: ${c.parsed.y}`,
        footer: (items) => wrapText(notes[d60[items[0]?.dataIndex]?.date]),
      } } },
    },
  });
}

const wrapText = (s, n = 60) => (s ? String(s).match(new RegExp(`.{1,${n}}(\\s|$)`, "g")).map((x) => x.trim()) : []);

// ------------------------------------------------------------------ enlarge & compare dialogs
const cloneCfg = (o) => (Array.isArray(o) ? o.map(cloneCfg)
  : o && typeof o === "object" && Object.getPrototypeOf(o) === Object.prototype ? Object.fromEntries(Object.entries(o).map(([k, v]) => [k, cloneCfg(v)])) : o);

function openZoom(id) {
  const cfg = configs[id];
  if (!cfg) return;
  const h2 = document.getElementById(id).closest(".panel")?.querySelector("h2")?.cloneNode(true);
  h2?.querySelectorAll(".info, [data-term], [data-src], .src, select, button").forEach((x) => x.remove());
  $("#zoom-title").innerHTML = h2 ? h2.innerHTML : "";
  $("#zoom").showModal();
  const big = cloneCfg({ type: cfg.type, data: cfg.data, options: cfg.options });
  big.data.datasets.forEach((d) => { if ((d.type || cfg.type) === "line" && !d.noLabel) d.pointRadius = 1.5; });
  chart("chart-zoom", big);
}

function setupDialogs() {
  document.querySelectorAll("dialog.modal").forEach((d) => {
    d.addEventListener("click", (e) => { if ((e.target === d && !d.classList.contains("set-modal")) || e.target.closest(".modal-x")) d.close(); });
    d.addEventListener("close", () => d.querySelectorAll("canvas").forEach((c) => { charts[c.id]?.destroy(); delete charts[c.id]; }));
  });
  document.querySelectorAll(".cmp-open").forEach((b) => b.addEventListener("click", openCompare));
  $("#cmp-list").addEventListener("change", drawCompare);
  ["#cmp-from", "#cmp-to", "#cmp-smooth", "#cmp-norm"].forEach((s) => $(s).addEventListener("change", drawCompare));
  $(".cmp-pre").addEventListener("click", (e) => {
    const days = e.target.dataset?.days;
    if (days == null || !cmp) return;
    $("#cmp-to").value = cmp.days.at(-1);
    $("#cmp-from").value = Number(days) ? addDays(cmp.days.at(-1), 1 - Number(days)) : cmp.days[0];
    drawCompare();
  });
}

const cmpKey = () => `endurance-coach-compare:${session.user}`;
const PALETTE = ["#4cc2ff", "#ff7a45", "#3ecf7a", "#f0b445", "#b58cff", "#34d1bf", "#ff6262", "#ff9ad5", "#9be15d", "#e3e8ee", "#5d7bff", "#c9a26b"];
const clockH = (t) => { const [h, m] = String(t || "").split(":").map(Number); if (t == null || Number.isNaN(h)) return null; const v = h + (m || 0) / 60; return v < 12 ? v + 24 : v; };
const fmtClock = (v) => { const mins = Math.round(v * 60); return `${String(Math.floor(mins / 60) % 24).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`; };
const UNIT_FMT = { time: fmtSec, clock: fmtClock };
// [key, label, unit (= shared y axis), group]
const METRICS = [
  ["hrv", "HRV (night)", "ms", "Recovery"], ["hrv_weekly", "HRV 7-day", "ms", "Recovery"], ["rhr", "Resting HR", "bpm", "Recovery"],
  ["readiness", "Training readiness", "score", "Recovery"], ["bb_high", "Body Battery high", "score", "Recovery"], ["bb_low", "Body Battery low", "score", "Recovery"],
  ["stress_avg", "Stress avg", "score", "Recovery"],
  ["sleep_h", "Sleep duration", "h", "Sleep"], ["sleep_deep_h", "Deep sleep", "h", "Sleep"], ["sleep_rem_h", "REM sleep", "h", "Sleep"],
  ["sleep_light_h", "Light sleep", "h", "Sleep"], ["sleep_score", "Sleep score", "score", "Sleep"], ["sleep_start", "Bedtime", "clock", "Sleep"],
  ["mood", "Mood check-in (1–5)", "mood", "You"], ["food", "Eating (5 felt right · 3 too little/much · 2 nothing healthy · 1 nothing)", "mood", "You"],
  ["drink", "Drinking (5 felt right · 3 too little/much · 2 nothing healthy · 1 nothing)", "mood", "You"],
  ["load", "Daily load", "load", "Training"], ["ctl", "CTL fitness", "CTL/ATL/TSB", "Training"], ["atl", "ATL fatigue", "CTL/ATL/TSB", "Training"],
  ["tsb", "TSB form", "CTL/ATL/TSB", "Training"], ["h_total", "Training time", "h/day", "Training"], ["h_run", "Run time", "h/day", "Training"],
  ["h_bike", "Bike time", "h/day", "Training"], ["h_swim", "Swim time", "h/day", "Training"], ["km_run", "Run distance", "km", "Training"],
  ["km_bike", "Bike distance", "km", "Training"], ["km_swim", "Swim distance", "km", "Training"],
  ["vo2max_run", "VO₂max run", "VO₂max", "Fitness"], ["vo2max_bike", "VO₂max bike", "VO₂max", "Fitness"],
  ["marathon_s", "Marathon prediction", "time", "Fitness"], ["half_s", "Half prediction", "time", "Fitness"],
  ["10k_s", "10 k prediction", "time", "Fitness"], ["5k_s", "5 k prediction", "time", "Fitness"],
  ["steps", "Steps", "steps", "Activity"],
];
let cmp = null;

function buildCompare(data) {
  const vals = {}, put = (k, d, v) => { if (v != null && !Number.isNaN(Number(v))) (vals[k] ||= {})[d] = Number(v); };
  const meta = METRICS.map(([key, label, unit, group]) => ({ key, label, unit, group }));
  const known = new Set(meta.map((m) => m.key));
  Object.entries(data.daily || {}).forEach(([d, x]) => Object.entries(x || {}).forEach(([k, v]) => {
    if (k === "sleep_start") return put(k, d, clockH(v));
    if (typeof v !== "number") return;
    put(k, d, v);
    if (!known.has(k)) { known.add(k); meta.push({ key: k, label: humanize(k), unit: k, group: "More Garmin" }); }
  }));
  Object.entries(data.daily || {}).forEach(([d, x]) => {  // light sleep is derived when Garmin omits it
    if (x?.sleep_light_h == null && x?.sleep_h != null) put("sleep_light_h", d, Math.max(0, x.sleep_h - (x.sleep_deep_h || 0) - (x.sleep_rem_h || 0)));
  });
  Object.entries(data.mood || {}).forEach(([d, v]) => put("mood", d, v));
  Object.entries(data.fuel || {}).forEach(([d, v]) => { put("food", d, fuelScore(v?.food)); put("drink", d, fuelScore(v?.drink)); });
  (data.summary?.fitness?.series || []).forEach((x) => ["load", "ctl", "atl", "tsb"].forEach((k) => put(k, x.date, x[k])));
  Object.entries(data.race_prediction_history || {}).forEach(([d, x]) => ["marathon_s", "half_s", "10k_s", "5k_s"].forEach((k) => put(k, d, x?.[k])));
  const add = (k, d, v) => { (vals[k] ||= {})[d] = (vals[k][d] || 0) + v; };
  Object.values(data.activities || {}).forEach((a) => {
    if (!a.date) return;
    const h = (a.duration_min || 0) / 60;
    add("h_total", a.date, h);
    if (["run", "bike", "swim"].includes(a.sport)) { add(`h_${a.sport}`, a.date, h); if (a.distance_km) add(`km_${a.sport}`, a.date, a.distance_km); }
  });
  const all = Object.values(vals).flatMap((m) => Object.keys(m)).sort();
  const end = data.summary?.today || all.at(-1), days = [];
  for (let d = all[0] || end; d && d <= end; d = addDays(d, 1)) days.push(d);
  // activity sums: days without training count as 0
  ["h_total", "h_run", "h_bike", "h_swim", "km_run", "km_bike", "km_swim"].forEach((k) => { if (vals[k]) days.forEach((d) => { vals[k][d] ??= 0; }); });
  const list = meta.filter((m) => vals[m.key]);
  return { days, vals, list, notes: data.notes || {} };
}

function openCompare() {
  if (!session.data) return;
  cmp = buildCompare(session.data);
  const saved = JSON.parse(localStorage.getItem(cmpKey()) || "{}");
  const keys = new Set((saved.keys || ["hrv", "sleep_score", "mood", "ctl"]).filter((k) => cmp.vals[k]));
  const groups = [...new Set(cmp.list.map((m) => m.group))];
  $("#cmp-list").innerHTML = groups.map((g) => `<div class="cmp-g"><div class="cmp-gh">${esc(g)}</div>${cmp.list.filter((m) => m.group === g).map((m) => `
    <label><input type="checkbox" value="${esc(m.key)}" ${keys.has(m.key) ? "checked" : ""}/><i></i>${esc(m.label)}</label>`).join("")}</div>`).join("");
  const end = cmp.days.at(-1);
  $("#cmp-to").value = end;
  $("#cmp-from").value = addDays(end, -(saved.span || 90) + 1) < cmp.days[0] ? cmp.days[0] : addDays(end, -(saved.span || 90) + 1);
  $("#cmp-from").min = $("#cmp-to").min = cmp.days[0];
  $("#cmp-from").max = $("#cmp-to").max = end;
  $("#cmp-smooth").checked = Boolean(saved.smooth);
  $("#cmp-norm").checked = Boolean(saved.norm);
  $("#cmp").showModal();
  drawCompare();
}

function drawCompare() {
  if (!cmp || !$("#cmp").open) return;
  let from = $("#cmp-from").value || cmp.days[0], to = $("#cmp-to").value || cmp.days.at(-1);
  if (from > to) [from, to] = [to, from];
  const days = cmp.days.filter((d) => d >= from && d <= to);
  const checked = [...$("#cmp-list").querySelectorAll("input:checked")];
  const keys = checked.map((x) => x.value);
  const color = (k) => PALETTE[keys.indexOf(k) % PALETTE.length];  // by selection order: no two visible lines share a colour
  $("#cmp-list").querySelectorAll("input").forEach((x) => { x.nextElementSibling.style.background = x.checked ? color(x.value) : "var(--line)"; });
  const smooth = $("#cmp-smooth").checked, norm = $("#cmp-norm").checked;
  const span = Math.round((Date.parse(to) - Date.parse(from)) / 86400000) + 1;
  localStorage.setItem(cmpKey(), JSON.stringify({ keys, smooth, norm, span }));
  const units = [...new Set(keys.map((k) => cmp.list.find((m) => m.key === k).unit))];
  const datasets = keys.map((k) => {
    const m = cmp.list.find((x) => x.key === k), src = cmp.vals[k];
    let raw = days.map((d) => src[d] ?? null);
    if (smooth) raw = raw.map((_, i) => { const w = raw.slice(Math.max(0, i - 6), i + 1).filter((v) => v != null); return w.length ? w.reduce((a, b) => a + b, 0) / w.length : null; });
    const present = raw.filter((v) => v != null), lo = Math.min(...present), hi = Math.max(...present);
    const fmt = (v) => (UNIT_FMT[m.unit] || ((x) => (Math.abs(x) >= 100 ? Math.round(x) : Math.round(x * 10) / 10)))(v);
    return {
      label: m.label, raw, fmt, unit: m.unit, borderColor: color(k), backgroundColor: color(k),
      data: norm ? raw.map((v) => (v == null ? null : hi > lo ? ((v - lo) / (hi - lo)) * 100 : 50)) : raw,
      yAxisID: norm ? "y" : `u${units.indexOf(m.unit)}`, spanGaps: true, cubicInterpolationMode: "monotone",
      pointRadius: days.length <= 120 || k === "mood" ? 2 : 0, borderWidth: 1.8,
    };
  });
  const scales = { x: { ticks } };
  if (norm) scales.y = { min: 0, max: 100, title: { display: true, text: "% of range in period" } };
  else units.forEach((u, i) => {
    scales[`u${i}`] = { position: i % 2 ? "right" : "left", grid: { display: i === 0 }, title: { display: true, text: u },
      ticks: { callback: (v) => (UNIT_FMT[u] ? UNIT_FMT[u](v) : v) }, ...(u === "mood" ? { min: 1, max: 5 } : {}) };
  });
  chart("chart-cmp", {
    type: "line",
    data: { labels: days.map((d) => dateLabel(d) + (span > 300 ? ` ${d.slice(2, 4)}` : "")), datasets },
    options: {
      scales,
      plugins: {
        valueLabels: { fmt: (v, ds) => { const last = ds.raw.filter((x) => x != null).at(-1); return last == null ? "" : ds.fmt(last); } },
        tooltip: { callbacks: {
          title: (items) => new Date(days[items[0].dataIndex] + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" }),
          label: (c) => `${c.dataset.label}: ${c.dataset.raw[c.dataIndex] == null ? "–" : c.dataset.fmt(c.dataset.raw[c.dataIndex])}`,
          footer: (items) => wrapText(cmp.notes[days[items[0]?.dataIndex]]),
        } },
      },
    },
  });
}

// ------------------------------------------------------------------ AI status + chat
function renderAiWarn(c, failure) {
  const el = $("#ai-warn");
  const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : "");
  const laterFail = c.source !== "fallback" && failure?.at && failure.at > (c.generated_at || "");
  el.hidden = c.source !== "fallback" && !laterFail;
  if (el.hidden) return;
  const btn = dispatchOk() || dispatch === null ? `<button type="button" class="btn ai-gen">✨ Generate AI</button>` : "";
  el.classList.toggle("ai-pending", !!c.ai_pending);
  el.innerHTML = c.ai_pending
    ? `<span><b>AI advice for today has not been generated yet.</b> The advice below is script-based (Garmin sync ${hhmm(c.generated_at)}).</span>${btn}`
    : laterFail
      ? `<span><b>⚠ The last update at ${hhmm(failure.at)} could not reach the AI</b> (${esc((failure.error || "").replace(/\.$/, ""))}). Showing the AI advice from ${hhmm(c.generated_at)}.</span>${btn}`
      : `<span><b>⚠ The AI coach was not available at the last update.</b> ${esc(c.ai_error || (c.headline || "").replace(/^Rule-based guidance\s*/, ""))} The advice shown is script-based.</span>${btn}`;
}

$("#ai-warn").addEventListener("click", async (e) => {
  if (!e.target.closest(".ai-gen") || !dispatch || $("#feel-send").disabled) return;
  setBusy(true);
  progress(2, "Asking the AI coach…", "", "feel");
  try { runJob(await startRun({}, { kind: "feel" })); } catch (ex) { feelError(ex, { kind: "feel" }); }
});

// ------------------------------------------------------------------ settings
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const SET_DAYS = [["rest_days", "Rest"], ["long_run_days", "Long run"], ["long_ride_days", "Long ride"],
  ["swim_days", "Swim"], ["gym_days", "Gym"]];

const TARGET_OPTS = { run: [["pace", "Pace"], ["hr", "Pulse"]], bike: [["power", "Watts"], ["hr", "Pulse"]] };  // Pulse = heart rate (short for mobile)
const TARGET_DEFAULTS = { run: { Z1: "pace", Z2: "pace", Z3: "pace", Z4: "pace", Z5: "hr" }, bike: { Z1: "power", Z2: "power", Z3: "power", Z4: "power", Z5: "power" } };

function renderTargets(cur = {}) {
  const zones = ["Z1", "Z2", "Z3", "Z4", "Z5"];
  $("#set-targets").innerHTML = `<span></span>${zones.map((z) => `<b>${z}</b>`).join("")}` +
    Object.entries(TARGET_OPTS).map(([sport, opts]) => `<span>${sport === "run" ? "Run" : "Bike"}</span>${zones.map((z) => {
      const v = (cur[sport] || {})[z] || TARGET_DEFAULTS[sport][z];
      return `<select data-sport="${sport}" data-zone="${z}" title="${sport === "run" ? "Run" : "Bike"} ${z}">${opts.map(([k, l]) =>
        `<option value="${k}" ${k === v ? "selected" : ""}>${l}</option>`).join("")}</select>`;
    }).join("")}`).join("");
}

function setFromData(key, on) {
  const input = $(`#set-form [name="athlete.${key}"]`);
  const btn = $(`#set-form .set-fd[data-for="${key}"]`);
  const d = (((session.data || {}).config || {}).from_data || {})[key] || {};
  input.dataset.fd = on ? "1" : "";
  input.disabled = on;
  btn.classList.toggle("on", on);
  btn.textContent = on ? "✓ From data" : "Use from data";
  btn.title = on ? "Click to enter your own value" : "Use the value from your Garmin data";
  if (on) input.value = d.value ?? "";
  else if (!input.value && d.value) input.value = d.value;
  input.closest("label").querySelector(".set-src").textContent = on ? (d.value ? `from data: ${d.source}` : "no value in your data yet") : "";
}
const setKey = (name) => (name.includes(".") ? name.split(".") : [null, name]);

function addEventRow(ev = {}) {
  const row = document.createElement("div");
  row.className = "set-ev";
  const opts = (list, cur) => list.map((x) => `<option ${cur === x ? "selected" : ""}>${x}</option>`).join("");
  row.innerHTML = `<input data-f="name" placeholder="Event name" maxlength="80" required value="${esc(ev.name || "")}" />
    <input data-f="date" type="date" required value="${esc(ev.date || "")}" />
    <select data-f="sport" title="Sport">${opts(["run", "bike", "swim", "triathlon"], ev.sport || "run")}</select>
    <input data-f="distance" placeholder="Distance (marathon, 70.3…)" maxlength="20" value="${esc(ev.distance || "")}" />
    <input data-f="goal_time" placeholder="Goal h:mm:ss" pattern="\\d{1,2}(:\\d{2}){1,2}" value="${esc(ev.goal_time || "")}" />
    <select data-f="priority" title="Priority: A = main race, B = important, C = training race">${opts(["A", "B", "C"], ev.priority || "B")}</select>
    <button type="button" class="btn ghost set-ev-x" title="Remove event">✕</button>`;
  $("#set-events").appendChild(row);
}

function openSettings() {
  const cfg = (session.data || {}).config || {};
  const st = cfg.settings || {};
  const av = st.availability || {};
  $("#set-form").querySelectorAll("[name]").forEach((el) => {
    const [sec, key] = setKey(el.name);
    const v = sec ? (st[sec] || {})[key] : st[key];
    if (el.type === "checkbox") el.checked = !!v; else el.value = v ?? "";
  });
  ["max_hr", "resting_hr", "lthr_run", "ftp_bike", "css_swim"].forEach((k) => setFromData(k, ((st.athlete || {})[k] ?? null) === null));
  renderPush().catch((e) => console.warn("push status", e));
  $("#set-days").innerHTML = `<span></span>${WEEKDAYS.map((d) => `<b title="${d}">${d.slice(0, 2)}</b>`).join("")}` +
    SET_DAYS.map(([k, label]) => `<span>${label}</span>${WEEKDAYS.map((d) =>
      `<label class="sd-c" title="${label} on ${d}"><input type="checkbox" data-k="${k}" value="${d}" ${(av[k] || []).includes(d) ? "checked" : ""} /><i></i></label>`).join("")}`).join("");
  $("#set-events").innerHTML = "";
  (st.events || []).forEach((ev) => addEventRow(ev));
  renderTargets(st.targets || {});
  const hint = $("#set-daily-hint");
  hint.dataset.base ||= hint.textContent;
  hint.textContent = hint.dataset.base + ((session.data || {}).account?.locked
    ? " Your account is self-service: for this the workflow keeps your password sealed (only the workflow's key opens it – nobody can read it in the repository). Choose “Off” to delete it."
    : "");
  $("#set-saved").textContent = cfg.settings_saved_at ? `last saved ${new Date(cfg.settings_saved_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}` : "defaults from the config file";
  const busy = $("#feel-send").disabled;
  $("#set-save").disabled = !dispatchOk() || busy;
  $("#set-msg").textContent = !dispatchOk() ? "Saving needs the DISPATCH_TOKEN secret (see README)." : busy ? "Wait until the running update has finished." : "";
  $("#settings").showModal();
}

function collectSettings() {
  const f = $("#set-form");
  const out = { athlete: {}, availability: {}, coach: {} };
  f.querySelectorAll("[name]").forEach((el) => {
    const [sec, key] = setKey(el.name);
    const v = el.type === "checkbox" ? el.checked : el.dataset.fd === "1" ? null : el.value.trim() || null;
    if (sec) out[sec][key] = v; else out[key] = v;
  });
  SET_DAYS.forEach(([k]) => { out.availability[k] = [...f.querySelectorAll(`#set-days input[data-k="${k}"]:checked`)].map((x) => x.value); });
  out.targets = { run: {}, bike: {} };
  f.querySelectorAll("#set-targets select").forEach((s) => { out.targets[s.dataset.sport][s.dataset.zone] = s.value; });
  out.events = [...f.querySelectorAll(".set-ev")].map((r) => Object.fromEntries([...r.querySelectorAll("[data-f]")].map((x) => [x.dataset.f, x.value.trim() || null])));
  return out;
}

$("#set-open").addEventListener("click", openSettings);
$("#set-form").addEventListener("click", (e) => {
  const b = e.target.closest(".set-fd");
  if (!b) return;
  e.preventDefault();
  setFromData(b.dataset.for, !b.classList.contains("on"));
});
$("#set-ev-add").addEventListener("click", () => { addEventRow(); $("#set-events").lastElementChild.querySelector("input").focus(); });
$("#set-events").addEventListener("click", (e) => { if (e.target.closest(".set-ev-x")) e.target.closest(".set-ev").remove(); });
$("#set-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!dispatchOk() || $("#feel-send").disabled) return;
  const ai = $("#set-ai").checked;
  $("#settings").close();
  setBusy(true);
  progress(2, "Saving your settings…", "", "feel");
  try {
    const settings_enc = JSON.stringify(await encrypt(collectSettings(), session.password));
    runJob(await startRun({ settings_enc, ...(ai ? {} : { no_ai: "true" }) }, { kind: "settings", ai }));
  } catch (ex) { feelError(ex, { kind: "settings" }); }
});

// ------------------------------------------------------------------ account (self-service users, admin)
let sealKey = null;
let pendingPassword = null;  // new password of a running password change (memory only, never stored)
const AUTO_SYNC_MS = 2 * 3600e3;

// Hybrid encryption to the workflow's public key: only the workflow run can open it (RSA-OAEP + AES-GCM).
async function seal(obj) {
  if (!sealKey) {
    const r = await fetch(`session-key.json?t=${Date.now()}`, { cache: "no-store" });
    if (!r.ok) throw new Error("The sealing key is missing – the admin must set the SESSION_PRIVATE_KEY secret (see README).");
    sealKey = await crypto.subtle.importKey("spki", b64((await r.json()).spki), { name: "RSA-OAEP", hash: "SHA-256" }, false, ["encrypt"]);
  }
  const raw = crypto.getRandomValues(new Uint8Array(32)), iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt"]);
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, new TextEncoder().encode(JSON.stringify(obj)));
  const wrapped = await crypto.subtle.encrypt({ name: "RSA-OAEP" }, sealKey, raw);
  const enc = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
  return JSON.stringify({ v: 1, alg: "RSA-OAEP-256+A256GCM", key: enc(wrapped), iv: enc(iv), ct: enc(ct) });
}

function adoptPassword(pw) {
  session.password = pw;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(PW_KEY)); } catch { /* none */ }
  if (saved?.user === session.user) localStorage.setItem(PW_KEY, JSON.stringify({ user: session.user, password: pw }));
}

const needsOnboarding = (d) => Boolean(d?.account?.locked && (d.account.must_change || d.account.garmin?.status !== "ok"));
function autoSyncDue(d) {
  const a = d?.account;
  if (!a?.locked || a.must_change || a.garmin?.status !== "ok" || !dispatchOk()) return false;
  const last = Date.parse(a.garmin.synced_at || a.garmin.at || 0);
  return !last || Date.now() - last > AUTO_SYNC_MS;
}

function acMsg(text, ok = true) {
  const m = $("#ac-msg");
  m.classList.remove("ac-sticky");
  m.hidden = !text;
  m.textContent = text || "";
  m.classList.toggle("ac-err", !ok);
}

function openAccount(message) {
  const d = session.data || {}, a = d.account || {}, g = a.garmin || {};
  const dlg = $("#account");
  const forced = Boolean(a.locked && a.must_change);
  dlg.dataset.forced = forced ? "1" : "";
  $("#ac-who").textContent = session.user ? `logged in as ${session.user}` : "";
  $("#ac-intro").hidden = !needsOnboarding(d);
  $("#ac-secret").hidden = Boolean(a.locked);
  document.querySelectorAll("#account .ac-self").forEach((f) => { f.hidden = !a.locked; });
  // Until the initial password is changed, only that step is available.
  $("#ac-garmin").hidden = $("#ac-ai").hidden = !a.locked || forced;
  $("#ac-pw").username.value = session.user || "";
  const mfa = g.status === "needs_mfa";
  const gs = $("#ac-g-status");
  gs.textContent = g.status === "ok" ? `✓ Connected${g.name ? ` as ${g.name}` : ""}${g.synced_at ? ` · last sync ${new Date(g.synced_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}` : ""}`
    : mfa ? "Waiting for the security code Garmin sent you." : g.status === "error" ? `⚠ ${g.message}` : "Not connected yet.";
  gs.className = `ac-status ${g.status === "ok" ? "ac-ok" : "ac-warn"}`;
  $("#ac-g-login").hidden = mfa;
  $("#ac-g-mfa").hidden = !mfa;
  $("#ac-g-restart").hidden = !mfa;
  $("#ac-g-btn").textContent = mfa ? "Confirm code" : g.status === "ok" ? "Reconnect Garmin" : "Connect Garmin";
  const keyOn = (session.data?.coach?.source && session.data.coach.source !== "fallback") || a.ai_key;
  $("#ac-ai-status").textContent = a.ai_key ? "✓ Your AI key is saved." : "No AI key – the advice is rule-based.";
  $("#ac-ai-status").className = `ac-status ${keyOn ? "ac-ok" : "ac-warn"}`;
  $("#ac-admin").hidden = !a.admin;
  $("#ac-users").innerHTML = (d.accounts || []).map((u) => `<div class="ac-u"><b>${esc(u.id)}</b><span>${esc(u.name || "")}</span>
    <span class="muted small">${u.primary ? "admin" : u.locked ? "self-service" : "repository secrets"}</span>
    ${u.primary ? "<span></span>" : `<button type="button" class="btn ghost ac-del" data-id="${esc(u.id)}">Delete</button>`}</div>`).join("");
  $("#ac-msg").classList.remove("ac-sticky");
  acButtons(message);
  if (!dlg.open) dlg.showModal();
}

// Re-run when the busy state changes: the dialog may open before the dispatch token is decrypted.
function acButtons(message) {
  const busy = $("#feel-send").disabled, off = busy || !dispatchOk();
  if (message !== undefined || !$("#ac-msg").classList.contains("ac-sticky")) {
    acMsg(message?.text || (!dispatchOk() ? "Changes need the DISPATCH_TOKEN (see README)." : busy ? "Wait until the running update has finished." : ""), message ? message.ok : !off);
    $("#ac-msg").classList.toggle("ac-sticky", Boolean(message?.text));
  }
  $("#account").querySelectorAll("button[type=submit], .ac-del, #ac-ai-rm").forEach((b) => { b.disabled = off; });
}

async function accountRun(action, fields, label) {
  if (!dispatchOk() || $("#feel-send").disabled) return;
  const payload = { user: session.user, password: session.password, action, ...fields };
  $("#account").close();
  setBusy(true);
  progress(2, label, "", "feel");
  try {
    const session_enc = await seal(payload);
    runJob(await startRun({ session_enc, no_ai: "true" }, { kind: "account", action, label }));
  } catch (ex) { pendingPassword = null; feelError(ex, { kind: "account" }); }
}

function accountDone(data, job, show) {
  const a = data.account || {}, last = a.last || {};
  const ok = Boolean(last.ok);
  show(100, `${ok ? "✓" : "⚠"} ${esc(last.message || "Done")}`, ok ? "ok" : "err");
  if (ok) setTimeout(() => { $("#feel-progress").hidden = true; }, 8000);
  if (!ok || needsOnboarding(data) || /^admin_/.test(job.action || "")) openAccount({ text: last.message, ok });
}

$("#who").addEventListener("click", () => openAccount());
$("#account").addEventListener("cancel", (e) => { if ($("#account").dataset.forced === "1") e.preventDefault(); });
$("#ac-pw").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  if (f.old.value !== session.password) { acMsg("The current password is wrong.", false); return; }
  if (f.new.value !== f.rep.value) { acMsg("The new passwords do not match.", false); return; }
  if (f.new.value.length < 8) { acMsg("The new password needs at least 8 characters.", false); return; }
  pendingPassword = f.new.value;
  accountRun("password", { new_password: f.new.value }, "Re-encrypting your data with the new password…");
  f.reset();
});
$("#ac-garmin").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  if (!$("#ac-g-mfa").hidden) {
    const code = f.code.value.trim();
    if (!code) { acMsg("Enter the security code from Garmin.", false); return; }
    accountRun("garmin_mfa", { mfa_code: code }, "Finishing the Garmin sign-in and loading your data…");
  } else {
    if (!f.email.value.trim() || !f.password.value) { acMsg("Enter your Garmin email and password.", false); return; }
    accountRun("garmin", { garmin_email: f.email.value.trim(), garmin_password: f.password.value }, "Signing in to Garmin and loading your data…");
  }
  f.reset();
});
$("#ac-g-restart").addEventListener("click", () => {
  $("#ac-g-login").hidden = false; $("#ac-g-mfa").hidden = true; $("#ac-g-restart").hidden = true; $("#ac-g-btn").textContent = "Connect Garmin";
});
$("#ac-ai").addEventListener("submit", (e) => {
  e.preventDefault();
  const key = e.target.key.value.trim();
  if (!key) { acMsg("Paste your Gemini API key first.", false); return; }
  accountRun("ai_key", { gemini_key: key }, "Saving your AI key…");
  e.target.reset();
});
$("#ac-ai-rm").addEventListener("click", () => { if (confirm("Remove your AI key? The advice becomes rule-based.")) accountRun("ai_key", { gemini_key: "" }, "Removing your AI key…"); });
$("#ac-gen").addEventListener("click", () => {
  const abc = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  $("#ac-create").pw.value = Array.from(crypto.getRandomValues(new Uint32Array(14)), (x) => abc[x % abc.length]).join("");
});
$("#ac-create").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  const id = f.login.value.trim().toLowerCase();
  if (!USER_RE.test(id)) { acMsg("Login names use lower-case letters, digits, - or _.", false); return; }
  if (f.pw.value.length < 8) { acMsg("The initial password needs at least 8 characters.", false); return; }
  accountRun("admin_create", { id, name: f.dname.value.trim(), new_password: f.pw.value }, `Creating the account “${esc(id)}”…`);
  f.reset();
});
$("#ac-users").addEventListener("click", (e) => {
  const b = e.target.closest(".ac-del");
  if (!b) return;
  const id = b.dataset.id;
  if (prompt(`Delete “${id}” and ALL its data? This cannot be undone.\nType the login name to confirm:`) !== id) return;
  accountRun("admin_delete", { id }, `Deleting the account “${esc(id)}”…`);
});

const CHAT_CHIPS = ["I cannot train today – what should I focus on?", "I want to do a long run today instead of the planned workout.",
  "I cannot train tomorrow – what should I do today?"];

function mdLite(text) {
  const lines = esc(text || "").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").split(/\n+/);
  let html = "", list = false;
  for (const l of lines) {
    const m = l.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)/);
    if (m && !list) { html += "<ul>"; list = true; }
    if (!m && list) { html += "</ul>"; list = false; }
    html += m ? `<li>${m[1]}</li>` : l.trim() ? `<p>${l}</p>` : "";
  }
  return html + (list ? "</ul>" : "");
}

function renderChat(data) {
  const log = $("#chat-log");
  const job = loadJob();
  const entries = (data.chat || []).slice(-30);
  const when = (iso) => new Date(iso).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const sess = (w) => `<div class="chat-w"><b>${esc(w.title)}</b>${workoutMeta(w)}${w.structure ? `<p>${esc(w.structure)}</p>` : ""}${secondHtml(w)}${w.purpose ? `<p class="muted">${esc(w.purpose)}</p>` : ""}${gBtn(w)}</div>`;
  let html = entries.map((c) => `<div class="msg me"><div>${esc(c.q)}</div><time>${when(c.at)}</time></div>
    ${c.error ? `<div class="msg bot err">⚠ ${esc(c.error)}</div>`
      : `<div class="msg bot">${mdLite(c.a)}${(c.sessions || []).map(sess).join("")}<time>${esc(c.source || "AI")}</time></div>`}`).join("");
  if (job?.kind === "chat" && !entries.some((c) => c.id === job.chatId))
    html += `<div class="msg me"><div>${esc(job.q)}</div></div><div class="msg bot pending"><span class="dots"><i></i><i></i><i></i></span> thinking – this takes 2–4 minutes</div>`;
  log.innerHTML = html || `<p class="muted small">Ask anything about today's situation – e.g. you cannot train, want to swap a session or move training. The coach answers with your current data and plan. Your plan is not changed, but the coach remembers the conversation in the next daily update.</p>`;
  $("#chat-chips").innerHTML = CHAT_CHIPS.map((q) => `<button type="button" class="chip">${esc(q)}</button>`).join("");
  $("#chat-count").textContent = entries.length ? String(entries.length) : "";
  log.scrollTop = log.scrollHeight;
}

// Mobile: while the chat or a dialog is open the page behind it must not scroll along.
const MOBILE = window.matchMedia("(max-width: 680px)");
function syncScrollLock() {
  const lock = !!document.querySelector("dialog[open]") || (MOBILE.matches && !$("#chat").hidden);
  document.documentElement.classList.toggle("scroll-lock", lock);
}
new MutationObserver(syncScrollLock).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["open", "hidden"] });
MOBILE.addEventListener("change", syncScrollLock);

function openChat() {
  $("#chat").hidden = false;
  $("#chat-open").classList.add("on");
  const log = $("#chat-log");
  log.scrollTop = log.scrollHeight;
}

$("#chat-open").addEventListener("click", () => {
  if ($("#chat").hidden) { openChat(); $("#chat-text").focus(); } else { $("#chat").hidden = true; $("#chat-open").classList.remove("on"); }
});
$("#chat-close").addEventListener("click", () => { $("#chat").hidden = true; $("#chat-open").classList.remove("on"); });
$("#chat-chips").addEventListener("click", (e) => {
  const b = e.target.closest(".chip");
  if (b && !$("#chat-text").disabled) { $("#chat-text").value = b.textContent; $("#chat-text").focus(); }
});
$("#chat-text").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); }
});
$("#chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("#chat-text").value.trim();
  if (!q || !dispatchOk() || $("#chat-send").disabled) return;
  const chatId = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  setBusy(true);
  progress(2, "Sending your question…", "", "chat");
  try {
    const job = await startRun({ chat_enc: JSON.stringify(await encrypt({ q, id: chatId }, session.password)) }, { kind: "chat", chatId, q });
    $("#chat-text").value = "";
    runJob(job);
  } catch (ex) { feelError(ex, { kind: "chat" }); }
});

// ------------------------------------------------------------------ send workout to Garmin
const GARMIN_SPORTS = ["run", "bike", "swim", "strength", "mobility"];
const PUSH = {};
const pushKey = (w) => `${w.date}|${w.sport}|${w.title}`;

function gBtn(w) {
  if (!w || !(GARMIN_SPORTS.includes(w.sport) || w.sport === "brick")) return "";
  const key = pushKey(w);
  PUSH[key] = w;
  const g = (session.data?.garmin_push || {})[key];
  const job = loadJob();
  const sending = job?.kind === "garmin" && job.key === key;
  const ok = g && !g.error && g.workout_id;
  const n = w.sport === "brick" || (w.second && GARMIN_SPORTS.includes(w.second.sport)) ? 2 : 1;
  const label = sending ? "⏳ Sending to Garmin…" : ok ? `✓ In Garmin calendar · ${dayLabel(g.date)}` : n > 1 ? "⌚ Send both to Garmin (2 workouts)" : "⌚ Send to Garmin";
  const title = ok ? "Already in your Garmin calendar – click to send the current version again (replaces it)"
    : "Create this workout (sport, steps, HR/pace/power targets) in Garmin Connect and add it to the calendar";
  return `<div class="g-row"><button type="button" class="g-send${ok ? " ok" : ""}${sending ? " sending" : ""}" data-key="${esc(key)}" title="${esc(title)}">${label}</button>${g?.error && !sending ? `<span class="g-err" title="${esc(g.error)}">⚠ last attempt failed</span>` : ""}</div>`;
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest(".g-send");
  if (!b || document.body.classList.contains("run-busy")) return;
  const w = PUSH[b.dataset.key];
  if (!w) return;
  if (!dispatchOk()) { alert("Sending to Garmin needs the DISPATCH_TOKEN secret (see README)."); return; }
  const pushId = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  setBusy(true);
  b.textContent = "⏳ Sending to Garmin…";
  b.classList.add("sending");
  progress(2, `Sending “${esc(w.title)}” to Garmin…`, "", "feel");
  try {
    const payload = { id: pushId, key: b.dataset.key, workout: w };
    const job = await startRun({ garmin_enc: JSON.stringify(await encrypt(payload, session.password)) }, { kind: "garmin", key: b.dataset.key, pushId });
    runJob(job);
  } catch (ex) { feelError(ex, { kind: "garmin" }); }
});

// ------------------------------------------------------------------ form tracking
const FORM_META = {
  building: ["Building", "#2fa866", "↗"], fresh: ["Fresh", "#4cc2ff", "★"], maintaining: ["Maintaining", "#8a96a3", "→"],
  detraining: ["Detraining", "#ffb257", "↘"], overreaching: ["Overreaching", "#ff4d4d", "⚠"],
};

function renderForm(s, coach) {
  const f = s.form, el = $("#form-card");
  el.hidden = !f;
  if (!f) return;
  const [label, col, icon] = FORM_META[f.state] || [f.state, "#8a96a3", "•"];
  const sign = (v, d = 1) => (v == null ? "–" : `${v > 0 ? "+" : ""}${Number(v).toFixed(d)}`);
  const fs = s.fitness?.series || [];
  const atl7 = fs.length > 7 ? fs[fs.length - 8].atl : null;
  const loadDiff = f.load_prev_7d ? Math.round((f.load_7d / f.load_prev_7d - 1) * 100) : null;
  // Scale tile: zones = [[upper bound, state], ...] covering [min, max]; state good · warn · bad · "" (neutral)
  const scale = (v, [min, max], zones, unit = "", d = 0) => {
    if (v == null || Number.isNaN(v)) return { st: "", html: "" };
    const i = Math.max(0, zones.findIndex(([to]) => v <= to)) || (v > zones.at(-1)[0] ? zones.length - 1 : 0);
    const pos = (x) => ((Math.min(max, Math.max(min, x)) - min) / (max - min)) * 100;
    let prev = min;
    const segs = zones.map(([to, st]) => { const s = `<span class="z z-${st || "n"}" style="width:${pos(to) - pos(prev)}%"></span>`; prev = to; return s; }).join("");
    const lo = i > 0 ? zones[i - 1][0] : null, hi = i < zones.length - 1 ? zones[i][0] : null;
    const fmt = (x) => `${x > 0 && unit !== " h" && min < 0 ? "+" : ""}${Number(x).toFixed(d)}${unit}`;
    const lbl = (x, side) => (x == null ? "" : `<em class="${side}" style="left:${pos(x)}%">${fmt(x)}</em>`);
    return { st: zones[i][1], html: `<div class="fm-scale" title="limits of the current zone: ${lo == null ? "–" : fmt(lo)} … ${hi == null ? "–" : fmt(hi)}"><div class="bar">${segs}<i style="left:${pos(v)}%"></i></div><div class="lim">${lbl(lo, "lo")}${lbl(hi, "hi")}</div></div>` };
  };
  const stat = (k, v, sub, sc = { st: "", html: "" }, go = "chart-fitness") => `<div class="fm-s ${sc.st ? `s-${sc.st}` : ""}" data-goto="${go}" role="button" tabindex="0" title="Show details in the Data section"><span class="muted">${k}</span><b>${v}</b><span class="small">${sub}</span>${sc.html}</div>`;
  const atlRatio = f.ctl ? f.atl / f.ctl : null;
  const ai = coach.form || {};
  const aiSrc = coach.source === "fallback" ? "script" : "ai";
  el.style.setProperty("--fc", col);
  el.innerHTML = `
    <h2>Form tracking <span class="hint">fitness form · last 4 weeks</span> ${info("pmc")} ${src("script")}</h2>
    <div class="fm-grid">
      <div class="fm-left">
        <div class="fm-state"><span class="fm-ic">${icon}</span><div><b>${esc(label)}</b><div class="small">${esc(f.meaning)}</div></div></div>
        <div class="fm-stats">
          ${stat(`Fitness (CTL) ${info("ctl")}`, num(f.ctl), `<span title="${sign(f.ctl_change_28d)} in 28 days">${sign(f.ctl_change_7d)} in 7 d</span>`,
            scale(f.ctl_change_7d, [-6, 10], [[-2, "bad"], [0.5, "warn"], [5, "good"], [8, "warn"], [10, "bad"]], "", 1))}
          ${stat(`Fatigue (ATL) ${info("atl")}`, num(f.atl), `<span title="${atl7 == null ? "" : `${sign(f.atl - atl7)} vs 7 days ago`}">${atlRatio == null ? "" : `${Math.round(atlRatio * 100)} % of fitness`}</span>`,
            scale(atlRatio == null ? null : atlRatio * 100, [60, 160], [[115, "good"], [130, "warn"], [160, "bad"]], " %"))}
          ${stat(`Form (TSB) ${info("tsb")}`, num(f.tsb), f.tsb < -25 ? "overreaching" : f.tsb < -10 ? "productive" : f.tsb > 25 ? "losing fitness" : f.tsb > 5 ? "fresh" : "neutral",
            scale(f.tsb, [-40, 35], [[-25, "bad"], [-10, "good"], [5, ""], [25, "good"], [35, "warn"]]))}
          ${stat(`Load 7 d ${info("load")}`, num(f.load_7d), loadDiff == null ? "" : `${sign(loadDiff, 0)} % vs last wk`,
            scale(loadDiff, [-50, 50], [[-30, "warn"], [15, "good"], [25, "warn"], [50, "bad"]], " %"))}
          ${stat(`Load ratio ${info("acwr")}`, f.acwr == null ? "–" : f.acwr.toFixed(2), "target 0.8–1.3",
            scale(f.acwr, [0.4, 2], [[0.8, "warn"], [1.3, "good"], [1.5, "warn"], [2, "bad"]], "", 1))}
          ${f.hrv_vs_baseline_pct != null ? stat(`HRV ${info("hrv")}`, `${sign(f.hrv_vs_baseline_pct)} %`, "vs baseline",
            scale(f.hrv_vs_baseline_pct, [-20, 15], [[-7, "bad"], [-2, "warn"], [15, "good"]], " %"), "chart-hrv") : ""}
          ${f.fuel_7d ? stat("Eat &amp; drink", `${f.fuel_7d.score_pct} %`,
            `<span title="${esc(f.fuel_7d.note)}">${{ supports: "supports form", neutral: "mostly fine", limits: "holds you back" }[f.fuel_7d.effect] || ""} · ${f.fuel_7d.days_logged}/${f.fuel_7d.days} d</span>`,
            { ...scale(f.fuel_7d.score_pct, [0, 100], [[60, "bad"], [80, "warn"], [100, "good"]], " %"), st: { supports: "good", neutral: "warn", limits: "bad" }[f.fuel_7d.effect] }, "chart-mood") : ""}
          ${f.sleep_h_7d != null ? stat("Sleep", `${num(f.sleep_h_7d, 1)} h`, "Ø 7 d",
            scale(f.sleep_h_7d, [5, 9.5], [[7, "bad"], [7.5, "warn"], [9.5, "good"]], " h", 1), "chart-sleep") : ""}
        </div>
        <div class="fm-legend small muted"><i class="lg-good">good</i><i class="lg-warn">watch</i><i class="lg-bad">act now</i></div>
        <div class="chart fm-chart"><canvas id="chart-form"></canvas></div>
      </div>
      <div class="fm-right">
        <div class="ph">How your form developed ${src(aiSrc, { mini: true })}</div>
        <div class="small fm-sum">${esc(ai.summary || f.meaning)}</div>
        <div class="ph">Focus for the next days – most progress ${src(aiSrc, { mini: true })}</div>
        <ol class="fm-focus">${(ai.focus_next_days || []).map((x) => `<li>${esc(x)}</li>`).join("") || "<li class='muted'>Appears with the next coach update.</li>"}</ol>
      </div>
    </div>`;
}

// Form tiles -> open the Data section at the matching chart and highlight it.
function gotoData(chartId) {
  const sec = $("#sec-data"), panel = document.getElementById(chartId)?.closest(".panel");
  if (!sec || !panel) return;
  if (!sec.open) sec.open = true;  // the toggle handler draws the charts
  requestAnimationFrame(() => {
    panel.scrollIntoView({ behavior: "smooth", block: "center" });
    panel.classList.remove("flash");
    void panel.offsetWidth;
    panel.classList.add("flash");
    setTimeout(() => panel.classList.remove("flash"), 2200);
  });
}
$("#form-card").addEventListener("click", (e) => { const t = e.target.closest(".fm-s[data-goto]"); if (t) gotoData(t.dataset.goto); });
$("#form-card").addEventListener("keydown", (e) => {
  const t = e.target.closest(".fm-s[data-goto]");
  if (t && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); gotoData(t.dataset.goto); }
});

function renderFormChart(s) {
  const series = (s.fitness?.series || []).slice(-28);
  if (!series.length || !$("#chart-form")) return;
  chart("chart-form", {
    data: {
      labels: series.map((x) => dateLabel(x.date)),
      datasets: [
        { type: "bar", label: "Form (TSB)", data: series.map((x) => x.tsb), order: 3, borderRadius: 2,
          backgroundColor: series.map((x) => (x.tsb < -25 ? "rgba(255,77,77,.55)" : x.tsb < -10 ? "rgba(255,178,87,.5)" : x.tsb > 5 ? "rgba(76,194,255,.5)" : "rgba(138,150,163,.45)")) },
        { type: "line", label: "Fitness (CTL)", data: series.map((x) => x.ctl), borderColor: COLORS.bike, tension: .3, pointRadius: 0, borderWidth: 2.5 },
        { type: "line", label: "Fatigue (ATL)", data: series.map((x) => x.atl), borderColor: COLORS.run, tension: .3, pointRadius: 0, borderDash: [4, 3] },
      ],
    },
    options: { scales: { x: { ticks }, y: { title: { display: true, text: "CTL / ATL / TSB" } } } },
  });
}

// ------------------------------------------------------------------ race predictor, race-day form, injury, swim, bricks
const fmtS = (s) => { if (s == null) return "–"; s = Math.round(Math.abs(s)); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`; };
const PRED_META = { ahead: ["ahead of goal", "ad-good"], on_track: ["on track", "ad-good"], behind: ["behind goal", "ad-bad"] };

function spark(vals, invert = true) {
  const v = vals.filter((x) => x != null);
  if (v.length < 2) return "";
  const lo = Math.min(...v), hi = Math.max(...v), w = 120, h = 28, span = hi - lo || 1;
  const pts = v.map((x, i) => `${(i / (v.length - 1) * w).toFixed(1)},${(invert ? (x - lo) / span * (h - 4) + 2 : h - 2 - (x - lo) / span * (h - 4)).toFixed(1)}`).join(" ");
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline points="${pts}" /></svg>`;
}

function renderPredictor(preds) {
  const el = $("#predictor-card");
  el.hidden = !preds?.length;
  if (el.hidden) return;
  el.innerHTML = `<h2>Race predictor <i data-term="predictor"></i> <span class="hint">today's fitness → race day</span> <b data-src="script"></b></h2>
    <div class="pr-list">${preds.map((p, i) => {
      const [lbl, cls] = PRED_META[p.status] || ["no goal set", ""];
      const tr = (p.trend || []).map((x) => x.s);
      const delta = tr.length > 1 ? tr.at(-1) - tr[0] : null;
      return `<div class="pr">
        <div class="pr-h"><b>${esc(p.event)}</b><span class="muted small">${esc(p.kind)} · ${p.days_out} d</span>${p.status ? `<span class="sx ${cls}">${lbl}</span>` : ""}</div>
        <div class="pr-row">
          <div><span class="muted small">Today</span><span class="pr-mid">${esc(p.predicted)}</span>${p.goal ? `<span class="small ${p.diff_s > 0 ? "neg" : "pos"}">${p.diff_s > 0 ? "+" : "−"}${fmtS(p.diff_s)} vs goal</span>` : ""}</div>
          ${p.race_day ? `<div><span class="muted small">Race day <span title="with ${p.gain_pct} % typical progress from the training left">(+${p.gain_pct} % progress)</span></span><span class="pr-big">${esc(p.race_day)}</span>${p.goal ? `<span class="small ${p.race_diff_s > 0 ? "neg" : "pos"}">${p.race_diff_s > 0 ? "+" : "−"}${fmtS(p.race_diff_s)} (${p.race_diff_pct > 0 ? "+" : ""}${p.race_diff_pct} %)</span>` : ""}</div>` : ""}
          ${p.goal ? `<div><span class="muted small">Goal</span><span class="pr-mid">${esc(p.goal)}</span>${p.needed_pct > 0 ? `<span class="small muted">needs ${p.needed_pct} % faster</span>` : ""}</div>` : ""}
        </div>
        ${p.goal && p.race_day ? `<div class="pr-gap small">${p.race_diff_s > 0
          ? `<span class="neg">Still missing <b>${fmtS(p.race_diff_s)}</b> with typical progress</span>`
          : `<span class="pos">Buffer <b>${fmtS(p.race_diff_s)}</b> with typical progress</span>`}${p.best ? ` · <span>Perfect training <b>${esc(p.best)}</b> <span class="${p.best_diff_s > 0 ? "neg" : "pos"}">(${p.best_diff_s > 0 ? "+" : "−"}${fmtS(p.best_diff_s)} vs goal)</span></span>` : ""}</div>` : ""}
        ${(p.curve || []).length > 1 ? `<div class="chart sm"><canvas id="chart-pr-${i}"></canvas></div>` : ""}
        ${p.pace_per_km ? `<div class="small">Pace ${esc(p.pace_per_km)} /km${p.goal_pace_per_km ? ` · goal pace ${esc(p.goal_pace_per_km)} /km` : ""}</div>` : ""}
        ${(p.splits || []).length ? `<div class="pr-splits">${p.splits.map((x) => `<span><i>${esc(x.leg)}</i> ${esc(x.time)}</span>`).join("")}</div>` : ""}
        ${tr.length > 1 ? `<div class="pr-trend">${spark(tr)}<span class="small ${delta < 0 ? "pos" : delta > 0 ? "neg" : ""}">${delta < 0 ? "▲ faster" : delta > 0 ? "▼ slower" : "="} ${fmtS(delta)} since ${dateLabel(p.trend[0].date)}</span></div>` : ""}
        ${(p.levers || []).length ? `<details class="pr-lev"${p.status === "behind" ? " open" : ""}><summary>${p.status === "behind" ? "How to get back on track" : "How to stay on track"}</summary><ol>${p.levers.map((l) => `<li><b>${esc(l.area)}:</b> ${esc(l.step)}</li>`).join("")}</ol></details>` : ""}
        <details class="pr-more"><summary class="small">How it's calculated</summary><ul class="small">${(p.sources || []).map((x) => `<li>${esc(x.source)}: ${esc(x.time)}</li>`).join("")}${(p.notes || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>
      </div>`;
    }).join("")}</div>`;
  el.querySelectorAll("[data-src]").forEach((x) => { x.outerHTML = src(x.dataset.src); });
}

function renderPredictorCharts(preds) {
  (preds || []).forEach((p, i) => {
    if (!$(`#chart-pr-${i}`) || !(p.curve || []).length) return;
    const past = (p.trend || []).filter((x) => x.date < p.curve[0].date);
    const dates = [...past.map((x) => x.date), ...p.curve.map((x) => x.date)];
    const n = past.length, at = (k) => dates.map((_, j) => (j >= n ? p.curve[j - n][k] : null));
    const pastSeries = dates.map((_, j) => (j < n ? past[j].s : j === n ? p.curve[0].typical_s : null));
    chart(`chart-pr-${i}`, {
      type: "line",
      data: {
        labels: dates.map(dateLabel),
        datasets: [
          ...(n ? [{ label: "Predicted (past)", data: pastSeries, borderColor: COLORS.muted, spanGaps: true, tension: .3, noLabel: true }] : []),
          { label: "Typical progress", data: at("typical_s"), borderColor: COLORS.run, borderDash: [5, 4], borderWidth: 2, tension: .3 },
          { label: "Perfect training", data: at("perfect_s"), borderColor: COLORS.green, borderDash: [2, 3], borderWidth: 2, tension: .3 },
          ...(p.goal_s ? [{ label: `Goal ${p.goal}`, data: dates.map(() => p.goal_s), borderColor: COLORS.amber, borderWidth: 1.2, noLabel: true }] : []),
        ],
      },
      options: {
        scales: { x: { ticks }, y: { reverse: true, ticks: { callback: (v) => fmtSec(v), stepSize: 300 }, title: { display: true, text: "finish time (faster ↑)" } } },
        plugins: { valueLabels: { fmt: (v) => fmtSec(v) }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtSec(c.parsed.y)}${p.goal_s && !/^Goal/.test(c.dataset.label) ? ` (${c.parsed.y > p.goal_s ? "+" : "−"}${fmtSec(Math.abs(c.parsed.y - p.goal_s))} vs goal)` : ""}` } } },
      },
    });
  });
}

const PROJ_META = { on_target: ["fresh on race day", "ad-good"], too_tired: ["too tired on race day", "ad-bad"], too_fresh: ["too fresh – fitness lost", "ad-warn"] };

function renderProjection(p) {
  const el = $("#projection-card");
  el.hidden = !p?.days?.length;
  if (el.hidden) return;
  const [lbl, cls] = PROJ_META[p.state] || [p.state, ""];
  el.innerHTML = `<h2>Race-day form <i data-term="pmc"></i> <span class="hint">${esc(p.event)} · projected from ${esc(p.basis)}</span> <b data-src="script"></b></h2>
    <div class="pj-k"><span class="sx ${cls}">${lbl}</span><span>Form (TSB) <b>${num(p.race_day?.tsb, 0)}</b> <span class="muted">target +${p.target_tsb[0]} to +${p.target_tsb[1]}</span></span>
      <span>Fitness (CTL) <b>${num(p.race_day?.ctl, 0)}</b> <span class="muted">${p.ctl_change >= 0 ? "+" : ""}${num(p.ctl_change, 0)} from today</span></span></div>
    <div class="chart"><canvas id="chart-proj"></canvas></div><p class="small">${esc(p.advice || "")}</p>`;
  el.querySelectorAll("[data-src]").forEach((x) => { x.outerHTML = src(x.dataset.src); });
}

function renderProjectionChart(s) {
  const p = s.projection;
  if (!p?.days?.length || !$("#chart-proj")) return;
  const hist = (s.fitness?.series || []).slice(-42);
  const rows = [...hist.map((x) => ({ ...x, real: true })), ...p.days];
  const n = hist.length;
  const at = (k, real) => rows.map((x, i) => (real ? (i < n ? x[k] : null) : (i >= n - 1 ? x[k] : null)));
  chart("chart-proj", {
    data: {
      labels: rows.map((x) => dateLabel(x.date)),
      datasets: [
        { type: "line", label: "Target form", data: rows.map(() => p.target_tsb[1]), borderColor: "transparent", pointRadius: 0, noLabel: true },
        { type: "line", label: "Target form low", data: rows.map(() => p.target_tsb[0]), borderColor: "transparent", backgroundColor: "rgba(62,207,122,.12)", fill: "-1", pointRadius: 0, noLabel: true },
        { type: "line", label: "Fitness (CTL)", data: at("ctl", true), borderColor: COLORS.bike, borderWidth: 2.5, tension: .3 },
        { type: "line", label: "Fitness projected", data: at("ctl", false), borderColor: COLORS.bike, borderDash: [5, 4], tension: .3 },
        { type: "line", label: "Form (TSB)", data: at("tsb", true), borderColor: COLORS.amber, tension: .3 },
        { type: "line", label: "Form projected", data: at("tsb", false), borderColor: COLORS.amber, borderDash: [5, 4], tension: .3 },
      ],
    },
    options: {
      scales: { x: { ticks }, y: { title: { display: true, text: "CTL / TSB" } } },
      plugins: { legend: { labels: { filter: (it) => !/^Target/.test(it.text) } }, valueLabels: { off: true } },
    },
  });
}

function renderInjury(inj) {
  const box = $("#injury"), el = $("#injury-card");
  const warns = inj?.warnings || [];
  const high = warns.filter((w) => w.level === "high");
  box.hidden = !high.length;
  if (high.length) {
    box.className = "ill-warn ill-high";
    box.innerHTML = `<b>🦵 Injury risk: ${high.map((w) => esc(w.title)).join(" · ")}</b> ${src("script", { mini: true })}
      <ul>${high.map((w) => `<li>${esc(w.detail)} ${esc(w.advice)}</li>`).join("")}</ul>`;
  }
  el.hidden = !inj;
  if (!inj) return;
  const lv = { low: ["low", "ad-good"], warn: ["raised", "ad-warn"], high: ["high", "ad-bad"] }[inj.level] || [inj.level, ""];
  el.innerHTML = `<h2>Injury risk <i data-term="injury"></i> <span class="hint">running load &amp; shoes</span> <b data-src="script"></b> <span class="sx ${lv[1]}">${lv[0]}</span></h2>
    <div class="ij-k"><span>Run 7 d <b>${num(inj.run_km_7d, 0)} km</b></span><span>4-week avg <b>${num(inj.run_km_avg_4w, 0)} km</b></span><span>Longest 7 d <b>${num(inj.longest_run_7d, 1)} km</b></span></div>
    ${warns.length ? `<ul class="ij-w">${warns.map((w) => `<li class="ij-${w.level}"><b>${esc(w.title)}</b> ${esc(w.detail)}<br><span class="muted">${esc(w.advice)}</span></li>`).join("")}</ul>`
      : `<p class="small">No warning signs: running distance and load grow steadily.</p>`}
    ${(inj.shoes || []).length ? `<div class="ph">Shoes</div>${inj.shoes.map((g) => `<div class="ij-shoe" title="${num(g.km, 0)} of about ${num(g.limit_km, 0)} km">
      <span>${esc(g.name)}</span><span class="ij-bar"><i style="width:${Math.min(100, g.pct)}%" class="${g.pct >= 100 ? "bad" : g.pct >= 75 ? "warn" : ""}"></i></span><b>${num(g.km, 0)} km</b></div>`).join("")}` : ""}`;
  el.querySelectorAll("[data-src]").forEach((x) => { x.outerHTML = src(x.dataset.src); });
}

function renderSwim(sw) {
  const el = $("#swim-card");
  el.hidden = !sw;
  if (!sw) return;
  const tr = sw.trend || {};
  const t = (k, label, unit, lowerBetter) => {
    const x = tr[k];
    if (!x) return "";
    const d = x.before != null && Math.abs(x.recent - x.before) >= (k === "pace" ? 0.01 : 0.5) ? x.recent - x.before : null;
    const good = d == null || lowerBetter == null ? "" : (lowerBetter ? d < 0 : d > 0) ? "pos" : d ? "neg" : "";
    return `<span>${label} <b>${k === "pace" ? fmtS(x.recent * 60) : num(x.recent, 0)}</b>${unit}${d != null ? ` <i class="${good}">${d > 0 ? "+" : "−"}${k === "pace" ? fmtS(d * 60) : num(Math.abs(d), 1)}</i>` : ""}</span>`;
  };
  el.innerHTML = `<h2>Swim technique <i data-term="css"></i> <span class="hint">last 28 d vs before</span> <b data-src="script"></b></h2>
    <div class="ij-k"><span>Critical swim speed (CSS) <b>${esc(sw.css || "–")}</b> /100 m <span class="muted small">${esc(sw.css_source || "")}</span></span>${t("pace", "Pace", " /100 m", true)}${t("swolf", "SWOLF", "", true)}${t("stroke_rate", "Stroke rate", " /min", null)}</div>
    ${(sw.paces || []).length ? `<table class="sw-p">${sw.paces.map((x) => `<tr><td>${esc(x.name)}</td><td>${esc(x.pace)} /100 m</td></tr>`).join("")}</table>` : ""}
    <ul class="ins-tips">${(sw.tips || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
    ${(sw.recent || []).length ? `<div class="small muted">Recent: ${sw.recent.slice(0, 4).map((r) => `${dateLabel(r.date)} ${num(r.km, 1)} km @ ${esc(r.pace || "–")}${r.swolf ? ` · SWOLF ${num(r.swolf, 0)}` : ""}${r.stroke_rate ? ` · ${num(r.stroke_rate, 0)}/min` : ""}`).join(" · ")}</div>` : ""}`;
  el.querySelectorAll("[data-src]").forEach((x) => { x.outerHTML = src(x.dataset.src); });
}

function renderBricks(b) {
  const el = $("#brick-card");
  el.hidden = !b;
  if (!b) return;
  el.innerHTML = `<h2>Brick sessions <i data-term="brick"></i> <span class="hint">bike straight into a run</span> <b data-src="script"></b></h2>
    <div class="ij-k"><span>Last 8 weeks <b>${b.count_8w}</b></span><span>Total <b>${b.count_total}</b></span>${b.fade_pct != null ? `<span>Run off the bike <b class="${b.fade_pct > 8 ? "neg" : "pos"}">${b.fade_pct > 0 ? "+" : ""}${b.fade_pct} %</b> <span class="muted small">pace vs normal runs at the same heart rate</span></span>` : ""}</div>
    ${(b.recent || []).length ? `<table class="sw-p">${b.recent.map((r) => `<tr><td>${dateLabel(r.date)}</td><td>🚴 ${fmtMin(r.bike_min)} → 🏃 ${fmtMin(r.run_min)} @ ${esc(r.run_pace || "–")} /km</td><td>${r.fade_pct != null ? `${r.fade_pct > 0 ? "+" : ""}${r.fade_pct} %` : ""}</td></tr>`).join("")}</table>` : ""}
    <ul class="ins-tips">${(b.tips || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  el.querySelectorAll("[data-src]").forEach((x) => { x.outerHTML = src(x.dataset.src); });
}

// ------------------------------------------------------------------ push notifications (web push, service worker)
const isIos = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const standalone = window.matchMedia?.("(display-mode: standalone)").matches || navigator.standalone === true;
const pushSupported = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
let swReg = null;
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").then((r) => { swReg = r; }).catch((e) => console.warn("service worker", e));

const b64u = (s) => { const b = atob((s + "=".repeat((4 - (s.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/")); return Uint8Array.from(b, (c) => c.charCodeAt(0)); };
const deviceName = () => (isIos ? "iPhone/iPad" : /Android/.test(navigator.userAgent) ? "Android" : /Mac/.test(navigator.platform) ? "Mac" : /Win/.test(navigator.platform) ? "Windows" : "Browser") + (standalone ? " app" : "");

async function currentSub() {
  if (!pushSupported()) return null;
  const reg = swReg || await navigator.serviceWorker.getRegistration();
  return reg ? reg.pushManager.getSubscription() : null;
}

async function renderPush() {
  const p = (session.data || {}).push || {};
  const msg = $("#push-msg");
  $("#push-ios").hidden = !(isIos && !standalone);
  const sub = await currentSub().catch(() => null);
  const ok = dispatchOk() && !$("#feel-send").disabled;
  const supported = pushSupported();
  $("#push-on").disabled = !ok || !supported;
  $("#push-on").textContent = sub ? "🔔 Renew on this device" : "🔔 Turn on";
  $("#push-off").disabled = !ok || !sub;
  $("#push-test").disabled = !ok || !p.devices;
  const perm = "Notification" in window ? Notification.permission : "unsupported";
  msg.textContent = !supported ? (isIos ? "Not available in this browser tab – add the dashboard to your home screen first." : "This browser does not support push messages.")
    : perm === "denied" ? "Notifications are blocked for this site – allow them in the browser / phone settings."
    : `${sub ? "On for this device" : "Off on this device"} · ${p.devices || 0} device${p.devices === 1 ? "" : "s"} registered${p.last ? ` · last: ${p.last.message}` : ""}`;
  $("#push-recent").innerHTML = (p.recent || []).slice(0, 5).map((m) => `<li><b>${esc(m.title)}</b> <span class="muted">${dateLabel(m.date)}</span><br>${esc(m.body)}</li>`).join("");
}

async function pushRequest(action, extra = {}) {
  const pushId = Math.random().toString(36).slice(2, 10);
  $("#settings").close();
  setBusy(true);
  progress(2, action === "subscribe" ? "Registering this device for notifications…" : action === "test" ? "Sending a test message…" : "Turning notifications off…", "", "feel");
  try {
    const push_enc = JSON.stringify(await encrypt({ action, id: pushId, device: deviceName(), ...extra }, session.password));
    runJob(await startRun({ push_enc, no_ai: "true" }, { kind: "push", pushId, label: "Updating notifications…" }));
  } catch (ex) { feelError(ex, { kind: "push" }); }
}

$("#push-on").addEventListener("click", async () => {
  const msg = $("#push-msg");
  try {
    if ((await Notification.requestPermission()) !== "granted") { msg.textContent = "Permission not given – notifications stay off."; return; }
    const res = await fetch("push-key.json", { cache: "no-store" });
    const key = res.ok ? (await res.json()).key : null;
    if (!key) { msg.textContent = "Push is not set up on the server yet (VAPID_PRIVATE_KEY secret, see README)."; return; }
    const reg = swReg || await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    const same = sub && sub.options?.applicationServerKey && btoa(String.fromCharCode(...new Uint8Array(sub.options.applicationServerKey))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") === key;
    if (sub && !same) { await sub.unsubscribe(); sub = null; }
    sub ||= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64u(key) });
    await pushRequest("subscribe", { sub: sub.toJSON() });
  } catch (ex) { msg.textContent = `Could not turn on notifications: ${ex.message || ex}`; }
});
$("#push-test").addEventListener("click", () => pushRequest("test"));
$("#push-off").addEventListener("click", async () => {
  const sub = await currentSub().catch(() => null);
  if (!sub) return;
  const endpoint = sub.endpoint;
  await sub.unsubscribe().catch(() => {});
  await pushRequest("unsubscribe", { endpoint });
});

// ------------------------------------------------------------------ illness check
function renderIllness(ill) {
  const el = $("#illness");
  el.hidden = !ill || ill.level === "low";
  if (el.hidden) return;
  el.className = `ill-warn ill-${ill.level}`;
  el.innerHTML = `<b>🤒 ${ill.level === "high" ? "Strong" : "Some"} signs you may be getting ill</b> ${src("script", { mini: true })}
    <ul>${(ill.signals || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul><div>${esc(ill.advice || "")}</div>`;
}

// ------------------------------------------------------------------ planned vs done
const AD_META = { hit: ["✓", "done as planned"], partial: ["◐", "partly done (shorter or other sport)"], missed: ["✗", "missed"],
  open: ["○", "still open today"], rest: ["–", "rest day"], extra: ["+", "unplanned training"], none: ["·", "no plan"] };

function renderAdherence(adh, todayIso) {
  const el = $("#adherence-card");
  el.hidden = !adh?.days?.length;
  if (el.hidden) return;
  const days = adh.days.slice(-14);
  const cell = (r) => {
    const [ic, lbl] = AD_META[r.status] || ["·", r.status];
    const done = Math.round((r.done || []).reduce((a, x) => a + (x.duration_min || 0), 0));
    const p = r.planned || {};
    const tip = `${dateLabel(r.date)} · ${lbl}\nPlanned: ${p.title ? `${p.title} (${p.sport}, ${fmtMin(p.duration_min)})` : "–"}\nDone: ${(r.done || []).map((x) => `${x.name} (${fmtMin(x.duration_min)})`).join(", ") || "–"}`;
    return `<div class="ad-d ad-${r.status}${r.date === todayIso ? " today" : ""}" title="${esc(tip)}">
      <span class="ad-w">${new Date(r.date + "T12:00:00").toLocaleDateString(undefined, { weekday: "short" })}</span><b>${ic}</b>
      <span class="ad-m">${p.sport && p.sport !== "rest" ? `${done}/${p.duration_min || 0}′` : done ? `${done}′` : ""}</span></div>`;
  };
  const weeks = (adh.weeks || []).filter((w) => w.rate != null).slice(-4);
  const cls = (v) => (v >= 80 ? "ad-good" : v >= 60 ? "ad-warn" : "ad-bad");
  el.innerHTML = `<h2>Planned vs done <span class="hint">last 14 days · coach plan vs Garmin</span> <b data-src="script"></b>
      ${adh.rate != null ? `<span class="sx ${cls(adh.rate)}">${adh.rate}% done · 28 d</span>` : ""}</h2>
    <div class="ad-grid">${days.map(cell).join("")}</div>
    <div class="ad-foot">${weeks.map((w) => `<span class="sx ${cls(w.rate)}" title="${w.hit} done, ${w.partial} partly, ${w.missed} missed">week of ${dateLabel(w.week)} <b>${w.rate}%</b></span>`).join("")}
      <span class="ad-legend">${["hit", "partial", "missed", "rest", "extra"].map((k) => `<span class="ad-${k}"><b>${AD_META[k][0]}</b> ${AD_META[k][1].split(" (")[0]}</span>`).join("")}</span></div>`;
  el.querySelectorAll("[data-src]").forEach((x) => { x.outerHTML = src(x.dataset.src); });
}

// ------------------------------------------------------------------ season plan
function renderSeason(season) {
  const weeks = season?.weeks || [];
  if (!weeks.length) return;
  const col = (w) => (PHASE_META[w.phase] || [w.phase, "#56616d"])[1];
  chart("chart-season", {
    data: {
      labels: weeks.map((w) => dateLabel(w.week)),
      datasets: [
        { type: "bar", label: "Target h", data: weeks.map((w) => w.target_h), backgroundColor: weeks.map((w) => col(w) + (w.current ? "ff" : w.down_week ? "55" : "99")),
          borderColor: weeks.map((w) => (w.current ? "#fff" : "transparent")), borderWidth: weeks.map((w) => (w.current ? 2 : 0)), borderRadius: 2, order: 2, noLabel: true },
        { type: "line", label: "Actual h", data: weeks.map((w) => (w.current && !w.actual_h ? null : w.actual_h ?? null)), borderColor: "#e6edf3", pointRadius: 2, order: 1 },
      ],
    },
    options: {
      scales: { x: { ticks }, y: { title: { display: true, text: "hours / week" }, beginAtZero: true } },
      plugins: {
        legend: { display: false }, valueLabels: { off: true },
        tooltip: { callbacks: {
          title: (it) => { const w = weeks[it[0].dataIndex]; return `Week of ${dateLabel(w.week)}${w.current ? " (this week)" : ""}`; },
          afterTitle: (it) => { const w = weeks[it[0].dataIndex]; return `${(PHASE_META[w.phase] || [w.phase])[0]} · ${w.event}${w.down_week ? " · recovery week" : ""}`; },
        } },
      },
    },
  });
  const phases = [...new Set(weeks.map((w) => w.phase))];
  $("#season-legend").innerHTML = phases.map((p) => `<span><i style="background:${(PHASE_META[p] || [p, "#56616d"])[1]}"></i>${esc((PHASE_META[p] || [p])[0])}</span>`).join("")
    + `<span><i style="background:#e6edf3;height:2px"></i>actual</span><span>faded = recovery week · outlined = this week · base ${season.weekly_hours} h/week</span>`;
}

// ------------------------------------------------------------------ training zones
function renderZones(z) {
  const el = $("#zones-card");
  if (!z) { el.hidden = true; return; }
  const range = (lo, hi, u = "") => (lo == null ? `< ${hi}${u}` : hi == null ? `> ${lo}${u}` : `${lo}–${hi}${u}`);
  const pace = (f, s) => (f == null ? `faster than ${s}` : s == null ? `slower than ${f}` : `${f}–${s}`);
  const table = (title, sub, rows, fmt) => rows?.length ? `<div class="zn"><div class="ph">${title}</div><div class="small">${sub}</div>
    <table>${rows.map((r) => `<tr><td class="zn-z zn-${r.zone}">${r.zone}</td><td>${esc(r.name)}</td><td class="zn-v">${fmt(r)}</td></tr>`).join("")}</table></div>` : "";
  const run = z.run || {}, bike = z.bike || {};
  el.innerHTML = `<h2>Training zones <span class="hint">recalculated every update</span> <b data-src="script"></b></h2>
    <div class="zn-grid">
      ${table("Run heart rate", `Lactate threshold heart rate (LTHR) ${run.lthr ?? "–"} bpm · ${esc(run.lthr_source || "")}`, run.hr, (r) => range(r.lo, r.hi, " bpm"))}
      ${table("Run pace /km", `Threshold pace ${esc(run.threshold_pace || "–")} · ${esc(run.pace_source || "")}`, run.pace, (r) => pace(r.fast, r.slow))}
      ${table("Bike power", `Functional threshold power (FTP) ${bike.ftp ?? "–"} W · ${esc(bike.ftp_source || "")}`, bike.power, (r) => range(r.lo, r.hi, " W"))}
      ${table("Bike heart rate", "Run zones × 0.95 (cycling heart rate runs lower)", bike.hr, (r) => range(r.lo, r.hi, " bpm"))}
    </div>${z.swim?.css ? `<div class="small">Swim: critical swim speed (CSS) ${esc(z.swim.css)} /100 m</div>` : ""}`;
  el.querySelectorAll("[data-src]").forEach((x) => { x.outerHTML = src(x.dataset.src); });
}
