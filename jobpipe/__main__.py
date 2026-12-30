"""CLI: ./run.sh (run.bat on Windows) [run|ui|doctor|setup|login|status|questions|sync|watch|stop] [--dry-run] [--limit N] [--only ats] [--no-gmail]"""
import argparse, asyncio, os, signal, subprocess, sys, time

import httpx
from playwright.async_api import async_playwright

from . import discover, events, hardware, jobright, mail, match, osutil, report
from .apply import apply_one
from .common import (CONFIG, DATA, ROOT, ensure_llm, filters, keychain_get, keychain_prompt, load, log, model_size_gb, profile,
                     settings, setup_logging)
from .store import Store

PIDFILE = DATA / "watcher.pid"
# Per-platform ceiling on simultaneous submissions, to stay polite to each service.
PLATFORM_LIMIT = {"greenhouse": 4, "lever": 2, "ashby": 3, "workday": 2, "workable": 2, "smartrecruiters": 2}


def preflight(args):
    p = profile()
    problems = []
    if not p.get("confirmed") and not args.dry_run:
        problems.append('Review your profile and confirm it (Profile page, or "confirmed": true in config/profile.json), or use --dry-run.')
    problems += [f"Missing resume: {r['path']}" for r in p["resumes"].values() if not (ROOT / r["path"]).exists()]
    if not args.no_gmail and not keychain_get(mail.SERVICE, p["contact"]["email"]):
        problems.append("Gmail is not connected yet: connect it on the Profile page (Accounts), or run: ./run.sh setup")
    if args.no_gmail and not args.dry_run:
        problems.append("--no-gmail is only allowed with --dry-run: without history you could apply twice.")
    if problems:
        sys.exit("\n".join(problems))
    ensure_llm()
    return p


def setup():
    user = profile()["contact"]["email"]
    print(f"Connecting Gmail for {user}.\n"
          "1. Turn on 2-Step Verification for the account.\n"
          "2. Create an app password at https://myaccount.google.com/apppasswords\n"
          "3. Paste it at the prompt below. It is stored in your system's password store (Keychain, Credential Manager).\n"
          "   (The Profile page, under Accounts, does the same thing in a form.)\n")
    keychain_prompt(mail.SERVICE, user)
    mail.fetch(user, "newer_than:1d", limit=1)
    print("Gmail connected.")


def browser_args(playwright):
    channel = osutil.browser_channel(settings()["browser"])  # Chrome, else Edge, else Playwright's own Chromium
    return playwright.chromium.launch_persistent_context(
        str(DATA / "browser"), **({"channel": channel} if channel else {}), headless=False, viewport={"width": 1200, "height": 900},
        args=["--disable-background-timer-throttling", "--disable-renderer-backgrounding",
              "--disable-backgrounding-occluded-windows"])


async def login():
    async with async_playwright() as pw:
        context = await browser_args(pw)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto("https://accounts.google.com")
        print("Sign in to Google in that window, then close it.")
        await context.wait_for_event("close", timeout=0)


def watcher_running():
    try:
        pid = int(PIDFILE.read_text())
        command = osutil.command_of(pid)
        return pid if osutil.pid_alive(pid) and (not command or "jobpipe watch" in command) else None
    except (OSError, ValueError):
        return None


def start_watcher():
    if not watcher_running():
        with open(DATA / "watcher.log", "a") as out:
            proc = osutil.spawn([sys.executable, "-m", "jobpipe", "watch"], log=out, cwd=ROOT)
        PIDFILE.write_text(str(proc.pid))
        log.info("background Gmail watcher started (pid %d); ./run.sh stop ends it", proc.pid)


async def watch(store):
    """Background loop: new mail -> tracker."""
    user = profile()["contact"]["email"]
    while True:
        try:
            await mail.sync(store, user, lookback="14d")
            report.export(store)
        except Exception as e:
            log.warning("watcher: %s", e)
        await asyncio.sleep(60)


