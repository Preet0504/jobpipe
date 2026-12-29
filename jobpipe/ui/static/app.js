const PHASES = ["opening form", "attaching resume", "answering questions", "submitting", "confirming"];
const ICONS = {
  "opening form": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/>',
  "attaching resume": '<path d="M21 11.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l8.6-8.6a3.3 3.3 0 0 1 4.7 4.7l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4l7.9-7.9"/>',
  "answering questions": '<path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  "submitting": '<path d="M22 2 11 13M22 2l-7 20-4-9-9-4Z"/>',
  "confirming": '<path d="M21 12a9 9 0 1 1-6.2-8.55"/><path d="M8.5 12.5l2.5 2.5 5-6"/>',
  "your turn": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
};
const PLATFORM = {greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workable: "Workable", workday: "Workday", smartrecruiters: "SmartRecruiters"};
const RESULT = {
  applied: ["ok", "Applied", "✓"], unconfirmed: ["sent", "Sent, not confirmed", "✉"], needs_info: ["parked", "Needs your answer", "↓"],
  captcha: ["parked", "Needs you at a check", "↓"], failed: ["bad", "Didn't go through", "✕"], blocked: ["bad", "Blocked by the site", "✕"],
  closed: ["bad", "Posting is gone", "✕"], duplicate: ["bad", "Already applied", "✕"],
};
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const safeUrl = u => /^https?:\/\//.test(u || "") ? u : null;
const fmt = n => n.toLocaleString();
const clock = ms => { const s = Math.max(0, Math.floor(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

const slots = {}, jobSlot = {};  // slot -> card state, job id -> slot
let slotCount = 4, mode = "live", run = {applied: 0}, cards = {}, lastState = null;
const jobLive = {};          // job id -> what the page last heard about it: {text, turn}
const finishedIds = new Set(); // jobs whose window has closed since this page opened
const expanded = new Set();  // lists you chose to show in full
const loadedAt = Date.now();
let handoff = null;          // the job open in jobpipe's own window right now
let health = [];             // the readiness checks, as last asked

function toast(text, tone) {
  const t = el("div", "toast" + (tone ? " " + tone : ""), text);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), 7000);
}

function noteLive(ev) {
  const j = jobLive[ev.job.id] = jobLive[ev.job.id] || {};
  if (ev.kind === "start") { finishedIds.delete(ev.job.id); Object.assign(j, {text: "Opening the form…", turn: false}); }
  else if (ev.kind === "step") { j.turn = false; j.text = ev.phase === "answering questions" && ev.n ? `Answering questions (${ev.n} of ${ev.of})…` : ev.phase[0].toUpperCase() + ev.phase.slice(1) + "…"; }
  else if (ev.kind === "attention" && ev.why === "your_turn") Object.assign(j, {text: ev.message, turn: true});
  else if (ev.kind === "done") { finishedIds.add(ev.job.id); Object.assign(j, {text: "", turn: false}); }
  repaintHandoff();
}

function handoffDone(job, ev) {
  if (ev.status === "applied") toast(`✓ Applied to ${job.company}. jobpipe saw the confirmation page.`, "good");
  else if (ev.status === "unconfirmed") toast(`${job.company}: no confirmation page seen. If you pressed Submit, the confirmation email will settle it.`, "info");
  else toast(`${job.company} is back on your list: ${ev.reason || ev.status}`, "warn");
}

function repaintHandoff() {
  const host = document.getElementById("handoff");
  if (!handoff) { host.replaceChildren(); return; }
  const live = jobLive[handoff.id] || {text: "Opening the form…"};
  let box = host.firstChild;
  if (!box || box.dataset.id !== handoff.id) {
    box = el("div", "live"); box.dataset.id = handoff.id;
    const body = el("div", ""); body.append(el("div", "title", `${handoff.company} · ${handoff.title}`));
    box.msg = el("div", "msg"); box.more = el("div", "more", "A browser window opened with your saved answers in it. Finish there and press Submit. jobpipe sees the confirmation page and carries on.");
    body.append(box.msg, box.more); box.append(el("span", "pip"), body);
    host.replaceChildren(box);
  }
  box.classList.toggle("turn", !!live.turn);
  box.msg.textContent = live.text || "Working…";
  box.more.hidden = !live.turn;
}

function onEvent(ev) {
  if (ev.kind === "reset") { for (const k in slots) delete slots[k]; for (const k in jobSlot) delete jobSlot[k]; run = {applied: 0}; return; }
  const job = ev.job, t = ev.t * 1000;
  if (job && job.id && ev.kind !== "handoff_error") noteLive(ev);
  if (ev.kind === "start") {
    slots[ev.slot] = {job, phase: -1, started: t, result: null, handoff: !!ev.handoff};
    jobSlot[job.id] = ev.slot; slotCount = Math.max(slotCount, ev.slot + 1);
  } else if (ev.kind === "step" && job && jobSlot[job.id] != null) {
    const s = slots[jobSlot[job.id]]; if (!s) return;
    s.phase = Math.max(s.phase, PHASES.indexOf(ev.phase)); s.n = ev.n; s.of = ev.of; s.page = ev.page;
  } else if (ev.kind === "done" && job) {
    const s = slots[ev.slot]; if (!s) return;
    s.result = {status: ev.status, reason: ev.reason, until: t + 5000}; s.turn = null;
    if (ev.status === "applied") run.applied++;
    if (s.handoff && t >= loadedAt - 2000) handoffDone(job, ev);
    if (handoff && handoff.id === job.id) { handoff = null; repaintHandoff(); }
    refreshSoon();
  } else if (ev.kind === "attention") {
    if (ev.why === "your_turn") { const s = job && slots[jobSlot[job.id]]; if (s) s.turn = ev.message; }
    else refreshSoon();
  } else if (ev.kind === "handoff_error" && job) {
    finishedIds.add(job.id); if (handoff && handoff.id === job.id) { handoff = null; repaintHandoff(); }
    if (ev.t * 1000 >= loadedAt - 2000) toast("Could not open it: " + ev.message, "warn");
    refreshSoon();
  }
}

function card(i) {
  if (cards[i]) return cards[i];
  const c = el("div", "card idle");
  c.append(el("div", "idle-text", `Worker ${i + 1} · waiting for a job`));
  return cards[i] = {root: c};
}

function paint() {
  const now = Date.now(), host = document.getElementById("workers");
  for (let i = 0; i < slotCount; i++) {
    const c = card(i); if (!c.root.isConnected) host.append(c.root);
    let s = slots[i];
    if (s && s.result && now > s.result.until) { delete slots[i]; s = null; }
    const view = !s ? "idle" : s.result ? "result:" + s.result.status : "working";
    const sig = view + (s ? s.job.id + s.phase + (s.n || "") + (s.turn || "") : "");
    if (c.sig !== sig) {
      c.sig = sig; c.root.replaceChildren();
      if (!s) { c.root.className = "card idle"; c.root.append(el("div", "idle-text", `Worker ${i + 1} · waiting for a job`)); continue; }
      const top = el("div", "top"); top.append(el("span", "", s.handoff ? "With you" : `Worker ${i + 1}`), el("span", "ats", PLATFORM[s.job.ats] || s.job.ats || ""));
      c.root.append(top, el("div", "company", s.job.company), el("div", "role", s.job.title));
      const steps = el("div", "steps");
      for (let k = 0; k < PHASES.length; k++) steps.append(el("i", s.result ? "" : k < s.phase ? "done" : k === s.phase ? "now" : ""));
      if (s.result) {
        const [tone, label, mark] = RESULT[s.result.status] || ["bad", s.result.status, "•"];
        c.root.className = "card " + tone;
        c.root.append(el("div", "result", `${mark} ${label}`));
        if (s.result.reason) c.root.append(el("div", "reason", s.result.reason));
        c.root.append(steps);
      } else {
        c.root.className = "card working" + (s.turn ? " turn" : "");
        const word = s.turn ? "your turn" : s.phase < 0 ? "starting" : PHASES[s.phase];
        const ph = el("div", "phase p-" + (word.split(" ")[0]));
        const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        icon.setAttribute("viewBox", "0 0 24 24"); icon.innerHTML = ICONS[word] || ICONS["opening form"];
        const label = el("span", "", word);
        if (word === "answering questions") { const d = el("span", "typing"); d.append(el("i"), el("i"), el("i")); label.append(d); }
        ph.append(icon, label);
        if (s.n && !s.turn) ph.append(el("span", "detail", `${s.n} of ${s.of}`));
        c.root.append(ph);
        if (s.turn) c.root.append(el("div", "reason", s.turn));
        c.root.append(steps);
      }
      const foot = el("div", "foot"); c.time = el("span", "", ""); foot.append(c.time);
      if (!s.result) {  // its tab is open in jobpipe's window: raise that one, never open the posting in this browser
        const b = el("button", "btn", "Show window"); b.title = "Brings this application's tab to the front in jobpipe's own browser window.";
        b.onclick = async () => { try { await api("/api/show", {id: s.job.id}); toast("Raised in jobpipe's window.", "info"); } catch (e) { toast(e.message, "warn"); } };
        foot.append(b);
      }
      c.root.append(foot);
    }
    if (s && c.time) c.time.textContent = clock((s.result ? s.result.until - 5000 : now) - s.started);
  }
}

async function api(path, body, raw) {
  const opts = raw ? {method: "POST", headers: {"x-jobpipe": "1", "content-type": "application/octet-stream"}, body: raw}
    : body !== undefined ? {method: "POST", headers: {"content-type": "application/json", "x-jobpipe": "1"}, body: JSON.stringify(body)} : {};
  const r = await fetch(path, opts);
  if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(typeof j.detail === "string" ? j.detail : j.error || `${path} ${r.status}`); }
  return r.json();
}

