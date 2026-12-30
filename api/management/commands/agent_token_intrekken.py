"""Trek één agent-sleutel van een tenant in (platform-noodpad). Onomkeerbaar."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandError

from api.services.agent_token import trek_in
from core.models import Tenant

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    help = "Trek één actieve agent-sleutel van een tenant in."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Exacte tenant-slug")
        parser.add_argument("--sleutel-id", required=True, type=int, dest="token_id")
        parser.add_argument("--bevestig", action="store_true", help="Bevestig de intrekking")

    def handle(self, *args: Any, **options: Any) -> None:
        if not options["bevestig"]:
            raise CommandError("Intrekken is onomkeerbaar; herhaal met --bevestig.")
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError("Geen tenant met deze slug.")
        if not trek_in(tenant=tenant, token_id=options["token_id"], door=None):
            raise CommandError("Geen actieve sleutel met dit id bij deze tenant.")
        self.stdout.write(self.style.SUCCESS("Ingetrokken."))
