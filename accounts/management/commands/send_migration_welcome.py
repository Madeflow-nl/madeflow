"""Management command to send migration welcome emails to existing customer accounts."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.tokens import default_token_generator
from django.core.management.base import BaseCommand, CommandParser
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.models import CustomerAccount
from core.logging import get_logger
from core.models import Tenant
from notifications.context import build_account_welcome_context
from notifications.services import send_email

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Send migration welcome emails with password-set link to existing customer accounts."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant-slug",
            type=str,
            required=True,
            help="Slug of the tenant to send emails for.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show which emails would be sent without actually sending.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        tenant_slug: str = options["tenant_slug"]

        try:
            tenant = Tenant.objects.get(slug=tenant_slug)
        except Tenant.DoesNotExist:
            self.stderr.write(self.style.ERROR(f"Tenant '{tenant_slug}' not found."))
            return

        accounts = CustomerAccount.objects.filter(
            tenant=tenant,
            is_active=True,
        ).select_related("user", "customer", "tenant")

        total = accounts.count()
        sent = 0
        skipped = 0
        failed = 0

        self.stdout.write(f"Found {total} active accounts for {tenant.name}")

        for account in accounts:
            email = account.user.email or account.customer.email

            if not email:
                self.stdout.write(
                    self.style.WARNING(f"  SKIP {account.customer.name}: no email address")
                )
                skipped += 1
                continue

            if account.customer.email_invalid:
                self.stdout.write(
                    self.style.WARNING(
                        f"  SKIP {account.customer.name} <{email}>: email marked invalid"
                    )
                )
                skipped += 1
                continue

            if dry_run:
                self.stdout.write(f"  [DRY RUN] Would send to {account.customer.name} <{email}>")
                sent += 1
                continue

            result = self._send_migration_email(account, email)
            if result:
                sent += 1
                self.stdout.write(
                    self.style.SUCCESS(f"  Sent to {account.customer.name} <{email}>")
                )
            else:
                failed += 1
                self.stdout.write(self.style.ERROR(f"  FAILED {account.customer.name} <{email}>"))

        prefix = "[DRY RUN] " if dry_run else ""
        self.stdout.write(
            f"\n{prefix}Done: {sent} sent, {skipped} skipped, {failed} failed (of {total})"
        )

    def _send_migration_email(self, account: CustomerAccount, email: str) -> bool:
        """Send migration welcome email with password-set link."""
        user = account.user
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        password_set_url = (
            f"{account.tenant.get_shop_url()}/account/wachtwoord-instellen/{uid}/{token}/"
        )

        context = build_account_welcome_context(account, password_set_url, is_migration=True)
        context["subject"] = f"Nieuw bestelsysteem {account.tenant.name} - stel je wachtwoord in"

        return send_email(
            template_name="notifications/account_welcome.html",
            context=context,
            recipient_email=email,
            tenant=account.tenant,
            email_type="account_welcome",
        )