// ---------- pages: Home, Dashboard, Tracker, Profile (the address after # says which) ----------
const VIEWS = ["home", "dashboard", "tracker", "profile"];
let view = "home";
function route() {
  const [, name, sub] = (location.hash || "#/home").split("/");
  view = VIEWS.includes(name) ? name : "home";
  for (const v of VIEWS) document.getElementById("view-" + v).hidden = v !== view;
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.dataset.view === view));
  if (view === "profile" && window.profilePage) window.profilePage.show(sub);
  if (view === "tracker") loadTracker();
  if (view === "dashboard") loadState();
  window.scrollTo(0, 0);
}
addEventListener("hashchange", route);
const goto = path => { location.hash = "#/" + path; };

let soon = null;
function refreshSoon() { clearTimeout(soon); soon = setTimeout(() => { loadInbox(); loadState(); loadTracker(); }, 700); }

async function startHandoff(job, btn) {
  btn.disabled = true;
  try {
    await api("/api/finish", {id: job.id});
    finishedIds.delete(job.id); handoff = {...job}; repaintHandoff(); toast(`Opening ${job.company}…`); loadInbox();
  } catch (e) { btn.disabled = false; toast(e.message, "warn"); }
}

// One job and the one way to deal with it: jobpipe's own window, filled in with your answers.
function jobRow(job, busy) {
  const row = el("div", "job"); row.dataset.id = job.id;
  const name = el("div", "name"); name.append(el("b", "", job.company), el("span", "", " · " + job.title));
  const acts = el("div", "acts");
  if (job.can_open !== false) {
    const fill = el("button", "btn main", "Open filled-in form");
    fill.title = busy ? busy + " This works again when it finishes." : "Opens a browser window with your saved answers already in. You finish it and press Submit; jobpipe sees the confirmation and carries on.";
    fill.disabled = !!busy || !!handoff;
    fill.onclick = () => startHandoff(job, fill);
    acts.append(fill);
  } else acts.append(el("span", "hint", "jobpipe can't open this site's form yet"));
  row.append(name, acts);
  return row;
}

