// The Profile page: who you are, what to search for, which local model, Gmail. Everything jobpipe needs, without editing a file.
(() => {
const root = document.getElementById("profile-root");
const TABS = [["about", "About you"], ["resumes", "Resumes"], ["eligibility", "Work & eligibility"], ["facts", "Your facts"], ["answers", "Saved answers"],
              ["search", "Job search"], ["models", "Models"], ["accounts", "Accounts & system"]];
const CATEGORY = {work: "Work authorization", export: "Citizenship and clearance", education: "Education", experience: "Experience", history: "Past employers and referrals",
                  legal: "Legal and background", location: "Location and travel", availability: "Start dates and pay", consent: "Agreements", about: "About you"};
let P = null, kinds = {}, comp = null, S = null, gmail = {email: "", connected: false}, tab = "about", loaded = false;
let pending = {profile: new Set(), filters: false, llm: false, browser: false}, barMsg = "", barBad = false, touching = "";
let models = null, modelNote = null, filterText = "", onlyBlank = false, answersShown = 40, uid = 0;

const norm = s => s.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
const anyPending = () => pending.profile.size || pending.filters || pending.llm || pending.browser;

// ---------- loading and saving ----------
async function load() {
  const [p, s, g] = await Promise.all([api("/api/profile"), api("/api/settings"), api("/api/gmail").catch(() => gmail)]);
  P = p.profile; kinds = p.kinds; comp = p.completeness; S = s; gmail = g; loaded = true;
  pending = {profile: new Set(), filters: false, llm: false, browser: false}; barMsg = "";
}

async function saveAll() {
  barMsg = "Saving…"; barBad = false; paintBar();
  try {
    if (pending.profile.size) { const body = {}; pending.profile.forEach(k => { body[k] = P[k]; }); comp = await api("/api/profile", body); }
    if (pending.filters) S = await api("/api/settings", {filters: S.filters});
    if (pending.llm) S = await api("/api/settings", {llm: S.llm});
    if (pending.browser) S = await api("/api/settings", {browser: S.browser});
    pending = {profile: new Set(), filters: false, llm: false, browser: false}; barMsg = "";
    toast("Saved.", "good"); loadHealth(); paint();
  } catch (e) { barMsg = e.message; barBad = true; paintBar(); }
}

const touch = () => { if (touching === "filters" || touching === "llm" || touching === "browser") pending[touching] = true; else if (touching) pending.profile.add(touching); paintBar(); };

function paintBar() {
  const bar = document.getElementById("savebar"); if (!bar) return;
  bar.hidden = !anyPending() && !barMsg;
  bar.querySelector(".msg").textContent = barMsg || "You have changes that are not saved yet.";
  bar.querySelector(".msg").className = "msg" + (barBad ? " bad" : "");
}

// ---------- small builders ----------
function section(title, hint, key) {
  touching = key;
  const d = el("div", "sect"); d.append(el("h3", "", title)); if (hint) d.append(el("p", "hint", hint));
  return d;
}

function field(label, obj, key, o = {}) {
  const f = el("div", "f" + (o.req ? " req" : "") + (o.wide ? " wide" : "")), id = "f" + ++uid, mine = touching;
  const lab = el("label", "", label); lab.htmlFor = id; f.append(lab);
  let inp;
  if (o.bool) {  // yes / no / not set
    inp = el("select"); [["", "Not set"], ["yes", "Yes"], ["no", "No"]].forEach(([v, t]) => { const x = el("option", "", t); x.value = v; inp.append(x); });
    inp.value = obj[key] === true ? "yes" : obj[key] === false ? "no" : "";
    inp.onchange = () => { obj[key] = inp.value === "" ? null : inp.value === "yes"; touching = mine; touch(); };
  } else if (o.options) {
    inp = el("select"); o.options.forEach(v => { const x = el("option", "", v || "Not set"); x.value = v; inp.append(x); });
    inp.value = obj[key] || ""; inp.onchange = () => { obj[key] = inp.value; touching = mine; touch(); };
  } else {
    inp = o.area ? el("textarea") : el("input"); if (!o.area) inp.type = o.type || "text";
    inp.value = obj[key] == null ? "" : o.list && Array.isArray(obj[key]) ? obj[key].join(", ") : obj[key];
    if (o.placeholder) inp.placeholder = o.placeholder;
    if (o.datalist) { const dl = el("datalist"); dl.id = id + "d"; o.datalist.forEach(v => { const x = el("option"); x.value = v; dl.append(x); }); inp.setAttribute("list", dl.id); f.append(dl); }
    inp.oninput = () => {
      const v = inp.value;
      obj[key] = o.num ? (v === "" ? null : Number(v)) : o.list ? v.split(",").map(x => x.trim()).filter(Boolean) : v === "" && o.nullable ? null : v;
      touching = mine; touch();
    };
  }
  inp.id = id; f.append(inp);
  if (o.hint) f.append(el("div", "hint", o.hint));
  return f;
}

function toggle(label, obj, key, hint) {
  const mine = touching, w = el("label", "switch"), c = el("input"); c.type = "checkbox"; c.checked = !!obj[key];
  c.onchange = () => { obj[key] = c.checked; touching = mine; touch(); };
  w.append(c, el("span", "", label)); if (hint) w.title = hint;
  return w;
}

function tags(label, obj, key, hint, placeholder) {
  const mine = touching, f = el("div", "f wide"), box = el("div", "tagbox"), inp = el("input");
  inp.placeholder = placeholder || "Type and press Enter"; inp.setAttribute("aria-label", label);
  const draw = () => { box.querySelectorAll(".tag").forEach(t => t.remove());
    (obj[key] || []).forEach((w, i) => { const t = el("span", "tag", w), x = el("button", "", "×"); x.type = "button"; x.title = "Remove"; x.setAttribute("aria-label", "Remove " + w);
      x.onclick = () => { obj[key].splice(i, 1); touching = mine; touch(); draw(); }; t.append(x); box.insertBefore(t, inp); }); };
  const add = () => { const v = inp.value.trim().replace(/,$/, ""); if (!v) return; obj[key] = obj[key] || []; if (!obj[key].some(x => x.toLowerCase() === v.toLowerCase())) obj[key].push(v); inp.value = ""; touching = mine; touch(); draw(); };
  inp.onkeydown = e => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); } else if (e.key === "Backspace" && !inp.value && (obj[key] || []).length) { obj[key].pop(); touching = mine; touch(); draw(); } };
  inp.onblur = add; box.append(inp); draw();
  f.append(el("label", "lab", label), box); if (hint) f.append(el("div", "hint", hint));
  return f;
}

