"""Turn a form field into a value.

Order: your own saved answers, profile rules, then (soft questions only) the local model.
Legal and factual questions that the profile cannot answer are never guessed: they return PARK.
"""
import calendar, datetime, functools, json, re

from pypdf import PdfReader

from . import discover, recall
from .common import ROOT, llm_json, norm, norm_company

PARK, SKIP = object(), object()
DECLINE = re.compile(r"decline|don'?t wish|do not wish|prefer not|not (?:wish|want) to|choose not", re.I)

# Only the profile or your saved answers may answer these.
HARD = re.compile(
    r"clearance|citizen|permanent resident|green card|felony|convict|criminal|export control|\bitar\b|non-?compete|"
    r"restrictive covenant|government (official|employee)|arbitration|drug test|polygraph|conflict of interest|"
    r"debarred|\bvisa\b|authori[sz](ed|ation to work)|work authori[sz]ation|sponsor|relative|family member|previously|former(ly)? employ|ever (been )?"
    r"(employed|worked)|veteran|disabilit|date of birth|social security|\bssn\b|driver'?s licen[sc]e|license number|"
    r"references?\b", re.I)
# Attestations that no software was used cannot be signed truthfully by this pipeline.
NO_AI = re.compile(
    r"\b(without|not use|not used|not using|no use of)\b.{0,50}\b(ai|artificial intelligence|automation|automated|chatgpt|bots?)\b|"
    r"personally (completed|filled|prepared|written|answered)|"
    r"completed (this|the|my) (application|form) (myself|personally|on my own)|"
    r"\b(ai|artificial intelligence)\b.{0,60}\b(application|interview)\b.{0,40}(policy|guideline|agree|confirm)", re.I)
CONSENT = re.compile(r"acknowledge|certify|i agree|i consent|i have read|privacy|accurate|truthful|terms", re.I)
MARKETING = re.compile(r"\bsms\b|text message|marketing|newsletter|talent (community|pool|network)|future (roles|opportunities)", re.I)
NON_US = re.compile(r"\b(canada|united kingdom|uk|europe|eu|india|australia|germany|mexico|japan|singapore|brazil)\b", re.I)


def yes_no(value):
    return "Yes" if value else "No"


def pick(options, answer):
    """Match an answer to one of the offered options, or None."""
    if not options or answer is None:
        return None
    want = norm(str(answer))
    if want == "decline":
        return next((o for o in options if DECLINE.search(o)), None)
    normed = [(norm(o), o) for o in options]
    for test in (lambda n: n == want,
                 lambda n: n.startswith(want + " "),
                 lambda n: f" {want} " in f" {n} ",
                 lambda n: len(n) > 3 and f" {n} " in f" {want} "):
        hits = [o for n, o in normed if want and test(n)]
        if hits:
            return hits[0]
    return None


MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}


def can_start_by(label, job, p):
    """'Yes'/'No' for "can you start <Month Year>?" questions, else None."""
    low = label.lower()
    if not re.search(r"(available|able).{0,40}\b(start|begin)|\b(start|begin).{0,30}(work|employment|full)", low):
        return None
    found = re.search(rf"\b({'|'.join(MONTHS)})\b\D{{0,12}}(20\d\d)", low)
    if not found:
        return None
    intern = re.search(r"\bintern|co-?op", job["title"], re.I)
    mine = p["earliest_internship_start" if intern else "earliest_start_date"][:7]
    return yes_no(mine <= f"{found[2]}-{MONTHS[found[1]]:02d}")


async def essay(prompt):
    """Free text from the model, as written. Only leftover JSON or notes to itself are rejected."""
    for _ in range(2):
        out = await llm_json(prompt)
        text = str(out.get("answer") or "").strip()
        if out.get("known") is not True or not text:
            return None
        if not re.search(r"[{}]", text):
            return text
    return None


RATING = re.compile(r"\brate\b|\brating\b|on a scale|scale of|proficien|familiar|how (comfortable|experienced|skilled)|"
                    r"(level|degree) of (experience|expertise|familiarity)", re.I)


