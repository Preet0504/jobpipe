import asyncio, json, logging, os, re, secrets, string, sys, time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import osutil

ROOT = Path(__file__).resolve().parent.parent
CONFIG, DATA = ROOT / "config", ROOT / "data"
SHOTS = DATA / "screenshots"
# The pipeline's own model server: a system-wide Ollama answers one request at a time, this one answers PARALLEL at once.
PARALLEL = 8
OLLAMA = "http://127.0.0.1:11435"
log = logging.getLogger("jobpipe")


def setup_logging():
    DATA.mkdir(exist_ok=True)
    SHOTS.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
        handlers=[logging.StreamHandler(), logging.FileHandler(DATA / "jobpipe.log")])
    logging.getLogger("httpx").setLevel(logging.WARNING)


def load(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text())


def save(path, obj):
    p = Path(path)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(p)


def filters():
    return load(CONFIG / "filters.json")


def profile():
    return load(CONFIG / "profile.json")


def window_seconds(text):
    """'24h' -> 86400, '14d', '2w', '1m'."""
    m = re.fullmatch(r"\s*(\d+)\s*([hdwm])\s*", str(text).lower())
    if not m:
        raise ValueError(f"posted_within must look like 24h, 14d, 2w or 1m, got {text!r}")
    return int(m[1]) * {"h": 3600, "d": 86400, "w": 604800, "m": 2592000}[m[2]]


def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def norm_company(name):
    n = norm(name)
    n = re.sub(r"( (inc|llc|ltd|corp|corporation|company|co|ai|io))+$", "", n)
    return n.replace(" ", "")


def norm_title(title):
    t = re.sub(r"\([^)]*\)", " ", (title or "").lower())
    t = norm(t)
    return " ".join(w for w in t.split() if not re.fullmatch(r"20\d\d|new|grad|graduate|summer|fall|spring", w))


# ---------- the local model ----------

class NoVerdict(Exception):
    """The model gave no usable answer to a yes/no decision. Ask again later."""


_llm_gate = None
LLM_DEFAULT = {"provider": "ollama", "base_url": "", "model": "gpt-oss:20b", "question_model": "", "parallel": PARALLEL}
OPENAI_DEFAULT_URL = "http://127.0.0.1:1234"  # LM Studio; llama.cpp, Jan and vLLM use their own ports
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def settings():
    """How jobpipe runs on this computer: which local model and where it is served, which browser. config/settings.json,
    edited on the page; a profile written before the page existed still supplies its `model` and `question_model`."""
    saved, p = load(CONFIG / "settings.json", {}) or {}, profile() or {}
    llm = {**LLM_DEFAULT, "model": p.get("model") or LLM_DEFAULT["model"], "question_model": p.get("question_model") or "",
           **{k: v for k, v in (saved.get("llm") or {}).items() if k in LLM_DEFAULT}}
    return {"llm": llm, "browser": saved.get("browser") or "auto"}


def local_url(url):
    """Models are only ever reached on this computer: your profile goes into every prompt."""
    try:
        return urlparse(url or "").hostname in LOOPBACK
    except ValueError:
        return False


def llm_base(llm=None):
    llm = llm or settings()["llm"]
    url = (llm["base_url"] or "").rstrip("/")
    if llm["provider"] == "openai":
        return re.sub(r"/v1$", "", url or OPENAI_DEFAULT_URL)
    return url or OLLAMA


def model_name():
    return settings()["llm"]["model"]


def question_model():
    llm = settings()["llm"]
    return llm["question_model"] or llm["model"]


def list_models(llm=None):
    """[{name, gb}] of what the model server has, or raise httpx.HTTPError when it cannot be reached."""
    llm = llm or settings()["llm"]
    base = llm_base(llm)
    if llm["provider"] == "openai":
        data = httpx.get(f"{base}/v1/models", timeout=5).json().get("data") or []
        return [{"name": m["id"], "gb": None} for m in data if m.get("id")]
    bases = [base] + ([] if llm["base_url"] else ["http://127.0.0.1:11434"])  # jobpipe's own server, else the usual one
    for n, b in enumerate(bases):
        try:
            tags = httpx.get(f"{b}/api/tags", timeout=3).json()["models"]
            return [{"name": m["name"], "gb": round(m.get("size", 0) / 2**30, 1) or None} for m in tags]
        except (httpx.HTTPError, ValueError, KeyError):
            if n == len(bases) - 1:
                raise
    return []


def model_size_gb(name=None):
    """What the chosen model weighs, when the server says; None otherwise."""
    try:
        name = name or model_name()
        return next((m["gb"] for m in list_models() if m["name"] == name), None)
    except (httpx.HTTPError, ValueError, KeyError):
        return None


