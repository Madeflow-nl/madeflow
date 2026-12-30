"""Leg een verkooppunt vast; standaard openbaar, --verborgen om hem van de site te halen."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from core.services.activity_log import log_activity
from customers.models import Customer
from customers.models_verkooppunt import Verkooppunt
from customers.services_verkooppunt import zet_verkooppunt


class Command(BaseCommand):
    help = "Verkooppunt vastleggen (standaard openbaar; --verborgen haalt hem van de site)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True)
        parser.add_argument("--klant", required=True, type=int, help="Klant-id")
        parser.add_argument("--naam", required=True)
        parser.add_argument("--plaats", required=True)
        parser.add_argument("--soort", required=True, choices=Verkooppunt.Soort.values)
        parser.add_argument("--website", default="")
        parser.add_argument("--verborgen", action="store_true", help="Niet tonen op de site")
        parser.add_argument("--toestemming", default="", help="Datum van een 'ja', JJJJ-MM-DD")

    def handle(self, *args: Any, **o: Any) -> None:
        tenant = Tenant.objects.filter(slug=o["tenant"]).first()
        if tenant is None:
            raise CommandError("Onbekende tenant.")
        klant = Customer.objects.for_tenant(tenant).filter(pk=o["klant"]).first()
        if klant is None:
            raise CommandError("Klant bestaat niet bij deze bakkerij.")
        try:
            punt = zet_verkooppunt(
                tenant,
                klant=klant,
                naam=o["naam"],
                plaats=o["plaats"],
                soort=o["soort"],
                website=o["website"],
                openbaar=not o["verborgen"],
                toestemming_op=date.fromisoformat(o["toestemming"]) if o["toestemming"] else None,
            )
        except ValidationError as fout:
            raise CommandError("; ".join(fout.messages)) from fout
        log_activity(
            tenant=tenant,
            actor=None,
            action="verkooppunt_gezet",
            target_type="customer",
            target_id=klant.pk,
            target_label=punt.naam,
            changes={"plaats": punt.plaats, "openbaar": punt.openbaar, "website": punt.website},
        )
        self.stdout.write(f"{punt} openbaar={punt.openbaar}")
