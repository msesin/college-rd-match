import os

from django import template

register = template.Library()


@register.filter
def get_item(d, key):
    return d.get(key)


@register.filter
def attr_of(obj, name):
    return getattr(obj, name, None)


@register.filter
def choice_label(obj, name):
    return getattr(obj, f"get_{name}_display")()


@register.filter
def choice_rank(value):
    from colleges.columns import CHOICE_ORDER

    return CHOICE_ORDER.get(value, 0)


@register.filter
def grades_text(grades):
    """{"Biology": 11, "Algebra": {"s1": 10, "s2": 11}} -> 'Biology 11 · Algebra S1 10, S2 11'"""
    from sources.transcripts import grade_text, subject_text

    return " · ".join(f"{subject_text(k, v)} {grade_text(v)}" for k, v in (grades or {}).items())


@register.filter
def rank_text(top_pct):
    """5.0 -> 'top 5%'; 100 -> 'not in the top 50%'."""
    if top_pct in (None, ""):
        return ""
    return "not in the top 50%" if float(top_pct) >= 100 else f"top {float(top_pct):g}%"


@register.simple_tag
def static_v(path):
    """A static file's URL with its modification time (?v=...), so a browser loads a changed file at once instead of
    its cached copy (the static files are served under fixed names; decision 90)."""
    import os

    from django.contrib.staticfiles import finders
    from django.templatetags.static import static

    found = finders.find(path)
    return f"{static(path)}?v={int(os.path.getmtime(found)) if found else 0}"


CURRICULUM_SHORT = {"no": "Ukrainian", "ap": "US high school", "ib": "IB", "alevels": "A-levels", "other": "Other system"}


@register.filter
def curriculum_short(code):
    """The school system in a word or two, for the Students tab ('ib' -> 'IB')."""
    return CURRICULUM_SHORT.get(code, code)


@register.simple_tag(takes_context=True)
def tour_offer(context):
    """"1" on the first page after a demo login: the guided tour's welcome pops up (tour.js, decision 90). Once only."""
    request = context.get("request")
    return "1" if request and request.session.pop("tour_offer", False) else ""


@register.simple_tag(takes_context=True)
def demo_user(context):
    """True when the public demo account (sources/accounts.py) is logged in."""
    from sources.accounts import DEMO_USERNAME

    request = context.get("request")
    return bool(request and request.user.is_authenticated and request.user.username == DEMO_USERNAME)


@register.simple_tag(takes_context=True)
def demo_staff(context):
    """True for the demo of the counselors' pages (sources/accounts.py, decision 77)."""
    from sources.accounts import is_demo_staff

    request = context.get("request")
    return bool(request and is_demo_staff(request.user))


@register.simple_tag
def ai_warnings():
    """Why the AI may be silently off, for staff pages: no key, real students not allowed, or .env changed after
    the site started (Django reads .env only at start)."""
    from datetime import datetime

    from django.conf import settings

    from sources.ai_common import real_students_allowed

    out = []
    if not os.environ.get("CLAUDE_API_KEY"):
        out.append("No Claude key (CLAUDE_API_KEY): students are not evaluated by the AI and transcripts are not read.")
    elif not real_students_allowed():
        out.append("The AI is off for real students (ALLOW_STUDENT_DATA_TO_AI is not 1): they are not evaluated, "
                   "their transcripts are not read, and they type their grades in.")
    if not os.environ.get("STUDENT_EMAIL_DOMAINS", "").strip():
        out.append("Sign-up is open only to students whose email was added in the admin. To let anyone with your "
                   "organisation's email sign up (and only them), set STUDENT_EMAIL_DOMAINS (e.g. ugs.foundation) in .env.")
    env = getattr(settings, "ENV_FILE", None)
    if env and env.exists() and env.stat().st_mtime > getattr(settings, "STARTED_AT", 0) + 2:
        changed = datetime.fromtimestamp(env.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        out.append(f".env was changed ({changed}) after the site started, so the change is not in use yet: restart "
                   "the site (on the server: sudo systemctl restart ugs).")
    return out


NICHE_RANK = __import__("re").compile(r"(?:Niche )?#(\d{1,3})\b")


def niche_hint(n):
    return f"Niche ranks US colleges in each field. #{n} means one of the {n} best programs in the country for it"


@register.filter
def niche_hints(text):
    """A comment with each Niche rank ("Niche #3") given a hint on hover: what the number means (decision 75)."""
    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    return mark_safe(NICHE_RANK.sub(lambda m: f'<abbr class="hint" tabindex="0" title="{escape(niche_hint(m.group(1)))}">'
                                              f'{escape(m.group(0))}</abbr>', escape(text or "")))


@register.filter
def fit_class(value):
    """The tint of a fit on the student's screen: strong (8 or more), good (6.5 or more) or fair."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "fair"
    return "strong" if value >= 8 else "good" if value >= 6.5 else "fair"
