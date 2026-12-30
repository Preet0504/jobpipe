"""What the Profile page reads and writes: your profile, search settings, model and browser, resumes, Gmail.

Everything is checked before it is saved, and the file it replaces is kept next to it as `.bak`.
"""
import copy, json, re, shutil
from pathlib import Path

from .. import common, discover, mail, osutil
from ..common import CONFIG, ROOT, load, local_url, save, window_seconds

STARTER = Path(__file__).resolve().parent.parent / "starter_profile.json"
RESUME_DIR = "resumes"
MAX_RESUME_BYTES = 8 * 2**20
TEXT_FACTS = {"citizenship", "gre", "notice_period_months", "coding_time_enjoyed", "hobby"}
LIST_FACTS = {"languages"}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class Invalid(ValueError):
    """Something the page sent is not acceptable; the message is shown to the person."""


# ---------- profile ----------

def starter():
    return json.loads(STARTER.read_text())


def kind_of(path):
    """What sort of value a profile path holds: 'bool', 'text' or 'list'. The page uses it to show the right input."""
    head, _, tail = path.partition(".")
    if head == "facts":
        return "list" if tail in LIST_FACTS else "text" if tail in TEXT_FACTS else "bool"
    if head == "work_authorization":
        return "text" if tail == "visa_status" else "bool"
    return {"willing_to_relocate": "bool", "relatives_at_companies": "bool"}.get(head, "text")


def read_profile():
    p = load(CONFIG / "profile.json")
    base = starter()
    return {"exists": p is not None, "profile": p if p is not None else base,
            "kinds": {f"{h}.{k}": kind_of(f"{h}.{k}") for h in ("facts", "work_authorization") for k in base[h]}}


def completeness(p):
    """What is still missing before jobpipe can apply for you, as [(label, tab)]."""
    c = p.get("contact") or {}
    steps = [("Your name", "about", bool(c.get("first_name") and c.get("last_name"))),
             ("Your email (also the Gmail account jobpipe reads)", "about", bool(EMAIL.match(c.get("email") or ""))),
             ("A phone number", "about", bool(c.get("phone"))),
             ("Where you live", "about", bool(c.get("city") and c.get("state"))),
             ("At least one school", "about", bool(p.get("education"))),
             ("A resume (PDF)", "resumes", bool(p.get("resumes"))),
             ("Whether you may work in the US", "eligibility", (p.get("work_authorization") or {}).get("authorized_to_work_in_us") is not None),
             ("Whether you will need sponsorship", "eligibility", (p.get("work_authorization") or {}).get("requires_sponsorship_now_or_future") is not None),
             ("Your confirmation that the answers are right", "about", bool(p.get("confirmed")))]
    return {"done": sum(ok for _, _, ok in steps), "of": len(steps), "missing": [{"label": a, "tab": b} for a, b, ok in steps if not ok]}


def _backup(path):
    if Path(path).exists():
        shutil.copy2(path, str(path) + ".bak")


def _clean_resumes(resumes):
    if not isinstance(resumes, dict):
        raise Invalid("resumes must be a list of named files")
    out = {}
    for name, r in resumes.items():
        path = str((r or {}).get("path") or "")
        full = (ROOT / path).resolve()
        if not path or ROOT.resolve() not in full.parents or full.suffix.lower() != ".pdf":
            raise Invalid(f"resume “{name}” must be a PDF inside the jobpipe folder")
        out[str(name)[:40]] = {"path": path, "use_for": str(r.get("use_for") or "")[:300], "summary": str(r.get("summary") or "")[:500]}
    return out


