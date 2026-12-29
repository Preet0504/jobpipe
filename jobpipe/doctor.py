"""Is this computer ready to run jobpipe? Each check says what is wrong in plain words and the one thing to do.
`go` is the page of the web UI where it can be fixed."""
import json

import httpx

from . import mail, osutil
from .common import CONFIG, ROOT, list_models, llm_base, settings


def _check(name, ok, detail, fix="", go=""):
    return {"name": name, "ok": bool(ok), "detail": detail, "fix": "" if ok else fix, "go": "" if ok else go}


def checks():
    out, p = [], None
    try:
        p = json.loads((CONFIG / "profile.json").read_text())
    except (OSError, ValueError):
        pass
    out.append(_check("Your profile", p, "Your profile is saved" if p else "You have not filled in your profile yet",
                      "Fill in who you are: name, email, education and resumes.", "profile/about"))
    if p:
        out.append(_check("Profile reviewed", p.get("confirmed"), "You confirmed your answers" if p.get("confirmed") else
                          "Your answers are not confirmed yet, so jobpipe will only do practice runs",
                          "Read your work authorization, start dates and saved answers, then press “Confirm” on the Profile page.", "profile/about"))
        missing = [r.get("path", "?") for r in (p.get("resumes") or {}).values() if not (ROOT / r.get("path", "")).is_file()]
        have = len(p.get("resumes") or {})
        out.append(_check("Resumes", have and not missing, f"{have} resume file{'s' if have != 1 else ''} found" if have and not missing else
                          ("No resumes added yet" if not have else "Missing: " + ", ".join(missing)),
                          "Upload your resume as a PDF.", "profile/resumes"))
    llm = settings()["llm"]
    wanted = {llm["model"], llm["question_model"] or llm["model"]}
    try:
        have = {m["name"] for m in list_models(llm)}
        running = True
    except (httpx.HTTPError, ValueError, KeyError):
        have, running = set(), False
    own = llm["provider"] == "ollama" and not llm["base_url"]
    installed = bool(osutil.ollama_exe())
    if own and not running:  # jobpipe starts Ollama itself when it is installed
        out.append(_check("Local model server", installed, "Ollama is installed; jobpipe starts it for you" if installed else "No model server found",
                          osutil.ollama_hint(), "profile/models"))
    else:
        out.append(_check("Local model server", running, f"Running at {llm_base(llm)}" if running else f"Nothing answers at {llm_base(llm)}",
                          "Start your model server, or change its address.", "profile/models"))
    absent = sorted(wanted - have)
    if running:
        out.append(_check("Models", not absent, f"Using {llm['model']}" if not absent else "Not available: " + ", ".join(absent),
                          "Pick a model you have." + (" Or download one: " + " && ".join(f"ollama pull {m}" for m in absent) if llm["provider"] == "ollama" else ""),
                          "profile/models"))
    channel = osutil.browser_channel(settings()["browser"])
    shown = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}.get(channel)
    out.append(_check("Browser", channel, f"{shown} will be used" if shown else "Chrome or Edge not found",
                      "Install Google Chrome (or Microsoft Edge). Without one jobpipe needs Playwright's own browser: run  uv run playwright install chromium",
                      "profile/accounts"))
    email = ((p or {}).get("contact") or {}).get("email")
    if email:  # asks the system whether it is saved; the password itself is not read, so there is no prompt
        found = osutil.secret_exists(mail.SERVICE, email)
        out.append(_check("Gmail", found, f"Connected as {email}" if found else f"Not connected for {email}",
                          "Connect Gmail with an app password.", "profile/accounts"))
    return out


def report():
    rows = checks()
    for r in rows:
        print(("  ✓ " if r["ok"] else "  ✗ ") + f"{r['name']}: {r['detail']}")
        if r["fix"]:
            print(f"      → {r['fix']}")
    bad = [r for r in rows if not r["ok"]]
    print("\nReady." if not bad else f"\n{len(bad)} thing{'s' if len(bad) > 1 else ''} to fix before the first run. "
          "Run  jobpipe ui  and open the Profile page, or fix them in the files.")
    return not bad
