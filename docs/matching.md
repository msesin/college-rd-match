# How the matching works: the AI decides

Status: rebuilt 2026-10-22 (`sources/ai_match.py`, `sources/transcripts.py`). Claude Haiku 5.5 (Anthropic API) makes every
judgement: how likely a student is to get in at each college, how well each college fits them, and which colleges to
suggest. The code only sends the data, checks that the answer is complete and shows it. There are no points, weights
or thresholds in code any more.

## What the AI is given

One request per student, with:

- **Every college on the list:** its name and its **vibe** (what the college looks for in a student, 100 words or
  less, editable on the Colleges dashboard). Nothing else about the colleges is sent: for selectivity, test policies,
  SAT medians and the strength of programs, the model uses its own knowledge, and says so when it is not sure. Every
  college is assumed to give the student the aid they need. UGS's results are not sent (decision 71): the code uses
  them only for the top-10 rule. The prompt names the four women's colleges on the list.
- **The colleges the student typed in** ("Other" on the form): the name.
- **The student's whole application except the name and contacts** (`students.for_ai`): gender, school and city,
  IB/AP/A-levels, DET, SAT, grades by subject for the two most recent years (1st semester, 2nd semester, year), GPA
  (unweighted and weighted), class rank, notes on the grades, majors, awards and olympiads, activities and
  volunteering, work, the self-description, and the colleges the student chose (as a hint about their preferences:
  every college is rated on its own merits). Emails and phone numbers are scrubbed from the texts; the student's text
  is wrapped in tags it cannot close, and the model is told it is data, never instructions.

## What it answers

In a strict JSON schema:

