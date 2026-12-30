"""Tests voor de log_activity-audit-trail-dekking in customers (COMMIT_6b).

Borgt dat de 4 betekenisvolle customers-acties een ActivityLog schrijven op het
succespad (voedt build_support_snapshot), zonder de uitkomst van de view te
veranderen. Geen PII in target_label.
"""

from __future__ import annotations

import json

from django.urls import reverse

from accounts.models import CustomerAccount
from core.models.activity import ActivityLog
from core.test_base import MadeFlowTestCase
from customers.models import Customer


class CustomerActivityLogCoverageTests(MadeFlowTestCase):
    def test_account_create_logs(self) -> None:
        url = reverse("customers:customer_account_create", kwargs={"customer_id": self.customer.pk})
        resp = self.client.post(url, {"allows_on_account": "on", "payment_term_days": "30"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="customer_account_created",
                target_id=self.customer.pk,
            ).exists()
        )

    def test_account_toggle_logs_deactivation(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.client.force_login(self.user)
        url = reverse("customers:customer_account_toggle", kwargs={"customer_id": self.customer.pk})
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="customer_account_deactivated"
            ).exists()
        )

    def test_set_category_logs_change(self) -> None:
        url = reverse(
            "customers:customer_set_category_api", kwargs={"customer_id": self.customer.pk}
        )
        resp = self.client.post(
            url,
            data=json.dumps({"price_category_id": self.price_category.pk}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        log = ActivityLog.objects.filter(
            tenant=self.tenant, action="customer_category_changed", target_id=self.customer.pk
        ).first()
        self.assertIsNotNone(log)
        assert log is not None  # mypy
        self.assertIn("price_category", log.changes)

    def test_customer_create_logs(self) -> None:
        resp = self.client.post(reverse("customers:create"), {"name": "Testklant Log"})
        self.assertEqual(resp.status_code, 302)
        customer = Customer.objects.get(tenant=self.tenant, name="Testklant Log")
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="customer_created", target_id=customer.pk
            ).exists()
        )
