"""View+template tests voor de actief/eerdere-groepering op /account/bestellingen/.

Card-inhoud tests (knop-tekst, meer-tonen-knop, HTML-fragments) staan in
``tests_bestellingen_card_inhoud.py`` om beide files onder de size-budget te
houden.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory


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


def _setup_basic_account(tenant: Tenant) -> tuple[Customer, PickupLocation]:
    PriceCategory.objects.get_or_create(tenant=tenant, slug="retail", defaults={"name": "Retail"})
    VatCategory.objects.get_or_create(
        tenant=tenant,
        slug="laag",
        defaults={"name": "Laag", "rate": Decimal("0.0900")},
    )
    customer = Customer.objects.create(
        tenant=tenant, name="Test Klant", email="klant@test.nl", phone="0612345678"
    )
    user = User.objects.create_user(
        username="klant@test.nl", email="klant@test.nl", password="testpass123"
    )
    CustomerAccount.objects.create(user=user, customer=customer, tenant=tenant, is_active=True)
    location = PickupLocation.objects.create(
        tenant=tenant, name="Bakkerij centrum", type="shop", is_active=True
    )
    return customer, location


@override_settings(ROOT_URLCONF="shop.urls")
class GroepenSplitsingTests(TestCase):
    """Verifieer dat de pagina actieve en eerdere bestellingen apart toont."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.customer, self.location = _setup_basic_account(self.tenant)
        self.client.login(username="klant@test.nl", password="testpass123")

    def _tomorrow(self) -> Any:
        return timezone.localdate() + timedelta(days=1)

    def _yesterday(self) -> Any:
        return timezone.localdate() - timedelta(days=1)

    def test_mix_data_shows_both_groups(self) -> None:
        _build_order(
            self.tenant,
            self.customer,
            status="processing",
            pickup_date=self._tomorrow(),
            pickup_location=self.location,
        )
        _build_order(
            self.tenant,
            self.customer,
            status="completed",
            pickup_date=self._yesterday(),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<h2 class="group-title">Komend</h2>')
        self.assertContains(response, '<h2 class="group-title">Eerder</h2>')
        self.assertNotContains(response, "empty-active")

    def test_only_past_shows_empty_active_cta(self) -> None:
        _build_order(
            self.tenant,
            self.customer,
            status="completed",
            pickup_date=self._yesterday(),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, '<h2 class="group-title">Komend</h2>')
        self.assertContains(response, "empty-active")
        self.assertContains(response, "Naar de webshop")
        self.assertContains(response, '<h2 class="group-title">Eerder</h2>')

    def test_only_active_shows_no_eerdere_kop(self) -> None:
        _build_order(
            self.tenant,
            self.customer,
            status="processing",
            pickup_date=self._tomorrow(),
            pickup_location=self.location,
        )
        response = self.client.get("/account/bestellingen/")
        self.assertContains(response, '<h2 class="group-title">Komend</h2>')
        self.assertNotContains(response, '<h2 class="group-title">Eerder</h2>')
        self.assertNotContains(response, "empty-active")

    def test_no_orders_shows_fun_fact_empty_state(self) -> None:
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["has_orders"])
        # Geen groep-koppen bij volledig lege staat
        self.assertNotContains(response, '<h2 class="group-title">Komend</h2>')
        self.assertNotContains(response, '<h2 class="group-title">Eerder</h2>')
        # Wel de bestaande "Nog geen bestellingen" lege-staat
        self.assertContains(response, "Nog geen bestellingen")


