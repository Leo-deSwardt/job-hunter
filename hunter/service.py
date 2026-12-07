"""The brain of Job Hunter. Ties sources, AI, tax, Gmail and the database
together and runs the background timers. Knows nothing about the window;
it reports progress through the `emit(kind, payload)` callback."""
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import webbrowser
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import ai, alerts, config, feeds, location, mail, monitor, sources
from .db import DB, now_iso

log = logging.getLogger("job_hunter")
SUMMARY_BATCH = 20
SUMMARY_RETRY_MINUTES = 30


def age_days(created):
    """Days since an ISO-ish date string, or None if it can't be read."""
    if not created:
        return None
    text = str(created).strip().replace("Z", "+00:00").replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).total_seconds() / 86400


def safe_name(text, limit=40):
    text = re.sub(r"[^A-Za-z0-9 _-]+", "", text or "").strip()
    return re.sub(r"\s+", " ", text)[:limit].strip() or "job"


def docx_text(path):
    """Plain text from a .docx without extra libraries."""
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return ""
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    import html
    return re.sub(r"\n\s*\n+", "\n", html.unescape(text)).strip()


def open_path(path):
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 (opening the user's own file)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def reveal_file(path):
    if sys.platform == "win32" and os.path.exists(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        open_path(os.path.dirname(path) or ".")


def _win_clipboard(text):
    """Put Unicode text on the Windows clipboard with plain Win32 calls."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    data = (text + "\0").encode("utf-16-le")
    for _ in range(20):  # another app may hold the clipboard for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        ptr = kernel32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(13, handle))  # CF_UNICODETEXT
    finally:
        user32.CloseClipboard()


def copy_to_clipboard(text):
    if sys.platform == "win32":
        try:
            return _win_clipboard(text)
        except Exception:
            log.exception("clipboard failed")
    return False


class JobHunter:
    def __init__(self, emit=None):
        config.ensure_dirs()
        self.settings = config.load_settings()
        self.db = DB(config.DB_PATH)
        self.emit = emit or (lambda kind, payload=None: None)
        self.busy = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._force = False
        self._summary_retry_at = 0.0

    # ---------- settings ----------
    def public_settings(self):
        s = dict(self.settings)
        s["has_adzuna"] = config.has_secret("adzuna_app_id") and config.has_secret("adzuna_app_key")
        s["has_reed"] = config.has_secret("reed_api_key")
        for key in ("jsearch", "careerjet", "jooble"):
            s[f"has_{key}"] = config.has_secret(f"{key}_api_key")
        s["jsearch_used_month"] = self.calls_used("jsearch")[1]
        s["adzuna_used_today"], s["adzuna_used_total"] = self.adzuna_usage()
        s["unscored"] = self.db.count_missing_summary()
        s["has_gmail"] = config.has_secret("gmail_app_password") and bool(s.get("gmail_address"))
        s["claude_ready"] = ai.available()
        s["data_dir"] = str(config.DATA_DIR)
        return s

    def save_settings(self, new_settings, secrets=None):
        for key in ("has_adzuna", "has_reed", "has_gmail", "claude_ready", "data_dir", "has_jsearch",
                    "has_careerjet", "has_jooble", "jsearch_used_month",
                    "adzuna_used_today", "adzuna_used_total", "unscored"):
            new_settings.pop(key, None)
        self.settings = config.save_settings(new_settings)
        try:
            self.prune()  # new filters apply to listings you already have
        except Exception:
            log.exception("clean-up failed")
        for name, value in (secrets or {}).items():
            if value is not None and value != "":
                config.set_secret(name, value.strip())
        return self.public_settings()

    def cv_for(self, region):
        p = self.settings["profile"]
        return (p.get("cv_sa") if region == "South Africa" else p.get("cv_uk")) or p.get("cv_uk") or p.get("cv_sa") or ""

    def cv_text(self, region):
        cv = self.cv_for(region)
        if not cv:
            return ""
        docx = cv if cv.lower().endswith(".docx") else str(Path(cv).with_suffix(".docx"))
        return docx_text(docx) if os.path.exists(docx) else ""

    # ---------- background work ----------
    def _task(self, name, fn, *args):
        """Run fn in a thread unless a task with this name is already running."""
        with self._lock:
            if name in self.busy:
                return False
            self.busy.add(name)
        self.emit("busy", sorted(self.busy))

        def run():
            try:
                fn(*args)
            except Exception as exc:  # keep the app alive, show the problem
                log.exception("%s failed", name)
                self.emit("error", f"{name.capitalize()} failed: {exc}")
            finally:
                with self._lock:
                    self.busy.discard(name)
                self.emit("busy", sorted(self.busy))
        threading.Thread(target=run, daemon=True).start()
        return True

    def start_timers(self):
        def loop():
            time.sleep(20)  # let the window settle first
            try:
                self.prune()
                self._clean_updates()
                self._check_saved_landings()
            except Exception:
                log.exception("clean-up failed")
            while not self._stop.is_set():
                now = time.time()
                mail_every = max(5, int(self.settings.get("email_check_minutes", 30))) * 60
                jobs_every = max(1, float(self.settings.get("job_refresh_hours", 6))) * 3600
                if now - float(self.db.get_meta("last_mail_check", 0)) >= mail_every:
                    self.check_mail()
                if now - float(self.db.get_meta("last_refresh", 0)) >= jobs_every:
                    self.refresh_jobs()
                elif self._scoring_wanted():
                    self.summarize_now()
                self._stop.wait(60)
        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()

    # ---------- jobs ----------
    def refresh_jobs(self, force_remote=False):
        return self._task("refresh", self._refresh, force_remote)

    SOURCE_NAMES = {"adzuna": "Adzuna", "reed": "Reed", "arbeitnow": "Arbeitnow", "arbeitnow_uk": "Arbeitnow UK",
                    "remotive": "Remotive", "jobicy": "Jobicy", "jsearch": "Google Jobs", "careerjet": "Careerjet",
                    "jooble": "Jooble", "himalayas": "Himalayas", "remoteok": "Remote OK",
                    "weworkremotely": "We Work Remotely", "boards": "company career pages"}
    # Minimum hours between fetches, even when you press refresh (their fair use rules)
    MIN_GAP_HOURS = {"remotive": 1, "jobicy": 1, "himalayas": 12, "remoteok": 6, "weworkremotely": 6, "boards": 3}
    KEYLESS = sources.KEYLESS_SOURCES + ("himalayas", "remoteok", "weworkremotely", "boards")

    def location_rule(self, region):
        rule = (self.settings.get("location_rules") or {}).get(region)
        return rule if rule and rule.get("enabled") else None

    def adzuna_usage(self):
        today = datetime.now().strftime("%Y-%m-%d")
        return int(self.db.get_meta(f"adzuna_calls_{today}", 0)), int(self.db.get_meta("adzuna_calls_total", 0))

    def _count_adzuna_call(self):
        today = datetime.now().strftime("%Y-%m-%d")
        used_today, total = self.adzuna_usage()
        self.db.set_meta(f"adzuna_calls_{today}", used_today + 1)
        self.db.set_meta("adzuna_calls_total", total + 1)

    def calls_used(self, kind):
        today = datetime.now().strftime("%Y-%m-%d")
        return int(self.db.get_meta(f"{kind}_calls_{today}", 0)), int(self.db.get_meta(f"{kind}_calls_{today[:7]}", 0))

    def _spend(self, kind, daily, monthly=None):
        """Use one call from a source's allowance. False when it's used up."""
        today = datetime.now().strftime("%Y-%m-%d")
        day, month = self.calls_used(kind)
        if day >= daily or (monthly is not None and month >= monthly):
            return False
        self.db.set_meta(f"{kind}_calls_{today}", day + 1)
        self.db.set_meta(f"{kind}_calls_{today[:7]}", month + 1)
        return True

    def _rotate(self, key, step):
        """Where to start in the keyword list this time, so every search word gets a turn."""
        i = int(self.db.get_meta(f"rotate_{key}", 0))
        self.db.set_meta(f"rotate_{key}", i + step)
        return i

    def _public_ip(self):
        ip, day = self.db.get_meta("public_ip"), self.db.get_meta("public_ip_day")
        today = datetime.now().strftime("%Y-%m-%d")
        if not ip or day != today:
            ip = feeds.public_ip() or ip
            if ip:
                self.db.set_meta("public_ip", ip)
                self.db.set_meta("public_ip_day", today)
        return ip

    @staticmethod
    def _key_error(name, exc):
        detail = getattr(exc, "detail", "")
        if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403):
            why = f" They said: {detail}" if detail else ""
            return RuntimeError(f"{name} said no (code {exc.code}). Check the key in Settings.{why}")
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
            return RuntimeError(f"{name}: this month's free searches are used up")
        return exc

    def _due(self, kind, force):
        """Keyless feeds ask not to be polled often, so space them out."""
        last = float(self.db.get_meta(f"last_{kind}", 0))
        gap = self.MIN_GAP_HOURS.get(kind, 0)
        if kind == "remotive" and not force:
            gap = float(self.settings.get("remotive_refresh_hours", 12))
        return time.time() - last >= gap * 3600

    def _fetch(self, kind, arg, region, notes, problems):
        s = self.settings
        search = s["search"]
        if kind == "adzuna":
            app_id, app_key = config.get_secret("adzuna_app_id"), config.get_secret("adzuna_app_key")
            if not (app_id and app_key):
                problems.append("Add your Adzuna key in Settings for South African jobs")
                return []
            rule = self.location_rule(region)
            if rule:
                # Two searches: jobs near home, and remote jobs anywhere in the country
                searches = [("near " + rule.get("home", "home"),
                             dict(where=rule.get("home"), distance_km=rule.get("max_km", 60))),
                            ("remote", dict(must_have="remote"))]
                if not rule.get("allow_remote", True):
                    searches = searches[:1]
            else:
                searches = [("", {})]
            limit = int(s.get("adzuna_daily_limit", 2))
            jobs = []
            for label, extra in searches:
                used_today, _ = self.adzuna_usage()
                if used_today >= limit:
                    notes.append(f"Adzuna: daily limit of {limit} searches reached, so {arg.upper()} "
                                 f"{label} waits until tomorrow".replace("  ", " "))
                    break
                self._count_adzuna_call()
                try:
                    jobs += sources.fetch_adzuna(arg, region, search, app_id, app_key, **extra)
                except urllib.error.HTTPError as exc:
                    if exc.code in (401, 403, 429):
                        raise RuntimeError(f"Adzuna said no (code {exc.code}). Your test calls may be used up. "
                                           "Pick a plan on developer.adzuna.com or remove adzuna:za in Settings") from exc
                    raise
            return jobs
        if kind == "reed":
            key = config.get_secret("reed_api_key")
            if not key:
                problems.append("Add your free Reed key in Settings for UK jobs")
                return []
            return sources.fetch_reed(region, search, key)
        if kind in ("jsearch", "careerjet", "jooble"):
            key = config.get_secret(f"{kind}_api_key")
            if not key:
                return []  # optional source: skipped until you add its free key in Settings
            try:
                return self._fetch_keyed(kind, arg or "za", region, search, key, notes)
            except Exception as exc:
                raise self._key_error(self.SOURCE_NAMES[kind], exc) from exc
        if kind in self.KEYLESS:
            if not self._due(kind, force=self._force):
                return []
            words = feeds.search_words(search.get("keywords", []))
            if kind == "remotive":
                jobs = sources.fetch_remotive(region, search)
            elif kind == "jobicy":
                jobs = sources.fetch_jobicy(region, search)
            elif kind == "himalayas":
                jobs, seen = [], set()
                for kw in words[:8]:
                    for j in feeds.fetch_himalayas(region, search, kw):
                        if j["id"] not in seen:
                            seen.add(j["id"])
                            jobs.append(j)
                    time.sleep(0.5)
            elif kind == "remoteok":
                jobs = feeds.fetch_remoteok(region, search)
            elif kind == "weworkremotely":
                jobs = feeds.fetch_wwr(region, search)
            elif kind == "boards":
                jobs = []
                for spec in s.get("company_boards", []):
                    try:
                        jobs += feeds.fetch_board(spec, search)
                    except Exception as exc:
                        log.warning("career page %s failed: %s", spec, exc)
                        problems.append(f"Career page {spec}: {exc}")
                    time.sleep(0.3)
            else:
                jobs = sources.fetch_arbeitnow(kind, region, search)
            self.db.set_meta(f"last_{kind}", time.time())
            return jobs
        problems.append(f"Unknown source '{kind}' in {region}. Check Settings")
        return []

    def _fetch_keyed(self, kind, cc, region, search, key, notes):
        s = self.settings
        rule = self.location_rule(region)
        words = feeds.search_words(search.get("keywords", []))
        if not words:
            return []
        home = rule.get("home") if rule else None
        km = rule.get("max_km") if rule else None
        remote_ok = bool(rule and rule.get("allow_remote", True))
        jobs = []
        if kind == "jsearch":
            per = 2  # two searches a refresh: one near home, one remote
            start = self._rotate(f"jsearch_{cc}", per)
            for n, kw in enumerate(feeds.pick(words, start, per)):
                if not self._spend("jsearch", int(s.get("jsearch_daily_limit", 6)), 190):
                    notes.append("Google Jobs: today's searches are used up, more tomorrow")
                    break
                remote = remote_ok and n % 2 == 1
                jobs += feeds.fetch_jsearch(cc, region, search, key, feeds.jsearch_query(kw, rule, cc, remote),
                                            remote=remote)
        elif kind == "careerjet":
            per = int(s.get("careerjet_per_refresh", 4))
            start = self._rotate(f"careerjet_{cc}", per)
            ip = self._public_ip()
            for kw in feeds.pick(words, start, per):
                jobs += feeds.fetch_careerjet(cc, region, search, key, kw, location=home, radius_km=km, user_ip=ip)
                time.sleep(0.5)
            if remote_ok:
                kw = words[start % len(words)]
                jobs += feeds.fetch_careerjet(cc, region, search, key, f"remote {kw}", user_ip=ip)
        elif kind == "jooble":
            if not self._spend("jooble", int(s.get("jooble_daily_limit", 2))):
                return []
            start = self._rotate(f"jooble_{cc}", 6)
            phrase = ", ".join(feeds.pick(words, start, 6))  # Jooble takes several phrases at once
            jobs += feeds.fetch_jooble(cc, region, search, key, phrase,
                                       location=home or feeds.COUNTRY_NAMES.get(cc, ""), radius_km=km)
        return jobs

    def prune(self):
        """Remove untouched listings that no longer pass the filters (too weak a
        match, an excluded word in the title, or too old). Listings Claude
        rated 4 or 5 stay even if the keyword match is weak."""
        search = self.settings["search"]
        floor = sources.min_score(search)
        keep_days = float(search.get("keep_days", 45))
        drop = []
        for job in self.db.prune_candidates():
            if (not location.allowed(job, self.location_rule(job["region"]))
                    or sources.company_blocked(job.get("company"), search)):
                drop.append(job["id"])  # where you'd work beats a good fit score
                continue
            age = age_days(job["created"])
            if job["id"].startswith("alert:"):
                # Jobs from your own alerts don't need a search word, just no excluded or senior title
                score = alerts.alert_relevance(job["title"], job["description"], search)
                if score is None or (age is not None and age > keep_days):
                    drop.append(job["id"])
                continue
            score = sources.relevance(job["title"], job["description"], search)
            strong = (job.get("fit") or 0) >= 4 and not sources.excluded(job["title"], search)
            if not strong and (score < floor or (age is not None and age > keep_days)):
                drop.append(job["id"])
            elif score != job["relevance"]:
                self.db.update_job(job["id"], relevance=score)
        if drop:
            self.db.delete_jobs(drop)
            log.info("clean-up removed %d listings", len(drop))
            self.emit("jobs_changed", {"new": 0, "problems": [], "notes": []})
        return len(drop)

    def _check_landings(self, jobs):
        """Look up where each new Adzuna link really goes, so the card can say
        so and warn about paywalled sites. Nothing is dropped."""
        for j in jobs:
            old = self.db.get_job(j["id"])
            if old and old.get("via_site"):
                j["via_site"] = old.get("via_site")
            else:
                j["via_site"] = sources.landing_site(j.get("url"))
                time.sleep(0.3)
        return jobs

    def check_apply(self, job_id):
        """Easy Apply asks this first: will an application here reach the employer?"""
        job = self.db.get_job(job_id)
        if not job:
            return {"ok": None, "reason": "Job not found", "site": ""}
        res = sources.check_link(job.get("url"), self.settings["search"])
        if res.get("site") and not job.get("via_site"):
            self.db.update_job(job_id, via_site=res["site"])
        company = job.get("company") or ""
        query = f'"{job.get("title", "")}"' + ("" if company.lower().startswith("unknown") else f" {company}")
        res["search_url"] = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
        return res

    def check_saved_landings(self):
        return self._task("checking links", self._check_saved_landings)

    def _check_saved_landings(self):
        """One pass over Adzuna listings saved before the link check existed."""
        todo = [j for j in self.db.prune_candidates() if j.get("source") == "Adzuna" and not j.get("via_site")][:40]
        for j in todo:
            self.emit("progress", "Checking where job links lead")
            site = sources.landing_site(j.get("url"))
            if site:
                self.db.update_job(j["id"], via_site=site)
            time.sleep(0.3)
        self.prune()

    def block_company(self, company):
        company = (company or "").strip()
        if not company:
            return self.public_settings()
        search = self.settings["search"]
        names = search.setdefault("exclude_companies", [])
        if company.lower() not in (n.lower() for n in names):
            names.append(company)
        self.settings = config.save_settings(self.settings)
        self.prune()
        return self.public_settings()

    def _refresh(self, force_remote=False):
        s = self.settings
        self._force = force_remote
        self.prune()
        found, problems, notes = 0, [], []
        for region in s.get("region_order", []):
            for spec in s["regions"].get(region, []):
                kind, arg = sources.parse_spec(spec)
                label = self.SOURCE_NAMES.get(kind, kind) + (f" {arg.upper()}" if arg else "")
                self.emit("progress", f"Searching {region}: {label}")
                try:
                    jobs = self._fetch(kind, arg, region, notes, problems)
                    jobs = [j for j in jobs if j.get("region") in s["regions"]
                            and location.allowed(j, self.location_rule(j["region"]))
                            and not sources.company_blocked(j.get("company"), s["search"])]
                    if kind == "adzuna":
                        jobs = self._check_landings(jobs)
                    found += len(self.db.upsert_jobs(jobs))
                except Exception as exc:
                    log.warning("source %s failed: %s", spec, exc)
                    problems.append(f"{label}: {exc}")
                time.sleep(1)  # be polite to the APIs
        self.db.set_meta("last_refresh", time.time())
        self.emit("jobs_changed", {"new": found, "problems": sorted(set(problems)), "notes": notes})
        if s.get("use_claude", True):
            self.summarize_now()

    def _scoring_wanted(self):
        return (self.settings.get("use_claude", True) and "summaries" not in self.busy
                and time.time() >= self._summary_retry_at and self.db.count_missing_summary() > 0
                and ai.available())

    def summarize_now(self):
        return self._task("summaries", self._summarize)

    def _summarize(self):
        """Score every listing that has no summary yet, best matches first,
        until none are left. Stops and tries again later if Claude fails."""
        if not ai.available():
            return
        tried = set()
        while not self._stop.is_set():
            batch = [j for j in self.db.jobs_missing_summary(SUMMARY_BATCH * 4) if j["id"] not in tried][:SUMMARY_BATCH]
            if not batch:
                break
            self.emit("progress", f"Claude is scoring jobs: {self.db.count_missing_summary()} left")
            tried.update(j["id"] for j in batch)
            results = ai.summarize_jobs(batch, self.settings["profile"])
            if not results:
                self._summary_retry_at = time.time() + SUMMARY_RETRY_MINUTES * 60
                break
            for jid, val in results.items():
                self.db.update_job(jid, summary=val["summary"], fit=val["fit"])
            self.emit("jobs_changed", {"new": 0, "problems": [], "notes": []})
        if self.db.count_missing_summary():
            # Some were skipped or Claude stopped: wait before trying those again
            self._summary_retry_at = max(self._summary_retry_at, time.time() + SUMMARY_RETRY_MINUTES * 60)

    def list_jobs(self, region, view="open", query="", sort="newest"):
        statuses = {"open": ["new", "saved"], "saved": ["saved"], "dismissed": ["dismissed"]}.get(view)
        jobs = self.db.list_jobs(region=region, statuses=statuses, query=query or None, sort=sort)
        for j in jobs:
            if not j.get("summary"):
                j["summary_fallback"] = ai.fallback_summary(j)
            j["paywalled"] = sources.redirect_blocked(j.get("via_site"), self.settings["search"])
            j["description"] = None  # keep the bridge payload small
        return jobs

    def counts(self):
        return {
            "regions": self.db.region_counts(),
            "unseen": self.db.unseen_count(),
            "last_refresh": float(self.db.get_meta("last_refresh", 0)),
            "last_mail_check": float(self.db.get_meta("last_mail_check", 0)),
        }

    def set_status(self, job_id, status):
        fields = {"status": status}
        if status == "applied":
            job = self.db.get_job(job_id)
            if job and not job.get("applied_at"):
                fields["applied_at"] = now_iso()
        self.db.update_job(job_id, **fields)
        return self.db.get_job(job_id)

    def open_listing(self, job_id):
        job = self.db.get_job(job_id)
        if job and job.get("url"):
            webbrowser.open(job["url"])
            return True
        return False

    # ---------- easy apply ----------
    def draft_letter(self, job_id):
        job = self.db.get_job(job_id)
        if not job:
            raise ValueError("Job not found")
        if job.get("letter_path") and os.path.exists(job["letter_path"]):
            letter = Path(job["letter_path"]).read_text(encoding="utf-8")
        else:
            letter = ai.cover_letter(job, self.settings["profile"], self.cv_text(job["region"]))
            letter_path = self._save_letter(job, letter)
            self.db.update_job(job_id, letter_path=str(letter_path))
        cv = self.cv_for(job["region"])
        return {
            "job": {k: job[k] for k in ("id", "title", "company", "url", "region", "contact_email")},
            "letter": letter,
            "cv": cv,
            "cv_exists": bool(cv) and os.path.exists(cv),
            "can_draft": config.has_secret("gmail_app_password") and bool(self.settings.get("gmail_address")),
        }

    def _save_letter(self, job, letter):
        stamp = datetime.now().strftime("%Y-%m-%d")
        path = config.LETTERS_DIR / f"{stamp} {safe_name(job['company'], 30)} - {safe_name(job['title'])}.txt"
        path.write_text(letter, encoding="utf-8")
        return path

    def apply(self, job_id, letter, to_email=""):
        """Prepare the application. Never sends anything."""
        job = self.db.get_job(job_id)
        if not job:
            raise ValueError("Job not found")
        path = Path(job["letter_path"]) if job.get("letter_path") else self._save_letter(job, letter)
        path.write_text(letter, encoding="utf-8")
        cv = self.cv_for(job["region"])
        profile = self.settings["profile"]
        to_email = (to_email or "").strip()
        result = {"mode": "browser"}
        if to_email and config.has_secret("gmail_app_password") and self.settings.get("gmail_address"):
            subject = f"Application: {job['title']} - {profile.get('name') or ''}".strip(" -")
            msg = mail.build_application(self.settings["gmail_address"], to_email, subject, letter,
                                         cv if cv and os.path.exists(cv) else None)
            mail.save_draft(self.settings["gmail_address"], config.get_secret("gmail_app_password"), msg)
            webbrowser.open(mail.gmail_link(self.settings["gmail_address"]) + "#drafts")
            result = {"mode": "draft"}
            self.db.update_job(job_id, contact_email=to_email)
        else:
            copy_to_clipboard(letter)
            if job.get("url"):
                webbrowser.open(job["url"])
            if cv and os.path.exists(cv):
                reveal_file(cv)
        self.db.update_job(job_id, status="prepared", letter_path=str(path))
        return result

    # ---------- tracker ----------
    def check_mail(self):
        return self._task("email", self._check_mail)

    def _check_mail(self):
        address = self.settings.get("gmail_address")
        password = config.get_secret("gmail_app_password")
        self.db.set_meta("last_mail_check", time.time())
        if not (address and password):
            self.emit("counts", self.counts())
            return
        self.emit("progress", "Checking Gmail")
        last_uid = self.db.get_meta("last_uid")
        messages = mail.fetch_new(address, password, last_uid=last_uid)
        if messages:
            self.db.set_meta("last_uid", max(m["uid"] for m in messages))
        if self.settings.get("read_job_alerts", True):
            messages = self._read_alerts(messages)
        new = monitor.process(messages, self.db, ignore_senders=self._ignored_senders())
        self.emit("updates", new)

    def _read_alerts(self, messages):
        """Turn job alert emails into listings. Returns the other messages."""
        search, found, alert_ids = self.settings["search"], [], set()
        for m in messages:
            try:
                jobs = alerts.parse(m, search)
            except Exception:
                log.exception("could not read a job alert email")
                continue
            if jobs is not None:
                alert_ids.add(m.get("msg_id"))
                found += jobs
        found = [j for j in found if j["region"] in self.settings["regions"]
                 and location.allowed(j, self.location_rule(j["region"]))
                 and not sources.company_blocked(j.get("company"), search)]
        if found:
            new_ids = self.db.upsert_jobs(found)
            log.info("job alerts: %d jobs, %d new", len(found), len(new_ids))
            if new_ids:
                self.emit("jobs_changed", {"new": len(new_ids), "problems": [], "notes": []})
                if self.settings.get("use_claude", True):
                    self.summarize_now()
        return [m for m in messages if m.get("msg_id") not in alert_ids]

    def _ignored_senders(self):
        sites = self.settings.get("search", {}).get("blocked_redirects", [])
        return list(dict.fromkeys(monitor.IGNORE_SENDERS + [s for s in sites if s and s.strip()]))

    def ignore_update(self, update_id):
        """The "Not about this job" button: hide the email and undo the status
        change it made, unless another email still backs that status up."""
        u = self.db.get_update(update_id)
        if not u:
            return False
        self.db.hide_update(update_id)
        job_id, made = u.get("job_id"), monitor.STATUS_FOR_KIND.get(u.get("kind"))
        if job_id and made:
            job = self.db.get_job(job_id)
            backed = any(monitor.STATUS_FOR_KIND.get(x.get("kind")) == made for x in self.db.updates_for(job_id))
            if job and job.get("status") == made and not backed:
                self.db.update_job(job_id, status=u.get("prev_status") or "applied")
        self.emit("counts", self.counts())
        return True

    def _clean_updates(self):
        """Undo matches made by emails from job ad sites (older versions let
        their marketing mail through)."""
        for u in self.db.updates_from(self._ignored_senders()):
            self.ignore_update(u["id"])

    def tracker(self):
        apps = self.db.applications()
        address = self.settings.get("gmail_address")

        def linked(ups):
            for u in ups:
                msg_id = u.get("msg_id") or ""
                u["gmail_url"] = mail.gmail_link(address, u.get("gmail_id"),
                                                 None if msg_id.startswith("uid-") else msg_id)
            return ups
        for a in apps:
            a["updates"] = linked(self.db.updates_for(a["id"]))
            a["description"] = None
        return {"applications": apps, "other": linked(self.db.unmatched_updates())}

    def mark_seen(self):
        self.db.mark_updates_seen()
        return True

    def test_gmail(self):
        address = self.settings.get("gmail_address")
        password = config.get_secret("gmail_app_password")
        if not (address and password):
            return "Add your Gmail address and app password first"
        imap = mail.connect(address, password)
        imap.logout()
        return "ok"
