"""Kale demo-tenant met eigenaar voor de fictieve demo (`make demo`, docs/features/zelf-installeren.md).

Maakt alleen wat `seed_fictieve_demo` als vers accepteert: een tenant met `is_demo=True` en
een eigenaarsaccount (staff en 2FA-relaties zijn toegestaan). Geen btw-, prijs- of
locatiedefaults zoals `create_tenant`; die vult de demo zelf. Idempotent: een bestaande
demo-tenant en gebruiker blijven zoals ze zijn. Een bestaande niet-demo-tenant met dezelfde
slug wordt geweigerd, zodat echte gegevens nooit demo worden.

De laatste regel van de uitvoer is het tenant-id, voor `seed_fictieve_demo --tenant-id`.
"""

from __future__ import annotations

import secrets
from typing import Any

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils.text import slugify

from core.models import Tenant, TenantStaff


class Command(BaseCommand):
    help = "Maak (of vind) een kale demo-tenant met eigenaar voor seed_fictieve_demo."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--naam", default="Voorbeeldbakkerij")
        parser.add_argument("--email", default="demo@example.com")

    def handle(self, *args: Any, **options: Any) -> None:
        naam: str = options["naam"]
        email: str = options["email"]
        slug = slugify(naam)
        # audit: geen gebruikersactie - beheercommando voor een lokale wegwerp-demo
        with transaction.atomic():
            tenant, _ = Tenant.objects.get_or_create(
                slug=slug, defaults={"name": naam, "is_demo": True}
            )
            if not tenant.is_demo:
                raise CommandError(f"Tenant '{slug}' bestaat al en is geen demo; niets gewijzigd.")
            user, user_nieuw = User.objects.get_or_create(
                username=email, defaults={"email": email, "is_staff": True}
            )
            wachtwoord = ""
            if user_nieuw:
                wachtwoord = secrets.token_urlsafe(12)
                validate_password(wachtwoord, user)
                user.set_password(wachtwoord)
                user.save(update_fields=["password"])
            TenantStaff.objects.get_or_create(
                user=user, tenant=tenant, defaults={"role": TenantStaff.ROLE_OWNER}
            )
        self.stdout.write(f"Inloggen: {email}")
        self.stdout.write(f"Wachtwoord: {wachtwoord}" if wachtwoord else "Wachtwoord: ongewijzigd")
        self.stdout.write(str(tenant.pk))