def top_rating(label, options):
    """The highest step of a self-rating scale, or None when this is not one."""
    if not RATING.search(label):
        return None
    if not options:
        scale = re.search(r"\b1\s*(?:-|to|\u2013)\s*(5|10)\b", label)
        return scale[1] if scale else None
    steps = [re.match(r"\s*(\d{1,2})\b(?!\s*\+?\s*(?:years?|yrs?|months?))", o, re.I) for o in options]
    if len(options) >= 3 and all(steps):
        return max(zip((int(m[1]) for m in steps), options))[1]
    words = [o for o in options if re.search(r"\bexpert\b", o, re.I)] or \
            [o for o in options if re.search(r"\badvanced\b", o, re.I)]
    return words[0] if words else None


def pick_range(options, number):
    """'3.6' -> '3.5-3.8' among range options."""
    for option in options:
        found = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", option)]
        if len(found) == 2 and found[0] <= number <= found[1]:
            return option
        if len(found) == 1 and (re.search(r"<|below|under|less", option, re.I) and number < found[0] or
                                re.search(r">|above|over|more|\+|higher", option, re.I) and number >= found[0]):
            return option
    return None


@functools.lru_cache
def resume_text(path):
    try:
        return " ".join(page.extract_text() for page in PdfReader(path).pages)[:8000]
    except Exception:
        return ""


