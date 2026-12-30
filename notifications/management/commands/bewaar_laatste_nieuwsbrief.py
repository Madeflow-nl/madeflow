"""Bewaar een al verstuurde editie als 'laatste', zodat nieuwe lezers hem na bevestigen krijgen.

Voor edities die niet via `send_newsletter --als-laatste` gingen (bv. december 2026, via de
Postmark-API). Afbeeldingen met `src="cid:naam.jpg"` worden `src="<--beeld-basis>naam.jpg"`.
Dry-run tenzij --bewaar.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from core.models import Tenant
from notifications.services.newsletter_latest import store_latest_newsletter


class Command(BaseCommand):
    help = "Bewaar een verstuurde nieuwsbrief als laatste editie voor nieuwe lezers."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant-slug", required=True)
        parser.add_argument("--html", required=True, type=Path)
        parser.add_argument("--text", required=True, type=Path)
        parser.add_argument("--subject", required=True)
        parser.add_argument("--tag", required=True)
        parser.add_argument("--beeld-basis", default="", help="https-map van de afbeeldingen")
        parser.add_argument("--verstuurd-op", default="", help="ISO-datum, bv. 2026-12-13")
        parser.add_argument("--bewaar", action="store_true", help="Echt bewaren.")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant_slug"]).first()
        if tenant is None:
            raise CommandError("Onbekende bakkerij.")
        html = options["html"].read_text(encoding="utf-8")
        text = options["text"].read_text(encoding="utf-8")
        basis = options["beeld_basis"]
        if basis:
            if not basis.startswith("https://"):
                raise CommandError("--beeld-basis moet met https:// beginnen.")
            html = re.sub(
                r"""src=(["'])cid:([^"']+)\1""",
                lambda m: f"src={m.group(1)}{basis.rstrip('/')}/{m.group(2)}{m.group(1)}",
                html,
            )
        sent_at = None
        if options["verstuurd_op"]:
            sent_at = timezone.make_aware(datetime.fromisoformat(options["verstuurd_op"]))
        if not options["bewaar"]:
            self.stdout.write(
                f"DRY-RUN: zou bewaren: tag {options['tag']}, onderwerp {options['subject']!r}, "
                f"{len(html)} tekens HTML, {len(text)} tekens tekst."
            )
            return
        try:
            store_latest_newsletter(
                tenant,
                tag=options["tag"],
                subject=options["subject"],
                html=html,
                text=text,
                sent_at=sent_at,
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write("Bewaard als laatste editie.")