function button(text, cls, fn) { const b = el("button", cls, text); b.type = "button"; b.onclick = fn; return b; }

function listEditor(title, hint, key, blank, build, noun) {
  const box = section(title, hint, key), items = el("div", "items");
  const draw = () => {
    items.replaceChildren(); touching = key;
    P[key].forEach((it, i) => {
      const card = el("div", "item"), form = el("div", "form"); touching = key;
      build(form, it);
      const x = button("×", "x", () => { P[key].splice(i, 1); touching = key; touch(); draw(); }); x.title = "Remove"; x.setAttribute("aria-label", "Remove");
      card.append(form, x); items.append(card);
    });
    if (!P[key].length) items.append(el("div", "empty", `No ${noun} yet.`));
  };
  draw(); box.append(items);
  const add = button("+ Add " + noun.replace(/s$/, ""), "btn", () => { P[key].push({...blank}); touching = key; touch(); draw(); });
  add.style.marginTop = "10px"; box.append(add);
  return box;
}

// ---------- tabs ----------
function statusStrip() {
  const ok = comp.done === comp.of, strip = el("div", "strip" + (ok ? " ok" : "")), meter = el("div", "meter");
  meter.append(el("b", "", ok ? "Your profile is complete" : `${comp.done} of ${comp.of} essentials filled in`));
  const bar = el("div", "bar2"), fill = el("i"); fill.style.width = (100 * comp.done / comp.of) + "%"; bar.append(fill); meter.append(bar);
  if (!ok) { const ul = el("ul"); comp.missing.forEach(m => { const li = el("li"), a = el("a", "link", m.label); a.href = "#/profile/" + m.tab; li.append(a); ul.append(li); }); meter.append(ul); }
  strip.append(meter);
  const confirmed = !!P.confirmed, side = el("div", "acts");
  side.append(el("span", confirmed ? "ok-text" : "warn-text", confirmed ? "✓ Confirmed" : "Not confirmed yet"));
  const b = button(confirmed ? "Take back my confirmation" : "I have read my answers: confirm", confirmed ? "btn" : "btn main", async () => {
    if (anyPending()) { barMsg = "Save your changes first, then confirm."; barBad = true; paintBar(); return; }
    try { comp = await api("/api/profile", {confirmed: !confirmed}); P.confirmed = !confirmed; toast(P.confirmed ? "Confirmed. jobpipe may now apply for you." : "Confirmation removed.", "good"); loadHealth(); paint(); }
    catch (e) { barMsg = e.message; barBad = true; paintBar(); }
  });
  b.title = "jobpipe sends the answers you save here to employers. Until you confirm them it only does practice runs.";
  side.append(b); strip.append(side);
  return strip;
}

