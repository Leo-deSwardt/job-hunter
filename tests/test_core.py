"""Self tests for the core logic. No network, no real settings touched.
Run:  .venv\\Scripts\\python -m unittest discover -s tests"""
import email
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hunter import location, mail, monitor, sources, tax  # noqa: E402
from hunter.config import DEFAULTS, _merge  # noqa: E402
from hunter.db import DB  # noqa: E402
from hunter.service import docx_text, safe_name  # noqa: E402

SEARCH = DEFAULTS["search"]


class TaxTests(unittest.TestCase):
    def test_sa_below_threshold_pays_no_tax(self):
        self.assertEqual(tax.sa_income_tax(90_000), 0)
        self.assertAlmostEqual(tax.sa_income_tax(99_000), 0, places=2)

    def test_sa_second_bracket(self):
        # 44 118 + 26% of (300 000 - 245 100) - 17 820 rebate
        self.assertAlmostEqual(tax.sa_income_tax(300_000), 40_572, places=2)

    def test_sa_uif_is_capped(self):
        self.assertAlmostEqual(tax.sa_uif(300_000), 177.12 * 12, places=2)
        self.assertAlmostEqual(tax.sa_uif(120_000), 1_200, places=2)

    def test_sa_net(self):
        net, note = tax.net_annual("za", 300_000)
        self.assertAlmostEqual(net, 300_000 - 40_572 - 2_125.44, places=2)
        self.assertIn("SARS", note)

    def test_uk_basic_rate(self):
        self.assertAlmostEqual(tax.uk_income_tax(30_000), 3_486, places=2)
        self.assertAlmostEqual(tax.uk_ni(30_000), 1_394.4, places=2)

    def test_uk_higher_rate(self):
        self.assertAlmostEqual(tax.uk_income_tax(60_000), 11_432, places=2)
        self.assertAlmostEqual(tax.uk_ni(60_000), 3_210.6, places=2)

    def test_uk_allowance_taper(self):
        self.assertAlmostEqual(tax.uk_income_tax(110_000), 33_432, places=2)
        self.assertAlmostEqual(tax.uk_income_tax(125_140), 42_516, places=2)

    def test_europe_is_rough(self):
        net, note = tax.net_annual("de", 50_000)
        self.assertAlmostEqual(net, 50_000 * (1 - 0.387), places=2)
        self.assertIn("rough", note)

    def test_unknown_country(self):
        self.assertEqual(tax.net_annual("remote", 50_000)[0], None)
        self.assertEqual(tax.net_annual("za", None)[0], None)

    def test_currency(self):
        self.assertEqual(tax.currency_for("za"), "ZAR")
        self.assertEqual(tax.currency_for("nl"), "EUR")
        self.assertEqual(tax.currency_for("gb"), "GBP")


ADZUNA_SAMPLE = {"results": [
    {"id": "123", "title": "Junior <strong>Robotics</strong> Engineer", "company": {"display_name": "RoboCo"},
     "location": {"display_name": "Cape Town, Western Cape"}, "redirect_url": "https://www.adzuna.co.za/x",
     "description": "Work with PLC and Python. Send CV to jobs@roboco.co.za", "salary_min": 300000,
     "salary_max": 360000, "salary_is_predicted": "0", "created": "2026-12-01T10:00:00Z"},
    {"id": "456", "title": "Automation Technician", "company": {"display_name": "Big Corp"},
     "location": {"display_name": "Johannesburg"}, "redirect_url": "https://www.adzuna.co.za/y",
     "description": "Look after the SCADA system", "salary_min": 900000, "salary_max": 900000, "salary_is_predicted": "1",
     "created": "2026-12-02T10:00:00Z"},
    {"id": "789", "title": "Junior Accountant", "company": {"display_name": "Numbers Inc"},
     "location": {"display_name": "Durban"}, "redirect_url": "https://www.adzuna.co.za/z",
     "description": "Maintain the ledgers", "salary_min": 200000, "salary_max": 220000, "salary_is_predicted": "0",
     "created": "2026-12-02T10:00:00Z"},
]}

REMOTIVE_SAMPLE = {"jobs": [
    {"id": 1, "url": "https://remotive.com/1", "title": "Machine Learning Engineer", "company_name": "AI Ltd",
     "candidate_required_location": "Worldwide", "salary": "$60k - $80k", "description": "<p>Python and computer vision</p>",
     "publication_date": "2026-12-03T00:00:00"},
    {"id": 2, "url": "https://remotive.com/2", "title": "Customer Support Agent", "company_name": "Help Co",
     "candidate_required_location": "USA", "salary": "", "description": "Answer tickets",
     "publication_date": "2026-12-03T00:00:00"},
]}


