"""Geef een agent-sleutel uit namens een eigenaar (platform-noodpad naast de beheerkaart).

Het geheim verschijnt precies één keer op stdout. De eigenaar moet een actieve owner van
de tenant zijn; de sleutel valt weg zodra dat niet meer zo is (ADR-0018).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from api.models import AgentScope
from api.services.agent_token import TOEGESTANE_LOOPTIJDEN, geef_uit
from core.models import Tenant

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    help = "Geef een agent-sleutel uit voor een tenant, namens een eigenaar."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Exacte tenant-slug")
        parser.add_argument("--eigenaar", required=True, help="E-mailadres van een actieve owner")
        parser.add_argument("--label", required=True, help="Herkenbare naam van de sleutel")
        parser.add_argument(
            "--scope", action="append", required=True, choices=AgentScope.values, dest="scopes"
        )
        parser.add_argument("--dagen", type=int, default=90, choices=TOEGESTANE_LOOPTIJDEN)

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError("Geen tenant met deze slug.")
        user = User.objects.filter(email__iexact=options["eigenaar"]).first()
        if user is None:
            raise CommandError("Geen gebruiker met dit e-mailadres.")
        try:
            uitgegeven = geef_uit(
                tenant=tenant,
                door=user,
                label=options["label"],
                scopes=options["scopes"],
                dagen=options["dagen"],
            )
        except (PermissionError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        token = uitgegeven.token
        self.stdout.write(
            self.style.SUCCESS(
                f"Aangemaakt: tenant={tenant.slug} sleutel-id={token.pk} label={token.label} "
                f"verloopt={token.verloopt_op:%Y-%m-%d}"
            )
        )
        self.stdout.write("Geheim (wordt niet opnieuw getoond):")
        self.stdout.write(uitgegeven.geheim)