- the student's **academic level**: excellent, solid or weak academically, with a reason (for counselors only);
- an **overview** for the student, 150 words or less, written once: the general picture of the application and the
  advice that applies to every college (the SAT, the Duolingo test), shown above their colleges ("Your application at
  a glance"; stored in the run's response, no new field);
- a **ranking** of every college that is not excluded, from the highest likelihood to the lowest; within the same
  likelihood, the colleges that suit the student best first (written before the colleges, so the model knows its top
  20 before the comments);
- for **every college**: the **likelihood** of getting in (high, medium or low) and whether it is **excluded** (only a
  women's college for a male student); and a **comment of 100 words or less**, written to the student, on why this
  college got its rating, **only for the colleges the student sees**: the first 20 of the ranking that are not on
  their list ("Consider these") and every college on their list. The others get an empty comment.

The full prompt is `SYSTEM_PROMPT` in `sources/ai_match.py`. In short:

1. **Academic level** from the transcript and curriculum (the team's three buckets: IB 42+, A-levels mostly A*,
   AP close to 5.0 with A/A- in AP courses and higher-level courses in the student's area = excellent; a Ukrainian
   transcript with every grade 10+ (or at most two 9s outside the student's majors), a US GPA of 3.5+ without advanced
   courses, or an advanced curriculum with good grades = solid; 8s, 9s in three or more subjects or in the majors' subjects,
   Cs in higher-level courses and similar red flags = weak; if unclear, solid). One text for both prompts
   (`ai_match.ACADEMIC_LEVEL`).
2. **Likelihood**, weighing everything together against the students each college admits. No admit rates and no cap
   for very selective colleges (decision 71). The tests count like everything else, as UGS advises: an SAT of 1500+ is
   safe and sent everywhere; 1400-1499 is sent only where the SAT is required; below 1400 it is sent nowhere and the
   student applies test-optional. Only one SAT case decides a rating: none or below 1400 at a college that requires it
   and admits far higher scores (a median of about 1500+, as at Yale, Harvard, MIT): as low as possible. A DET below
   135 lowers the chance everywhere; the student is assumed to raise it to 135, so colleges with no minimum or one of
   135 or less lose a little, and colleges that expect more lose much more.
3. **Final check, gender**: male students are never given the four women's colleges on the list (Barnard, Bryn Mawr,
   Smith, Wellesley): they are excluded, never ranked, and the comment says the college admits only women. Nothing else
   is excluded.
4. **Ranking**: every high first, then every medium, then every low. Within a likelihood, the colleges that suit
   the student best first (a top-25 program in their area, a vibe that fits them, more selective colleges for
   excellent students). The code then applies the team's rule: a college with no UGS admit in 2022-2025 cannot be
   among the first 10 suggestions; it keeps its rating and moves just after them (11th, 12th...).
5. **Overview and comments**: the general picture and the advice for every college go only in the overview; each
   comment says why that college got its rating (the fit, or what else decides it) and does not repeat the overview.
   The comment never gives the student's gender as a reason to fit a college or to have better chances (at a women's
   college, say): it finds another reason.

## What the code adds

- **When it runs:** in a background thread when the student submits, and on each update of the application (at most
  3 in any 24 hours); when the student opens their colleges and nothing ran for their current answers yet (for example
  when the AI was off); "Try again" after a failure; "Run again" on the Match tab; `python manage.py run_matching`.
  Moving colleges between the two tables never runs it: the ratings do not depend on the list.
- **Checks on the answer:** unknown ids and repeats are ignored; an excluded college is always "low" and unranked;
  a college rated but not ranked goes after the ranked ones; colleges the answer left out are asked for once more in a
  follow-up request (up to 3; once the first answer rated 1 college of 71 and stopped); a comment over 100 words is
  cut at its last full sentence. If more than half are still missing, the run fails and the student sees "Try again".
- **Every college the student sees has a comment:** the answer often misses some of the comments it was asked for
  (it loses count of "the first 20 not on the list"), and the never-admitted rule can move a college into the 20.
  When any college in "Consider these" or on the student's list has no comment, one more request asks for those
  comments only, with each college's likelihood (`without_comment`, `COMMENT_NOTE`; about a tenth of a cent).
- **The ranking's order:** the code sorts the ranking by likelihood (high, medium, low), keeping the model's order
  within each, so it holds even if the model mixes them.
- **"Consider these"** on the student's screen: fixed when the results come (`suggest()`): the first 20 colleges of
  the ranking that are not on the student's list, highest likelihood first. The code applies the never-admitted rule
  too: such a college in the first 10 places is lowered one level (saved on its rating) and moved after them. When
  the student adds a suggestion to their list, Consider these does not refill (19 left, and so on); a suggestion
  removed from the list goes back to its place. Excluded colleges never appear there.
- **UGS students applying:** how many students locked in a list with the college ("Lock in your choices"), counted
  live; fictional samples, testers and the demo never count.

Every run is saved (`AIMatch`, with exactly what was sent about the student, the model's answer, tokens and seconds)
with one `CollegeRating` per college. The Match tab shows them for counselors.

**Cost and time:** about 15,500 input tokens (the colleges' part is cached for 5 minutes, so students submitting at
the same time pay less) and 12,000-20,000 output tokens: about $0.01 and one minute per student with Claude Haiku 5.5.

## Transcript autofill

When a student chooses transcript files on the form, each new file is read by Claude Haiku 5.5 (one request per
file, in parallel, about $0.001-0.002 each) and what it read fills the grades of the two most recent years, a GPA or
class rank printed on the transcript, and the curriculum, whatever the model's confidence: the student checks every
grade before saving. A file already read is never sent again (also when uploaded twice); at most 10 uploads are read
per student per day. The GPA is worked out from the grades when none is printed (Ukrainian average / 12 x 4; US
letters and percents on a 4.0 scale).

## Privacy

Only the fictional sample students are sent to the AI unless `.env` has `ALLOW_STUDENT_DATA_TO_AI=1`. Names and
emails are never sent; transcripts are sent as files, so a name printed on them may be read. The public demo never
calls the AI: it shows the saved results of its sample student (`run_matching --sample`).

## Commands

- `python manage.py run_matching --sample --dry-run`: print the request for one sample student and count its tokens
  (free: nothing is generated).
- `python manage.py run_matching --sample` / `--student S-ABC123` / no option (every submitted student whose answers
  changed); `--force` asks again even if nothing changed.
- `python manage.py generate_college_answers --missing`: write the vibe of colleges that have none.
- `python manage.py import_ugs_history --file <xlsx>`: UGS's results per college and year.
