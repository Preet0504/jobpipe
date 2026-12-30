import asyncio

import pytest

from jobpipe import answers, discover, mail, match
from jobpipe.common import CONFIG, NoVerdict, load, save, window_seconds
from jobpipe.store import Store
from jobpipe.ui.config_api import demo_profile

F = load(CONFIG / "filters.json")
# A made-up person, so the tests need nothing of yours and editing your own profile never breaks them.
P = {**demo_profile(), "answers": {}, "relatives_at_companies": None, "facts": {}, "fields": {},
     "demographics": {k: None for k in ("gender", "race", "hispanic_or_latino", "veteran", "disability",
                                        "sexual_orientation", "pronouns")}}
P["contact"] = {**P["contact"], "street_address": "1 Main St", "city": "Chicago", "state": "IL"}
JOB = {"company": "Acme", "title": "Software Engineer", "resume": "SDE"}


def ask(label, options=None, required=True, kind="text", profile=None):
    field = {"label": label, "type": kind, "options": options or [], "required": required}
    return asyncio.run(answers.resolve(field, JOB, profile or P))


@pytest.mark.parametrize("label,expected", [
    ("Are you legally authorized to work in the United States?*", "Yes"),
    ("Will you now or in the future require visa sponsorship?", "Yes"),
    ("Are you authorized to work in the US without sponsorship?", "No"),
    ("Have you previously been employed by Acme?", "No"),
])
def test_work_authorization_and_history(label, expected):
    assert ask(label, ["Yes", "No"]) == expected


@pytest.mark.parametrize("label", [
    "Do you have an active security clearance?",
    "Do you have any relatives who work at Acme?",   # relatives is null in the profile
    "Are you authorized to work in Canada?",
    "I confirm I completed this application without using AI tools",
    "I agree to the mutual arbitration agreement",
])
def test_unknown_facts_are_never_guessed(label):
    options = ["Yes", "No"] if "?" in label else []
    assert ask(label, options, kind="checkbox" if not options else "select") is answers.PARK


def test_profile_fields_and_declines():
    assert ask("First Name*") == "Alex"
    assert ask("Gender", ["Male", "Female", "Decline To Self Identify"]) == "Decline To Self Identify"
    assert ask("Degree", ["Bachelor's Degree", "Master's Degree"]) == "Master's Degree"
    assert ask("Expected graduation date") == "May 2027"
    assert ask("Start date year") == "2025"
    assert ask("I certify the information is accurate", kind="checkbox") is True
    assert ask("Send me SMS updates", kind="checkbox") is answers.SKIP


def test_saved_answer_wins():
    profile = {**P, "answers": {"do you have an active security clearance": "No"}}
    assert ask("Do you have an active security clearance?", ["Yes", "No"], profile=profile) == "No"


@pytest.mark.parametrize("location,ok", [
    ("Chicago, IL", True), ("Remote", True), ("London; New York, NY", True), ("Bangalore, IN", False),
    ("Toronto, ON, Canada", False), ("Berlin, DE", False), ("San Jose, CA", True),
])
def test_locations(location, ok):
    assert discover.location_ok(location, F) is ok


def test_titles_and_urls():
    assert discover.title_ok("Software Engineer, New Grad 2027", F)
    assert not discover.title_ok("Senior Software Engineer", F)
    assert not discover.title_ok("Software Engineer II", F)
    assert not discover.title_ok("Software Engineer Intern - Summer 2026", F)
    assert discover.parse_url("https://job-boards.greenhouse.io/acme/jobs/123?gh_src=x") == ("greenhouse", "acme", "123")
    assert discover.parse_url("https://a.wd5.myworkdayjobs.com/en-US/Ext/job/Austin/SWE_R1/apply")[:2] == ("workday", "a.wd5/Ext")
    assert window_seconds("24h") == 86400 and window_seconds("2w") == 1209600


@pytest.mark.parametrize("text,rejected", [
    ("We are unable to sponsor visas for this role.", True),
    ("Must be authorized to work without sponsorship.", True),
    ("Applicants must be a U.S. citizen.", True),
    ("5+ years of professional experience.", True),
    ("We sponsor H-1B visas. 0-2 years of experience.", False),
    ("Required: a degree. Preferred qualifications: 5+ years of experience in Go.", False),
    ("As a company with 90+ years of experience, we grow. You need 0-2 years of experience.", False),
    ("Preferred: 3+ years of experience. Required: 4+ years of experience.", True),
    ("Our team requires 5+ years of experience.", True),
])
def test_hard_rules(text, rejected):
    assert bool(match.rule_reject({**JOB, "description": text}, F)) is rejected


def test_dedup(tmp_path):
    store = Store(tmp_path / "t.db")
    job = {"id": "a", "company": "Acme Inc", "title": "Software Engineer (New Grad)", "posted": 100.0}
    assert store.add_job(job) and not store.add_job(job)
    second = {"id": "b", "company_norm": "acme", "title_norm": "software engineer", "posted": 100.0}
    assert store.duplicate_reason(second, 5) is None
    store.update("a", status="applied")
    assert "tracker" in store.duplicate_reason(second, 5)
    store.add_history("m1", "Globex", "", "applied", 200.0, "Thanks")
    old = {"id": "c", "company_norm": "globex", "title_norm": "x", "posted": 150.0}
    assert store.duplicate_reason(old, 5)
    assert store.duplicate_reason({**old, "posted": 250.0}, 5) is None


def test_security_code():
    body = "Copy and paste this code into the security code field on your application: 90424057 After you enter"
    assert mail.extract_code(body) == "90424057"
    assert mail.same_company("Security code for your application to Forward", "Forward Networks")
    assert not mail.same_company("Security code for your application to Coinbase", "Forward")


def test_ranges_sms_referral():
    assert ask("What is your undergraduate GPA?", ["< 3.0", "3.0-3.4", "3.5-3.8", "> 3.8"]) == "3.5-3.8"
    assert ask("Would you like to receive SMS or WhatsApp updates?", ["Yes", "No"]) == "No"
    assert ask("If referred by an employee, who referred you?") == "N/A"


@pytest.mark.parametrize("reply,expected", [
    ({"known": True, "answer": "Spring 2027"}, "Spring 2027"),
    ({"known": True, "answer": "Winter 1999"}, "PARK"),   # not one of the options
    ({"known": False, "answer": ""}, "PARK"),
])
def test_model_path(monkeypatch, reply, expected):
    async def fake(prompt):
        assert "true value is 'May 2027'" in prompt
        return reply
    monkeypatch.setattr(answers, "llm_json", fake)
    got = ask("When do you graduate?", ["Spring 2027", "Fall 2027"])
    assert got is answers.PARK if expected == "PARK" else got == expected


def test_availability():
    assert ask("Will you be available to begin full-time employment in September 2027?", ["Yes", "No"]) == "Yes"
    assert ask("Can you start work in January 2027?", ["Yes", "No"]) == "No"
    assert ask("Phone", ["Yes - I consent to receiving text messages", "No - I do not consent to receiving text messages"]).startswith("No")



def test_wording_found_on_real_forms():
    yn = ["Yes", "No"]
    assert ask("Will you now or in the future require employment visa sponsorship (e.g., H-1B visa status)?", yn) == "Yes"
    assert ask("Have you been employed by Acme before?*", yn) == "No"
    assert ask("Phone", ["Yes - I consent to receiving WhatsApp messages", "No - I do not consent"]).startswith("No")
    field = {"label": "Location", "type": "combobox", "options": [], "required": True, "hint": "Country you're residing in"}
    assert asyncio.run(answers.resolve(field, JOB, P)) == "United States"


def test_onsite_and_quebec():
    assert ask("Are you willing to be onsite in the SF or NYC office 5 days a week?", ["Yes", "No"]) == "Yes"
    assert not discover.location_ok("Québec, QC", F)


