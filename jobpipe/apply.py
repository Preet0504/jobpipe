"""Stage 3: fill and submit one application. CAPTCHAs are never bypassed."""
import asyncio, json, re, time

from . import answers, events, forms, mail, wizard
from .common import DATA, ROOT, SHOTS, filters, log, norm

SUCCESS = re.compile(r"thank you for (applying|your application|submitting)|application (has been |was )?(successfully )?"
                     r"(submitted|received)|we('ve| have) received your application|successfully submitted", re.I)
CLOSED = re.compile(r"job (you are looking for )?(is )?(no longer|not) (open|available|found|accepting)|posting.{0,20}(closed|removed)|"
                    r"page you('re| are) looking for (doesn't|does not) exist|position has been filled", re.I)
SPAM = re.compile(r"flagged as (possible )?spam|suspicious activity", re.I)


APPLY_OPENER = re.compile(r"^apply( (now|for this (job|position|role)))?$", re.I)


class Result(Exception):
    def __init__(self, status, reason=""):
        self.status, self.reason = status, reason


async def body_text(page):
    try:
        return await page.inner_text("body", timeout=5000)
    except Exception:
        return ""


async def captcha_visible(page):
    frames = page.locator('iframe[src*="hcaptcha.com"][src*="challenge"], iframe[src*="recaptcha/api2/bframe"], '
                          'iframe[src*="recaptcha/enterprise/bframe"], iframe[src*="challenges.cloudflare.com"]')
    for i in range(await frames.count()):
        box = await frames.nth(i).bounding_box()
        if box and box["width"] > 100 and box["height"] > 100 and box["y"] > -100 and await frames.nth(i).is_visible():
            return True
    return False


def human_check_present(page):
    """A small "Verify you are human" box (Cloudflare Turnstile). Often passes by itself, so it only counts
    once a submit has gone unanswered."""
    return any("challenges.cloudflare.com" in f.url for f in page.frames)


async def human_check_showing(page):
    """The "Verify you are human" box, on screen. It sits in a closed shadow root, so ask the frames."""
    for frame in page.frames:
        if "challenges.cloudflare.com" in frame.url:
            try:
                box = await (await frame.frame_element()).bounding_box()
            except Exception:
                continue
            if box and box["width"] >= 100 and box["height"] >= 30:
                return True
    return False


async def dismiss_cookie_banner(page):
    """A cookie banner can dim the page and swallow clicks, including Submit: decline the optional cookies."""
    for name in (r"^(decline|reject|refuse|deny) all( cookies)?$", r"^(only )?(necessary|essential)( cookies)?( only)?$",
                 r"^(decline|reject)( cookies)?$"):
        button = page.get_by_role("button", name=re.compile(name, re.I))
        if await button.count():
            try:
                await button.first.click(timeout=2000)
                await asyncio.sleep(1)
                return
            except Exception:
                pass


async def screenshot(page, job):
    path = SHOTS / (re.sub(r"[^\w-]+", "_", job["id"])[:120] + ".png")
    try:
        await page.screenshot(path=str(path), full_page=True)
    except Exception:
        pass


FOCUS = DATA / "focus"


async def watch_focus(page, job):
    """The page's "Show window" button leaves this job's id in data/focus. Whoever owns the tab raises it."""
    while True:
        await asyncio.sleep(1)
        try:
            if FOCUS.read_text().strip() != job["id"]:
                continue
            fresh = time.time() - FOCUS.stat().st_mtime < 10  # an old note must not pop a tab open later
            FOCUS.unlink(missing_ok=True)
            if fresh:
                await page.bring_to_front()
        except Exception:
            pass


async def your_turn(job, message, page=None):
    """Tell the page the pipeline is waiting for you, and bring that tab to the front of jobpipe's window."""
    events.emit("attention", job, why="your_turn", message=message)
    if page is not None:
        try:
            await page.bring_to_front()
        except Exception:
            pass


def new_state(preset=None, human=False):
    """What one application remembers between steps: fields done, resume uploaded, answers given (saved if a check stops us)."""
    return {"handled": set(), "step": 0, "resume": False, "record": {}, "preset": preset or {}, "human": human, "essays": []}


