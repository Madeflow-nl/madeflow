"""Management command: stuurt bestelherinneringen aan klanten op basis van reminder_days."""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand

from accounts.models import CustomerAccount
from accounts.services import send_order_reminder


class Command(BaseCommand):
    help = "Stuurt bestelherinneringen aan klanten op basis van reminder_days."

    def add_arguments(self, parser: object) -> None:
        pass

    def handle(self, *args: object, **options: object) -> None:
        today_weekday = date.today().weekday()  # 0=ma, 6=zo
        from core.utils import get_non_demo_tenants

        non_demo_tenant_ids = list(get_non_demo_tenants().values_list("pk", flat=True))
        accounts = (
            CustomerAccount.objects.filter(
                is_active=True,
                tenant_id__in=non_demo_tenant_ids,
            )
            .exclude(reminder_days=[])
            .select_related("customer", "tenant", "user")
        )

        sent = 0
        for account in accounts:
            if today_weekday not in account.reminder_days:
                continue
            success = send_order_reminder(account)
            if success:
                sent += 1
                self.stdout.write(f"Reminder verstuurd: {account.customer}")
            else:
                self.stdout.write(
                    self.style.WARNING(f"Reminder NIET verstuurd: {account.customer}")
                )

        self.stdout.write(self.style.SUCCESS(f"{sent} herinneringen verstuurd."))