@override_settings(ROOT_URLCONF="shop.urls")
class TenantIsolationTests(TestCase):
    """Orders van een andere klant (zelfde tenant) zijn niet zichtbaar.

    De huidige codebase gebruikt het singleton-tenant-model (``Tenant.load()``).
    Cross-tenant-isolation op de shop-pagina wordt afgevangen door de
    customer-filter in ``build_for_customer`` plus de ``account.tenant != tenant``
    redirect in de view. Deze test dekt de customer-filter expliciet.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )

        # Klant A (ingelogd)
        self.customer_a = Customer.objects.create(
            tenant=self.tenant, name="Klant A", email="a@test.nl"
        )
        self.user_a = User.objects.create_user(
            username="a@test.nl", email="a@test.nl", password="passa"
        )
        CustomerAccount.objects.create(
            user=self.user_a, customer=self.customer_a, tenant=self.tenant, is_active=True
        )

        # Klant B (andere klant zelfde tenant)
        self.customer_b = Customer.objects.create(
            tenant=self.tenant, name="Klant B", email="b@test.nl"
        )
        _build_order(
            self.tenant,
            self.customer_b,
            status="completed",
            pickup_date=timezone.localdate() - timedelta(days=1),
        )
        _build_order(
            self.tenant,
            self.customer_b,
            status="processing",
            pickup_date=timezone.localdate() + timedelta(days=2),
        )

    def test_klant_a_does_not_see_klant_b_orders(self) -> None:
        self.client.login(username="a@test.nl", password="passa")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["has_orders"])
        overview = response.context["overview"]
        self.assertEqual(overview.active, [])
        self.assertEqual(overview.past, [])


@override_settings(ROOT_URLCONF="shop.urls")
class QueryBudgetTests(TestCase):
    """N+1-vangnet: pagina-load met meerdere orders blijft binnen budget."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="laag",
            defaults={"name": "Laag", "rate": Decimal("0.0900")},
        )
        self.customer = Customer.objects.create(tenant=self.tenant, name="Klant", email="k@test.nl")
        self.user = User.objects.create_user(
            username="k@test.nl", email="k@test.nl", password="pass"
        )
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CR-1",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("2.50")
        )
        # 10 past + 2 active = 12 orders met elk een line
        for i in range(10):
            order = _build_order(
                self.tenant,
                self.customer,
                status="completed",
                pickup_date=timezone.localdate() - timedelta(days=i + 1),
                pickup_location=self.location,
            )
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("2.50"),
                total_price=Decimal("2.50"),
            )
        for i in range(2):
            order = _build_order(
                self.tenant,
                self.customer,
                status="processing",
                pickup_date=timezone.localdate() + timedelta(days=i + 1),
                pickup_location=self.location,
            )
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("2.50"),
                total_price=Decimal("2.50"),
            )
        self.client.login(username="k@test.nl", password="pass")

    def test_query_count_under_budget(self) -> None:
        # Budget vastgelegd 2026-05-19 bij COMMIT_3 (baseline isolated: 71).
        # 4 okt 2026, PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_21: de pagina is de
        # agenda, gemeten 72 vóór en 77 na (koud, deze test los): bestellingen met
        # regels en producten voor Komend, de vaste bestellingen (agenda en blok) en
        # de besteltijd van de klant, elk één keer. Grens = gemeten + 4 marge voor
        # caching-verschillen tussen bulk- en isolated-run. Verhoog alleen als de
        # verklaring duidelijk is (extra select_related is OK, nieuwe N+1 niet).
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(
            len(ctx.captured_queries),
            81,
            f"Query budget overschreden: {len(ctx.captured_queries)} queries (max 81)",
        )

    def test_meer_bestellingen_geeft_niet_meer_klant_prijs_of_regelqueries(self) -> None:
        """Klant, prijscategorie en regels één keer per pagina, niet per bestelling (3 dec 2026)."""

        def tel() -> int:
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.client.get("/account/bestellingen/").status_code, 200)
            return len(ctx.captured_queries)

        tel()  # caches vullen, zodat alleen het aantal bestellingen verschilt
        veel = tel()
        # tenant-unscoped: testdata van één bakkerij
        oud = Order.objects.filter(customer=self.customer, status="completed")
        Order.objects.filter(pk__in=list(oud.values_list("pk", flat=True)[:8])).delete()
        self.assertEqual(tel(), veel)
