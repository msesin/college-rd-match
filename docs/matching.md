# How the matching works: checks in code, the fit by the AI

Status: the fit engine (`sources/ai_match_fit.py`, decisions 73-75), live since 2026-11-01 and the only matching since
decision 86. The code checks every college (gender, SAT, DET, majors), Claude Haiku 5.5 rates how well each college
that passes fits the student (majors and vibe), the code adds the SAT part and ranks, and Claude writes an overview and
a comment on each college the student sees. The student sees a fit out of 10, never a chance of admission.

## When it runs, and what is kept

- In a background thread when the student submits, and on each update of the application (at most 3 in any 24
  hours); when the student opens their colleges and nothing ran for their current answers yet (for example when the
  AI was off); "Try again" after a failure; "Run again" on the Match tab; `python manage.py run_matching`. A run cut
  off by a restart or reload of the site starts again by itself within 30 seconds (decision 78). Moving colleges
  between the two tables never runs it.
- A run is skipped when nothing it sends changed (the input hash: the student's answers, the colleges' facts and
  vibes, the prompts and the rules). Changing a prompt or a rule therefore evaluates every student again on their
  next visit.
- When the last 5 runs that reached the AI (any students) all failed, new runs wait, with one try every 30 minutes
  until one works (`ai_common.paused`), so a broken key or no credit does not cost a request per visitor.
- Every run is saved (`AIMatch`, with exactly what was sent about the student, the model's answers, tokens and
  seconds) with one `CollegeRating` per college. The Match tab shows them for counselors.
- **UGS students applying:** how many students locked in a list with the college ("Lock in your choices"), counted
  live; fictional samples and testers never count.

## Transcript autofill

When a student chooses transcript files on the form, each new file is read by Claude Haiku 5.5 (one request per
file, in parallel, about $0.001-0.002 each) and what it read fills the grades of the two most recent years, a GPA or
class rank printed on the transcript, and the curriculum, whatever the model's confidence: the student checks every
grade before saving. A file already read is never sent again (also when uploaded twice); at most 10 uploads are read
per student per day. The GPA is worked out from the grades when none is printed (Ukrainian average / 12 x 4; US
letters and percents on a 4.0 scale).

## The fit engine

`sources/ai_match_fit.py` (decisions 73-75). The code filters; Claude rates two parts of the fit on detailed rubrics;
the code adds the SAT part. Every college is assumed to give UGS's students a similar chance of
admission, so there are no reach / target / likely groups. The numbers are in files the team edits:
`data/applicant_strength.json`, `data/matching_groups.json` ("fit"), `data/international_olympiads.json`
(`match_fit --write-rules` writes the defaults).

1. **College facts** (`import_college_facts`): each college's SAT policy and 25th-75th percentiles, DET minimum,
   whether it admits only women, the majors it awards degrees in (IPEDS 2023) and its Niche program ranks. Read-only
   on the dashboard.
2. **Checks** (`sources/college_checks.py`): a male student is not given a women's college; without an SAT of 1400, a
   test-required college is dropped; a college that offers none of the student's majors, or a close one on the majors
   graph, is dropped; the DET drops nothing (notes such as "raise the DET to 135" go to the comments). A college the
   student chose stays on their list, "Not advised", with the reason.
3. **Fit, by Claude** (3 requests, the same 3 anchor colleges in each), never seeing grades, test scores or UGS's
   results, and told that prestige must not raise the fit:
   - majors: each of the student's majors 0-100 for the college's program in it (95-100 one of the best in the US;
     85-94 excellent; 70-84 strong; 55-69 a standard major; 40-54 a concentration, minor or close neighbour; 20-39
     loosely related; 0-19 not offered);
   - vibe: five parts of 0-20 each: values (the self-summary), activities, achievements, learning environment,
     community.
