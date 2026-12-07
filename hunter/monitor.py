"""Application tracker: matches new emails to your applications and works
out what kind of reply each one is. LinkedIn messages arrive as LinkedIn
notification emails, so they are picked up here too."""
import re

KIND_RULES = [
    ("offer", ["offer of employment", "job offer", "pleased to offer", "offer letter", "we would like to offer"]),
    ("rejection", ["unfortunately", "regret to inform", "not be moving forward", "not to move forward",
                   "was not successful", "were not successful", "decided to proceed with other",
                   "other candidates", "position has been filled", "not been shortlisted"]),
    ("interview", ["interview", "schedule a call", "next stage", "next step", "meet with you",
                   "availability for a", "book a time", "calendly"]),
    ("assessment", ["assessment", "technical test", "coding challenge", "take-home", "hackerrank", "codility"]),
    ("received", ["thank you for applying", "thanks for applying", "received your application",
                  "application has been received", "we have received your application"]),
]

APPLICATION_HINTS = ["your application", "applied for", "application for", "thank you for applying",
                     "recruit", "hiring", "position", "vacancy", "candidate"]

LINKEDIN_HINTS = ["sent you a message", "new message", "inmail", "messaged you", "is interested",
                  "viewed your application", "application was viewed", "wants to connect"]

GENERIC_WORDS = {
    "the", "and", "group", "ltd", "limited", "pty", "inc", "llc", "plc", "co", "company", "holdings",
    "solutions", "services", "international", "global", "south", "africa", "uk", "recruitment",
    "consulting", "technologies", "technology", "systems", "unknown",
}
STATUS_FOR_KIND = {"interview": "interview", "assessment": "interview", "offer": "offer", "rejection": "rejected"}

# Job ad sites that send marketing mail which mentions jobs you looked at.
# Their emails are never treated as replies from an employer.
IGNORE_SENDERS = ["jobleads", "jobbi"]


def sender_ignored(sender, words):
    s = (sender or "").lower().replace(" ", "")
    return any(w.lower().replace(" ", "") in s for w in words if w and w.strip())


def classify(subject, body):
    text = f"{subject}\n{body}".lower()
    for kind, phrases in KIND_RULES:
        if any(p in text for p in phrases):
            return kind
    return "message"


def company_tokens(company):
    words = re.findall(r"[a-z0-9]+", (company or "").lower())
    return [w for w in words if len(w) > 3 and w not in GENERIC_WORDS]


def match_application(msg, applications):
    """Return the job id this email is about, or None.

    The sender or the subject must point at the job (the company name or the
    job title). Mentions only in the body are not enough, because job sites
    send marketing mail that repeats the jobs you looked at."""
    sender = (msg.get("sender") or "").lower()
    subject = (msg.get("subject") or "").lower()
    body = (msg.get("body") or "").lower()[:4000]
    best, best_score = None, 0
    for job in applications:
        head = body_score = 0
        tokens = company_tokens(job.get("company"))
        if tokens and all(t in sender or t in subject for t in tokens[:2]):
            head += 3
        elif tokens and any(t in sender for t in tokens):
            head += 2
        elif tokens and all(t in body for t in tokens[:2]):
            body_score += 1
        title = (job.get("title") or "").lower()
        if title and len(title) > 6 and title in subject:
            head += 2
        elif title and len(title) > 6 and title in body:
            body_score += 1
        if head < 2:
            continue
        score = head + body_score
        if score > best_score:
            best, best_score = job["id"], score
    return best


def is_linkedin(msg):
    return "linkedin.com" in (msg.get("sender") or "").lower()


def is_relevant(msg, job_id):
    """Keep emails matched to an application, LinkedIn messages, and other
    mail that clearly talks about a job application."""
    if job_id:
        return True
    text = f"{msg.get('subject')}\n{msg.get('body')}".lower()
    if is_linkedin(msg):
        return any(h in text for h in LINKEDIN_HINTS)
    return any(h in text for h in APPLICATION_HINTS) and classify(msg.get("subject"), msg.get("body")) != "message"


def snippet(body, limit=280):
    text = re.sub(r"\s+", " ", body or "").strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def process(messages, db, ignore_senders=IGNORE_SENDERS):
    """Store relevant messages as updates and move application statuses on.
    Returns a list of new update dicts (for notifications)."""
    applications = db.applications()
    new = []
    for msg in messages:
        if sender_ignored(msg.get("sender"), ignore_senders):
            continue
        job_id = match_application(msg, applications)
        if not is_relevant(msg, job_id):
            continue
        kind = classify(msg.get("subject"), msg.get("body"))
        source = "linkedin" if is_linkedin(msg) else "gmail"
        job = db.get_job(job_id) if job_id else None
        prev = job.get("status") if job else None
        if db.add_update(job_id, source, msg.get("date"), msg.get("sender"), msg.get("subject"),
                         snippet(msg.get("body")), kind, msg.get("msg_id"), prev_status=prev,
                         gmail_id=msg.get("gmail_id")):
            # Never move an offer back to interview or rejected by mistake
            if job and kind in STATUS_FOR_KIND and prev != "offer":
                db.update_job(job_id, status=STATUS_FOR_KIND[kind])
            new.append({"job_id": job_id, "kind": kind, "subject": msg.get("subject"),
                        "sender": msg.get("sender"), "source": source})
    return new
