"""AI helpers that run on the Claude Code CLI (your existing Claude login),
so no API key is needed. Everything here has a plain fallback, so the app
still works if the CLI is missing or busy."""
import json
import os
import shutil
import subprocess
import sys

from . import config

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# Skip startup work a background helper does not need (same as the tray agent)
PERF_ENV = {
    "CLAUDE_CODE_SYNC_PLUGIN_INSTALL": "0",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_TELEMETRY": "1",
}


def available():
    return find_claude() is not None


def find_claude():
    candidates = [
        os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules", "@anthropic-ai",
                     "claude-code", "bin", "claude.exe"),
        shutil.which("claude.exe"),
        shutil.which("claude.cmd"),
        shutil.which("claude"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


_model_ok = {}


def ask(instruction, data, timeout=300, model=None):
    """Run `claude -p` with the data piped on stdin. Returns text or None.
    If a cheaper `model` is asked for but rejected, it falls back to the
    default model and remembers that for the rest of the session."""
    if model and _model_ok.get(model) is False:
        model = None
    exe = find_claude()
    if not exe:
        return None
    args = [exe, "-p", instruction, "--output-format", "text"]
    if model:
        args += ["--model", model]
    try:
        result = subprocess.run(
            args,
            input=data, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, cwd=str(config.DATA_DIR), creationflags=CREATE_NO_WINDOW,
            env={**os.environ, **PERF_ENV},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        if model:
            _model_ok[model] = False
            return ask(instruction, data, timeout)
        return None
    if model:
        _model_ok[model] = True
    return result.stdout.strip() or None


def _json_from(text):
    if not text:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


def profile_brief(profile):
    keys = ["name", "headline", "location", "citizenship", "summary"]
    return "\n".join(f"{k}: {profile.get(k)}" for k in keys if profile.get(k))


def summarize_jobs(jobs, profile):
    """Return {job_id: {"summary": str, "fit": int}} for a batch of jobs."""
    if not jobs:
        return {}
    payload = json.dumps([
        {"id": j["id"], "title": j["title"], "company": j["company"], "location": j["location"],
         "description": (j.get("description") or "")[:1000]}
        for j in jobs
    ], ensure_ascii=False)
    instruction = (
        "You help a job seeker scan listings. The candidate:\n" + profile_brief(profile) +
        "\n\nThe input on stdin is a JSON list of job listings. For EACH job write a plain-English "
        "summary of at most 2 short sentences (what the role does and the main requirement), and a "
        "fit score from 1 (poor) to 5 (excellent) for this candidate. Reply with ONLY a JSON object "
        'mapping each id to {"summary": "...", "fit": n}. No other text.'
    )
    # Short summaries don't need the biggest model; Haiku is quicker and uses less of your plan
    parsed = _json_from(ask(instruction, payload, model="haiku"))
    out = {}
    if isinstance(parsed, dict):
        for jid, val in parsed.items():
            if isinstance(val, dict) and val.get("summary"):
                try:
                    fit = max(1, min(5, int(val.get("fit", 0))))
                except (TypeError, ValueError):
                    fit = None
                out[jid] = {"summary": str(val["summary"])[:400], "fit": fit}
    return out


def fallback_summary(job):
    text = (job.get("description") or "").strip()
    if len(text) > 220:
        text = text[:220].rsplit(" ", 1)[0] + "..."
    return text or "No description given. Open the listing for details."


def cover_letter(job, profile, cv_text):
    instruction = (
        "Write a short, specific cover letter (180 to 250 words) for this job application. "
        "Use only facts from the candidate's CV and profile; never invent experience, grades or "
        "employers. Match 2 or 3 of the candidate's projects or skills to what the job asks for. "
        "Plain, confident British English, no clichés, no em dashes, no placeholders in square "
        "brackets. Start with 'Dear Hiring Manager,' and end with the candidate's name. "
        "Reply with ONLY the letter text."
    )
    data = (
        f"JOB\nTitle: {job.get('title')}\nCompany: {job.get('company')}\nLocation: {job.get('location')}\n"
        f"Description: {(job.get('description') or '')[:3000]}\n\n"
        f"CANDIDATE PROFILE\n{profile_brief(profile)}\nGitHub: {profile.get('github')}\n"
        f"LinkedIn: {profile.get('linkedin')}\n\nCV\n{(cv_text or '')[:8000]}"
    )
    text = ask(instruction, data)
    return text or fallback_letter(job, profile)


def fallback_letter(job, profile):
    name = profile.get("name") or ""
    return (
        "Dear Hiring Manager,\n\n"
        f"I am applying for the {job.get('title')} role at {job.get('company')}. "
        f"{profile.get('summary') or ''}\n\n"
        f"You can see my projects at {profile.get('github') or ''} and my CV is attached. "
        "I would welcome the chance to discuss how I can contribute to your team.\n\n"
        f"Kind regards,\n{name}\n{profile.get('email') or ''}\n{profile.get('phone') or ''}"
    )