4. **The fit out of 10, in code:**

   | Part | Points | How |
   |---|---|---|
   | Majors | 3 | the major scores, weighted 60/25/15 (two majors 70/30) |
   | Vibe | 4 | the five parts out of 100 |
   | SAT | 3 | the student's SAT against the college's 25th-75th percentile range (below) |

   The SAT part: 100% at or above the 75th percentile, 50% at the 25th, a straight line between; below the 25th it
   falls to 0 at 100 points under it; more than 30 points above the 75th it eases off, down to 60%. A high SAT suits
   colleges whose students score like that best; a lower SAT suits colleges with a lower range. The SAT part counts
   only where the student sends the score by UGS's advice (below); elsewhere, as at a test-blind college, the majors
   and vibe parts are scaled to 10.
5. **Consider these**: the 20 best fits among the colleges kept and not on the student's list, best first (ties: the
   major score, then a seeded order, never the name). A college with no UGS admit in 2022-2025 is never in the first
   10 (the screen says so before the first one). UGS's results change nothing else, and neither does how many UGS
   students are applying this year.
6. **Overview and comments** (1 request): the overview covers the general picture and the tests (no DET advice for a
   student exempt from it); each college the student sees gets a comment explaining its fit, with one sentence on how
   the student's self-description fits the college's vibe. Never the chance of admission.

Colleges a student types in ("Other", not on UGS's list): one small request per name (`sources/typed_colleges.py`,
about $0.001 each) asks Claude Haiku, from its own knowledge, for the basic facts of a name not looked up yet (SAT
policy, SAT 25th/75th percentiles, DET minimum, women only). One name per request, because the answer is shared by
every student who types that name: text typed as one "name" is never read next to another college's (decision 84).
They are stored once per name (TypedCollege), shown on the
dashboard after UGS's colleges as AI estimates to verify, and used for the same checks and SAT part; a fact it could not
find does not count, and the comment says so. They are never suggested to other students.

Also computed, for counselors and the overview only: achievements (Claude lists them, the code decides their level)
and the academic level, shown to counselors as "Academic strength" (the team's rule; overall excellent for a Ukrainian
student with SAT 1500+, DET 135+ and an international olympiad). The applicant strength (points) is still stored with
each run but no longer shown (decision 77).

On the student's screen, a fit run shows "Fit 8.4" for every college (only the fit itself, with a general description
of what it measures: no points per part), "Not advised" in light red, "A weaker fit: see the comment" on their own
list for a fit of 4 or less, and Consider these as one list, best first; a college the top-10 rule moved has a grey note
in its window. The Match tab shows every part, the major and vibe scores, the checks and the strength.

UGS's SAT advice here: 1500 or more, send it everywhere it counts; 1400-1499, send it where it is required or where the
college's median (the middle of its 25th-75th percentile range) is at or below the score; below 1400 or none, apply
without it. The SAT part of the fit counts exactly where the score is sent.

A run costs about $0.012-0.023 (the achievements about $0.001, the fit about $0.01, the comments about $0.006).

## Privacy

Only the fictional sample students are sent to the AI unless `.env` has `ALLOW_STUDENT_DATA_TO_AI=1`. Names and
emails are never sent; transcripts are sent as files, so a name printed on them may be read. The fit requests never
include grades, test scores or UGS's results. The demos never call the AI: they show results saved for their five sample profiles, and `claude.call` refuses
any request during a demo visit (decision 88).

## Commands

- `python manage.py run_matching --sample` / `--student S-ABC123` / no option (every submitted student whose answers
  changed); `--force` asks again even if nothing changed.
- `python manage.py match_fit --student S-ABC123` (or `--sample`): what the fit engine decides in code for a student,
  and the cost estimate (nothing is sent). `--send` runs it and writes a report to `data/experiments/fit/`; `--save`
  also makes it the student's match; `--seed` deals the colleges into batches differently, `--anchors` chooses
  the colleges rated in every batch, `--print` shows every request; `--write-rules` writes the rules files.
- `python manage.py import_college_facts --from data/server_upload/facts`: the facts the fit engine checks.
- `python manage.py generate_college_answers --missing`: write the vibe of colleges that have none.
- `python manage.py import_ugs_history --file <xlsx>`: UGS's results per college and year.
