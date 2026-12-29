"""Multi-step forms and unfamiliar pages. Plain rules decide first; the local model decides when they cannot.
Bot checks are recognised and handed back to you, never passed."""
import asyncio, re

from .common import llm_json, log

BOTCHECK = re.compile(r"slide (right )?to (secure|verify|unlock)|unusual activity|automated \(bot\)|are you (a )?(robot|human)|"
                      r"verify (that )?you('re| are) (a )?human|press (and|&) hold|additional verification required|"
                      r"checking (if the site connection is secure|your browser)", re.I)
NEXT = re.compile(r"^(next|continue|save (and|&) continue|continue to [\w ]+|next step|proceed|review)$", re.I)
AVOID = re.compile(r"sign.?in|log.?in|sign.?up|create (an )?account|back|previous|cancel|delete|remove|discard|apply with|"
                   r"linkedin|indeed|google|facebook|github|share|save for later|withdraw|close|decline|reject|privacy|"
                   r"cookie|submit|upload|choose|browse|add|attach|download", re.I)

BUTTONS = r"""
() => {
  const txt = n => (n.innerText || n.value || n.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
  const out = [];
  document.querySelectorAll('button, [role="button"], input[type="submit"], input[type="button"], a.button, a[class*="btn"]').forEach(el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    if (!r.width || !r.height || s.visibility === 'hidden' || el.disabled || el.getAttribute('aria-disabled') === 'true') return;
    const label = txt(el);
    if (!label || label.length > 60) return;
    if (!el.dataset.jpb) { window.__jpb = (window.__jpb || 0) + 1; el.dataset.jpb = window.__jpb + '-' + Math.random().toString(36).slice(2, 6); }
    out.push({ id: el.dataset.jpb, label });
  });
  return out;
}
"""


async def body_text(page):
    try:
        return await page.inner_text("body", timeout=5000)
    except Exception:
        return ""


CHALLENGE_FRAME = re.compile(r"captcha-delivery\.com|datadome", re.I)  # SmartRecruiters' "unusual activity" wall


async def botcheck(page):
    if any(CHALLENGE_FRAME.search(f.url) for f in page.frames if f != page.main_frame):
        return True
    return bool(BOTCHECK.search((await body_text(page))[:3000]))


async def wait_for_human(page, still_blocked, label, minutes=10):
    """Bring the window forward and wait for you to clear a check. True once it is gone."""
    try:
        await page.bring_to_front()
    except Exception:
        pass
    log.info("YOU: %s - clear it in the browser window (waiting up to %d min)", label, minutes)
    for _ in range(minutes * 12):
        await asyncio.sleep(5)
        if not await still_blocked(page):
            return True
    return False


async def next_button(page, job):
    """The button that moves to the next step, or None. Never sign-in, back, cancel or the final submit."""
    items = [b for b in await page.evaluate(BUTTONS) if not AVOID.search(b["label"])]
    for b in items:
        if NEXT.search(b["label"]):
            return b
    if not items:
        return None
    listing = "\n".join(f"{i}: {b['label']}" for i, b in enumerate(items))
    out = await llm_json(
        f"You are moving through a job application form for {job['title']} at {job['company']}.\n"
        f"PAGE TEXT (start): {(await body_text(page))[:1200]}\n\nVISIBLE BUTTONS:\n{listing}\n\n"
        "Which one button moves to the next step of the application? If none does, say null. "
        'JSON: {"button": index or null}')
    i = out.get("button")
    return items[i] if isinstance(i, int) and 0 <= i < len(items) else None


async def pick_resume(files, job):
    """Which file box takes the resume. Labels first; unlabelled upload widgets fall to the local model."""
    skip = re.compile(r"cover|transcript|letter|portfolio|photo|writing sample|reference|other|additional", re.I)
    for field in files:
        if re.search(r"resume|\bcv\b", field["label"], re.I):
            return field
    for field in files:
        if re.search(r"resume|\bcv\b", field.get("hint", ""), re.I) and not skip.search(field["label"]):
            return field
    rest = [f for f in files if not skip.search(f["label"] + " " + f.get("hint", ""))]
    if len(rest) == 1:
        return rest[0]
    if len(rest) > 1:
        listing = "\n".join(f"{i}: label={f['label']!r} nearby text={f.get('hint', '')!r}" for i, f in enumerate(rest))
        out = await llm_json(f"A job application has several file upload boxes:\n{listing}\n"
                             'Which one takes the candidate\'s resume (CV)? JSON: {"upload": index or null}')
        i = out.get("upload")
        if isinstance(i, int) and 0 <= i < len(rest):
            return rest[i]
    return None
