"""Progress events: what each worker is doing right now, one JSON line each in data/events.jsonl.

The pipeline only writes them. The UI (./run.sh ui) follows the file, so a run in one terminal can be watched from
a page in the browser. Nothing here can stop an application: a failed write is ignored.
"""
import json, time

from .common import DATA

FILE = DATA / "events.jsonl"
# The steps a worker passes through, in order. The UI draws one dot for each.
PHASES = ["opening form", "attaching resume", "answering questions", "submitting", "confirming"]


def reset():
    """A new run starts with an empty list. Its first line is a marker, so a page following the file knows a new run began."""
    try:
        FILE.write_text(json.dumps({"t": round(time.time(), 3), "kind": "reset"}) + "\n")
    except OSError:
        pass


def emit(kind, job=None, **data):
    """kind: start (a worker took a job), step, attention (needs you), done (final status)."""
    event = {"t": round(time.time(), 2), "kind": kind, **data}
    if job:
        event["job"] = {k: job.get(k) for k in ("id", "company", "title", "ats", "apply_url", "url")}
    try:
        with open(FILE, "a") as fh:
            fh.write(json.dumps(event) + "\n")
    except OSError:
        pass
