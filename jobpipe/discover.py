"""Stage 1: find jobs from public new-grad lists and company job boards (no logins, no scraping of walled sites)."""
import asyncio, datetime as dt, html, re, time

import httpx

from .common import log, norm, window_seconds

LISTS = {
    "new_grad": "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "internship": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
}
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def parse_url(url):
    """(ats, board, external_id) or ('other', '', url)."""
    m = re.search(r"(?:boards|job-boards)\.greenhouse\.io/embed/job_app\?(?=.*?for=([\w-]+))(?=.*?token=(\d+))", url)
    if m:
        return "greenhouse", m[1].lower(), m[2]
    m = re.search(r"(?:boards|job-boards)\.greenhouse\.io/([\w-]+)/jobs/(\d+)", url)
    if m:
        return "greenhouse", m[1].lower(), m[2]
    m = re.search(rf"jobs\.lever\.co/([^/?#]+)/({UUID})", url)
    if m:
        return "lever", m[1], m[2]
    m = re.search(rf"jobs\.ashbyhq\.com/([^/?#]+)/({UUID})", url)
    if m:
        return "ashby", m[1], m[2]
    m = re.search(r"apply\.workable\.com/(?:api/v\d/accounts/)?([\w-]+)/(?:jobs|j)/([0-9A-Fa-f]{8,12})\b", url)
    if m:
        return "workable", m[1].lower(), m[2].upper()
    m = re.search(r"jobs\.smartrecruiters\.com/(?:oneclick-ui/company/)?([\w-]+)/(?:publication/)?(\d{9,})", url)
    if m:
        return "smartrecruiters", m[1], m[2]
    m = re.search(r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)(/job/[^?#]+?)(?:/apply.*)?/?(?:[?#].*)?$", url)
    if m:
        return "workday", f"{m[1]}.{m[2]}/{m[3]}", m[4]
    return "other", "", url.split("?utm")[0]


def apply_url(ats, board, ext, url):
    if ats == "greenhouse":
        return f"https://job-boards.greenhouse.io/embed/job_app?for={board}&token={ext}"
    if ats == "lever":
        return f"https://jobs.lever.co/{board}/{ext}/apply"
    if ats == "ashby":
        return f"https://jobs.ashbyhq.com/{board}/{ext}/application"
    if ats == "workable":
        return f"https://apply.workable.com/{board}/j/{ext}/apply/"
    if ats == "smartrecruiters":
        return f"https://jobs.smartrecruiters.com/{board}/{ext}?oga=true"
    return url


# ---------- cheap filters, applied before anything is fetched or sent to the model ----------

def job_type(title):
    return "internship" if re.search(r"\b(intern|interns|internship|co-?op)\b", title, re.I) else "new_grad"


def title_ok(title, f, curated=False):
    t = f" {norm(title)} "
    if _foreign_title(title, f.get("country")):
        return False
    if job_type(title) not in f["job_types"]:
        return False
    if any(f" {norm(k)} " in t for k in f["exclude_title_keywords"]):
        return False
    years = re.findall(r"\b20[2-3]\d\b", title)
    if years and str(f["graduation_year"]) not in years:
        return False
    return curated or not f["role_keywords"] or any(f" {norm(k)} " in t for k in f["role_keywords"])  # no words: the model judges every title


US = re.compile(r"\b(united states|usa|u\.s\.|remote - us|us remote)\b|"
                r"(?-i:,\s*(A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])\b)|"
                r"\b(san francisco|south sf|sf|bay area|new york|nyc|brooklyn|seattle|chicago|austin|boston|los angeles|palo alto|"
                r"menlo park|mountain view|san mateo|sunnyvale|santa clara|denver|atlanta|houston)\b|(?-i:\bUS\b)|\bUS-[A-Z]{2}\b|"
                r"\b(alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|"
                r"iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|"
                r"nevada|new hampshire|new jersey|new mexico|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|"
                r"south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|wisconsin|wyoming)\b", re.I)
ANYWHERE = re.compile(r"\b(remote|hybrid|distributed|on-?site|flexible|anywhere|north america|multiple locations|headquarters)\b", re.I)
ABROAD = re.compile(r"\b(india|canada|united kingdom|uk|england|london|germany|berlin|france|paris|ireland|dublin|poland|singapore|japan|tokyo|china|australia|brazil|mexico|israel|netherlands|amsterdam|spain|toronto|vancouver|bangalore|bengaluru|korea|taiwan|emea|apac|latam|europe|philippines|romania|portugal|switzerland|sweden|brussels|belgium|colombia|bogota|argentina|chile|costa rica|vietnam|indonesia|malaysia|dubai|uae|hong kong|italy|denmark|norway|finland|austria|czech|hungary|estonia|lithuania|serbia|ukraine|turkey|egypt|nigeria|kenya|south africa|new zealand|scotland|edinburgh|bristol|munich|sydney|melbourne|tel aviv|warsaw|madrid|lisbon|stockholm|zurich|hyderabad|pune|mumbai|delhi|gurgaon|chennai|shanghai|beijing|seoul|montreal|ottawa|mexico city|sao paulo|wroclaw|krakow|auckland|nz|beirut|lebanon|belo horizonte|bra|bucharest|chandigarh|hanoi|ho chi minh|porto|manila|oman|muscat|vilnius|zagreb|ontario|british columbia|alberta|bulgaria|czechia|greece|latvia|croatia|slovakia|slovenia|luxembourg|iceland|peru|uruguay|pakistan|bangladesh|sri lanka|thailand|saudi|quebec|québec|montréal)\b", re.I)


# Places that name a country other than the US, for the Country setting. The US keeps its own, much longer, list above.
COUNTRY_NAMES = {"US": "the United States", "IN": "India", "GB": "the United Kingdom", "CA": "Canada", "AU": "Australia", "DE": "Germany",
                 "FR": "France", "IE": "Ireland", "NL": "the Netherlands", "SG": "Singapore", "AE": "the United Arab Emirates"}
PLACES = {
    "IN": "india|bangalore|bengaluru|hyderabad|pune|mumbai|navi mumbai|delhi|new delhi|gurgaon|gurugram|noida|chennai|kolkata|ahmedabad|kochi|jaipur|"
          "chandigarh|indore|thiruvananthapuram|trivandrum|coimbatore|nagpur|bhubaneswar|lucknow|vadodara|surat|mysore|mysuru",
    "GB": "united kingdom|uk|great britain|england|scotland|wales|northern ireland|london|manchester|edinburgh|bristol|birmingham|leeds|glasgow|cambridge|oxford|cardiff|belfast",
    "CA": "canada|toronto|vancouver|montreal|montréal|ottawa|calgary|waterloo|edmonton|ontario|british columbia|alberta|quebec|québec",
    "AU": "australia|sydney|melbourne|brisbane|perth|canberra|adelaide",
    "DE": "germany|deutschland|berlin|munich|münchen|hamburg|frankfurt|cologne|köln|stuttgart|düsseldorf",
    "FR": "france|paris|lyon|toulouse|marseille|nice",
    "IE": "ireland|dublin|cork|galway|limerick",
    "NL": "netherlands|the netherlands|amsterdam|rotterdam|utrecht|eindhoven|the hague",
    "SG": "singapore",
    "AE": "united arab emirates|uae|dubai|abu dhabi",
}
_home = {}


def home(country):
    """The pattern for the places of this country, or None when jobpipe does not know it (then nothing is filtered)."""
    code = (country or "").upper()
    if code == "US":
        return US
    if code in PLACES and code not in _home:
        _home[code] = re.compile(r"\b(" + PLACES[code] + r")\b", re.I)
    return _home.get(code)


def _foreign(part, country):
    """A place in this text that is outside the wanted country."""
    h = home(country)
    if (country or "").upper() == "US":
        return bool(ABROAD.search(part))
    return bool((US.search(part) or ABROAD.search(part)) and not h.search(part))


def _foreign_title(title, country):
    h = home(country)
    if h is None:
        return False
    return _foreign(title, country) and not (country.upper() == "US" and US.search(title))


def location_ok(location, f):
    h = home(f.get("country"))
    if h is None or not location:
        return True
    if not f.get("remote_ok", True) and re.fullmatch(r"\s*remote.*", location, re.I):
        return False
    # Any foreign place in the list means a place in your country must be named too (and "Bangalore, IN" is not Indiana).
    country = f["country"]
    parts = [part for part in location.split(";") if part.strip()]
    if not any(_foreign(part, country) for part in parts):
        return True
    return any(h.search(part) and not _foreign(part, country) for part in parts)


def location_unclear(location, country="US"):
    """A place that names neither your country nor anywhere we know abroad ("Carlsbad", "Porto Alegre"): ask the model."""
    h = home(country)
    parts = [part for part in (location or "").split(";") if part.strip()]
    return bool(parts) and h is not None and not any(
        h.search(part) or US.search(part) or ANYWHERE.search(part) or ABROAD.search(part) for part in parts)


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(s or "")))).strip()


