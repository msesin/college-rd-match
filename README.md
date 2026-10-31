# College Match: a counseling platform for US college applications

> **Try the demo:** sign in as a fictional student at **https://ugs-match.pp.ua/login/**
>
> **Username:** `demo` &nbsp; **Password:** `ugs-demo-2026`
>
> Review the pre-filled application, press **Submit**, and see how an AI rates the student's chances at each college,
> with a short comment on each, and which colleges it suggests. Move colleges between the student's list and the
> suggestions, then lock the list in. The demo shows 15 well-known colleges (the Ivy League, Duke, MIT, Stanford and a
> few more); a real installation has its organisation's whole list. The student is invented, the account resets every
> 10 minutes (which logs you out), and other visitors may be using it at the same time, so please don't type anything
> real into it.

A Django web app that helps a counseling team guide students through applying to US colleges. Students fill in one
application; an AI (Claude, by Anthropic) reads it as a whole and rates their likelihood of admission at every college
on the team's list, explains each rating, and suggests the colleges that fit them best. Students build their list
from it and lock it in; counselors see every student's application, the AI's ratings and who is applying where.

It was built for Ukraine Global Scholars (UGS), a non-profit that helps low-income Ukrainian students win full or
near-full financial aid at US colleges. It is shared so that other people and organisations can run their own: an NGO
with its own college list, a school counseling office, or an independent counselor.

## What it does

**For students**
- Sign up with an email address in the organisation's domain, or one the team has loaded (one-time link), and fill in
  one application: tests, grades by subject for the past 2 years, school, majors, awards, activities, work, a short
  self-description, a transcript, and 12-20 colleges (a college that is not on the list can be typed in).
- Choosing transcript files fills in the grades: the AI reads photos, scans, screenshots or PDFs, Ukrainian or English,
  printed or handwritten, and the student checks every grade. The GPA is worked out (Ukrainian 12-point averages
  converted to 4.0).
- After submitting, see **My colleges**: their list with the AI's likelihood of getting in (high, medium or low), a
  comment on the likelihood and the fit, and how many of the organisation's students are applying there; and
  **Consider these**, the colleges that fit them best and are not on their list yet. Move colleges between the two with
  buttons or by dragging, then **Lock in your choices** to tell counselors they are applying. The application can be
  updated up to 3 times a day; each update is evaluated again.

**For counselors (staff accounts)**
- **Colleges:** the list, with each college's "vibe" (what it looks for in a student, which the AI compares with each
  application) and how many students are applying; edits keep their history. Your organisation's past admissions
  results per college and year are on their own page.
- **Students:** every applicant's answers and list (names and emails stored encrypted), and who has locked in.
- **Match:** each student's evaluation: their academic level, every college's rating and comment, the suggestions as
  the student sees them, and exactly what was sent to the AI. A button asks the AI again.

## How the matching works

One request per student to Claude Haiku 5.5 holds every college on the list (its name, vibe and how many of your
students it admitted each year) and the student's whole application except the name and contacts. The model answers
in a strict JSON schema: the student's academic level; for every college, the likelihood of getting in, whether a hard
rule excludes it (SAT required and the student's score below the median; a male student at a women's college), and a
comment of 100 words or less; and a ranking of the colleges by fit. The code checks that every college was rated (and
asks again for any it skipped) and shows the answer. It takes about a minute and costs about one US cent per student.
The prompt and every rule are in `sources/ai_match.py`; [docs/matching.md](docs/matching.md) explains them. The
ratings are estimates, not promises: they are meant to start a conversation with a counselor.

## Run it on your computer

Python 3.12+ (developed on 3.14).

```bash
git clone <this repository> college-match && cd college-match
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# In .env, set at least:
#   DJANGO_SECRET_KEY  python -c "import secrets; print(secrets.token_urlsafe(50))"
#   DJANGO_DEBUG=1
#   STUDENT_DATA_KEY   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
#                      (keep a copy: without it, stored names cannot be read)
#   CLAUDE_API_KEY     from console.anthropic.com (the AI; without it students are not evaluated)

python manage.py migrate
python manage.py createsuperuser          # your staff login
```

Then give it a college list. The smallest working setup needs only a CSV and an internet connection:

```bash
cat > data/colleges.csv <<'CSV'
College
Amherst College
Bowdoin College
Rice University
CSV
python manage.py import_colleges                     # matches each name to its IPEDS ID (public API, no key)
python manage.py generate_college_answers --missing  # each college's vibe, written by Claude
python manage.py create_sample_students              # 8 fictional students; one is the demo login
python manage.py run_matching --sample               # the AI's evaluation of the fictional students
python manage.py runserver                           # http://127.0.0.1:8000
```

Log in with your staff account to see the dashboard, and as `demo` / `ugs-demo-2026` (in a private window) to see the
student side. `create_sample_students --logins <password>` gives the other fictional students logins too, to try the
whole journey with the AI. Sign-up emails are printed in the terminal until you set `EMAIL_HOST`.

Your organisation's past results (students admitted per college and year), if you have them: an .xlsx with a sheet
"General" (College | 2018 | 2019 | ...), loaded with `import_ugs_history --file <file>`. The AI is told them, and
colleges where none of your students was ever admitted are kept out of the first 10 suggestions.

## Adapting it to your organisation

