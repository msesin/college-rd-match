# Error alerts (Telegram)

When something breaks on the server, a Telegram bot messages you: a page that crashed, a student whose AI evaluation
failed, the site down, the whole server unreachable, a failed backup. Every message starts with **🎓 UGS college
match** (`ALERT_PROJECT_NAME` in `.env` changes it), so one bot and one chat can serve several projects.


## The four layers

Each layer catches something the others cannot see.

| Layer | Catches | Code |
| --- | --- | --- |
| Errors inside the site | A page that crashed (HTTP 500); a student's AI evaluation that failed (no credit, wrong key, the API down, an unreadable answer); a transcript that could not be read | `sources/alerts.py`, wired in through `LOGGING` in `config/settings.py` |
| The site's process | gunicorn crashed, was killed or ran out of memory. A message when it stops, and another when it answers again | `deploy/service_alerts.py stopped` / `started`, run by systemd (`deploy/ugs.service`) |
| Heartbeat | The whole server gone, the network down, Caddy or HTTPS broken, the site hanging | `deploy/service_alerts.py heartbeat` every 5 minutes from cron: pings healthchecks.io only while `https://<your address>/health/` answers. If the pings stop, healthchecks.io raises the alarm, because nothing on a dead server can report its own death |
| Cron jobs | The daily backup or the demo reset failing | `deploy/service_alerts.py notify "..."` |

What an alert may contain: the student's code (S-XXXXXX), the page's path (no query string, no sign-up token), the
error's type and message with emails, phone numbers and sign-up links removed (a working link would let anyone set
that student's password), and the file and line where it happened. Never names, emails, answers or tokens. A full
disk never silences an alert: when the cooldown file cannot be written, the alert goes anyway. A message Telegram
refuses as HTML is sent again as plain text. The same alert is sent at most once every 10 minutes (a failed cron job: once an hour), and
the next one says how many were held back. On your laptop (`DJANGO_DEBUG=1`) and in tests the site sends nothing.

Every error alert says which site it comes from: **🎭 DEMO: the counselors' demo** (the `demo-admin` login, on its own
database), **🎭 DEMO: the student demo** (the public `demo` login), or **🏫 Real site**. Both demos run in the same
site as the real one, so the server's log alone would not tell them apart. A demo visitor's crash never holds back the
same crash on the real site (each site has its own 10-minute cooldown).

## Setup

### 1. The bot and the chat


If you do not have an alert bot yet:
1. In Telegram, open **@BotFather**, send `/newbot`, pick a name and a username. It answers with the token
   (`123456789:AA...`): that is `ALERT_BOT_TOKEN`.