function tabAbout() {
  const out = [statusStrip()];
  let s = section("Contact", "Used to fill in every application form.", "contact"), f = el("div", "form");
  const c = P.contact;
  [["First name", "first_name", {req: 1}], ["Last name", "last_name", {req: 1}], ["Preferred name", "preferred_name"],
   ["Email", "email", {req: 1, type: "email", hint: "Also the Gmail account jobpipe reads to track your applications."}], ["School email", "school_email", {type: "email"}],
   ["Phone", "phone", {req: 1, type: "tel"}], ["Street address", "street_address"], ["City", "city", {req: 1}], ["State or region", "state", {req: 1}],
   ["Country", "country"], ["Postal code", "postal_code"]].forEach(([l, k, o]) => f.append(field(l, c, k, o)));
  s.append(f); out.push(s);
  s = section("Links", "Optional. Added to forms that ask for them.", "links"); f = el("div", "form");
  [["LinkedIn", "linkedin"], ["GitHub", "github"], ["Website or portfolio", "website"]].forEach(([l, k]) => f.append(field(l, P.links, k, {type: "url", placeholder: "https://"})));
  s.append(f); out.push(s);
  out.push(listEditor("Education", "Most recent first.", "education", {school: "", degree: "", major: "", gpa: "", start: "", end: ""}, (form, it) => {
    [["School", "school", {req: 1}], ["Degree", "degree", {datalist: ["Bachelor's", "Master's", "PhD", "Associate"]}], ["Major", "major"], ["Minor", "minor"], ["GPA", "gpa"],
     ["Start (YYYY-MM)", "start", {placeholder: "2025-08"}], ["End or expected (YYYY-MM)", "end", {placeholder: "2027-05"}]].forEach(([l, k, o]) => form.append(field(l, it, k, o)));
  }, "schools"));
  out.push(listEditor("Experience", "Jobs and internships you want listed. Leave End empty if it is current.", "experience", {company: "", title: "", start: "", end: null}, (form, it) => {
    [["Company", "company", {req: 1}], ["Title", "title", {req: 1}], ["Start (YYYY-MM)", "start", {placeholder: "2025-05"}], ["End (YYYY-MM)", "end", {placeholder: "empty = present", nullable: 1}]].forEach(([l, k, o]) => form.append(field(l, it, k, o)));
  }, "jobs"));
  out.push(listEditor("Projects", "Used when a form asks for projects or links to your work.", "projects", {name: "", link: "", time: ""}, (form, it) => {
    [["Name", "name", {req: 1}], ["Link", "link", {type: "url", nullable: 1, placeholder: "https://"}], ["When", "time", {placeholder: "2026-03 to 2026-05"}]].forEach(([l, k, o]) => form.append(field(l, it, k, o)));
  }, "projects"));
  return out;
}

function tabResumes() {
  const s = section("Resumes", "Add one resume or several. For each, say what kind of jobs it is for: jobpipe reads the job and sends the closest one. PDF files only.", "resumes");
  const items = el("div", "items"), names = () => Object.keys(P.resumes);
  const draw = () => {
    items.replaceChildren();
    for (const [name, r] of Object.entries(P.resumes)) {
      const card = el("div", "item"), form = el("div", "form");
      touching = "resumes";
      const nameF = field("Name", {name}, "name", {req: 1, hint: "A short label, such as SDE or AI."});
      nameF.querySelector("input").onchange = e => {
        const to = e.target.value.trim(); if (!to || to === name || P.resumes[to]) { e.target.value = name; return; }
        P.resumes = Object.fromEntries(Object.entries(P.resumes).map(([k, v]) => [k === name ? to : k, v])); touching = "resumes"; touch(); draw();
      };
      nameF.querySelector("input").oninput = null;
      form.append(nameF, el("div", "f", "")); form.lastChild.append(el("label", "", "File"), Object.assign(el("div", "pathbox"), {textContent: r.path}));
      form.append(field("Good for", r, "use_for", {wide: 1, placeholder: "backend, data engineering, general software"}), field("What is on it (one line)", r, "summary", {wide: 1}));
      const x = button("×", "x", () => { delete P.resumes[name]; touching = "resumes"; touch(); draw(); }); x.title = "Remove from the list (the file stays where it is)";
      card.append(form, x); items.append(card);
    }
    if (!names().length) items.append(el("div", "empty", "No resumes yet. Add your PDF below."));
  };
  draw(); s.append(items);
  const pick = el("input"); pick.type = "file"; pick.accept = "application/pdf,.pdf"; pick.hidden = true;
  pick.onchange = async () => {
    const file = pick.files[0]; if (!file) return;
    try {
      const r = await api("/api/resume?filename=" + encodeURIComponent(file.name), undefined, await file.arrayBuffer());
      let name = file.name.replace(/\.pdf$/i, "").replace(/[^A-Za-z0-9]+/g, " ").trim().split(" ").slice(-1)[0].toUpperCase().slice(0, 14) || "RESUME", n = 2, base = name;
      while (P.resumes[name]) name = base + n++;
      P.resumes[name] = {path: r.path, use_for: "", summary: ""}; touching = "resumes"; touch(); draw(); toast("Uploaded. Say what it is good for, then save.", "good");
    } catch (e) { toast(e.message, "warn"); }
    pick.value = "";
  };
  const add = button("+ Add a resume (PDF)", "btn main", () => pick.click()); add.style.marginTop = "10px";
  s.append(add, pick);
  return [s];
}

