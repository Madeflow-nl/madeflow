"""Eenmalig: pending aanmelders die hun oude cadeaumail al kregen op de lijst zetten.

Besluit 30 sep 2026. Standaard een dry-run met gemaskeerd adres en
aanvraagmoment; pas met --apply wordt er geschreven. Op prod alleen na deploy en
met letterlijk akkoord.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.models import Tenant
from gifts.services.signup_legacy import legacy_pending_signups


class Command(BaseCommand):
    help = "Zet pending aanmelders met een verzonden oude cadeaumail op bevestigd (eenmalig)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant-slug", required=True)
        parser.add_argument(
            "--requested-before",
            required=True,
            help="ISO-moment van de deploy, bv. 2026-10-01T12:00",
        )
        parser.add_argument("--apply", action="store_true", help="Echt schrijven.")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant_slug"]).first()
        if tenant is None:
            raise CommandError("Onbekende tenant.")
        moment = parse_datetime(options["requested_before"])
        if moment is None:
            raise CommandError("Ongeldig moment.")
        if timezone.is_naive(moment):
            moment = timezone.make_aware(moment)
        consents = legacy_pending_signups(tenant, moment, apply=options["apply"])
        for consent in consents:
            asked = (
                timezone.localtime(consent.requested_at).strftime("%Y-%m-%d %H:%M")
                if consent.requested_at
                else "onbekend"
            )
            self.stdout.write(f"  {consent.email[:3]}***  aangevraagd {asked}")
        verb = "bevestigd" if options["apply"] else "zou bevestigen (dry-run)"
        self.stdout.write(f"{len(consents)} aanmelding(en) {verb} bij {tenant.slug}.")
