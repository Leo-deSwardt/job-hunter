"""pywebview window for Job Hunter. Renders web/index.html and exposes
JSApi to the page as `window.pywebview.api`. Background events from the
service go through a queue and are pushed into the page with evaluate_js."""
import json
import os
import queue
import threading
import traceback
import webbrowser

import webview

import hotkey
from hunter import config
from hunter.service import JobHunter, copy_to_clipboard, open_path

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_HTML = os.path.join(BASE_DIR, "web", "index.html")
WINDOW_TITLE = "Job Hunter"

KIND_TEXT = {
    "interview": "Interview request", "assessment": "Assessment", "offer": "Offer",
    "rejection": "Rejection", "received": "Application received", "message": "New message",
}


def safe(fn):
    """Return {"error": text} to the page instead of a raw exception."""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            traceback.print_exc()
            return {"error": str(exc) or exc.__class__.__name__}
    wrapper.__name__ = fn.__name__
    return wrapper


class JSApi:
    def __init__(self, win):
        self._win = win

    @property
    def _hunter(self):
        return self._win.hunter

    # --- state ---
    @safe
    def get_state(self):
        return {"settings": self._hunter.public_settings(), "counts": self._hunter.counts(),
                "busy": sorted(self._hunter.busy), "hotkey": hotkey.current()}

    @safe
    def list_jobs(self, region, view="open", query="", sort="newest"):
        return self._hunter.list_jobs(region, view, query, sort)

    @safe
    def refresh(self):
        return self._hunter.refresh_jobs(force_remote=True)

    @safe
    def summarize(self):
        return self._hunter.summarize_now()

    @safe
    def open_listing(self, job_id):
        return self._hunter.open_listing(job_id)

    @safe
    def set_status(self, job_id, status):
        return self._hunter.set_status(job_id, status)

    @safe
    def block_company(self, company):
        return self._hunter.block_company(company)

    @safe
    def check_apply(self, job_id):
        return self._hunter.check_apply(job_id)

    @safe
    def ignore_update(self, update_id):
        return self._hunter.ignore_update(int(update_id))

    # --- easy apply ---
    @safe
    def draft_letter(self, job_id):
        return self._hunter.draft_letter(job_id)

    @safe
    def apply(self, job_id, letter, to_email=""):
        return self._hunter.apply(job_id, letter, to_email)

    # --- tracker ---
    @safe
    def tracker(self):
        return self._hunter.tracker()

    @safe
    def mark_seen(self):
        return self._hunter.mark_seen()

    @safe
    def check_mail(self):
        return self._hunter.check_mail()

    # --- settings ---
    @safe
    def save_settings(self, settings, secrets=None):
        return self._hunter.save_settings(settings, secrets)

    @safe
    def test_gmail(self):
        return self._hunter.test_gmail()

    @safe
    def pick_file(self):
        result = self._win.window.create_file_dialog(
            webview.OPEN_DIALOG, file_types=("Documents (*.pdf;*.docx)", "All files (*.*)"))
        return result[0] if result else ""

    @safe
    def start_hotkey_capture(self):
        threading.Thread(target=self._win.capture_hotkey, daemon=True).start()
        return True

    # --- helpers ---
    @safe
    def copy(self, text):
        return copy_to_clipboard(text or "")

    @safe
    def open_url(self, url):
        if url and str(url).startswith(("https://", "http://")):
            webbrowser.open(url)
        return True

    @safe
    def open_file(self, path):
        if path and os.path.exists(path):
            open_path(path)
            return True
        return {"error": "File not found. Check the path in Settings."}

    @safe
    def open_data_folder(self):
        open_path(str(config.DATA_DIR))
        return True

    @safe
    def hide_window(self):
        self._win.hide()
        return True


class MainWindow:
    def __init__(self, start_hidden=False):
        self.events = queue.Queue()
        self.hunter = JobHunter(emit=lambda kind, payload=None: self.events.put((kind, payload)))
        self.tray_icon = None
        self.is_visible = not start_hidden
        self.api = JSApi(self)
        self.window = webview.create_window(
            WINDOW_TITLE, INDEX_HTML, js_api=self.api,
            width=1180, height=760, min_size=(860, 560),
            frameless=True, easy_drag=False, background_color="#0b0b0f", hidden=start_hidden,
        )
        self.window.events.closing += self._on_closing
        self.window.events.loaded += self._on_loaded
        threading.Thread(target=self._pump, daemon=True).start()

    def _on_loaded(self):
        self._js("onHotkeySet", hotkey.current())

    def _pump(self):
        while True:
            kind, payload = self.events.get()
            if kind == "updates" and payload:
                self._notify_updates(payload)
            if kind == "jobs_changed" and payload and payload.get("new"):
                self._notify(f"{payload['new']} new job listings", "Job Hunter")
            self._js("onEvent", kind, payload)

    def _notify_updates(self, updates):
        if len(updates) == 1:
            u = updates[0]
            title = KIND_TEXT.get(u["kind"], "Update")
            self._notify(f"{u.get('subject') or ''}"[:200], f"{title} ({u['source']})")
        else:
            kinds = {KIND_TEXT.get(u["kind"], "Update") for u in updates}
            self._notify(", ".join(sorted(kinds)), f"{len(updates)} application updates")

    def _notify(self, message, title):
        try:
            if self.tray_icon:
                self.tray_icon.notify(message, title)
        except Exception:
            pass

    def _js(self, func, *args):
        arg_str = ", ".join(json.dumps(a, default=str) for a in args)
        try:
            self.window.evaluate_js(f"window.{func} && window.{func}({arg_str})")
        except Exception:
            pass

    def capture_hotkey(self):
        try:
            key = hotkey.capture_and_set()
            settings = self.hunter.settings
            settings["hotkey"] = key
            self.hunter.save_settings(settings)
            self._js("onHotkeySet", key)
        except Exception as exc:
            self._js("onEvent", "error", f"Could not set hotkey: {exc}")

    def _on_closing(self):
        self.hide()
        return False  # keep running in the tray

    def show(self):
        self.window.show()
        self.window.restore()
        self.is_visible = True
        self._js("onShown")

    def hide(self):
        self.window.hide()
        self.is_visible = False

    def toggle(self):
        self.hide() if self.is_visible else self.show()

    def quit_app(self):
        self.hunter.stop()
        if self.tray_icon:
            self.tray_icon.stop()
        self.window.destroy()
        os._exit(0)
