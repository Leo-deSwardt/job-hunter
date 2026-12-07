"""End-to-end test of the JobHunter service with the network, Claude,
Gmail and the browser all replaced by fakes."""
import copy
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hunter import ai, config, feeds, mail, service, sources  # noqa: E402
from test_core import ADZUNA_SAMPLE, REMOTIVE_SAMPLE  # noqa: E402

SECRETS = {"adzuna_app_id": "id", "adzuna_app_key": "key", "gmail_app_password": "abcd efgh ijkl mnop"}


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.patches = [
            mock.patch.object(config, "DATA_DIR", base),
            mock.patch.object(config, "SETTINGS_PATH", base / "settings.json"),
            mock.patch.object(config, "DB_PATH", base / "jobs.db"),
            mock.patch.object(config, "LETTERS_DIR", base / "applications"),
            mock.patch.object(config, "PROFILE_SEED", base / "none.json"),
            mock.patch.object(config, "get_secret", lambda name: SECRETS.get(name, "")),
            mock.patch.object(config, "has_secret", lambda name: bool(SECRETS.get(name))),
            mock.patch.object(service.webbrowser, "open", lambda url: None),
            mock.patch.object(service, "reveal_file", lambda path: None),
            mock.patch.object(service, "copy_to_clipboard", lambda text: True),
            mock.patch.object(sources, "landing_site", lambda url: None),  # no network in tests
        ]
        for p in self.patches:
            p.start()
        self.events = []
        self.done = threading.Event()
        self.hunter = service.JobHunter(emit=self._emit)
        self.hunter.settings["regions"] = {"South Africa": ["za"], "Remote": ["remotive"]}
        self.hunter.settings["region_order"] = ["South Africa", "Remote"]
        self.hunter.settings["gmail_address"] = "me@gmail.com"
        self.hunter.settings["location_rules"] = {}  # location tests switch it on themselves
        cv = Path(self.tmp.name) / "cv.pdf"
        cv.write_bytes(b"%PDF test")
        self.hunter.settings["profile"].update({"name": "Leo", "cv_sa": str(cv), "cv_uk": str(cv)})

    def tearDown(self):
        self.hunter.db.conn.close()
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _emit(self, kind, payload=None):
        self.events.append((kind, payload))
        if kind == "busy" and not payload:
            self.done.set()

    def _wait(self):
        self.assertTrue(self.done.wait(10), "background task did not finish")
        self.done.clear()

    def test_refresh_summarize_apply_and_track(self):
        search = self.hunter.settings["search"]
        fake_summaries = lambda jobs, profile: {j["id"]: {"summary": "Short summary", "fit": 4} for j in jobs}
        with mock.patch.object(sources, "fetch_adzuna",
                               lambda c, r, s, i, k, **kw: sources.parse_adzuna(ADZUNA_SAMPLE, c, r, search)), \
             mock.patch.object(sources, "fetch_remotive",
                               lambda r, s: sources.parse_remotive(REMOTIVE_SAMPLE, r, s)), \
             mock.patch.object(ai, "available", lambda: True), \
             mock.patch.object(ai, "summarize_jobs", fake_summaries), \
             mock.patch.object(service.time, "sleep", lambda s: None):
            self.assertTrue(self.hunter.refresh_jobs(force_remote=True))
            self._wait()

        za = self.hunter.list_jobs("South Africa")
        self.assertEqual(len(za), 2)
        self.assertEqual(za[0]["summary"], "Short summary")
        self.assertEqual(len(self.hunter.list_jobs("Remote")), 1)
        self.assertEqual(self.hunter.counts()["regions"], {"South Africa": 2, "Remote": 1})

        # Easy Apply: letter from Claude, then a Gmail draft with the CV
        with mock.patch.object(ai, "cover_letter", lambda job, profile, cv: "Dear Hiring Manager,\nHello"):
            draft = self.hunter.draft_letter("adzuna:123")
        self.assertEqual(draft["job"]["contact_email"], "jobs@roboco.co.za")
        self.assertTrue(draft["cv_exists"] and draft["can_draft"])
        self.assertTrue(Path(self.hunter.db.get_job("adzuna:123")["letter_path"]).exists())

        saved = {}
        with mock.patch.object(mail, "save_draft", lambda a, p, msg: saved.update(msg=msg, pw=p)):
            result = self.hunter.apply("adzuna:123", "Dear Hiring Manager,\nEdited", "jobs@roboco.co.za")
        self.assertEqual(result["mode"], "draft")
        self.assertEqual(saved["msg"]["To"], "jobs@roboco.co.za")
        self.assertIn("Edited", saved["msg"].get_body(("plain",)).get_content())
        self.assertEqual(self.hunter.db.get_job("adzuna:123")["status"], "prepared")

        # Without an email address it falls back to the website route
        self.assertEqual(self.hunter.apply("remotive:1", "Letter", "")["mode"], "browser")

        self.hunter.set_status("adzuna:123", "applied")
        self.assertTrue(self.hunter.db.get_job("adzuna:123")["applied_at"])

        # Tracker: an interview email arrives
        inbox = [{"uid": 7, "msg_id": "<x>", "sender": "RoboCo HR <hr@roboco.co.za>",
                  "subject": "Interview for Junior Robotics Engineer", "body": "Please book a time.",
                  "date": "2026-12-07T09:00:00"}]
        with mock.patch.object(mail, "fetch_new", lambda a, p, last_uid=None: inbox):
            self.assertTrue(self.hunter.check_mail())
            self._wait()
        self.assertEqual(self.hunter.db.get_meta("last_uid"), "7")
        self.assertEqual(self.hunter.db.get_job("adzuna:123")["status"], "interview")
        tracker = self.hunter.tracker()
        app = next(a for a in tracker["applications"] if a["id"] == "adzuna:123")
        self.assertEqual(app["updates"][0]["kind"], "interview")
        self.assertEqual(self.hunter.counts()["unseen"], 1)
        self.assertTrue(any(k == "updates" and p for k, p in self.events))

    def test_missing_adzuna_key_is_reported(self):
        with mock.patch.object(config, "get_secret", lambda name: ""), \
             mock.patch.object(sources, "fetch_remotive", lambda r, s: []), \
             mock.patch.object(service.time, "sleep", lambda s: None):
            self.hunter.refresh_jobs()
            self._wait()
        changed = [p for k, p in self.events if k == "jobs_changed"][-1]
        self.assertIn("Add your Adzuna key in Settings for South African jobs", changed["problems"])

    def test_adzuna_daily_limit_protects_test_calls(self):
        calls = []
        self.hunter.settings["regions"] = {"South Africa": ["adzuna:za"], "UK": ["adzuna:gb"]}
        self.hunter.settings["region_order"] = ["South Africa", "UK"]
        self.hunter.settings["adzuna_daily_limit"] = 2
        with mock.patch.object(sources, "fetch_adzuna", lambda c, r, s, i, k, **kw: calls.append(c) or []), \
             mock.patch.object(service.time, "sleep", lambda s: None):
            for _ in range(3):
                self.hunter.refresh_jobs()
                self._wait()
        self.assertEqual(calls, ["za", "gb"])  # only 2 calls in a day, then it waits
        self.assertEqual(self.hunter.adzuna_usage(), (2, 2))
        last = [p for k, p in self.events if k == "jobs_changed"][-1]
        self.assertTrue(any("daily limit" in n for n in last["notes"]))

    def test_keyless_feeds_are_spaced_out(self):
        calls = []
        self.hunter.settings["regions"] = {"Remote": ["jobicy"]}
        self.hunter.settings["region_order"] = ["Remote"]
        with mock.patch.object(sources, "fetch_jobicy", lambda r, s: calls.append(r) or []), \
             mock.patch.object(service.time, "sleep", lambda s: None):
            self.hunter.refresh_jobs(force_remote=True)
            self._wait()
            self.hunter.refresh_jobs(force_remote=True)
            self._wait()
        self.assertEqual(len(calls), 1)  # Jobicy asks for at most one pass an hour

    def _add_jobs(self, n, region="UK"):
        from hunter.db import now_iso
        jobs = [{"id": f"t:{i}", "source": "Test", "region": region, "country": "gb", "title": f"Robotics Engineer {i}",
                 "company": f"Firm {i}", "location": "Leeds", "url": "https://example.com", "description": "python plc",
                 "relevance": 5, "created": now_iso()} for i in range(n)]
        self.hunter.db.upsert_jobs(jobs)

    def test_scoring_keeps_going_until_all_are_done(self):
        self._add_jobs(45)
        calls = []

        def fake(jobs, profile):
            calls.append(len(jobs))
            return {j["id"]: {"summary": "ok", "fit": 3} for j in jobs if j["id"] != "t:7"}  # Claude skips one
        with mock.patch.object(ai, "available", lambda: True), mock.patch.object(ai, "summarize_jobs", fake):
            self.hunter.summarize_now()
            self._wait()
        self.assertEqual(calls, [20, 20, 5])
        self.assertEqual(self.hunter.db.count_missing_summary(), 1)
        with mock.patch.object(ai, "available", lambda: True):
            self.assertFalse(self.hunter._scoring_wanted())  # the skipped one waits before a retry

    def test_scoring_stops_when_claude_fails(self):
        self._add_jobs(30)
        calls = []
        with mock.patch.object(ai, "available", lambda: True), \
             mock.patch.object(ai, "summarize_jobs", lambda jobs, p: calls.append(1) or {}):
            self.hunter.summarize_now()
            self._wait()
        self.assertEqual(len(calls), 1)
        self.assertGreater(self.hunter._summary_retry_at, 0)

    def test_prune_removes_weak_old_and_excluded_listings(self):
        from hunter.db import now_iso
        base = {"source": "Test", "region": "UK", "country": "gb", "location": "Leeds", "url": "u", "relevance": 1}
        self.hunter.db.upsert_jobs([
            dict(base, id="keep", title="Graduate Robotics Engineer", company="A", description="python", created=now_iso()),
            dict(base, id="weak", title="Maintenance Fitter", company="B", description="some python", created=now_iso()),
            dict(base, id="rater", title="AI Response Rater", company="C", description="python ai", created=now_iso()),
            dict(base, id="old", title="Robotics Engineer", company="D", description="plc", created="2026-01-01T00:00:00Z"),
            dict(base, id="rated", title="Maintenance Technician", company="E", description="plc", created=now_iso()),
            dict(base, id="saved", title="Shop Assistant", company="F", description="python", created=now_iso()),
        ])
        self.hunter.db.update_job("rated", fit=5)
        self.hunter.db.update_job("saved", status="saved")
        self.assertEqual(self.hunter.prune(), 3)
        left = {j["id"] for j in self.hunter.db.list_jobs()}
        self.assertEqual(left, {"keep", "rated", "saved"})
        self.assertGreater(self.hunter.db.get_job("keep")["relevance"], 1)

    def test_age_days(self):
        self.assertAlmostEqual(service.age_days(service.datetime.now(service.timezone.utc).isoformat()), 0, places=2)
        self.assertGreater(service.age_days("2026-01-01 10:00:00"), 300)
        self.assertIsNone(service.age_days("not a date"))

    def test_south_africa_location_rule(self):
        rule = dict(config.DEFAULTS["location_rules"]["South Africa"])
        self.hunter.settings["location_rules"] = {"South Africa": rule}
        self.hunter.settings["regions"] = {"South Africa": ["adzuna:za"]}
        self.hunter.settings["region_order"] = ["South Africa"]
        self.hunter.settings["adzuna_daily_limit"] = 5
        calls = []
        base = {"title": "Junior Robotics Engineer", "company": {"display_name": "Co"}, "redirect_url": "u",
                "description": "PLC and robotics", "salary_min": 300000, "salary_max": 300000,
                "salary_is_predicted": "0", "created": "2026-12-06T09:00:00Z"}

        def fake(c, r, s, i, k, **kw):
            calls.append(kw)
            data = {"results": [
                dict(base, id="near", company={"display_name": "Paarl Co"}, location={"display_name": "Paarl, Western Cape"},
                     latitude=-33.73, longitude=18.97),
                dict(base, id="far", company={"display_name": "Jhb Co"}, location={"display_name": "Sandton, Gauteng"},
                     latitude=-26.10, longitude=28.05),
                dict(base, id="remote", title="Remote Robotics Engineer", company={"display_name": "Rem Co"},
                     location={"display_name": "Johannesburg, Gauteng"}, latitude=-26.2, longitude=28.0),
            ]}
            return sources.parse_adzuna(data, c, r, s)
        with mock.patch.object(sources, "fetch_adzuna", fake), mock.patch.object(service.time, "sleep", lambda s: None):
            self.hunter.refresh_jobs()
            self._wait()
        self.assertEqual(calls, [{"where": "Stellenbosch", "distance_km": 60}, {"must_have": "remote"}])
        kept = {j["id"] for j in self.hunter.db.list_jobs()}
        self.assertEqual(kept, {"adzuna:near", "adzuna:remote"})

        # Listings already saved from before the rule: far away ones go, saved ones stay
        from hunter.db import now_iso
        old = {"source": "Test", "region": "South Africa", "country": "za", "url": "u", "relevance": 5,
               "description": "plc", "created": now_iso()}
        self.hunter.db.upsert_jobs([
            dict(old, id="pta", title="Automation Engineer", company="P24", location="Pretoria, Gauteng"),
            dict(old, id="ct", title="Automation Engineer", company="CT", location="Bellville, Cape Town"),
            dict(old, id="wc", title="Automation Engineer", company="WC", location="Western Cape"),
            dict(old, id="kept", title="Automation Engineer", company="K", location="Durban"),
        ])
        self.hunter.db.update_job("pta", fit=5)
        self.hunter.db.update_job("kept", status="saved")
        self.hunter.prune()
        left = {j["id"] for j in self.hunter.db.list_jobs()}
        self.assertNotIn("pta", left)
        self.assertTrue({"ct", "wc", "kept"} <= left)

    def test_paywalled_adverts_stay_but_are_marked(self):
        self.hunter.settings["regions"] = {"South Africa": ["adzuna:za"]}
        self.hunter.settings["region_order"] = ["South Africa"]
        search = self.hunter.settings["search"]
        sample = {"results": [
            dict(ADZUNA_SAMPLE["results"][0], id="1", redirect_url="https://www.adzuna.co.za/land/ad/1"),
            dict(ADZUNA_SAMPLE["results"][0], id="2", title="Graduate Robotics Engineer",
                 company={"display_name": "Paywall Co"}, redirect_url="https://www.adzuna.co.za/land/ad/2"),
        ]}
        sites = {"https://www.adzuna.co.za/land/ad/1": "PNet", "https://www.adzuna.co.za/land/ad/2": "Jobbi"}
        with mock.patch.object(sources, "fetch_adzuna", lambda c, r, s, i, k, **kw: sources.parse_adzuna(sample, c, r, search)), \
             mock.patch.object(sources, "landing_site", lambda url: sites.get(url)), \
             mock.patch.object(service.time, "sleep", lambda s: None):
            self.hunter.refresh_jobs()
            self._wait()
        jobs = {j["id"]: j for j in self.hunter.list_jobs("South Africa")}
        self.assertEqual(set(jobs), {"adzuna:1", "adzuna:2"})
        self.assertFalse(jobs["adzuna:1"]["paywalled"])
        self.assertTrue(jobs["adzuna:2"]["paywalled"])
        # Easy Apply checks first and offers a search for the original advert
        with mock.patch.object(sources, "check_link", lambda url, search: {"ok": False, "site": "Jobbi",
                                                                           "reason": "paid site"}):
            res = self.hunter.check_apply("adzuna:2")
        self.assertFalse(res["ok"])
        self.assertTrue(res["search_url"].startswith("https://www.google.com/search?q=%22Graduate+Robotics+Engineer%22"))

    def test_block_company_hides_its_jobs(self):
        self._add_jobs(3)
        self.hunter.block_company("Firm 1")
        left = {j["company"] for j in self.hunter.db.list_jobs()}
        self.assertEqual(left, {"Firm 0", "Firm 2"})
        self.assertIn("Firm 1", self.hunter.settings["search"]["exclude_companies"])

    def _applied_job(self):
        base = {"source": "Adzuna", "region": "South Africa", "country": "za", "location": "Cape Town", "url": "u"}
        self.hunter.db.upsert_jobs([dict(base, id="j1", title="Mechatronics Engineer",
                                         company="Exceed Human Resource Consultants", description="plc")])
        self.hunter.db.update_job("j1", status="applied")

    def test_not_about_this_job_undoes_the_status(self):
        from hunter import monitor
        self._applied_job()
        monitor.process([{"msg_id": "<x>", "sender": "Exceed HR <jobs@exceedhr.co.za>",
                          "subject": "Mechatronics Engineer", "body": "Can we book an interview?",
                          "date": "2026-12-07"}], self.hunter.db)
        self.assertEqual(self.hunter.db.get_job("j1")["status"], "interview")
        uid = self.hunter.db.updates_for("j1")[0]["id"]
        self.assertTrue(self.hunter.ignore_update(uid))
        self.assertEqual(self.hunter.db.get_job("j1")["status"], "applied")
        self.assertEqual(self.hunter.db.updates_for("j1"), [])
        self.assertEqual(self.hunter.db.unmatched_updates(), [])

    def test_old_job_site_match_is_cleaned_up(self):
        # What an older version stored for Leo: a JobLeads email set the job to interview
        self._applied_job()
        self.hunter.db.add_update("j1", "gmail", "2026-12-07T18:58:35+00:00",
                                  "Jan Hendrik von Ahlen | JobLeads <jvonahlen@jobs.jobleads.com>",
                                  "Welcome, Leo", "...", "interview", "<old>")
        self.hunter.db.update_job("j1", status="interview")
        self.hunter._clean_updates()
        self.assertEqual(self.hunter.db.get_job("j1")["status"], "applied")
        self.assertEqual(self.hunter.db.updates_for("j1"), [])

    def test_old_settings_are_upgraded(self):
        import json
        config.SETTINGS_PATH.write_text(json.dumps({"regions": {"Europe": ["de", "nl", "fr"]}}), encoding="utf-8")
        settings = config.load_settings()
        self.assertEqual(settings["regions"], config.DEFAULT_REGIONS)
        self.assertEqual(settings["settings_version"], config.SETTINGS_VERSION)
        self.assertIn("architect", settings["search"]["senior_words"])
        saved = json.loads(config.SETTINGS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved["regions"]["Europe"], ["arbeitnow"])

    def test_version_3_settings_get_the_new_sources(self):
        import json
        old = {"settings_version": 3, "regions": {"South Africa": ["adzuna:za"], "UK": ["reed"], "Remote": ["remotive"]},
               "search": {"exclude_companies": ["Placements24", "Spam Ltd"]}}
        config.SETTINGS_PATH.write_text(json.dumps(old), encoding="utf-8")
        s = config.load_settings()
        self.assertEqual(s["regions"]["South Africa"], ["jsearch:za", "careerjet:za", "jooble:za", "boards", "adzuna:za"])
        self.assertEqual(s["regions"]["UK"], ["reed", "careerjet:gb"])
        self.assertEqual(s["regions"]["Remote"], ["remotive", "himalayas", "remoteok", "weworkremotely"])
        self.assertEqual(s["search"]["exclude_companies"], ["Spam Ltd"])
        self.assertTrue(s["company_boards"])

    def test_keyed_sources_wait_for_a_key_and_respect_limits(self):
        self.hunter.settings["regions"] = {"South Africa": ["jsearch:za"]}
        self.hunter.settings["region_order"] = ["South Africa"]
        self.hunter.settings["jsearch_daily_limit"] = 3
        self.hunter.settings["location_rules"] = copy.deepcopy(config.DEFAULTS["location_rules"])
        calls = []

        def fake(cc, region, search, key, query, remote=False):
            calls.append((query, remote))
            n = str(len(calls))
            return feeds.parse_jsearch({"data": [dict(JSEARCH_ONE, job_id=n, job_title="Junior Automation Engineer " + n)]},
                                       cc, region, search)
        with mock.patch.object(feeds, "fetch_jsearch", fake), mock.patch.object(service.time, "sleep", lambda s: None):
            self.hunter.refresh_jobs()   # no key yet: skipped quietly
            self._wait()
            self.assertEqual(calls, [])
            SECRETS["jsearch_api_key"] = "k"
            try:
                for _ in range(2):
                    self.hunter.refresh_jobs()
                    self._wait()
            finally:
                SECRETS.pop("jsearch_api_key")
        self.assertEqual(len(calls), 3)  # daily limit of 3, two searches per refresh
        self.assertEqual([r for _, r in calls], [False, True, False])
        self.assertNotEqual(calls[0][0], calls[2][0])  # the search word rotates
        self.assertEqual(len(self.hunter.list_jobs("South Africa")), 3)

    def test_job_alert_emails_become_listings(self):
        from test_core import LINKEDIN_ALERT_HTML
        alert = {"uid": 10, "msg_id": "<alert@x>", "sender": "LinkedIn <jobalerts-noreply@linkedin.com>",
                 "subject": "New jobs", "date": "2026-12-07T09:00:00+00:00", "body": "", "html": LINKEDIN_ALERT_HTML,
                 "gmail_id": "abc"}
        reply = {"uid": 11, "msg_id": "<r@x>", "sender": "LinkedIn <messages-noreply@linkedin.com>",
                 "subject": "Thandi sent you a message", "date": "2026-12-07T09:05:00+00:00",
                 "body": "Hi Leo, are you open to a role?", "html": "", "gmail_id": "1a2517c5253082d1"}
        with mock.patch.object(mail, "fetch_new", lambda *a, **k: [alert, reply]), \
             mock.patch.object(service.JobHunter, "summarize_now", lambda self: None):
            self.hunter._check_mail()
        sa = {j["id"] for j in self.hunter.list_jobs("South Africa")}
        self.assertIn("alert:linkedin:4012345678", sa)
        self.assertIn("alert:linkedin:4077777777", sa)  # Brackenfell is near home
        self.assertNotIn("alert:linkedin:4055555555", sa)
        other = self.hunter.tracker()["other"]
        self.assertEqual([u["subject"] for u in other], ["Thandi sent you a message"])  # the alert isn't a message
        self.assertEqual(other[0]["gmail_url"], "https://mail.google.com/mail/?authuser=me@gmail.com#all/1a2517c5253082d1")
        # Alert jobs survive the clean-up even without a search word in the title
        self.hunter.prune()
        self.assertIn("alert:linkedin:4077777777", {j["id"] for j in self.hunter.list_jobs("South Africa")})


JSEARCH_ONE = {"job_title": "Junior Automation Engineer", "employer_name": "Acme", "job_city": "Paarl",
               "job_country": "ZA", "job_description": "plc python", "job_apply_link": "https://acme.example/1"}


if __name__ == "__main__":
    unittest.main()
