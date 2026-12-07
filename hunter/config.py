"""Paths, settings and secrets.

Personal data (settings, database, cover letters) lives in
%LOCALAPPDATA%\\JobHunter, never in the project folder, so the code can go
on GitHub safely. Passwords and API keys go in Windows Credential Manager
through the `keyring` library, not in any file.
"""
import copy
import json
import os
import threading
from pathlib import Path

from .location import DEFAULT_PLACES

APP_NAME = "JobHunter"
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / APP_NAME
SETTINGS_PATH = DATA_DIR / "settings.json"
DB_PATH = DATA_DIR / "jobs.db"
LETTERS_DIR = DATA_DIR / "applications"
LOG_PATH = DATA_DIR / "job_hunter.log"
PROFILE_SEED = BASE_DIR / "my_profile.json"  # optional, git-ignored
KEYRING_SERVICE = "JobHunter"

# Region tab -> sources (see hunter/sources.py and hunter/feeds.py). Sources
# that need a key are skipped until you add it in Settings. Adzuna is now a
# paid service (new keys get 25 test calls), so it is capped at 2 a day.
DEFAULT_REGIONS = {
    "South Africa": ["jsearch:za", "careerjet:za", "jooble:za", "boards", "adzuna:za"],
    "UK": ["reed", "careerjet:gb", "arbeitnow_uk"],
    "Europe": ["arbeitnow"],
    "Remote": ["himalayas", "remoteok", "weworkremotely", "remotive", "jobicy"],
}
# Sources added in settings version 4, merged into older saved settings
NEW_IN_V4 = {
    "South Africa": ["jsearch:za", "careerjet:za", "jooble:za", "boards"],
    "UK": ["careerjet:gb"],
    "Remote": ["himalayas", "remoteok", "weworkremotely"],
}
# Company career pages checked for jobs (the "boards" source). These South
# African employers had open roles on these pages in December 2026.
DEFAULT_BOARDS = [
    "greenhouse:knowbe4", "greenhouse:luno", "ashby:ozow", "greenhouse:offerzen",
    "workable:hyperiondev", "greenhouse:2u",
]
SETTINGS_VERSION = 4

DEFAULTS = {
    "profile": {
        "name": "", "email": "", "phone": "", "location": "", "citizenship": "",
        "github": "", "linkedin": "", "portfolio": "",
        "cv_sa": "", "cv_uk": "",
        "headline": "", "summary": "",
    },
    "search": {
        # Phrases used to find and rank jobs. Edit them in Settings.
        "keywords": [
            "robotics", "automation", "plc", "mechatronics", "machine learning",
            "computer vision", "python", "ai", "artificial intelligence", "embedded",
            "scada", "iot", "control systems",
        ],
        "junior_words": ["junior", "graduate", "entry level", "entry-level", "intern", "trainee", "apprentice"],
        "senior_words": ["senior", "sr", "snr", "lead", "principal", "staff", "head of", "director", "manager",
                         "architect", "chief", "vp"],
        # Titles with any of these words are never shown (AI rating gigs, sales and so on)
        "exclude_words": ["rater", "evaluator", "reviewer", "annotator", "annotation", "labeller", "labeler",
                          "ai trainer", "transcriber", "transcription", "flexible hours", "sales", "telesales",
                          "account executive", "business development", "recruiter", "recruitment consultant",
                          "commission only"],
        # Companies whose ads you never want (the hide button on a job adds to this)
        "exclude_companies": [],
        # Sites that lock applying behind a paywall. Their adverts still show,
        # but Easy Apply warns you before you apply through them.
        "blocked_redirects": ["Jobbi", "JobLeads"],
        # 3 = a search word in the title, or a junior role that mentions one
        "min_relevance": 3,
        "keep_days": 45,  # unanswered listings older than this are cleared out (Claude's 4 and 5 stay)
        "max_days_old": 14,
        "results_per_country": 50,
    },
    "regions": DEFAULT_REGIONS,
    # Only keep a region's jobs if they are remote or near home. Distance uses
    # the map position Adzuna gives; other sites are matched on place names.
    "location_rules": {
        "South Africa": {
            "enabled": True,
            "home": "Stellenbosch",
            "lat": -33.9321,
            "lon": 18.8602,
            "max_km": 60,
            "allow_remote": True,
            "places": list(DEFAULT_PLACES),
            "region_names": ["western cape"],
        },
    },
    "region_order": ["South Africa", "UK", "Europe", "Remote"],
    "hotkey": "ctrl+alt+j",
    "email_check_minutes": 30,
    "job_refresh_hours": 6,
    "remotive_refresh_hours": 12,
    "adzuna_daily_limit": 2,  # Adzuna calls per day; raise it on a paid plan
    "jsearch_daily_limit": 6,  # the free JSearch plan has 200 searches a month
    "jooble_daily_limit": 2,  # free Jooble keys have a small allowance
    "careerjet_per_refresh": 4,
    "company_boards": list(DEFAULT_BOARDS),
    "read_job_alerts": True,  # turn job alert emails from PNet, LinkedIn and others into listings
    "gmail_address": "",
    "use_claude": True,
}