function tabEligibility() {
  const out = [];
  let s = section("Work authorization", "Answer honestly: these answers go into legal questions on applications. jobpipe never guesses them for you.", "work_authorization"), f = el("div", "form");
  const w = P.work_authorization;
  f.append(field("Visa or work status", w, "visa_status", {datalist: ["US citizen", "Permanent resident", "F-1 (student)", "F-1 OPT", "F-1 STEM OPT", "H-1B", "TN", "Other"], hint: "For example F-1."}),
           field("May you work in the US?", w, "authorized_to_work_in_us", {bool: 1}), field("Will you need sponsorship now or later?", w, "requires_sponsorship_now_or_future", {bool: 1}),
           field("US citizen?", w, "us_citizen", {bool: 1}), field("Permanent resident?", w, "permanent_resident", {bool: 1}));
  s.append(f); out.push(s);
  s = section("Your situation, in your words", "Used when a form asks you to explain.", "sponsorship_details");
  s.append(field("About sponsorship", P, "sponsorship_details", {area: 1, hint: "For example: I am on F-1 and will work on OPT, and will need H-1B sponsorship later."})); out.push(s);
  s = section("Availability and pay", "", "earliest_start_date"); f = el("div", "form");
  touching = "earliest_start_date"; f.append(field("Earliest full-time start", P, "earliest_start_date", {placeholder: "2027-06-01"}));
  touching = "earliest_internship_start"; f.append(field("Earliest internship start", P, "earliest_internship_start", {placeholder: "2027-05-15"}));
  touching = "salary_expectation"; f.append(field("Salary expectation", P, "salary_expectation", {placeholder: "Open to the posted range"}));
  touching = "how_did_you_hear"; f.append(field("How did you hear about jobs?", P, "how_did_you_hear", {datalist: ["LinkedIn", "Company website", "Referral", "Job board", "University"]}));
  touching = "willing_to_relocate"; f.append(field("Willing to relocate?", P, "willing_to_relocate", {bool: 1}));
  touching = "relatives_at_companies"; f.append(field("Relatives at the companies you apply to?", P, "relatives_at_companies", {bool: 1, hint: "Leave unset to be asked each time."}));
  s.append(f); out.push(s);
  s = section("Voluntary self-identification", "Optional. Employers ask these for equal-opportunity reporting. Anything you leave unset is answered “decline to self-identify” wherever the form allows it.", "demographics"); f = el("div", "form");
  const d = P.demographics;
  f.append(field("Gender", d, "gender", {nullable: 1}), field("Race or ethnicity", d, "race", {nullable: 1}), field("Hispanic or Latino?", d, "hispanic_or_latino", {bool: 1}),
           field("Veteran?", d, "veteran", {bool: 1}), field("Disability?", d, "disability", {bool: 1}), field("Sexual orientation", d, "sexual_orientation", {nullable: 1}), field("Pronouns", d, "pronouns", {nullable: 1}));
  s.append(f); out.push(s);
  return out;
}

function resolve(path) {  // "facts.on_cpt" -> [object that holds it, key, top-level part]
  const parts = path.split("."); let o = P;
  for (const p of parts.slice(0, -1)) { o[p] = o[p] || {}; o = o[p]; }
  return [o, parts[parts.length - 1], parts[0]];
}

function tabFacts() {
  const s = section("Your facts", "What jobpipe knows about you for questions the standard fields do not cover. A blank one means jobpipe will ask you instead of guessing.", "fields");
  const bar = el("div", "row"), q = el("input"); q.type = "search"; q.placeholder = "Search"; q.value = filterText; q.oninput = () => { filterText = q.value; drawList(); };
  const only = el("label", "switch"), oc = el("input"); oc.type = "checkbox"; oc.checked = onlyBlank; oc.onchange = () => { onlyBlank = oc.checked; drawList(); };
  only.append(oc, el("span", "", "Only the ones I have not answered")); bar.append(q, only); s.append(bar);
  const list = el("div"); s.append(list);
  const value = spec => spec.from ? (([o, k]) => o[k])(resolve(spec.from)) : spec.value;
  const drawList = () => {
    list.replaceChildren(); const groups = {};
    for (const [name, spec] of Object.entries(P.fields)) {
      const v = value(spec), blank = v == null || v === "";
      if (onlyBlank && !blank) continue;
      if (filterText && !(spec.ask + " " + name).toLowerCase().includes(filterText.toLowerCase())) continue;
      (groups[(spec.categories || ["about"])[0]] = groups[(spec.categories || ["about"])[0]] || []).push([name, spec, v]);
    }
    for (const [cat, rows] of Object.entries(groups)) {
      list.append(el("div", "cat", CATEGORY[cat] || cat));
      for (const [name, spec, v] of rows) {
        const row = el("div", "ask"); row.append(el("div", "t", spec.ask));
        let holder, key, mine;
        if (spec.from) { [holder, key, mine] = resolve(spec.from); } else { holder = spec; key = "value"; mine = "fields"; }
        const kind = spec.from ? kinds[spec.from] || (typeof v === "boolean" ? "bool" : Array.isArray(v) ? "list" : "text") : typeof v === "boolean" ? "bool" : "text";
        touching = mine;
        const cell = field("", holder, key, kind === "bool" ? {bool: 1} : kind === "list" ? {list: 1, placeholder: "separate with commas"} : {datalist: ["Yes", "No"], nullable: 1});
        cell.querySelector("label").remove(); row.append(cell); list.append(row);
      }
    }
    if (!list.children.length) list.append(el("div", "empty", onlyBlank ? "Everything is answered." : "Nothing matches."));
  };
  drawList(); return [s];
}