async def from_jobright(f):
    """Jobs from your signed-in Jobright search, if enabled. The browser is closed again before applying starts."""
    if not (f.get("jobright") or {}).get("enabled"):
        return []
    async with async_playwright() as pw:
        context = await browser_args(pw)
        try:
            return await jobright.discover_jobright(context, f)
        finally:
            await context.close()


async def match_jobs(store, jobs, p, f, queue, only, limit):
    """Stage 2, streaming matched jobs to the appliers as they clear."""
    enabled = {k for k, v in f["platforms"].items() if v and (not only or k == only)}
    gate, cache, queued = asyncio.Semaphore(8), {}, 0

    def reject(job, status, reason):
        store.update(job["id"], status=status, reason=reason)

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        async def one(job):
            nonlocal queued
            async with gate:
                if limit and queued >= limit:
                    return
                why = store.duplicate_reason(job, f["max_per_company"])
                if why:
                    return reject(job, "duplicate", why)
                where = discover.COUNTRY_NAMES.get((f.get("country") or "").upper())
                if not discover.location_ok(job.get("location"), f):  # also covers jobs stored by earlier runs
                    return reject(job, "rejected_filter", f"outside {where or 'your country'}")
                if where and discover.location_unclear(job.get("location"), f["country"]) and not await match.in_country(job["location"], where):
                    return reject(job, "rejected_filter", f"outside {where}")
                if job["status"] == "new":
                    details = await discover.fetch_details(client, job, cache)
                    if details is None:
                        return reject(job, "closed", "posting is gone")
                    job.update(details)
                    store.update(job["id"], **details)
                    why = match.rule_reject(job, f)
                    if why:
                        return reject(job, "rejected_filter", why)
                    ok, points, resume, why = await match.score(job, p, f)
                    if not ok or points < f["min_match_score"]:
                        store.update(job["id"], score=points)
                        return reject(job, "rejected_filter", why)
                    job.update(score=points, resume=resume, status="matched")
                    store.update(job["id"], score=points, resume=resume, status="matched", reason=why)
                if not f["platforms"].get(job["ats"]):
                    return reject(job, "manual", "matched; platform not automated")
                if job["ats"] not in enabled:  # excluded by --only this time
                    return
                if not limit or queued < limit:
                    queued += 1
                    await queue.put(job)

        async def safe(job):
            try:
                await one(job)
            except Exception as e:
                log.warning("matching %s / %s: %s", job["company"], job["title"], e)

        await asyncio.gather(*(safe(j) for j in jobs))


async def applier(context, store, p, f, queue, gates, args, counts, slot=0):
    while True:
        job = await queue.get()
        try:
            async with gates[job["ats"]]:
                # Re-check right before applying; the claim below has no await in between.
                why = store.duplicate_reason(job, f["max_per_company"])
                if why:
                    store.update(job["id"], status="duplicate", reason=why)
                    continue
                store.update(job["id"], status="applying")
                events.emit("start", job, slot=slot)
                status, reason = await asyncio.wait_for(apply_one(context, job, p, store, args.dry_run), 900)
                extra = {"applied_at": time.time()} if status in ("applied", "unconfirmed") else {}
                # A dry run leaves the job ready for a real run.
                store.update(job["id"], status="matched" if status == "dry_run" else status, reason=reason, **extra)
                counts[status] = counts.get(status, 0) + 1
                events.emit("done", job, slot=slot, status=status, reason=reason[:200])
                log.info("%-11s %s | %s %s", status, job["company"], job["title"], reason[:100])
        except Exception as e:
            clicked = store.rows("SELECT 1 FROM jobs WHERE id=? AND reason='submit clicked'", job["id"])
            status, reason = "unconfirmed" if clicked else "failed", str(e)[:200] or type(e).__name__
            store.update(job["id"], status=status, reason=reason)
            counts[status] = counts.get(status, 0) + 1
            events.emit("done", job, slot=slot, status=status, reason=reason[:200])
            log.info("%-11s %s | %s %s", status, job["company"], job["title"], reason[:100])
        finally:
            queue.task_done()
            if sum(counts.values()) % 10 == 0:
                report.export(store)


