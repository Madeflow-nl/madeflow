"""Management command to create TenantStaff records."""

from __future__ import annotations

from argparse import ArgumentParser
from typing import Any

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from core.models import Tenant, TenantStaff


class Command(BaseCommand):
    help = "Create a TenantStaff record to grant a user access to a tenant."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--user", help="Username")
        parser.add_argument("--tenant-id", type=int, help="Tenant PK")
        parser.add_argument(
            "--role",
            choices=["owner", "baker", "employee", "cashier"],
            help="Role to assign",
        )
        parser.add_argument(
            "--bootstrap",
            action="store_true",
            help="Bootstrap: maak owner records voor alle tenants die nog geen owner hebben.",
        )
        parser.add_argument(
            "--default-owner",
            type=str,
            help="Username van de default owner (voor --bootstrap).",
        )

    def handle(self, *args: object, **options: Any) -> None:
        if options["bootstrap"]:
            return self._handle_bootstrap(options)

        # Original single-tenant mode: require all arguments
        if not options["user"]:
            raise CommandError("--user is required (unless using --bootstrap).")
        if not options["tenant_id"]:
            raise CommandError("--tenant-id is required (unless using --bootstrap).")
        if not options["role"]:
            raise CommandError("--role is required (unless using --bootstrap).")

        try:
            user = User.objects.get(username=options["user"])
        except User.DoesNotExist:
            raise CommandError(f"User '{options['user']}' not found.") from None

        try:
            tenant = Tenant.objects.get(pk=options["tenant_id"])
        except Tenant.DoesNotExist:
            raise CommandError(f"Tenant pk={options['tenant_id']} not found.") from None

        staff, created = TenantStaff.objects.get_or_create(
            user=user,
            tenant=tenant,
            defaults={"role": options["role"]},
        )

        if created:
            self.stdout.write(
                self.style.SUCCESS(f"Created: {user.username} @ {tenant.name} as {options['role']}")
            )
        else:
            self.stdout.write(f"Already exists: {user.username} @ {tenant.name} as {staff.role}")

    def _handle_bootstrap(self, options: dict[str, Any]) -> None:
        """Maak owner records voor alle tenants zonder owner."""
        default_owner_username = options.get("default_owner")
        if not default_owner_username:
            raise CommandError("--bootstrap vereist --default-owner.")

        try:
            default_owner = User.objects.get(username=default_owner_username)
        except User.DoesNotExist:
            raise CommandError(f"User '{default_owner_username}' not found.") from None

        tenants_without_owner = Tenant.objects.exclude(
            staff__role=TenantStaff.ROLE_OWNER,
            staff__is_active=True,
        )

        created = 0
        for tenant in tenants_without_owner:
            _, was_created = TenantStaff.objects.get_or_create(
                user=default_owner,
                tenant=tenant,
                defaults={"role": TenantStaff.ROLE_OWNER},
            )
            if was_created:
                created += 1
                self.stdout.write(f"  Created owner: {default_owner.username} @ {tenant.name}")

        self.stdout.write(
            self.style.SUCCESS(f"Bootstrap complete: {created} owner records created.")
        )