def save_profile(body):
    """Replace the named top-level parts of the profile (the rest is untouched). Returns what is missing now."""
    if not isinstance(body, dict) or not body:
        raise Invalid("nothing to save")
    p = load(CONFIG / "profile.json") or starter()
    shape = {"contact": dict, "links": dict, "education": list, "experience": list, "projects": list, "resumes": dict,
             "work_authorization": dict, "demographics": dict, "answers": dict, "facts": dict, "fields": dict,
             "previous_employers_extra": list, "confirmed": bool}
    for key, value in body.items():
        if key.startswith("_") and key != "_note":
            raise Invalid(f"unknown part: {key}")
        if key in shape and not isinstance(value, shape[key]):
            raise Invalid(f"{key} has the wrong shape")
        p[key] = value
    email = (p.get("contact") or {}).get("email") or ""
    if email and not EMAIL.match(email):
        raise Invalid("that email address does not look right")
    p["resumes"] = _clean_resumes(p.get("resumes") or {})
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in (p.get("answers") or {}).items()):
        raise Invalid("saved answers must be text")
    if body.get("confirmed") is True:
        left = completeness({**p, "confirmed": True})["missing"]
        if left:
            raise Invalid("not yet: " + ", ".join(m["label"].lower() for m in left) + " still to fill in")
    CONFIG.mkdir(exist_ok=True)
    _backup(CONFIG / "profile.json")
    save(CONFIG / "profile.json", p)
    return completeness(p)


def upload_resume(filename, data):
    """Save an uploaded PDF in the resumes folder; returns the path to put in the profile."""
    if len(data) > MAX_RESUME_BYTES:
        raise Invalid("that file is larger than 8 MB")
    if not data.startswith(b"%PDF"):
        raise Invalid("that is not a PDF")
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(filename or "resume").stem).strip(" ._")[:60] or "resume"
    folder = ROOT / RESUME_DIR
    folder.mkdir(exist_ok=True)
    target, n = folder / f"{stem}.pdf", 2
    while target.exists():
        target, n = folder / f"{stem}-{n}.pdf", n + 1
    target.write_bytes(data)
    return f"{RESUME_DIR}/{target.name}"


# ---------- search settings, model, browser ----------

def _num(lo, hi, null=False):
    def check(v):
        if v is None and null:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise Invalid(f"must be a number from {lo} to {hi}")
        return v
    return check


def _words(v):
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise Invalid("must be a list of words")
    return [x.strip() for x in v if x.strip()]


def _flag(v):
    if not isinstance(v, bool):
        raise Invalid("must be on or off")
    return v


def _window(v):
    try:
        window_seconds(v)
    except ValueError as e:
        raise Invalid(str(e))
    return v.strip().lower()


def _flags_of(*names):
    def check(v):
        if not isinstance(v, dict):
            raise Invalid("wrong shape")
        return {**v, **{k: _flag(v[k]) for k in names if k in v}}
    return check


def _jobright(v):
    if not isinstance(v, dict):
        raise Invalid("wrong shape")
    out = dict(v)
    if "enabled" in v:
        out["enabled"] = _flag(v["enabled"])
    if "pages" in v:
        out["pages"] = int(_num(1, 50)(v["pages"]))
    if "queries" in v:
        out["queries"] = _words(v["queries"])
    return out


def _boards(v):
    if not isinstance(v, dict) or not all(isinstance(x, list) for x in v.values()):
        raise Invalid("wrong shape")
    return {k: _words(x) for k, x in v.items()}


def _platforms(v):
    if not isinstance(v, dict):
        raise Invalid("wrong shape")
    return {k: _flag(x) for k, x in v.items()}


def _job_types(v):
    v = _words(v)
    if not v or not set(v) <= {"new_grad", "internship"}:
        raise Invalid("choose new grad, internship, or both")
    return v


def _text(limit):
    def check(v):
        if not isinstance(v, str) or len(v) > limit:
            raise Invalid(f"keep it under {limit} characters")
        return v.strip()
    return check


def _country(v):
    code = v.strip().upper() if isinstance(v, str) else None
    if code is None or (code and code not in discover.COUNTRY_NAMES):
        raise Invalid("choose one of: " + ", ".join(sorted(discover.COUNTRY_NAMES)) + ", or leave it empty to look everywhere")
    return code


