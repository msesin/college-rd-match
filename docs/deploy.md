# Deploying the dashboard on an Oracle Cloud Always Free instance

Written for sharing one instance with another project. Placeholders: `<ip>` is the instance's public IP,
`<user>` is `ubuntu` (Ubuntu image) or `opc` (Oracle Linux), `dashboard.example.com` is your address.
If you have no domain, use `<ip-with-dashes>.sslip.io` (for 129.146.10.20: `129-146-10-20.sslip.io`).
It resolves to your IP and works with automatic HTTPS.

## 0. Check what the instance already runs

```bash
ssh <user>@<ip>
sudo ss -ltnp | grep -E ':80 |:443 |:8001 '    # which programs use web ports
python3 --version                              # the project needs 3.12 or newer; if older, see step 2 (uv)
df -h /; free -h
```
- Nothing on 80/443: use **Caddy** (`deploy/Caddyfile`).
- nginx or Apache already there: add a second site with `deploy/nginx.conf.example` (two sites can share
  ports 80/443 when they have different addresses).
- Something already on 8001: change the port in `deploy/ugs.service` and the web server file.

## 1. Open ports 80 and 443 (two places; both are needed)

1. **Oracle console**: Networking, Virtual cloud networks, your VCN, the subnet's Security List (or Network Security
   Group): add Ingress rules, source `0.0.0.0/0`, TCP, destination ports `80` and `443`.
2. **On the instance** (Oracle images block them by default):
   - Ubuntu: first run `sudo iptables -L INPUT -n --line-numbers` and note the number of the `REJECT` line (usually 5).
     Insert the two rules **at that number** so they sit above it (a rule below `REJECT` is never reached):
     `sudo iptables -I INPUT 5 -p tcp -m state --state NEW --dport 80 -j ACCEPT`, the same for `443`, then check
     the list again and run `sudo netfilter-persistent save`.
   - Oracle Linux: `sudo firewall-cmd --permanent --add-service=http --add-service=https && sudo firewall-cmd --reload`.

Also make the public IP **reserved** (Oracle console: instance, attached VNIC, IPv4 addresses) so it doesn't change.

## 2. Install what's needed