def test_false_is_an_answer():
    mine = {**P, "relatives_at_companies": False,
            "demographics": {"race": "Asian", "hispanic_or_latino": False, "veteran": False, "disability": False,
                             "sexual_orientation": "Heterosexual"}}
    yn = ["Yes", "No", "Decline to self-identify"]
    assert ask("Do you have any relatives who work at Acme?", yn, profile=mine) == "No"
    assert ask("Are you Hispanic/Latino?", yn, profile=mine) == "No"
    assert ask("Veteran Status", ["I am a veteran", "I am not a protected veteran", "I don't wish to answer"],
               profile=mine) == "I am not a protected veteran"
    assert ask("Disability Status", ["Yes, I have a disability", "No, I do not have a disability", "I do not want to answer"],
               profile=mine) == "No, I do not have a disability"
    assert ask("Are you transgender?", yn, profile=mine) == "Decline to self-identify"
    assert ask("Race", ["East Asian", "South Asian", "I don't wish to answer"], profile=mine) == "I don't wish to answer"
    assert ask("Race", ["Asian (Not Hispanic or Latino)", "White"], profile=mine) == "Asian (Not Hispanic or Latino)"


def test_mistakes_found_in_first_rehearsal():
    yn = ["Yes", "No"]
    assert ask("Are you legally authorized to work in the U.S. for any employer without restriction?", yn) == "No"
    assert ask("Are you legally authorized to work in the U.S. for any employer?", yn) is answers.PARK
    certify = {"label": "I hereby certify that I have personally completed this application.", "type": "checkbox",
               "options": ["I confirm I have read the above."], "required": True}
    assert asyncio.run(answers.resolve(certify, JOB, P)) is answers.PARK
    assert ask("Please specify the type of sponsorship you will require").startswith("F-1")
    job = {**JOB, "location": "San Francisco; New York City"}
    offices = {"label": "Which office could you work from?", "type": "checkbox", "required": True,
               "options": ["San Francisco", "New York City", "Seattle"]}
    assert asyncio.run(answers.resolve(offices, job, P)) == ["San Francisco", "New York City"]
    assert not discover.location_ok("United Kingdom; Berlin; Bulgaria; Czechia; Dublin; Zurich", F)


def fake_model(reply):
    async def fake(prompt):
        return reply
    return fake


@pytest.mark.parametrize("reply", [{}, {"eligible": "yes", "score": 80}, {"eligible": True}])
def test_unreadable_score_is_not_a_rejection(monkeypatch, reply):
    monkeypatch.setattr(match, "llm_json", fake_model(reply))
    with pytest.raises(NoVerdict):
        asyncio.run(match.score(JOB, P, F))


def test_readable_rejection_still_rejects(monkeypatch):
    monkeypatch.setattr(match, "llm_json", fake_model({"eligible": False, "reason": "needs a PhD"}))
    assert asyncio.run(match.score(JOB, P, F))[0] is False


@pytest.mark.parametrize("reply,read", [({}, False), ({"is_application": True, "company": ""}, False),
                                        ({"is_application": False}, True)])
def test_unreadable_email_is_read_again(monkeypatch, tmp_path, reply, read):
    msg = {"id": "u:1", "from": "a@b.c", "subject": "Your application", "date": 1.0, "body": "hi", "html": ""}
    monkeypatch.setattr(mail, "llm_json", fake_model(reply))
    monkeypatch.setattr(mail, "fetch", lambda user, query, *a: [] if query.startswith(mail.ALERT_QUERY) else [msg])
    store = Store(tmp_path / "t.db")
    asyncio.run(mail.sync(store, "u"))
    assert bool(store.rows("SELECT * FROM seen_mail")) is read


def test_unreadable_email_is_given_up_after_three_syncs(monkeypatch, tmp_path):
    msg = {"id": "u:1", "from": "a@b.c", "subject": "Your application", "date": 1.0, "body": "hi", "html": ""}
    monkeypatch.setattr(mail, "llm_json", fake_model({}))
    monkeypatch.setattr(mail, "fetch", lambda user, query, *a: [] if query.startswith(mail.ALERT_QUERY) else [msg])
    store = Store(tmp_path / "t.db")
    for read in (False, False, True):
        asyncio.run(mail.sync(store, "u"))
        assert bool(store.rows("SELECT * FROM seen_mail")) is read


def test_internship_start_date_is_the_internship_one():
    intern = {**JOB, "title": "Applied Scientist (Internship)"}
    def start(label, job):
        return asyncio.run(answers.resolve({"label": label, "type": "text", "options": [], "required": True}, job, P))
    assert start("When can you start your internship?", intern) == "2027-05-15"
    assert start("What is your earliest possible full-time start date?", intern) == "2027-06-01"
    assert start("Earliest start date", intern) == "2027-05-15"
    assert start("Earliest start date", JOB) == "2027-06-01"


def test_jobright_results():
    from jobpipe import jobright
    def item(url, title="Software Engineer, New Grad", loc="San Francisco, CA", when="2026-12-06 11:31:10"):
        return {"jobResult": {"jobTitle": title, "jobLocation": loc, "publishTime": when, "originalUrl": url},
                "companyResult": {"companyName": "Nooks"}}
    ashby = "https://jobs.ashbyhq.com/nooks/311d6e70-5cfa-4e80-89f6-fe00ac1f9f53/application?jr_id=abc"
    job = jobright.to_job(item(ashby), F, cutoff=0)
    assert job["id"] == "ashby:nooks:311d6e70-5cfa-4e80-89f6-fe00ac1f9f53" and job["source"] == "jobright"
    assert job["apply_url"].endswith("/application") and "jr_id" not in job["url"]
    assert jobright.to_job(item("https://careers.example.com/jobs/1"), F, 0) is None           # not a platform we apply on
    assert jobright.to_job(item(ashby, title="Senior Software Engineer"), F, 0) is None        # same title rules as other sources
    assert jobright.to_job(item(ashby, loc="London, UK"), F, 0) is None
    assert jobright.to_job(item(ashby), F, cutoff=4_000_000_000) is None                       # older than the window
    assert jobright.posted_ts("not a date") == 0


def test_workday_uses_google_or_leaves_the_job(monkeypatch):
    from jobpipe import workday
    from jobpipe.apply import Result

    class Count:
        def __init__(self, n): self.n = n
        async def count(self): return self.n

    def run(outcome, login_controls):
        async def google(page, email): return outcome
        monkeypatch.setattr(workday, "google_sign_in", google)
        monkeypatch.setattr(workday, "aid", lambda page, name: Count(login_controls))
        try:
            asyncio.run(workday.sign_in(None, {"board": "acme.wd5/Ext"}, P))
        except Result as r:
            return r.reason
        return "signed in"

    assert run("done", 1) == "signed in"
    assert run("absent", 0) == "signed in"                    # no login controls: already signed in to this employer
    assert run("absent", 1) == workday.NO_GOOGLE              # login page without a Google button: not our kind of employer
    assert run("failed", 0) == workday.GOOGLE_FAILED


def test_saved_school_answer_searches_a_long_list():
    options = [f"School {i}" for i in range(40)]
    profile = {**P, "answers": {"which university did you attend": "University of Illinois Chicago"}}
    field = {"label": "Which university did you attend", "type": "combobox", "options": options, "required": True}
    assert asyncio.run(answers.resolve(field, JOB, profile)) == "University of Illinois Chicago"
    short = {**field, "type": "select", "options": ["Yes", "No"]}
    assert asyncio.run(answers.resolve(short, JOB, profile)) is answers.PARK


def test_workable_and_smartrecruiters_links():
    assert discover.parse_url("https://apply.workable.com/datavisor-jobs/j/26662D53C4/apply") == ("workable", "datavisor-jobs", "26662D53C4")
    assert discover.parse_url("https://apply.workable.com/DataVisor-Jobs/j/26662d53c4/") == ("workable", "datavisor-jobs", "26662D53C4")
    assert discover.parse_url("https://jobs.smartrecruiters.com/Resultant/744000164646320-junior-data-engineer") == \
        ("smartrecruiters", "Resultant", "744000164646320")
    assert discover.apply_url("workable", "acme", "ABCDEF1234", "") == "https://apply.workable.com/acme/j/ABCDEF1234/apply/"
    assert discover.apply_url("smartrecruiters", "Acme", "744000164646320", "").endswith("744000164646320?oga=true")