async def fill_form(page, job, p, store, state):
    """Fill every answerable field on the current step. Returns the required questions left open."""
    resume = str(ROOT / p["resumes"][job["resume"]]["path"])
    unresolved, handled, step = {}, state["handled"], state["step"]
    key = lambda f: f"{step}:{f['id']}"
    # Upload first: several sites autofill from the resume and would otherwise overwrite answers.
    if not state["resume"]:
        for attempt in range(2):
            files = [f for f in await forms.scan(page) if f["type"] == "file"]
            field = await wizard.pick_resume(files, job) if files else None
            if field:
                events.emit("step", job, phase="attaching resume")
                await forms.fill(page, field, resume)
                handled.add(key(field))
                state["resume"] = True
                await asyncio.sleep(3)
                break
            await asyncio.sleep(3)  # late-rendering forms

    for _ in range(3):  # answers can reveal follow-up questions
        new = [f for f in await forms.scan(page) if key(f) not in handled]
        if not new:
            break
        for field in new:  # dropdown choices first, so every open question can be asked in one go
            if field["type"] in ("combobox", "listbox") and not field["options"]:
                try:
                    field["options"] = await forms.combo_options(page, field)
                except Exception:
                    pass
        await answers.prefetch([f for f in new if f["label"] not in state["preset"]], job, p, store)
        for n, field in enumerate(new, 1):
            events.emit("step", job, phase="answering questions", n=n, of=len(new), page=step + 1)
            handled.add(key(field))
            label = field["label"]
            if field["type"] == "file":
                if p.get("transcript") and re.search(r"transcript", label, re.I):
                    await forms.fill(page, field, str(ROOT / p["transcript"]))
                elif field["required"] and not field["filled"]:
                    unresolved[label or field["hint"][:60] or "file upload"] = []
                continue
            value = state["preset"][label] if label in state["preset"] else await answers.resolve(field, job, p, store)
            if value is answers.SKIP:
                continue
            if value is answers.PARK:
                if not field["filled"]:
                    unresolved[label] = field["options"][:40]
                continue
            try:
                ok = await forms.fill(page, field, value)
            except Exception as e:
                log.debug("fill %r failed: %s", label, e)
                ok = False
            if ok and label.strip(" *✱").lower() != "date":  # a signing date is filled fresh every time
                state["record"][label] = value
            if ok and field["type"] == "textarea" and len(str(value).split()) >= 40 and norm(label) not in p.get("answers", {}):
                state["essays"].append(label)  # written by the model: yours to read before it is sent
            if not ok and field["required"]:
                unresolved[label] = field["options"][:40]
            elif ok and field["type"] == "textarea" and label not in state["preset"]:  # audit trail of everything written in your name
                with open(DATA / "essays.jsonl", "a") as log_file:
                    log_file.write(json.dumps({"company": job["company"], "role": job["title"], "url": job["url"],
                                               "question": label, "answer": value}) + "\n")
    # Whatever happened above, a required field that is still empty means the form is not ready.
    for field in await forms.scan(page):
        if field["required"] and not field["filled"] and field["type"] != "file":
            unresolved.setdefault(field["label"], field["options"][:40])
    return unresolved


async def submit_button(page):
    for name in (r"^submit application$", r"^submit$", r"^submit your application$", r"^apply$"):
        button = page.get_by_role("button", name=re.compile(name, re.I))
        if await button.count():
            return button.last
    button = page.locator('#btn-submit, button[type="submit"]')
    return button.last if await button.count() else None


async def enter_security_code(page, job, p, since):
    boxes = page.locator('input[id^="security-input"], input[name*="security_code"], input[id*="security_code"]')
    if not await boxes.count():
        return False
    code = await mail.wait_for_code(p["contact"]["email"], job["company"], since)
    if not code:
        raise Result("failed", "security code did not arrive in Gmail")
    await boxes.first.click()
    if await boxes.count() > 1:
        await page.keyboard.type(code, delay=40)
    else:
        await boxes.first.fill(code)
    return True