def _rules(label, job, p, store):
    """Profile-derived value, PARK if the profile lacks a needed fact, or None if no rule applies."""
    c, links, edu = p["contact"], p["links"], p["education"][0]
    auth, demo = p["work_authorization"], p["demographics"]
    low = label.lower().replace("*", "").replace("✱", "").strip()

    def has(rx):
        return re.search(rx, low)

    short = len(low) < 60
    facts = p.get("facts") or {}  # things you told us once, so reworded questions do not park again
    if low in ("date", "today's date", "todays date"):
        return datetime.date.today().isoformat()
    if facts.get("no_convictions") and has(r"convicted|felony|misdemeanor|no contest") and not has(r"\bnever\b|not been"):
        return "No"
    if facts.get("no_security_clearance") and has(r"(hold|have|possess).{0,30}clearance") and not has(r"obtain|eligible|able to"):
        return "No"
    if facts.get("no_restrictive_agreements") and has(r"non-?compete|restrictive covenant|conflict of interest|contractual commitment|employment agreement") and not has(r"\bagree to\b|willing"):
        return "No"
    if facts.get("accepts_drug_test") and has(r"(willing|agree|consent|able).{0,60}(drug (test|screen)|background check)"):
        return "Yes"
    if facts.get("not_referred") and has(r"were you referred|have you been referred|referred by (anyone|an employee|someone)"):
        return "No"
    if facts.get("knows_no_one") and has(r"\b(know|related to) (anyone|someone)\b"):
        return "No"
    if facts.get("never_terminated") and has(r"\b(terminated|fired|dismissed|asked to resign)\b") and has(r"\bever\b") and not has(r"\bnever\b"):
        return "No"
    if facts.get("needs_no_accommodation"):
        if has(r"essential (job )?(functions|duties)") and has(r"(able to|can you).{0,20}perform"):
            return "Yes"
        if has(r"(do|will) you (require|need).{0,40}accommodation"):
            return "No"
    if facts.get("on_cpt") and has(r"\bcurrently\b") and has(r"\bcpt\b|curricular practical"):
        return "Yes"
    if facts.get("gre") and has(r"\bgre\b") and has(r"score"):
        return facts["gre"]
    if facts.get("no_sat_act") and has(r"\b(sat|act)\b.{0,20}score"):
        return "Did not take"
    if facts.get("notice_period_months") and has(r"notice period"):
        return facts["notice_period_months"]
    if facts.get("willing_to_travel") and has(r"(willing|able|open|comfortable).{0,40}\btravel"):
        return "Yes"
    if facts.get("never_debarred") and has(r"debarred|excluded by the") and not has(r"\bnever\b|not been"):
        return "No"
    if facts.get("languages") and has(r"bilingual|(what|which).{0,20}languages.{0,20}(speak|fluent)|languages do you speak"):
        return "Yes: " + ", ".join(facts["languages"])
    if has(r"\bsms\b|whatsapp|text messag") and not has(r"number$"):
        return "No"
    if has(r"\b(second|minor|additional)\b") and has(r"major|minor|discipline|field of study|degree"):
        return PARK
    if has(r"who referred|referrer|referred you|name of (the )?(employee|person) who"):
        return "N/A"
    company = norm(job["company"])
    if company and company in norm(low) and has(r"have you (ever |previously )?(worked|been employed|interned) (at|for|by)|(currently|previously) an employee"):
        past = [e["company"] for e in p["experience"]] + p.get("previous_employers_extra", [])
        return yes_no(norm_company(job["company"]) in map(norm_company, past))
    if has(r"relative|family member|related to any"):
        relatives = p.get("relatives_at_companies")
        if relatives is False:  # "none"
            relatives = []
        if not isinstance(relatives, list):
            return PARK
        return yes_no(norm_company(job["company"]) in map(norm_company, relatives))
    if has(r"previously (been )?(employed|worked)|former(ly)? (an )?employ|ever (been )?(employed|worked)|worked (for|at|here).{0,30}before|current or former"):
        past = [e["company"] for e in p["experience"]] + p.get("previous_employers_extra", [])
        return yes_no(norm_company(job["company"]) in map(norm_company, past))
    if has(r"(applied|interviewed).{0,30}(before|previously|in the past)|previously (applied|interviewed)"):
        seen = store and store.rows("SELECT 1 FROM history WHERE company_norm=? LIMIT 1", norm_company(job["company"]))
        return "Yes" if seen else PARK
    if facts.get("citizenship") == "India" and has(r"\b(cuba|iran|north korea|syria)\b") and has(r"citizen|national|resident") \
            and not has(r"other than|not (one of|in|on|included)"):
        return "No"
    if facts.get("say_yes_to_cpt") and has(r"(require|need)\w*\b.{0,30}(\bcpt\b|curricular practical)") and not has(r"sponsor|without"):
        return "Yes"
    willing = has(r"\b(willing|able|comfortable|open|can you|are you ok|requires?)\b")
    place = has(r"commut|relocat|on.?site|in.?person|in[- ](the |our )?[\w ,]{0,30}office|days (a|per|each) week")
    if willing and place and p["willing_to_relocate"] and not has(r"currently (located|living|based)|do you (live|reside)|authori[sz]|sponsor"):
        return PARK if NON_US.search(low) else "Yes"
    unrestricted = auth["us_citizen"] or auth["permanent_resident"]
    if has(r"without (any )?restriction|unrestricted"):
        return yes_no(unrestricted)
    if has(r"for any (u\.?s\.? )?employer") and not unrestricted:
        said = facts.get("authorized_for_any_employer")  # your call, asked once; never over a "no sponsorship" condition
        return yes_no(said) if said is not None and not has(r"sponsor") else PARK
    if has(r"authori[sz]ed|sponsor|right to work|eligible to work|visa|immigration"):
        if NON_US.search(low):
            return PARK
        if has(r"in (that|this) country"):  # the country of the job: only answerable when the posting is in the US
            here = discover.US.search(job.get("location") or "")
            return yes_no(auth["authorized_to_work_in_us"]) if here else PARK
        if has(r"visa (status|type)|immigration status|type of visa") and not has(r"sponsor|authori[sz]"):
            return auth["visa_status"]
        if has(r"without\b.{0,40}sponsor"):
            return yes_no(not auth["requires_sponsorship_now_or_future"])
        if has(r"sponsor"):
            return yes_no(auth["requires_sponsorship_now_or_future"])
        if has(r"authori[sz]ed|right to work|eligible to work"):
            return yes_no(auth["authorized_to_work_in_us"])
        return PARK
    if has(r"citizen"):
        return yes_no(auth["us_citizen"]) if has(r"(u\.?s\.?|united states) citizen") else PARK
    for rx, key in ((r"\bgender\b|\bsex\b", "gender"), (r"hispanic|latino", "hispanic_or_latino"),
                    (r"\brace\b|ethnicit", "race"), (r"veteran|military|service ?member", "veteran"), (r"disabilit", "disability"),
                    (r"transgender|lgbt", "transgender_or_lgbt"), (r"sexual orientation", "sexual_orientation"), (r"pronoun", "pronouns")):
        if has(rx):
            value = demo.get(key)
            if isinstance(value, bool):  # false is an answer, not a blank
                return yes_no(value)
            return value or "decline"
    if has(r"at least 18|18 years|over 18|age of 18"):
        return "Yes"
    if has(r"preferred (first )?name"):
        return c["preferred_name"]
    if has(r"first name|given name"):
        return c["first_name"]
    if has(r"last name|family name|surname"):
        return c["last_name"]
    if short and has(r"^(full |legal )?name$|^your (full )?name|full legal name|legal full name|^signature|type your name"):
        return f"{c['first_name']} {c['last_name']}"
    if short and has(r"e-?mail"):
        return c["email"]
    if short and has(r"phone|mobile"):
        return c["phone"]
    if has(r"linkedin"):
        return links["linkedin"]
    if has(r"github"):
        return links["github"]
    if short and has(r"website|portfolio|personal (site|url)"):
        return links["website"]
    if has(r"current (company|employer|organi[sz]ation)") or low in ("company", "org"):
        return p["experience"][0]["company"]
    if short and has(r"^(current )?location|^city|where are you (located|based)|current city"):
        return f"{c['city']}, {c['state']}"
    if short and has(r"^country"):
        return c["country"]
    if has(r"^(current )?state( ?/ ?province)?$|^province"):
        return c["state"]
    if short and has(r"street|address( line 1)?$|^address"):
        street = c.get("street_address")
        if not street:
            return PARK
        if low == "address":  # one box for everything: "include your city, region and country"
            return ", ".join(x for x in (street, c["city"], f"{c['state']} {c.get('postal_code') or ''}".strip(), c["country"]) if x)
        return street
    if short and has(r"zip|postal"):
        return c.get("postal_code") or PARK
    if short and has(r"school|university|college"):
        return edu["school"]
    if short and has(r"^degree|level of education|highest (degree|education)"):
        return edu["degree"]
    if short and has(r"discipline|major|field of study"):
        return edu["major"]
    if short and has(r"\bgpa\b|grade point"):
        return edu["gpa"]
    part = re.fullmatch(r"(start|end) date (month|year)", low)  # education block
    if part:
        year, month = edu[part[1]].split("-")
        return year if part[2] == "year" else calendar.month_name[int(month)]
    if has(r"graduat"):
        year, month = edu["end"].split("-")
        name = calendar.month_name[int(month)]
        if has(r"\bmonth\b") and not has(r"year"):
            return name
        if has(r"\byear\b") and not has(r"month|date"):
            return year
        return f"{name} {year}"
    if has(r"how did you (hear|find|learn)|where did you (hear|find)|referral source"):
        return p["how_did_you_hear"]
    if has(r"relocat|willing to (work|commute)|(willing|able) to (be|work).{0,20}(on.?site|in.{0,10}office)|able to (work|commute).{0,30}(office|onsite|on-site)|in.?office|hybrid"):
        return yes_no(p["willing_to_relocate"])
    if has(r"start date|earliest.{0,20}start|when (can|could) you start|available to (start|begin)"):
        # An internship can begin before a full-time job does.
        intern = has(r"\bintern|co-?op") or (re.search(r"\bintern|co-?op", job["title"], re.I) and not has(r"full.?time|permanent"))
        return p["earliest_internship_start" if intern else "earliest_start_date"]
    if has(r"salary|compensation|pay expectation|desired pay"):
        return p["salary_expectation"]
    return None


