"""More job sources, added in December 2026 to widen the search.

  jsearch:<cc>    Google for Jobs through OpenWeb Ninja's JSearch API. Google
                  collects adverts from PNet, Careers24, CareerJunction,
                  LinkedIn, Indeed and company career pages. Free key with 200
                  searches a month, so Job Hunter caps the searches per day.
  careerjet:<cc>  Careerjet job search engine (free publisher key)
  jooble:<cc>     Jooble job search engine (free key with a small allowance)
  himalayas       Himalayas remote jobs that accept people in South Africa
  remoteok        Remote OK remote jobs
  weworkremotely  We Work Remotely remote jobs (RSS feed)
  boards          Company career pages on Greenhouse, Lever, Ashby and
                  Workable. The companies are listed in Settings. These are
                  the employer's own pages, so applying always reaches them.

The last four need no key. Every listing keeps the link to the site it came
from and shows that site's name, as their terms ask.
"""
import base64
import hashlib
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import sources, tax
from .sources import clean_text, find_email, relevance, min_score

JSEARCH_URLS = ["https://api.openwebninja.com/jsearch/search-v2", "https://api.openwebninja.com/jsearch/search"]
CAREERJET_URL = "https://search.api.careerjet.net/v4/query"
HIMALAYAS_URL = "https://himalayas.app/jobs/api/search"
REMOTEOK_URL = "https://remoteok.com/api"
WWR_URL = "https://weworkremotely.com/remote-jobs.rss"
IP_URL = "https://api.ipify.org?format=json"

COUNTRY_NAMES = {"za": "South Africa", "gb": "United Kingdom", "ie": "Ireland", "de": "Germany",
                 "nl": "Netherlands", "fr": "France", "us": "United States"}
CAREERJET_LOCALES = {"za": "en_ZA", "gb": "en_GB", "ie": "en_IE", "de": "de_DE", "nl": "nl_NL",
                     "fr": "fr_FR", "us": "en_US", "au": "en_AU", "nz": "en_NZ"}
SENIOR_LEVELS = {"senior", "manager", "director", "executive", "lead", "principal"}

# Sorted by how often the region's place names turn up in board locations
SA_PLACES_RE = re.compile(r"south africa|cape town|stellenbosch|johannesburg|pretoria|durban|gauteng|"
                          r"western cape|kwazulu|centurion|midrand|sandton|bellville|paarl|somerset west|"
                          r"\bjhb\b|\bcpt\b|\bzaf?\b", re.I)
UK_PLACES_RE = re.compile(r"united kingdom|england|scotland|wales|london|manchester|birmingham|leeds|"
                          r"bristol|edinburgh|glasgow|cambridge|oxford|\buk\b|\bgbr?\b", re.I)
EU_PLACES_RE = re.compile(r"europe|emea|germany|netherlands|france|ireland|spain|portugal|italy|belgium|"
                          r"poland|sweden|denmark|norway|finland|austria|switzerland|berlin|amsterdam|"
                          r"dublin|paris|madrid|lisbon", re.I)
ANYWHERE_RE = re.compile(r"anywhere|worldwide|global|africa|emea", re.I)


# ---------- helpers ----------

def request(url, params=None, headers=None, data=None, timeout=30):
    """GET (or POST when data is given) and return the raw bytes."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    h = {"User-Agent": sources.USER_AGENT, "Accept": "application/json"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        # Keep the site's own words about what went wrong (e.g. "not subscribed")
        try:
            exc.detail = sources.clean_text(exc.read(400).decode("utf-8", "replace"))[:200]
        except Exception:
            exc.detail = ""
        raise


def request_json(url, **kw):
    return json.loads(request(url, **kw).decode("utf-8"))


def short_id(text):
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]


def iso_from_any(value):
    """Unix seconds or milliseconds, ISO text, or an email style date."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or str(value).isdigit():
        v = float(value)
        if v > 1e11:
            v /= 1000.0
        try:
            return datetime.fromtimestamp(v, tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).isoformat()
    except (TypeError, ValueError, IndexError):
        return None


def search_words(keywords, limit=None):
    """Search phrases to rotate through: the keywords as you wrote them, skipping
    very short ones like 'ai' that match too much on their own."""
    out = []
    for kw in keywords:
        k = kw.strip()
        if len(k) >= 3 and k.lower() not in (o.lower() for o in out):
            out.append(k)
    return out[:limit] if limit else out


