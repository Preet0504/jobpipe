"""Simulated workers for ./run.sh ui --demo. Made-up companies; nothing is opened, filled or sent."""
import asyncio, datetime as dt, itertools, random, time

from fastapi import HTTPException

PHASES = ["opening form", "attaching resume", "answering questions", "submitting", "confirming"]
JOBS = [("Northwind Robotics", "Software Engineer, New Grad", "greenhouse"), ("Lumen Analytics", "Data Engineer", "ashby"),
        ("Fernbank Health", "Backend Engineer", "lever"), ("Tessellate AI", "Machine Learning Engineer", "ashby"),
        ("Quarry Labs", "Platform Engineer, 2027", "greenhouse"), ("Harbor & Pine", "Full Stack Engineer Intern", "workable"),
        ("Brightwave", "Forward Deployed Engineer", "ashby"), ("Cobalt Freight", "Software Engineer I", "greenhouse"),
        ("Orbitron", "Infrastructure Engineer", "greenhouse"), ("Marlowe Systems", "AI Engineer, New Grad", "lever"),
        ("Pinecrest Bio", "Data Analyst", "workable"), ("Zephyr Pay", "Software Engineer, Payments", "ashby"),
        ("Atlas Grid", "Backend Engineer Intern, Summer 2027", "greenhouse"), ("Kelp Security", "Security Engineer I", "ashby"),
        ("Moonlight Games", "Gameplay Engineer", "lever"), ("Redwood Maps", "Software Engineer, Geospatial", "greenhouse"),
        ("Saffron Foods", "Analytics Engineer", "ashby"), ("Tidepool", "Software Engineer, Early Career", "greenhouse"),
        ("Vantage Space", "Flight Software Intern", "workable"), ("Willow Learning", "Full Stack Engineer", "ashby")]
QUESTIONS = [("Which of our teams interests you most?", ["Platform", "Data", "Applied AI", "Security"]),
             ("How many years of hands-on Kubernetes experience do you have?", ["None", "Under 1 year", "1 to 2 years", "3 or more years"]),
             ("What salary are you looking for?", []),
             ("Are you comfortable with occasional travel (up to 10%)?", ["Yes", "No"])]