def test_single_address_box_gets_the_whole_address():
    full = ask("Address")
    assert full.startswith(P["contact"]["street_address"]) and "Chicago" in full and "IL" in full and "United States" in full
    assert ask("Address line 1") == P["contact"]["street_address"]



def test_wizard_rules_and_bot_check_detection():
    from jobpipe import wizard
    assert wizard.NEXT.search("Save & Continue") and not wizard.NEXT.search("Submit application")
    for label in ("Sign in", "Back", "Apply with LinkedIn", "Submit application", "Choose a file"):
        assert wizard.AVOID.search(label), label
    assert wizard.BOTCHECK.search("We detected unusual activity from your device")
    assert wizard.BOTCHECK.search("Slide right to secure your access")
    assert not wizard.BOTCHECK.search("Thank you for applying")
    assert wizard.CHALLENGE_FRAME.search("https://geo.captcha-delivery.com/captcha/?initialCid=x")


def test_unlabelled_upload_widgets_find_the_resume(monkeypatch):
    from jobpipe import wizard
    box = lambda label, hint: {"label": label, "hint": hint, "type": "file", "id": label + hint}
    pick = lambda files: asyncio.run(wizard.pick_resume(files, JOB))
    easy, resume = box("Choose a file", "Easy Apply"), box("Choose a file", "Resume Upload your resume")
    assert pick([easy, resume]) is resume                      # nearby text says resume
    assert pick([box("Cover letter", ""), box("", "Attach")])["hint"] == "Attach"  # the only non-cover box
    assert pick([box("Cover letter", "")]) is None

    async def model_says_second(*a, **k):
        return {"upload": 1}
    monkeypatch.setattr(wizard, "llm_json", model_says_second)
    a, b = box("File", "alpha"), box("File", "beta")
    assert pick([a, b]) is b                                   # undecidable by rules: the model chooses


def test_two_step_form_walks_to_submit_and_bot_check_state_is_saved(tmp_path, monkeypatch):
    from playwright.async_api import async_playwright
    from jobpipe import apply
    monkeypatch.setattr(apply, "DATA", tmp_path)
    html = """<form><div id=s1><label>First name*<input name=f required></label>
      <label>Resume*<input type=file></label><button type=button id=n onclick="
      document.getElementById('s1').hidden=true;document.getElementById('s2').hidden=false">Continue</button></div>
      <div id=s2 hidden><label>Email*<input name=e required type=email></label><button type=submit>Submit application</button></div></form>"""
    job = {**JOB, "id": "x:1", "url": "u", "apply_url": "u", "ats": "greenhouse"}
    store = Store(tmp_path / "t.db")

    async def go():
        async with async_playwright() as pw:
            try:
                browser = await pw.chromium.launch(channel="chrome", headless=True)
            except Exception:
                pytest.skip("Chrome is not available")
            page = await browser.new_page()
            await page.set_content(html)
            state = apply.new_state()
            button = await apply.walk_steps(page, job, {**P, "resumes": {"SDE": {"path": "pyproject.toml"}}}, store, state)
            assert await button.inner_text() == "Submit application" and state["resume"]
            assert state["record"].get("First name*") or any("name" in k.lower() for k in state["record"])
            await browser.close()
            return state
    state = asyncio.run(go())
    apply.save_pending(job, state, "bot check")
    assert apply.load_pending(job) == state["record"]
    apply.clear_pending(job)
    assert apply.load_pending(job) == {}


def test_saved_facts_answer_reworded_questions_and_company_scoped_answers():
    facts = {"no_convictions": True, "no_security_clearance": True, "not_referred": True, "languages": ["Hindi", "English"]}
    p = {**P, "facts": facts}
    assert ask("Do you have an active security clearance?", ["Yes", "No"], profile=p) == "No"
    assert ask("Have you been convicted of a felony in the last 7 years?", ["Yes", "No"], profile=p) == "No"
    assert ask("Were you referred by anyone?", profile=p) == "No"
    assert ask("Are you bilingual? If so, what languages.", profile=p) == "Yes: Hindi, English"
    assert ask("Are you able to obtain a security clearance?", ["Yes", "No"], profile=p) is answers.PARK
    agreed = {**P, "answers": {"acme|arbitration agreement": "I agree"}}
    assert ask("Arbitration Agreement", ["I agree"], profile=agreed, kind="checkbox") == "I agree"
    other = {"label": "Arbitration Agreement", "type": "checkbox", "options": ["I agree"], "required": True}
    assert asyncio.run(answers.resolve(other, {**JOB, "company": "Other"}, agreed)) is answers.PARK
    assert ask("I certify I personally completed this application", ["I confirm"], profile=p, kind="checkbox") is answers.PARK
    assert ask("Date", profile=p)[:2] == "20"


def test_places_outside_the_us():
    for place in ("Hanoi", "Wroclaw", "Remote, Ontario; Remote, British Columbia", "Vilnius", "Auckland, NZ"):
        assert not discover.location_ok(place, F), place
    for place in ("SF", "South SF", "US-WA-Bellevue", "Remote (US)", "Idaho Falls", "Remote"):
        assert discover.location_ok(place, F) and not discover.location_unclear(place), place
    assert discover.location_unclear("Carlsbad") and discover.location_unclear("東京都中央区")


def test_human_check_box_is_skipped_at_once(tmp_path):
    import time
    from playwright.async_api import async_playwright
    from jobpipe import apply
    store = Store(tmp_path / "t.db")

    async def go():
        async with async_playwright() as pw:
            try:
                browser = await pw.chromium.launch(channel="chrome", headless=True)
            except Exception:
                pytest.skip("Chrome is not available")
            page = await browser.new_page()
            await page.route("https://challenges.cloudflare.com/**", lambda r: r.fulfill(body="Verify you are human", content_type="text/html"))
            await page.set_content("""<button type=submit onclick="this.insertAdjacentHTML('afterend',
                '<iframe width=300 height=65 src=https://challenges.cloudflare.com/box></iframe>')">Submit application</button>""")
            start = time.time()
            with pytest.raises(apply.Result) as stopped:
                await apply.submit(page, {**JOB, "id": "x:2"}, P, store)
            assert stopped.value.status == "captcha" and time.time() - start < 12
            await browser.close()
    asyncio.run(go())


def test_saved_answer_from_another_form_falls_back_to_the_profile():
    p = {**P, "answers": {"are you legally authorized to work in the united states": "I require sponsorship to work in the United States",
                          "which areas": ["Backend", "Data"], "i agree": "No"},
         "facts": {"citizenship": "India"}, "work_authorization": {**P["work_authorization"], "us_citizen": False,
                   "permanent_resident": False, "authorized_to_work_in_us": True}}

    def ask(label, options, kind="radio"):
        return asyncio.run(answers.resolve({"label": label, "options": options, "type": kind, "required": True}, JOB, p))

    assert ask("Are you legally authorized to work in the United States?", ["Yes", "No"]) == "Yes"
    assert ask("Which areas", ["Frontend", "Backend", "Data"], "checkbox") == ["Backend", "Data"]
    assert ask("I agree", ["I agree"], "checkbox") is answers.PARK  # a saved "No" is never turned into a tick
    assert ask("Are you a citizen or permanent resident of Cuba, Iran, North Korea or Syria?", ["Yes", "No"]) == "No"
    assert ask("Are you a U.S. person under export control laws?", ["US Citizen", "Other"]) == "Other"
    job = {**JOB, "company": "Legend Biotech"}
    for label in ("Are you currently or previously an employee of Legend Biotech?",
                  "Have you ever worked for Legend Biotech as an employee or contractor?"):
        options = ["I currently work at Legend Biotech", "I have never worked at Legend Biotech"]
        field = {"label": label, "options": options, "type": "radio", "required": True}
        assert asyncio.run(answers.resolve(field, job, p)) == options[1]