def ensure_llm():
    llm = settings()["llm"]
    if llm["provider"] == "ollama" and not llm["base_url"]:
        try:
            httpx.get(f"{OLLAMA}/api/tags", timeout=3).json()
        except httpx.HTTPError:
            exe = osutil.ollama_exe()
            if not exe:
                sys.exit("Ollama is not installed. " + osutil.ollama_hint())
            osutil.spawn([exe, "serve"], env={**os.environ, "OLLAMA_NUM_PARALLEL": str(llm["parallel"]),
                                              "OLLAMA_HOST": OLLAMA.removeprefix("http://")})
            for _ in range(30):
                time.sleep(1)
                try:
                    httpx.get(f"{OLLAMA}/api/tags", timeout=3).json()
                    break
                except httpx.HTTPError:
                    continue
            else:
                sys.exit("Could not start Ollama")
    if not local_url(llm_base(llm)):
        sys.exit(f"The model server must be on this computer (127.0.0.1 or localhost), not {llm_base(llm)}.")
    try:
        have = {m["name"] for m in list_models(llm)}
    except (httpx.HTTPError, ValueError, KeyError):
        sys.exit(f"Cannot reach your model server at {llm_base(llm)}. Start it, or change it under Profile → Models.")
    for name in {llm["model"], llm["question_model"] or llm["model"]}:
        if have and name not in have:
            sys.exit(f"The model {name} is not available on {llm_base(llm)}. Pick one you have under Profile → Models"
                     + (f", or download it: ollama pull {name}" if llm["provider"] == "ollama" else "."))


def _request(llm, name, system, prompt, think="low"):
    """(url, body, how to read the reply) for the chosen kind of server."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    if llm["provider"] == "openai":  # LM Studio, llama.cpp, vLLM, Jan: anything that speaks the common chat format
        return (f"{llm_base(llm)}/v1/chat/completions",
                {"model": name, "messages": messages, "temperature": 0.2, "stream": False},
                lambda r: r["choices"][0]["message"]["content"])
    gpt_oss = name.startswith("gpt-oss")
    return (f"{llm_base(llm)}/api/chat",
            {"model": name, "stream": False, "think": think if gpt_oss else False,
             **({"format": "json"} if gpt_oss else {}),  # other builds (qwen3.5) refuse it: the JSON is cut out below
             "options": {"num_ctx": 8192, "temperature": 0.2}, "messages": messages},
            lambda r: r["message"]["content"])


def json_in(text):
    """The first JSON object in a model's reply (some models think aloud first)."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    out = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if not isinstance(out, dict):
        raise ValueError("not an object")
    return out


async def llm_json(prompt, system="Reply with one JSON object only.", tries=2, think="low", model=None):
    global _llm_gate
    llm = settings()["llm"]
    _llm_gate = _llm_gate or asyncio.Semaphore(max(1, int(llm["parallel"] or PARALLEL)))
    url, body, read = _request(llm, model or llm["model"], system, prompt, think)
    async with _llm_gate, httpx.AsyncClient(timeout=600) as client:
        for _ in range(tries):
            r = await client.post(url, json=body)
            r.raise_for_status()
            try:
                return json_in(read(r.json()))
            except (ValueError, KeyError, IndexError):
                pass
    return {}


def try_model(llm, name):
    """Ask a model one small question. {ok, seconds, error}: what the page's 'Test' button shows."""
    started = time.time()
    try:
        url, body, read = _request(llm, name, "Reply with one JSON object only.", 'Reply with {"ok": true}', "low")
        r = httpx.post(url, json=body, timeout=180)
        r.raise_for_status()
        json_in(read(r.json()))
        return {"ok": True, "seconds": round(time.time() - started, 1)}
    except httpx.HTTPStatusError as e:
        return {"ok": False, "error": f"the server answered {e.response.status_code}: " + (e.response.text or "")[:160]}
    except httpx.HTTPError as e:
        return {"ok": False, "error": f"could not reach {llm_base(llm)} ({type(e).__name__})"}
    except (ValueError, KeyError, IndexError):
        return {"ok": False, "error": "it answered, but not in a form jobpipe can read. Try another model."}


# ---------- saved passwords ----------

def keychain_get(service, account):
    return osutil.secret_get(service, account)


def keychain_prompt(service, account):
    osutil.secret_prompt(service, account)


def site_password(account):
    """One generated password per job-site account, kept in the system's password store."""
    pw = osutil.secret_get("jobpipe-sites", account)
    if not pw:
        chars = string.ascii_letters + string.digits
        pw = "".join(secrets.choice(chars) for _ in range(16)) + "a7Z"
        osutil.secret_set("jobpipe-sites", account, pw)
    return pw
