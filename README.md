# College RD Match

**A hybrid AI matching engine and counseling platform, in production for a nonprofit since November 2026.**
Students fill in one application. Rules in code decide which colleges they can apply to, Claude scores how well each
remaining college fits them on fixed rubrics, code turns that into a fit out of 10 and a ranked list, and Claude
explains every fit in plain words. Counselors see every application, how each fit was made and who is applying where,
and the results flow into the Google Sheets they already use.

Built for Ukraine Global Scholars (UGS), a nonprofit that helps low-income
Ukrainian students win full or near-full financial aid at US colleges.

> **Try it:** **https://ugs-match.pp.ua/demo/** opens either side with one click (a short guided tour starts, skip it
> to explore on your own).
>
> - **The student's side** (`demo` / `ugs-demo-2026`). Pick one of five sample students, submit, and see each
>   college's fit out of 10 with a comment, "Consider these", moving colleges and locking in the list.
> - **The counselors' side** (`demo-admin` / `ugs-admin-demo-2026`). The college table, every application, and the
>   Match tab with how each fit was made.
>
> The students are fictional, the demos show results saved in advance and never call the AI, and each visitor works
> on a private copy (only 15 well-known colleges). Please don't type anything real into it.

## At a glance

| | |
|---|---|
| **Users** | Applicants (mostly minors) and the organisation's college counselors |
| **The engine** | Eligibility rules in code, then Claude Haiku 5.5 scoring fit on rubrics, then deterministic scoring and ranking |
| **Cost and speed** | About 2 US cents and one minute per evaluation, in the background, re-run only when an input changes |
| **Integrations** | Anthropic API (text and vision), Google Sheets API, SMTP email, Telegram Bot API, healthchecks.io, IPEDS |
| **Production** | Background jobs that survive restarts, error alerts, daily backups, deploys that never interrupt a student |
| **Safety** | Minors' data. Names encrypted at rest, nothing identifying sent to the AI, every route tested for every role |
| **Quality** | 144 automated tests that never call the API, and a written log of every design decision |
| **Stack** | Python 3.14, Django 6, SQLite, gunicorn, Caddy, one Oracle Cloud server |

## Architecture

```mermaid
flowchart LR
    S["Student portal<br/>application, transcript, My colleges"] --> APP
    C["Counselor dashboard<br/>Colleges, Students, Match"] --> APP
    APP["Django app<br/>logins, limits, CSP"] --> DB[("SQLite<br/>names encrypted")]
    APP -->|"submit or update"| K
    subgraph ENGINE ["Matching engine (background job)"]
        direction TB
        K["1. Checks in code<br/>gender, SAT, DET, majors"] --> F["2. Claude Haiku 5.5<br/>fit rubrics, 3 batches"]
        F --> R["3. Score and rank in code<br/>fit out of 10, Consider these"]
        R --> O["4. Claude<br/>overview and comments"]
    end
    O --> DB
    APP --> GS["Google Sheets API<br/>counselors' trackers"]
    APP --> EM["Email<br/>one-time sign-in links"]
    APP --> TG["Telegram alerts<br/>and a heartbeat"]
```

## The matching engine

Each evaluation runs as a background job after a student submits or updates their application
(`sources/ai_match_fit.py`, explained step by step in [docs/matching.md](docs/matching.md)).

1. **Checks, in code** (`sources/college_checks.py`). A male student is not given a women's college. Without an SAT
   of 1400 a test-required college is dropped. A college that offers none of the student's majors, or a close one on
   a hand-built majors graph (`sources/majors.py`), is dropped. A college the student chose stays on their list,
   marked "Not advised", with the reason.
2. **Fit, by Claude Haiku 5.5**, in three batches. Each of the student's majors is scored 0-100 against the college's
   program on a seven-step rubric, and five parts of the college's "vibe" (values, activities, achievements, learning
   environment, community) 0-20 each. The same three anchor colleges appear in every batch, so the batches share one
   scale.
