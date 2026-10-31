#!/usr/bin/env python3
"""Alerts from outside the site, to the same Telegram chat as the site's own errors (sources/alerts.py).

  service_alerts.py stopped ugs.service   systemd ExecStopPost=: the site stopped. Alerts unless it was a clean,
                                          intentional stop (systemctl stop / restart).
  service_alerts.py started ugs.service   systemd ExecStartPost=: waits until /health/ answers, then says the site
                                          is back (after a crash) and/or that the server itself had restarted.
  service_alerts.py heartbeat             cron, every 5 minutes: pings healthchecks.io while /health/ answers, and
                                          reports a failure at once when it does not. Silence (the server gone, the
                                          network down) is noticed by healthchecks.io itself.
  service_alerts.py notify "text" [log]   cron jobs: one message, e.g. when the backup fails (at most once an hour
                                          for the same text), with the last lines of the job's error output when
                                          its log file is given (the error itself, so nobody has to rerun the job).

Reads .env directly and never starts Django, so it still works when a broken setting is what took the site down.
Never fails: a missing alert must never stop the service from starting.
"""

import html
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
load_dotenv(APP / ".env")

from sources import alerts  # noqa: E402  (needs the path above)

DATA = APP / "data"
MARKER = DATA / "alerts_down_since"   # written when the site crashes, removed when it is back
BOOT_FILE = DATA / "alerts_boot_id"   # the server's boot id at the last start: a new one means it restarted
LOCAL_HEALTH = "http://127.0.0.1:8001/health/"

# systemd's result codes, in words someone can act on.
REASONS = {
    "exit-code": "the site hit an error and quit",
    "signal": "the site was stopped unexpectedly (crashed or was killed)",
    "oom-kill": "the server ran out of memory",
    "timeout": "the site stopped responding",
    "core-dump": "the site crashed",
    "watchdog": "the site froze",
}


def sh(*cmd):
    """Never raises: the logs are a nice-to-have, never the reason an alert goes unsent."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception as exc:
        return f"(could not read the logs: {exc})"


def journal(*args, lines=8):
    """The last lines of the log, scrubbed of contacts, ready for <pre>."""
    out = sh("journalctl", *args, "-n", str(lines), "--no-pager", "-o", "cat")
    return html.escape(alerts.scrub("\n".join(out.splitlines()[-lines:]))[-1200:]) or "no details available"


def healthy(url=LOCAL_HEALTH, wait=0):
    """True once the page answers 200, trying every 2 seconds for up to `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        try:
            if requests.get(url, timeout=10).status_code == 200:
                return True
        except requests.RequestException:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(2)


def boot_id():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def stopped(unit):
    result = os.environ.get("SERVICE_RESULT", "unknown")  # set by systemd for ExecStopPost=
    if result == "success":
        return  # systemctl stop / restart: on purpose
    why = REASONS.get(result, "the site stopped for an unknown reason")
    try:
        if not MARKER.exists():
            MARKER.write_text(datetime.now(timezone.utc).isoformat())
    except OSError:
        pass  # a full disk: still alert (the "back to normal" message then cannot say for how long)
    ready, held = alerts.due("service-down")
    if ready:
        alerts.send(f"⚠️ <b>SITE DOWN</b>: {why}.\nsystemd restarts it in a few seconds; I'll say when it is back."
                    + (f" ({held} more stops since the last alert.)" if held else "")
                    + f"\n\n<pre>{journal('-u', unit)}</pre>")


def started(unit):
    current, previous = boot_id(), (BOOT_FILE.read_text().strip() if BOOT_FILE.exists() else "")
    if current:
        BOOT_FILE.write_text(current)
    rebooted = bool(previous and current and previous != current)
    if not (MARKER.exists() or rebooted):
        return
    if not healthy(wait=45):
        return  # still broken: the next stop alerts (the marker stays, so the next good start reports)
    lines = ["✅ <b>Back to normal</b>: the site answers again."]
    if MARKER.exists():
        try:
            since = datetime.fromisoformat(MARKER.read_text().strip())
            minutes = round((datetime.now(timezone.utc) - since).total_seconds() / 60)
            lines.append(f"It was down for about {minutes} minute(s).")
        except ValueError:
            pass
        MARKER.unlink(missing_ok=True)
    if rebooted:
        lines.append("The server itself had restarted (maintenance, a power cut or a crash). The last lines before "
                     f"it went down:\n<pre>{journal('-b', '-1', lines=12)}</pre>")
    alerts.send("\n".join(lines))


def site_url():
    """HEALTH_URL from .env, else the first DJANGO_ALLOWED_HOSTS address, else the site on the server itself."""
    hosts = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return os.environ.get("HEALTH_URL") or (f"https://{hosts[0]}/health/" if hosts else LOCAL_HEALTH)


def heartbeat():
    """Through the public address (Caddy and HTTPS too), with one retry so a restart of a few seconds is not an
    outage. healthchecks.io alerts on /fail at once, and on silence after the check's grace time."""
    ping = os.environ.get("HEALTHCHECK_URL", "").rstrip("/")
    if not ping:
        return
    url = site_url()
    ok = healthy(url)
    if not ok:
        time.sleep(20)
        ok = healthy(url)
    try:
        if ok:
            requests.get(ping, timeout=10)
        else:
            requests.post(f"{ping}/fail", data=f"{url} did not answer 200 twice, 20 seconds apart.", timeout=10)
    except requests.RequestException:
        pass  # healthchecks.io notices the silence


def notify(text, log=""):
    ready, _ = alerts.due(f"notify|{text}", cooldown=60 * 60)
    if not ready:
        return
    message = f"⚠️ {html.escape(alerts.scrub(text))}"
    try:
        lines = [line for line in Path(log).read_text(errors="replace").splitlines() if line.strip()][-3:] if log else []
    except OSError:
        lines = []
    if lines:   # a traceback ends with the error itself
        message += "\n<code>" + html.escape(alerts.scrub("\n".join(line[:300] for line in lines))) + "</code>"
    alerts.send(message)


def main():
    mode, arg = (sys.argv[1:] + ["", ""])[:2]
    unit = arg or "ugs.service"
    try:
        DATA.mkdir(exist_ok=True)
        if mode == "stopped":
            stopped(unit)
        elif mode == "started":
            started(unit)
        elif mode == "heartbeat":
            heartbeat()
        elif mode == "notify":
            notify(arg or "A scheduled job failed.", sys.argv[3] if len(sys.argv) > 3 else "")
        else:
            print(__doc__)
    except Exception as exc:
        print(f"[alerts] {type(exc).__name__}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