async def run(store, args):
    p, f = preflight(args), filters()
    if args.workers:
        f["workers"] = args.workers
    cap = hardware.cap(model_size_gb())
    if f["workers"] > cap:  # more than this computer can carry slows every application down
        log.info("workers: %d requested, %d is the most this computer should run", f["workers"], cap)
        f["workers"] = cap
    events.reset()
    # A previous run that died mid-application: clicked ones stay blocked, the rest retry.
    store.db.execute("UPDATE jobs SET status='matched' WHERE status='applying'")
    for platform, enabled in f["platforms"].items():  # jobs set aside while a platform was switched off
        if enabled:
            store.db.execute("UPDATE jobs SET status='matched' WHERE status='manual' AND ats=? "
                             "AND reason='matched; platform not automated'", (platform,))
    if args.retry_failed:
        store.db.execute("UPDATE jobs SET status='matched' WHERE status='failed' AND resume IS NOT NULL")
    retried = report.merge_answers(store)
    if retried:
        log.info("%d parked jobs unblocked by your answers", retried)
    p = profile()
    if not args.no_gmail:
        await mail.sync(store, p["contact"]["email"])
        if f.get("background_watcher"):  # off by default: mail is still read at the start of every run
            start_watcher()

    if args.skip_discovery:
        fresh = 0
    else:
        fresh = sum(store.add_job(j) for j in await discover.discover(f) + await from_jobright(f))
    log.info("%d new since last run", fresh)
    # Matched jobs first; they are ready to apply.
    jobs = store.rows("SELECT * FROM jobs WHERE status IN ('matched','new') ORDER BY status, posted DESC")
    # Platforms we cannot apply on are left exactly as they are: no fetching, no scoring, no compute.
    jobs = [j for j in jobs if f["platforms"].get(j["ats"]) and (not args.only or j["ats"] == args.only)]

    queue, counts = asyncio.Queue(maxsize=200), {}
    gates = {k: asyncio.Semaphore(v) for k, v in PLATFORM_LIMIT.items()}
    async with async_playwright() as pw:
        context = await browser_args(pw)
        workers = [asyncio.create_task(applier(context, store, p, f, queue, gates, args, counts, slot))
                   for slot in range(f["workers"])]
        await match_jobs(store, jobs, p, f, queue, args.only, args.limit)
        await queue.join()
        for w in workers:
            w.cancel()
        await context.close()

    report.export(store)
    questions = report.write_questions(store)
    log.info("done: %s", counts or "nothing to apply to")
    log.info("tracker: %s", DATA / "tracker.xlsx")
    if questions:
        log.info("%d questions for you: ./run.sh questions", len(questions))


async def resume(store, args):
    """Pick up the applications a captcha or bot check stopped, one at a time, with you at the keyboard.
    Each form is refilled with the answers saved when it stopped; you clear the check, the pipeline carries on."""
    p = preflight(args)
    if args.job:  # the page's "Open filled-in form" button: this one job, whatever stopped it
        jobs = store.rows("SELECT * FROM jobs WHERE id=? AND status IN ('needs_info','captcha','failed','blocked') "
                          "AND resume IS NOT NULL AND apply_url IS NOT NULL AND ats != 'workday'", args.job)
        if not jobs:
            return log.info("that job is not waiting on you")
    else:
        jobs = store.rows("SELECT * FROM jobs WHERE status='captcha' AND resume IS NOT NULL AND apply_url IS NOT NULL "
                          "AND ats != 'workday' ORDER BY updated")
        jobs = jobs[:args.limit] if args.limit else jobs
    if not jobs:
        return log.info("nothing waiting on a captcha or bot check")
    log.info("%d applications waiting on a check; going through them one by one", len(jobs))
    counts = {}
    async with async_playwright() as pw:
        context = await browser_args(pw)
        for n, job in enumerate(jobs, 1):
            log.info("[%d/%d] %s | %s", n, len(jobs), job["company"], job["title"])
            store.update(job["id"], status="applying")
            events.emit("start", job, slot=0, handoff=True)
            try:
                status, reason = await asyncio.wait_for(apply_one(context, job, p, store, args.dry_run, human=True), 1500)
            except Exception as e:
                status, reason = "captcha", f"resume stopped: {type(e).__name__}"
            if status == "dry_run":
                status = "captcha"  # a rehearsal must not clear the saved state
            extra = {"applied_at": time.time()} if status in ("applied", "unconfirmed") else {}
            store.update(job["id"], status=status, reason=reason, **extra)
            counts[status] = counts.get(status, 0) + 1
            events.emit("done", job, slot=0, status=status, reason=reason[:200])
            log.info("%-11s %s | %s %s", status, job["company"], job["title"], reason[:100])
            report.export(store)
        await context.close()
    log.info("resume done: %s", counts)


