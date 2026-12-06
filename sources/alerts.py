"""Error alerts to Telegram: the same alert bot and chat as news-tracker, so both projects' problems arrive in one
place (each message starts with the project's name). docs/alerts.md has the setup and every alert explained.

Four layers, each catching what the others cannot see:
1. Errors inside the site (this module): a page that crashed (HTTP 500), a student's AI evaluation that failed (no
   credit, the API down, an unreadable answer), a transcript that could not be read. Django's logging (LOGGING in
   config/settings.py) passes every ERROR from `django.request` and `sources.*` to TelegramHandler below.
2. The site's process stopping and coming back (deploy/service_alerts.py, run by systemd).
3. The whole server or site unreachable: a heartbeat to healthchecks.io every 5 minutes, sent only while /health/
   answers, so silence raises the alarm even when nothing on the server can run (deploy/service_alerts.py heartbeat).
4. Cron jobs that fail: the daily backup and the demo reset (deploy/service_alerts.py notify "...").

What an alert may say: never names, emails, phone numbers, tokens or students' answers. At most the student's code
(S-XXXXXX), the page's path (no query string, no sign-up token), the error's type and message with contacts scrubbed,
and the file and line where it happened. The same alert is sent at most once per cooldown; the next one says how many
were held back. Nothing is sent without ALERT_BOT_TOKEN and ALERT_CHAT_ID, and the site sends nothing while
DJANGO_DEBUG=1 (your laptop) or in tests (settings.ALERTS).

Only the standard library and requests at the top: deploy/service_alerts.py uses this module without starting Django,
so alerts still work when a broken setting is what took the site down.
"""

import fcntl
import html
import json
import logging
import os
import re
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path

import requests

from sources.students import scrub_contacts

COOLDOWN_SECONDS = 10 * 60
STATE_FILE = Path(__file__).resolve().parent.parent / "data" / "alerts_state.json"
TELEGRAM_URL = "https://api.telegram.org/bot{token}/{method}"

# What to do about the errors that will happen, in words (matched against "ErrorType: message").
HINTS = [
    (r"credit balance", "The Claude account is out of credit: add credit at console.anthropic.com (Billing). Then "
                        "rerun the students who failed (Match tab, the button on each student)."),
    (r"AuthenticationError|invalid x-api-key", "CLAUDE_API_KEY in .env is wrong or was revoked: make a new key at "
                                               "console.anthropic.com, put it in .env, reload (sudo systemctl reload ugs)."),
    (r"RateLimitError", "Too many requests to Claude at once. Usually passes by itself; check Limits at "
                        "console.anthropic.com if it keeps coming."),
    (r"Overloaded|InternalServerError|APIConnectionError|APITimeoutError|ServiceUnavailable",
     "Claude's API is down or slow (status.anthropic.com). Students can try again later; the Match tab reruns them."),
    (r"database is locked", "The database was busy for too long (SQLite). Rare; if it repeats, the site has outgrown "
                            "SQLite (docs/deploy.md, before student data goes in)."),
    (r"No space left|disk I/O error", "The server's disk is full: df -h, then delete old backups in ~/ugs-backups."),
    (r"AI reviews paused", "The AI failed several times in a row, so students' new reviews are not sent (one try "
                           "every half hour until one works). The earlier alerts say why (often credit). Once it is "
                           "fixed, press Run again on the Match tab for each student who failed."),
    (r"Sign-up emails stopped", "Someone may be flooding the sign-up page. Nothing to do unless it repeats; the "
                                "limits are in sources/accounts.py."),
    (r"Password guessing", "Someone may be guessing passwords. Each visitor is already slowed down (10 tries per "
                           "account, 50 in all, per 15 minutes; sources/accounts.py). If it repeats: sudo journalctl "
                           "-u ugs shows the times; ask the people concerned to choose a new password by email link."),
    (r"The demo is full", "Many demo logins at once: real interest, or someone flooding the demo. New demo visitors "
                          "wait a few minutes; the real site is not affected (sources/demo_admin.py, MAX_SESSIONS)."),
]
_lock = threading.Lock()


def project_name():
    return os.environ.get("ALERT_PROJECT_NAME") or "UGS college match"


def configured():
    return bool(os.environ.get("ALERT_BOT_TOKEN") and os.environ.get("ALERT_CHAT_ID"))


def telegram(method, **params):
    """One call to the alert bot's Bot API. Returns the response (raises on network errors)."""
    return requests.post(TELEGRAM_URL.format(token=os.environ.get("ALERT_BOT_TOKEN", ""), method=method),
                         json=params, timeout=10)


def send(text):
    """Send one message to the alert chat, headed with the project's name. Never raises: an alert must never be the
    reason something else fails. Returns True when Telegram accepted it."""
    if not configured():
        return False
    text = f"🎓 <b>{html.escape(project_name())}</b>\n{text}"
    try:
        resp = telegram("sendMessage", chat_id=os.environ["ALERT_CHAT_ID"], parse_mode="HTML", text=text[:4096],
                        disable_web_page_preview=True)
        if resp.status_code == 400:   # the HTML was refused (e.g. cut mid-tag at 4096 characters): send it plain
            plain = html.unescape(re.sub(r"<[^>]+>", "", text))[:4096]
            resp = telegram("sendMessage", chat_id=os.environ["ALERT_CHAT_ID"], text=plain,
                            disable_web_page_preview=True)
        return resp.ok
    except Exception:
        return False