| What | Where |
|---|---|
| Who can create an account (e.g. anyone `@yourorg.org`, and only them) | `STUDENT_EMAIL_DOMAINS` in `.env` |
| Testers' addresses outside that domain (they never count in "applying") | `STUDENT_TESTER_EMAILS` in `.env` |
| What the AI is asked: the rules, the academic levels, the hard rules | `SYSTEM_PROMPT` in `sources/ai_match.py` |
| Each college's vibe | the Colleges dashboard (click a cell) |
| Who gets an email when a student locks in their list | `COUNSELING_EMAIL` in `.env` |
| Limits: colleges on a list, updates a day, transcripts read a day | constants at the top of `colleges/views_portal.py` |
| The demo account's 15 colleges | `DEMO_COLLEGES` in `sources/accounts.py` |
| The name "UGS" in pages and emails | the templates in `colleges/templates/colleges/` |
| College names that do not match IPEDS, or your past-results sheet | matched automatically; fixes go in `data/college_name_overrides.json` and `data/ugs_history_names.json` (formats in `sources/college_data.py`) |

## Privacy

The app was built for minors' data (grades, family income, displacement status), so:

- **No data lives in the repository**, including the college list. The database, source files and student uploads go
  in `data/`, and secrets in `.env`; both are git-ignored, as are spreadsheets, databases, PDFs and keys anywhere in the
  tree.
- Student names and emails are stored encrypted (`STUDENT_DATA_KEY`); emails are looked up by a one-way fingerprint.
- Nothing sent to the AI includes names or emails (`for_ai` in `sources/students.py`); emails and phone numbers are
  scrubbed from free text. Transcripts are sent as files, so a name printed on them may be read. By default only the
  fictional sample students are sent; `ALLOW_STUDENT_DATA_TO_AI=1` sends real students too. Check that your AI
  provider's terms fit your students (age, consent, training on inputs) before you turn it on.
- A student sees only their own data; staff pages are closed to students.
- Prompt injection: students' texts and transcripts are data, never instructions. Prompts wrap them in tags they cannot
  close, and the model must answer in a strict schema; nothing it returns is acted on beyond showing it.
- The public demo account cannot upload files, never calls the AI, and never counts in other students' numbers.

## Deploy

[docs/deploy.md](docs/deploy.md) walks through a small Linux server (written for Oracle Cloud's free tier, but any
Ubuntu VPS works): gunicorn behind Caddy with automatic HTTPS, a systemd service, email for sign-up links, and daily
database backups. Files for it are in `deploy/`. [docs/alerts.md](docs/alerts.md) adds error alerts to Telegram: a
crashed page, a failed AI evaluation, the site or the whole server down, a failed backup.

## Tests

```bash
python manage.py test colleges
```

The tests cover sign-up and privacy, the application form, the AI matching (with the model replaced: they never call
the API), the colleges screen, transcript reading, the demo account's limits and the past-results import. They use a
temporary database and generate their own passwords.

## Commands

| Command | What it does |
|---|---|
| `import_colleges` | Loads your college list and matches each college to its IPEDS ID |
| `generate_college_answers` | Each college's vibe, written by Claude (`--missing` for new colleges only) |
| `import_ugs_history` | Your students admitted per college and year |
| `create_sample_students` | Creates, resets (`--demo-only` for the demo) or deletes the fictional students |
| `run_matching` | The AI's evaluation of students (`--sample`, `--student`, `--dry-run` to see the request and count its tokens) |
| `download_transcripts` | Downloads transcript files linked in a spreadsheet (names are never read) |
| `test_alerts` | Sends a test message and an example error alert to your Telegram alert chat |

## Where things are

| To change… | Edit |
| --- | --- |
| What the AI is told, its rules, how answers are checked and ranked, "Consider these" | `sources/ai_match.py` (the prompt is `SYSTEM_PROMPT`) |
| The model, effort, API calls, cost estimate | `sources/claude.py` |
| Transcript reading (the prompt is `READ_PROMPT`), grades parsing, GPA | `sources/transcripts.py` |
| The college list import, college vibes, UGS's past results, profile history | `sources/college_data.py` |
| What the AI may see about a student, encryption, "UGS students applying" counts | `sources/students.py` |
| Sign-up, usernames, sign-up links, the public demo account | `sources/accounts.py` |
| Student pages (application form, My colleges, lock-in) | `colleges/views_portal.py` + `colleges/templates/colleges/portal/` |
| Staff pages (Colleges, Students, Match, UGS results) | `colleges/views_staff.py` + `colleges/templates/colleges/staff/` |
| Dashboard columns, Students tab columns | `colleges/columns.py` |
| Database tables | `colleges/models.py` (then `python manage.py makemigrations`) |
| Commands (imports, sample students, running the AI) | `colleges/management/commands/` |
| Error alerts to Telegram (crashed pages, failed AI runs, the site or server down) | `sources/alerts.py`, `deploy/service_alerts.py` ([docs/alerts.md](docs/alerts.md)) |
| Settings and secrets | `config/settings.py`, `.env` |
| Tests | `colleges/tests.py` |

Docs are in `docs/`: [how the matching works](docs/matching.md), the [deployment guide](docs/deploy.md) and
[error alerts](docs/alerts.md). Your data
(database, college list, uploads) goes in `data/`, which is not in git.

## License

MIT: see [LICENSE](LICENSE).
