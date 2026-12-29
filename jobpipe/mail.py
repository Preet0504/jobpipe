"""Gmail over IMAP (read-only): application history, status updates, job-alert links, codes and verify links."""
import asyncio, datetime as dt, email, html, imaplib, re, threading
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

from .common import NoVerdict, filters, keychain_get, llm_json, log, norm_company

SERVICE = "jobpipe-gmail"
MAX_TRIES = 3  # syncs to spend on an email the model cannot read
APPLICATION_QUERY = ('{subject:"thank you for applying" subject:"thanks for applying" subject:"your application" '
                     'subject:"application received" subject:"we received your application" '
                     'subject:"your candidacy" subject:interview subject:assessment '
                     'from:greenhouse-mail.io from:hire.lever.co from:ashbyhq.com from:myworkday.com}')
ALERT_QUERY = "{from:jobalerts-noreply@linkedin.com from:noreply@glassdoor.com from:joinhandshake.com}"
JOB_LINK = re.compile(r'<a[^>]+href="(https://[^"]*(?:linkedin\.com/(?:comm/)?jobs/view/|glassdoor\.com/(?:partner|job-listing)|'
                      r'joinhandshake\.com/(?:stu/)?(?:jobs|job-search))[^"]*)"[^>]*>(.*?)</a>', re.S | re.I)
# Tools that send notices about meetings: they are not an employer, whatever the meeting was called. The list is
# "Mail to skip" on the Profile page (skip_mail_senders in filters.json); this is what you get before you change it.
TOOL_SENDERS = ("zoom.us", "zoom.com")


def skipped_senders():
    mine = (filters() or {}).get("skip_mail_senders")
    return tuple(s.lower() for s in mine) if isinstance(mine, list) else TOOL_SENDERS
_lock = threading.Lock()
_conn = {}


def _connect(user):
    password = keychain_get(SERVICE, user)
    if not password:
        raise RuntimeError("No Gmail app password saved. Run: ./run.sh setup")
    m = imaplib.IMAP4_SSL("imap.gmail.com", timeout=60)
    m.login(user, password.replace(" ", ""))
    m.select('"[Gmail]/All Mail"', readonly=True)
    return m


def fetch(user, query, seen=frozenset(), limit=1000):
    """Messages matching a Gmail search that are not in `seen`, newest first."""
    with _lock:
        for attempt in (1, 2):
            try:
                m = _conn.get(user) or _conn.setdefault(user, _connect(user))
                m.noop()
                m.literal = query.encode()
                _, data = m.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW")
                out = []
                for uid in reversed(data[0].split()[-limit:]):
                    key = f"{user}:{uid.decode()}"
                    if key in seen:
                        continue
                    _, parts = m.uid("FETCH", uid, "(BODY.PEEK[])")
                    out.append(parse(key, parts[0][1]))
                return out
            except (imaplib.IMAP4.abort, OSError):
                _conn.pop(user, None)
                if attempt == 2:
                    raise


def fetch_uids(user, uids):
    """Specific messages again, by the uid in their msg_id. Read-only."""
    with _lock:
        m = _conn.get(user) or _conn.setdefault(user, _connect(user))
        m.noop()
        out = []
        for uid in uids:
            _, parts = m.uid("FETCH", uid, "(BODY.PEEK[])")
            if parts and parts[0]:
                out.append(parse(f"{user}:{uid}", parts[0][1]))
        return out


def parse(key, raw):
    msg = email.message_from_bytes(raw)
    plain, rich = [], []
    for part in msg.walk():
        if part.get_content_type() in ("text/plain", "text/html") and not part.get_filename():
            data = part.get_payload(decode=True) or b""
            text = data.decode(part.get_content_charset() or "utf-8", errors="replace")
            (plain if part.get_content_type() == "text/plain" else rich).append(text)
    markup = "".join(rich)
    body = " ".join(plain) or re.sub(r"<(style|script).*?</\1>|<[^>]+>", " ", markup, flags=re.S | re.I)
    try:
        date = parsedate_to_datetime(msg["Date"]).timestamp()
    except (TypeError, ValueError):
        date = 0
    return {"id": key, "from": str(make_header(decode_header(msg.get("From", "")))),
            "subject": str(make_header(decode_header(msg.get("Subject", "")))),
            "date": date, "body": " ".join(html.unescape(body).split()), "html": markup}


def extract_code(body):
    m = re.search(r"(?:security|verification|one.?time|confirmation)\s*(?:code|passcode)[^:]{0,80}?:\s*([A-Za-z0-9]{6,10})\b", body, re.I)
    return m[1] if m else None