def pick(words, start, count):
    """`count` items from `words`, starting at `start` and wrapping round."""
    if not words:
        return []
    return [words[(start + i) % len(words)] for i in range(min(count, len(words)))]


def keep(title, desc, search, levels=None):
    """Relevance score, or None when the job should be skipped."""
    score = relevance(title, desc, search)
    if levels and all(str(lv).lower().split("-")[0] in SENIOR_LEVELS for lv in levels):
        score -= sources.SENIOR_PENALTY
    return score if score >= min_score(search) else None


def job(**kw):
    base = {"salary_min": None, "salary_max": None, "salary_text": "", "currency": "", "salary_predicted": 0,
            "net_min": None, "net_max": None, "tax_note": "", "contact_email": None, "created": None,
            "via_site": None}
    base.update(kw)
    if not base.get("contact_email"):
        base["contact_email"] = find_email(base.get("description"))
    return base


def with_tax(j, country):
    if j.get("salary_min") or j.get("salary_max"):
        j["net_min"], j["net_max"], j["tax_note"] = tax.estimate(country, j.get("salary_min"), j.get("salary_max"))
    return j


def date_window(max_days):
    max_days = int(max_days or 14)
    if max_days <= 1:
        return "today"
    if max_days <= 3:
        return "3days"
    if max_days <= 7:
        return "week"
    return "month"


# ---------- JSearch (Google for Jobs) ----------

def _jsearch_list(data):
    if isinstance(data, list):
        return data
    d = (data or {}).get("data")
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        return d.get("jobs") or d.get("data") or []
    return (data or {}).get("jobs") or []


def parse_jsearch(data, country, region, search):
    jobs = []
    for r in _jsearch_list(data):
        title = clean_text(r.get("job_title"))
        desc = clean_text(r.get("job_description"))[:4000]
        score = keep(title, desc, search)
        if score is None:
            continue
        # Google lists every site the advert is on. Prefer the employer's own
        # page, then any site that isn't a paywall, so applications get through.
        options = [o for o in r.get("apply_options") or [] if o.get("apply_link")]
        paid = lambda o: sources.redirect_blocked(o.get("publisher"), search) or \
            sources.redirect_blocked(o.get("apply_link"), search)
        ranked = sorted(options, key=lambda o: (paid(o), not o.get("is_direct")))
        best = ranked[0] if ranked else {}
        url = best.get("apply_link") or r.get("job_apply_link") or r.get("job_google_link")
        via = best.get("publisher") or r.get("job_publisher")
        place = ", ".join(p for p in (r.get("job_city"), r.get("job_state"),
                                      COUNTRY_NAMES.get((r.get("job_country") or "").lower(), r.get("job_country")))
                          if p)
        if r.get("job_is_remote"):
            place = "Remote" + (f" ({place})" if place else "")
        period = (r.get("job_salary_period") or "YEAR").lower()
        jobs.append(with_tax(job(
            id=f"jsearch:{r.get('job_id') or short_id(url)}", source="Google Jobs", region=region,
            country=country, title=title, company=clean_text(r.get("employer_name")) or "Unknown company",
            location=place, url=url, description=desc, relevance=score,
            salary_min=sources.annualize(r.get("job_min_salary"), period),
            salary_max=sources.annualize(r.get("job_max_salary"), period),
            currency=r.get("job_salary_currency") or tax.currency_for(country),
            created=iso_from_any(r.get("job_posted_at_datetime_utc") or r.get("job_posted_at_timestamp")),
            via_site=via, latitude=r.get("job_latitude"), longitude=r.get("job_longitude"),
        ), country))
    return jobs


def fetch_jsearch(country, region, search, api_key, query, remote=False):
    params = {"query": query, "country": country, "date_posted": date_window(search.get("max_days_old"))}
    if remote:
        params["work_from_home"] = "true"
    last = None
    for i, url in enumerate(JSEARCH_URLS):
        p = dict(params, page=1, num_pages=1) if i else params
        try:
            data = request_json(url, params=p, headers={"x-api-key": api_key})
            return parse_jsearch(data, country, region, search)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (403, 404):
                raise  # 403 or 404 on the newer address: try the older one before giving up
    raise last


