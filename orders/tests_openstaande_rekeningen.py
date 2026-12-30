"""Tests for openstaande rekeningen overzicht en markeer-betaald (G9)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order
from orders.views.inbox import get_inbox_count
from products.models import PriceCategory


def _create_order(customer: Customer, **kwargs: Any) -> Order:
    """Helper om snel een on_account order aan te maken."""
    defaults: dict[str, Any] = {
        "tenant": customer.tenant,
        "customer": customer,
        "status": "processing",
        "payment_method": "on_account",
        "total": Decimal("50.00"),
        "total_tax": Decimal("4.13"),
        "fulfilment_type": "pickup",
        "order_date": timezone.now(),
        "is_seen": True,
        "payment_term_days": 14,
    }
    defaults.update(kwargs)
    return Order.objects.create(**defaults)


class OpenstaandeRekeningenRedirectTest(TestCase):
    """Tests voor de 301 redirect van /orders/openstaand/ naar /orders/facturen/."""

    def test_redirects_to_facturen(self) -> None:
        """Openstaand redirect naar factuurlijst met tab=open."""
        response = self.client.get(reverse("orders:openstaande_rekeningen"))
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/orders/facturen/?tab=open")


class MarkeerBetaaldTest(TestCase):
    """Tests voor markeer-betaald actie."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="B2B Klant", email="b2b@test.nl", phone="0612345678"
        )

    @patch("accounts.services.send_payment_received_on_account")
    def test_markeer_betaald_updates_status(self, mock_send: Any) -> None:
        """Markeer betaald zet invoice_status op paid."""
        order = _create_order(self.customer)
        response = self.client.post(reverse("orders:markeer_betaald", args=[order.pk]))
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.invoice_status, "paid")

    @patch("accounts.services.send_payment_received_on_account")
    def test_markeer_betaald_sends_email(self, mock_send: Any) -> None:
        """Markeer betaald stuurt betaalbevestiging."""
        order = _create_order(self.customer)
        self.client.post(reverse("orders:markeer_betaald", args=[order.pk]))
        mock_send.assert_called_once()
        call_order = mock_send.call_args[0][0]
        self.assertEqual(call_order.pk, order.pk)

    @patch("accounts.services.send_payment_received_on_account")
    def test_markeer_betaald_disappears_from_overview(self, mock_send: Any) -> None:
        """Na markeren als betaald is invoice_status paid."""
        order = _create_order(self.customer)
        self.client.post(reverse("orders:markeer_betaald", args=[order.pk]))
        order.refresh_from_db()
        self.assertEqual(order.invoice_status, "paid")

    def test_markeer_betaald_rejects_non_on_account(self) -> None:
        """Markeer betaald werkt niet voor mollie orders."""
        order = _create_order(self.customer, payment_method="mollie")
        response = self.client.post(reverse("orders:markeer_betaald", args=[order.pk]))
        self.assertEqual(response.status_code, 404)

    def test_markeer_betaald_rejects_get(self) -> None:
        """GET request wordt afgewezen."""
        order = _create_order(self.customer)
        response = self.client.get(reverse("orders:markeer_betaald", args=[order.pk]))
        self.assertEqual(response.status_code, 405)


class SnapshotIsolationTest(TestCase):
    """Wijziging account raakt bestaande orders niet."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail = PriceCategory.objects.get(slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="B2B Klant", email="b2b@test.nl", phone="0612345678"
        )
        self.b2b_user = User.objects.create_user(
            username="b2b@test.nl", email="b2b@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.b2b_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            payment_term_days=14,
        )

    def test_payment_term_days_snapshot(self) -> None:
        """Order bewaart payment_term_days op moment van aanmaken."""
        order = _create_order(self.customer, payment_term_days=14)

        # Account wijzigen
        self.account.payment_term_days = 30
        self.account.save(update_fields=["payment_term_days"])

        # Order snapshot ongewijzigd
        order.refresh_from_db()
        self.assertEqual(order.payment_term_days, 14)


class InboxCountOnAccountTest(TestCase):
    """Tests voor inbox count met on_account orders."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="B2B Klant", email="b2b@test.nl", phone="0612345678"
        )

    def test_unpaid_on_account_counted(self) -> None:
        """Onbetaalde on_account orders tellen mee in inbox."""
        _create_order(self.customer)
        self.assertGreaterEqual(get_inbox_count(self.tenant), 1)

    def test_paid_on_account_not_counted(self) -> None:
        """Betaalde on_account orders tellen niet mee."""
        _create_order(self.customer, invoice_status="paid")
        # Enige order is betaald, dus niet in inbox (tenzij andere condities)
        self.assertEqual(get_inbox_count(self.tenant), 0)
