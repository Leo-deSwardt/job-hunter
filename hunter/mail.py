"""Gmail over IMAP with an app password: create application drafts and
read new mail for the tracker. Nothing is ever sent automatically; drafts
wait in Gmail for you to check and press Send."""
import email
import imaplib
import mimetypes
import re
import time
import urllib.parse
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path

IMAP_HOST = "imap.gmail.com"
LIST_RE = re.compile(r'\((?P<flags>[^)]*)\) "(?P<delim>[^"]*)" (?P<name>.+)')


def connect(address, app_password):
    imap = imaplib.IMAP4_SSL(IMAP_HOST, timeout=30)
    imap.login(address, app_password.replace(" ", ""))
    return imap


def special_folder(imap, flag):
    """Find a folder by its special-use flag, e.g. '\\Drafts' (names differ by language)."""
    typ, data = imap.list()
    if typ != "OK":
        return None
    for raw in data:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        m = LIST_RE.match(line)
        if m and flag.lower() in m.group("flags").lower():
            return m.group("name").strip()
    return None


def build_application(from_addr, to_addr, subject, body, attachment_path=None):
    msg = EmailMessage()
    msg["From"] = from_addr
    if to_addr:
        msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    if attachment_path:
        p = Path(attachment_path)
        if p.is_file():
            ctype, _ = mimetypes.guess_type(p.name)
            maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
            msg.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name)
    return msg


def save_draft(address, app_password, msg):
    imap = connect(address, app_password)
    try:
        folder = special_folder(imap, "\\Drafts") or '"[Gmail]/Drafts"'
        typ, _ = imap.append(folder, "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError("Gmail did not accept the draft")
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def decode(value):
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return str(value)


def html_part(msg, limit=300_000):
    """The HTML version of a message, if it has one (job alert emails do)."""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_type() == "text/html" and not part.get_filename():
            try:
                payload = part.get_payload(decode=True) or b""
                return payload.decode(part.get_content_charset() or "utf-8", "replace")[:limit]
            except Exception:
                return ""
    return ""


GM_ID_RE = re.compile(rb"X-GM-MSGID (\d+)")


def gmail_link(address, gmail_id=None, message_id=None):
    """A link that opens the email in Gmail, in the right account."""
    base = "https://mail.google.com/mail/?authuser=" + urllib.parse.quote(address or "", safe="@")
    if gmail_id:
        return f"{base}#all/{gmail_id}"
    if message_id:
        return f"{base}#search/" + urllib.parse.quote("rfc822msgid:" + message_id.strip())
    return base


def body_text(msg, limit=6000):
    """Plain text of a message (HTML stripped if there is no text part)."""
    from .sources import clean_text
    plain, htmlpart = None, None
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() == "multipart" or part.get_filename():
            continue
        ctype = part.get_content_type()
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", "replace")
        except Exception:
            continue
        if ctype == "text/plain" and plain is None:
            plain = text
        elif ctype == "text/html" and htmlpart is None:
            htmlpart = text
    text = plain if plain else clean_text(htmlpart or "")
    return text[:limit]


def fetch_new(address, app_password, last_uid=None, days_back=14, max_messages=200, max_bytes=400_000):
    """Yield dicts for messages newer than last_uid (or the last `days_back` days)."""
    imap = connect(address, app_password)
    out = []
    try:
        imap.select("INBOX", readonly=True)
        if last_uid:
            typ, data = imap.uid("search", None, f"UID {int(last_uid) + 1}:*")
        else:
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - days_back * 86400))
            typ, data = imap.uid("search", None, f"SINCE {since}")
        uids = [int(u) for u in (data[0].split() if typ == "OK" and data and data[0] else [])]
        if last_uid:
            uids = [u for u in uids if u > int(last_uid)]
        for uid in uids[-max_messages:]:
            typ, size_data = imap.uid("fetch", str(uid), "(RFC822.SIZE)")
            size = 0
            if typ == "OK" and size_data and size_data[0]:
                raw = size_data[0][0] if isinstance(size_data[0], tuple) else size_data[0]
                m = re.search(rb"RFC822\.SIZE (\d+)", raw)
                size = int(m.group(1)) if m else 0
            part = "BODY.PEEK[]" if size <= max_bytes else "BODY.PEEK[HEADER]"
            typ, msg_data = imap.uid("fetch", str(uid), f"(X-GM-MSGID {part})")
            if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            gm = GM_ID_RE.search(msg_data[0][0] or b"")
            msg = email.message_from_bytes(msg_data[0][1])
            try:
                received = parsedate_to_datetime(msg.get("Date")).isoformat()
            except Exception:
                received = time.strftime("%Y-%m-%dT%H:%M:%S")
            out.append({
                "uid": uid,
                "msg_id": msg.get("Message-ID") or f"uid-{uid}",
                "sender": decode(msg.get("From")),
                "subject": decode(msg.get("Subject")),
                "date": received,
                "body": body_text(msg) if part == "BODY.PEEK[]" else "",
                "html": html_part(msg) if part == "BODY.PEEK[]" else "",
                "gmail_id": format(int(gm.group(1)), "x") if gm else None,
            })
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return out
