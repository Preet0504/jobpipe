"""./run.sh ui: a page on this computer showing what the workers are doing, what needs you, and how the search is going.

Nothing leaves the machine: the server only answers requests from this computer, and the page loads no outside files.
"""
import asyncio, json, sys, time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import common, events, hardware, osutil, report
from ..common import DATA, ROOT, load, save
from . import config_api, demo

STATIC = Path(__file__).parent / "static"
GONE_FOR_GOOD = ("applied", "unconfirmed", "interview", "assessment", "offer", "rejected_by_company")
NEEDS_YOU = ("needs_info", "captcha", "failed", "blocked")
YOURS_TO_SIGN = ("needs your own signature", "still waiting for your signature", "essay for you")


def can_open(job):
    """A form the pipeline knows how to open and fill. Workday is left to the link."""
    return bool(job.get("resume") and job.get("apply_url") and job.get("ats") != "workday")


PLATFORMS = ("greenhouse", "lever", "ashby", "workday", "workable", "smartrecruiters")
TASKS = ("run", "sync", "jobright", "login")


def run_in_progress():
    """A run holds this lock while it works, and its workers use the same browser."""
    return osutil.lock_held(DATA / "run.lock")


def task_argv(name, o):
    """The command for one of the page's buttons, from options the page sent (each checked)."""
    if name not in TASKS:
        raise HTTPException(400, "unknown task")
    argv = [sys.executable, "-m", "jobpipe", name]
    if name == "run":
        def number(key, lo, hi):
            v = o.get(key)
            if v in (None, "", 0):
                return None
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise HTTPException(400, f"{key} must be a whole number from {lo} to {hi}")
            return v
        if o.get("dry_run"):
            argv.append("--dry-run")
        for key, lo, hi in (("limit", 1, 10000), ("workers", 1, 16)):
            if number(key, lo, hi):
                argv += [f"--{key}", str(o[key])]
        if o.get("only"):
            if o["only"] not in PLATFORMS:
                raise HTTPException(400, "unknown platform")
            argv += ["--only", o["only"]]
        argv += [f for k, f in (("retry_failed", "--retry-failed"), ("skip_discovery", "--skip-discovery")) if o.get(k)]
        if o.get("no_gmail") and o.get("dry_run"):  # only a rehearsal may run without Gmail: without history it could apply twice
            argv.append("--no-gmail")
    return argv


class Feed:
    """Every event of this run: replayed to a page that has just opened, then followed live."""

    def __init__(self):
        self.history, self.listeners = [], set()

    def push(self, event):
        if event.get("kind") == "reset":
            self.history.clear()
        else:
            self.history.append(event)
        for q in list(self.listeners):
            q.put_nowait(event)

    async def stream(self):
        q = asyncio.Queue()
        self.listeners.add(q)  # joined before the copy, so nothing falls between the two
        backlog = list(self.history)
        try:
            yield "retry: 2000\n\n"
            for event in backlog:
                yield f"data: {json.dumps(event)}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), 15)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": still here\n\n"
        finally:
            self.listeners.discard(q)