async def submit(page, job, p, store, human=False):
    button = await submit_button(page)
    if not button:
        raise Result("failed", "no submit button")
    started, code_used, solved_at, asked, box_since = time.time(), False, None, False, None
    preexisting = SUCCESS.search(await body_text(page))
    store.update(job["id"], status="unconfirmed", reason="submit clicked")  # crash-safe: never retried
    events.emit("step", job, phase="submitting")
    await button.click()
    events.emit("step", job, phase="confirming")
    deadline = time.time() + 60
    while time.time() < deadline:
        await asyncio.sleep(1)
        text = await body_text(page)
        if (not preexisting and SUCCESS.search(text)) or re.search(r"/(confirmation|thanks)\b", page.url):
            return
        if SPAM.search(text):
            raise Result("blocked", "site flagged the submission as spam")
        if await captcha_visible(page):
            if not human:
                raise Result("captcha", "challenge shown at submit")
            await your_turn(job, "Clear the captcha in the browser window", page)
            if not await wizard.wait_for_human(page, captcha_visible, f"captcha for {job['company']}"):
                raise Result("captcha", "challenge not cleared in time")
            deadline, solved_at = time.time() + 60, time.time()
            continue
        if not human:  # do not sit on a "verify you are human" box: a few seconds to pass by itself, then move on
            box_since = (box_since or time.time()) if await human_check_showing(page) else None
            if box_since and time.time() - box_since >= 4:
                raise Result("captcha", "'verify you are human' box at submit")
        if human and not asked and time.time() - started > 15 and human_check_present(page):
            log.info("YOU: %s - tick the 'verify you are human' box in the browser window", job["company"])
            await your_turn(job, "Tick the 'verify you are human' box in the browser window", page)
            deadline, asked = time.time() + 600, True  # say it once, then wait for the confirmation
            continue
        if solved_at and time.time() - solved_at > 15:  # the solve did not submit by itself: click once more
            solved_at = None
            again = await submit_button(page)
            if again:
                await again.click()
        if not code_used and await enter_security_code(page, job, p, started):
            code_used, deadline = True, time.time() + 60
            await (await submit_button(page)).click()
            continue
        errors = page.locator('[aria-invalid="true"], .error-message:visible, .helper-text--error:visible, '
                              '.ashby-application-form-failure-container:visible')
        if time.time() - started > 8 and await errors.count():
            detail = " ".join((await errors.first.inner_text())[:150].split())
            raise Result("failed", f"form rejected: {detail}")
    if human_check_present(page) and await submit_button(page) is not None:
        raise Result("captcha", "'verify you are human' box not passed at submit")
    raise Result("unconfirmed", "no confirmation page; check Gmail")


async def form_present(page):
    try:
        return await page.evaluate("""() => document.querySelectorAll('input[type=file]').length > 0 ||
            [...document.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea')]
              .filter(e => e.offsetWidth > 0).length >= 3""")
    except Exception:
        return False


async def blocked(page):
    return await wizard.botcheck(page) and not await form_present(page)


async def open_form(page, job, state):
    response = await page.goto(job["apply_url"], wait_until="domcontentloaded", timeout=45000)
    for _ in range(20):
        if await form_present(page) or await wizard.botcheck(page):
            break
        await asyncio.sleep(1)
    if await blocked(page):
        if not state["human"]:
            raise Result("captcha", "bot check before the form")
        await your_turn(job, "Clear the bot check in the browser window", page)
        if not await wizard.wait_for_human(page, blocked, f"bot check for {job['company']}"):
            raise Result("captcha", "bot check not cleared in time")
        await asyncio.sleep(3)
    if not await form_present(page):  # some sites show the posting first, with the form behind an Apply button
        opener = page.get_by_role("button", name=APPLY_OPENER).or_(page.get_by_role("link", name=APPLY_OPENER))
        if await opener.count():
            await dismiss_cookie_banner(page)
            try:
                await opener.first.click(timeout=5000)
            except Exception:
                pass
            for _ in range(15):
                await asyncio.sleep(1)
                if await form_present(page):
                    break
    if not await form_present(page):
        if (response and response.status == 404) or CLOSED.search(await body_text(page)):
            raise Result("closed", "posting is gone")
        raise Result("failed", "application form did not load")
    await asyncio.sleep(1)
    await dismiss_cookie_banner(page)


async def page_signature(page):
    return page.url, tuple(f["label"] for f in await forms.scan(page))


