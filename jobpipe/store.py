import json, sqlite3, time

from .common import DATA, norm, norm_company, norm_title

# Statuses that mean "an application exists (or may exist)": never apply again.
BLOCKING = ("applied", "unconfirmed", "applying", "interview", "assessment", "offer", "rejected_by_company")
# Statuses where the application may exist but nothing proves it yet: an employer's email settles it.
WAITING = ("needs_info", "captcha", "failed", "blocked", "unconfirmed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, company TEXT, company_norm TEXT, title TEXT, title_norm TEXT, location TEXT,
  url TEXT, apply_url TEXT, ats TEXT, board TEXT, ext_id TEXT, source TEXT, posted REAL, description TEXT,
  salary_min REAL, salary_max REAL, sponsorship TEXT, status TEXT, reason TEXT, score INTEGER,
  resume TEXT, updated REAL, applied_at REAL);
CREATE TABLE IF NOT EXISTS history(
  msg_id TEXT PRIMARY KEY, company TEXT, company_norm TEXT, title TEXT, title_norm TEXT,
  status TEXT, date REAL, subject TEXT);
CREATE TABLE IF NOT EXISTS seen_mail(msg_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS mail_retries(msg_id TEXT PRIMARY KEY, tries INTEGER);
CREATE TABLE IF NOT EXISTS questions(
  key TEXT PRIMARY KEY, question TEXT, options TEXT, companies TEXT);
CREATE TABLE IF NOT EXISTS job_questions(job_id TEXT, qkey TEXT, PRIMARY KEY(job_id, qkey));
CREATE INDEX IF NOT EXISTS jobs_company ON jobs(company_norm);
"""


class Store:
    def __init__(self, path=None, shared=False):
        """shared: one thread at a time may use it, but not always the one that opened it (the web page's server)."""
        self.db = sqlite3.connect(path or DATA / "jobs.db", timeout=30, isolation_level=None, check_same_thread=not shared)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def rows(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args)]

    def add_job(self, job):
        """Insert if new. Returns True when the job had not been seen."""
        job = {**job, "company_norm": norm_company(job["company"]), "title_norm": norm_title(job["title"]),
               "status": job.get("status", "new"), "updated": time.time()}
        cols = ",".join(job)
        cur = self.db.execute(f"INSERT OR IGNORE INTO jobs({cols}) VALUES({','.join('?' * len(job))})",
                              list(job.values()))
        return cur.rowcount == 1

    def update(self, job_id, **fields):
        fields["updated"] = time.time()
        self.db.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in fields)} WHERE id=?",
                        [*fields.values(), job_id])

    def duplicate_reason(self, job, max_per_company):
        """Why this job must not be applied to, or None."""
        c, t = job["company_norm"], job["title_norm"]
        marks = ",".join("?" * len(BLOCKING))
        if self.db.execute(f"SELECT 1 FROM jobs WHERE company_norm=? AND title_norm=? AND id!=? AND status IN ({marks})",
                           (c, t, job["id"], *BLOCKING)).fetchone():
            return "already applied (tracker)"
        for h in self.rows("SELECT * FROM history WHERE company_norm=?", c):
            if h["title_norm"] == t:
                return "already applied (Gmail)"
            # Role unknown: only a posting newer than that email is certainly a different one.
            if not h["title_norm"] and (not job.get("posted") or job["posted"] <= h["date"]):
                return "company in Gmail history with unknown role"
        used = self.db.execute(f"SELECT COUNT(*) FROM jobs WHERE company_norm=? AND id!=? AND status IN ({marks})",
                               (c, job["id"], *BLOCKING)).fetchone()[0]
        if max_per_company and used >= max_per_company:
            return f"company cap of {max_per_company} reached"
        return None

    def add_history(self, msg_id, company, title, status, date, subject):
        self.db.execute("INSERT OR REPLACE INTO history VALUES(?,?,?,?,?,?,?,?)",
                        (msg_id, company, norm_company(company), title or "", norm_title(title), status, date, subject))
        if status in ("rejected_by_company", "interview", "assessment", "offer"):
            company_n, title_n = norm_company(company), norm_title(title)
            marks = "','".join(("applied", "unconfirmed", "assessment", "interview"))
            if title_n:
                where, args = "company_norm=? AND title_norm=?", (company_n, title_n)
            else:  # an email that names no role is only evidence for a company with exactly one open application
                n = self.db.execute(f"SELECT COUNT(*) FROM jobs WHERE company_norm=? AND status IN ('{marks}')", (company_n,)).fetchone()[0]
                where, args = ("company_norm=?", (company_n,)) if n == 1 else ("0", ())
            self.db.execute(f"UPDATE jobs SET status=?, updated=? WHERE {where} AND status IN ('{marks}')",
                            (status, time.time(), *args))
        self.confirm_from_mail(norm_company(company), norm_title(title), status, date)

    def confirm_from_mail(self, company_n, title_n, status, date):
        """An employer's email proves an application exists. A job still on your list, or sent but never confirmed,
        is therefore done: that is how an application you submitted yourself, in your own browser, gets noticed."""
        marks = ",".join("?" * len(WAITING))
        candidates = self.rows(f"SELECT id, title_norm, updated FROM jobs WHERE company_norm=? AND status IN ({marks})",
                               company_n, *WAITING)
        if title_n:
            hit = [j for j in candidates if j["title_norm"] == title_n]
            if not hit:  # the email shortens the title: accept it only if one job could be meant
                near = [j for j in candidates if title_n in j["title_norm"] or j["title_norm"] in title_n]
                hit = near if len(near) == 1 else []
        else:  # no role in the email: only a lone candidate, and only if the email came after we last touched it
            hit = [j for j in candidates if date >= (j["updated"] or 0) - 300] if len(candidates) == 1 else []
        for j in hit:
            self.db.execute("UPDATE jobs SET status=?, reason='confirmed by email', updated=?, "
                            "applied_at=COALESCE(applied_at, ?) WHERE id=?", (status, time.time(), date, j["id"]))
        return len(hit)

    def mail_failed(self, msg_id):
        """Count one unreadable reply for this email; returns the total so far."""
        self.db.execute("INSERT INTO mail_retries VALUES(?,1) ON CONFLICT(msg_id) DO UPDATE SET tries=tries+1", (msg_id,))
        return self.db.execute("SELECT tries FROM mail_retries WHERE msg_id=?", (msg_id,)).fetchone()[0]

    def add_question(self, job, question, options):
        key = norm(question)
        row = self.db.execute("SELECT companies FROM questions WHERE key=?", (key,)).fetchone()
        companies = set(json.loads(row[0])) if row else set()
        companies.add(job["company"])
        self.db.execute("INSERT OR REPLACE INTO questions VALUES(?,?,?,?)",
                        (key, question, json.dumps(options or []), json.dumps(sorted(companies))))
        self.db.execute("INSERT OR IGNORE INTO job_questions VALUES(?,?)", (job["id"], key))

    def requeue_answered(self, answered_keys):
        n = 0
        for job in self.rows("SELECT id, company_norm FROM jobs WHERE status='needs_info'"):
            answered = set(answered_keys) | {k.split("|", 1)[1] for k in answered_keys if k.startswith(job["company_norm"] + "|")}
            keys = {r["qkey"] for r in self.rows("SELECT qkey FROM job_questions WHERE job_id=?", job["id"])}
            if keys and keys <= answered:
                self.update(job["id"], status="matched", reason="")
                n += 1
        return n
