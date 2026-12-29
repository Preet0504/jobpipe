"""Answer new wordings of questions from the named fields in profile.json.

All of a form's open questions go to the model (the question model chosen under Profile → Models) together: one call picks which
category tags to look at, one answers each question from the fields under those tags and names the fields it used. That
answer is what goes in the form. Code only checks that it is a real option and that the fields exist. Each answer is
kept, with the fields it came from, in data/question_map.json, where you can read or correct it. A question your fields
do not settle is left for you.
"""
from .common import DATA, llm_json, load, norm, question_model, save

MAP = DATA / "question_map.json"
BATCH = 10  # questions per call: more would not fit the model's context window with the evidence
_unmapped = set()

# What each category tag on a field means. The model reads this list and picks the tags it wants to look at.
TAGS = {
    "work": "US work authorization, visa, sponsorship, CPT, citizenship",
    "export": "citizenship and 'US person' status for export control, security clearance",
    "education": "degrees, school, whether still studying, graduation date, GPA, test scores, publications",
    "experience": "skills, tools and kinds of work done, self-ratings, certifications, past employers",
    "history": "past employers, earlier applications, people known at the company, referrals, pending offers",
    "legal": "convictions, being fired, debarment, non-competes, background and drug checks",
    "location": "where the applicant lives, relocating, working on site, travel, preferred offices",
    "availability": "start dates, notice period, salary, offer deadlines, CPT timing",
    "consent": "agreeing to terms, certifying the application is true, marketing messages, background checks",
    "about": "gender, race, veteran, disability, age, languages, hobby, how the applicant heard about the job",
}


def fields(p):
    """name -> (what it records, your value). "from" points at a value kept elsewhere in the profile."""
    out = {}
    for name, spec in (p.get("fields") or {}).items():
        value = spec.get("value")
        if "from" in spec:
            value = p
            for part in spec["from"].split("."):
                value = (value or {}).get(part)
        if value is None:
            continue
        if isinstance(value, bool):
            value = "Yes" if value else "No"
        elif isinstance(value, list):
            value = ", ".join(value)
        out[name] = (spec["ask"], str(value))
    return out


def _match(options, answer):
    return next((o for o in options if norm(o) == norm(str(answer))), None)


def _several(field):
    return field["type"] == "checkbox" and len(field.get("options") or []) > 1


def _listing(job, asked):
    out = [f"COMPANY: {job.get('company')}. JOB: {job.get('title')} ({job.get('location') or 'location unknown'})"]
    for n, field in enumerate(asked, 1):
        options = field.get("options") or []
        out.append(f"QUESTION {n}: {field['label']}"
                   + (f"\nHELP TEXT: {field['hint'][:300]}" if field.get("hint") else "")
                   + (f"\nOPTIONS: {options}" if options else "")
                   + ("\nSeveral may be ticked." if _several(field) else ""))
    return "\n\n".join(out)


def _by_number(out, key):
    items = out.get(key)
    return {i["n"]: i for i in items if isinstance(i, dict) and isinstance(i.get("n"), int)} if isinstance(items, list) else {}


def _proposal(item, field, known):
    """The model's answer to one question, if it is a real option resting on fields you have."""
    names, answer, options = item.get("fields"), item.get("answer"), field.get("options") or []
    if not isinstance(names, list) or not names or answer in (None, "", [], "null"):
        return None
    if not all(isinstance(n, str) and n in known for n in names):
        return None
    if options:
        picked = [_match(options, a) for a in (answer if isinstance(answer, list) else [answer])]
        answer = None if not all(picked) else picked if _several(field) else picked[0] if len(picked) == 1 else None
    else:
        answer = str(answer).strip()
    return None if answer is None else {"from": {n: known[n][1] for n in names}, "answer": answer}


async def _work_out(job, asked, p, known):
    """One result (or None) per question; None for the lot when the model's reply could not be read."""
    listing = _listing(job, asked)
    model = question_model()
    out = await llm_json(
        "An applicant's details are filed under these tags:\n" + "\n".join(f"- {t}: {d}" for t, d in TAGS.items())
        + f"\n\n{listing}\n\nWhich tags do you need to look at to answer these questions? Pick every tag that could hold "
        'an answer. JSON: {"tags": [tag names]}', think="medium", model=model)
    picked = set(out.get("tags") or []) if isinstance(out.get("tags"), list) else set()
    shown = {n: v for n, v in known.items()
             if not p["fields"][n].get("categories") or picked & set(p["fields"][n]["categories"])}
    shown = shown if picked and shown else known
    out = await llm_json(
        "What is recorded about a job applicant, one line per field:\n"
        + "\n".join(f"[{n}] {ask} = {value}" for n, (ask, value) in shown.items())
        + f"\n\n{listing}\n\nAnswer every question separately, from these lines only, and name the fields each answer "
        "rests on. A line about a different thing does not count, even when it is related: if nothing covers what is "
        "asked, answer null. Never guess. The wording will differ from the record, so match by meaning, including what "
        "necessarily follows (a citizen of one country only is not a citizen of another; an employer not listed was "
        "never worked for). Whether they are able to work somewhere depends on willingness to relocate, not on where "
        "they live now. Read negations such as 'without sponsorship' and 'other than' carefully. Copy options exactly; "
        'where several may be ticked, answer with a list. JSON: {"answers": [{"n": question number, "fields": [field '
        'names], "answer": string, list or null}]}', think="medium", model=model)
    replies = _by_number(out, "answers")
    if not replies:
        return None
    return [_proposal(replies.get(n) or {}, field, shown) for n, field in enumerate(asked, 1)]


async def recall_many(asked, job, p):
    """A value for each field, or None where your fields do not settle it."""
    known = fields(p)
    if not known:
        return [None] * len(asked)
    company = norm(job.get("company"))
    keys = [f"{norm(f['label'])}|" + "|".join(norm(o) for o in f.get("options") or []) for f in asked]
    values, todo, mapped = {}, {}, load(MAP, {})
    for key, field in zip(keys, asked):
        hit = mapped.get(f"{company}|{key}") or mapped.get(key)
        if hit and all(known.get(n, ("", None))[1] == v for n, v in hit["from"].items()):  # your values have not changed
            values[key] = hit["answer"]
        elif (company, key) not in _unmapped:
            todo[key] = field
    pending = list(todo.items())
    groups = [pending[i:i + BATCH] for i in range(0, len(pending), BATCH)]
    while groups:
        group = groups.pop(0)
        results = await _work_out(job, [f for _, f in group], p, known)
        if results is None and len(group) > 1:  # one bad reply must not lose the whole form
            groups += [[one] for one in group]
            continue
        mapped = load(MAP, {})  # read again: other applications were being filled meanwhile
        for (key, field), result in zip(group, results or [None]):
            if not result:
                _unmapped.add((company, key))
                continue
            one_company = any(p["fields"][n].get("per_company") for n in result["from"])
            mapped[f"{company}|{key}" if one_company else key] = {"question": field["label"], **result}
            values[key] = result["answer"]
        save(MAP, mapped)
    return [values.get(key) for key in keys]


async def recall(field, job, p):
    return (await recall_many([field], job, p))[0]
