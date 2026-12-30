"""Geef een oven-screencredential uit of trek exact één tenantdevice in."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandError

from core.models import Tenant
from production.models import OvenScreenDevice
from production.services.oven_screen_device import (
    issue_oven_screen_credential,
    revoke_oven_screen_credential,
)

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    help = "Geef een tenantgebonden oven-screencredential uit of trek een device in."

    def add_arguments(self, parser: CommandParser) -> None:
        actions = parser.add_subparsers(dest="action", required=True)

        issue = actions.add_parser("issue", help="Geef een nieuw credential eenmaal uit")
        issue.add_argument("--tenant", required=True, help="Exacte tenant-slug")
        issue.add_argument("--label", required=True, help="Unieke niet-persoonlijke devicenaam")

        revoke = actions.add_parser("revoke", help="Trek exact één actief credential in")
        revoke.add_argument("--tenant", required=True, help="Exacte tenant-slug")
        revoke.add_argument("--device-id", required=True, type=int, help="Exact numeriek device-id")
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
            device_id=options["device_id"],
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
            OvenScreenDevice.objects.for_tenant(tenant)
            .filter(
                label__iexact=normalized_label,
                revoked_at__isnull=True,
            )
            .exists()
        ):
            raise CommandError("Er bestaat al een actief oven-screen met dit label.")

        try:
            issued = issue_oven_screen_credential(
                tenant=tenant,
                label=normalized_label,
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Aangemaakt: tenant={tenant.slug} device-id={issued.device.pk} "
                f"label={issued.device.label}"
            )
        )
        self.stdout.write(f"Eenmalig secret: {issued.raw_secret}")

    def _revoke(self, *, tenant: Tenant, device_id: int, confirmed: bool) -> None:
        if not confirmed:
            raise CommandError("Intrekken vereist --confirm.")
        if device_id < 1:
            raise CommandError("Device-id moet een positief geheel getal zijn.")

        revoked = revoke_oven_screen_credential(
            tenant=tenant,
            device_id=device_id,
        )
        if not revoked:
            raise CommandError("Geen actief oven-screen met dit device-id binnen deze tenant.")
        self.stdout.write(
            self.style.SUCCESS(f"Ingetrokken: tenant={tenant.slug} device-id={device_id}")
        )