def jsearch_query(keyword, region_rule, country, remote):
    where = COUNTRY_NAMES.get(country, country.upper())
    if remote:
        return f"{keyword} remote jobs in {where}"
    if region_rule and region_rule.get("home"):
        return f"{keyword} jobs near {region_rule['home']}, {where}"
    return f"{keyword} jobs in {where}"


# ---------- Careerjet ----------

def public_ip():
    try:
        return request_json(IP_URL, timeout=10).get("ip")
    except Exception:
        return None


def parse_careerjet(data, country, region, search):
    if (data or {}).get("type") not in (None, "JOBS"):
        return []  # Careerjet asks to pick a location when one is ambiguous
    jobs = []
    for r in data.get("jobs", []):
        title = clean_text(r.get("title"))
        desc = clean_text(r.get("description"))
        score = keep(title, desc, search)
        if score is None:
            continue
        period = {"y": "yearly", "m": "monthly", "w": "weekly", "d": "daily", "h": "hourly"}.get(
            (r.get("salary_type") or "y").lower(), "yearly")
        url = r.get("url")
        smin = sources.annualize(r.get("salary_min"), period)
        smax = sources.annualize(r.get("salary_max"), period)
        jobs.append(with_tax(job(
            id=f"careerjet:{short_id(url)}", source="Careerjet", region=region, country=country,
            title=title, company=clean_text(r.get("company")) or "Unknown company",
            location=clean_text(r.get("locations")), url=url, description=desc, relevance=score,
            salary_min=smin, salary_max=smax,
            salary_text="" if (smin or smax) else clean_text(r.get("salary")),
            currency=r.get("salary_currency_code") or tax.currency_for(country),
            created=iso_from_any(r.get("date")),
        ), country))
    return jobs


def fetch_careerjet(country, region, search, api_key, keyword, location=None, radius_km=None, user_ip=None):
    params = {"locale_code": CAREERJET_LOCALES.get(country, "en_GB"), "keywords": keyword,
              "user_ip": user_ip or "127.0.0.1", "user_agent": sources.BROWSER_UA,
              "page_size": 50, "sort": "date", "fragment_size": 600}
    if location:
        params["location"] = location
        if radius_km:
            params["radius"] = int(radius_km)
    token = base64.b64encode(f"{api_key}:".encode()).decode()
    data = request_json(CAREERJET_URL, params=params, headers={"Authorization": f"Basic {token}"})
    return parse_careerjet(data, country, region, search)


# ---------- Jooble ----------

def parse_jooble(data, country, region, search):
    jobs = []
    for r in (data or {}).get("jobs", []):
        title = clean_text(r.get("title"))
        desc = clean_text(r.get("snippet"))
        score = keep(title, desc, search)
        if score is None:
            continue
        jobs.append(job(
            id=f"jooble:{r.get('id') or short_id(r.get('link'))}", source="Jooble", region=region,
            country=country, title=title, company=clean_text(r.get("company")) or "Unknown company",
            location=clean_text(r.get("location")), url=r.get("link"), description=desc, relevance=score,
            salary_text=clean_text(r.get("salary")), currency=tax.currency_for(country),
            created=iso_from_any(r.get("updated")), via_site=clean_text(r.get("source")) or None,
        ))
    return jobs


def fetch_jooble(country, region, search, api_key, keyword, location="", radius_km=None):
    body = {"keywords": keyword, "location": location, "page": "1", "ResultOnPage": "50"}
    if radius_km:
        body["radius"] = str(int(radius_km))
    hosts = [f"{country}.jooble.org", "jooble.org"] if country else ["jooble.org"]
    last = None
    for host in hosts:
        try:
            data = request_json(f"https://{host}/api/{urllib.parse.quote(api_key)}", data=body)
            return parse_jooble(data, country, region, search)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code != 404:
                raise
    raise last


# ---------- Himalayas (remote) ----------

