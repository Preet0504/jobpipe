"""Tracker (xlsx + csv) and Stage 4 question list."""
import csv, datetime as dt, json, os, re

from openpyxl import Workbook
from openpyxl.styles import Font

from .common import CONFIG, DATA, load, norm, norm_company, save

HEADER = ["Company", "Role", "Status", "Applied", "Location", "Platform", "Resume", "Score", "Note", "URL"]
APPLIED = ("applied", "unconfirmed", "rejected_by_company", "assessment", "interview", "offer")
TODO = ("manual", "captcha", "needs_info", "failed", "blocked")


def _date(ts):
    return dt.date.fromtimestamp(ts).isoformat() if ts else ""


def _row(j):
    return [j["company"], j["title"], j["status"], _date(j["applied_at"]), j["location"], j["ats"], j["resume"],
            j["score"], j["reason"], j["url"]]


# Words that do not make a different company: "Hatch" and "Hatch Technologies Group" are one, "Apex Clean Energy" is not "Apex".
GENERIC = {"technologies", "technology", "group", "labs", "lab", "systems", "holdings", "enterprises", "global", "america",
           "usa", "us", "research", "corporation", "software", "solutions"}
RANK = {"applied": 0, "assessment": 1, "interview": 2, "offer": 3}
SUFFIX = re.compile(r"( (inc|llc|ltd|corp|corporation|company|co|ai|io|com|org|net))+$")
# An email about changing the time of something that already exists never starts an application of its own.
UPDATE = re.compile(r"^\s*(re|fwd?):|\b(updated|revised|reschedul\w*|reminder|cancel+ed|change[sd]? to)\b", re.I)


def _tokens(name):
    return tuple(SUFFIX.sub("", norm(name)).split())


def _stage(events):
    """The one status an application ends at. A later, vaguer email never undoes an earlier stage; a rejection
    that comes last ends it; a stage reached after a rejection (a second round, a re-open) wins."""
    marked = sorted((d, s) for d, s in events if s != "applied")
    if not marked:
        return "applied"
    if marked[-1][1] == "rejected_by_company":
        return "rejected_by_company"
    return max((s for _, s in marked if s != "rejected_by_company"), key=RANK.get)


def _joined(name):
    """The name's letters run together, without trailing words like "Technologies Group"."""
    tokens = list(_tokens(name))
    while len(tokens) > 1 and tokens[-1] in GENERIC:
        tokens.pop()
    return "".join(tokens)


def _related(a, b):
    """Spellings of one company: the same letters ("IDX Exchange", "idxexchange.com") or one inside the other ("Hatch", "FindYourHatch")."""
    x, y = sorted((_joined(a), _joined(b)), key=len)
    return bool(x) and (x == y or (len(x) >= 5 and x in y))


def tracker_data(store, jobs=None):
    """(rows, unplaced). One row per application, newest activity first. Jobpipe's own applications and what Gmail
    knows are merged: an email without a role joins the one application it can only mean, and company spellings that
    start the same way ("Hatch", "Hatch Technologies Group") are one company. An email that names no role and cannot be
    placed on a single application is not counted (`unplaced` says how many), and an email about a change of time never
    makes an application of its own."""
    jobs = jobs if jobs is not None else store.rows("SELECT * FROM jobs")
    history = store.rows("SELECT * FROM history ORDER BY date")
    names = {}
    for src in (jobs, history):
        for r in src:
            names.setdefault(r["company_norm"], _tokens(r["company"]))
    canon = {}
    for key in sorted(names, key=lambda k: (len(names[k]), len(k))):
        parent = next((o for o in canon if canon[o] == o and names[o] and names[key][:len(names[o])] == names[o]
                       and len(o) >= 4 and set(names[key][len(names[o]):]) <= GENERIC), None)
        canon[key] = parent or key

    apps, unplaced = [], 0  # each: company, title, title_norm, ck, job, events [(ts, status, subject)]

    def new(company, title, title_norm, ck, job=None):
        a = {"company": company, "title": title, "tn": title_norm, "ck": ck, "job": job, "events": []}
        apps.append(a)
        return a

    for j in jobs:
        if j["status"] in APPLIED:
            a = new(j["company"], j["title"], j["title_norm"], canon[j["company_norm"]], j)
            if j["status"] not in ("applied", "unconfirmed"):
                a["events"].append((j["updated"] or j["applied_at"] or 0, j["status"], j["reason"] or ""))

    def candidates(ck):
        return [a for a in apps if a["ck"] == ck]

    def start(a):
        return (a["job"] or {}).get("applied_at") or min((e[0] for e in a["events"]), default=0)

    def matching(pool, tn):
        same = [a for a in pool if a["tn"] == tn]
        near = same or [a for a in pool if a["tn"] and (tn in a["tn"] or a["tn"] in tn) and min(len(tn), len(a["tn"])) >= 8]
        return same, near

    for h in (h for h in history if h["title_norm"]):  # emails that name the role create or join that role's row
        ck, tn = canon[h["company_norm"]], h["title_norm"]
        same, near = matching(candidates(ck), tn)
        target = near[0] if len(near) == 1 else (same[0] if same else None)
        if target is None:  # another spelling of the company already has this role
            kin = [a for a in apps if a["ck"] != ck and _related(a["company"], h["company"])]
            same, near = matching(kin, tn)
            target = near[0] if len(near) == 1 else None
        if target is None:
            if UPDATE.search(h["subject"] or "") and h["status"] != "applied":
                unplaced += 1
                continue
            target = new(h["company"], h["title"], tn, ck)
        target["events"].append((h["date"], h["status"], h["subject"]))
    for h in history:  # emails that do not name the role
        if h["title_norm"]:
            continue
        cands = candidates(canon[h["company_norm"]])
        ev = (h["date"], h["status"], h["subject"])
        if len(cands) == 1:
            cands[0]["events"].append(ev)
        elif cands and h["status"] == "applied":  # a receipt: the application it follows most closely
            before = [a for a in cands if start(a) <= h["date"]]
            max(before or cands, key=start)["events"].append(ev)
        else:  # no role and no single application it could be: not counted
            unplaced += 1

    rows = []
    for a in apps:
        j, ev = a["job"], a["events"]
        status = _stage([(d, s) for d, s, _ in ev])
        if status == "applied" and j and j["status"] == "unconfirmed" and not any(s == "applied" for _, s, _ in ev):
            status = "unconfirmed"
        said = sorted(e for e in ev if e[1] == status)
        applied_ts = (j or {}).get("applied_at") or min((d for d, _, _ in ev), default=0)
        last = max([d for d, _, _ in ev] + [(j or {}).get("applied_at") or 0])
        note = (said[-1][2] if said and status not in ("applied", "unconfirmed") else
                (j["reason"] if j and status == "unconfirmed" else (sorted(ev)[-1][2] if ev and not j else "")))
        rows.append({"company": a["company"], "role": a["title"], "status": status, "applied": _date(applied_ts),
                     "activity": _date(last), "location": (j or {}).get("location") or "",
                     "platform": j["ats"] if j else "Gmail", "resume": (j or {}).get("resume") or "",
                     "score": (j or {}).get("score") or "", "note": note or "", "url": (j or {}).get("url") or "",
                     "emails": len(ev), "ts": last})
    rows.sort(key=lambda r: -r["ts"])
    return rows, unplaced


