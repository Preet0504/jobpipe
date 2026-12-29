"""Stage 2: hard rules first, then the local model scores the survivors and picks a resume."""
import json, re

from .common import NoVerdict, llm_json

NO_SPONSOR = re.compile(
    r"(?:not|unable to|cannot|can't|won't|will not|does not|doesn't|no)\b[^.]{0,50}?\bsponsor(?:ship)?\b(?!ed)|"
    r"without[^.]{0,50}?\bsponsorship|sponsorship[^.]{0,30}?(?:not (?:available|offered|provided)|unavailable)", re.I)
CITIZEN = re.compile(
    r"(?:u\.?s\.?|united states) citizen(?:ship)?[^.]{0,40}?(?:required|only|is a must)|"
    r"(?:must|required to) be (?:a )?(?:u\.?s\.?|united states) citizen|"
    r"(?:active|obtain|maintain|hold)[^.]{0,30}?security clearance|\bts/sci\b", re.I)
YEARS = re.compile(r"(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2}\s*)?\+?\s*years?[^.]{0,60}?experience", re.I)

OPTIONAL = re.compile(r"preferred|nice to have|bonus|desired|a plus|good to have", re.I)
REQUIRED = re.compile(r"required|minimum|basic qualifications|must have|requirements|what you.ll bring", re.I)
ABOUT_COMPANY = re.compile(r"\b(?:company|firm|organi[sz]ation|business)\b[^.]{0,30}\b(?:with|for|over|of)\s*$", re.I)


def years_asked(text):
    """The most years of experience the posting requires. Years listed as preferred, and a company's own age, do not count."""
    most = 0
    for m in YEARS.finditer(text):
        before = text[max(0, m.start() - 300):m.start()]
        last_optional = max((x.start() for x in OPTIONAL.finditer(before)), default=-1)
        last_required = max((x.start() for x in REQUIRED.finditer(before)), default=-1)
        if last_optional > last_required or ABOUT_COMPANY.search(before[-80:]) or int(m[1]) > 30:
            continue
        most = max(most, int(m[1]))
    return most


def rule_reject(job, f):
    text = job.get("description") or ""
    s = f["sponsorship"]
    if s["exclude_no_sponsorship"] and NO_SPONSOR.search(text):
        return "no visa sponsorship"
    if s["exclude_citizenship_or_clearance"] and CITIZEN.search(text):
        return "requires citizenship or clearance"
    years = years_asked(text)
    if years > f["max_years_experience"]:
        return f"asks for {years}+ years"
    top = job.get("salary_max")
    floor = f.get("min_hourly_usd") and f["min_hourly_usd"] * 2080
    floor = floor if "intern" in job["title"].lower() else f.get("min_salary_annual_usd")
    if floor and top and top < floor:
        return "pay below range"
    return None


_places = {}


async def in_us(location):
    """The model's call on a place the rules do not know. An unreadable reply leaves the job for the next run."""
    if location not in _places:
        out = await llm_json(f'Job location as written on a posting: "{location[:200]}". Is at least one of these places in the '
                             'United States? JSON: {"us": bool}')
        if not isinstance(out.get("us"), bool):
            raise NoVerdict("could not tell where this job is; will retry next run")
        _places[location] = out["us"]
    return _places[location]


def candidate_brief(p):
    return json.dumps({
        "education": p["education"], "experience": p["experience"],
        "visa": p["work_authorization"],
        "resumes": {k: {"for": v["use_for"], "summary": v["summary"]} for k, v in p["resumes"].items()},
    }, separators=(",", ":"))


async def score(job, p, f):
    """Returns (eligible, score, resume_key, reason)."""
    out = await llm_json(
        f"CANDIDATE: {candidate_brief(p)}\n\nJOB: {job['title']} at {job['company']} ({job.get('location')})\n"
        f"{(job.get('description') or '(no description)')[:6000]}\n\n"
        f"The candidate graduates {f['graduation_year']}. They want either a full-time entry-level job or a {', '.join(f['internship_terms'])} internship.\n"
        "eligible=false only for a hard blocker: a job based outside the United States, wrong degree or graduation window, needs a PhD, needs more than "
        f"{f['max_years_experience']} years, an explicit refusal to sponsor, required citizenship or clearance, or an "
        "internship that requires returning to school after graduation has passed. A posting that says nothing about "
        "visa sponsorship is NOT a blocker. Missing a preferred skill lowers the score but is not a blocker. "
        "score is skill fit 0-100 for an entry-level hire.\n"
        f'JSON: {{"eligible": bool, "score": int, "resume": one of {list(p["resumes"])}, "reason": "under 20 words"}}')
    resume = out.get("resume") if out.get("resume") in p["resumes"] else next(iter(p["resumes"]))
    eligible = out.get("eligible")
    try:
        points = int(out["score"])
    except (KeyError, TypeError, ValueError):
        points = None
    # An unreadable reply is not a "no": raising leaves the job 'new', so the next run scores it again.
    if not isinstance(eligible, bool) or (eligible and points is None):
        raise NoVerdict("model returned no usable score; will retry next run")
    return eligible, points or 0, resume, str(out.get("reason", ""))[:200]
