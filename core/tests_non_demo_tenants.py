"""get_non_demo_tenants: cronjobs slaan elke demo over, ook zonder demodomein (29 nov 2026)."""

from __future__ import annotations

from django.test import TestCase, override_settings

from core.models import Tenant
from core.utils import get_non_demo_tenants


class NonDemoTenantsTest(TestCase):
    def setUp(self) -> None:
        self.echt = Tenant.objects.create(name="Echt", slug="echt-cron", domain="echt.nl")
        self.demo = Tenant.objects.create(name="Demo", slug="demo-cron", is_demo=True, domain="")
        self.oud = Tenant.objects.create(name="Oud", slug="oud-cron", domain="demo.madeflow.nl")

    @override_settings(DEMO_TENANT_DOMAINS=["demo.madeflow.nl"])
    def test_demo_zonder_demodomein_valt_af(self) -> None:
        slugs = set(get_non_demo_tenants().values_list("slug", flat=True))

        self.assertIn("echt-cron", slugs)
        self.assertNotIn("demo-cron", slugs)
        self.assertNotIn("oud-cron", slugs)

    @override_settings(DEMO_TENANT_DOMAINS=[])
    def test_zonder_domeinlijst_valt_een_demo_ook_af(self) -> None:
        slugs = set(get_non_demo_tenants().values_list("slug", flat=True))

        self.assertIn("echt-cron", slugs)
        self.assertNotIn("demo-cron", slugs)


class HerinneringNietNaarDemoTest(TestCase):
    """De job van de mails van 29 nov stuurt voor een demo niets meer."""

    def test_send_order_reminders_slaat_demo_over(self) -> None:
        from unittest import mock

        from django.core.management import call_command

        Tenant.objects.create(name="Demo", slug="demo-herinnering", is_demo=True, domain="")
        with mock.patch(
            "notifications.management.commands.send_order_reminders.Command._get_checkout_reminder_orders"
        ) as gevraagd:
            gevraagd.return_value = []
            call_command("send_order_reminders")

        bezocht = {c.args[1].slug for c in gevraagd.call_args_list}
        self.assertNotIn("demo-herinnering", bezocht)
