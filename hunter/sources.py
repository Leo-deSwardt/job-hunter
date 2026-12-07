"""Job sources. Each region in Settings lists the sources it uses:

  adzuna:<cc>   Adzuna country search (key needed; new keys get 25 test
                calls, then a paid plan). One call per country per search,
                and Job Hunter caps the calls per day.
  reed          Reed.co.uk, UK jobs (free key from reed.co.uk/developers)
  arbeitnow     Arbeitnow, Europe (mostly Germany), no key
  arbeitnow_uk  Arbeitnow UK, no key
  remotive      Remotive remote jobs, no key. Fetched at most every 12 hours
  jobicy        Jobicy remote jobs, no key. Polled at most once an hour

More sources (Google Jobs, Careerjet, Jooble, company career pages,
Himalayas, Remote OK, We Work Remotely) live in feeds.py, and job alert
emails are read in alerts.py.

Every listing keeps its original link and shows which site it came from,
as Remotive and Jobicy ask.
"""
import base64
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from . import tax

ADZUNA_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"
REMOTIVE_URL = "https://remotive.com/api/remote-jobs"
REED_URL = "https://www.reed.co.uk/api/1.0/search"
ARBEITNOW_URLS = {"arbeitnow": "https://www.arbeitnow.com/api/job-board-api",
                  "arbeitnow_uk": "https://www.arbeitnow.co.uk/api/job-board-api"}
JOBICY_URL = "https://jobicy.com/api/v2/remote-jobs"
USER_AGENT = "JobHunter/1.0 (personal job search tool)"
KEYLESS_SOURCES = ("remotive", "jobicy", "arbeitnow", "arbeitnow_uk")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")