class SourceTests(unittest.TestCase):
    def test_parse_adzuna(self):
        jobs = sources.parse_adzuna(ADZUNA_SAMPLE, "za", "South Africa", SEARCH)
        self.assertEqual(len(jobs), 2)  # the accountant job is dropped
        j = jobs[0]
        self.assertEqual(j["id"], "adzuna:123")
        self.assertEqual(j["title"], "Junior Robotics Engineer")
        self.assertEqual(j["currency"], "ZAR")
        self.assertEqual(j["contact_email"], "jobs@roboco.co.za")
        self.assertLess(j["net_min"], j["salary_min"])
        self.assertEqual(jobs[1]["salary_predicted"], 1)
        self.assertGreater(j["relevance"], jobs[1]["relevance"])

    def test_parse_remotive_filters_irrelevant(self):
        jobs = sources.parse_remotive(REMOTIVE_SAMPLE, "Remote", SEARCH)
        self.assertEqual([j["id"] for j in jobs], ["remotive:1"])
        self.assertEqual(jobs[0]["salary_text"], "$60k - $80k")
        self.assertTrue(jobs[0]["location"].startswith("Remote"))

    def test_adzuna_terms_skip_generic_words(self):
        self.assertEqual(sources.adzuna_terms(["machine learning", "python", "PLC", "ai engineer"]), "python plc ai")

    def test_senior_and_excluded_titles_are_dropped(self):
        self.assertLess(sources.relevance("Senior Automation Lead", "SCADA team", SEARCH), sources.min_score(SEARCH))
        self.assertEqual(sources.relevance("AI Response Rater (Remote)", "python ai", SEARCH), 0)
        self.assertTrue(sources.excluded("Remote Text Evaluator", SEARCH))
        self.assertFalse(sources.excluded("Robotics Engineer", SEARCH))

    def test_relevance_needs_a_keyword(self):
        self.assertEqual(sources.relevance("Junior Accountant", "Maintain the ledgers", SEARCH), 0)
        self.assertGreater(sources.relevance("Junior AI Developer", "", SEARCH), 0)

    def test_find_email_skips_noreply(self):
        self.assertIsNone(sources.find_email("contact noreply@x.com"))
        self.assertEqual(sources.find_email("mail hr@firm.co.uk today"), "hr@firm.co.uk")


REED_SAMPLE = {"results": [
    {"jobId": 555, "employerName": "Northern Automation Ltd", "jobTitle": "Graduate Robotics Engineer",
     "locationName": "Manchester", "minimumSalary": 30000.0, "maximumSalary": 34000.0, "currency": "GBP",
     "date": "05/12/2026", "jobDescription": "Python and ROS for warehouse robots",
     "jobUrl": "https://www.reed.co.uk/jobs/graduate-robotics-engineer/555"},
    {"jobId": 556, "employerName": "Contract Co", "jobTitle": "PLC Engineer (Contract)", "locationName": "Leeds",
     "minimumSalary": 350.0, "maximumSalary": 400.0, "date": "04/12/2026", "jobDescription": "Siemens PLC"},
    {"jobId": 557, "employerName": "Shop", "jobTitle": "Store Assistant", "locationName": "York",
     "minimumSalary": 20000.0, "maximumSalary": 21000.0, "date": "04/12/2026", "jobDescription": "Tills"},
]}

ARBEITNOW_SAMPLE = {"data": [
    {"slug": "junior-automation-engineer-berlin-1", "company_name": "Rhein GmbH", "title": "Junior Automation Engineer",
     "description": "<p>PLC and robotics cells</p>", "remote": True, "url": "https://www.arbeitnow.com/jobs/x",
     "location": "Berlin", "created_at": 1796562061},
    {"slug": "sales-2", "company_name": "Sell AG", "title": "Sales Manager", "description": "Sales",
     "remote": False, "url": "https://www.arbeitnow.com/jobs/y", "location": "Munich", "created_at": 1796562061},
]}

JOBICY_SAMPLE = {"jobs": [
    {"id": 9, "url": "https://jobicy.com/jobs/9", "jobTitle": "Junior Python Engineer", "companyName": "Remote AI",
     "jobGeo": "EMEA", "jobDescription": "<p>Python and machine learning</p>", "pubDate": "2026-12-06 10:00:00",
     "salaryMin": 4000, "salaryMax": 5000, "salaryCurrency": "EUR", "salaryPeriod": "monthly"},
]}