2. Open a chat with your new bot and press **Start** (a bot cannot write to you first). Send it any message.
3. Open `https://api.telegram.org/bot<token>/getUpdates` in a browser. Your chat id is the number at
   `"chat":{"id":...}`: that is `ALERT_CHAT_ID`. (For a group: add the bot to the group, send a message there, and
   use the group's id, which starts with `-`.)

### 2. Try it on your laptop

Add both to `.env`:
```
ALERT_BOT_TOKEN=123456789:AA...
ALERT_CHAT_ID=123456789
```
Then:
```bash
python manage.py test_alerts
```
You should get two messages: a test message, and an example of what an error alert looks like. The command says what
is wrong if not (wrong token, wrong chat id, Start not pressed).

### 3. On the server

1. Update the code (docs/deploy.md, "Updating the code later").
2. Add the same two lines to the server's `.env`, and run `.venv/bin/python manage.py test_alerts` there.
3. Install the new service file (it now runs the alerts when the site stops and starts) and restart:
   ```bash
   sudo cp deploy/ugs.service /etc/systemd/system/ugs.service    # fix User and paths first if yours differ
   sudo systemctl daemon-reload && sudo systemctl restart ugs
   ```
4. Check the health page: `curl https://<your address>/health/` should print `ok`.

### 4. The heartbeat (healthchecks.io)

1. At [healthchecks.io](https://healthchecks.io) (free), **Add Check**. Name it `UGS college match`. Schedule:
   **Period 5 minutes, Grace 10 minutes**. Copy its ping URL (`https://hc-ping.com/...`).
2. Put it in the server's `.env`: `HEALTHCHECK_URL=https://hc-ping.com/...`
3. Have it alert through your Telegram bot: **Integrations → Add Integration → Webhook**.
   - **Execute when a check goes down:** POST to `https://api.telegram.org/bot<ALERT_BOT_TOKEN>/sendMessage`,
     header `Content-Type: application/json`, body
     `{"chat_id": "<ALERT_CHAT_ID>", "text": "🔴 $NAME is DOWN: the site does not answer, or the server is unreachable. $BODY"}`
   - **Execute when a check goes up:** the same URL and header, body
     `{"chat_id": "<ALERT_CHAT_ID>", "text": "✅ $NAME is back up."}`
   - Turn the integration on for the `UGS college match` check (Integrations column on the check's page).
4. Add the cron jobs (`crontab -e` on the server; use your user and folder):
   ```
   */5 * * * * /home/ubuntu/ugs-rd-matching/.venv/bin/python /home/ubuntu/ugs-rd-matching/deploy/service_alerts.py heartbeat
   33 3 * * * /home/ubuntu/ugs-rd-matching/deploy/backup.sh
   47 4 * * * cd /home/ubuntu/ugs-rd-matching && .venv/bin/python manage.py create_sample_students --demo-only > data/demo_reset.log 2>&1 || .venv/bin/python deploy/service_alerts.py notify "Resetting the demo account failed." data/demo_reset.log
   ```
   The backup line is the one you may have already; the backup script now alerts by itself when it fails. It runs at
   3:33, apart from the demo's daily rebuild at 4:47: while the backup copies the database, the rebuild would wait for
   it (a reset at 3:30 used to fail with "database is locked"). The demo reset's alert quotes the end of its error output (data/demo_reset.log). The
   heartbeat checks the site through its public address (the first name in `DJANGO_ALLOWED_HOSTS`); if the server
   cannot reach its own public address, set `HEALTH_URL=http://127.0.0.1:8001/health/` in `.env`.

Within 5 minutes, the check on healthchecks.io turns green.

### 5. Test each layer once

| Test | Expect |
| --- | --- |
| `python manage.py test_alerts` | A test message and an example error alert |
| `sudo systemctl kill -s KILL ugs` (the site restarts by itself in 3 seconds) | ⚠️ SITE DOWN, then within a minute ✅ Back to normal |
| `sudo systemctl stop ugs` | Nothing at once (stopping on purpose is not an alert). Within 5 minutes healthchecks.io's 🔴 DOWN. Then `sudo systemctl start ugs`: ✅ back up |
| `sudo reboot` | When it is back: ✅ Back to normal, saying the server had restarted, with the last lines before it went down |

## What each alert means

| Alert | What happened | What to do |
| --- | --- | --- |
| 🔴 Error in sources.ai_match_fit, "Fit matching failed for S-…" | A student's evaluation failed; they see "We could not prepare your results" and can try again | Read **To do** in the alert (credit, key, API down). Once fixed, rerun the student: Match tab, the button on their row |
| 🔴 Error in sources.transcripts | A transcript could not be read; the student types the grades themselves | Usually the API (same as above). One-off: nothing |
| 🔴 Error in django.request, with **Page:** | A page crashed for someone (HTTP 500) | The traceback lines say where. `sudo journalctl -u ugs -n 100` has the whole traceback |
| ⚠️ SITE DOWN | gunicorn stopped other than on purpose (crash, killed, out of memory); systemd restarts it | If no "Back to normal" follows within a few minutes, it cannot start: `sudo journalctl -u ugs -n 50` |
| ✅ Back to normal | The site answers again; how long it was down, and whether the server had restarted | Nothing |
| 🔴 … is DOWN (healthchecks.io) | No heartbeat for 15 minutes (the server or its network is gone), or /health/ failed twice in a row | Can you open the site? SSH in? If not, the cloud console (the instance may be stopped or reclaimed). If SSH works: `sudo systemctl status ugs caddy` |
| ⚠️ The daily database backup failed | `deploy/backup.sh` stopped with an error (often a full disk) | Run it by hand to see why; `df -h` |
| ⚠️ Resetting the demo account failed | The daily demo rebuild failed; the alert quotes the error | If the error does not say enough: `data/demo_reset.log` on the server, or run the command by hand |
| 🔴 AI reviews paused | The last 5 reviews that reached the AI all failed (often no credit), so new ones from students and the site are not sent: they fail at once, the student reads that the review is paused, and one try goes through every 30 minutes until one works | Fix the cause in the earlier alert, then press Run again on the Match tab for the students who failed (counselors' runs are never paused) |
| 🔴 Sign-up emails stopped | One address asked for more than 5 sign-up emails in 24 hours, or one visitor for more than 20 in an hour: the page looks the same, but no email goes | Nothing, unless it repeats (someone may be flooding the page) |

## Changing it

- What is sent and the hints under **To do**: `sources/alerts.py` (`HINTS`, `describe`). How often: `COOLDOWN_SECONDS`.
- Which errors are sent: `LOGGING` in `config/settings.py` (pages: `django.request`; the AI and transcripts:
  `sources`). Any `log.error(...)` or `log.exception(...)` in a module in `sources/` becomes an alert.
- Process and heartbeat: `deploy/service_alerts.py`. The cooldown and "down since" state is in
  `data/alerts_state.json`, `data/alerts_down_since` and `data/alerts_boot_id`; deleting them is safe.
- To pause all alerts: remove `ALERT_BOT_TOKEN` from `.env` and reload (`sudo systemctl reload ugs`; pause the check on healthchecks.io too).