function tabAnswers() {
  const s = section("Saved answers", "Answers to questions that came up on real forms, kept so jobpipe never asks twice. Change or delete any of them. A key with | in it only applies to one company.", "answers");
  const bar = el("div", "row"), q = el("input"); q.type = "search"; q.placeholder = `Search ${Object.keys(P.answers).length} answers`; q.value = filterText; q.oninput = () => { filterText = q.value; answersShown = 40; drawList(); };
  bar.append(q); s.append(bar);
  const list = el("div"), more = el("div"); s.append(list, more);
  const drawList = () => {
    list.replaceChildren(); more.replaceChildren(); touching = "answers";
    const hits = Object.keys(P.answers).filter(k => !filterText || k.includes(filterText.toLowerCase()) || String(P.answers[k]).toLowerCase().includes(filterText.toLowerCase()));
    hits.slice(0, answersShown).forEach(k => {
      const row = el("div", "kv"), qn = el("div", "q", k.replace("|", " · ")), inp = el("input"); inp.type = "text"; inp.value = P.answers[k]; inp.setAttribute("aria-label", "Answer to " + k);
      inp.oninput = () => { P.answers[k] = inp.value; touching = "answers"; touch(); };
      const x = button("×", "x", () => { delete P.answers[k]; touching = "answers"; touch(); drawList(); }); x.title = "Delete this answer";
      row.append(qn, inp, x); list.append(row);
    });
    if (!hits.length) list.append(el("div", "empty", "No saved answers match."));
    if (hits.length > answersShown) more.append(button(`Show more (${hits.length - answersShown} left)`, "btn", () => { answersShown += 60; drawList(); }));
  };
  drawList();
  const add = el("div", "sect"); add.append(el("h3", "", "Add an answer"), el("p", "hint", "Type the question the way a form words it. jobpipe matches similar wordings."));
  const form = el("div", "form"), qi = el("input"), ai = el("input"); qi.type = ai.type = "text"; qi.placeholder = "Are you willing to travel?"; ai.placeholder = "Yes";
  const f1 = el("div", "f wide"), f2 = el("div", "f"); f1.append(el("label", "", "Question"), qi); f2.append(el("label", "", "Answer"), ai);
  const addBtn = button("Add", "btn main", () => { const k = norm(qi.value); if (!k || !ai.value.trim()) return; P.answers[k] = ai.value.trim(); touching = "answers"; touch(); qi.value = ai.value = ""; filterText = ""; drawList(); });
  form.append(f1, f2); const wrap = el("div", "f"); wrap.append(el("label", "", " "), addBtn); form.append(wrap); add.append(form);
  return [s, add];
}