class Simulation:
    def __init__(self, slots=6):
        self.slots, self.ids, self.pool = slots, itertools.count(1), itertools.cycle(random.sample(JOBS, len(JOBS)))
        self.parked, self.checks, self.retry = {}, [], asyncio.Queue()
        self.handoff, self.feed = None, None

    def inbox(self):
        return {"questions": [{"key": k, "question": v["question"], "options": v["options"], "jobs": v["jobs"]}
                              for k, v in self.parked.items()],
                "checks": self.checks, "busy": None, "handoff": self.handoff}

    def _take(self, job_id):
        """Remove a job from whatever list holds it and return it."""
        for k, entry in list(self.parked.items()):
            for job in entry["jobs"]:
                if job["id"] == job_id:
                    entry["jobs"].remove(job)
                    if not entry["jobs"]:
                        del self.parked[k]
                    return job
        for check in self.checks:
            if check["id"] == job_id:
                self.checks.remove(check)
                return check
        return None

    def hand_off(self, job_id):
        """What the real page does with "Open filled-in form": a window opens, you finish, jobpipe sees the confirmation."""
        if self.handoff:
            raise HTTPException(409, "finish the window that is already open first")
        job = self._take(job_id)
        if not job:
            raise HTTPException(404, "that job is not waiting on you any more")
        shown = {k: job.get(k) for k in ("id", "company", "title", "ats", "url")}
        self.handoff = shown
        asyncio.create_task(self._handoff(shown))
        return {"started": True}

    async def _handoff(self, job):
        slot = self.slots  # an extra card, so it never replaces a worker
        emit = lambda kind, **data: self.feed.push({"t": time.time(), "kind": kind, "job": {**job, "apply_url": job["url"]}, **data})
        emit("start", slot=slot, handoff=True)
        for phase in PHASES[:2]:
            await asyncio.sleep(1.3)
            emit("step", phase=phase)
        for n in range(1, 8):
            await asyncio.sleep(0.3)
            emit("step", phase=PHASES[2], n=n, of=7, page=1)
        await asyncio.sleep(0.8)
        emit("attention", why="your_turn", message="Finish the form in the browser window and press Submit")
        await asyncio.sleep(8)  # in the real app: however long you take
        emit("step", phase=PHASES[3])
        await asyncio.sleep(1.2)
        emit("step", phase=PHASES[4])
        await asyncio.sleep(1.5)
        emit("done", slot=slot, status="applied", reason="")
        self.handoff = None

    def answer(self, key, value):
        entry = self.parked.pop(key, None)
        for job in (entry or {"jobs": []})["jobs"]:
            self.retry.put_nowait(job)  # the real pipeline will do this too once retries happen in the same run
        return len(entry["jobs"]) if entry else 0

    def _job(self):
        company, title, ats = next(self.pool)
        return {"id": f"demo{next(self.ids)}", "company": company, "title": title, "ats": ats, "apply_url": "#",
                "url": f"https://example.com/{ats}/{company.lower().replace(' ', '-').replace('&', 'and')}"}

    async def run(self, feed):
        self.feed = feed

        def emit(kind, job=None, **data):
            feed.push({"t": time.time(), "kind": kind, **({"job": job} if job else {}), **data})
        await asyncio.sleep(0.5)

        async def worker(slot):
            await asyncio.sleep(slot * 0.9)
            while True:
                again = not self.retry.empty()
                job = self.retry.get_nowait() if again else self._job()
                job = {**job, "id": job.get("id") or f"demo{next(self.ids)}", "ats": job.get("ats") or "ashby", "apply_url": "#",
                       "url": job.get("url") or "https://example.com/"}
                emit("start", job, slot=slot)
                await asyncio.sleep(random.uniform(1.2, 2.6))
                emit("step", job, phase=PHASES[0])
                await asyncio.sleep(random.uniform(1.4, 2.4))
                emit("step", job, phase=PHASES[1])
                await asyncio.sleep(random.uniform(1.6, 2.6))
                fields = random.randint(5, 12)
                for n in range(1, fields + 1):
                    emit("step", job, phase=PHASES[2], n=n, of=fields, page=1)
                    await asyncio.sleep(random.uniform(0.25, 0.6))
                roll = random.random()
                if roll < 0.16 and not again:  # a question only you can answer
                    key, (question, options) = f"q{next(self.ids)}", random.choice(QUESTIONS)
                    existing = next((k for k, v in self.parked.items() if v["question"] == question), None)
                    entry = self.parked.setdefault(existing or key, {"question": question, "options": options, "jobs": []})
                    entry["jobs"].append({"company": job["company"], "title": job["title"], "url": job["url"],
                                          "ats": job["ats"], "id": job["id"], "can_open": True})
                    emit("attention", job, why="question", questions=[{"label": question, "options": options}])
                    emit("done", job, slot=slot, status="needs_info", reason=question)
                    await asyncio.sleep(random.uniform(1.0, 2.0))
                    continue
                if roll < 0.24 and not again:
                    signature = random.random() < 0.3
                    self.checks.append({"id": job["id"], "company": job["company"], "title": job["title"], "ats": job["ats"],
                                        "url": job["url"], "can_open": True, "kind": "signature" if signature else "check",
                                        "reason": "needs your own signature: I personally completed this application" if signature
                                        else "'verify you are human' box at submit"})
                    emit("attention", job, why="check")
                    emit("done", job, slot=slot, status="captcha", reason="'verify you are human' box at submit")
                    await asyncio.sleep(random.uniform(1.0, 2.0))
                    continue
                emit("step", job, phase=PHASES[3])
                await asyncio.sleep(random.uniform(1.2, 2.0))
                emit("step", job, phase=PHASES[4])
                await asyncio.sleep(random.uniform(1.6, 3.0))
                status = "unconfirmed" if roll > 0.93 else "failed" if roll > 0.9 else "applied"
                emit("done", job, slot=slot, status=status,
                     reason={"applied": "", "unconfirmed": "no confirmation page; check Gmail", "failed": "form did not advance"}[status])
                await asyncio.sleep(random.uniform(1.0, 2.5))

        await asyncio.gather(*(worker(i) for i in range(self.slots)))


