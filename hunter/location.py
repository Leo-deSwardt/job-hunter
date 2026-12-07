"""Where-you-will-work rules. A region can say: only keep jobs that are
remote, or within a set distance of home. Distance uses the listing's map
position when the site gives one (Adzuna does), otherwise the place names
in its location text."""
import math
import re

# Phrases that mean the job can be done from home. A bare "remote" in a
# description is not enough ("remote monitoring", "remote support"), so the
# description needs a fuller phrase while the title or location can just say it.
# The weaker phrases don't count when the advert also says hybrid, because a
# hybrid job still means going into an office some days.
STRONG_REMOTE = ["fully remote", "100% remote", "remote position", "remote role", "remote job",
                 "remote opportunity", "remote-first", "remote first", "remote based", "remote-based"]
WEAK_REMOTE = ["remote work", "work remotely", "working remotely", "work from home", "work-from-home",
               "working from home", "home based", "home-based"]
REMOTE_TITLE_WORDS = ["remote", "work from home", "wfh", "home based", "home-based"]

# Cape Town, Stellenbosch and the towns around them
DEFAULT_PLACES = [
    "stellenbosch", "cape town", "city of cape town", "cape winelands", "paarl", "wellington", "franschhoek",
    "somerset west", "strand", "gordon's bay", "gordons bay", "grabouw", "elgin", "durbanville", "bellville",
    "tyger valley", "tygervalley", "brackenfell", "kraaifontein", "kuils river", "parow", "goodwood", "epping",
    "century city", "milnerton", "table view", "blouberg", "montague gardens", "pinelands", "observatory",
    "woodstock", "foreshore", "green point", "sea point", "claremont", "rondebosch", "newlands", "constantia",
    "tokai", "muizenberg", "fish hoek", "simon's town", "mitchells plain", "khayelitsha", "blackheath",
]

STELLENBOSCH = (-33.9321, 18.8602)


def _has(text, phrase):
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", text) is not None


def is_remote(title, description, location):
    t = (title or "").lower()
    loc = (location or "").lower()
    d = (description or "").lower()
    if any(_has(t, w) for w in REMOTE_TITLE_WORDS) or _has(loc, "remote"):
        return True
    if _has(t, "hybrid"):
        return False
    if any(p in d for p in STRONG_REMOTE):
        return True
    return any(p in d for p in WEAK_REMOTE) and not _has(d, "hybrid")


def distance_km(a, b):
    """Great-circle distance between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def _region_only(location, region_names):
    """True when the location names only the province, e.g. 'Western Cape'."""
    text = re.sub(r"[^a-z' ]+", " ", (location or "").lower())
    text = " ".join(w for w in text.split() if w not in ("south", "africa"))
    return text in region_names


def _country_only(location):
    text = re.sub(r"[^a-z ]+", " ", (location or "").lower())
    return not " ".join(w for w in text.split() if w not in ("south", "africa"))


def _mentions_place(text, rule):
    text = (text or "").lower()
    return any(_has(text, p.lower().strip()) for p in rule.get("places", []) if p.strip())


def near_home(job, rule):
    loc = (job.get("location") or "").strip()
    country_only = _country_only(loc)
    lat, lon = job.get("latitude"), job.get("longitude")
    # A listing that only names the country gets the country's middle as its
    # map point, so the map point is only trusted when a town is given.
    if lat not in (None, "") and lon not in (None, "") and not (loc and country_only):
        try:
            return distance_km((float(lat), float(lon)), (rule["lat"], rule["lon"])) <= float(rule.get("max_km", 60))
        except (TypeError, ValueError, KeyError):
            pass
    if country_only:
        # No town given: look for a nearby town in the title or advert instead
        return _mentions_place(f"{job.get('title')} {(job.get('description') or '')[:1500]}", rule)
    if _mentions_place(loc, rule):
        return True
    return _region_only(loc, [r.lower() for r in rule.get("region_names", ["western cape"])])


def allowed(job, rule):
    """Keep this job under the region's rule? No rule (or switched off) keeps everything."""
    if not rule or not rule.get("enabled"):
        return True
    if rule.get("allow_remote", True) and is_remote(job.get("title"), job.get("description"), job.get("location")):
        return True
    return near_home(job, rule)