def parse_himalayas(data, region, search, country_name="South Africa"):
    jobs = []
    for r in (data or {}).get("jobs", []):
        title = clean_text(r.get("title"))
        desc = clean_text(r.get("description") or r.get("excerpt"))[:4000]
        score = keep(title, desc, search, levels=r.get("seniority"))
        if score is None:
            continue
        allowed = r.get("locationRestrictions") or []
        where = "anywhere" if not allowed else (f"open to {country_name}" if country_name in allowed
                                                 else ", ".join(allowed[:3]))
        period = r.get("salaryPeriod") or "annual"
        jobs.append(job(
            id=f"himalayas:{r.get('guid') or short_id(r.get('applicationLink'))}", source="Himalayas",
            region=region, country="remote", title=title,
            company=clean_text(r.get("companyName")) or "Unknown company",
            location="Remote: " + where, url=r.get("applicationLink"), description=desc, relevance=score,
            salary_min=sources.annualize(r.get("minSalary"), period),
            salary_max=sources.annualize(r.get("maxSalary"), period),
            currency=r.get("currency") or "", tax_note="after tax depends on where you are taxed",
            created=iso_from_any(r.get("pubDate")),
        ))
    return jobs


def fetch_himalayas(region, search, keyword, country="ZA"):
    data = request_json(HIMALAYAS_URL, params={"q": keyword, "country": country, "sort": "recent"})
    return parse_himalayas(data, region, search)


# ---------- Remote OK ----------

def parse_remoteok(data, region, search):
    jobs = []
    for r in data or []:
        if not isinstance(r, dict) or not r.get("position"):
            continue  # the first item is Remote OK's terms
        title = clean_text(r.get("position"))
        desc = clean_text(r.get("description"))[:4000]
        score = keep(title, desc, search)
        if score is None:
            continue
        jobs.append(job(
            id=f"remoteok:{r.get('id')}", source="Remote OK", region=region, country="remote", title=title,
            company=clean_text(r.get("company")) or "Unknown company",
            location="Remote: " + (clean_text(r.get("location")) or "anywhere"),
            url=r.get("url") or f"https://remoteok.com/remote-jobs/{r.get('slug') or r.get('id')}",
            description=desc, relevance=score,
            salary_min=r.get("salary_min") or None, salary_max=r.get("salary_max") or None,
            currency="USD" if (r.get("salary_min") or r.get("salary_max")) else "",
            tax_note="after tax depends on where you are taxed", created=iso_from_any(r.get("date") or r.get("epoch")),
        ))
    return jobs


def fetch_remoteok(region, search):
    return parse_remoteok(request_json(REMOTEOK_URL), region, search)


# ---------- We Work Remotely ----------

def parse_wwr(xml_bytes, region, search):
    jobs = []
    root = ET.fromstring(xml_bytes)
    for item in root.iter("item"):
        raw_title = clean_text(item.findtext("title"))
        company, _, title = raw_title.partition(": ")
        if not title:
            company, title = "Unknown company", raw_title
        desc = clean_text(item.findtext("description"))[:4000]
        score = keep(title, desc, search)
        if score is None:
            continue
        link = item.findtext("link") or item.findtext("guid")
        jobs.append(job(
            id=f"wwr:{short_id(link)}", source="We Work Remotely", region=region, country="remote", title=title,
            company=company.strip() or "Unknown company",
            location="Remote: " + (clean_text(item.findtext("region")) or "anywhere"), url=link,
            description=desc, relevance=score, tax_note="after tax depends on where you are taxed",
            created=iso_from_any(item.findtext("pubDate")),
        ))
    return jobs


def fetch_wwr(region, search):
    return parse_wwr(request(WWR_URL, headers={"Accept": "application/rss+xml"}), region, search)


# ---------- company career pages ----------

BOARD_PATTERNS = [
    ("greenhouse", re.compile(r"greenhouse\.io/(?:v1/boards/|embed/job_board\?for=)?([A-Za-z0-9_-]+)")),
    ("lever", re.compile(r"lever\.co/(?:v0/postings/)?([A-Za-z0-9_.-]+)")),
    ("ashby", re.compile(r"ashbyhq\.com/(?:posting-api/job-board/)?([A-Za-z0-9_.%-]+)")),
    ("workable", re.compile(r"workable\.com/(?:api/v1/widget/accounts/)?([A-Za-z0-9_-]+)")),
]