def test_agreements_are_accepted_only_when_you_said_so():
    def ask(facts, label, options, kind="radio"):
        field = {"label": label, "options": options, "type": kind, "required": True}
        return asyncio.run(answers.resolve(field, JOB, {**P, "facts": facts}))

    yes = {"accepts_agreements": True}
    accept = ["I Acknowledge/Accept this Statement"]
    assert ask(yes, "Arbitration Acknowledgment:", accept) == accept[0]
    assert ask(yes, "Arbitration Agreement", [], "checkbox") is True
    assert ask({}, "Arbitration Agreement", ["Arbitration Agreement"], "checkbox") is answers.PARK
    assert ask(yes, "Arbitration and non-compete agreement", ["I agree"], "checkbox") is answers.PARK
    assert ask({"on_cpt": True}, "Are you currently on OPT or CPT?", ["Yes", "No"]) == "Yes"
    assert ask({"gre": "312"}, "GRE Score", ["313 out of 340", "312 out of 340"]) == "312 out of 340"


def test_ratings_us_locations_and_cpt_are_fixed_answers(monkeypatch):
    async def no_model(*a, **k):
        return {}                                    # the Santa Barbara question reaches the model; the test must not need one
    monkeypatch.setattr(answers, "llm_json", no_model)
    p = {**P, "facts": {"always_top_rating": True, "say_yes_to_cpt": True}, "willing_to_relocate": True}

    def ask(label, options, kind="radio"):
        return asyncio.run(answers.resolve({"label": label, "options": options, "type": kind, "required": True}, JOB, p))

    scale = ["1 - Not familiar", "3 - Moderately familiar", "5 - Expert level"]
    assert ask("How would you rate your familiarity with AI?", scale) == "5 - Expert level"
    assert ask("Rate your Python skills on a scale of 1-5", [], "text") == "5"
    assert ask("What is your level of experience with SQL?", ["Beginner", "Intermediate", "Expert"]) == "Expert"
    assert ask("Are you able to work in-person in San Jose this summer?", ["Yes", "No"]) == "Yes"
    assert ask("Can you be in person at our Bellevue, WA office three days a week?", ["Yes", "No"]) == "Yes"
    assert ask("Are you willing to relocate to Toronto, Canada?", ["Yes", "No"]) is answers.PARK
    assert ask("Are you currently located in Santa Barbara, CA?", ["Yes", "No"]) != "Yes"
    assert ask("Will you require CPT (Curricular Practical Training) authorization for this role?", ["Yes", "No"]) == "Yes"
    assert answers.top_rating("How many years of experience do you have?", ["1 year", "2 years", "3 years"]) is None


def test_a_forms_questions_are_asked_together_and_only_your_fields_count(tmp_path, monkeypatch):
    from jobpipe import recall
    assert recall.MAP.name == "question_map.json"
    p = {**P, "fields": {"ever_convicted": {"ask": "Has ever been convicted of a crime", "value": "No", "categories": ["legal"]}}}
    calls = []

    async def model(prompt, **kw):
        calls.append(prompt)
        if '"tags"' in prompt:
            return {"tags": ["legal"]}
        if '"answers"' in prompt:
            return {"answers": [{"n": 1, "fields": ["ever_convicted"], "answer": "No"},
                                {"n": 2, "fields": ["owns_car"], "answer": "No"}]}  # there is no such field

    monkeypatch.setattr(recall, "llm_json", model)
    monkeypatch.setattr(recall, "MAP", tmp_path / "map.json")
    monkeypatch.setattr(recall, "_unmapped", set())
    asked = [{"label": q, "options": ["Yes", "No"], "type": "radio", "required": True}
             for q in ("Any criminal convictions?", "Do you own a car?")]
    assert asyncio.run(recall.recall_many(asked, JOB, p)) == ["No", None]
    assert len(calls) == 2  # two questions, two calls
    assert asyncio.run(recall.recall_many(asked, JOB, p)) == ["No", None] and len(calls) == 2  # remembered


def test_progress_events_are_written_one_per_line(tmp_path, monkeypatch):
    import json
    from jobpipe import events
    monkeypatch.setattr(events, "FILE", tmp_path / "events.jsonl")
    events.emit("start", {"id": "a", "company": "Acme", "title": "SWE", "ats": "ashby", "apply_url": "u", "description": "secret"}, slot=2)
    events.emit("step", {"id": "a"}, phase="attaching resume")
    lines = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [e["kind"] for e in lines] == ["start", "step"] and lines[0]["slot"] == 2
    assert "description" not in lines[0]["job"]  # only what the page needs
    events.reset()
    assert [json.loads(line)["kind"] for line in (tmp_path / "events.jsonl").read_text().splitlines()] == ["reset"]
    monkeypatch.setattr(events, "FILE", tmp_path / "missing" / "events.jsonl")
    events.emit("step", {"id": "a"})  # an unwritable file must never stop an application


def test_hardware_limits_workers_to_what_the_computer_can_carry():
    from jobpipe import hardware
    base = {"chip": "x", "cores": 18, "ram_gb": 128, "battery_percent": None, "plugged_in": True, "apple_silicon": True}
    assert hardware.recommend(base)["ceiling"] == 8
    assert hardware.recommend({**base, "ram_gb": 32, "cores": 10})["ceiling"] == 3
    assert hardware.recommend({**base, "ram_gb": 16, "cores": 8})["model"] == "qwen3.5:9b"
    assert hardware.recommend({**base, "ram_gb": 8})["model"] is None  # too small for a local model
    assert hardware.recommend({**base, "plugged_in": False, "battery_percent": 15})["ceiling"] == 2
    assert hardware.recommend({**base, "ram_gb": None})["ceiling"] == 2


def test_ui_only_answers_this_computer(tmp_path):
    from fastapi.testclient import TestClient
    from jobpipe.ui.server import create_app
    client = TestClient(create_app(Store(tmp_path / "t.db", shared=True), True), base_url="http://127.0.0.1:8765")
    state = client.get("/api/state").json()
    assert state["mode"] == "demo" and {"hardware", "advice", "stats"} <= set(state)
    assert client.get("/api/state", headers={"host": "evil.example"}).status_code == 403  # DNS rebinding
    assert client.post("/api/answer", json={"key": "k", "answer": "x"}).status_code == 403  # no header: another site's form
    assert client.post("/api/answer", json={"key": "k", "answer": "x"}, headers={"x-jobpipe": "1"}).status_code == 200


def _parked(store, id, company, title, status, updated=1000):
    store.add_job({"id": id, "company": company, "title": title, "url": "https://x/" + id, "apply_url": "https://x/" + id,
                   "ats": "ashby", "source": "t", "resume": "SDE", "status": status})
    store.db.execute("UPDATE jobs SET updated=? WHERE id=?", (updated, id))


def test_an_employers_email_settles_a_job_you_submitted_yourself(tmp_path):
    store = Store(tmp_path / "t.db")
    _parked(store, "a", "Acme", "Software Engineer", "captcha")
    _parked(store, "b", "Acme", "Data Engineer", "needs_info")
    _parked(store, "c", "Globex", "Backend Engineer", "unconfirmed")
    store.add_history("m1", "Acme", "Software Engineer", "applied", 2000, "Thanks for applying")
    status = lambda i: store.rows("SELECT status, reason FROM jobs WHERE id=?", i)[0]
    assert status("a") == {"status": "applied", "reason": "confirmed by email"}
    assert status("b")["status"] == "needs_info"  # a different role at the same company is not settled
    store.add_history("m2", "Globex", "Backend Engineer, New Grad", "applied", 2000, "Application received")
    assert status("c")["status"] == "applied"  # the email shortens the title and only one job could be meant


def test_an_email_without_a_role_settles_only_a_lone_job_touched_before_it(tmp_path):
    store = Store(tmp_path / "t.db")
    _parked(store, "a", "Acme", "Software Engineer", "captcha", updated=1000)
    _parked(store, "b", "Acme", "Data Engineer", "needs_info", updated=1000)
    store.add_history("m1", "Acme", "", "applied", 2000, "Thanks")
    assert {r["status"] for r in store.rows("SELECT status FROM jobs")} == {"captcha", "needs_info"}  # two could be meant
    store.db.execute("DELETE FROM jobs WHERE id='b'")
    store.add_history("m2", "Acme", "", "applied", 500, "Thanks")  # older than the job: some earlier application
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "captcha"
    store.add_history("m3", "Acme", "", "applied", 2000, "Thanks")
    assert store.rows("SELECT status FROM jobs")[0]["status"] == "applied"