_lock = threading.Lock()


def _merge(base, extra):
    """Recursively fill `extra` with any keys missing from `base` defaults."""
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "regions":
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def ensure_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LETTERS_DIR.mkdir(parents=True, exist_ok=True)


def load_settings():
    ensure_dirs()
    with _lock:
        data = {}
        if SETTINGS_PATH.exists():
            try:
                data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        settings = _merge(DEFAULTS, data)
        # First run: copy the profile from my_profile.json if it exists
        if not data and PROFILE_SEED.exists():
            try:
                seed = json.loads(PROFILE_SEED.read_text(encoding="utf-8"))
                settings = _merge(settings, seed)
            except (OSError, ValueError):
                pass
        changed = not SETTINGS_PATH.exists()
        if data and data.get("settings_version", 1) < 2:
            # Version 1 searched 10 Adzuna countries, which uses up a test key at once
            settings["regions"] = copy.deepcopy(DEFAULT_REGIONS)
            settings["region_order"] = list(DEFAULTS["region_order"])
            changed = True
        if data and data.get("settings_version", 1) < 3:
            # Version 3 added more senior words; keep any the user added
            old = settings["search"].get("senior_words", [])
            settings["search"]["senior_words"] = list(dict.fromkeys(
                DEFAULTS["search"]["senior_words"] + [w.strip() for w in old if w.strip()]))
            changed = True
        if data and data.get("settings_version", 1) < 4:
            # Version 4 added more sources and shows paywalled adverts with a
            # warning instead of hiding them
            for region, specs in NEW_IN_V4.items():
                have = settings["regions"].setdefault(region, [])
                for spec in specs:
                    if spec not in have:
                        have.insert(len(have) - 1 if region == "South Africa" and "adzuna:za" in have else len(have),
                                    spec)
            settings["search"]["exclude_companies"] = [
                c for c in settings["search"].get("exclude_companies", []) if c.strip().lower() != "placements24"]
            if "snr" not in settings["search"].get("senior_words", []):
                settings["search"].setdefault("senior_words", []).append("snr")
            changed = True
        settings["settings_version"] = SETTINGS_VERSION
        if changed:
            SETTINGS_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        return settings


def save_settings(settings):
    ensure_dirs()
    with _lock:
        merged = _merge(DEFAULTS, settings)
        SETTINGS_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        return merged


# --- secrets (Windows Credential Manager) ---

def get_secret(name):
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, name) or ""
    except Exception:
        return ""


def set_secret(name, value):
    import keyring
    if value:
        keyring.set_password(KEYRING_SERVICE, name, value)
    else:
        try:
            keyring.delete_password(KEYRING_SERVICE, name)
        except Exception:
            pass


def has_secret(name):
    return bool(get_secret(name))