def parse_board(spec):
    """'greenhouse:knowbe4' or a careers link -> ('greenhouse', 'knowbe4')."""
    spec = (spec or "").strip()
    if not spec:
        return None
    if re.match(r"^(greenhouse|lever|ashby|workable):[^/]+$", spec, re.I):
        ats, slug = spec.split(":", 1)
        return ats.lower(), slug.strip()
    for ats, pat in BOARD_PATTERNS:
        m = pat.search(spec)
        if m and m.group(1).lower() not in ("jobs", "boards", "j", "embed"):
            return ats, m.group(1)
    return None


def board_region(location, remote):
    """Which region tab a company job belongs in, or None for elsewhere."""
    loc = location or ""
    if SA_PLACES_RE.search(loc):
        return "South Africa"
    if remote and (not loc.strip() or ANYWHERE_RE.search(loc)):
        return "Remote"
    if UK_PLACES_RE.search(loc):
        return "UK"
    if EU_PLACES_RE.search(loc) and not remote:
        return "Europe"
    return None


def _board_job(ats, slug, company, rid, title, location, url, desc, created, remote, search):
    region = board_region(location, remote)
    if not region:
        return None
    title = clean_text(title)
    desc = clean_text(desc)[:4000]
    score = keep(title, desc, search)
    if score is None:
        return None
    loc = clean_text(location)
    if remote and "remote" not in loc.lower():
        loc = ("Remote, " + loc).strip(", ")
    country = {"South Africa": "za", "UK": "gb", "Europe": "eu"}.get(region, "remote")
    return job(id=f"{ats}:{slug}:{rid}", source=company, region=region, country=country, title=title,
               company=company, location=loc, url=url, description=desc, relevance=score,
               created=iso_from_any(created), via_site=company)


def fetch_board(spec, search):
    parsed = parse_board(spec)
    if not parsed:
        raise ValueError(f"can't read the career page link '{spec}'")
    ats, slug = parsed
    out = []
    if ats == "greenhouse":
        base = f"https://boards-api.greenhouse.io/v1/boards/{slug}"
        try:
            company = request_json(base).get("name") or slug.title()
        except Exception:
            company = slug.title()
        for r in request_json(base + "/jobs", params={"content": "true"}).get("jobs", []):
            loc = (r.get("location") or {}).get("name", "")
            out.append(_board_job(ats, slug, company, r.get("id"), r.get("title"), loc, r.get("absolute_url"),
                                  _html_unescape(r.get("content")), r.get("first_published") or r.get("updated_at"),
                                  "remote" in loc.lower(), search))
    elif ats == "lever":
        company = slug.replace("-", " ").title()
        for r in request_json(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}):
            cats = r.get("categories") or {}
            loc = cats.get("location") or ", ".join(cats.get("allLocations") or [])
            remote = (r.get("workplaceType") or "").lower() == "remote" or "remote" in loc.lower()
            out.append(_board_job(ats, slug, company, r.get("id"), r.get("text"), loc, r.get("hostedUrl"),
                                  r.get("descriptionPlain") or r.get("description"), r.get("createdAt"), remote, search))
    elif ats == "ashby":
        company = urllib.parse.unquote(slug).replace("-", " ").title()
        data = request_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        for r in data.get("jobs", []):
            locs = [r.get("location") or ""] + [s.get("location", "") for s in r.get("secondaryLocations") or []]
            loc = ", ".join(x for x in locs if x)
            place = (r.get("workplaceType") or "").lower()
            # Ashby marks hybrid jobs as isRemote too, so the workplace type wins
            remote = place == "remote" or (bool(r.get("isRemote")) and place not in ("hybrid", "onsite", "on-site"))
            out.append(_board_job(ats, slug, company, r.get("id"), r.get("title"), loc, r.get("jobUrl"),
                                  r.get("descriptionPlain") or r.get("descriptionHtml"), r.get("publishedAt"),
                                  remote, search))
    elif ats == "workable":
        data = request_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
        company = data.get("name") or slug.title()
        for r in data.get("jobs", []):
            loc = ", ".join(x for x in (r.get("city"), r.get("state"), r.get("country")) if x)
            out.append(_board_job(ats, slug, company, r.get("shortcode") or r.get("code"), r.get("title"), loc,
                                  r.get("url") or r.get("shortlink"), r.get("description") or "",
                                  r.get("published_on") or r.get("created_at"), bool(r.get("telecommuting")), search))
    return [j for j in out if j]


def _html_unescape(text):
    return html.unescape(text or "")