def test_when_you_are_at_the_keyboard_the_blanks_are_left_for_you_and_the_confirmation_is_awaited(tmp_path, monkeypatch):
    from jobpipe import apply
    store = Store(tmp_path / "t.db")
    _parked(store, "a", "Acme", "Software Engineer", "applying")
    job = store.rows("SELECT * FROM jobs")[0]
    texts = iter(["the form", "the form", "Thank you for applying!"])  # you press Submit on the third look

    class Page:
        url = "https://x/a"
        async def bring_to_front(self): pass
        async def close(self): pass

    class Context:
        async def new_page(self): return Page()

    async def nothing(*a, **k): pass
    async def questions_left(*a, **k): return {"Which team interests you?": ["Platform", "Data"]}
    async def read(page): return next(texts)
    async def no_sleep(_): pass
    monkeypatch.setattr(apply, "open_form", nothing)
    monkeypatch.setattr(apply, "fill_form", questions_left)
    monkeypatch.setattr(apply, "screenshot", nothing)
    monkeypatch.setattr(apply, "body_text", read)
    monkeypatch.setattr(apply.asyncio, "sleep", no_sleep)
    result = asyncio.run(apply.apply_one(Context(), job, P, store, False, human=True))
    assert result == ("applied", "")
    assert store.rows("SELECT * FROM job_questions")  # kept, in case you leave it unfinished

    # Not for the unattended run: there the job is parked with its question
    texts = iter([])
    store.db.execute("UPDATE jobs SET status='applying'")
    assert asyncio.run(apply.apply_one(Context(), job, P, store, False, human=False))[0] == "needs_info"


def test_the_page_can_hand_a_job_to_the_window(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from jobpipe.ui import server
    store = Store(tmp_path / "t.db", shared=True)
    _parked(store, "a", "Acme", "Software Engineer", "captcha")
    _parked(store, "b", "Globex", "Data Engineer", "applied")
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "report", type("R", (), {"export": staticmethod(lambda s: None),
                                                          "write_questions": staticmethod(lambda s: [])}))
    import threading
    started, closed = [], threading.Event()

    class Window:  # a stand-in for the browser window jobpipe would open
        def poll(self): return 0 if closed.is_set() else None
        def wait(self): closed.wait(1); return 0  # the test client closes its loop after each call, which waits for this
    monkeypatch.setattr(server.osutil, "spawn", lambda cmd, **k: started.append(cmd) or Window())
    client = TestClient(server.create_app(store, False), base_url="http://127.0.0.1:8765")
    h = {"x-jobpipe": "1"}
    inbox = client.get("/api/inbox").json()
    assert [(c["id"], c["kind"], c["can_open"]) for c in inbox["checks"]] == [("a", "check", True)]
    assert client.post("/api/finish", json={"id": "b"}, headers=h).status_code == 404  # already applied
    assert client.post("/api/finish", json={"id": "a"}, headers=h).status_code == 200
    assert started[0][-3:] == ["resume", "--job", "a"]
    assert client.post("/api/finish", json={"id": "a"}, headers=h).status_code == 409  # one window at a time
    assert client.get("/api/inbox").json()["handoff"]["id"] == "a"
    assert client.post("/api/show", json={"id": "a"}, headers=h).status_code == 200  # a window is open: leave the note
    assert (tmp_path / "focus").read_text() == "a"
    closed.set()  # the window is closed
    assert client.get("/api/inbox").json()["handoff"] is None


def test_show_window_needs_a_window_and_the_tab_owner_raises_its_tab(tmp_path, monkeypatch):
    import asyncio, os, time
    from fastapi.testclient import TestClient
    from jobpipe import apply
    from jobpipe.ui import server
    store = Store(tmp_path / "t.db", shared=True)
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "run_in_progress", lambda: False)
    client = TestClient(server.create_app(store, False), base_url="http://127.0.0.1:8765")
    assert client.post("/api/show", json={"id": "a"}, headers={"x-jobpipe": "1"}).status_code == 409  # nothing open
    assert not (tmp_path / "focus").exists()

    focus = tmp_path / "focus"
    monkeypatch.setattr(apply, "FOCUS", focus)
    raised = []

    class Page:
        async def bring_to_front(self): raised.append(1)

    async def go():
        task = asyncio.create_task(apply.watch_focus(Page(), {"id": "a"}))
        focus.write_text("b")                        # another job's tab: leave it alone
        await asyncio.sleep(1.3)
        assert raised == [] and focus.exists()
        focus.write_text("a")                        # this one: raise it, and take the note away
        await asyncio.sleep(1.3)
        assert raised == [1] and not focus.exists()
        focus.write_text("a"); os.utime(focus, (time.time() - 60,) * 2)  # a stale note must not pop a tab open
        await asyncio.sleep(1.3)
        assert raised == [1] and not focus.exists()
        task.cancel()
    asyncio.run(go())


@pytest.mark.parametrize("subject,body,said,kept", [
    ("Your application status update", "Your application status has been updated for Software Engineer. Our recruitment team "
     "may be in touch with you shortly regarding potential next steps.", "interview", "applied"),
    ("Your application status update", "Please complete the online assessment within 7 days.", "interview", "applied"),
    ("Invitation to Interview with T-Mobile", "", "interview", "interview"),
    ("Next steps", "We would like to schedule a call with you this week.", "interview", "interview"),
    ("Re: Final Interview Scheduling", "Thanks, Friday works for me.", "offer", "applied"),
    ("Your offer from Hatch", "We are pleased to extend you an offer letter for the internship.", "offer", "offer"),
    ("Next step", "Complete this HackerRank test.", "assessment", "assessment"),
    ("Update", "We have decided not to move forward.", "rejected_by_company", "rejected_by_company"),
    ("Thanks for applying", "If selected, we will schedule an interview with you.", "interview", "applied"),
    ("Thanks for applying", "An online assessment may be required later.", "assessment", "applied"),
    ("Re: Thanks", "Sounds good. On Mon, Feb 16, 2026 at 5:27 PM Norman wrote: > please schedule your interview for Friday", "interview", "applied"),
    ("Interview tips from our recruiters", "Read our guide to prepare.", "interview", "applied"),
    ("Your Cisco status", "We may invite you to an interview.", "interview", "applied"),
    ("Next step", "Please confirm your availability for a call with our engineering manager. We have booked an interview slot.", "interview", "interview"),
    ("Invitation: Pear Interview @ Fri May 8 1pm", "", "interview", "interview"),
    ("Your assessment", "Please complete the coding challenge within 5 days using the link below.", "assessment", "assessment"),
    ("Welcome", "Congratulations on submitting your application!", "offer", "applied"),
    ("The next step", "We are pleased to invite you to the next round. This round consists of an assignment challenge. Click the button below.", "assessment", "assessment"),
    ("Thank you for applying", "As part of our hiring process we require that you take our 45 minute pre-employment test.", "assessment", "assessment"),
    ("Thank you", "A recruiter will be in touch as soon as that assessment is completed.", "assessment", "applied"),
    ("Thank you", "We received your application. An assessment will follow. If selected, we will invite you to take it.", "assessment", "applied"),
])
def test_the_tracker_only_believes_interview_assessment_offer_when_the_email_says_so(monkeypatch, subject, body, said, kept):
    monkeypatch.setattr(mail, "llm_json", fake_model({"is_application": True, "company": "Cisco", "role": "", "status": said}))
    msg = {"id": "u:1", "from": "a@b.c", "subject": subject, "date": 1.0, "body": body, "html": ""}
    assert asyncio.run(mail.classify(msg))[2] == kept


