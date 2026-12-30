"""Management command to create a fully onboarded tenant."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.logging import get_logger

logger = get_logger(__name__)


def _factuurprefix(slug: str) -> str:
    """Drie letters of cijfers uit de slug plus F; past op ``Tenant.invoice_prefix``."""
    letters = re.sub(r"[^A-Za-z0-9]", "", slug)[:3].upper() or "BAK"
    return f"{letters}F"


class Command(BaseCommand):
    help = (
        "Create a fully onboarded tenant with admin user, VAT categories, "
        "BrandKit, BakerySettings, and pakbon defaults. Idempotent: safe to re-run."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--name", required=True, help="Bakery name (e.g. 'Bakkerij Pansen')")
        parser.add_argument(
            "--domain",
            default="",
            help="Domain (e.g. 'bakkerijpansen.nl'). Optioneel - zonder domein draait de tenant op staging ({slug}.madeflow.nl).",
        )
        parser.add_argument("--admin-email", required=True, help="Email for the admin user")
        parser.add_argument("--admin-password", required=True, help="Password for the admin user")
        parser.add_argument("--mollie-key", default="", help="Mollie API key (optional)")

    @staticmethod
    def _bestaande_bakkerij() -> Any:
        """De bakkerij die deze installatie al heeft, of None."""
        from core.management.commands.zet_lege_standaardtenant_uit import (
            STANDAARD_SLUG,
            tenant_in_gebruik,
        )
        from core.models import Tenant

        for tenant in Tenant.objects.order_by("pk"):
            if tenant.slug != STANDAARD_SLUG or tenant_in_gebruik(tenant):
                return tenant
        return None

    def handle(self, *args: Any, **options: Any) -> None:
        from django.conf import settings
        from django.contrib.auth.models import User
        from django.utils.text import slugify

        from branding.models import BrandKit
        from core.models import MaintenanceState, Tenant
        from orders.models import PickupLocation
        from products.models import PriceCategory, VatCategory
        from site_settings.models import BakerySettings

        name: str = options["name"]
        domain: str = options["domain"]
        admin_email: str = options["admin_email"]
        admin_password: str = options["admin_password"]
        mollie_key: str = options["mollie_key"]

        # Vóór elke schrijfactie: een zwak wachtwoord stopt het commando zonder halve tenant.
        try:
            validate_password(admin_password, User(username=admin_email, email=admin_email))
        except ValidationError as exc:
            raise CommandError("Wachtwoord te zwak: " + " ".join(exc.messages)) from exc

        slug = slugify(name)

        # Eén bakkerij per installatie, tenzij MEERDERE_BAKKERIJEN aan staat. De tenant
        # "default" uit migratie core/0002 telt alleen mee als hij in gebruik is. Vóór elke
        # schrijfactie.
        if not settings.MEERDERE_BAKKERIJEN and not Tenant.objects.filter(slug=slug).exists():
            bestaande = self._bestaande_bakkerij()
            if bestaande is not None:
                raise CommandError(
                    f"Deze installatie heeft al een bakkerij: '{bestaande.name}'. "
                    "MadeFlow draait één bakkerij per installatie. Een tweede bakkerij vraagt "
                    "een eigen installatie; opnieuw beginnen met een andere naam staat in "
                    "docs/features/zelf-installeren.md."
                )

        # ── 1. Tenant ──────────────────────────────────────────
        tenant, created = Tenant.objects.get_or_create(
            slug=slug,
            defaults={
                "name": name,
                "domain": domain,
                # Gedeeld verzenddomein zodat order-mail direct werkt. Alleen bij
                # aanmaak (defaults); een bestaande sender_domain blijft ongemoeid.
                "sender_domain": settings.SHARED_SENDER_DOMAIN,
                "hosting_mode": Tenant.HOSTING_FULL,
                "order_prefix": slug[:3].upper(),
                # Eigen factuurprefix in plaats van de modelstandaard "MF"; de F onderscheidt
                # factuurnummers van bestelnummers (BAK-2026-0001 tegenover BAKF-2026-0001).
                "invoice_prefix": _factuurprefix(slug),
                "company_name": name,
                "onboarding_completed": False,
                "onboarding_step": 0,
            },
        )
        if created:
            self.stdout.write(f"  Aangemaakt: Tenant '{name}' (pk={tenant.pk})")
        else:
            self.stdout.write(self.style.WARNING(f"  Bestaat al: Tenant '{name}' (pk={tenant.pk})"))

        if domain:
            self.stdout.write(
                self.style.WARNING(
                    f"  LET OP: domain '{domain}' ingesteld. "
                    f"Zorg dat DNS naar de VPS wijst voordat je de webshop gebruikt. "
                    f"Zonder DNS werken email-afbeeldingen niet."
                )
            )

        # ── 2. Mollie key ──────────────────────────────────────
        if mollie_key:
            tenant.mollie_api_key = mollie_key
            tenant.save(update_fields=["mollie_api_key"])
            self.stdout.write(f"  Mollie key opgeslagen ({mollie_key[:8]}...)")

        # ── 3. Admin user ──────────────────────────────────────
        user, user_created = User.objects.get_or_create(
            username=admin_email,
            defaults={
                "email": admin_email,
                "is_staff": True,
                "is_superuser": False,
            },
        )
        if user_created:
            user.set_password(admin_password)
            user.save()
            self.stdout.write(f"  Aangemaakt: Admin user '{admin_email}'")
        else:
            self.stdout.write(self.style.WARNING(f"  Bestaat al: Admin user '{admin_email}'"))

        # ── 3b. TenantStaff (owner role) ─────────────────────
        from core.models import TenantStaff

        _, staff_created = TenantStaff.objects.get_or_create(
            user=user,
            tenant=tenant,
            defaults={"role": TenantStaff.ROLE_OWNER},
        )
        self._report("TenantStaff (owner)", staff_created)

        # ── 4. VatCategory (per tenant) ─────────────────────
        vat_laag, created = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug="laag",
            defaults={"name": "Laag", "rate": Decimal("0.0900")},
        )
        self._report("VatCategory 'Laag 9%'", created)

        vat_hoog, created = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug="hoog",
            defaults={"name": "Hoog", "rate": Decimal("0.2100")},
        )
        self._report("VatCategory 'Hoog 21%'", created)

        _, created = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug="vrijgesteld",
            defaults={"name": "Vrijgesteld", "rate": Decimal("0.0000")},
        )
        self._report("VatCategory 'Vrijgesteld 0%'", created)

        # ── 5. BrandKit (K5 defaults) ─────────────────────────
        _, created = BrandKit.objects.get_or_create(
            tenant=tenant,
            defaults={
                "tagline": f"Welkom bij {name}",
                # K5 defaults: color_accent="#c9a961" is model default
                # color_success="#6b8e5a", color_warning="#d4a574", color_danger="#c17a6b"
                # are model defaults. Pakbon defaults (A5, margins) are also model defaults.
            },
        )
        self._report("BrandKit", created)

        # ── 6. BakerySettings ─────────────────────────────────
        _, created = BakerySettings.objects.get_or_create(
            tenant=tenant,
            defaults={
                "bakery_name": name,
                "country": "NL",
            },
        )
        self._report("BakerySettings", created)

        # ── 7. PriceCategory ─────────────────────────────────
        _, created = PriceCategory.objects.get_or_create(
            tenant=tenant,
            slug="retail",
            defaults={
                "name": "Particulier",
                "display_incl_vat": True,
                # De webshop rekent een gast af in de standaard-klantgroep.
                "is_default": True,
            },
        )
        self._report("PriceCategory 'Particulier'", created)

        # ── 8. System customer (toonbankverkoop) ──────────────
        from customers.models import Customer

        _, created = Customer.objects.get_or_create(
            tenant=tenant,
            is_system=True,
            system_kind="counter",
            defaults={"name": "Toonbankverkoop"},
        )
        self._report("Systeemklant 'Toonbankverkoop'", created)

        # ── 9. PickupLocation ──────────────────────────────────
        _, created = PickupLocation.objects.get_or_create(
            tenant=tenant,
            name=f"{name} Winkel",
            defaults={
                "type": "shop",
                "is_active": True,
            },
        )
        self._report("PickupLocation", created)

        # ── 10. MaintenanceState ──────────────────────────────
        _, created = MaintenanceState.objects.get_or_create(
            tenant=tenant,
            defaults={"write_locked": False},
        )
        self._report("MaintenanceState", created)

        # ── Summary ───────────────────────────────────────────
        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"Tenant '{name}' klaar!\n"
                f"  Webshop:    {tenant.get_shop_url()}\n"
                f"  Backoffice: {tenant.get_backoffice_url()}\n"
                f"  Admin:      {admin_email}"
            )
        )

    def _report(self, label: str, created: bool) -> None:
        """Print status line for a get_or_create result."""
        if created:
            self.stdout.write(f"  Aangemaakt: {label}")
        else:
            self.stdout.write(self.style.WARNING(f"  Bestaat al: {label}"))