def _day(ts):
    return dt.datetime.fromtimestamp(ts - 86400).strftime("%Y/%m/%d")


def same_company(subject, company):
    found = re.search(r"application (?:to|at|with) (.+)$", subject, re.I)
    a, b = norm_company(found[1] if found else ""), norm_company(company)
    return bool(a and b) and (a in b or b in a)


async def wait_for_code(user, company, since, timeout=90):
    for _ in range(timeout // 5):
        await asyncio.sleep(5)
        for msg in await asyncio.to_thread(fetch, user, f'subject:"security code" after:{_day(since)}', limit=30):
            if msg["date"] >= since - 30 and same_company(msg["subject"], company) and extract_code(msg["body"]):
                return extract_code(msg["body"])
    return None


async def wait_for_link(user, sender, tenant, since, timeout=120):
    for _ in range(timeout // 5):
        await asyncio.sleep(5)
        for msg in await asyncio.to_thread(fetch, user, f"from:{sender} after:{_day(since)}", limit=10):
            links = re.findall(r'https://[\w-]+\.wd\d+\.myworkdayjobs\.com/[^"\'\s<>]*(?:activate|verify)[^"\'\s<>]*',
                               html.unescape(msg["html"] or msg["body"]))
            for link in links:
                if msg["date"] >= since - 30 and f"//{tenant}." in link:
                    return link
    return None


# The tracker believes "interview", "assessment" or "offer" only when the employer's own words, outside quoted
# replies and outside "if / may / potential" hedging, actually say so. Anything else stays "applied".
HEDGE = re.compile(r"\b(if|(?-i:may)|might|potential|potentially|possible|possibly|whether|unless|in the event|"
                   r"will be in touch|reach out (if|to you if)|should you)\b", re.I)
NOT_AN_EVENT = re.compile(r"\b(tips|prepare|preparing|prep|guide|how to|webinar|workshop|practice|advice)\b", re.I)
QUOTED = re.compile(r"\sOn .{0,120}? wrote:|\s>\s|-{2,}\s?(Original|Forwarded) [Mm]essage|\sFrom: .{0,100}? Sent: ")
INTERVIEW_WORD = re.compile(r"interview|phone screen|screening call|intro(ductory)? call|video (call|chat)|"
                            r"(meet|speak|chat|call) with (you|me|our|the|a member)", re.I)
INTERVIEW_CUE = re.compile(r"invit|schedul|confirm|book|availab|slot|calendar|reminder|zoom|meet\.google|teams|calendly|"
                           r"looking forward|would like to|we.d like|select a time|pick a time", re.I)
ASSESSMENT_WORD = re.compile(r"assessment|coding (challenge|test|exercise|assignment)|take.?home|online (test|challenge)|"
                             r"pre-?employment (test|assessment)|aptitude test|skills? test|assignment challenge|codeaid|"
                             r"technical (test|screen|challenge)|hackerrank|codility|codesignal|hirevue|karat|coderpad|"
                             r"testgorilla|case study", re.I)
ASSESSMENT_CUE = re.compile(r"complete|take |finish|submit|invit|link|within \d|deadline|due |start|access|log ?in|click|please", re.I)
OFFER_WORD = re.compile(r"offer letter|offer of employment|formal offer|job offer|(pleased|happy|excited|delighted) to (extend|offer)|"
                        r"(extend|extending) (you )?(an |a )?offer|your offer|accept (the|our|this|your) offer", re.I)


def _own_words(body):
    return QUOTED.split(body or "")[0]


def _sentences(subject, body):
    parts = re.split(r"(?<=[.!?])\s+|\s{2,}", _own_words(body))
    return [subject or ""] + [x for x in parts if x]


def _said(word, cue, subject, body):
    """Some sentence of the email names the event and is not hedged, and it (or the unhedged sentence next to it)
    says something about it: an invitation, a time, a request to do it."""
    sentences = _sentences(subject, body)
    plain = [not HEDGE.search(x) and not NOT_AN_EVENT.search(x) for x in sentences]
    for n, sentence in enumerate(sentences):
        if word.search(sentence) and plain[n]:
            near = " ".join(sentences[i] for i in range(max(0, n - 1), min(len(sentences), n + 2)) if plain[i])
            if cue is None or n == 0 or cue.search(near):
                return True
    return False


def vouch(status, subject, body):
    """interview, assessment and offer stay only if the email's own words support them; otherwise it is just applied."""
    if status == "interview":
        ok = _said(INTERVIEW_WORD, INTERVIEW_CUE, subject, body)
    elif status == "assessment":
        ok = _said(ASSESSMENT_WORD, ASSESSMENT_CUE, subject, body)
    elif status == "offer":
        ok = _said(OFFER_WORD, None, subject, body)
    else:
        return status
    return status if ok else "applied"


async def classify(msg):
    out = await llm_json(
        f"From: {msg['from']}\nSubject: {msg['subject']}\n{msg['body'][:2500]}\n\n"
        "Is this an employer's email about a job application the recipient submitted? Job alerts, newsletters and "
        "security codes are not. status is one of applied, rejected, assessment, interview, offer. "
        'JSON: {"is_application": bool, "company": str, "role": str (empty if not stated), "status": str}')
    verdict = out.get("is_application")
    if not isinstance(verdict, bool) or (verdict and not out.get("company")):
        raise NoVerdict("model could not read this email")
    if not verdict:
        return None
    status = {"rejected": "rejected_by_company"}.get(out.get("status"), out.get("status"))
    if status not in ("applied", "rejected_by_company", "assessment", "interview", "offer"):
        status = "applied"
    status = vouch(status, msg["subject"], msg["body"][:2500])
    return str(out["company"]), str(out.get("role") or ""), status


async def sync(store, user, lookback="1y"):
    """Read new mail into the tracker."""
    skipped = skipped_senders()
    seen = {r["msg_id"] for r in store.rows("SELECT msg_id FROM seen_mail")}
    messages = await asyncio.to_thread(fetch, user, f"{APPLICATION_QUERY} newer_than:{lookback}", seen)
    if messages:
        log.info("Gmail: reading %d application emails", len(messages))

    async def one(msg):
        try:
            sender = (msg["from"] or "").lower()
            mine = user.lower() in sender  # what you wrote yourself is no evidence of a stage
            found = None if mine or any(t in sender for t in skipped) or extract_code(msg["body"]) else await classify(msg)
        except NoVerdict as e:
            # Read again on the next sync, since a lost application could be sent twice, but not forever.
            tries = store.mail_failed(msg["id"])
            if tries < MAX_TRIES:
                log.warning("Gmail: %s, will retry: %s", e, msg["subject"][:80])
                return
            log.warning("Gmail: gave up after %d tries, check this one yourself: %s", tries, msg["subject"][:80])
            found = None
        if found:
            store.add_history(msg["id"], found[0], found[1], found[2], msg["date"], msg["subject"])
        store.db.execute("INSERT OR IGNORE INTO seen_mail VALUES(?)", (msg["id"],))

    # Oldest first, so the latest status wins.
    ordered = messages[::-1]
    for i in range(0, len(ordered), 8):
        await asyncio.gather(*(one(m) for m in ordered[i:i + 8]))

    for msg in await asyncio.to_thread(fetch, user, f"{ALERT_QUERY} newer_than:14d", seen, 100):
        for url, anchor in JOB_LINK.findall(msg["html"]):
            title = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(anchor)).split())
            if 5 < len(title) < 150 and not re.match(r"(view|see|apply|manage)\b", title, re.I):
                url = html.unescape(url).split("?")[0]
                store.add_job({"id": "alert:" + url.lower(), "company": "(see link)", "title": title, "url": url,
                               "apply_url": url, "ats": "alert", "source": "email alert", "posted": msg["date"],
                               "status": "manual", "reason": "walled job board: apply yourself"})
        store.db.execute("INSERT OR IGNORE INTO seen_mail VALUES(?)", (msg["id"],))


def audit(store, user, apply=False):
    """Read the interview, assessment and offer emails already in the tracker again and hold them to today's rules.
    Returns [(msg_id, subject, was, now)] for the ones that change; with apply=True, the tracker is corrected."""
    rows = store.rows("SELECT * FROM history WHERE status IN ('interview','assessment','offer') ORDER BY date")
    by_uid = {r["msg_id"].split(":", 1)[1]: r for r in rows if r["msg_id"].startswith(user + ":")}
    changes = []
    for msg in fetch_uids(user, list(by_uid)):
        row = by_uid[msg["id"].split(":", 1)[1]]
        mine = user.lower() in (msg["from"] or "").lower()
        now = None if mine else vouch(row["status"], msg["subject"], msg["body"][:2500])
        if now != row["status"]:
            changes.append((row["msg_id"], row["company"], msg["subject"][:70], row["status"], now or "removed (you wrote it)"))
            if apply:
                if now is None:
                    store.db.execute("DELETE FROM history WHERE msg_id=?", (row["msg_id"],))
                else:
                    store.db.execute("UPDATE history SET status=? WHERE msg_id=?", (now, row["msg_id"]))
    if apply:
        store.db.commit()
    return changes
