"""SQLite storage for job listings, applications and email updates."""
import sqlite3
import threading
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,            -- "<source>:<source id>"
    source TEXT, region TEXT, country TEXT,
    title TEXT, company TEXT, location TEXT, url TEXT, description TEXT,
    salary_min REAL, salary_max REAL, salary_text TEXT, currency TEXT,
    salary_predicted INTEGER DEFAULT 0,
    net_min REAL, net_max REAL, tax_note TEXT,
    summary TEXT, fit INTEGER, relevance REAL DEFAULT 0,
    contact_email TEXT,
    created TEXT, fetched_at TEXT,
    status TEXT DEFAULT 'new',      -- new, saved, dismissed, prepared, applied, interview, offer, rejected
    applied_at TEXT, letter_path TEXT, notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_region ON jobs(region, status);
CREATE TABLE IF NOT EXISTS updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT, source TEXT, received_at TEXT, sender TEXT, subject TEXT,
    snippet TEXT, kind TEXT, seen INTEGER DEFAULT 0, msg_id TEXT UNIQUE,
    prev_status TEXT,               -- job status before this email changed it, so it can be undone
    gmail_id TEXT                   -- Gmail's own id, for the Open email link
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

APPLIED_STATES = ("prepared", "applied", "interview", "offer", "rejected")


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(jobs)")}
            if "via_site" not in cols:  # added Dec 2026: where an Adzuna link really goes
                self.conn.execute("ALTER TABLE jobs ADD COLUMN via_site TEXT")
            ucols = {r["name"] for r in self.conn.execute("PRAGMA table_info(updates)")}
            if "prev_status" not in ucols:  # added Dec 2026: lets a wrong match be undone
                self.conn.execute("ALTER TABLE updates ADD COLUMN prev_status TEXT")
            if "gmail_id" not in ucols:  # added Dec 2026: opens the email straight from the tracker
                self.conn.execute("ALTER TABLE updates ADD COLUMN gmail_id TEXT")
            self.conn.commit()

    # --- meta ---
    def get_meta(self, key, default=None):
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key, value):
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value)))
            self.conn.commit()

    # --- jobs ---
    def upsert_jobs(self, jobs):
        """Insert new jobs; refresh listing fields of known ones but keep the
        user's status, notes and AI summary. Returns the ids that were new."""
        new_ids = []
        cols = ["source", "region", "country", "title", "company", "location", "url", "description",
                "salary_min", "salary_max", "salary_text", "currency", "salary_predicted",
                "net_min", "net_max", "tax_note", "relevance", "contact_email", "created", "via_site"]
        with self.lock:
            for j in jobs:
                exists = self.conn.execute("SELECT 1 FROM jobs WHERE id=?", (j["id"],)).fetchone()
                if not exists and self.conn.execute(
                        "SELECT 1 FROM jobs WHERE lower(title)=lower(?) AND lower(company)=lower(?) AND region=?",
                        (j.get("title"), j.get("company"), j.get("region"))).fetchone():
                    continue  # same job already found through another site
                if exists:
                    sets = ", ".join(f"{c}=?" for c in cols)
                    self.conn.execute(f"UPDATE jobs SET {sets}, fetched_at=? WHERE id=?",
                                      [j.get(c) for c in cols] + [now_iso(), j["id"]])
                else:
                    self.conn.execute(
                        f"INSERT INTO jobs(id, {', '.join(cols)}, fetched_at) VALUES(?, {', '.join('?' * len(cols))}, ?)",
                        [j["id"]] + [j.get(c) for c in cols] + [now_iso()])
                    new_ids.append(j["id"])
            self.conn.commit()
        return new_ids

    def get_job(self, job_id):
        with self.lock:
            row = self.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def update_job(self, job_id, **fields):
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE jobs SET {sets} WHERE id=?", list(fields.values()) + [job_id])
            self.conn.commit()

    def list_jobs(self, region=None, statuses=None, query=None, sort="newest", limit=300):
        sql = "SELECT * FROM jobs WHERE 1=1"
        args = []
        if region:
            sql += " AND region=?"
            args.append(region)
        if statuses:
            sql += f" AND status IN ({', '.join('?' * len(statuses))})"
            args += list(statuses)
        if query:
            sql += " AND (title LIKE ? OR company LIKE ? OR location LIKE ? OR description LIKE ?)"
            args += [f"%{query}%"] * 4
        order = {
            "newest": "created DESC",
            "fit": "COALESCE(fit, 0) DESC, relevance DESC, created DESC",
            "pay": "COALESCE(salary_max, salary_min, 0) DESC",
        }.get(sort, "created DESC")
        sql += f" ORDER BY {order} LIMIT ?"
        args.append(limit)
        with self.lock:
            rows = self.conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def prune_candidates(self):
        """Untouched listings that a clean-up may remove."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, source, region, title, company, location, description, url, created, relevance, fit, "
                "via_site FROM jobs "
                "WHERE status='new' AND letter_path IS NULL").fetchall()
        return [dict(r) for r in rows]

    def delete_jobs(self, ids):
        with self.lock:
            self.conn.executemany("DELETE FROM jobs WHERE id=? AND status='new'", [(i,) for i in ids])
            self.conn.commit()

    def count_missing_summary(self):
        with self.lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS n FROM jobs WHERE summary IS NULL AND status != 'dismissed'").fetchone()
        return row["n"]

    def jobs_missing_summary(self, limit=20):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM jobs WHERE summary IS NULL AND status != 'dismissed' "
                "ORDER BY relevance DESC, created DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def region_counts(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT region, COUNT(*) AS n FROM jobs WHERE status IN ('new', 'saved') GROUP BY region").fetchall()
        return {r["region"]: r["n"] for r in rows}

    def applications(self):
        with self.lock:
            rows = self.conn.execute(
                f"SELECT * FROM jobs WHERE status IN ({', '.join('?' * len(APPLIED_STATES))}) "
                "ORDER BY COALESCE(applied_at, fetched_at) DESC", APPLIED_STATES).fetchall()
        return [dict(r) for r in rows]

    # --- updates ---
    def add_update(self, job_id, source, received_at, sender, subject, snippet, kind, msg_id, prev_status=None,
                   gmail_id=None):
        with self.lock:
            try:
                self.conn.execute(
                    "INSERT INTO updates(job_id, source, received_at, sender, subject, snippet, kind, msg_id, "
                    "prev_status, gmail_id) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (job_id, source, received_at, sender, subject, snippet, kind, msg_id, prev_status, gmail_id))
                self.conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False  # already stored

    def updates_for(self, job_id):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM updates WHERE job_id=? ORDER BY received_at DESC", (job_id,)).fetchall()
        return [dict(r) for r in rows]

    def unmatched_updates(self, limit=50):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM updates WHERE job_id IS NULL AND kind != 'ignored' "
                "ORDER BY received_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_update(self, update_id):
        with self.lock:
            row = self.conn.execute("SELECT * FROM updates WHERE id=?", (update_id,)).fetchone()
        return dict(row) if row else None

    def hide_update(self, update_id):
        """Unlink an email from its job and hide it. The row stays so the
        same email is not picked up again on the next Gmail check."""
        with self.lock:
            self.conn.execute("UPDATE updates SET job_id=NULL, kind='ignored', seen=1 WHERE id=?", (update_id,))
            self.conn.commit()

    def updates_from(self, sender_words):
        """Visible updates whose sender contains any of the given words."""
        words = [w.lower().replace(" ", "") for w in sender_words if w and w.strip()]
        with self.lock:
            rows = self.conn.execute("SELECT * FROM updates WHERE kind != 'ignored'").fetchall()
        return [dict(r) for r in rows
                if any(w in (r["sender"] or "").lower().replace(" ", "") for w in words)]

    def unseen_count(self):
        with self.lock:
            row = self.conn.execute("SELECT COUNT(*) AS n FROM updates WHERE seen=0").fetchone()
        return row["n"]

    def mark_updates_seen(self):
        with self.lock:
            self.conn.execute("UPDATE updates SET seen=1 WHERE seen=0")
            self.conn.commit()