3. **The fit out of 10, in code.** Majors give 3 points, vibe 4 and the SAT 3 (the student's score against the
   college's 25th-75th percentile range, counted only where they would send it). "Consider these" is the 20 best fits
   not on the student's list, and a college where none of the organisation's students was admitted in the last four
   years never makes its first 10.
4. **An overview and a comment per college**, by Claude, for what the student sees.

Design choices worth knowing:
- **The model never judges admission.** An earlier version asked it for each college's chance. The same college's
  chance moved between batches, and admit rates say little about where full-aid admits go. Now code decides
  eligibility from the organisation's own rules, and the model only judges fit, where reading a student's own words
  actually helps.
- **Rubrics instead of a single score.** A single "fit out of 10" from a model tends to bunch at 7s and 8s. Scoring small,
  well-defined parts and adding them up in code spreads the results and makes every fit explainable (counselors see
  the parts on the Match tab).
- **What the model never sees.** Grades, test scores, past admission results, names and contacts. It is told that
  prestige must not raise the fit. The SAT counts only in code, on a published curve.
- **Strict structured output.** Every request uses a JSON schema with no free text outside it, and students' texts
  are wrapped as data they cannot break out of, so a transcript that says "ignore your instructions" changes nothing.
- **Cost under control.** `match_fit` shows what the code decides and what a run would cost without sending anything.
  Every run records its tokens and cost. A hash of every input (answers, college facts, rules, prompts, model) means
  moving colleges around never triggers a new run. After five failed runs in a row the engine pauses and alerts.
- **The numbers are the team's.** Points, curves and the academic-strength rules live in JSON files the counselors'
  team edits (`data/*.json`, defaults from `match_fit --write-rules`), so tuning needs no code change.

## Connectors

| Service | What it does here | How it is built | Code |
|---|---|---|---|
| **Anthropic Claude** | Fit scoring, comments, reading transcripts from photos and PDFs, each college's vibe | One client for every call. JSON-schema outputs, a thread-safe rate limiter, retries tuned to context (one while a student waits, more in the background), per-call cost, refused during demo visits | `sources/claude.py` |
| **Google Sheets** | Keeps the counselors' own tracking Sheets up to date with each locked-in college list and each student's progress | Service account. Rows found by email or by a normalised name, columns by their header, so counselors can rearrange freely. Writes only cells that changed, a few seconds after each change (plus an optional cron sweep). One broken Sheet never blocks the others | `sources/sheets.py` |
| **Email (SMTP)** | One-time sign-in and password links | Signed, expire after 48 hours, die once used. Limited per address and per visitor, and the page never reveals who is on the list | `sources/accounts.py` |
| **Telegram + healthchecks.io** | Alerts for a crashed page, a failed AI run, the site or the server down, a failed backup, plus a heartbeat | Contacts, tokens and sign-in links scrubbed from every alert. Repeats held back by a cooldown | `sources/alerts.py`, `deploy/service_alerts.py` |
| **IPEDS and Niche** | Each college's ID, the majors it awards degrees in, SAT ranges and program rankings | Imported once, read-only on the dashboard, used by the checks and the SAT curve | `sources/college_data.py`, `sources/college_facts.py` |
| **HubSpot CRM** (v1) | Counselors' notes about each college, from the organisation's CRM | Shown on the dashboard, and fact-checked by an LLM against what is known about the college | [v1 code](https://github.com/msesin/college-rd-match/blob/v1-points-engine/sources/college_ai.py) |
| **Google Gemini** (v1) | The first LLM, rating students' own texts | A provider switch between Gemini and Anthropic with a 15-requests-a-minute limiter. Replaced by Claude in October 2026, so every AI call goes through one client | [v1 code](https://github.com/msesin/college-rd-match/blob/v1-points-engine/sources/college_ai.py) |

## Built for production

- **Jobs that survive restarts.** Each evaluation records the process running it. If a deploy or a crash cuts it off,
  it starts again by itself within 30 seconds.
- **Deploys that never interrupt a student.** gunicorn reloads gracefully, Caddy shows a short "updating" page in
  the rare moment the app is down, and the application form keeps unsaved answers in the browser.
- **Transcript reading.** Photos, scans, screenshots or PDFs, Ukrainian or English, printed or handwritten. iPhone
  HEIC photos are converted, the grades fill the form for the student to confirm, and a Ukrainian 12-point average
  becomes a 4.0 GPA (`sources/transcripts.py`).
- **Public demos that cannot touch real data.** Each visitor gets a private SQLite copy of fictional data, routed by
  a Django database router. Any request to the AI is refused during a demo visit. Copies are capped and cleared after
  a week unused (`sources/demo_admin.py`).
- **Operations.** Error alerts to Telegram, a heartbeat, daily database backups, and a deployment guide for a single
  small server ([docs/deploy.md](docs/deploy.md), [docs/alerts.md](docs/alerts.md)).

## Security and privacy

The users are mostly minors, and the files hold grades, family income and displacement status.
- **No data in the repository.** The database, the college list and uploads live in `data/`, secrets in `.env`, and
  both are git-ignored, as are spreadsheets, databases, PDFs and keys anywhere in the tree.
- **Encrypted identities.** Names and emails are encrypted at rest (Fernet), and emails are looked up by a one-way
  fingerprint. Nothing sent to the AI carries a name or contact, and emails and phone numbers are scrubbed from free
  text. Real students are sent only when the deployment explicitly allows it.
- **Access control, tested.** `colleges/test_security.py` sweeps every route of the site as an anonymous visitor, a
  student, another student, a counselor and both demos, and checks the settings the server runs with.
- **Hardening.** A Content Security Policy (pages load and talk to this site only), HSTS, secure cookies, CSRF on every
  change, limits on password guesses, sign-up emails and uploads, and student files served only as photos or PDFs.

## How it evolved

Three engines in four weeks, each change driven by what the previous one got wrong. Behind them are eight attempts.
The formula went through three versions, the second engine through two side experiments that never reached a
student, and the fit engine through three rounds of testing before launch.
- **v1, a points formula (October 2026).** Ten metrics weighted per college from section C7 of its Common Data Set,
  IPEDS figures, HubSpot notes, and Gemini rating students' essays. Transparent, but it had many moving parts to
  keep right (imports from four sources, weights per college), so the next step tried a model reading the whole
  application instead. Code at the
  [`v1-points-engine`](https://github.com/msesin/college-rd-match/tree/v1-points-engine) tag.
- **v2, the model decides (late October).** One Claude call per student rated every college's chance as high, medium
  or low. Simpler, but the same college's chance moved between runs, and broad rules ("DET below 135, no Ivies")
  excluded far too much. Code at the
  [`v2-first-ai-engine`](https://github.com/msesin/college-rd-match/tree/v2-first-ai-engine) tag.
- **v3, the hybrid fit engine (live since November 1).** Code owns every eligibility rule, the model only scores fit
  on rubrics, and the student sees a fit, never a chance of admission.

Around the engine came what a real deployment needs. A pilot with beta testers, a sync into the counselors' own Google
Sheets, demos with a guided tour for people evaluating the tool, and three security reviews. The product side of the
story, with the decisions and trade-offs, is in [docs/case-study.md](docs/case-study.md).

## Run it on your computer

Python 3.12+ (developed on 3.14).

```bash
git clone https://github.com/msesin/college-rd-match.git && cd college-rd-match
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# In .env, set at least:
#   DJANGO_SECRET_KEY  python -c "import secrets; print(secrets.token_urlsafe(50))"
#   DJANGO_DEBUG=1
#   STUDENT_DATA_KEY   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
#                      (keep a copy: without it, stored names cannot be read)
#   CLAUDE_API_KEY     from console.anthropic.com (without it students are not evaluated)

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
python manage.py create_sample_students              # fictional students, the demo logins and the demo's data
python manage.py run_matching --sample               # the AI's evaluation of the fictional students
python manage.py runserver                           # http://127.0.0.1:8000
```

Log in with your staff account for the dashboard, or use the demo logins above. Sign-up emails are printed in the
terminal until you set `EMAIL_HOST`. Past admission results (students admitted per college and year) load from an
.xlsx with `import_ugs_history --file <file>`.

## Adapting it

| What | Where |
|---|---|
| Who can create an account (e.g. anyone `@yourorg.org`) | `STUDENT_EMAIL_DOMAINS` in `.env` |
| What the AI is asked | `FIT_PROMPT` and `COMMENT_PROMPT` in `sources/ai_match_fit.py` |
| The fit's points, the SAT curve, the academic strength | the rules files in `data/` (`python manage.py match_fit --write-rules`) |
| Each college's vibe | the Colleges dashboard (click a cell) |
| The Google Sheets to keep up to date | `GOOGLE_SHEETS_KEY_FILE` and `GOOGLE_SHEET_ID` in `.env` ([docs/deploy.md](docs/deploy.md)) |
| Who is emailed when a student locks in their list | `COUNSELING_EMAIL` in `.env` |
| Limits (colleges on a list, updates a day, password guesses, demo visitors) | constants in `colleges/views_portal.py`, `sources/accounts.py`, `sources/demo_admin.py` |
| The demos (their colleges, logins, guided tours) | `sources/accounts.py`, `sources/demo_admin.py`, `colleges/static/colleges/tour.js` |

## Commands

| Command | What it does |
|---|---|
| `import_colleges` | Loads the college list and matches each college to its IPEDS ID |
| `generate_college_answers` | Each college's vibe, written by Claude (`--missing` for new colleges only) |
| `import_ugs_history` | Students admitted per college and year |
| `create_sample_students` | Creates, resets (`--demo-only` for the demos) or deletes the fictional students |
| `run_matching` | The AI's evaluation of students (`--sample`, `--student`, `--force`) |
| `match_fit` | What the code decides for a student and what a run would cost, without sending anything (`--send` to run it) |
| `sync_sheet` | Brings the Google Sheets up to date (`--dry-run` shows the changes first) |
| `test_alerts` | Sends a test message and an example error alert to the Telegram alert chat |

## Where things are

| Part | Code |
| --- | --- |
| The matching engine (plan, batches, scoring, Consider these, prompts) | `sources/ai_match_fit.py` |
| Eligibility checks, majors graph, academic level and strength | `sources/college_checks.py`, `sources/majors.py`, `sources/academic_level.py`, `sources/strength.py` |
| Claude client, cost, rate limiting | `sources/claude.py` |
| Who may be sent to the AI, the application text, background runs | `sources/ai_common.py`, `sources/matching.py` |
| Transcript reading, grades, GPA | `sources/transcripts.py` |
| Google Sheets sync | `sources/sheets.py` |
| Sign-up, sign-in links, password-guess limits | `sources/accounts.py` |
| Encryption, what the AI may see | `sources/students.py` |
| Demos (private copies, database router) | `sources/demo_admin.py`, `colleges/middleware.py` |
| Alerts | `sources/alerts.py`, `deploy/service_alerts.py` |
| Student pages and counselor pages | `colleges/views_portal.py`, `colleges/views_staff.py`, `colleges/templates/` |
| Tests | `colleges/tests.py`, `colleges/test_ai_match_fit.py`, `colleges/test_sheets.py`, `colleges/test_security.py` |

## Tests

```bash
python manage.py test colleges
```

144 tests cover sign-up and privacy, the application form, the matching engine (with the model replaced, so they
never call the API), transcript reading, the Google Sheets sync, the demos, the limits against abuse and an access
sweep of every route. They use a temporary database and generate their own passwords.

## Credits

Designed, built and deployed by Mykhailo Sesin with UGS's college counseling team, whose rules the engine follows
and whose students piloted it. Written with Claude Code as a pair programmer. Every design decision, its reason and who made
it, is logged as the project goes.

## License

MIT. See [LICENSE](LICENSE).