class MoreSourceTests(unittest.TestCase):
    def test_parse_spec(self):
        self.assertEqual(sources.parse_spec("za"), ("adzuna", "za"))
        self.assertEqual(sources.parse_spec(" Adzuna:GB "), ("adzuna", "gb"))
        self.assertEqual(sources.parse_spec("reed"), ("reed", None))

    def test_parse_reed(self):
        jobs = sources.parse_reed(REED_SAMPLE, "UK", SEARCH)
        self.assertEqual([j["id"] for j in jobs], ["reed:555", "reed:556"])
        self.assertAlmostEqual(jobs[0]["net_min"], 30000 - tax.uk_income_tax(30000) - tax.uk_ni(30000))
        self.assertTrue(jobs[0]["created"].startswith("2026-12-05"))
        self.assertIsNone(jobs[1]["salary_min"])
        self.assertIn("day or hour rate", jobs[1]["salary_text"])

    def test_parse_arbeitnow(self):
        jobs = sources.parse_arbeitnow(ARBEITNOW_SAMPLE, "Europe", SEARCH, "eu")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["location"], "Berlin (remote possible)")
        self.assertTrue(jobs[0]["created"].startswith("2026"))

    def test_parse_jobicy_annualizes_pay(self):
        jobs = sources.parse_jobicy(JOBICY_SAMPLE, "Remote", SEARCH)
        self.assertEqual(jobs[0]["salary_min"], 48000)
        self.assertEqual(jobs[0]["currency"], "EUR")
        self.assertEqual(jobs[0]["location"], "Remote: EMEA")

    def test_jobicy_tags_length(self):
        self.assertEqual(sources.jobicy_tags(["ai", "python", "x" * 60]), ["python"])


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(os.path.join(self.tmp.name, "t.db"))
        self.jobs = sources.parse_adzuna(ADZUNA_SAMPLE, "za", "South Africa", SEARCH)

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def test_upsert_keeps_user_status(self):
        self.assertEqual(len(self.db.upsert_jobs(self.jobs)), 2)
        self.db.update_job("adzuna:123", status="saved", summary="Nice job", fit=5)
        self.assertEqual(self.db.upsert_jobs(self.jobs), [])
        job = self.db.get_job("adzuna:123")
        self.assertEqual((job["status"], job["summary"], job["fit"]), ("saved", "Nice job", 5))

    def test_lists_and_counts(self):
        self.db.upsert_jobs(self.jobs)
        self.db.update_job("adzuna:456", status="dismissed")
        self.assertEqual(len(self.db.list_jobs("South Africa", ["new", "saved"])), 1)
        self.assertEqual(self.db.region_counts(), {"South Africa": 1})
        self.assertEqual(len(self.db.list_jobs("South Africa", None, query="RoboCo")), 1)
        self.assertEqual(self.db.list_jobs("South Africa", None, sort="pay")[0]["id"], "adzuna:456")

    def test_same_job_from_two_sites_is_kept_once(self):
        self.db.upsert_jobs(self.jobs)
        copy = dict(self.jobs[0], id="reed:1", source="Reed")
        self.assertEqual(self.db.upsert_jobs([copy]), [])

    def test_updates_are_unique(self):
        self.assertTrue(self.db.add_update(None, "gmail", "2026-12-05", "a", "s", "x", "message", "<m1>"))
        self.assertFalse(self.db.add_update(None, "gmail", "2026-12-05", "a", "s", "x", "message", "<m1>"))
        self.assertEqual(self.db.unseen_count(), 1)
        self.db.mark_updates_seen()
        self.assertEqual(self.db.unseen_count(), 0)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(os.path.join(self.tmp.name, "t.db"))
        self.db.upsert_jobs(sources.parse_adzuna(ADZUNA_SAMPLE, "za", "South Africa", SEARCH))
        self.db.update_job("adzuna:123", status="applied", applied_at="2026-12-04T09:00:00+00:00")

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def test_classify(self):
        self.assertEqual(monitor.classify("Interview invitation", ""), "interview")
        self.assertEqual(monitor.classify("Your application", "Unfortunately we will not"), "rejection")
        self.assertEqual(monitor.classify("Thank you for applying", ""), "received")
        self.assertEqual(monitor.classify("Weekly newsletter", "deals"), "message")

    def test_interview_email_moves_status(self):
        msgs = [{"msg_id": "<a>", "sender": "Thandi <hr@roboco.co.za>", "subject": "Junior Robotics Engineer - next steps",
                 "body": "We would like to schedule an interview with you.", "date": "2026-12-06T10:00:00"}]
        new = monitor.process(msgs, self.db)
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["job_id"], "adzuna:123")
        self.assertEqual(self.db.get_job("adzuna:123")["status"], "interview")

    def test_offer_is_never_downgraded(self):
        self.db.update_job("adzuna:123", status="offer")
        msgs = [{"msg_id": "<b>", "sender": "hr@roboco.co.za", "subject": "RoboCo update",
                 "body": "Unfortunately the start date moved", "date": "2026-12-06"}]
        monitor.process(msgs, self.db)
        self.assertEqual(self.db.get_job("adzuna:123")["status"], "offer")

    def test_job_site_marketing_is_ignored(self):
        # The real case: a JobLeads welcome email repeated the job title and company
        msgs = [{"msg_id": "<e>", "sender": "Jan | JobLeads <jvonahlen@jobs.jobleads.com>",
                 "subject": "Welcome, Leo, let's pick up where you started",
                 "body": "The role that caught your eye: Junior Robotics Engineer at RoboCo. "
                         "Take the next step and prepare for your interview.", "date": "2026-12-07"}]
        self.assertEqual(monitor.process(msgs, self.db), [])
        self.assertEqual(self.db.get_job("adzuna:123")["status"], "applied")

    def test_mention_only_in_the_body_does_not_match(self):
        msgs = [{"msg_id": "<f>", "sender": "Careers Digest <news@digest.example>", "subject": "Jobs you might like",
                 "body": "Junior Robotics Engineer at RoboCo. Ace your interview with these tips.",
                 "date": "2026-12-07"}]
        self.assertIsNone(monitor.match_application(msgs[0], self.db.applications()))
        monitor.process(msgs, self.db)
        self.assertEqual(self.db.get_job("adzuna:123")["status"], "applied")

    def test_reply_from_the_company_records_previous_status(self):
        msgs = [{"msg_id": "<g>", "sender": "hr@roboco.co.za", "subject": "Your application",
                 "body": "We would like to invite you to an interview.", "date": "2026-12-07"}]
        monitor.process(msgs, self.db)
        u = self.db.updates_for("adzuna:123")[0]
        self.assertEqual((u["kind"], u["prev_status"]), ("interview", "applied"))

    def test_linkedin_message_is_kept_and_spam_ignored(self):
        msgs = [
            {"msg_id": "<c>", "sender": "LinkedIn <messages-noreply@linkedin.com>",
             "subject": "Sarah sent you a message", "body": "Hi Leo, are you open to a role?", "date": "2026-12-06"},
            {"msg_id": "<d>", "sender": "shop@store.com", "subject": "50% off", "body": "Sale", "date": "2026-12-06"},
        ]
        new = monitor.process(msgs, self.db)
        self.assertEqual([n["source"] for n in new], ["linkedin"])
        self.assertEqual(len(self.db.unmatched_updates()), 1)