def test_what_you_wrote_yourself_is_not_a_stage(monkeypatch, tmp_path):
    mine = {"id": "u:1", "from": "Me <me@x.com>", "subject": "Re: Interview scheduling", "date": 1.0, "body": "I look forward to the interview.", "html": ""}
    monkeypatch.setattr(mail, "llm_json", fake_model({"is_application": True, "company": "Hatch", "role": "", "status": "interview"}))
    monkeypatch.setattr(mail, "fetch", lambda user, query, *a: [] if query.startswith(mail.ALERT_QUERY) else [mine])
    store = Store(tmp_path / "t.db")
    asyncio.run(mail.sync(store, "me@x.com"))
    assert store.rows("SELECT * FROM history") == [] and store.rows("SELECT * FROM seen_mail")


def _history(store, msg_id, company, title, status, day, subject="s"):
    from jobpipe.common import norm_company, norm_title
    store.db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,?,?)",
                     (msg_id, company, norm_company(company), title, norm_title(title), status, day * 86400.0, subject))


def test_the_tracker_shows_one_row_per_application(tmp_path):
    from jobpipe import report
    store = Store(tmp_path / "t.db")
    _parked(store, "a", "Acme", "Software Engineer", "applied")
    _parked(store, "b", "Acme", "Data Engineer", "applied")
    _history(store, "m1", "Acme", "", "applied", 20000, "Thanks for applying")            # a receipt, no role: joins the nearest
    _history(store, "m2", "Acme", "Software Engineer", "applied", 20001)                   # the same application again
    _history(store, "m3", "Hatch", "Internship", "interview", 20002, "Interview")
    _history(store, "m4", "Hatch Technologies Group", "", "offer", 20005, "Offer letter") # spelled differently, no role
    _history(store, "m5", "Hatch", "Internship", "applied", 20009, "Thanks again")         # a later, vaguer email
    rows = report.tracker_rows(store)
    by = {(r["company"], r["role"]): r for r in rows}
    assert len(rows) == 3
    assert by[("Hatch", "Internship")]["status"] == "offer" and by[("Hatch", "Internship")]["emails"] == 3  # a vaguer email never undoes it
    assert by[("Acme", "Software Engineer")]["status"] == "applied"


def test_a_stage_with_two_possible_roles_is_not_guessed(tmp_path):
    from jobpipe import report
    store = Store(tmp_path / "t.db")
    _parked(store, "a", "Acme", "Software Engineer", "applied")
    _parked(store, "b", "Acme", "Data Engineer", "applied")
    _history(store, "m1", "Acme", "", "interview", 20000, "Interview with Acme")
    rows, unplaced = report.tracker_data(store)
    assert {(r["company"], r["role"]): r["status"] for r in rows} == {("Acme", "Software Engineer"): "applied", ("Acme", "Data Engineer"): "applied"}
    assert unplaced == 1  # no role, two applications it could be: not counted, and the page says so


def test_a_rejection_ends_it_and_a_later_stage_reopens_it(tmp_path):
    from jobpipe import report
    store = Store(tmp_path / "t.db")
    _history(store, "m1", "Acme", "SWE", "interview", 20000)
    _history(store, "m2", "Acme", "SWE", "rejected_by_company", 20002)
    _history(store, "m3", "Globex", "SWE", "rejected_by_company", 20000)
    _history(store, "m4", "Globex", "SWE", "interview", 20003)
    got = {r["company"]: r["status"] for r in report.tracker_rows(store)}
    assert got == {"Acme": "rejected_by_company", "Globex": "interview"}


def test_similar_company_names_that_are_different_companies_stay_apart(tmp_path):
    from jobpipe import report
    store = Store(tmp_path / "t.db")
    _history(store, "m1", "APEX Analytix", "Analyst", "applied", 20000)
    _history(store, "m2", "Apex Clean Energy", "Project Engineer", "interview", 20001)
    assert len(report.tracker_rows(store)) == 2


def test_doctor_names_what_is_missing_and_where_to_fix_it(tmp_path, monkeypatch):
    import httpx, json as _json
    from jobpipe import common, doctor
    for module in (doctor, common):
        monkeypatch.setattr(module, "CONFIG", tmp_path)
    monkeypatch.setattr(doctor, "ROOT", tmp_path)
    monkeypatch.setattr(doctor.osutil, "ollama_exe", lambda: None)
    monkeypatch.setattr(doctor.osutil, "browser_path", lambda kind: None)
    monkeypatch.setattr(doctor.osutil, "secret_exists", lambda service, account: False)
    monkeypatch.setattr(doctor, "list_models", lambda llm=None: (_ for _ in ()).throw(httpx.ConnectError("down")))
    bad = {c["name"]: c for c in doctor.checks() if not c["ok"]}
    assert list(bad) == ["Your profile", "Local model server", "Browser"] and bad["Your profile"]["go"] == "profile/about"
    (tmp_path / "profile.json").write_text(_json.dumps({"confirmed": False, "contact": {"email": "a@b.c"},
                                                        "resumes": {"SDE": {"path": "cv.pdf"}}, "model": "m:1"}))
    bad = {c["name"]: c for c in doctor.checks() if not c["ok"]}
    assert set(bad) == {"Profile reviewed", "Resumes", "Local model server", "Browser", "Gmail"}
    assert bad["Gmail"]["go"] == "profile/accounts" and bad["Resumes"]["go"] == "profile/resumes"
    (tmp_path / "cv.pdf").write_bytes(b"x")
    monkeypatch.setattr(doctor, "list_models", lambda llm=None: [{"name": "other", "gb": 4}])
    bad = {c["name"]: c for c in doctor.checks() if not c["ok"]}
    assert "Resumes" not in bad and "m:1" in bad["Models"]["detail"] and "Local model server" not in bad


def test_a_new_time_for_an_interview_is_not_a_new_entry(tmp_path):
    from jobpipe import report
    store = Store(tmp_path / "t.db")
    _history(store, "m1", "IDX Exchange", "Natural Language Processing Internship", "interview", 20000, "Group Interview Details")
    _history(store, "m2", "idxexchange.com", "NLP Internship", "interview", 20000, "Revised Interview Date - Group Interview Details")
    _history(store, "m3", "Hatch", "Software Developer Internship", "interview", 20001, "Interview")
    _history(store, "m4", "FindYourHatch", "Software Developer Internship", "interview", 20003, "Invitation: Final Interview")
    _history(store, "m5", "Pear Care", "Data Science Internship", "interview", 20002, "Invitation: interview")
    _history(store, "m6", "Pear Care", "Data Science Internship", "interview", 20004, "Updated invitation: interview")
    rows = {r["company"]: r for r in report.tracker_rows(store)}
    assert set(rows) == {"IDX Exchange", "Hatch", "Pear Care"}          # the revised date and the other spelling join the first
    assert rows["Pear Care"]["emails"] == 2 and rows["Hatch"]["emails"] == 2 and rows["IDX Exchange"]["emails"] == 1  # the NLP rename was only a reschedule: dropped


def test_an_email_without_a_role_is_not_counted_unless_one_application_can_own_it(tmp_path):
    from jobpipe import report
    store = Store(tmp_path / "t.db")
    _history(store, "m1", "Zoom", "", "interview", 20000, "Meeting assets for Alex - Interview are ready!")
    _history(store, "m2", "Pear Project", "", "interview", 20000, "Interview with Pear")
    _history(store, "m3", "Acme", "", "assessment", 20000, "Take the assessment")
    _parked(store, "a", "Acme", "Software Engineer", "applied")
    rows, unplaced = report.tracker_data(store)
    assert [(r["company"], r["status"]) for r in rows] == [("Acme", "assessment")] and unplaced == 2


def test_an_email_from_zoom_is_never_read_as_an_employers():
    from jobpipe import mail
    assert any(t in "zoom <no-reply@zoom.us>" for t in mail.TOOL_SENDERS)


def test_the_senders_to_ignore_come_from_the_page_and_fall_back_to_zoom(monkeypatch):
    from jobpipe import mail
    monkeypatch.setattr(mail, "filters", lambda: {})
    assert mail.skipped_senders() == ("zoom.us", "zoom.com")
    monkeypatch.setattr(mail, "filters", lambda: {"skip_mail_senders": ["Calendly.com"]})
    assert mail.skipped_senders() == ("calendly.com",)
    monkeypatch.setattr(mail, "filters", lambda: {"skip_mail_senders": []})
    assert mail.skipped_senders() == ()                       # emptied on the page means nothing is skipped