FILTERS = {
    "want": _text(600), "posted_within": _window, "job_types": _job_types, "graduation_year": lambda v: int(_num(2000, 2100)(v)),
    "internship_terms": _words, "role_keywords": _words, "exclude_title_keywords": _words,
    "country": _country,
    "remote_ok": _flag, "max_years_experience": lambda v: int(_num(0, 30)(v)),
    "min_salary_annual_usd": _num(0, 10_000_000, null=True), "min_hourly_usd": _num(0, 10_000, null=True),
    "sponsorship": _flags_of("exclude_no_sponsorship", "exclude_citizenship_or_clearance"),
    "min_match_score": lambda v: int(_num(0, 100)(v)), "max_per_company": lambda v: int(_num(0, 1000)(v)),
    "exclude_companies": _words, "skip_mail_senders": _words, "jobright": _jobright, "scan_company_boards": _flag, "extra_boards": _boards,
    "platforms": _platforms, "workers": lambda v: int(_num(1, 16)(v)), "review_essays": _flag, "background_watcher": _flag,
}
PROVIDERS = ("ollama", "openai")
BROWSERS = ("auto", "chrome", "msedge", "chromium")
MODEL_NAME = re.compile(r"^[\w.:/@+-]{1,200}$")


def read_settings():
    return {"filters": common.filters() or {}, **common.settings(), "os": osutil.NAME, "countries": discover.COUNTRY_NAMES,
            "browsers": {k: bool(osutil.browser_path(k)) for k in ("chrome", "msedge")},
            "paths": {"config": str(CONFIG), "data": str(common.DATA)}}


def save_settings(body):
    if not isinstance(body, dict) or not body:
        raise Invalid("nothing to save")
    if "filters" in body:
        current = common.filters() or {}
        new = body["filters"]
        if not isinstance(new, dict):
            raise Invalid("wrong shape")
        for key, value in new.items():
            if key in FILTERS:
                try:
                    current[key] = FILTERS[key](value)
                except Invalid as e:
                    raise Invalid(f"{key.replace('_', ' ')}: {e}")
        _backup(CONFIG / "filters.json")
        save(CONFIG / "filters.json", current)
    if "llm" in body or "browser" in body:
        have = load(CONFIG / "settings.json", {}) or {}
        if "llm" in body:
            llm = {**common.settings()["llm"], **(body["llm"] or {})}
            if llm["provider"] not in PROVIDERS:
                raise Invalid("choose Ollama or an OpenAI-compatible server")
            llm["base_url"] = (llm.get("base_url") or "").strip().rstrip("/")
            if llm["base_url"] and not local_url(llm["base_url"]):
                raise Invalid("the model server must be on this computer: use an address starting http://127.0.0.1 or http://localhost")
            for k in ("model", "question_model"):
                llm[k] = (llm.get(k) or "").strip()
                if llm[k] and not MODEL_NAME.match(llm[k]):
                    raise Invalid("that model name has characters a model name cannot have")
            if not llm["model"]:
                raise Invalid("choose a model")
            llm["parallel"] = int(_num(1, 16)(llm.get("parallel") or common.PARALLEL))
            have["llm"] = llm
        if "browser" in body:
            if body["browser"] not in BROWSERS:
                raise Invalid("unknown browser")
            have["browser"] = body["browser"]
        _backup(CONFIG / "settings.json")
        save(CONFIG / "settings.json", have)
    return read_settings()