def iso_ts(s):
    try:
        return dt.datetime.fromisoformat((s or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


# ---------- sources ----------

class Unavailable(Exception):
    """Temporary failure. The job stays queued; it must not be mistaken for a removed posting."""


async def _get(client, url):
    """JSON body, or None only when the server says the thing does not exist."""
    problem = ""
    for attempt in range(4):
        try:
            r = await client.get(url)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (404, 410):
                return None
            problem = f"HTTP {r.status_code}"
        except (httpx.HTTPError, ValueError) as e:
            problem = type(e).__name__
        await asyncio.sleep(2 ** attempt)
    raise Unavailable(f"{problem} from {url}")


def _job(company, title, location, url, source, posted, **extra):
    ats, board, ext = parse_url(url)
    return {"id": f"{ats}:{board}:{ext}".lower(), "company": company, "title": title.strip(), "location": location,
            "url": url, "apply_url": apply_url(ats, board, ext, url), "ats": ats, "board": board, "ext_id": ext,
            "source": source, "posted": posted, **extra}


async def from_lists(client, f, cutoff):
    jobs, boards = [], {}
    for kind, url in LISTS.items():
        try:
            data = await _get(client, url) or []
        except Unavailable as e:
            log.warning("could not load the %s list: %s", kind, e)
            data = []
        for x in data:
            ats, board, _ = parse_url(x.get("url", ""))
            if ats in ("greenhouse", "lever", "ashby"):
                boards[(ats, board)] = x["company_name"]
            if kind not in f["job_types"] or not (x.get("active") and x.get("is_visible", True)):
                continue
            if x.get("date_posted", 0) < cutoff:
                continue
            terms = x.get("terms")
            if kind == "internship" and terms and terms != ["N/A"] and not set(terms) & set(f["internship_terms"]):
                continue
            spons = x.get("sponsorship", "")
            if f["sponsorship"]["exclude_no_sponsorship"] and spons == "Does Not Offer Sponsorship":
                continue
            if f["sponsorship"]["exclude_citizenship_or_clearance"] and spons == "U.S. Citizenship is Required":
                continue
            loc = "; ".join(x.get("locations", []))
            title = x["title"] if job_type(x["title"]) == kind or kind == "new_grad" else f"{x['title']} (Intern)"
            if title_ok(title, f, curated=True) and location_ok(loc, f):
                jobs.append(_job(x["company_name"], title, loc, x["url"], "simplify", x["date_posted"],
                                 sponsorship=spons))
    return jobs, boards


async def scan_board(client, gate, ats, slug, name, f, cutoff):
    async with gate:
        if ats == "greenhouse":
            data = await _get(client, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs") or {}
            found = [(j["title"], (j.get("location") or {}).get("name", ""),
                      f"https://job-boards.greenhouse.io/{slug}/jobs/{j['id']}",
                      iso_ts(j.get("first_published") or j.get("updated_at")), {}) for j in data.get("jobs", [])]
        elif ats == "lever":
            data = await _get(client, f"https://api.lever.co/v0/postings/{slug}?mode=json") or []
            found = [(j["text"], "; ".join(j.get("categories", {}).get("allLocations") or
                                           [j.get("categories", {}).get("location") or ""]),
                      j["hostedUrl"], j.get("createdAt", 0) / 1000, lever_details(j)) for j in data]
        else:
            data = await _get(client, f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true") or {}
            found = [(j["title"], "; ".join([j.get("location") or ""] +
                                            [s.get("location", "") for s in j.get("secondaryLocations") or []]),
                      j["jobUrl"], iso_ts(j.get("publishedAt")), ashby_details(j))
                     for j in data.get("jobs", []) if j.get("isListed", True)]
    return [_job(name, title, loc, url, "board", posted, **extra) for title, loc, url, posted, extra in found
            if posted >= cutoff and title_ok(title, f) and location_ok(loc, f)]


def lever_details(j):
    text = " ".join([j.get("descriptionPlain", "")] +
                    [f"{x.get('text', '')} {strip_html(x.get('content', ''))}" for x in j.get("lists", [])] +
                    [j.get("additionalPlain", "")])
    pay = j.get("salaryRange") or {}
    hourly = "hour" in str(pay.get("interval", ""))
    scale = 2080 if hourly else 1
    return {"description": text, "salary_min": (pay.get("min") or 0) * scale or None,
            "salary_max": (pay.get("max") or 0) * scale or None}


def ashby_details(j):
    out = {"description": j.get("descriptionPlain") or strip_html(j.get("descriptionHtml"))}
    for c in (j.get("compensation") or {}).get("summaryComponents") or []:
        if c.get("compensationType") == "Salary" and c.get("currencyCode") == "USD":
            scale = 2080 if "HOUR" in c.get("interval", "") else 1
            out["salary_min"] = (c.get("minValue") or 0) * scale or None
            out["salary_max"] = (c.get("maxValue") or 0) * scale or None
    return out


async def fetch_details(client, job, cache):
    """Description and pay for one job. None means the posting is gone."""
    ats, board, ext = job["ats"], job["board"], job["ext_id"]
    if ats == "greenhouse":
        d = await _get(client, f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{ext}")
        return {"description": strip_html(d.get("content"))} if d else None
    if ats == "lever":
        d = await _get(client, f"https://api.lever.co/v0/postings/{board}/{ext}")
        return lever_details(d) if d else None
    if ats == "ashby":
        if board not in cache:
            cache[board] = asyncio.ensure_future(
                _get(client, f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"))
        d = await cache[board] or {}
        return next((ashby_details(j) for j in d.get("jobs", []) if j["jobUrl"].lower().endswith(ext.lower())), None)
    if ats == "workable":
        d = await _get(client, f"https://apply.workable.com/api/v2/accounts/{board}/jobs/{ext}")
        if not d or d.get("state") not in (None, "published"):
            return None
        return {"description": strip_html(" ".join(d.get(k) or "" for k in ("description", "requirements", "benefits")))}
    if ats == "smartrecruiters":
        d = await _get(client, f"https://api.smartrecruiters.com/v1/companies/{board}/postings/{ext}")
        if not d or d.get("active") is False:
            return None
        sections = ((d.get("jobAd") or {}).get("sections") or {}).values()
        return {"description": strip_html(" ".join((s or {}).get("text") or "" for s in sections))}
    if ats == "workday":
        tenant_wd, site = board.split("/", 1)
        d = await _get(client, f"https://{tenant_wd}.myworkdayjobs.com/wday/cxs/{tenant_wd.split('.')[0]}/{site}{ext}")
        return {"description": strip_html(d["jobPostingInfo"].get("jobDescription"))} if d else None
    return {"description": ""}


async def discover(f):
    cutoff = time.time() - window_seconds(f["posted_within"])
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 limits=httpx.Limits(max_connections=30)) as client:
        jobs, boards = await from_lists(client, f, cutoff)
        log.info("lists: %d jobs in window, %d company boards known", len(jobs), len(boards))
        for ats, slugs in f.get("extra_boards", {}).items():
            for slug in slugs:
                boards.setdefault((ats, slug), slug)
        if f.get("scan_company_boards"):
            gate = asyncio.Semaphore(10)  # Greenhouse answers 429 when pushed harder
            results = await asyncio.gather(*(scan_board(client, gate, a, s, n, f, cutoff)
                                             for (a, s), n in boards.items()), return_exceptions=True)
            for r in results:
                if isinstance(r, list):
                    jobs += r
            errors = [r for r in results if not isinstance(r, list)]
            if errors:
                log.warning("%d of %d company boards failed to load, e.g. %r", len(errors), len(results), errors[0])
    unique = {}
    for j in jobs:
        if j["company"].lower() not in {c.lower() for c in f["exclude_companies"]}:
            unique.setdefault(j["id"], j)
    log.info("discovered %d unique jobs", len(unique))
    return list(unique.values())