function jobList(key, jobs, busy, lead) {
  const box = el("div", "who"); box.append(el("div", "sub", lead));
  (expanded.has(key) ? jobs : jobs.slice(0, 3)).forEach(j => box.append(jobRow(j, busy)));
  if (jobs.length > 3 && !expanded.has(key)) {
    const more = el("button", "btn", `Show all ${jobs.length}`); more.onclick = () => { expanded.add(key); loadInbox(); };
    box.append(more);
  }
  return box;
}

const boxes = {};  // question key -> its card, kept between refreshes so a half-typed answer is never wiped

function whoLine(q, busy) {
  const n = q.jobs.length;
  return jobList("q:" + q.key, q.jobs, busy, n === 1 ? "1 application is waiting on this. Open it in jobpipe's window:" : `${n} applications are waiting on this. Open them in jobpipe's window:`);
}

function questionCard(q, busy) {
  const box = el("div", "q"); box.dataset.key = q.key;
  box.append(el("h3", "", q.question)); box.who = whoLine(q, busy); box.append(box.who);
  let value = "";
  const save = el("button", "save", "Save answer"); save.disabled = true;
  const row = el("div", "row");
  if (q.options.length) {
    const chips = el("div", "chips");
    q.options.forEach(o => { const b = el("button", "chip", o); b.onclick = () => { value = o; save.disabled = false; chips.querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x === b)); }; chips.append(b); });
    box.append(chips);
  } else {
    const input = el("input"); input.type = "text"; input.placeholder = "Your answer";
    input.oninput = () => { value = input.value.trim(); save.disabled = !value; };
    input.onkeydown = e => { if (e.key === "Enter" && value) save.click(); };
    row.append(input);
  }
  save.onclick = async () => {
    save.disabled = true;
    try {
      const r = await api("/api/answer", {key: q.key, answer: value});
      box.dataset.saved = "1";
      row.replaceChildren(el("span", "saved", r.when === "next run" ? `Saved. ${r.retrying} job${r.retrying === 1 ? "" : "s"} will retry on the next run.` : `Saved. Retrying ${r.retrying} now.`));
      setTimeout(() => { box.remove(); delete boxes[q.key]; loadInbox(); }, 3000);
    } catch (e) { save.disabled = false; row.append(el("span", "reason", "Could not save: " + e.message)); }
  };
  row.append(save); box.append(row);
  return box;
}