```bash
sudo apt update && sudo apt install -y rsync curl                  # Oracle Linux: sudo dnf install -y rsync curl
# Python: if the server's python3 is older than 3.12 (Ubuntu 20.04 has 3.8), get a private current Python with uv.
# It installs into your home folder and does not touch the system Python or other projects.
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env            # or log out and in again
uv python install 3.14
# Caddy (only if you chose Caddy):
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```
**If the Caddy apt repository fails** (it returned `402 Payment Required` on 2026-10-10), remove it
(`sudo rm -f /etc/apt/sources.list.d/caddy-stable.list && sudo apt update`) and install the binary instead:
```bash
ARCH=$(dpkg --print-architecture)
curl -fsSL "https://caddyserver.com/api/download?os=linux&arch=$ARCH" -o caddy
sudo mv caddy /usr/local/bin/caddy && sudo chmod +x /usr/local/bin/caddy
sudo groupadd --system caddy
sudo useradd --system --gid caddy --create-home --home-dir /var/lib/caddy --shell /usr/sbin/nologin caddy
sudo mkdir -p /etc/caddy
```
and create `/etc/systemd/system/caddy.service` (Caddy docs: caddyserver.com/docs/running#manual-installation).
The first time, start it with `sudo systemctl enable --now caddy`.

## 3. Copy the project from your laptop

On your **laptop**, in the project folder. This sends the code and the data folder (database, CDS files, research files);
it leaves out your local virtualenv and your local `.env`.

```bash
rsync -avz --exclude .venv --exclude .env --exclude staticfiles --exclude __pycache__ --exclude .git \
  ./ <user>@<ip>:/home/<user>/ugs-rd-matching/
```
Add `-e "ssh -i /path/to/your-key"` if you log in with a key file.

## 4. Set up the app on the server

```bash
cd ~/ugs-rd-matching
uv venv --python 3.14 .venv        # if the server's python3 is already 3.12+, `python3 -m venv .venv` also works
uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env
nano .env
```
In `.env` on the server:
```
DJANGO_SECRET_KEY=<a new long random string: python3 -c "import secrets; print(secrets.token_urlsafe(50))">
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=dashboard.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://dashboard.example.com
STUDENT_EMAIL_DOMAINS=<your organisation's email domain, e.g. yourorg.org: anyone with an address there can sign
up, and only them; without it, only students whose email was added in the admin can>
STUDENT_TESTER_EMAILS=<optional: addresses outside that domain that may sign up to test; they never count in "applying">
CLAUDE_API_KEY=<same as on your laptop, from console.anthropic.com>
CLAUDE_MODEL=claude-haiku-5-5
ALLOW_STUDENT_DATA_TO_AI=<1 to send real students' answers and transcripts to Claude; 0 sends only the samples>
COUNSELING_EMAIL=<optional: who gets an email when a student locks in their college list>
LLM_RPM=50
```
Then:
```bash
chmod 600 .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py createsuperuser          # your login on the server
```

## 5. Run it as a service

```bash
sudo cp deploy/ugs.service /etc/systemd/system/ugs.service      # edit User and paths first if needed
sudo systemctl daemon-reload && sudo systemctl enable --now ugs
sudo systemctl status ugs --no-pager                            # should say active (running)
curl -I http://127.0.0.1:8001/admin/login/                      # should say 200
curl http://127.0.0.1:8001/health/                              # should say ok
```

## 6. Put HTTPS in front

**Caddy:** put your address in `deploy/Caddyfile`, then
`sudo cp deploy/Caddyfile /etc/caddy/Caddyfile && sudo systemctl reload caddy`. The file also shows a short "We're
updating the site" page whenever the site does not answer (decision 78), instead of a blank "502 Bad Gateway".
**nginx:** follow the header of `deploy/nginx.conf.example` (including `certbot`).

Open `https://dashboard.example.com` and log in. If the browser says the certificate failed, the usual causes are
ports 80/443 not open in both places (step 1), or the address in the file not pointing to your IP.

**Certificate fails with "Timeout during connect"?** Test from your own computer:
`nc -vz -w 5 <ip> 80` and `nc -vz -w 5 <ip> 443`. A timeout means a firewall is blocking: either the rule is below
`REJECT` in iptables, or the Oracle console is missing the ingress rule (Destination Port Range 80 / 443, Source Port
Range empty) in the subnet's Security List or in a network security group on the instance.

## 7. Harden it (after HTTPS works)

- In `.env` add `DJANGO_HSTS_SECONDS=3600`, reload (`sudo systemctl reload ugs`); once everything works for a few
  days, raise it to `31536000`.
- Add other admins as in the login guide: Users, Add user, tick **Staff status**, no permissions.
- Make the data and the backups readable by the site's user only (decision 92). Other system users, such as the web
  server's, then cannot open the student database, the uploads or the backups:
  `chmod 700 ~/ugs-rd-matching/data ~/ugs-backups && chmod 600 ~/ugs-rd-matching/data/*.sqlite3 ~/ugs-backups/*`.
  `deploy/backup.sh` keeps new backups that way.
- Daily backups: `crontab -e`, add `33 3 * * * /home/<user>/ugs-rd-matching/deploy/backup.sh` (not at the same time as the demo's daily rebuild). Backups go to
  `~/ugs-backups` on the same machine, so also copy them off it now and then (`scp` to your laptop).
- Error alerts to Telegram (a crashed page, a failed AI evaluation, the site or server down, a failed backup):
  [docs/alerts.md](alerts.md) walks through the bot, healthchecks.io and the cron lines.
- Oracle can reclaim idle Always Free instances. Keep the backups somewhere else too.
- After every change to `.env`, reload the site (`sudo systemctl reload ugs`): Django reads `.env` only when it
  starts. Staff pages show a yellow warning while a change is not in use yet, or while the AI is off for real students.
- Public demo login (`demo`, password in README.md): run `create_sample_students` once. Each visitor gets a private
  copy of the demo's data, with no time limit (decisions 83, 89): copies live in `data/demo_sessions/` (about 4 MB
  each, at most 300) and are deleted when the visitor presses "Start over" or logs out, or after a week unused. Add the
  cron line that refreshes the demo's data once a day and deletes copies left behind: `crontab -e`, add
  `47 4 * * * cd /home/<user>/ugs-rd-matching && .venv/bin/python manage.py create_sample_students --demo-only > data/demo_reset.log 2>&1`
  (with alerts, the longer line in docs/alerts.md). It never logs a visitor out and never changes a visitor's copy.
  The same command creates the demo of the counselors' pages (`demo-admin`, password in README.md; decisions 77, 83)
  and rebuilds the demo's data, `data/demo_admin.sqlite3`, that every visitor's copy starts from.
  Run it once after deploying (`create_sample_students --demo-only`): until then the counselors' demo is empty. To
  turn the demos off: `create_sample_students --delete` (removes all sample students and both demo logins).
- The team's Google Sheet (sources/sheets.py): the locked-in lists and each student's progress. Copy the service
  account's key from your laptop (`scp data/google-sheets-key.json <server>:ugs-rd-matching/data/`, then
  `chmod 600` it there), add `GOOGLE_SHEETS_KEY_FILE=data/google-sheets-key.json` and `GOOGLE_SHEET_ID=...` to `.env`,
  install the package (`uv pip install --python .venv/bin/python -r requirements.txt`) and reload. Check it with
  `.venv/bin/python manage.py sync_sheet --dry-run` (reads only), then add the cron line for what the site's own
  updates miss: `*/10 * * * * cd /home/<user>/ugs-rd-matching && .venv/bin/python manage.py sync_sheet --quiet`.
  The first time only, before anything else: `sync_sheet --setup` (Main's RD US 6-20 become RD US 1-20).

## After go-live: the server is the master copy

Admins edit the dashboard on the server, so **the server's database is now the real one**. Do not copy the laptop's
`db.sqlite3` over it again. Run the import and generate commands **on the server** instead (they keep hand edits):

```bash
cd ~/ugs-rd-matching
.venv/bin/python manage.py import_ugs_history --file "data/<your results file>.xlsx"
.venv/bin/python manage.py generate_college_answers --missing   # vibes for colleges added to the list
```

## Updating the code later

On your laptop: the same `rsync` as in step 3, but add `--exclude data` so the database and files on the server stay.
On the server:
```bash
cd ~/ugs-rd-matching
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py create_sample_students --demo-only   # the demo's data, in the new tables
.venv/bin/python manage.py collectstatic --noinput
sudo systemctl reload ugs
```
After a migration, each demo visitor's copy starts afresh on their next page (its tables would be the old ones).

Once after decision 82 (the site answers 4 requests at once per process, and Caddy refuses uploads over 120 MB):
`sudo cp deploy/ugs.service /etc/systemd/system/ugs.service && sudo systemctl daemon-reload && sudo systemctl restart ugs`,
and `sudo cp deploy/Caddyfile /etc/caddy/Caddyfile` (put your address back in it) `&& sudo systemctl reload caddy`.

`reload`, not `restart` (decision 78): new copies of the site start with the new code and `.env` while the old ones
finish what they are doing, so a student pressing Submit at that moment gets a normal answer. An AI review running in
an old copy is cut off when it stops, and starts again by itself within 30 seconds (each run records its process).
Use `sudo systemctl daemon-reload && sudo systemctl restart ugs` only after changing `deploy/ugs.service` itself: a
restart stops the site for a second or two (the "We're updating the site" page), and the reviews it cuts off start
again as soon as it is back.

A migration that removes or renames a column can break the old copies for the moment between `migrate` and the reload:
deploy such a change when no student is likely to be submitting. Migrations that only add tables or fields are safe.

**Once, to switch from restart to reload** (servers set up before decision 78): install the new service file and the
new Caddyfile, keeping your own address in it:
```bash
sudo cp deploy/ugs.service /etc/systemd/system/ugs.service
sudo systemctl daemon-reload && sudo systemctl restart ugs
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile && sudo nano /etc/caddy/Caddyfile   # put your address back on line 5
sudo systemctl reload caddy
```

## The matching engine (decisions 73, 86)

The site runs the fit engine (checks in code, the AI rates the fit; docs/matching.md). On a new server, once, after
the update above:

```bash
cd ~/ugs-rd-matching
# the facts it checks: copy the first version's data/ folder (db.sqlite3, ipeds/, programs/) to the server first,
# e.g. to ~/ugs-rd-matching-v3/data/, then:
.venv/bin/python manage.py import_college_facts --from ~/ugs-rd-matching-v3
# the rules the team edits (data/ is not in git): copy the laptop's data/applicant_strength.json,
# matching_groups.json and international_olympiads.json, or write the defaults:
.venv/bin/python manage.py match_fit --write-rules
```

`MATCHING_ENGINE` in `.env` is no longer read (decision 86 removed the first engine, `ai_match`); a line left there
does nothing. Old ai_match runs stay in the database and are never shown. To bring that engine back: check out the
tag `before-decision-86` (or the sibling folder `ugs-rd-matching-v4`), set `MATCHING_ENGINE=ai_match` and deploy.

## Student portal on the server

Add to the server `.env` (see `.env.example`):
- `STUDENT_DATA_KEY`: the **same key as on your laptop** if you copy student data over, otherwise a new one.
  Keep a copy in a password manager.
- `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`: an SMTP service for
  the sign-up emails. Without them, emails are only written to the log (`sudo journalctl -u ugs`).
Then `sudo systemctl reload ugs`. Test with your own address loaded on a sample student:
`python manage.py create_sample_students --email you@your-domain.org`, sign up at /register/, then delete the samples.

## Security (decision 92)

In place, and checked by `python manage.py test colleges.test_security` (every route swept as a visitor, a student,
a counselor and both demos):
- Every page needs a login except the login, sign-up, demo and health pages. Students reach only their own portal and
  files. The public demos work on copies of fictional data and never reach a real student, the admin or the AI.
- Wrong passwords are limited per visitor and account, sign-up emails per address and visitor, uploads by type,
  content, size and count.
- Cookies are Secure and HttpOnly, HSTS is on (`DJANGO_HSTS_SECONDS=31536000`), and a Content Security Policy lets
  pages load and talk to this site only. Student files are served only as photos or PDFs.
- On the server the site listens on 127.0.0.1 only, the firewall opens ports 22, 80 and 443, SSH takes keys only,
  security updates install by themselves, and the data and backups are readable by the site's user only.