def tracker_rows(store, jobs=None):
    return tracker_data(store, jobs)[0]


def applications(store, jobs=None):
    """The tracker as spreadsheet rows (HEADER order)."""
    return [[r["company"], r["role"], r["status"], r["applied"], r["location"], r["platform"], r["resume"], r["score"],
             r["note"], r["url"]] for r in tracker_rows(store, jobs)]


def export(store):
    jobs = store.rows("SELECT * FROM jobs")
    applied = applications(store, jobs)
    sheets = {"Applications": applied,
              "To do": [_row(j) for j in jobs if j["status"] in TODO],
              "Skipped": [_row(j) for j in jobs if j["status"] in ("rejected_filter", "duplicate", "closed")]}

    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        sheet.append(HEADER)
        for row in rows:
            sheet.append(row)
            for cell in sheet[sheet.max_row]:  # job text is untrusted: never let it act as a formula
                if cell.data_type == "f":
                    cell.data_type = "s"
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for letter, width in zip("ABCDEFGHIJ", (24, 45, 18, 12, 24, 12, 10, 7, 50, 60)):
            sheet.column_dimensions[letter].width = width
    tmp = DATA / f"tracker.{os.getpid()}.tmp.xlsx"  # the watcher and a run may export at once
    book.save(tmp)
    os.replace(tmp, DATA / "tracker.xlsx")
    with open(DATA / "tracker.csv", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        for row in applied:
            writer.writerow([f"'{c}" if str(c).startswith(("=", "+", "-", "@")) else c for c in row])


def write_questions(store):
    """data/questions.json: fill in 'answer', or use ./run.sh questions."""
    old = {q["key"]: q for q in load(DATA / "questions.json", [])}
    saved = load(CONFIG / "profile.json")["answers"]
    out = []
    blocking = ("SELECT * FROM questions WHERE key IN (SELECT qkey FROM job_questions q JOIN jobs j ON j.id=q.job_id "
                "WHERE j.status='needs_info')")
    for q in store.rows(blocking):
        answer = old.get(q["key"], {}).get("answer")
        waiting = [c for c in json.loads(q["companies"]) if f"{norm_company(c)}|{q['key']}" not in saved]
        if q["key"] not in saved and waiting:
            out.append({"key": q["key"], "question": q["question"], "options": json.loads(q["options"]),
                        "companies": json.loads(q["companies"]), "answer": answer})
    out.sort(key=lambda q: -len(q["companies"]))
    save(DATA / "questions.json", out)
    return out


def merge_answers(store):
    """Move answered questions into profile.json and requeue the jobs they unblock."""
    p = load(CONFIG / "profile.json")
    for q in load(DATA / "questions.json", []):
        if q.get("answer") not in (None, ""):
            p["answers"][norm(q["question"])] = q["answer"]
    save(CONFIG / "profile.json", p)
    return store.requeue_answered(set(p["answers"]))


def ask_in_terminal(store):
    questions = write_questions(store)
    if not questions:
        print("No open questions.")
        return
    print(f"{len(questions)} questions. Enter skips one, Ctrl-D stops.\n")
    try:
        for q in questions:
            print(f"{q['question']}  ({len(q['companies'])} companies)")
            for i, option in enumerate(q["options"], 1):
                print(f"  {i}. {option}")
            reply = input("> ").strip()
            if reply and q["options"] and reply.isdigit() and 0 < int(reply) <= len(q["options"]):
                reply = q["options"][int(reply) - 1]
            q["answer"] = reply or None
    except (EOFError, KeyboardInterrupt):
        print()
    save(DATA / "questions.json", questions)
    print(f"Saved. {merge_answers(store)} jobs will be retried on the next run.")
