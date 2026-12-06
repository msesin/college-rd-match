# Case study: an AI matching engine for a nonprofit's college counseling

How College RD Match went from a points formula to a hybrid AI engine in production, and what it took to fit into a
real counseling team's work. The technical reference is in the [README](../README.md) and
[docs/matching.md](matching.md).

## The problem

Ukraine Global Scholars (UGS) helps low-income Ukrainian students apply to US colleges that can cover their full cost.
Every applicant needs a Regular Decision list of 12 to 20 colleges, chosen from about 150 that give that kind of aid.
Counselors tracked those lists in a shared Google Sheet, student by student. The goal was to give each student a personal, explained starting list, and to give counselors one place to see
every application, why each college was suggested and who is applying where, without pretending to predict
admission.

## Who uses it

| User | What they need | What the tool gives them |
|---|---|---|
| Applicant (mostly a minor) | To know which colleges suit them and why, in plain words | One application, transcript photos read into the form, a fit out of 10 with a comment per college, and suggestions |
| Counselor | To see every student's answers and list, and to step in early | The Students and Match tabs (how each fit was made, which checks failed), and lists flowing into their own Sheets |
| The organisation | Students' data kept safe, costs near zero, rules it controls | Encrypted identities, about 2 cents per evaluation, and every number in rules files the team edits |

## Constraints that shaped it

- **Minors' data.** Grades, family income and displacement status. Identities are encrypted, nothing identifying
  reaches the AI, and real students are sent only once the organisation switches it on.
- **No reliable admission data.** Published admit rates say little about where full-aid international admits go, so
  the tool could not honestly show a chance of admission.
- **A small team and a small budget.** One server, one model (Claude Haiku), a few cents per student, and alerts
  instead of someone watching dashboards.

## Three engines in four weeks

| Version | How it matched | What we learned |
|---|---|---|
| v1, points (early October) | Ten metrics weighted per college from its Common Data Set, IPEDS figures, HubSpot notes, Gemini rating essays | Transparent, but many moving parts to keep right (four data sources, weights per college) |
| v2, the model decides (late October) | One Claude request per student rated every college's chance as high, medium or low | Simple, but the same college's chance moved between runs, and broad rules excluded far too much |
| v3, hybrid fit (live November 1) | Code owns every eligibility rule, Claude scores fit on rubrics with anchor colleges, code adds the SAT and ranks | Stable, explainable to counselors part by part, and the student sees a fit, never a chance |

The turning point was a decision about what the model should not do. Judging admission was its weakest part, and
the organisation already had firm rules for eligibility (test policies, English scores, majors). So the rules moved
into code, where counselors can read them, and the model kept the part where reading a student's own words helps,
which is fit.

## Fitting into how the team already works

- **Their Google Sheets stay the source of truth.** When a student locks in a list, it lands in the counselors' own
  tracking Sheet, matched by the student's email or name. Columns are found by their header, so counselors can keep
  rearranging the Sheet, and only changed cells are written. A second, separate Sheet for the counselors was added
  later on the same mechanism.
- **The words students read.** "Fit", never "chance". The SAT advice is phrased as a suggestion. Comments are short
  and specific to the college.
- **Showing it to people who decide.** Live demos for both sides, each visitor on a private copy of fictional data, with
  an optional guided tour, so a teammate or anyone evaluating the tool can try it in two minutes without an account.
- **A pilot first.** Beta testers' accounts were kept apart from real applicants, so their test lists never count in
  "UGS students applying" or reach the counselors' Sheets.

## Running it

- **Every evaluation is a background job** that records its process, so a deploy or a crash never loses one. It
  restarts by itself within 30 seconds.
- **Deploys never interrupt a student.** Graceful reloads, a short "updating" page in the worst case, and unsaved
  answers kept in the browser.
- **Errors reach a phone.** Telegram alerts for a crashed page, a failed run, the site or server down, or a failed
  backup, with contact details and sign-in links scrubbed out.
- **A bug that only production had.** For almost four weeks, three event hooks (the demo sessions, the password-guess
  limit and the Sheet updates) silently did nothing on the server, while every test and the laptop worked. The cause
  was Django keeping only a weak reference to functions defined inside `ready()`, which the garbage collector
  removed once debug mode was off. It was found by running the old code on a copy of the server's backup under the same web
  server with debug off. The fix was one argument per hook, plus a test that fails if any hook is ever connected
  weakly again.

## Cost and quality

- About 2 US cents and a minute per evaluation. A hash of every input means only real changes trigger a new run, and
  `match_fit` shows the cost of a run before anything is sent.
- 144 automated tests, none of which call the API (the model is replaced in tests). They include a sweep of every
  route as each kind of visitor.
- Every design decision is written down with its reason and who made it, which made changing the engine three times
  safe.

## What I would do next

- **Calibrate against outcomes.** Compare fits with UGS's past admissions results once this season's decisions
  arrive, and keep a fixed set of profiles to re-check the engine after every prompt change.
- **Close the loop with counselors.** Let a counselor mark a suggestion as wrong, and feed those marks into the
  rules files.
- **Two-factor login for counselors**, since their accounts can read every application.

## My role

I scoped the problem with UGS's counseling team, designed the three engines, built and deployed the app, wrote the
integrations, and ran the pilot. The counseling team owns the admission rules and reviews the results. I worked with
Claude Code as a pair programmer.
