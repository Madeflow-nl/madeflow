"""Management command to send a test email via the configured backend."""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand, CommandError, CommandParser

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Send a test email to verify Mailgun/email configuration"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("recipient", type=str, help="Email address to send test to")

    def handle(self, *args: Any, **options: Any) -> None:
        recipient: str = options["recipient"]

        if not recipient or "@" not in recipient:
            raise CommandError(f"Invalid email address: {recipient}")

        backend = settings.EMAIL_BACKEND
        self.stdout.write(f"Email backend: {backend}")
        self.stdout.write(f"From: {settings.DEFAULT_FROM_EMAIL}")
        self.stdout.write(f"To: {recipient}")

        msg = EmailMessage(
            subject="Test email van bakery backoffice",
            body="<h1>Het werkt!</h1><p>Dit is een test email vanuit het bakery backoffice platform.</p>",
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
        )
        msg.content_subtype = "html"

        try:
            msg.send()
            self.stdout.write(self.style.SUCCESS(f"Email verzonden naar {recipient}"))
        except Exception as e:
            raise CommandError(f"Email verzenden mislukt: {e}") from e