async def resolve(field, job, p, store=None):
    """Value for a field dict {label, type, options, required}; PARK or SKIP when there is none."""
    value = await _direct(field, job, p, store)
    if value is PARK and _recallable(field):
        found = await recall.recall(field, job, p)
        if found is not None:
            return found
    return value


def _recallable(field):
    single_box = field["type"] == "checkbox" and len(field.get("options") or []) <= 1  # consents have their own rules
    return field["type"] != "file" and not single_box and not NO_AI.search(f"{field['label']} {field.get('hint') or ''}")


async def prefetch(asked, job, p, store=None):
    """Put all of a form's open option questions to the model together; resolve() then finds the answers ready."""
    waiting = [f for f in asked if f.get("options") and _recallable(f) and await _direct(f, job, p, store) is PARK]
    if waiting:
        await recall.recall_many(waiting, job, p)


async def _direct(field, job, p, store):
    """Saved answers, profile rules and, for soft questions, the model."""
    label, options, required = field["label"], field.get("options") or [], field.get("required")
    missing = PARK if required else SKIP
    hint = field.get("hint") or ""
    if re.fullmatch(r"(current )?location\W*", label, re.I) and re.search(r"\bcountry\b", hint, re.I):
        label = "Country"

    answered = p.get("answers", {})
    # "company|question" is an answer you gave for that employer only (an agreement, for instance).
    saved = answered.get(f"{norm_company(job['company'])}|{norm(label)}", answered.get(norm(label)))
    if saved is not None:
        if not options:
            return ", ".join(saved) if isinstance(saved, list) else saved
        if isinstance(saved, list):  # several boxes to tick
            ticks = [o for o in (pick(options, s) for s in saved) if o]
            if ticks:
                return ticks if field["type"] == "checkbox" else ticks[0]
        elif chosen := pick(options, saved):
            return chosen
        elif field["type"] in ("combobox", "listbox") and len(options) > 6:
            return saved  # searchable list worded differently: the filler types it and takes the closest hit
        if len(options) < 2:
            return missing
        # Otherwise it was worded for another employer's options: the profile rules get a turn.

    if NO_AI.search(f"{label} {hint}"):
        return missing
    if any(re.search(r"text messag|\bsms\b|whatsapp", o, re.I) for o in options):  # consent to be texted: decline
        return next((o for o in options if re.match(r"\s*no\b|i do not", o, re.I)), SKIP)
    if field["type"] == "checkbox" and len(options) <= 1 and re.fullmatch(r"\W*(still (a )?student|currently (a )?(student|enrolled|attending))\W*", label, re.I):
        year, month = p["education"][0]["end"].split("-")  # a box about your first school: ticked while its end date is still ahead
        today = datetime.date.today()
        return (options[0] if options else True) if (int(year), int(month)) >= (today.year, today.month) else SKIP
    # Arbitration and work-product agreements: only because you said yes to them. Non-competes still come to you.
    terms = f"{label} {hint}"
    if (p.get("facts") or {}).get("accepts_agreements") and re.search(r"arbitration|work product", terms, re.I) \
            and not re.search(r"non-?compete", terms, re.I):
        agree = next((o for o in options if re.search(r"\b(acknowledge|accept|agree)", o, re.I)
                      and not re.search(r"\b(not|decline|disagree|don'?t)\b", o, re.I)), None)
        if agree:
            return agree
        if field["type"] == "checkbox" and len(options) <= 1:
            return options[0] if options else True

    if (p.get("facts") or {}).get("always_top_rating") and field["type"] != "checkbox":
        if rating := top_rating(label, options):
            return rating

    if field["type"] == "checkbox" and len(options) <= 1:
        text = " ".join([label, hint, *options])
        if MARKETING.search(text):
            return SKIP
        if HARD.search(text) and not CONSENT.search(text) or re.search(r"arbitration|non-?compete|work product", text, re.I):
            return missing
        if CONSENT.search(text):
            return options[0] if options else True
        return missing

    if not options and re.search(r"sponsor", label, re.I) and re.search(
            r"\b(type|kind|specify|which|describe|details?|explain)\b", label, re.I):
        return p.get("sponsorship_details") or missing

    # "Which office could you work from?": the ones this posting lists, if you will relocate.
    if options and p["willing_to_relocate"] and re.search(r"which.{0,60}(office|location|workplace|city|cities|hub)",
                                                          label, re.I):
        listed = f" {norm(job.get('location'))} "
        offices = [o for o in options if norm(o) and f" {norm(o)} " in listed]
        if offices:
            return offices if field["type"] == "checkbox" else offices[0]

    us_status = p["work_authorization"]["us_citizen"] or p["work_authorization"]["permanent_resident"]
    if options and not us_status and re.search(r"export control|u\.?s\.?.? person|\bitar\b", label, re.I):
        neither = next((o for o in options if re.match(r"\s*(none of the above|other\b)", o, re.I)), None)
        if neither:
            return neither

    if options:
        answer = can_start_by(label, job, p)
        if answer and pick(options, answer):
            return pick(options, answer)

    value = _rules(label, job, p, store)
    truth = None
    if value is PARK or value is None and saved is not None:  # the model never overrides what you said
        return missing
    if value is not None:
        if not options:
            return "Decline to self-identify" if value == "decline" else value
        chosen = pick(options, value)
        if not chosen and value in ("Male", "Female") and re.search(r"\bgender\b|\bsex\b", label, re.I):
            chosen = pick(options, {"Male": "Man", "Female": "Woman"}[value])
        if re.search(r"\brace\b|ethnicit", label, re.I) and value != "decline":
            word = f" {norm(value)} "
            close = [o for o in options if word in f" {norm(o)} "]
            if len(close) > 1 and not any(norm(o).startswith(norm(value)) for o in close):
                chosen, value = pick(options, "decline"), "decline"
        if not chosen and re.search(r"\bgpa\b|grade point", label, re.I):
            chosen = pick_range(options, float(value))
        if not chosen and value in ("Yes", "No") and re.search(r"veteran|military|disabilit", label, re.I):
            wording = (r"\bi am not\b|\bnot a (protected )?veteran|do not have" if value == "No"
                       else r"\bi am a\b|\bi identify as\b|i have a disability")
            chosen = next((o for o in options if re.search(wording, o, re.I)), None)
        if not chosen and value == "No" and re.search(r"work|employ", label, re.I):
            never = r"never (been )?(worked|employed)|(have not|haven't) (previously )?(been employed|worked)"
            chosen = next((o for o in options if re.search(never, o, re.I)), None)
        if not chosen and value == p["how_did_you_hear"]:
            chosen = next((o for pattern in (r"linkedin", r"social media", r"job board", r"^other")
                           for o in options if re.search(pattern, o, re.I)), None)
        if not chosen and value == p["education"][0]["school"]:
            chosen = next((o for o in options if re.match(r"\s*other\b", o, re.I)), None)
        if chosen:
            return chosen
        # Long option lists are searchable (schools, cities): let the filler type and search.
        if field["type"] == "combobox" and len(options) > 6 and value not in ("Yes", "No", "decline"):
            return value
        if HARD.search(label) or value == "decline" or saved is not None:
            return missing
        truth = value
    elif HARD.search(label):
        return missing
    if not required and truth is None:
        return SKIP
    if options and truth is None and p.get("fields"):
        return missing  # picking an option is a statement about you: only from your fields (recall)

    facts = {k: p[k] for k in ("education", "experience", "projects", "links")}
    facts["location"] = f"{p['contact']['city']}, {p['contact']['state']}"
    facts["spoken_languages"] = (p.get("facts") or {}).get("languages", [])
    facts["available_from"] = {"full_time": p["earliest_start_date"], "internship": p["earliest_internship_start"]}
    resume = p["resumes"].get(job.get("resume") or "")
    if resume:
        facts["resume_text"] = resume_text(str(ROOT / resume["path"]))
    words = re.search(r"(\d{2,3})[ -]*words", f"{label} {hint}", re.I)
    prompt = (
        f"You fill job application fields as the applicant, in first person.\nAPPLICANT: {json.dumps(facts)}\n"
        f"JOB: {job['title']} at {job['company']}. {(job.get('description') or '')[:2500]}\n\n"
        f"FIELD: {label}\nHELP TEXT: {hint[:600]}\nTYPE: {field['type']}\n"
        + (f"OPTIONS (copy one exactly): {json.dumps(options)}\n" if options else "")
        + (f"The applicant's true value is {truth!r}. Choose only an option meaning the same thing; if none does, "
           "set known to false. " if truth is not None else "")
        + "Opinions, motivation, skill self-ratings and estimates from the resume are fine; write them briefly "
        f"(free text: at most {words[1] if words else 90} words; a short true answer beats a padded one, so never add design details, "
        "methods, results or figures that APPLICANT does not state). An open question about experience, projects, "
        "goals or interests is answerable: pick the most relevant real item from APPLICANT and write about it. Use only achievements, numbers, tools and skills that APPLICANT states; "
        "never embellish, and never say the applicant led something done in a team. If answering needs a personal fact that is not listed above, do not invent it. "
        'JSON: {"known": bool, "answer": string}')

    if not options and field["type"] == "textarea":
        prompt += ("\nBuild the answer from the resume bullets of one or two items: every technical statement must be one a bullet "
                   "already makes, in nearly its words. You may add why it mattered to you or what you took from it, in general "
                   "words only: no new libraries, mechanisms, problems you solved, or results. Shorter than the limit is good.")
        return await essay(prompt) or missing
    out = await llm_json(prompt)
    answer = str(out.get("answer") or "").strip()
    if out.get("known") is not True or not answer:
        return missing
    if options:
        return pick(options, answer) or missing
    return answer