def stats():
    """Made-up totals for the demo page."""
    rng = random.Random(7)
    per_day = [{"day": (dt.date.today() - dt.timedelta(days=13 - i)).isoformat(), "n": rng.choice([0, 3, 6, 9, 12, 14, 18])} for i in range(14)]
    per_day[-1]["n"] = 11
    where = [("Applied", 612, "good"), ("Needs you", 14, "warn"), ("Queued", 38, "info"), ("Filtered out", 2105, "muted"), ("Other sites or not looked at", 540, "faint")]
    return {"where": [{"label": a, "n": b, "tone": c} for a, b, c in where], "total": sum(b for _, b, _ in where), "per_day": per_day,
            "platforms": {"greenhouse": {"confirmed": 231, "unconfirmed": 12, "needs you": 6, "failed": 9},
                          "ashby": {"confirmed": 188, "unconfirmed": 7, "needs you": 4, "failed": 5},
                          "lever": {"confirmed": 121, "unconfirmed": 5, "needs you": 2, "failed": 4},
                          "workable": {"confirmed": 72, "unconfirmed": 3, "needs you": 2, "failed": 3}},
            "reasons": [{"reason": "Match score too low", "n": 1190}, {"reason": "Asks for too many years of experience", "n": 402},
                        {"reason": "Does not sponsor visas", "n": 288}, {"reason": "Outside the US", "n": 143}, {"reason": "Needs citizenship or a clearance", "n": 82}],
            "applied_today": per_day[-1]["n"], "applied_total": 612}


def tracker():
    """Made-up applications for the demo page."""
    stage = {"applied": "applied", "unconfirmed": "applied", "assessment": "assessment", "interview": "interview", "offer": "offer", "rejected_by_company": "rejected"}
    plan = ["interview", "assessment", "applied", "applied", "rejected_by_company", "applied", "unconfirmed", "applied", "offer", "applied", "rejected_by_company", "applied"]
    rows = []
    for i, (company, title, ats) in enumerate(JOBS):
        status, day = plan[i % len(plan)], dt.date.today() - dt.timedelta(days=2 + i * 3)
        rows.append({"company": company, "role": title, "status": status, "stage": stage[status], "date": day.isoformat(),
                     "activity": (day + dt.timedelta(days=3 if status not in ("applied", "unconfirmed") else 0)).isoformat(), "platform": ats,
                     "note": {"interview": "Invitation: interview with the team", "assessment": "Take the online coding assessment",
                              "offer": "We are pleased to extend an offer", "rejected_by_company": "We have decided not to move forward",
                              "unconfirmed": "no confirmation page; check Gmail"}.get(status, ""),
                     "url": f"https://example.com/{ats}/{company.lower().replace(' ', '-').replace('&', 'and')}", "emails": 1 if status == "applied" else 2})
    rows.sort(key=lambda r: r["activity"], reverse=True)
    counts = {}
    for r in rows:
        counts[r["stage"]] = counts.get(r["stage"], 0) + 1
    return {"rows": rows, "counts": counts, "unplaced": 0}


def health():
    """Every readiness check passing, for the demo page (the real ones describe your own computer)."""
    ok = lambda name, detail: {"name": name, "ok": True, "detail": detail, "fix": "", "go": ""}
    return [ok("Your profile", "Your profile is saved"), ok("Profile reviewed", "You confirmed your answers"), ok("Resumes", "1 resume file found"),
            ok("Local model server", "Running"), ok("Models", "Using your local model"), ok("Browser", "Google Chrome will be used"),
            ok("Gmail", "Connected as alex.rivera@example.com")]


def models(base):
    """A made-up list of installed models, so the demo never shows what is on your computer."""
    return {"models": [{"name": "gpt-oss:20b", "gb": 12.8}, {"name": "qwen3.5:9b", "gb": 7.1}, {"name": "llama3.1:8b", "gb": 4.9}, {"name": "gemma3:4b", "gb": 3.3}],
            "base": base, "error": None, "recommended": "gpt-oss:20b"}