function tabSearch() {
  const F = S.filters, out = [];
  let s = section("What to look for", "", "filters"), f = el("div", "form");
  const types = el("div", "f wide"); types.append(el("label", "lab", "Kinds of jobs"));
  const row = el("div", "row"); [["new_grad", "Full-time jobs"], ["internship", "Internships"]].forEach(([k, t]) => {
    const w = el("label", "switch"), c = el("input"); c.type = "checkbox"; c.checked = (F.job_types || []).includes(k);
    c.onchange = () => { const set = new Set(F.job_types || []); c.checked ? set.add(k) : set.delete(k); F.job_types = [...set]; touching = "filters"; touch(); };
    w.append(c, el("span", "", t)); row.append(w); }); types.append(row); f.append(types);
  touching = "filters";
  const want = field("Describe the jobs you want, in your own words", F, "want", {area: 1, wide: 1, placeholder: "Sales development or account executive roles at SaaS companies in India, entry level or one to three years in", hint: "jobpipe's model reads this when it scores every job, so it works for any kind of job. The button below turns it into the title words and search phrases in the lists."});
  const fill = button("Fill the lists for me", "btn", async () => {
    fill.disabled = true; fill.textContent = "Asking your model…";
    try {
      const r = await api("/api/settings/suggest", {want: F.want || ""});
      F.role_keywords = r.role_keywords; F.exclude_title_keywords = r.exclude_title_keywords;
      F.jobright = F.jobright || {}; if (r.queries.length) F.jobright.queries = r.queries;
      touching = "filters"; touch(); toast("Lists filled in. Look them over, then save.", "good"); paint();
    } catch (e) { toast(e.message, "bad"); fill.disabled = false; fill.textContent = "Fill the lists for me"; }
  });
  want.append(fill); f.append(want);
  f.append(field("Graduation year", F, "graduation_year", {type: "number", num: 1}), field("Posted within", F, "posted_within", {datalist: ["24h", "3d", "7d", "14d", "30d"], hint: "24h, 7d, 2w, 1m. Newer postings get fewer other applicants."}),
           field("Country", F, "country", {datalist: Object.keys(S.countries || {US: 1}), hint: `Only jobs in this country are kept: ${Object.entries(S.countries || {}).map(([k, v]) => k + " " + v.replace(/^the /, "")).join(", ")}. Leave empty for anywhere.`}), field("Most years of experience a job may ask for", F, "max_years_experience", {type: "number", num: 1}),
           tags("Internship terms", F, "internship_terms", "Only these seasons are kept, for example Summer 2027.", "Summer 2027"),
           tags("Job title must contain one of", F, "role_keywords", "A title with none of these words is skipped. Leave it empty to let your model judge every title.", "software"),
           tags("Skip titles containing", F, "exclude_title_keywords", "senior, staff, manager…", "senior"),
           tags("Never apply to these companies", F, "exclude_companies", "", "Company name"),
           tags("Ignore mail from these senders", F, "skip_mail_senders", "Meeting tools like Zoom send notices that are not from an employer. Part of an address is enough, such as zoom.us.", "zoom.us"));
  const sw = el("div", "f wide"); sw.append(toggle("Include remote jobs", F, "remote_ok"));
  F.sponsorship = F.sponsorship || {}; sw.append(toggle("Skip jobs that say they do not sponsor visas", F.sponsorship, "exclude_no_sponsorship"), toggle("Skip jobs that need citizenship or a clearance", F.sponsorship, "exclude_citizenship_or_clearance"));
  f.append(sw); s.append(f); out.push(s);
  s = section("Pay", "Optional. Jobs that list less than this are skipped. Jobs with no listed pay are kept.", "filters"); f = el("div", "form");
  f.append(field("Lowest yearly salary (USD)", F, "min_salary_annual_usd", {type: "number", num: 1}), field("Lowest hourly pay for internships (USD)", F, "min_hourly_usd", {type: "number", num: 1}));
  s.append(f); out.push(s);
  s = section("Matching", "jobpipe scores each job against your resumes with your local model.", "filters"); f = el("div", "form");
  f.append(field("Lowest match score to apply (0–100)", F, "min_match_score", {type: "number", num: 1, hint: "Lower applies to more jobs, some of them weaker fits."}), field("Most applications per company", F, "max_per_company", {type: "number", num: 1}));
  s.append(f); out.push(s);
  s = section("Where to look", "Only websites jobpipe knows how to fill in can be switched on.", "filters"); f = el("div", "form");
  const pf = el("div", "f wide"); pf.append(el("label", "lab", "Application websites to apply on"));
  F.platforms = F.platforms || {}; const pr = el("div", "row"); Object.keys(F.platforms).forEach(k => pr.append(toggle(PLATFORM[k] || k, F.platforms, k))); pf.append(pr); f.append(pf);
  const sb = el("div", "f wide"); sb.append(toggle("Also look through company job boards", F, "scan_company_boards")); f.append(sb);
  F.jobright = F.jobright || {}; const jb = el("div", "f wide"); jb.append(toggle("Also use my Jobright search (you sign in once with “Open the sign-in window” on Home)", F.jobright, "enabled")); f.append(jb);
  f.append(field("Jobright pages to read", F.jobright, "pages", {type: "number", num: 1}), tags("Jobright searches", F.jobright, "queries", "", "new grad software engineer"));
  F.extra_boards = F.extra_boards || {}; ["greenhouse", "lever", "ashby"].forEach(k => { F.extra_boards[k] = F.extra_boards[k] || []; f.append(tags(`Extra ${PLATFORM[k]} company boards`, F.extra_boards, k, k === "greenhouse" ? "The company's name in its job-board address, such as acme for boards.greenhouse.io/acme." : "", "company-name")); });
  s.append(f); out.push(s);
  s = section("Running", "", "filters"); f = el("div", "form");
  f.append(field("Applications at once", F, "workers", {type: "number", num: 1, hint: `This computer can carry ${lastState ? lastState.advice.ceiling : "a few"}. jobpipe lowers it if you ask for more.`}));
  const sw2 = el("div", "f wide"); sw2.append(toggle("Check every essay answer against my resume", F, "review_essays"), toggle("Keep reading Gmail in the background between runs", F, "background_watcher")); f.append(sw2);
  s.append(f); out.push(s);
  return out;
}

async function detect(btn) {
  const L = S.llm; if (btn) btn.disabled = true;
  try { models = await api("/api/models", {provider: L.provider, base_url: L.base_url}); } catch (e) { models = {models: [], error: e.message}; }
  if (btn) btn.disabled = false; paint();
}

