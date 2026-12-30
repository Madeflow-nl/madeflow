"""Zet de 2FA-hoofdschakelaar per tenant, of in één keer voor alle staging-tenants.

De Beveiliging-tab is de gewone weg, maar die zit ín de backoffice: staat 2FA aan
en is de wizard nog open, dan kom je er niet bij. Dit commando is de weg eromheen
en gebruikt dezelfde service, zodat elke wijziging in het activity-log blijft staan.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from core.models import Tenant

if TYPE_CHECKING:
    from django.core.management.base import CommandParser
    from django.db.models import QuerySet


class Command(BaseCommand):
    help = (
        "Zet tweestapsverificatie aan of uit voor een tenant (--tenant <slug>) of "
        "voor alle tenants zonder eigen domein (--all-staging). Gelogd per tenant."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        doel = parser.add_mutually_exclusive_group(required=True)
        doel.add_argument("--tenant", help="Slug van één tenant")
        doel.add_argument(
            "--all-staging",
            action="store_true",
            help="Alle actieve tenants zonder eigen domein ({slug}.madeflow.nl)",
        )

        stand = parser.add_mutually_exclusive_group(required=True)
        stand.add_argument("--on", action="store_true", help="2FA verplicht stellen")
        stand.add_argument("--off", action="store_true", help="2FA-plicht opheffen")

        parser.add_argument(
            "--actor",
            default="madeflow",
            help="Username die als verantwoordelijke in het audit-log komt",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon wat er zou gebeuren, zonder iets te wijzigen",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        active: bool = bool(options["on"])
        actor = self._get_actor(options["actor"])
        tenants = self._get_tenants(options)

        if not tenants:
            self.stdout.write(self.style.WARNING("Geen tenants gevonden voor deze selectie."))
            return

        stand = "AAN" if active else "UIT"
        for tenant in tenants:
            self._apply(tenant, active, actor, stand, dry_run=bool(options["dry_run"]))

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\nDry-run: er is niets gewijzigd."))

    def _get_actor(self, username: str) -> User:
        """De gebruiker die in het audit-log als verantwoordelijke komt te staan."""
        actor = User.objects.filter(username=username).first()
        if actor is None:
            raise CommandError(
                f"Actor '{username}' bestaat niet. Geef een bestaande username via --actor."
            )
        return actor

    def _get_tenants(self, options: dict[str, Any]) -> list[Tenant]:
        """Eén tenant op slug, of alle actieve tenants zonder eigen domein."""
        if options["all_staging"]:
            qs: QuerySet[Tenant] = Tenant.objects.filter(is_active=True, domain="")
            return list(qs.order_by("slug"))

        slug = options["tenant"]
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise CommandError(f"Geen tenant met slug '{slug}'.")
        return [tenant]

    def _apply(
        self, tenant: Tenant, active: bool, actor: User, stand: str, *, dry_run: bool
    ) -> None:
        """Zet de schakelaar voor één tenant en rapporteer wat er gebeurde."""
        from core.services.totp_policy_service import set_totp_master

        if bool(tenant.totp_active) == active:
            self.stdout.write(f"  {tenant.slug}: stond al {stand}, ongemoeid gelaten")
            return

        if dry_run:
            self.stdout.write(f"  {tenant.slug}: zou {stand} worden")
            return

        # confirm=True: het uitzetten is hier de expliciete bedoeling van de operator.
        set_totp_master(tenant=tenant, active=active, actor=actor, confirm=True)
        self.stdout.write(self.style.SUCCESS(f"  {tenant.slug}: 2FA staat nu {stand}"))