async def follow_file(feed):
    """Read new lines from data/events.jsonl as a run in another terminal writes them."""
    pos, head = 0, None
    while True:
        try:
            with open(events.FILE, "rb") as fh:
                first = fh.readline()
            if first != head:  # a different first line: a new run started, whatever size the file has reached
                head, pos = first, 0
                feed.push({"kind": "reset"})
            size = events.FILE.stat().st_size
            if size > pos:
                with open(events.FILE, "rb") as fh:
                    fh.seek(pos)
                    chunk = fh.read()
                complete = chunk[:chunk.rfind(b"\n") + 1]
                pos += len(complete)
                for line in complete.decode("utf-8", "replace").splitlines():
                    try:
                        feed.push(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        await asyncio.sleep(0.4)


def stats(store):
    n = lambda sql, *a: store.db.execute(sql, a).fetchone()[0]
    by_status = {r["status"]: r["n"] for r in store.rows("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}
    sums = lambda *names: sum(by_status.get(s, 0) for s in names)
    where = [
        ("Applied", sums(*GONE_FOR_GOOD), "good"),
        ("Needs you", sums("needs_info", "captcha", "failed", "blocked"), "warn"),
        ("Queued", sums("matched", "applying"), "info"),
        ("Filtered out", sums("rejected_filter", "duplicate", "closed"), "muted"),
        ("Other sites or not looked at", sums("new", "manual"), "faint"),
    ]
    since = time.time() - 14 * 86400
    days = {r["d"]: r["n"] for r in store.rows(
        "SELECT date(applied_at,'unixepoch','localtime') d, COUNT(*) n FROM jobs WHERE applied_at > ? "
        "AND status IN ('applied','unconfirmed','interview','assessment','offer','rejected_by_company') GROUP BY d", since)}
    per_day = []
    for i in range(13, -1, -1):
        d = time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400))
        per_day.append({"day": d, "n": days.get(d, 0)})
    platforms = {}
    for r in store.rows("SELECT ats, status, COUNT(*) n FROM jobs WHERE ats IN ('greenhouse','lever','ashby','workable') GROUP BY ats, status"):
        p = platforms.setdefault(r["ats"], {"confirmed": 0, "unconfirmed": 0, "needs you": 0, "failed": 0})
        if r["status"] in ("applied", "interview", "assessment", "offer", "rejected_by_company"):
            p["confirmed"] += r["n"]
        elif r["status"] == "unconfirmed":
            p["unconfirmed"] += r["n"]
        elif r["status"] in ("needs_info", "captcha", "blocked"):
            p["needs you"] += r["n"]
        elif r["status"] == "failed":
            p["failed"] += r["n"]
    reasons = store.rows(
        "SELECT CASE WHEN reason LIKE 'asks for%' THEN 'Asks for too many years of experience' "
        "WHEN reason LIKE 'no visa sponsorship%' THEN 'Does not sponsor visas' "
        "WHEN reason LIKE 'requires citizenship%' THEN 'Needs citizenship or a clearance' "
        "WHEN reason LIKE 'outside the US%' THEN 'Outside the US' ELSE 'Match score too low' END reason, COUNT(*) n "
        "FROM jobs WHERE status='rejected_filter' GROUP BY 1 ORDER BY 2 DESC")
    return {"where": [{"label": a, "n": b, "tone": c} for a, b, c in where], "total": sum(by_status.values()),
            "per_day": per_day, "platforms": platforms, "reasons": reasons,
            "applied_today": n("SELECT COUNT(*) FROM jobs WHERE applied_at >= ?", time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))),
            "applied_total": sums(*GONE_FOR_GOOD)}


def inbox(store, handoff=None):
    """What is waiting for you: questions (grouped, so one answer unblocks every company asking it) and checks only you can pass.
    Every job carries its id, so it can be opened in jobpipe's window."""
    cols = "j.id, j.company, j.title, j.ats, j.resume, COALESCE(j.apply_url, j.url) url, j.apply_url"
    out = []
    for q in report.write_questions(store):
        jobs = store.rows(f"SELECT {cols} FROM job_questions jq JOIN jobs j ON j.id=jq.job_id "
                          "WHERE jq.qkey=? AND j.status='needs_info'", q["key"])
        out.append({"key": q["key"], "question": q["question"], "options": q["options"],
                    "jobs": [{**{k: j[k] for k in ("id", "company", "title", "ats", "url")}, "can_open": can_open(j)} for j in jobs]})
    checks = store.rows(f"SELECT {cols}, j.reason FROM jobs j WHERE j.status='captcha' ORDER BY j.updated DESC LIMIT 50")
    checks = [{**{k: j[k] for k in ("id", "company", "title", "ats", "url", "reason")}, "can_open": can_open(j),
               "kind": "signature" if (j["reason"] or "").startswith(YOURS_TO_SIGN) else "check"} for j in checks]
    busy = "A run is using the browser right now." if handoff is None and run_in_progress() else None
    return {"questions": out, "checks": checks, "busy": busy, "handoff": handoff}