const STAGES = [["all", "All"], ["interview", "Interview"], ["offer", "Offer"], ["assessment", "Assessment"], ["applied", "Applied"], ["rejected", "Rejected"]];
const STAGE_LABEL = {applied: "Applied", assessment: "Assessment", interview: "Interview", offer: "Offer", rejected: "Rejected"};
let track = {rows: [], counts: {}}, stage = "all", query = "", showAll = false, searchBox = null;
let when = "all", from = "", to = "", whenBox = null;  // the date filter works on the last update: the newest email, or the day you applied
const WHEN = [["all", "Any time"], ["7", "Last 7 days"], ["30", "Last 30 days"], ["90", "Last 90 days"], ["custom", "Choose dates…"]];
const isoDaysAgo = n => { const d = new Date(Date.now() - n * 864e5); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
function inWindow(r) {
  const day = r.activity || r.date || "";
  if (when === "all") return true;
  if (when === "custom") return (!from || day >= from) && (!to || day <= to);
  return day >= isoDaysAgo(Number(when));
}

function paintTracker() {
  const bar = document.getElementById("stages");
  if (!searchBox) { searchBox = el("input"); searchBox.type = "text"; searchBox.placeholder = "Search company or role"; searchBox.oninput = () => { query = searchBox.value.trim().toLowerCase(); showAll = false; paintTracker(); }; }
  if (!whenBox) {
    whenBox = el("div", "when");
    const sel = el("select"); sel.title = "Filter by the date of the latest email, or the day you applied";
    WHEN.forEach(([v, l]) => { const o = el("option", "", l); o.value = v; sel.append(o); });
    const a = el("input"), b = el("input"); a.type = b.type = "date"; a.title = "From"; b.title = "To"; a.hidden = b.hidden = true;
    const change = () => { when = sel.value; from = a.value; to = b.value; a.hidden = b.hidden = when !== "custom"; showAll = false; paintTracker(); };
    sel.onchange = a.onchange = b.onchange = change;
    whenBox.append(sel, a, b);
  }
  const inDates = track.rows.filter(inWindow), count = {};
  inDates.forEach(r => { count[r.stage] = (count[r.stage] || 0) + 1; });
  bar.replaceChildren();
  for (const [key, label] of STAGES) {
    const n = key === "all" ? inDates.length : (count[key] || 0);
    const b = el("button", "chip" + (stage === key ? " on" : ""), label); b.append(el("span", "n", fmt(n)));
    b.onclick = () => { stage = key; showAll = false; paintTracker(); };
    bar.append(b);
  }
  bar.append(whenBox, searchBox);
  document.getElementById("tracker-count").textContent = when === "all" ? `${fmt(track.rows.length)} applications` : `${fmt(inDates.length)} of ${fmt(track.rows.length)} applications`;
  const hits = inDates.filter(r => (stage === "all" || r.stage === stage) && (!query || (r.company + " " + r.role).toLowerCase().includes(query)));
  const body = document.getElementById("rows"); body.replaceChildren();
  for (const r of showAll ? hits : hits.slice(0, 50)) {
    const tr = el("tr"), u = safeUrl(r.url);
    const co = el("td"); if (u) { const a = el("a", "", r.company); a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer"; co.append(a); } else co.textContent = r.company;
    const st = el("td"); st.append(el("span", "stage s-" + r.stage, r.status === "unconfirmed" ? "Sent, not confirmed" : STAGE_LABEL[r.stage] || r.stage));
    tr.append(co, el("td", "", r.role || "(role not stated in the email)"), st, el("td", "date applied", r.date || ""), el("td", "date updated", r.activity || ""), el("td", "dim", PLATFORM[r.platform] || r.platform || ""), el("td", "dim", r.note || ""));
    body.append(tr);
  }
  if (!hits.length) { const tr = el("tr"), td = el("td", "dim", track.rows.length ? "Nothing matches." : "No applications yet."); td.colSpan = 7; tr.append(td); body.append(tr); }
  const more = document.getElementById("rows-more"); more.replaceChildren();
  document.getElementById("rows-unplaced").textContent = track.unplaced ? `${fmt(track.unplaced)} emails are not counted: they do not say which role they are about, and more than one application could be meant.` : "";
  if (hits.length > 50 && !showAll) { const b = el("button", "btn", `Show all ${fmt(hits.length)}`); b.onclick = () => { showAll = true; paintTracker(); }; more.append(b); }
}

async function loadHealth() {
  const box = document.getElementById("setup");
  let rows; try { rows = await api("/api/health"); } catch (e) { return; }
  health = rows;
  const bad = rows.filter(r => !r.ok);
  document.getElementById("nav-profile").hidden = !bad.length;
  box.replaceChildren();
  paintRun();
  if (!bad.length) return;
  const card = el("div", "setup");
  card.append(el("h3", "", bad.length === 1 ? "One thing to do before jobpipe can apply" : `${bad.length} things to do before jobpipe can apply`),
              el("p", "", "Everything else is ready."));
  for (const r of bad) {
    const row = el("div", "todo"), line = el("div"); line.append(el("b", "", r.name + ": "), document.createTextNode(r.detail));
    row.append(line);
    const fix = el("div", "hint"); fix.append(document.createTextNode("→ " + r.fix + " "));
    if (r.go) { const a = el("a", "link", "Open it"); a.href = "#/" + r.go; fix.append(a); }
    row.append(fix); card.append(row);
  }
  const again = el("button", "btn", "Check again"); again.style.marginTop = "10px"; again.onclick = loadHealth; card.append(again);
  box.append(card);
}

async function loadTracker() { track = await api("/api/tracker"); paintTracker(); }

const CHECKS = {
  check: ["A website check only you can pass", "These sites showed a “verify you are human” box or a captcha. jobpipe never solves those. Open the filled-in form, tick the box, and it carries on."],
  signature: ["Needs your own signature", "These forms have a statement only you can make, such as that you wrote the answers yourself. jobpipe never ticks it for you. Open the filled-in form, read it over and press Submit."],
};

async function loadInbox() {
  const data = await api("/api/inbox");
  handoff = data.handoff && !finishedIds.has(data.handoff.id) ? data.handoff : null;
  repaintHandoff();
  const busy = data.busy;
  const away = j => !handoff || j.id !== handoff.id;  // the job open in jobpipe's window is shown above, not twice
  const questions = data.questions.map(q => ({...q, jobs: q.jobs.filter(away)})).filter(q => q.jobs.length);
  const checks = data.checks.filter(away);
  const qs = document.getElementById("questions"), cs = document.getElementById("checks");
  const keys = new Set(questions.map(q => q.key));
  for (const k of Object.keys(boxes)) if (!keys.has(k) && !boxes[k].dataset.saved) { boxes[k].remove(); delete boxes[k]; }
  for (const q of questions) {
    if (!boxes[q.key]) { boxes[q.key] = questionCard(q, busy); qs.append(boxes[q.key]); }
    else if (!boxes[q.key].dataset.saved) { const fresh = whoLine(q, busy); boxes[q.key].who.replaceWith(fresh); boxes[q.key].who = fresh; }
  }
  cs.replaceChildren();
  for (const kind of ["check", "signature"]) {
    const list = checks.filter(c => c.kind === kind);
    if (!list.length) continue;
    const box = el("div", "q"); box.append(el("h3", "", `${CHECKS[kind][0]} (${list.length})`), el("div", "expl", CHECKS[kind][1]));
    box.append(jobList("c:" + kind, list, busy, "Open one in jobpipe's window:"));
    cs.append(box);
  }
  const hint = document.getElementById("inbox-hint");
  hint.hidden = !(questions.length || checks.length);
  hint.textContent = busy ? busy + " “Open filled-in form” works again when it finishes." : "";
  hint.hidden = hint.hidden || !busy;
  const n = questions.length + checks.length;
  document.getElementById("nothing").hidden = n > 0 || Object.keys(boxes).length > 0 || !!handoff;
  document.getElementById("need-count").textContent = n || ""; document.getElementById("need-count").dataset.n = n;
  document.getElementById("t-need").textContent = n;
  const nb = document.getElementById("nav-need"); nb.hidden = !n; nb.textContent = n;
}

function stackBar(host, parts, total) {
  host.replaceChildren();
  parts.forEach(p => { const d = el("div", "c-" + p.tone); d.style.width = (100 * p.n / Math.max(1, total)) + "%"; d.title = `${p.label}: ${fmt(p.n)}`; host.append(d); });
}

async function loadState() {
  const s = await api("/api/state"), st = s.stats, h = s.hardware, adv = s.advice;
  mode = s.mode;
  const m = document.getElementById("mode"); m.replaceChildren();
  m.className = "badge " + mode;
  m.append(...(mode === "demo" ? [el("span", "", "DEMO · simulated workers")] : [el("span", "dot"), el("span", "", "LIVE")]));
  document.getElementById("hw").textContent = `${h.os || ""} · ${h.chip} · ${h.ram_gb ? h.ram_gb + " GB" : "memory unknown"} · ${h.cores} cores`;
  lastState = s;
  const pw = document.getElementById("power");
  pw.hidden = h.plugged_in; pw.textContent = h.plugged_in ? "" : `On battery${h.battery_percent != null ? " " + h.battery_percent + "%" : ""} · ${adv.ceiling} workers max`;
  document.getElementById("wcap").textContent = mode === "demo" ? `simulating ${s.slots} · this computer allows up to ${adv.ceiling}` : `up to ${adv.ceiling} at once on this computer`;
  document.getElementById("wcap").title = adv.notes.join("\n");
  if (mode === "demo" && s.slots) slotCount = Math.max(slotCount, s.slots); else slotCount = Math.max(slotCount, Math.min(adv.ceiling, 8));
  document.getElementById("t-today").textContent = fmt(st.applied_today);
  document.getElementById("t-total").textContent = fmt(st.applied_total);
  document.getElementById("where-title").textContent = `Where your ${fmt(st.total)} jobs went`;
  stackBar(document.getElementById("where"), st.where, st.total);
  const lg = document.getElementById("where-legend"); lg.replaceChildren();
  st.where.forEach(p => { const sp = el("span"); const i = el("i", "c-" + p.tone); sp.append(i, document.createTextNode(p.label + " "), el("b", "", fmt(p.n))); lg.append(sp); });
  const days = document.getElementById("days"); days.replaceChildren();
  const max = Math.max(1, ...st.per_day.map(d => d.n));
  st.per_day.forEach((d, i) => { const c = el("div", i === st.per_day.length - 1 ? "today" : ""); const bar = el("span"); bar.style.height = (100 * d.n / max * 0.78) + "%";
    c.append(el("em", "", d.n || ""), bar, el("span", "", "")); c.lastChild.style.cssText = "background:none;min-height:0"; c.lastChild.textContent = d.day.slice(8); c.lastChild.className = ""; days.append(c); });
  const pl = document.getElementById("platforms"); pl.replaceChildren();
  Object.entries(st.platforms).sort((a, b) => (b[1].confirmed + b[1].unconfirmed) - (a[1].confirmed + a[1].unconfirmed)).forEach(([name, p]) => {
    const total = p.confirmed + p.unconfirmed + p["needs you"] + p.failed, row = el("div", "line"), bar = el("div", "stack");
    [["good", p.confirmed], ["info", p.unconfirmed], ["warn", p["needs you"]], ["bad", p.failed]].forEach(([tone, n]) => { const d = el("div", "c-" + tone); d.style.width = (100 * n / Math.max(1, total)) + "%"; bar.append(d); });
    row.append(el("span", "name", PLATFORM[name] || name), bar, el("span", "num", `${p.confirmed} ✓ · ${p.unconfirmed} ?`)); pl.append(row);
  });
  const rs = document.getElementById("reasons"); rs.replaceChildren();
  const rmax = Math.max(1, ...st.reasons.map(r => r.n));
  st.reasons.forEach(r => { const row = el("div", "line r"), bar = el("div", "stack"), d = el("div", "c-info"); d.style.width = (100 * r.n / rmax) + "%"; bar.append(d);
    row.append(el("span", "name", r.reason), bar, el("span", "num", fmt(r.n))); rs.append(row); });
}

// ---------- start and stop ----------
let task = {running: false}, runOpts = {practice: null, limit: "", workers: "", only: "", retry: false, skip: false}, runMsg = "";

async function loadTask() {
  try { task = await api("/api/task"); } catch (e) { return; }
  paintRun();
}

async function startTask(name, options, ask) {
  if (ask && !confirm(ask)) return;
  runMsg = "";
  try { await api("/api/task/start", {name, options}); toast(name === "run" ? "Started." : "Started: " + TASK_NAME[name], "good"); }
  catch (e) { runMsg = e.message; toast(e.message, "warn"); }
  loadTask(); setTimeout(loadTask, 1500);
}

const TASK_NAME = {run: "applying", sync: "reading Gmail", jobright: "finding jobs", login: "sign-in window"};

function paintRun() {
  const box = document.getElementById("runpanel");
  if (!box || box.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;  // never wipe what is being typed
  box.replaceChildren();
  const demo = mode === "demo", busy = task.running, away = task.elsewhere && !busy;
  if (runOpts.practice === null) { if (!lastState) return; runOpts.practice = !(lastState.stats.applied_total > 0); }  // a first run is a rehearsal
  const need = ["Your profile", "Resumes", "Local model server", "Models", "Browser", ...(runOpts.practice ? [] : ["Profile reviewed", "Gmail"])];
  const blocked = health.filter(r => !r.ok && need.includes(r.name));
  const head = el("div", "head"), state = el("div", "state"), go = el("div", "go");
  if (busy) {
    const title = el("b"); title.append(el("span", "running-dot"), document.createTextNode(`Running: ${TASK_NAME[task.name] || task.name}`));
    state.append(title);
    state.append(el("div", "sub", task.tail || "Starting…"));
    const stop = el("button", "btn danger", "Stop"); stop.title = "Finishes the application in front of it, closes the browser and stops.";
    stop.onclick = async () => { stop.disabled = true; stop.textContent = "Stopping…"; try { await api("/api/task/stop", {}); toast("Stopped."); } catch (e) { toast(e.message, "warn"); } loadTask(); };
    go.append(stop);
  } else {
    state.append(el("b", "", away ? "A run started somewhere else is going" : "Ready when you are"));
    const sub = el("div", "sub");
    if (away) sub.textContent = "It was started in a terminal, so it can only be stopped there (Ctrl+C). You can watch it below.";
    else if (task.code) { sub.textContent = `The last one stopped: ${task.tail || "exit code " + task.code}`; sub.className = "sub bad"; }
    else if (runMsg) { sub.textContent = runMsg; sub.className = "sub bad"; }
    else if (blocked.length) { sub.className = "sub bad"; sub.append(document.createTextNode(blocked[0].name + ": " + blocked[0].detail + ". ")); if (blocked[0].go) { const a = el("a", "link", "Fix it"); a.href = "#/" + blocked[0].go; sub.append(a); } }
    else sub.textContent = runOpts.practice ? "A practice run fills in real forms but never presses Submit." : "jobpipe finds new jobs, applies with your saved answers, and keeps your tracker up to date.";
    state.append(sub);
    const gmailOff = runOpts.practice && health.some(r => r.name === "Gmail" && !r.ok);  // a rehearsal may run without it
    const opts = () => ({dry_run: runOpts.practice, no_gmail: gmailOff || undefined, limit: Number(runOpts.limit) || undefined, workers: Number(runOpts.workers) || undefined, only: runOpts.only || undefined, retry_failed: runOpts.retry, skip_discovery: runOpts.skip});
    const start = el("button", "btn main", runOpts.practice ? "Start practice run" : "Start applying");
    start.disabled = demo || away || blocked.length > 0;
    start.title = demo ? "This is the demo: nothing is started." : "";
    start.onclick = () => startTask("run", opts(), runOpts.practice ? null : "Start applying for real?\n\njobpipe will submit applications using your saved answers. Use a practice run first if you have not seen it fill a form yet.");
    const sw = el("label", "switch"), cb = el("input"); cb.type = "checkbox"; cb.checked = runOpts.practice;
    cb.onchange = () => { runOpts.practice = cb.checked; paintRun(); };
    sw.append(cb, el("span", "", "Practice run")); sw.title = "Fill in forms, take screenshots, never press Submit.";
    go.append(sw, start);
  }
  head.append(state, go); box.append(head);
  if (!busy && !away) {
    const det = el("details"); det.open = runOpts.open || false; det.ontoggle = () => { runOpts.open = det.open; };
    det.append(el("summary", "", "Options and other actions"));
    const more = el("div", "more");
    const num = (label, key, ph) => { const f = el("div", "f"), i = el("input"); i.type = "number"; i.min = 1; i.placeholder = ph; i.value = runOpts[key]; i.style.width = "130px"; i.oninput = () => { runOpts[key] = i.value; }; f.append(el("label", "", label), i); return f; };
    const only = el("div", "f"), sel = el("select"); only.append(el("label", "", "Only on"), sel);
    [["", "Every platform"], ...Object.entries(PLATFORM)].forEach(([v, l]) => { const o = el("option", "", l); o.value = v; sel.append(o); }); sel.value = runOpts.only; sel.onchange = () => { runOpts.only = sel.value; };
    const flag = (label, key, tip) => { const w = el("label", "switch"), c = el("input"); c.type = "checkbox"; c.checked = runOpts[key]; c.onchange = () => { runOpts[key] = c.checked; }; w.append(c, el("span", "", label)); w.title = tip; return w; };
    more.append(num("Stop after this many applications", "limit", "no limit"), num("Applications at once", "workers", "automatic"), only,
      flag("Try failed ones again", "retry", "Applications that failed earlier get another go."), flag("Do not look for new jobs", "skip", "Work only from jobs already found."));
    det.append(more);
    const other = el("div", "more");
    const act = (label, name, tip, ask) => { const b = el("button", "btn", label); b.title = tip; b.disabled = demo || away; b.onclick = () => startTask(name, {}, ask); return b; };
    other.append(act("Read Gmail now", "sync", "Reads your application emails into the tracker."), act("Find new jobs only", "jobright", "Searches Jobright and adds jobs. Nothing is applied to."),
      act("Open the sign-in window", "login", "Opens jobpipe's own browser so you can sign in to Google or Jobright once. Close it when done."));
    det.append(other); box.append(det);
  }
}

setInterval(() => { document.getElementById("t-run").textContent = run.applied; paint(); }, 250);
const stream = new EventSource("/api/stream");
stream.onmessage = m => { try { onEvent(JSON.parse(m.data)); } catch (e) {} };
loadState().then(paintRun); loadInbox(); loadTracker(); loadHealth(); loadTask();
setInterval(loadHealth, 30000); setInterval(loadState, 10000); setInterval(loadInbox, 20000); setInterval(loadTracker, 60000); setInterval(loadTask, 3000);