async def suggest_filters(want):
    """Turn a description of the jobs someone wants, in their own words, into title words and search phrases for the
    lists on the page. They are suggestions: nothing is saved until the person saves."""
    want = str(want or "").strip()[:600]
    if len(want) < 3:
        raise Invalid("describe the jobs you want first")
    f = common.filters() or {}
    place = discover.COUNTRY_NAMES.get((f.get("country") or "").upper())
    out = await common.llm_json(
        f'A person describes the jobs they want: "{want}".\n' + (f"They are looking in {place}.\n" if place else "")
        + "Reply with JSON: {\"role_keywords\": [...], \"exclude_title_keywords\": [...], \"queries\": [...]}.\n"
        "role_keywords: 8 to 25 lowercase words or short phrases that appear in the titles of jobs they would take, with the "
        "usual synonyms and abbreviations that people really use. exclude_title_keywords: words in a title that mean a different kind or level of job "
        "than they want (seniority words when they want an entry-level job; nothing that they asked for). queries: 5 to 9 phrases "
        "to type into a job search site, each a job title with its level.", think="low")

    def words(v, n, long=40):
        seen = []
        for x in v if isinstance(v, list) else []:
            x = re.sub(r"\s+", " ", str(x)).strip().lower()[:long]
            if x and x not in seen:
                seen.append(x)
        return seen[:n]
    roles = words(out.get("role_keywords"), 30)
    # A word that is part of a job they asked for is never a reason to skip a title ("executive" in "account executive").
    asked = set(re.findall(r"[a-z0-9+#.]+", want.lower())) | {w for k in roles for w in k.split()}
    result = {"role_keywords": roles, "queries": words(out.get("queries"), 9, 90),
              "exclude_title_keywords": [x for x in words(out.get("exclude_title_keywords"), 30) if not set(x.split()) & asked]}
    if not result["role_keywords"]:
        raise Invalid("the model did not give usable words. Try again, or describe the jobs a little more.")
    return result


# ---------- Gmail ----------

def gmail_status():
    email = ((load(CONFIG / "profile.json") or {}).get("contact") or {}).get("email") or ""
    return {"email": email, "connected": bool(email and osutil.secret_exists(mail.SERVICE, email))}


def gmail_connect(password):
    """Save the app password, then prove it works by signing in once. A password that fails is not kept."""
    email = gmail_status()["email"]
    if not email:
        raise Invalid("add your email address under About you first")
    password = (password or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9 ]{16,19}", password):
        raise Invalid("an app password is 16 letters (Google shows it in four groups of four)")
    try:
        osutil.secret_set(mail.SERVICE, email, password)
    except (ValueError, RuntimeError) as e:
        raise Invalid(str(e))
    mail._conn.pop(email, None)
    try:
        mail._connect(email).logout()
    except Exception as e:
        osutil.secret_delete(mail.SERVICE, email)
        raise Invalid("Gmail did not accept it: " + ("check the password and that 2-Step Verification is on" if "AUTHENTICATIONFAILED" in str(e).upper() or "credentials" in str(e).lower() else str(e)[:120]))
    return gmail_status()


def gmail_disconnect():
    email = gmail_status()["email"]
    if email:
        osutil.secret_delete(mail.SERVICE, email)
        mail._conn.pop(email, None)
    return gmail_status()


def demo_profile():
    """A made-up person, for the demo page and the README's screenshots."""
    p = copy.deepcopy(starter())
    p["confirmed"] = True
    p["contact"].update(first_name="Alex", last_name="Rivera", preferred_name="Alex", email="alex.rivera@example.com", phone="555-0100",
                        city="Austin", state="TX", country="United States", postal_code="78701")
    p["links"].update(linkedin="https://www.linkedin.com/in/example", github="https://github.com/example")
    p["education"] = [{"school": "Example State University", "degree": "Master's", "major": "Computer Science", "gpa": "3.6", "start": "2025-08", "end": "2027-05"}]
    p["experience"] = [{"company": "Northwind Labs", "title": "Software Engineer Intern", "start": "2025-05", "end": "2025-08"}]
    p["projects"] = [{"name": "Realtime chat in Go", "link": "https://github.com/example/chat", "time": "2026-03"}]
    p["resumes"] = {"SDE": {"path": "resumes/alex-rivera-sde.pdf", "use_for": "backend and general software", "summary": "Go services, Postgres, Kafka."}}
    p["work_authorization"].update(visa_status="F-1", authorized_to_work_in_us=True, requires_sponsorship_now_or_future=True, us_citizen=False, permanent_resident=False)
    p["earliest_start_date"], p["earliest_internship_start"], p["willing_to_relocate"] = "2027-06-01", "2027-05-15", True
    p["sponsorship_details"] = "F-1 student graduating May 2027. I plan to work on OPT, and will need H-1B sponsorship later."
    p["answers"] = {"are you willing to submit to a background check": "Yes", "how many years of python experience do you have": "3"}
    return p