class MailTests(unittest.TestCase):
    def test_build_application_attaches_cv(self):
        with tempfile.TemporaryDirectory() as tmp:
            cv = os.path.join(tmp, "Leo CV.pdf")
            with open(cv, "wb") as f:
                f.write(b"%PDF-1.4 test")
            msg = mail.build_application("me@gmail.com", "hr@firm.com", "Application", "Dear Hiring Manager,", cv)
            parsed = email.message_from_bytes(msg.as_bytes())
            names = [p.get_filename() for p in parsed.walk() if p.get_filename()]
            self.assertEqual(names, ["Leo CV.pdf"])
            self.assertEqual(parsed["To"], "hr@firm.com")

    def test_special_folder(self):
        class FakeImap:
            def list(self):
                return "OK", [b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Concepts"',
                              b'(\\HasNoChildren) "/" "INBOX"']
        self.assertEqual(mail.special_folder(FakeImap(), "\\Drafts"), '"[Gmail]/Concepts"')

    def test_body_text_strips_html(self):
        raw = (b"Content-Type: text/html; charset=utf-8\r\nSubject: hi\r\n\r\n"
               b"<p>Hello <b>Leo</b></p><p>Interview on Monday</p>")
        self.assertEqual(mail.body_text(email.message_from_bytes(raw)), "Hello Leo Interview on Monday")