def main():
    ap = argparse.ArgumentParser(prog="jobpipe")
    ap.add_argument("command", nargs="?", default="run",
                    choices=["run", "setup", "doctor", "login", "status", "questions", "sync", "watch", "stop", "jobright", "resume", "ui"])
    ap.add_argument("--dry-run", action="store_true", help="fill forms but never submit")
    ap.add_argument("--limit", type=int, default=0, help="apply to at most N jobs")
    ap.add_argument("--only", choices=list(PLATFORM_LIMIT))
    ap.add_argument("--workers", type=int)
    ap.add_argument("--retry-failed", action="store_true", help="try failed applications again")
    ap.add_argument("--no-gmail", action="store_true", help="dry runs only")
    ap.add_argument("--job", help="resume: open just this job (the page's button uses it)")
    ap.add_argument("--demo", action="store_true", help="ui: show simulated workers, touch nothing")
    ap.add_argument("--port", type=int, default=8765, help="ui: port on this computer")
    ap.add_argument("--skip-discovery", action="store_true", help="work from the jobs already in the database")
    args = ap.parse_args()
    setup_logging()

    if args.command == "setup":
        return setup()
    if args.command == "login":
        return asyncio.run(login())
    store = Store(shared=args.command == "ui")  # the page's server reads it from worker threads
    if args.command == "ui":
        from .ui.server import serve
        return serve(store, args.demo, args.port)
    if args.command == "stop":
        pid = watcher_running()
        if pid:
            os.kill(pid, signal.SIGTERM)
        PIDFILE.unlink(missing_ok=True)
        print("Watcher stopped." if pid else "No watcher running.")
    elif args.command == "doctor":
        from . import doctor
        sys.exit(0 if doctor.report() else 1)
    elif args.command == "status":
        for row in store.rows("SELECT status, COUNT(*) n FROM jobs GROUP BY status ORDER BY n DESC"):
            print(f"{row['n']:6}  {row['status']}")
        print(f"watcher: {'running' if watcher_running() else 'stopped'}")
    elif args.command == "questions":
        report.ask_in_terminal(store)
    elif args.command == "jobright":  # find jobs only; applying happens on the next ./run.sh
        found = asyncio.run(from_jobright({**filters(), "jobright": {**(filters().get("jobright") or {}), "enabled": True}}))
        log.info("jobright: %d new jobs added", sum(store.add_job(j) for j in found))
    elif args.command == "sync":
        ensure_llm()
        asyncio.run(mail.sync(store, profile()["contact"]["email"]))
        report.export(store)
    elif args.command == "watch":
        ensure_llm()
        asyncio.run(watch(store))
    else:
        lock = osutil.try_lock(DATA / "run.lock")  # two runs at once could apply twice; held until this process ends
        if not lock:
            sys.exit("Another run is already in progress.")
        osutil.handle_interrupts()
        asyncio.run(resume(store, args) if args.command == "resume" else run(store, args))


if __name__ == "__main__":
    main()