function tabModels() {
  const L = S.llm, out = [];
  let s = section("Local model", "jobpipe reads job descriptions, scores matches and answers questions with a model that runs on this computer. Your details never leave it.", "llm");
  const f = el("div", "form");
  const prov = field("Where the model runs", L, "provider", {options: ["ollama", "openai"]}); const ps = prov.querySelector("select");
  [...ps.options].forEach(o => { o.textContent = o.value === "ollama" ? "Ollama" : "LM Studio, llama.cpp, Jan, vLLM or another local server"; });
  ps.onchange = () => { L.provider = ps.value; if (ps.value === "openai" && !L.base_url) L.base_url = "http://127.0.0.1:1234"; if (ps.value === "ollama" && /:1234$/.test(L.base_url)) L.base_url = ""; models = null; touching = "llm"; touch(); paint(); };
  f.append(prov);
  const addr = field("Address", L, "base_url", {placeholder: L.provider === "ollama" ? "empty: jobpipe runs its own Ollama" : "http://127.0.0.1:1234", hint: L.provider === "ollama" ? "Leave empty and jobpipe starts Ollama for you. Or type the address of one you already run, such as http://127.0.0.1:11434." : "Turn on the local server in your app and copy its address. It must be on this computer."});
  f.append(addr);
  const presets = el("div", "presets wide"); presets.append(el("span", "hint", "Common addresses:"));
  (L.provider === "ollama" ? [["Ollama you run", "http://127.0.0.1:11434"], ["jobpipe's own", ""]] : [["LM Studio", "http://127.0.0.1:1234"], ["llama.cpp", "http://127.0.0.1:8080"], ["Jan", "http://127.0.0.1:1337"], ["vLLM", "http://127.0.0.1:8000"]])
    .forEach(([n, u]) => presets.append(button(n, "btn", () => { L.base_url = u; touching = "llm"; touch(); models = null; paint(); })));
  f.append(presets);
  const m = models, names = m ? m.models.map(x => x.name) : [];
  f.append(field("Main model", L, "model", {req: 1, datalist: names, hint: "Reads jobs and emails. A bigger model is slower but reads better."}),
           field("Model for form questions", L, "question_model", {datalist: names, placeholder: "same as the main model", hint: "Optional. Answers the questions on application forms."}),
           field("Requests at once", L, "parallel", {type: "number", num: 1, hint: "Lower this if your computer slows down."}));
  s.append(f);
  const acts = el("div", "model-row"); acts.style.marginTop = "12px";
  const det = button("Find the models I have", "btn", () => detect(det)), test = button("Test the main model", "btn", async () => {
    test.disabled = true; modelNote = {text: "Asking it a small question…"}; paint();
    try { const r = await api("/api/models/test", {provider: L.provider, base_url: L.base_url, model: L.model}); modelNote = r.ok ? {ok: true, text: `It answered in ${r.seconds} s.`} : {text: r.error}; }
    catch (e) { modelNote = {text: e.message}; }
    paint(); });
  acts.append(det, test); s.append(acts);
  if (modelNote) s.append(Object.assign(el("div", "hint " + (modelNote.ok ? "ok-text" : ""), (modelNote.ok ? "✓ " : "") + modelNote.text)));
  if (m) {
    if (m.error) s.append(el("div", "hint bad-text", m.error));
    else s.append(el("div", "hint", names.length ? `Found ${names.length} on ${m.base}: ${m.models.map(x => x.name + (x.gb ? ` (${x.gb} GB)` : "")).join(", ")}. Click a model field to pick one.` : `Connected to ${m.base}, but it has no models yet.`));
    if (m.recommended && L.provider === "ollama" && !names.includes(m.recommended)) s.append(el("div", "hint", `For a computer like yours, a good start is ${m.recommended}: ollama pull ${m.recommended}`));
  } else if (!m) { s.append(el("div", "hint", "Press “Find the models I have” to list what is installed.")); }
  out.push(s);
  if (lastState) {
    const h = lastState.hardware, a = lastState.advice, b = section("This computer", "", "llm");
    b.append(el("div", "hint", `${h.os} · ${h.chip} · ${h.ram_gb ? h.ram_gb + " GB memory" : "memory unknown"} · ${h.cores} cores. ${a.notes.join(" ")}`)); out.push(b);
  }
  return out;
}

