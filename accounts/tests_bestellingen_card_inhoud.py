"""View+template tests voor card-inhoud op /account/bestellingen/.

Gesplitst uit ``tests_bestellingen_groepen.py`` om onder de file-size-limit te
blijven. Dekt: knop-tekst dynamisch op can_edit, 'Meer tonen'-knop, en de
HTML-fragments van variant-B card-header (oc-date-strong, oc-relative, etc.).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory, VatCategory


def _build_order(tenant: Tenant, customer: Customer, **overrides: Any) -> Order:
    defaults: dict[str, Any] = {
        "tenant": tenant,
        "customer": customer,
        "status": "processing",
        "payment_method": "mollie",
        "total": Decimal("10.00"),
        "total_tax": Decimal("0.83"),
        "fulfilment_type": "pickup",
        "order_date": timezone.now(),
    }
    defaults.update(overrides)
    return Order.objects.create(**defaults)


def _setup_account(tenant: Tenant) -> tuple[Customer, PickupLocation]:
    PriceCategory.objects.get_or_create(tenant=tenant, slug="retail", defaults={"name": "Retail"})
    VatCategory.objects.get_or_create(
        tenant=tenant,
        slug="laag",
        defaults={"name": "Laag", "rate": Decimal("0.0900")},
    )
    customer = Customer.objects.create(tenant=tenant, name="Test Klant", email="klant@test.nl")
    user = User.objects.create_user(
        username="klant@test.nl", email="klant@test.nl", password="testpass123"
    )
    CustomerAccount.objects.create(user=user, customer=customer, tenant=tenant, is_active=True)
    location = PickupLocation.objects.create(
        tenant=tenant, name="Bakkerij centrum", type="shop", is_active=True
    )
    return customer, location


@override_settings(ROOT_URLCONF="shop.urls")
class KnopTekstTests(TestCase):
    """Primaire knop in actieve-card reageert op levering_te_wijzigen."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.customer, self.location = _setup_account(self.tenant)
        self.client.login(username="klant@test.nl", password="testpass123")

    @patch("orders.services.account_orders_overview.levering_te_wijzigen")
    def test_active_editable_shows_bekijken_wijzigen(self, mock_can_edit: Any) -> None:
        mock_can_edit.return_value = True
        _build_order(
            self.tenant,
            self.customer,
            status="processing",
            pickup_date=timezone.localdate() + timedelta(days=2),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, "Bekijken / wijzigen")

    @patch("orders.services.account_orders_overview.levering_te_wijzigen")
    def test_active_non_editable_shows_bekijken_only(self, mock_can_edit: Any) -> None:
        mock_can_edit.return_value = False
        _build_order(
            self.tenant,
            self.customer,
            status="processing",
            pickup_date=timezone.localdate() + timedelta(days=2),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertNotContains(response, "Bekijken / wijzigen")
        self.assertContains(response, "Bekijken")

    def test_past_card_has_bekijken_without_wijzigen(self) -> None:
        _build_order(
            self.tenant,
            self.customer,
            status="completed",
            pickup_date=timezone.localdate() - timedelta(days=3),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, "Bekijken")
        self.assertNotContains(response, "Bekijken / wijzigen")


@override_settings(ROOT_URLCONF="shop.urls")
class MeerTonenTests(TestCase):
    """Bij meer dan 5 eerdere orders verschijnt de 'Meer tonen'-knop."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.customer, self.location = _setup_account(self.tenant)
        self.client.login(username="klant@test.nl", password="testpass123")

    def _make_past_orders(self, n: int) -> None:
        for i in range(n):
            _build_order(
                self.tenant,
                self.customer,
                status="completed",
                pickup_date=timezone.localdate() - timedelta(days=i + 1),
            )

    def test_five_past_orders_no_meer_tonen(self) -> None:
        self._make_past_orders(5)
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, '<h2 class="group-title">Eerder</h2>')
        self.assertNotContains(response, "Meer tonen")

    def test_six_past_orders_shows_meer_tonen_with_count(self) -> None:
        self._make_past_orders(6)
        response = self.client.get("/account/bestellingen/")
        # 51T002: meervoud via blocktranslate, enkelvoud bij 1.
        self.assertContains(response, "Meer tonen (1 oudere bestelling)")

    def test_ten_past_orders_shows_meer_tonen_with_correct_count(self) -> None:
        self._make_past_orders(10)
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, "Meer tonen (5 oudere bestellingen)")


@override_settings(ROOT_URLCONF="shop.urls")
class HTMLFragmentTests(TestCase):
    """Verifieer dat variant-B card-header CSS-classes in de HTML staan."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.customer, self.location = _setup_account(self.tenant)
        self.client.login(username="klant@test.nl", password="testpass123")

    def test_active_card_has_relative_pill(self) -> None:
        _build_order(
            self.tenant,
            self.customer,
            status="processing",
            pickup_date=timezone.localdate() + timedelta(days=2),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, 'class="oc-date-strong"')
        self.assertContains(response, 'class="oc-relative"')
        self.assertContains(response, "over 2 dagen")
        self.assertContains(response, "Afhaalpunt:")
        self.assertContains(response, "Bakkerij centrum")

    def test_past_card_has_no_relative_pill_but_has_verb(self) -> None:
        _build_order(
            self.tenant,
            self.customer,
            status="completed",
            pickup_date=timezone.localdate() - timedelta(days=3),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, "Afgehaald op")
        self.assertContains(response, "is-past")
        # Past krijgt geen relatief-pill
        self.assertNotContains(response, "over -")

    def test_cancelled_past_uses_geannuleerd_verb(self) -> None:
        _build_order(
            self.tenant,
            self.customer,
            status="cancelled",
            pickup_date=timezone.localdate() - timedelta(days=5),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, "Geannuleerd op")