def scrub(text):
    """No emails, phone numbers, bot tokens or sign-up links (a working link sets that student's password) in an
    alert."""
    text = re.sub(r"\d{6,}:[\w-]{30,}", "[token removed]", str(text or ""))
    return scrub_contacts(re.sub(r"/register/[^/\s]+/", "/register/<token>/", text))


def hint(text):
    return next((h for pattern, h in HINTS if re.search(pattern, text or "")), "")


def due(key, cooldown=COOLDOWN_SECONDS, now=None):
    """(send now?, how many were held back since the last one sent) for an alert key: at most one per cooldown. The
    state is a small file in data/ shared by both gunicorn workers and the systemd scripts (locked while in use)."""
    now = now or datetime.now(timezone.utc)
    try:
        return _due(key, cooldown, now)
    except OSError:   # the state cannot be written (a full disk): better a repeated alert than none
        return True, 0


def _due(key, cooldown, now):
    STATE_FILE.parent.mkdir(exist_ok=True)
    with _lock, open(STATE_FILE, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        try:
            state = json.loads(f.read() or "{}")
        except ValueError:
            state = {}
        entry = state.get(key) or {}
        try:
            ready = (now - datetime.fromisoformat(entry["last"])).total_seconds() >= cooldown
        except (KeyError, TypeError, ValueError):
            ready = True  # the first alert of a problem always goes out at once
        held = entry.get("held", 0)
        state[key] = {"last": now.isoformat(), "held": 0} if ready else {**entry, "held": held + 1}
        f.seek(0)
        f.truncate()
        f.write(json.dumps(state))
    return ready, held


def _where(record):
    """For an error on a page: the method and path (the sign-up token taken out; never the query string), and the
    student's code or "staff"."""
    request = getattr(record, "request", None)
    if request is None or not hasattr(request, "path"):
        return ""
    path = scrub(request.path)
    who = ""
    try:
        user = request.user
        if user.is_authenticated:
            student = None if user.is_staff else getattr(user, "student", None)
            who = f" · student {student.code}" if student else " · staff" if user.is_staff else " · student"
    except Exception:
        pass
    return f"<b>Page:</b> {html.escape(request.method or '')} {html.escape(path)}{who}"


def _frame(f):
    """A traceback line: the file (inside the project or the installed package), line and function."""
    name = f.filename.split("site-packages/")[-1] if "site-packages/" in f.filename else os.path.relpath(f.filename)
    return f"{name}:{f.lineno} in {f.name}"


def site(record):
    """Which site an error comes from: "demo-admin" (the counselors' demo, its own database), "demo" (the public
    student demo) or "" (the real site). Both demos run in the same site process as the real one."""
    from sources import accounts, demo_admin

    try:
        if demo_admin.is_active():
            return "demo-admin"
        user = getattr(getattr(record, "request", None), "user", None)
        if user is None or not user.is_authenticated:
            return ""
        if accounts.is_demo_staff(user):
            return "demo-admin"
        student = None if user.is_staff else getattr(user, "student", None)
        return "demo" if student is not None and accounts.is_demo(student) else ""
    except Exception:
        return ""


SITES = {"demo-admin": "🎭 <b>DEMO</b>: the counselors' demo (demo-admin, its own database)",
         "demo": "🎭 <b>DEMO</b>: the student demo (the public demo login)", "": "🏫 Real site"}


def describe(record):
    """An error alert for a log record: which site (a demo or the real one), what happened, where, what to do, and the
    last lines of the traceback (file, line and function only: never the values of variables)."""
    lines = [f"🔴 <b>Error</b> in {html.escape(record.name)}", SITES[site(record)], _where(record),
             f"<b>What:</b> {html.escape(scrub(record.getMessage())[:300])}"]
    error = ""
    if record.exc_info and record.exc_info[1] is not None:
        exc_type, exc, tb = record.exc_info
        error = scrub(f"{exc_type.__name__}: {exc}")[:600]
        trace = "\n".join(_frame(f) for f in traceback.extract_tb(tb)[-3:])
        lines.append(f"<pre>{html.escape(error)}\n{html.escape(trace)}</pre>")
    if todo := hint(error or record.getMessage()):
        lines.append(f"<b>To do:</b> {html.escape(todo)}")
    return "\n".join(line for line in lines if line)


def _key(record):
    """The same error at the same place, on the same site: a demo visitor's crash never holds back the real site's."""
    exc = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else ""
    return f"error|{site(record)}|{record.name}|{exc}|{record.pathname}:{record.lineno}"


class TelegramHandler(logging.Handler):
    """Sends ERROR log records to the alert chat, from a background thread so a page never waits for Telegram. The
    thread is not a daemon, so a command that ends right after an error (run_matching) still sends it."""

    def emit(self, record):
        try:
            from django.conf import settings

            if not getattr(settings, "ALERTS", False) or not configured():
                return
            ready, held = due(_key(record))
            if not ready:
                return
            text = describe(record) + (f"\n<i>{held} more like this since the last alert.</i>" if held else "")
            threading.Thread(target=send, args=(text,)).start()   # not a daemon: exiting waits for it
        except Exception:
            self.handleError(record)