def test_head_of_titles_are_skipped_but_ahead_is_not():
    import json
    from jobpipe.common import ROOT, norm
    f = json.loads((ROOT / "config" / "filters.json").read_text())
    assert "head" in f["exclude_title_keywords"] and f["skip_mail_senders"]
    assert any(f" {norm(k)} " in " head of engineering " for k in f["exclude_title_keywords"])
    assert not any(f" {norm(k)} " in " ahead software engineer " for k in f["exclude_title_keywords"])


def test_a_role_less_email_changes_a_job_only_when_one_application_is_open(tmp_path):
    store = Store(tmp_path / "t.db")
    _parked(store, "a", "Acme", "Software Engineer", "applied")
    _parked(store, "b", "Acme", "Data Engineer", "applied")
    _parked(store, "c", "Globex", "Backend Engineer", "applied")
    store.add_history("m1", "Acme", "", "rejected_by_company", 3000, "Update on your application")
    store.add_history("m2", "Globex", "", "interview", 3000, "Interview")
    status = {r["id"]: r["status"] for r in store.rows("SELECT id, status FROM jobs")}
    assert status == {"a": "applied", "b": "applied", "c": "interview"}


# ---------- the Profile page, other computers, any local model ----------

@pytest.fixture
def config(tmp_path, monkeypatch):
    """An empty config folder and project root, so saving never touches the real profile."""
    from jobpipe import common
    from jobpipe.ui import config_api
    for module in (common, config_api):
        monkeypatch.setattr(module, "CONFIG", tmp_path)
    monkeypatch.setattr(config_api, "ROOT", tmp_path)
    monkeypatch.setattr(common, "DATA", tmp_path / "data")
    return tmp_path


def test_a_new_user_gets_a_blank_profile_and_a_list_of_what_is_missing(config):
    from jobpipe.ui import config_api
    got = config_api.read_profile()
    assert not got["exists"] and got["profile"]["confirmed"] is False and got["profile"]["fields"]
    assert {m["tab"] for m in config_api.completeness(got["profile"])["missing"]} == {"about", "resumes", "eligibility"}


def test_saving_the_profile_is_checked_and_keeps_the_old_file(config):
    from jobpipe.ui import config_api
    config_api.save_profile({"contact": {"first_name": "Ada", "last_name": "L", "email": "ada@example.com", "phone": "1", "city": "X", "state": "Y"}})
    with pytest.raises(config_api.Invalid):
        config_api.save_profile({"contact": {"email": "nonsense"}})
    with pytest.raises(config_api.Invalid):
        config_api.save_profile({"resumes": {"X": {"path": "../outside.pdf"}}})   # only files inside the folder
    with pytest.raises(config_api.Invalid):
        config_api.save_profile({"confirmed": True})                               # not complete yet
    config_api.save_profile({"links": {"github": "https://github.com/a"}})
    assert (config / "profile.json.bak").exists() and load(config / "profile.json")["contact"]["first_name"] == "Ada"
    (config / "cv.pdf").write_bytes(b"%PDF-1")
    done = config_api.save_profile({"resumes": {"SDE": {"path": "cv.pdf"}}, "education": [{"school": "S"}],
                                    "work_authorization": {"authorized_to_work_in_us": True, "requires_sponsorship_now_or_future": False}})
    assert [m["label"] for m in done["missing"]] == ["Your confirmation that the answers are right"]
    assert config_api.save_profile({"confirmed": True})["done"] == done["of"]


def test_search_and_model_settings_are_validated(config):
    from jobpipe import common
    from jobpipe.ui import config_api
    save(config / "filters.json", {"posted_within": "14d", "min_match_score": 55, "job_types": ["new_grad"]})
    with pytest.raises(config_api.Invalid):
        config_api.save_settings({"filters": {"min_match_score": 500}})
    with pytest.raises(config_api.Invalid):
        config_api.save_settings({"filters": {"posted_within": "soon"}})
    with pytest.raises(config_api.Invalid):
        config_api.save_settings({"llm": {"provider": "openai", "base_url": "https://api.example.com"}})  # models stay on this computer
    config_api.save_settings({"filters": {"min_match_score": 60, "role_keywords": [" python ", ""]}})
    assert common.filters()["min_match_score"] == 60 and common.filters()["role_keywords"] == ["python"]
    config_api.save_settings({"llm": {"provider": "openai", "base_url": "http://localhost:1234/", "model": "qwen2.5-7b-instruct"}, "browser": "msedge"})
    s = common.settings()
    assert s["llm"]["base_url"] == "http://localhost:1234" and s["llm"]["model"] == "qwen2.5-7b-instruct" and s["browser"] == "msedge"
    assert common.llm_base(s["llm"]) == "http://localhost:1234"


def test_a_resume_upload_must_be_a_pdf(config):
    from jobpipe.ui import config_api
    with pytest.raises(config_api.Invalid):
        config_api.upload_resume("cv.pdf", b"MZ not a pdf")
    path = config_api.upload_resume("My CV (final).pdf", b"%PDF-1.4 ...")
    assert path.startswith("resumes/") and (config / path).read_bytes().startswith(b"%PDF")
    assert config_api.upload_resume("My CV (final).pdf", b"%PDF-1.4 again") != path   # never overwrites


def test_gmail_needs_an_address_and_a_real_looking_app_password(config):
    from jobpipe.ui import config_api
    with pytest.raises(config_api.Invalid):
        config_api.gmail_connect("abcd efgh ijkl mnop")      # no email in the profile yet
    config_api.save_profile({"contact": {"email": "ada@example.com"}})
    with pytest.raises(config_api.Invalid):
        config_api.gmail_connect("my normal password!")


def test_any_local_server_can_be_used_and_only_a_local_one():
    from jobpipe import common
    assert common.local_url("http://127.0.0.1:11434") and common.local_url("http://localhost:1234/v1") and common.local_url("http://[::1]:8080")
    assert not common.local_url("https://api.openai.com") and not common.local_url("http://192.168.1.5:1234") and not common.local_url("")
    llm = {**common.LLM_DEFAULT, "provider": "openai", "base_url": "http://127.0.0.1:1234/v1"}
    url, body, read = common._request(llm, "qwen", "sys", "hi")
    assert url == "http://127.0.0.1:1234/v1/chat/completions" and body["model"] == "qwen" and body["messages"][1]["content"] == "hi"
    assert read({"choices": [{"message": {"content": "{}"}}]}) == "{}"
    url, body, read = common._request({**common.LLM_DEFAULT}, "gpt-oss:20b", "sys", "hi")
    assert url.endswith("/api/chat") and body["format"] == "json" and read({"message": {"content": "x"}}) == "x"
    assert "format" not in common._request({**common.LLM_DEFAULT}, "qwen3.5:9b", "s", "p")[1]


def test_a_model_that_thinks_aloud_still_gives_its_json():
    from jobpipe import common
    assert common.json_in('<think>maybe {"a": 0}?</think> Sure: {"ok": true}') == {"ok": True}
    with pytest.raises(ValueError):
        common.json_in("no object here")


def test_one_run_at_a_time_on_every_system(tmp_path):
    from jobpipe import osutil
    first = osutil.try_lock(tmp_path / "run.lock")
    assert first and osutil.lock_held(tmp_path / "run.lock") and osutil.try_lock(tmp_path / "run.lock") is None
    osutil.unlock(first)
    assert not osutil.lock_held(tmp_path / "run.lock")


def test_the_browser_is_chrome_then_edge_then_playwrights_own(monkeypatch):
    from jobpipe import osutil
    have = {"chrome": False, "msedge": True}
    monkeypatch.setattr(osutil, "browser_path", lambda kind: have[kind] and "/x")
    assert osutil.browser_channel("auto") == "msedge" and osutil.browser_channel("chrome") == "chrome" and osutil.browser_channel("chromium") is None
    have["msedge"] = False
    assert osutil.browser_channel("auto") is None


