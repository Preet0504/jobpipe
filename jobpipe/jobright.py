"""Optional job source: your signed-in Jobright search results.

Jobright only supplies postings. Every application is still made on the company's own form (Greenhouse, Lever, Ashby).
It reads what the search page itself loads while scrolling, as you would. At the first security check or if you are
signed out it stops, and it never tries to get past either.
"""
import asyncio, datetime as dt, random, re, time
from urllib.parse import quote

from . import discover
from .common import log, window_seconds

SEARCH = "https://jobright.ai/jobs/search?value={}"
LIST_API = "/swan/recommend/search"  # the page's own request for the next 10 results


class Stopped(Exception):
    """Jobright asked for a security check or the session is signed out."""


def posted_ts(text):
    """'2026-12-06 11:31:10' -> unix time, or 0 if unreadable (0 is treated as 'unknown' downstream)."""
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0


def to_job(item, f, cutoff):
    """One Jobright result -> a job for the pipeline, or None if it is not one we can apply to."""
    j, c = item.get("jobResult") or {}, item.get("companyResult") or {}
    url = (j.get("originalUrl") or j.get("applyLink") or "").split("?")[0]
    title, company, location = (j.get("jobTitle") or "").strip(), (c.get("companyName") or "").strip(), j.get("jobLocation") or ""
    if not (url and title and company):
        return None
    ats, _, _ = discover.parse_url(url)
    if ats not in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters"):  # the platforms jobpipe can apply on
        return None
    posted = posted_ts(j.get("publishTime"))
    if posted and posted < cutoff:
        return None
    if not (discover.title_ok(title, f) and discover.location_ok(location, f)):
        return None
    return discover._job(company, title, location, url, "jobright", posted)


async def check(page):
    text = " ".join((await page.inner_text("body")).split())
    if "/security/challenge" in page.url or "security check" in text[:400].lower():
        raise Stopped("Jobright showed a security check")
    if re.search(r"\bSIGN IN\b", text[:300]):
        raise Stopped("Jobright is signed out")


async def discover_jobright(context, f):
    cfg = f.get("jobright") or {}
    cutoff = time.time() - window_seconds(f["posted_within"])
    found, batch = {}, []
    page = await context.new_page()

    async def on_response(r):
        if LIST_API in r.url:
            try:
                batch.extend(((await r.json()).get("result") or {}).get("jobList") or [])
            except Exception:
                pass

    page.on("response", lambda r: asyncio.ensure_future(on_response(r)))
    try:
        for query in cfg.get("queries", []):
            batch.clear()
            await page.goto(SEARCH.format(quote(query)), wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(6)
            await check(page)
            seen = 0
            for _ in range(cfg.get("pages", 5)):  # each scroll makes the page load 10 more
                await page.mouse.move(400, 500)
                await page.mouse.wheel(0, 3000)
                await asyncio.sleep(random.uniform(3, 5))
                if len(batch) == seen:
                    break
                seen = len(batch)
            kept = 0
            for item in list(batch):
                job = to_job(item, f, cutoff)
                if job and job["id"] not in found:
                    found[job["id"]] = job
                    kept += 1
            log.info("jobright %r: %d results, %d on Greenhouse/Lever/Ashby in range", query, len(batch), kept)
            await asyncio.sleep(random.uniform(2, 4))
    except Stopped as e:
        log.warning("jobright: %s; stopped, keeping what was found so far. Not trying to get past it.", e)
    except Exception as e:
        log.warning("jobright: %s: %s", type(e).__name__, e)
    finally:
        await page.close()
    return list(found.values())
