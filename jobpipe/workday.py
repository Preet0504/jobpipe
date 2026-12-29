"""Workday: sign in with Google, then a multi-page wizard. Off by default until you have watched it work.

Only employers that offer a "Sign in with Google" button are applied to; no per-employer passwords are created.
Anything unexpected stops the job for manual finishing rather than pushing on.
"""
import asyncio, re

from . import answers, forms
from .apply import Result, SUCCESS, body_text, captcha_visible
from .common import ROOT

NO_GOOGLE = "employer has no Google sign-in"
GOOGLE_FAILED = "Google sign-in did not complete"


def aid(page, name):
    return page.locator(f'[data-automation-id="{name}"]')


async def click_if(page, locator, wait=6):
    try:
        await locator.first.click(timeout=wait * 1000)
        return True
    except Exception:
        return False


async def google_sign_in(page, email):
    """Uses the Google session saved by ./run.sh login. Returns 'done', 'absent' (no Google button) or 'failed'."""
    button = page.get_by_role("button", name=re.compile(r"(sign|continue).{0,10}google", re.I))
    if not await button.count():
        return "absent"
    try:
        async with page.expect_popup(timeout=8000) as popup:
            await button.first.click()
        window = await popup.value
        await window.get_by_text(email, exact=True).first.click(timeout=10000)
        await window.wait_for_event("close", timeout=15000)
        await asyncio.sleep(3)
        return "failed" if await button.count() else "done"
    except Exception:
        return "failed"


async def sign_in(page, job, p):
    outcome = await google_sign_in(page, p["contact"]["email"])
    if outcome == "done":
        return
    login_page = outcome == "failed" or await aid(page, "email").count() or await aid(page, "SignInWithEmailButton").count() \
        or await aid(page, "createAccountLink").count()
    if not login_page:
        return  # already signed in to this employer from an earlier application
    raise Result("manual", GOOGLE_FAILED if outcome == "failed" else NO_GOOGLE)


async def apply_workday(page, job, p, store, dry_run):
    tenant = job["board"].split(".")[0]
    if store.rows("SELECT 1 FROM jobs WHERE ats='workday' AND board LIKE ? AND reason=? LIMIT 1", f"{tenant}.%", NO_GOOGLE):
        raise Result("manual", NO_GOOGLE)
    await page.goto(job["url"], wait_until="domcontentloaded", timeout=45000)
    if not await click_if(page, aid(page, "adventureButton"), 15):
        raise Result("closed", "no apply button")
    await click_if(page, aid(page, "autofillWithResume"), 8) or await click_if(page, aid(page, "applyManually"), 3)
    await asyncio.sleep(3)
    await sign_in(page, job, p)
    resume = str(ROOT / p["resumes"][job["resume"]]["path"])
    last_step = None
    for _ in range(12):
        await asyncio.sleep(3)
        if await captcha_visible(page):
            raise Result("captcha", "challenge in Workday")
        text = await body_text(page)
        step = " ".join(await aid(page, "progressBarActiveStep").all_inner_texts())
        files = page.locator('input[type="file"]')
        if await files.count() and not await aid(page, "file-upload-successful").count():
            await files.first.set_input_files(resume)
            await asyncio.sleep(4)
        unresolved = {}
        for field in await forms.scan(page):
            if field["type"] == "file" or field["filled"]:
                continue
            if field["type"] == "listbox":
                field["options"] = await forms.combo_options(page, field)
            value = await answers.resolve(field, job, p, store)
            if value is answers.SKIP:
                continue
            if value is answers.PARK or not await forms.fill(page, field, value):
                if field["required"]:
                    unresolved[field["label"]] = field["options"][:40]
        if unresolved:
            for question, options in unresolved.items():
                store.add_question(job, question, options)
            raise Result("needs_info", "; ".join(unresolved)[:300])
        submit = page.get_by_role("button", name=re.compile(r"^submit$", re.I))
        if await submit.count() and re.search(r"review", step or text, re.I):
            if dry_run:
                raise Result("dry_run", "reached review, not submitted")
            store.update(job["id"], status="unconfirmed", reason="submit clicked")
            await submit.click()
            await asyncio.sleep(8)
            if SUCCESS.search(await body_text(page)) or await aid(page, "congratulationsPopup").count():
                return
            raise Result("unconfirmed", "no confirmation; check Gmail")
        following = page.locator('[data-automation-id="pageFooterNextButton"], [data-automation-id="bottom-navigation-next-button"]')
        if not await click_if(page, following):
            raise Result("manual", f"no way forward on step: {step or 'unknown'}")
        await asyncio.sleep(2)
        if await aid(page, "errorBanner").count() or (step and step == last_step):
            raise Result("manual", f"validation error on step: {step or 'unknown'}")
        last_step = step
    raise Result("manual", "too many steps")
