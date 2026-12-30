"""Nieuwsbrief versturen met per ontvanger de eigen afmeldlink.

Dry-run tenzij --send. Zie docs/features/afmelden-een-klik.md, logica in
notifications/services/newsletter_send.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from notifications.services.newsletter_send import (
    AUDIENCES,
    NewsletterSendError,
    audience_recipients,
    load_newsletter_content,
    read_recipients,
    send_newsletter,
)


class Command(BaseCommand):
    help = "Verstuur een nieuwsbrief via de broadcast-stream (dry-run tenzij --send)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant-slug", required=True)
        parser.add_argument("--html", required=True, type=Path)
        parser.add_argument("--text", required=True, type=Path)
        parser.add_argument("--subject", required=True)
        parser.add_argument("--tag", required=True, help="Naam van deze mailing (idempotentie).")
        who = parser.add_mutually_exclusive_group(required=True)
        who.add_argument("--recipients", type=Path, help="Bestand, één adres per regel.")
        who.add_argument("--audience", choices=AUDIENCES)
        parser.add_argument("--inline", action="append", default=[], help="PAD:CID")
        parser.add_argument("--from", dest="from_email", default="")
        parser.add_argument("--limit", type=int, default=None)
        parser.add_argument("--pause", type=float, default=0.5)
        parser.add_argument("--send", action="store_true", help="Echt versturen.")
        parser.add_argument(
            "--als-laatste",
            action="store_true",
            help="Bewaar deze editie als 'laatste' voor nieuwe lezers (alleen met --send, "
            "zonder --limit en zonder --inline: afbeeldingen moeten https-links zijn).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from notifications.services import _get_from_email

        tenant = Tenant.objects.filter(slug=options["tenant_slug"]).first()
        if tenant is None:
            raise CommandError("Onbekende bakkerij.")
        if options["als_laatste"] and (options["inline"] or options["limit"] is not None):
            raise CommandError("--als-laatste kan niet met --inline of --limit.")
        try:
            content = load_newsletter_content(
                subject=options["subject"],
                html_path=options["html"],
                text_path=options["text"],
                inline=options["inline"],
            )
            recipients = (
                read_recipients(options["recipients"])
                if options["recipients"]
                else audience_recipients(tenant, options["audience"])
            )
            send = bool(options["send"])
            self.stdout.write(
                f"{'VERSTUREN' if send else 'DRY-RUN, er gaat niets weg'}: "
                f"{len(recipients)} adressen, tag {options['tag']}"
            )
            totals = send_newsletter(
                tenant,
                content,
                recipients,
                tag=options["tag"],
                from_email=options["from_email"] or _get_from_email(tenant),
                send=send,
                limit=options["limit"],
                pause=options["pause"],
                report=self.stdout.write,
            )
        except (NewsletterSendError, OSError) as exc:
            raise CommandError(str(exc)) from None
        if options["als_laatste"] and send:
            from django.utils import timezone

            from notifications.services.newsletter_latest import store_latest_newsletter

            try:
                store_latest_newsletter(
                    tenant,
                    tag=options["tag"],
                    subject=content.subject,
                    html=content.html,
                    text=content.text,
                    sent_at=timezone.now(),
                )
            except ValueError as exc:
                raise CommandError(f"Verstuurd, maar niet bewaard als laatste: {exc}") from None
            self.stdout.write("Bewaard als laatste editie voor nieuwe lezers.")
        self.stdout.write("Klaar: " + ", ".join(f"{k} {v}" for k, v in sorted(totals.items())))