class LinkCheckTests(unittest.TestCase):
    def test_parse_landing(self):
        html = '<p>You are now being redirected to <strong>Jobbi</strong></p>'
        self.assertEqual(sources.parse_landing(html), "Jobbi")
        self.assertIsNone(sources.parse_landing("<p>nothing</p>"))

    def test_redirect_blocked(self):
        self.assertTrue(sources.redirect_blocked("Jobbi", SEARCH))
        self.assertTrue(sources.redirect_blocked("jobleads.com", SEARCH))
        self.assertFalse(sources.redirect_blocked("PNet", SEARCH))
        self.assertFalse(sources.redirect_blocked(None, SEARCH))

    def test_company_blocked(self):
        self.assertTrue(sources.company_blocked("Placements24", SEARCH))
        self.assertTrue(sources.company_blocked("placements24 (Pty) Ltd", SEARCH))
        self.assertFalse(sources.company_blocked("Exceed Human Resource Consultants", SEARCH))

    def test_landing_site_ignores_other_links(self):
        self.assertIsNone(sources.landing_site("https://www.reed.co.uk/jobs/1"))


class LocationTests(unittest.TestCase):
    RULE = {"enabled": True, "lat": -33.9321, "lon": 18.8602, "max_km": 60, "allow_remote": True,
            "places": location.DEFAULT_PLACES, "region_names": ["western cape"]}

    def job(self, **kw):
        base = {"title": "Automation Engineer", "description": "PLC work on site", "location": ""}
        base.update(kw)
        return base

    def test_distance(self):
        self.assertAlmostEqual(location.distance_km(location.STELLENBOSCH, (-33.9249, 18.4241)), 40, delta=3)

    def test_map_position_decides_when_given(self):
        self.assertTrue(location.allowed(self.job(latitude=-33.92, longitude=18.42), self.RULE))  # Cape Town
        self.assertFalse(location.allowed(self.job(latitude=-33.96, longitude=22.46), self.RULE))  # George
        self.assertFalse(location.allowed(self.job(latitude=-26.2, longitude=28.04), self.RULE))  # Johannesburg

    def test_place_names_without_a_map_position(self):
        self.assertTrue(location.allowed(self.job(location="Somerset West, Western Cape"), self.RULE))
        self.assertTrue(location.allowed(self.job(location="Western Cape"), self.RULE))
        self.assertFalse(location.allowed(self.job(location="George, Western Cape"), self.RULE))
        self.assertFalse(location.allowed(self.job(location="Pretoria, Tshwane"), self.RULE))

    def test_remote(self):
        self.assertTrue(location.allowed(self.job(title="Remote PLC Engineer", location="Durban"), self.RULE))
        self.assertTrue(location.allowed(self.job(description="This is a fully remote role", location="Durban"), self.RULE))
        self.assertFalse(location.allowed(self.job(description="Set up remote monitoring", location="Durban"), self.RULE))
        no_remote = dict(self.RULE, allow_remote=False)
        self.assertFalse(location.allowed(self.job(title="Remote PLC Engineer", location="Durban"), no_remote))

    def test_hybrid_is_not_remote(self):
        self.assertFalse(location.allowed(self.job(title="Hybrid Automation Technician",
                                                   description="work from home two days", location="Klerksdorp"), self.RULE))
        self.assertFalse(location.allowed(self.job(description="Hybrid: work from home on Fridays", location="Durban"), self.RULE))
        self.assertTrue(location.allowed(self.job(description="Fully remote role, hybrid optional", location="Durban"), self.RULE))

    def test_country_only_location_looks_in_the_advert(self):
        self.assertTrue(location.allowed(self.job(location="South Africa", description="Based in Bellville"), self.RULE))
        self.assertFalse(location.allowed(self.job(title="Automation Engineer (George)", location="South Africa"), self.RULE))
        # the country's centre point must not decide it
        self.assertTrue(location.allowed(self.job(location="South Africa", description="Office in Paarl",
                                                  latitude=-29.0, longitude=24.0), self.RULE))

    def test_rule_off_keeps_everything(self):
        self.assertTrue(location.allowed(self.job(location="Durban"), dict(self.RULE, enabled=False)))
        self.assertTrue(location.allowed(self.job(location="Durban"), None))


class MiscTests(unittest.TestCase):
    def test_settings_merge_keeps_defaults(self):
        merged = _merge(DEFAULTS, {"search": {"max_days_old": 7}, "regions": {"UK": ["gb"]}})
        self.assertEqual(merged["search"]["max_days_old"], 7)
        self.assertIn("keywords", merged["search"])
        self.assertEqual(merged["regions"], {"UK": ["gb"]})

    def test_docx_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cv.docx")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Leo &amp; robots</w:t></w:r></w:p>"
                                                "<w:p><w:r><w:t>PLC</w:t></w:r></w:p></w:body></w:document>")
            self.assertEqual(docx_text(path), "Leo & robots\nPLC")

    def test_safe_name(self):
        self.assertEqual(safe_name('A/B: "Robotics" Engineer?'), "AB Robotics Engineer")


if __name__ == "__main__":
    unittest.main()