def tracker(store):
    """Every application once, with its stage, newest activity first, and how many sit at each stage."""
    rows, unplaced = report.tracker_data(store)
    stage = {"applied": "applied", "unconfirmed": "applied", "assessment": "assessment", "interview": "interview",
             "offer": "offer", "rejected_by_company": "rejected"}
    out = []
    for r in rows:
        out.append({"company": r["company"], "role": r["role"], "status": r["status"], "stage": stage.get(r["status"], r["status"]),
                    "date": r["applied"], "activity": r["activity"], "platform": r["platform"], "note": (r["note"] or "")[:160],
                    "url": r["url"], "emails": r["emails"]})
    counts = {}
    for r in out:
        counts[r["stage"]] = counts.get(r["stage"], 0) + 1
    return {"rows": out, "counts": counts, "unplaced": unplaced}


def create_app(store, is_demo):
    feed, sim = Feed(), demo.Simulation()
    hand = {"proc": None, "job": None}  # the one window jobpipe has open for you, if any
    task = {"proc": None, "name": None, "started": None}  # what the Start button began (a run, a Gmail sync, ...)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(sim.run(feed) if is_demo else follow_file(feed))
        yield
        task.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    allowed = {"127.0.0.1", "localhost"}

    @app.middleware("http")
    async def only_this_computer(request: Request, call_next):
        # A web page on another site must not be able to read this one or answer questions in your name.
        if request.headers.get("host", "").split(":")[0] not in allowed:
            return JSONResponse({"error": "not allowed"}, status_code=403)
        if request.method not in ("GET", "HEAD") and request.headers.get("x-jobpipe") != "1":
            return JSONResponse({"error": "not allowed"}, status_code=403)
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    async def page():
        return FileResponse(STATIC / "index.html")

    def not_in_demo():
        if is_demo:
            raise HTTPException(409, "This is the demo, so nothing is saved or started. Run ./run.sh ui for the real thing.")

    @app.get("/api/state")
    async def state():
        h = await asyncio.to_thread(hardware.detect)
        gb = None if is_demo else await asyncio.to_thread(common.model_size_gb)
        return {"mode": "demo" if is_demo else "live", "hardware": h, "advice": hardware.recommend(h, gb),
                "stats": demo.stats() if is_demo else await asyncio.to_thread(stats, store), "slots": sim.slots if is_demo else None}

    @app.get("/api/inbox")
    async def get_inbox():
        if is_demo:
            return sim.inbox()
        proc = hand["proc"]
        return inbox(store, hand["job"] if proc and proc.poll() is None else None)

    @app.get("/api/health")
    async def get_health():
        if is_demo:
            return demo.health()
        from .. import doctor
        return await asyncio.to_thread(doctor.checks)

    @app.get("/api/tracker")
    async def get_tracker():
        return demo.tracker() if is_demo else await asyncio.to_thread(tracker, store)

    # ---- your profile, search settings, model, Gmail

    @app.get("/api/profile")
    async def get_profile():
        got = demo_profile() if is_demo else config_api.read_profile()
        return {**got, "completeness": config_api.completeness(got["profile"])}

    def demo_profile():
        return {"exists": True, "profile": config_api.demo_profile(), "kinds": config_api.read_profile()["kinds"]}

    def checked(fn, *args):
        try:
            return fn(*args)
        except config_api.Invalid as e:
            raise HTTPException(400, str(e))

    @app.post("/api/profile")
    async def post_profile(body: dict):
        not_in_demo()
        return await asyncio.to_thread(checked, config_api.save_profile, body)

    @app.post("/api/resume")
    async def post_resume(request: Request, filename: str = "resume.pdf"):
        not_in_demo()
        if int(request.headers.get("content-length") or 0) > config_api.MAX_RESUME_BYTES:
            raise HTTPException(400, "that file is larger than 8 MB")
        return {"path": checked(config_api.upload_resume, filename, await request.body())}

    @app.get("/api/settings")
    async def get_settings():
        got = await asyncio.to_thread(config_api.read_settings)
        return {**got, "paths": {"config": "config/", "data": "data/"}} if is_demo else got

    @app.post("/api/settings")
    async def post_settings(body: dict):
        not_in_demo()
        return await asyncio.to_thread(checked, config_api.save_settings, body)

    def llm_from(body):
        llm = {**common.settings()["llm"], **{k: body[k] for k in ("provider", "base_url") if k in body}}
        llm["base_url"] = (llm.get("base_url") or "").strip().rstrip("/")
        if llm["base_url"] and not common.local_url(llm["base_url"]):
            raise HTTPException(400, "the model server must be on this computer: use an address starting http://127.0.0.1 or http://localhost")
        return llm

    @app.post("/api/models")
    async def list_models(body: dict):
        """What the model server has, for the drop-down. Takes the provider and address being typed, before they are saved."""
        llm = llm_from(body)
        if is_demo:
            return demo.models(common.llm_base(llm))
        try:
            models = await asyncio.to_thread(common.list_models, llm)
            error = None
        except (httpx.HTTPError, ValueError, KeyError) as e:
            models, error = [], f"Nothing answered at {common.llm_base(llm)}. " + (
                "Start Ollama, or " + osutil.ollama_hint() if llm["provider"] == "ollama" else "Start your model server and turn on its local API.")
        return {"models": models, "base": common.llm_base(llm), "error": error, "recommended": hardware.recommend()["model"]}

    @app.post("/api/settings/suggest")
    async def suggest(body: dict):
        not_in_demo()
        try:
            return await config_api.suggest_filters(body.get("want"))
        except config_api.Invalid as e:
            raise HTTPException(400, str(e))
        except Exception:
            raise HTTPException(502, "could not reach the model. Check Profile, Models.")

    @app.post("/api/models/test")
    async def test_model(body: dict):
        llm, name = llm_from(body), str(body.get("model") or "").strip()
        if not name:
            raise HTTPException(400, "choose a model first")
        return await asyncio.to_thread(common.try_model, llm, name)

    @app.get("/api/gmail")
    async def get_gmail():
        return {"email": "alex.rivera@example.com", "connected": True} if is_demo else await asyncio.to_thread(config_api.gmail_status)

    @app.post("/api/gmail")
    async def connect_gmail(body: dict):
        not_in_demo()
        return await asyncio.to_thread(checked, config_api.gmail_connect, str(body.get("app_password") or ""))

    @app.post("/api/gmail/disconnect")
    async def disconnect_gmail():
        not_in_demo()
        return await asyncio.to_thread(config_api.gmail_disconnect)

    # ---- start and stop

    @app.get("/api/task")
    async def get_task():
        proc = task["proc"]
        running = bool(proc and proc.poll() is None)
        tail = ""
        if proc:
            try:
                lines = [l.strip() for l in (DATA / "ui-task.log").read_text(errors="replace").splitlines() if l.strip()]
                tail = lines[-1][:240] if lines else ""
            except OSError:
                pass
        other = not running and not (hand["proc"] and hand["proc"].poll() is None) and await asyncio.to_thread(run_in_progress)
        return {"name": task["name"], "running": running, "started": task["started"], "code": None if running or not proc else proc.returncode,
                "tail": tail, "elsewhere": bool(other) and not is_demo}

    @app.post("/api/task/start")
    async def start_task(body: dict):
        not_in_demo()
        name, argv = str(body.get("name") or ""), None
        argv = task_argv(name, body.get("options") or {})
        if task["proc"] and task["proc"].poll() is None:
            raise HTTPException(409, "something is already running: stop it first")
        if name in ("run", "login") and ((hand["proc"] and hand["proc"].poll() is None) or await asyncio.to_thread(run_in_progress)):
            raise HTTPException(409, "the browser is busy (a run or an open form). Try again when it finishes.")
        log = open(DATA / "ui-task.log", "w")
        task.update(proc=osutil.spawn(argv, log=log, cwd=ROOT), name=name, started=time.time())
        log.close()
        return {"started": name}

    @app.post("/api/task/stop")
    async def stop_task():
        proc = task["proc"]
        if not proc or proc.poll() is not None:
            raise HTTPException(409, "nothing started from this page is running")
        await asyncio.to_thread(osutil.stop, proc)
        return {"stopped": True}

    @app.get("/api/stream")
    async def stream():
        return StreamingResponse(feed.stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.post("/api/answer")
    async def answer(body: dict):
        key, value = body.get("key"), str(body.get("answer") or "").strip()
        if not value:
            raise HTTPException(400, "empty answer")
        if is_demo:
            return {"retrying": sim.answer(key, value)}
        questions = load(DATA / "questions.json", [])
        hit = next((q for q in questions if q["key"] == key), None)
        if not hit:
            raise HTTPException(404, "that question is no longer open")
        if hit["options"] and value not in hit["options"]:
            raise HTTPException(400, "not one of the choices")
        hit["answer"] = value
        save(DATA / "questions.json", questions)
        return {"retrying": report.merge_answers(store), "when": "next run"}

    @app.post("/api/show")
    async def show(body: dict):
        """Raise the tab jobpipe has open for this job, in jobpipe's own window. A web page cannot reach into
        another browser's tabs, so leave a note for the process that owns it."""
        job_id = str(body.get("id") or "")
        if is_demo:
            return {"shown": True}
        if not (hand["proc"] and hand["proc"].poll() is None) and not await asyncio.to_thread(run_in_progress):
            raise HTTPException(409, "jobpipe has no window open right now")
        (DATA / "focus").write_text(job_id)
        return {"shown": True}

    @app.post("/api/finish")
    async def finish(body: dict):
        """Open this job in jobpipe's own browser window, filled in with your answers. You do the last part;
        jobpipe sees the confirmation page and carries on."""
        job_id = str(body.get("id") or "")
        if is_demo:
            return sim.hand_off(job_id)
        job = next(iter(store.rows("SELECT * FROM jobs WHERE id=?", job_id)), None)
        if not job or job["status"] not in NEEDS_YOU:
            raise HTTPException(404, "that job is not waiting on you any more")
        if not can_open(job):
            raise HTTPException(400, "jobpipe cannot open this one: its form has to be done by hand")
        if hand["proc"] and hand["proc"].poll() is None:
            raise HTTPException(409, "finish the window that is already open first")
        if await asyncio.to_thread(run_in_progress) or (task["proc"] and task["proc"].poll() is None and task["name"] in ("run", "login")):
            raise HTTPException(409, "a run is using the browser right now: try again when it finishes")
        log = open(DATA / "handoff.log", "a")
        proc = osutil.spawn([sys.executable, "-m", "jobpipe", "resume", "--job", job_id], log=log, cwd=ROOT)
        log.close()
        shown = {k: job[k] for k in ("id", "company", "title", "ats")} | {"url": job["apply_url"] or job["url"]}
        hand.update(proc=proc, job=shown)

        async def watch_it():
            code = await asyncio.to_thread(proc.wait)
            if code:  # it stopped before it could say why, e.g. the keychain was refused
                try:
                    tail = (DATA / "handoff.log").read_text().strip().splitlines()[-1][:200]
                except (OSError, IndexError):
                    tail = f"exit code {code}"
                feed.push({"t": time.time(), "kind": "handoff_error", "job": {"id": job_id}, "message": tail})
        asyncio.create_task(watch_it())
        return {"started": True}

    return app


def serve(store, is_demo, port):
    print(f"\n  jobpipe is open at http://127.0.0.1:{port}  ({'DEMO: simulated workers, nothing is applied to' if is_demo else 'live'})\n  Ctrl-C to close.\n")
    uvicorn.run(create_app(store, is_demo), host="127.0.0.1", port=port, log_level="warning")