def test_the_page_saves_only_with_its_header_and_the_demo_saves_nothing(config, monkeypatch):
    from fastapi.testclient import TestClient
    from jobpipe.ui import server
    store = Store(config / "t.db", shared=True)
    client = TestClient(server.create_app(store, False), base_url="http://127.0.0.1:8765")
    assert client.post("/api/profile", json={"links": {}}).status_code == 403
    assert client.get("/api/profile").json()["exists"] is False
    ok = client.post("/api/profile", json={"links": {"github": "https://github.com/a"}}, headers={"x-jobpipe": "1"})
    assert ok.status_code == 200 and ok.json()["of"] == 9
    assert client.post("/api/profile", json={"contact": {"email": "bad"}}, headers={"x-jobpipe": "1"}).status_code == 400
    assert client.post("/api/models", json={"base_url": "https://example.com"}, headers={"x-jobpipe": "1"}).status_code == 400
    demo = TestClient(server.create_app(store, True), base_url="http://127.0.0.1:8765")
    assert demo.post("/api/profile", json={"links": {}}, headers={"x-jobpipe": "1"}).status_code == 409
    assert demo.post("/api/task/start", json={"name": "run"}, headers={"x-jobpipe": "1"}).status_code == 409
    assert demo.get("/api/profile").json()["profile"]["contact"]["email"].endswith("@example.com")


def test_the_start_button_builds_only_known_commands():
    from fastapi import HTTPException
    from jobpipe.ui import server
    argv = server.task_argv("run", {"dry_run": True, "limit": 5, "only": "ashby", "no_gmail": True})
    assert argv[3:] == ["run", "--dry-run", "--limit", "5", "--only", "ashby", "--no-gmail"]
    assert "--no-gmail" not in server.task_argv("run", {"no_gmail": True})        # only a rehearsal may skip Gmail
    for name, opts in (("rm", {}), ("run", {"only": "evil"}), ("run", {"limit": -1}), ("run", {"workers": "8; ls"})):
        with pytest.raises(HTTPException):
            server.task_argv(name, opts)


def test_education_block_answers_start_end_and_still_student():
    def ask(label, options=None, kind="text"):
        return asyncio.run(answers.resolve({"label": label, "type": kind, "options": options or [], "required": True}, JOB, P))
    assert (ask("Start Date Month", ["January", "August"], "select"), ask("Start Date Year", ["2027", "2025"], "select")) == ("August", "2025")
    assert (ask("End Date Month", ["January", "May"], "select"), ask("End Date Year", ["2027", "2025"], "select")) == ("May", "2027")
    assert ask("Still Student?", ["Still Student?"], "checkbox") == "Still Student?"                    # expected to graduate in 2027
    past = {**P, "education": [{**P["education"][0], "end": "2020-05"}]}
    assert asyncio.run(answers.resolve({"label": "Still Student?", "type": "checkbox", "options": ["Still Student?"], "required": True}, JOB, past)) is answers.SKIP


ASHBY_EDUCATION = """
<div class="ashby-application-form-field-entry"><label for="edu">Education History</label><div>
 <div><label for="edu-school">School</label><div><input role="combobox" placeholder="Search schools..."></div></div>
 <div><label for="edu-degree">Degree</label><input id="edu-degree" type="text"></div>
 <div><label for="edu-startDate">Start Date</label><div id="edu-startDate">
   <div><select><option value="" disabled hidden>Month...</option><option value="1">January</option></select></div>
   <div><select><option value="" disabled hidden>Year...</option><option value="2025">2025</option></select></div></div></div>
 <div><label for="edu-endDate">End Date</label><div id="edu-endDate">
   <div><select><option value="" disabled hidden>Month...</option><option value="1">January</option></select></div>
   <div><select><option value="" disabled hidden>Year...</option><option value="2025">2025</option></select></div></div></div>
 <div><input type="checkbox" id="edu-isCurrent"><label for="edu-isCurrent">Still Student?</label></div>
</div></div>"""


def test_boxes_inside_one_block_are_named_by_their_own_labels():
    from playwright.sync_api import sync_playwright
    from jobpipe import forms
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception:
            pytest.skip("no browser installed")
        page = browser.new_page()
        page.set_content(ASHBY_EDUCATION)
        found = page.evaluate(forms.SCAN)
        browser.close()
    assert [f["label"] for f in found] == ["School", "Degree", "Start Date Month", "Start Date Year", "End Date Month", "End Date Year", "Still Student?"]


@pytest.mark.parametrize("country,location,ok", [
    ("IN", "Bangalore, India", True), ("IN", "Pune", True), ("IN", "Remote", True), ("IN", "Bangalore, IN", True),
    ("IN", "Mumbai; London", True), ("IN", "Chicago, IL", False), ("IN", "Remote - US", False), ("IN", "Toronto, ON, Canada", False),
    ("IN", "London; New York, NY", False), ("GB", "London", True), ("GB", "Bangalore, India", False),
    ("CA", "Toronto, ON", True), ("CA", "San Jose, CA", False), ("", "Bangalore, India", True), ("US", "Bangalore, India", False),
])
def test_country_setting_keeps_only_that_country(country, location, ok):
    assert discover.location_ok(location, {**F, "country": country}) is ok


def test_country_setting_applies_to_titles_and_unclear_places():
    f = {**F, "country": "IN", "role_keywords": ["sales"], "exclude_title_keywords": []}
    assert discover.title_ok("Sales Development Representative (Mumbai)", f)
    assert not discover.title_ok("Sales Development Representative (New York)", f)
    assert not discover.location_unclear("Pune", "IN") and discover.location_unclear("Carlsbad", "IN")


def test_country_setting_is_validated_on_the_page():
    from jobpipe.ui import config_api
    assert config_api.FILTERS["country"]("in") == "IN" and config_api.FILTERS["country"]("") == ""
    with pytest.raises(config_api.Invalid):
        config_api.FILTERS["country"]("ZZ")


def test_scoring_prompt_follows_the_settings_not_one_kind_of_job():
    from jobpipe import match
    job = {"title": "Sales Development Representative", "company": "Acme", "location": "Pune, India", "description": "Outbound sales."}
    mine = {**F, "country": "IN", "want": "SDR or account executive roles at SaaS companies", "max_years_experience": 3,
            "sponsorship": {"exclude_no_sponsorship": False, "exclude_citizenship_or_clearance": False}}
    text = match.score_prompt(job, P, mine).split("\n\nJOB:")[1]            # the instructions, not the candidate's own data
    assert "outside India" in text and "SaaS companies" in text
    assert "United States" not in text and "sponsor" not in text and "clearance" not in text
    us = match.score_prompt(job, P, {**F, "want": ""}).split("\n\nJOB:")[1]
    assert "outside the United States" in us and "explicit refusal to sponsor" in us
    senior = match.score_prompt(job, P, {**mine, "max_years_experience": 8})
    assert "graduates" not in senior and "entry-level hire" not in senior


def test_no_title_words_means_the_model_judges_every_title():
    f = {**F, "role_keywords": [], "exclude_title_keywords": ["senior"]}
    assert discover.title_ok("Account Executive", f) and not discover.title_ok("Senior Account Executive", f)


def test_describing_jobs_fills_clean_lists_without_saving(monkeypatch):
    from jobpipe.ui import config_api
    async def model(prompt, **k):
        assert "account executive" in prompt and "India" in prompt
        return {"role_keywords": ["Sales  Development", "sdr", "sdr", 7, "", "account executive"], "exclude_title_keywords": ["senior", "vp", "executive"], "queries": ["sdr entry level " * 8]}
    monkeypatch.setattr(config_api.common, "llm_json", model)
    monkeypatch.setattr(config_api.common, "filters", lambda: {"country": "IN"})
    out = asyncio.run(config_api.suggest_filters("account executive roles at SaaS companies"))
    assert out["role_keywords"] == ["sales development", "sdr", "7", "account executive"]
    assert out["exclude_title_keywords"] == ["senior", "vp"]            # "executive" is part of a job they asked for
    assert len(out["queries"][0]) == 90
    with pytest.raises(config_api.Invalid):
        asyncio.run(config_api.suggest_filters(" "))
