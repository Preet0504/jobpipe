"""Stage 2: hard rules first, then the local model scores the survivors and picks a resume."""
import json, re

from . import discover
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


async def in_country(location, country="the United States"):
    """The model's call on a place the rules do not know. An unreadable reply leaves the job for the next run."""
    key = (location, country)
    if key not in _places:
        out = await llm_json(f'Job location as written on a posting: "{location[:200]}". Is at least one of these places in '
                             f'{country}? JSON: {{"in_country": bool}}')
        if not isinstance(out.get("in_country"), bool):
            raise NoVerdict("could not tell where this job is; will retry next run")
        _places[key] = out["in_country"]
    return _places[key]


def candidate_brief(p):
    return json.dumps({
        "education": p["education"], "experience": p["experience"],
        "visa": p["work_authorization"],
        "resumes": {k: {"for": v["use_for"], "summary": v["summary"]} for k, v in p["resumes"].items()},
    }, separators=(",", ":"))


def score_prompt(job, p, f):
    """What the model is asked about one job. It follows your settings: your own description of the jobs you want, your
    country, your level, and whether you need sponsorship, so it is not tied to one kind of job or place."""
    entry = (f.get("max_years_experience") or 0) <= 3
    kinds = [k for k, on in (("a full-time job", "new_grad" in f["job_types"]),
                             (f"an internship ({', '.join(f['internship_terms'])})" if f.get("internship_terms") else "an internship", "internship" in f["job_types"])) if on]
    want = (f.get("want") or "").strip()
    place = discover.COUNTRY_NAMES.get((f.get("country") or "").upper())
    sponsor = f.get("sponsorship") or {}
    blockers = [f"a job based outside {place}"] if place else []
    if entry:
        blockers += ["wrong degree or graduation window", "needs a PhD"]
    blockers.append(f"needs more than {f['max_years_experience']} years")
    if sponsor.get("exclude_no_sponsorship"):
        blockers.append("an explicit refusal to sponsor")
    if sponsor.get("exclude_citizenship_or_clearance"):
        blockers.append("required citizenship or clearance")
    if "internship" in f["job_types"] and entry:
        blockers.append("an internship that requires returning to school after graduation has passed")
    return (
        f"CANDIDATE: {candidate_brief(p)}\n\nJOB: {job['title']} at {job['company']} ({job.get('location')})\n"
        f"{(job.get('description') or '(no description)')[:6000]}\n\n"
        + (f"The candidate graduates {f['graduation_year']}. " if entry else "")
        + f"They want {' or '.join(kinds) or 'a job'}."
        + (f' In their own words, the jobs they want: "{want[:600]}".' if want else "") + "\n"
        f"eligible=false only for a hard blocker: {', '.join(blockers)}. "
        + ("A posting that says nothing about visa sponsorship is NOT a blocker. " if sponsor.get("exclude_no_sponsorship") else "")
        + "Missing a preferred skill lowers the score but is not a blocker. "
        f"score is how well the job fits what they want and what their resumes show, 0-100{' for an entry-level hire' if entry else ''}.\n"
        f'JSON: {{"eligible": bool, "score": int, "resume": one of {list(p["resumes"])}, "reason": "under 20 words"}}')


async def score(job, p, f):
    """Returns (eligible, score, resume_key, reason)."""
    out = await llm_json(score_prompt(job, p, f))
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