def http_json(url, params=None, timeout=30, basic_user=None):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if basic_user:
        token = base64.b64encode(f"{basic_user}:".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_spec(spec):
    """'za' or 'adzuna:za' -> ('adzuna', 'za'); 'reed' -> ('reed', None)."""
    spec = (spec or "").strip().lower()
    if ":" in spec:
        kind, arg = spec.split(":", 1)
        return kind, arg
    if len(spec) == 2:
        return "adzuna", spec  # older settings listed bare Adzuna country codes
    return spec, None


def _iso_from_ts(ts):
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _iso_from_dmy(text):
    try:
        return datetime.strptime(text, "%d/%m/%Y").replace(tzinfo=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def annualize(amount, period):
    if not amount:
        return None
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return None
    factor = {"yearly": 1, "annual": 1, "year": 1, "monthly": 12, "month": 12, "weekly": 52,
              "week": 52, "daily": 230, "day": 230, "hourly": 1840, "hour": 1840}.get((period or "yearly").lower(), 1)
    return amount * factor


def clean_text(text):
    text = html.unescape(TAG_RE.sub(" ", text or ""))
    return SPACE_RE.sub(" ", text).strip()


def find_email(text):
    for m in EMAIL_RE.findall(text or ""):
        low = m.lower()
        if not low.endswith((".png", ".jpg", ".gif")) and "noreply" not in low and "no-reply" not in low:
            return m
    return None


# Words too common to search on by themselves ("engineer" alone would bring
# back every civil and sales engineer). They still count in the ranking.
GENERIC_WORDS = {"engineer", "engineering", "learning", "machine", "computer", "vision", "developer",
                 "junior", "graduate", "level", "entry", "and", "of", "the", "for", "systems", "technician",
                 "control", "artificial", "intelligence"}


def keyword_hit(keyword, text):
    """Whole-word match, so 'ai' does not match 'maintain'."""
    return re.search(r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])", text) is not None


SENIOR_PENALTY = 6  # a graduate rarely gets a senior role, so these sink out of the list


def excluded(title, search):
    """True when the title has a word you never want to see (Settings)."""
    t = (title or "").lower()
    return any(keyword_hit(w.lower().strip(), t) for w in search.get("exclude_words", []) if w.strip())


def company_blocked(company, search):
    c = (company or "").lower().strip()
    return any(c == b.lower().strip() or (len(b.strip()) > 3 and b.lower().strip() in c)
               for b in search.get("exclude_companies", []) if b.strip())


LANDING_RE = re.compile(r"redirected to\s*<[^>]*>\s*([^<]+?)\s*<", re.I)
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def parse_landing(html):
    """Adzuna's link page says 'You are now being redirected to <b>Site</b>'."""
    m = LANDING_RE.search(html or "")
    return m.group(1).strip() if m else None


def landing_site(url, timeout=15):
    """Which site an Adzuna link sends you to, or None if it can't be told.
    Only reads the short link page Adzuna shows before it redirects."""
    if not url or "adzuna." not in url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final = resp.geturl()
            html = resp.read(60_000).decode("utf-8", "replace")
    except Exception:
        return None
    name = parse_landing(html)
    if name:
        return name
    host = urllib.parse.urlparse(final).netloc.lower()
    if host and "adzuna." not in host:
        return host.removeprefix("www.")
    return None


def redirect_blocked(site, search):
    s = (site or "").lower()
    return bool(s) and any(b.lower().strip() in s for b in search.get("blocked_redirects", []) if b.strip())


# ---------- will an application go through? ----------

CLOSED_PHRASES = ["no longer available", "no longer accepting applications", "this job has expired",
                  "job has expired", "vacancy has expired", "advert has expired", "listing has expired",
                  "position has been filled", "this job is closed", "job is no longer", "applications have closed",
                  "this job is no longer", "job posting has expired", "no longer open"]
# Sites that block automatic checks. Applying there is normal, so they count as fine.
TRUSTED_HOSTS = ["linkedin.com", "indeed.com", "pnet.co.za", "careerjunction.co.za", "careers24.com",
                 "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com",
                 "myworkdayjobs.com", "successfactors", "offerzen.com", "himalayas.app", "remoteok.com",
                 "weworkremotely.com", "reed.co.uk"]


def _host(url):
    return urllib.parse.urlparse(url or "").netloc.lower().removeprefix("www.")


def check_link(url, search, timeout=15):
    """Look at where a job link really ends up before you apply.
    Returns {"ok": True/False/None, "site": name, "reason": text}. ok is None
    when it couldn't be checked."""
    if not url:
        return {"ok": None, "site": "", "reason": "This listing has no link to check."}
    host = _host(url)
    if any(t in host for t in ("linkedin.com",)):
        # LinkedIn doesn't allow automatic page reads, and applying there works
        return {"ok": True, "site": "LinkedIn", "reason": "Applies on LinkedIn."}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,*/*",
                                                   "Accept-Language": "en-ZA,en;q=0.9"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final = resp.geturl()
            page = resp.read(150_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return {"ok": False, "site": host, "reason": "The advert has been taken down (the page is gone)."}
        if any(t in host for t in TRUSTED_HOSTS):
            return {"ok": True, "site": host, "reason": f"Applies on {host}."}
        return {"ok": None, "site": host, "reason": f"Couldn't check the link (error {exc.code})."}
    except Exception:
        return {"ok": None, "site": host, "reason": "Couldn't reach the site to check the link."}
    named = parse_landing(page)  # Adzuna's "redirected to <b>Site</b>" page
    final_host = _host(final)
    site = named or final_host or host
    if redirect_blocked(site, search) or redirect_blocked(final_host, search) or "jobleads." in final_host:
        return {"ok": False, "site": site,
                "reason": f"This advert sends you to {site}, a paid job site. Applying there needs a paid "
                          "subscription and won't reach the employer."}
    text = clean_text(page).lower()
    if any(p in text for p in CLOSED_PHRASES):
        return {"ok": False, "site": site, "reason": f"The advert on {site} says the job is closed."}
    return {"ok": True, "site": site, "reason": f"Goes to {site}."}


def min_score(search):
    return float(search.get("min_relevance", 2))


def relevance(title, description, search):
    """Score how well a job matches the search phrases. Title matches count
    most; junior roles get a boost, senior roles a penalty. A job with no
    search word, or with an excluded word in its title, scores 0."""
    if excluded(title, search):
        return 0.0
    t = (title or "").lower()
    d = (description or "").lower()
    score = 0.0
    for kw in search.get("keywords", []):
        k = kw.lower().strip()
        if not k:
            continue
        if keyword_hit(k, t):
            score += 3
        elif keyword_hit(k, d):
            score += 1
    if score == 0:
        return 0.0
    if any(w in t or w in d[:400] for w in search.get("junior_words", [])):
        score += 2
    if any(keyword_hit(w.lower().strip(), t) for w in search.get("senior_words", []) if w.strip()):
        score -= SENIOR_PENALTY
    return score


def adzuna_terms(keywords):
    """Adzuna's what_or matches ANY word, so send single distinctive words."""
    words = []
    for kw in keywords:
        for w in kw.lower().split():
            if len(w) > 1 and w not in words and w not in GENERIC_WORDS:
                words.append(w)
    return " ".join(words)


def parse_adzuna(data, country, region, search, min_relevance=None):
    jobs = []
    for r in data.get("results", []):
        title = clean_text(r.get("title"))
        desc = clean_text(r.get("description"))
        score = relevance(title, desc, search)
        if score < (min_score(search) if min_relevance is None else min_relevance):
            continue
        smin = r.get("salary_min")
        smax = r.get("salary_max")
        net_min, net_max, note = tax.estimate(country, smin, smax)
        jobs.append({
            "id": f"adzuna:{r.get('id')}",
            "source": "Adzuna",
            "region": region,
            "country": country,
            "title": title,
            "company": clean_text((r.get("company") or {}).get("display_name")) or "Unknown company",
            "location": clean_text((r.get("location") or {}).get("display_name")),
            "url": r.get("redirect_url"),
            "description": desc,
            "salary_min": smin,
            "salary_max": smax,
            "salary_text": "",
            "currency": tax.currency_for(country),
            "salary_predicted": 1 if str(r.get("salary_is_predicted")) == "1" else 0,
            "net_min": net_min,
            "net_max": net_max,
            "tax_note": note,
            "relevance": score,
            "contact_email": find_email(desc),
            "created": r.get("created"),
            "latitude": r.get("latitude"),
            "longitude": r.get("longitude"),
        })
    return jobs


def fetch_adzuna(country, region, search, app_id, app_key, where=None, distance_km=None, must_have=None):
    """One Adzuna search. `where` and `distance_km` limit it to an area;
    `must_have` adds words every result must contain (e.g. "remote")."""
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "what_or": adzuna_terms(search.get("keywords", [])),
        "max_days_old": search.get("max_days_old", 14),
        "results_per_page": search.get("results_per_country", 50),
        "sort_by": "relevance",
        "content-type": "application/json",
    }
    if where:
        params["where"] = where
        if distance_km:
            params["distance"] = int(distance_km)
    if must_have:
        params["what_and"] = must_have
    data = http_json(ADZUNA_URL.format(country=country), params)
    return parse_adzuna(data, country, region, search)


def parse_remotive(data, region, search, min_relevance=None):
    jobs = []
    for r in data.get("jobs", []):
        title = clean_text(r.get("title"))
        desc = clean_text(r.get("description"))
        score = relevance(title, desc, search)
        if score < (min_score(search) if min_relevance is None else min_relevance):
            continue
        jobs.append({
            "id": f"remotive:{r.get('id')}",
            "source": "Remotive",
            "region": region,
            "country": "remote",
            "title": title,
            "company": clean_text(r.get("company_name")) or "Unknown company",
            "location": "Remote: " + (clean_text(r.get("candidate_required_location")) or "anywhere"),
            "url": r.get("url"),
            "description": desc[:4000],
            "salary_min": None,
            "salary_max": None,
            "salary_text": clean_text(r.get("salary")),
            "currency": "",
            "salary_predicted": 0,
            "net_min": None,
            "net_max": None,
            "tax_note": "depends on where you are taxed",
            "relevance": score,
            "contact_email": find_email(desc),
            "created": r.get("publication_date"),
        })
    return jobs


def fetch_remotive(region, search):
    data = http_json(REMOTIVE_URL)
    return parse_remotive(data, region, search)


# ---------- Reed (UK) ----------

def parse_reed(data, region, search):
    jobs = []
    for r in data.get("results", []):
        title = clean_text(r.get("jobTitle"))
        desc = clean_text(r.get("jobDescription"))
        score = relevance(title, desc, search)
        if score < min_score(search):
            continue
        smin, smax = r.get("minimumSalary"), r.get("maximumSalary")
        salary_text = ""
        # Contract rates come through as day or hour rates, not yearly pay
        if (smin and smin < 5000) or (smax and smax < 5000):
            salary_text = "\u00a3" + " to \u00a3".join(str(int(v)) for v in (smin, smax) if v) + " (day or hour rate)"
            smin = smax = None
        net_min, net_max, note = tax.estimate("gb", smin, smax)
        job_id = r.get("jobId")
        jobs.append({
            "id": f"reed:{job_id}",
            "source": "Reed",
            "region": region,
            "country": "gb",
            "title": title,
            "company": clean_text(r.get("employerName")) or "Unknown company",
            "location": clean_text(r.get("locationName")),
            "url": r.get("jobUrl") or f"https://www.reed.co.uk/jobs/{job_id}",
            "description": desc,
            "salary_min": smin,
            "salary_max": smax,
            "salary_text": salary_text,
            "currency": "GBP",
            "salary_predicted": 0,
            "net_min": net_min,
            "net_max": net_max,
            "tax_note": note,
            "relevance": score,
            "contact_email": find_email(desc),
            "created": _iso_from_dmy(r.get("date")),
        })
    return jobs


def fetch_reed(region, search, api_key):
    jobs, seen = [], set()
    for kw in search.get("keywords", []):
        if not kw.strip():
            continue
        data = http_json(REED_URL, {"keywords": kw, "resultsToTake": 100}, basic_user=api_key)
        for j in parse_reed(data, region, search):
            if j["id"] not in seen:
                seen.add(j["id"])
                jobs.append(j)
    return jobs


# ---------- Arbeitnow (Europe and UK) ----------

def parse_arbeitnow(data, region, search, country):
    jobs = []
    for r in data.get("data", []):
        title = clean_text(r.get("title"))
        desc = clean_text(r.get("description"))
        score = relevance(title, desc, search)
        if score < min_score(search):
            continue
        location = clean_text(r.get("location"))
        if r.get("remote"):
            location = (location + " (remote possible)").strip()
        jobs.append({
            "id": f"arbeitnow:{r.get('slug')}",
            "source": "Arbeitnow",
            "region": region,
            "country": country,
            "title": title,
            "company": clean_text(r.get("company_name")) or "Unknown company",
            "location": location,
            "url": r.get("url"),
            "description": desc[:4000],
            "salary_min": None,
            "salary_max": None,
            "salary_text": "",
            "currency": "",
            "salary_predicted": 0,
            "net_min": None,
            "net_max": None,
            "tax_note": "",
            "relevance": score,
            "contact_email": find_email(desc),
            "created": _iso_from_ts(r.get("created_at")),
        })
    return jobs


def fetch_arbeitnow(kind, region, search, pages=2):
    country = "gb" if kind == "arbeitnow_uk" else "eu"
    jobs = []
    for page in range(1, pages + 1):
        data = http_json(ARBEITNOW_URLS[kind], {"page": page}, timeout=60)
        jobs += parse_arbeitnow(data, region, search, country)
        if not data.get("data"):
            break
    return jobs


# ---------- Jobicy (remote) ----------

def jobicy_tags(keywords):
    """Jobicy tags must be 3 to 50 characters."""
    return [k.strip() for k in keywords if 3 <= len(k.strip()) <= 50][:8]


def parse_jobicy(data, region, search):
    jobs = []
    for r in data.get("jobs", []):
        title = clean_text(r.get("jobTitle"))
        desc = clean_text(r.get("jobDescription") or r.get("jobExcerpt"))
        score = relevance(title, desc, search)
        if score < min_score(search):
            continue
        period = r.get("salaryPeriod") or "yearly"
        smin = annualize(r.get("salaryMin") or r.get("annualSalaryMin"), period)
        smax = annualize(r.get("salaryMax") or r.get("annualSalaryMax"), period)
        geo = r.get("jobGeo")
        if isinstance(geo, list):
            geo = ", ".join(geo)
        jobs.append({
            "id": f"jobicy:{r.get('id')}",
            "source": "Jobicy",
            "region": region,
            "country": "remote",
            "title": title,
            "company": clean_text(r.get("companyName")) or "Unknown company",
            "location": "Remote: " + (clean_text(geo) or "anywhere"),
            "url": r.get("url"),
            "description": desc[:4000],
            "salary_min": smin,
            "salary_max": smax,
            "salary_text": "",
            "currency": r.get("salaryCurrency") or "",
            "salary_predicted": 0,
            "net_min": None,
            "net_max": None,
            "tax_note": "after tax depends on where you are taxed",
            "relevance": score,
            "contact_email": find_email(desc),
            "created": r.get("pubDate"),
        })
    return jobs


def fetch_jobicy(region, search):
    jobs, seen = [], set()
    for tag in jobicy_tags(search.get("keywords", [])):
        data = http_json(JOBICY_URL, {"count": 50, "tag": tag})
        for j in parse_jobicy(data, region, search):
            if j["id"] not in seen:
                seen.add(j["id"])
                jobs.append(j)
    return jobs
