"""Check the Telegram alerts end to end: the settings, the bot, and two messages to the alert chat.

Usage:
  python manage.py test_alerts           # sends a test message and an example error alert

Works on a laptop too (the site itself sends alerts only on the server). docs/alerts.md has the setup.
"""

import logging
import os
import sys

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from sources import alerts


class Command(BaseCommand):
    help = "Send a test message and an example error alert to the Telegram alert chat"

    def handle(self, *args, **opts):
        missing = [k for k in ("ALERT_BOT_TOKEN", "ALERT_CHAT_ID") if not os.environ.get(k)]
        if missing:
            raise CommandError(f"Set {' and '.join(missing)} in .env (docs/alerts.md), then run this again.")
        try:
            me = alerts.telegram("getMe").json()
        except Exception as exc:
            raise CommandError(f"Could not reach Telegram: {type(exc).__name__}")
        if not me.get("ok"):
            raise CommandError("Telegram does not accept ALERT_BOT_TOKEN: copy it again from @BotFather.")
        self.stdout.write(f"Bot: @{me['result']['username']}")

        if not alerts.send(f"✅ Test message from {alerts.project_name()}: alerts reach this chat."):
            raise CommandError("Telegram refused the message. Check ALERT_CHAT_ID, and that you pressed Start in a "
                               "chat with the bot (a bot cannot write to you first).")
        try:
            raise RuntimeError("This is a test error from manage.py test_alerts; nothing is wrong.")
        except RuntimeError:
            record = logging.LogRecord("sources.test_alerts", logging.ERROR, __file__, 0,
                                       "Example error alert for S-EXAMPL", None, sys.exc_info())
        alerts.send(alerts.describe(record))
        self.stdout.write(self.style.SUCCESS("Sent 2 messages: a test message and an example error alert."))

        if not os.environ.get("HEALTHCHECK_URL"):
            self.stdout.write("HEALTHCHECK_URL is not set: no heartbeat (needed on the server, docs/alerts.md).")
        if not settings.ALERTS:
            self.stdout.write("Errors on this computer are not sent (DJANGO_DEBUG=1); on the server they are.")