async def walk_steps(page, job, p, store, state):
    """Fill the form step by step until the final Submit button is showing. Returns that button."""
    for step in range(8):
        state["step"] = step
        unresolved = await fill_form(page, job, p, store, state)
        # "I personally completed this / used no AI" is only true if you sign it: never ticked by the pipeline.
        yours = [q for q, options in unresolved.items() if answers.NO_AI.search(" ".join([q, *options]))]
        unresolved = {q: options for q, options in unresolved.items() if q not in yours}
        if yours and not unresolved:
            if not state["human"]:
                events.emit("attention", job, why="signature", questions=[{"label": yours[0][:200], "options": []}])
                raise Result("captcha", f"needs your own signature: {yours[0][:150]}")
            state["sign"] = True
        if unresolved:
            for question, options in unresolved.items():
                store.add_question(job, question, options)
            if state["human"]:  # you are at the keyboard: the blanks are yours to fill, then you press Submit
                state["sign"], state["left"] = True, "; ".join(unresolved)[:300]
                return
            events.emit("attention", job, why="question",
                        questions=[{"label": q, "options": o} for q, o in list(unresolved.items())[:6]])
            raise Result("needs_info", "; ".join(unresolved)[:300])
        if await captcha_visible(page):
            raise Result("captcha", "challenge shown before submit")
        button = await submit_button(page)
        if button:
            if not state["resume"]:
                raise Result("failed", "no resume upload field found")
            return button
        nxt = await wizard.next_button(page, job)
        if not nxt:
            raise Result("failed", "no Submit or Next button found")
        before = await page_signature(page)
        log.info("step %d: %s | %s -> %s", step + 1, job["company"], job["title"][:40], nxt["label"])
        await page.locator(f'[data-jpb="{nxt["id"]}"]').click(timeout=5000)
        await asyncio.sleep(3)
        if await blocked(page):
            raise Result("captcha", "bot check between steps")
        if await page_signature(page) == before:
            errors = page.locator('[aria-invalid="true"], [role="alert"]:visible, .error:visible, [class*="error"]:visible')
            detail = " ".join((await errors.first.inner_text())[:150].split()) if await errors.count() else "same step again"
            raise Result("failed", f"form did not advance: {detail}")
    raise Result("failed", "more than 8 steps")


def save_pending(job, state, reason):
    """A check stopped us: keep what was answered so ./run.sh resume can pick up from here."""
    folder = DATA / "pending"
    folder.mkdir(exist_ok=True)
    (folder / (re.sub(r"[^\w-]+", "_", job["id"])[:120] + ".json")).write_text(json.dumps(
        {"id": job["id"], "apply_url": job["apply_url"], "reason": reason, "saved": time.time(),
         "step": state["step"], "answers": state["record"]}, indent=1))


def load_pending(job):
    path = DATA / "pending" / (re.sub(r"[^\w-]+", "_", job["id"])[:120] + ".json")
    try:
        return json.loads(path.read_text()).get("answers", {})
    except (OSError, ValueError):
        return {}


def clear_pending(job):
    (DATA / "pending" / (re.sub(r"[^\w-]+", "_", job["id"])[:120] + ".json")).unlink(missing_ok=True)


async def hand_over(page, job, store, state):
    """You read the form, fill what is left, tick the statement only you can make, and press Submit."""
    store.update(job["id"], status="unconfirmed", reason="submit clicked")  # you may submit at any moment
    log.info("YOU: %s - read the form over, fill what is left, tick anything only you can, and press Submit (waiting up to 10 min)", job["company"])
    await your_turn(job, "Finish the form in the browser window and press Submit", page)
    for _ in range(300):
        await asyncio.sleep(2)
        if SUCCESS.search(await body_text(page)) or re.search(r"/(confirmation|thanks)\b", page.url):
            return
    if await submit_button(page):  # still on the form: nothing was sent
        if state.get("left"):
            raise Result("needs_info", state["left"])
        raise Result("captcha", "still waiting for your signature")
    raise Result("unconfirmed", "no confirmation page; check Gmail")


async def apply_one(context, job, p, store, dry_run, human=False):
    """Returns (status, reason). human=True is ./run.sh resume: wait for you at bot checks and captchas."""
    state = new_state(load_pending(job) if human else None, human)
    page = await context.new_page()
    watcher = asyncio.create_task(watch_focus(page, job))
    try:
        if job["ats"] == "workday":
            from .workday import apply_workday
            await apply_workday(page, job, p, store, dry_run)
        else:
            events.emit("step", job, phase="opening form")
            await open_form(page, job, state)
            await walk_steps(page, job, p, store, state)
            if dry_run:
                raise Result("dry_run", "filled, not submitted")
            if state["essays"] and filters().get("review_essays", True):
                if not human:
                    raise Result("captcha", f"essay for you to read first: {state['essays'][0][:150]}")
                state["sign"] = True
            if state.get("sign"):
                await hand_over(page, job, store, state)
            else:
                await submit(page, job, p, store, human)
        await screenshot(page, job)
        clear_pending(job)
        return "applied", ""
    except Result as r:
        await screenshot(page, job)
        if r.status == "captcha":
            save_pending(job, state, r.reason)
        return r.status, r.reason
    except Exception as e:
        await screenshot(page, job)
        clicked = store.rows("SELECT 1 FROM jobs WHERE id=? AND reason='submit clicked'", job["id"])
        return ("unconfirmed" if clicked else "failed"), f"{type(e).__name__}: {e}"[:300]
    finally:
        watcher.cancel()
        await page.close()