function tabAccounts() {
  const out = [];
  let s = section("Gmail", "jobpipe reads your application emails (read-only) so it knows what you applied to and what came back: interviews, tests, rejections. It never sends or deletes mail.", "gmail");
  if (gmail.connected) {
    s.append(Object.assign(el("div", "statusline"), {}));
    s.lastChild.append(el("span", "ok-text", `✓ Connected as ${gmail.email}`), button("Disconnect", "btn", async () => {
      if (!confirm("Remove the saved Gmail password from this computer?")) return;
      try { gmail = await api("/api/gmail/disconnect", {}); loadHealth(); paint(); } catch (e) { toast(e.message, "warn"); } }));
  } else if (!gmail.email) {
    s.append(el("div", "hint warn-text", "Add your email address under About you first. That is the Gmail account jobpipe reads."));
  } else {
    s.append(el("div", "hint", `Connecting ${gmail.email}. Google needs an “app password”, not your normal password:`));
    const ol = el("ol", "steps-list");
    [["Turn on 2-Step Verification: ", "https://myaccount.google.com/security"], ["Create an app password named jobpipe: ", "https://myaccount.google.com/apppasswords"], ["Paste the 16 letters below.", null]].forEach(([t, u]) => { const li = el("li", "", t); if (u) { const a = el("a", "link", u.replace("https://", "")); a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer"; li.append(a); } ol.append(li); });
    s.append(ol);
    const row = el("div", "model-row"), f = el("div", "f"), pw = el("input"); pw.type = "password"; pw.autocomplete = "off"; pw.placeholder = "xxxx xxxx xxxx xxxx"; pw.setAttribute("aria-label", "Gmail app password");
    f.append(el("label", "", "App password"), pw);
    const msg = el("div", "hint"), go = button("Connect Gmail", "btn main", async () => {
      go.disabled = true; msg.textContent = "Signing in to Gmail…"; msg.className = "hint";
      try { gmail = await api("/api/gmail", {app_password: pw.value}); pw.value = ""; toast("Gmail connected.", "good"); loadHealth(); paint(); }
      catch (e) { msg.textContent = e.message; msg.className = "hint bad-text"; go.disabled = false; } });
    pw.onkeydown = e => { if (e.key === "Enter") go.click(); };
    row.append(f, go); s.append(row, msg, el("div", "hint", "The password is kept in your computer's own password store (Keychain on a Mac, Credential Manager on Windows), never in a file."));
  }
  out.push(s);
  s = section("Browser", "jobpipe fills in forms in its own browser window. You finish the parts only you can do (a “verify you are human” box, a signature) in that same window.", "browser");
  const f = el("div", "form"), b = S.browsers;
  const sel = field("Browser to use", S, "browser", {options: ["auto", "chrome", "msedge", "chromium"]}), bs = sel.querySelector("select");
  const label = {auto: "Automatic (Chrome, then Edge)", chrome: "Google Chrome" + (b.chrome ? "" : " (not found)"), msedge: "Microsoft Edge" + (b.msedge ? "" : " (not found)"), chromium: "Playwright's own Chromium"};
  [...bs.options].forEach(o => { o.textContent = label[o.value]; });
  f.append(sel); s.append(f);
  if (!b.chrome && !b.msedge) s.append(el("div", "hint warn-text", "Neither Chrome nor Edge was found. Install one, or choose Playwright's own Chromium and run  uv run playwright install chromium  once."));
  out.push(s);
  s = section("Is everything ready?", "", "x"); s.append(el("div", "checklist"));
  const list = s.lastChild; if (!health.length) list.append(el("div", "hint", "Checking…"));
  health.forEach(r => { const row = el("div", "check"), mark = el("span", "mark " + (r.ok ? "ok-text" : "bad-text"), r.ok ? "✓" : "✗"), why = el("span", "why", r.detail);
    row.append(mark, el("b", "", r.name), why); if (r.fix) row.append(el("span", "hint", "→ " + r.fix)); list.append(row); });
  s.append(button("Check again", "btn", async () => { await loadHealth(); paint(); })); s.lastChild.style.marginTop = "10px";
  out.push(s);
  s = section("Where your data is", "", "x");
  s.append(el("div", "hint", `${S.os}. Your profile and settings are in `), Object.assign(el("span", "pathbox"), {textContent: S.paths ? S.paths.config : "config/"}), el("span", "hint", " and everything else (jobs, tracker, screenshots, the browser's saved sign-ins) in "), Object.assign(el("span", "pathbox"), {textContent: S.paths ? S.paths.data : "data/"}), el("span", "hint", ". Nothing is stored anywhere else. Each save keeps the file it replaced next to it, ending in .bak."));
  out.push(s);
  return out;
}

const RENDER = {about: tabAbout, resumes: tabResumes, eligibility: tabEligibility, facts: tabFacts, answers: tabAnswers, search: tabSearch, models: tabModels, accounts: tabAccounts};

function paint() {
  if (!loaded) return;
  const keep = window.scrollY;
  root.replaceChildren();
  const tabs = el("div", "subtabs"); tabs.setAttribute("role", "tablist");
  const missing = new Set(comp.missing.map(m => m.tab));
  for (const [id, label] of TABS) { const a = el("a", id === tab ? "on" : "", label); a.href = "#/profile/" + id; if (missing.has(id)) a.append(el("span", "miss")); tabs.append(a); }
  root.append(tabs);
  filterText = tab === "facts" || tab === "answers" ? filterText : "";
  const body = el("div"); RENDER[tab]().forEach(n => body.append(n)); root.append(body);
  const bar = el("div", "savebar"); bar.id = "savebar";
  bar.append(el("span", "msg", ""), button("Discard changes", "btn", async () => { await load(); paint(); }), button("Save", "btn main", saveAll));
  root.append(bar); paintBar();
  window.scrollTo(0, keep);
}

window.profilePage = {
  async show(sub) {
    const next = TABS.some(t => t[0] === sub) ? sub : tab;
    if (next !== tab) { tab = next; filterText = ""; answersShown = 40; }
    try { if (!loaded || !anyPending()) await load(); } catch (e) { root.replaceChildren(el("div", "empty", "Could not load your profile: " + e.message)); return; }
    paint();
  },
};
})();
