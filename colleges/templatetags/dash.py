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


@register.simple_tag(takes_context=True)
def demo_user(context):
    """True when the public demo account (sources/accounts.py) is logged in."""
    from sources.accounts import DEMO_USERNAME

    request = context.get("request")
    return bool(request and request.user.is_authenticated and request.user.username == DEMO_USERNAME)


@register.simple_tag
def ai_warnings():
    """Why the AI may be silently off, for staff pages: no key, real students not allowed, or .env changed after
    the site started (Django reads .env only at start)."""
    from datetime import datetime

    from django.conf import settings

    from sources.ai_match import real_students_allowed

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


@register.simple_tag
def beta_notice():
    from django.conf import settings

    return getattr(settings, "BETA_NOTICE", False)


@register.simple_tag
def demo_reset_seconds():
    """Seconds until the next demo reset (cron runs every RESET_MINUTES on the clock: :00, :10, :20, ...)."""
    import time

    from sources.accounts import RESET_MINUTES

    period = RESET_MINUTES * 60
    return int(period - time.time() % period)
