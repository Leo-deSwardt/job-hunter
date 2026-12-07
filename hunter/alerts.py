"""Job alert emails turned into listings.

PNet, CareerJunction, Careers24, Indeed and LinkedIn all let you save a
search and get new jobs by email. Job Hunter reads those emails from your
Gmail (read only, the same connection the tracker uses) and adds the jobs to
your lists. This covers the big South African job sites without scraping
them, because the sites send the jobs to you themselves.
"""
import html
import re
from html.parser import HTMLParser

from . import sources
from .feeds import EU_PLACES_RE, SA_PLACES_RE, UK_PLACES_RE

# name, sender pattern, job link pattern, default region
SITES = [
    ("LinkedIn", re.compile(r"jobalerts?|jobs-listings|jobs-noreply|job-alert", re.I),
     re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/(?:comm/)?jobs/view/(?:[^/\s\"'<>]*?-)?(\d{6,})", re.I), None),
    ("Indeed", re.compile(r"indeed\.", re.I),
     re.compile(r"https?://([a-z]{2,3}\.)?indeed\.com/(?:rc/clk|viewjob|pagead/clk|m/viewjob|applystart)"
                r"[^\s\"'<>]*?[?&](?:amp;)?jk=([0-9a-f]{12,20})", re.I), None),
    ("PNet", re.compile(r"pnet\.co\.za", re.I),
     re.compile(r"https?://(?:www\.)?pnet\.co\.za/jobs--[^\s\"'<>?#]*?-(\d{6,})-inline\.html", re.I),
     "South Africa"),
    ("CareerJunction", re.compile(r"careerjunction", re.I),
     re.compile(r"https?://(?:www\.)?careerjunction\.co\.za/[^\s\"'<>?#]*?(\d{6,})\.aspx", re.I), "South Africa"),
    ("Careers24", re.compile(r"careers24", re.I),
     re.compile(r"https?://(?:www\.)?careers24\.com/jobs/adverts/(\d+)-[^\s\"'<>?#]*", re.I), "South Africa"),
]

# A LinkedIn email is only read for jobs when it comes from the job alert
# sender; other job sites count as alerts when they list several jobs or the
# subject says it is an alert. A single "your application was viewed" email
# stays with the tracker.
ALERT_SUBJECT = re.compile(r"alert|jobs? for you|new jobs?|matching jobs?|recommended|jobs? you may|"
                           r"jobs? like|latest jobs?|top jobs?|vacanc", re.I)
LINK_WORDS = {"view job", "view jobs", "apply", "apply now", "easy apply", "see all jobs", "see more jobs",
              "view all jobs", "unsubscribe", "manage alerts", "manage alert", "edit alert", "privacy policy",
              "help", "settings", "see job", "view", "more", "here", "view details", "job details"}


class _Tokens(HTMLParser):
    """Flatten HTML into a list of ('a', href, text) and ('text', text)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self._href, self._buf, self._skip = [], None, [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head"):
            self._skip += 1
        elif tag == "a":
            self._flush()
            self._href = dict(attrs).get("href") or ""
        elif tag in ("br", "p", "div", "tr", "td", "li", "table", "h1", "h2", "h3", "h4", "span"):
            self._flush()

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._href is not None:
            text = " ".join("".join(self._buf).split())
            self.out.append(("a", html.unescape(self._href), text))
            self._href, self._buf = None, []
        elif tag in ("p", "div", "tr", "td", "li", "h1", "h2", "h3", "h4", "span"):
            self._flush()

    def handle_data(self, data):
        if not self._skip:
            self._buf.append(data)

    def _flush(self):
        if self._href is None:
            text = " ".join("".join(self._buf).split())
            if text:
                self.out.append(("text", text))
            self._buf = []

    def close(self):
        super().close()
        if self._href is not None:
            self.handle_endtag("a")
        self._flush()
        return self.out


def tokens(html_text):
    p = _Tokens()
    try:
        p.feed(html_text or "")
    except Exception:
        pass
    return p.close()


def site_for(sender):
    s = (sender or "").lower()
    for name, sender_re, link_re, region in SITES:
        if name == "LinkedIn":
            if "linkedin" in s and sender_re.search(s):
                return name, link_re, region
        elif sender_re.search(s):
            return name, link_re, region
    return None


def _looks_like_title(text):
    t = (text or "").strip()
    return 4 <= len(t) <= 100 and t.lower().strip(" >»→") not in LINK_WORDS and not t.lower().startswith("http")


def guess_region(location, default):
    loc = location or ""
    if SA_PLACES_RE.search(loc):
        return "South Africa"
    if UK_PLACES_RE.search(loc):
        return "UK"
    if EU_PLACES_RE.search(loc):
        return "Europe"
    if re.search(r"\bremote\b", loc, re.I):
        return "Remote"
    return default


def _split_company_location(chunks):
    """LinkedIn writes 'Company · Location'; others put them on two lines."""
    chunks = [c for c in chunks if c and not c.lower().startswith(("http", "view", "apply", "new", "actively"))]
    if not chunks:
        return "", ""
    first = chunks[0]
    for sep in (" · ", " • ", " | ", " - "):
        if sep in first:
            a, b = first.split(sep, 1)
            return a.strip(), b.strip()
    return first, (chunks[1] if len(chunks) > 1 else "")


def _canonical(site, m):
    if site == "LinkedIn":
        return m.group(1), f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
    if site == "Indeed":
        host = (m.group(1) or "za.").rstrip(".")
        return m.group(2), f"https://{host}.indeed.com/viewjob?jk={m.group(2)}"
    return m.group(1), m.group(0)


def extract(msg):
    """[(site, job id, url, title, company, location)] found in an alert email."""
    found = site_for(msg.get("sender"))
    if not found:
        return None, []
    site, link_re, _ = found
    items, order = {}, []
    toks = tokens(msg.get("html")) if msg.get("html") else []
    job_positions = []
    for i, tok in enumerate(toks):
        if tok[0] != "a":
            continue
        m = link_re.search(tok[1])
        if not m:
            continue
        jid, url = _canonical(site, m)
        job_positions.append((i, jid))
        it = items.setdefault(jid, {"url": url, "title": "", "first": i, "last": i})
        it["last"] = i
        if not it["title"] and _looks_like_title(tok[2]):
            it["title"] = tok[2]
        if jid not in order:
            order.append(jid)
    for n, jid in enumerate(order):
        it = items[jid]
        nxt = min([p for p, j in job_positions if p > it["first"] and j != jid] or [len(toks)])
        after = [t[1] if t[0] == "text" else t[2] for t in toks[it["first"] + 1:nxt]]
        after = [a for a in after if a and a != it["title"] and _looks_like_title(a)]
        if not it["title"]:
            before = [t[1] for t in toks[max(0, it["first"] - 3):it["first"]] if t[0] == "text"]
            it["title"] = before[-1] if before else (after.pop(0) if after else "")
        it["company"], it["location"] = _split_company_location(after[:3])
    if not order:
        # Plain text emails: "Title / Company / Location / View job: <link>"
        lines = [ln.strip() for ln in (msg.get("body") or "").splitlines()]
        for i, ln in enumerate(lines):
            m = link_re.search(ln)
            if not m:
                continue
            jid, url = _canonical(site, m)
            if jid in items:
                continue
            above = [x for x in lines[max(0, i - 4):i] if x and _looks_like_title(x)]
            title = above[-3] if len(above) >= 3 else (above[0] if above else "")
            company, location = _split_company_location(above[-2:] if len(above) >= 3 else above[1:])
            items[jid] = {"url": url, "title": title, "company": company, "location": location}
            order.append(jid)
    out = [(site, jid, items[jid]["url"], items[jid]["title"], items[jid].get("company", ""),
            items[jid].get("location", "")) for jid in order if items[jid]["title"]]
    return site, out


def is_alert(msg, site, found):
    if site == "LinkedIn":
        return True
    return len(found) >= 2 or bool(ALERT_SUBJECT.search(msg.get("subject") or ""))


def alert_relevance(title, description, search):
    """You chose what the alert sends, so a job doesn't need a search word to
    stay. Titles with a word you never want, or senior titles, still go."""
    t = (title or "").lower()
    if sources.excluded(title, search):
        return None
    if any(sources.keyword_hit(w.lower().strip(), t) for w in search.get("senior_words", []) if w.strip()):
        return None
    return max(1.0, sources.relevance(title, description, search))


def parse(msg, search):
    """None if this isn't a job alert email, otherwise the jobs in it (maybe none)."""
    site, found = extract(msg)
    if not site or not is_alert(msg, site, found):
        return None
    default_region = next((r for n, _, _, r in SITES if n == site and r), None)
    jobs = []
    for site, jid, url, title, company, loc in found:
        desc = " ".join(x for x in (company, loc) if x)
        score = alert_relevance(title, desc, search)
        if score is None:
            continue
        region = guess_region(loc, default_region or ("South Africa" if ".za" in url or "za." in url else "Remote"))
        jobs.append({
            "id": f"alert:{site.lower()}:{jid}",
            "source": f"{site} alert",
            "region": region,
            "country": {"South Africa": "za", "UK": "gb", "Europe": "eu"}.get(region, "remote"),
            "title": title,
            "company": company or "Unknown company",
            "location": loc,
            "url": url,
            "description": f"From your {site} job alert. {desc}".strip(),
            "salary_min": None, "salary_max": None, "salary_text": "", "currency": "",
            "salary_predicted": 0, "net_min": None, "net_max": None, "tax_note": "",
            "relevance": score, "contact_email": None, "created": msg.get("date"), "via_site": site,
        })
    return jobs
