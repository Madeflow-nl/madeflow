"""Geef een pakbon-print-agent-credential uit of trek exact een agent van een tenant in.

Het secret verschijnt precies een keer op stdout en wordt nooit als argument,
via ``input()`` of via de omgeving aangenomen. Beheerhandeling, dus ``actor=None``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandError

from core.models import Tenant
from orders.models import PakbonPrintAgent
from orders.services.pakbon_print_agent import (
    issue_pakbon_print_credential,
    revoke_pakbon_print_credential,
)

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    help = "Geef een tenantgebonden pakbon-print-agent-credential uit of trek een agent in."

    def add_arguments(self, parser: CommandParser) -> None:
        actions = parser.add_subparsers(dest="action", required=True)

        issue = actions.add_parser("issue", help="Geef een nieuw credential eenmaal uit")
        issue.add_argument("--tenant", required=True, help="Exacte tenant-slug")
        issue.add_argument(
            "--label", required=True, help="Unieke niet-persoonlijke naam van de print-computer"
        )

        revoke = actions.add_parser("revoke", help="Trek exact een actief credential in")
        revoke.add_argument("--tenant", required=True, help="Exacte tenant-slug")
        revoke.add_argument("--agent-id", required=True, type=int, help="Exact numeriek agent-id")
        revoke.add_argument(
            "--confirm",
            action="store_true",
            help="Bevestig de onomkeerbare intrekking",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = self._tenant(options["tenant"])
        if options["action"] == "issue":
            self._issue(tenant=tenant, label=options["label"])
            return
        self._revoke(
            tenant=tenant,
            agent_id=options["agent_id"],
            confirmed=bool(options["confirm"]),
        )

    def _tenant(self, slug: str) -> Tenant:
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise CommandError(f"Geen tenant met slug '{slug}'.")
        return tenant

    def _issue(self, *, tenant: Tenant, label: str) -> None:
        normalized_label = label.strip()
        if not normalized_label or len(normalized_label) > 120:
            raise CommandError("Label moet 1 tot en met 120 tekens bevatten.")
        if (
            PakbonPrintAgent.objects.for_tenant(tenant)
            .filter(label__iexact=normalized_label, revoked_at__isnull=True)
            .exists()
        ):
            raise CommandError("Er bestaat al een actieve print-agent met dit label.")

        try:
            issued = issue_pakbon_print_credential(tenant=tenant, label=normalized_label)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Aangemaakt: tenant={tenant.slug} agent-id={issued.agent.pk} "
                f"label={issued.agent.label}"
            )
        )
        self.stdout.write(f"Eenmalig secret: {issued.raw_secret}")

    def _revoke(self, *, tenant: Tenant, agent_id: int, confirmed: bool) -> None:
        if not confirmed:
            raise CommandError("Intrekken vereist --confirm.")
        if agent_id < 1:
            raise CommandError("Agent-id moet een positief geheel getal zijn.")

        revoked = revoke_pakbon_print_credential(tenant=tenant, agent_id=agent_id)
        if not revoked:
            raise CommandError("Geen actieve print-agent met dit agent-id binnen deze tenant.")
        self.stdout.write(
            self.style.SUCCESS(f"Ingetrokken: tenant={tenant.slug} agent-id={agent_id}")
        )
