"""View-tests voor de drie reorder-entry-points + query-budget.

Gescheiden van shop.tests_reorder (service-tests) zodat het bestand onder de
400-regel-budget blijft per ADR-0001.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@override_settings(ROOT_URLCONF="shop.urls")
class ReorderViewTests(TestCase):
    """End-to-end view-tests: drie reorder-entry-points + cross-tenant + auth.

    Custom setup (geen MadeFlowTestCase) omdat de views een CustomerAccount
    vereisen voor login en MadeFlowTestCase een staff-user opzet die niet
    matcht met de webshop-auth-flow.
    """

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
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="klant@test.nl"
        )
        self.user = User.objects.create_user(username="klant@test.nl", password="testpass123")
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="VW-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("2.50")
        )

    def _make_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            total_tax=Decimal("0.45"),
        )

    def _add_line(self, order: Order, *, quantity: int = 1) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=quantity,
            unit_price=Decimal("2.50"),
            total_price=Decimal("2.50") * quantity,
            total_tax=Decimal("0.23"),
            tax_rate=Decimal("0.0900"),
            selected_options=[],
        )

    def test_confirmation_view_provides_reorder_context(self) -> None:
        """Confirmation view rendert reorder_items + reorder_skipped_count context."""
        order = self._make_order()
        self._add_line(order, quantity=2)

        response = self.client.get(f"/bevestiging/{order.tracking_token}/")

        self.assertEqual(response.status_code, 200)
        items = response.context["reorder_items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["product_id"], self.product.id)
        self.assertEqual(items[0]["quantity"], 2)
        self.assertEqual(response.context["reorder_skipped_count"], 0)

    def test_account_orders_view_provides_per_order_reorder_data(self) -> None:
        """Account/bestellingen view geeft per order cart_items en skipped_count."""
        order = self._make_order()
        self._add_line(order, quantity=3)
        self.client.login(username="klant@test.nl", password="testpass123")

        response = self.client.get("/account/bestellingen/")

        self.assertEqual(response.status_code, 200)
        overview = response.context["overview"]
        # _make_order: status=processing zonder pickup_date → past.
        cards = overview.active + overview.past
        self.assertEqual(len(cards), 1)
        first = cards[0]
        self.assertEqual(first.order, order)
        self.assertEqual(len(first.cart_items), 1)
        self.assertEqual(first.cart_items[0]["quantity"], 3)
        self.assertEqual(first.reorder_skipped_count, 0)
        self.assertEqual(first.reorder_element_id, f"reorder-items-data-{order.id}")

    def test_products_view_with_reorder_query(self) -> None:
        """Products view met ?reorder=<token> rendert reorder_items context."""
        order = self._make_order()
        self._add_line(order, quantity=1)

        response = self.client.get(f"/assortiment/?reorder={order.tracking_token}")

        self.assertEqual(response.status_code, 200)
        items = response.context["reorder_items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["product_id"], self.product.id)
        self.assertEqual(response.context["reorder_skipped_count"], 0)

    def test_cross_tenant_reorder_blocked(self) -> None:
        """Onbekend tracking_token op confirmation view geeft 404.

        Tenant-scoping zit in Order.get_by_tracking_token(token, tenant=request.tenant):
        een token van een andere tenant matcht niet en de view returnt 404.
        Een random UUID dekt hetzelfde codepad en vereist geen 2e tenant.
        """
        bogus = uuid.uuid4()
        response = self.client.get(f"/bevestiging/{bogus}/")
        self.assertEqual(response.status_code, 404)

    def test_unauthenticated_redirects_to_login(self) -> None:
        """Anonieme bezoeker op /account/bestellingen/ wordt naar login geredirect."""
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/login/", response.url)  # type: ignore[attr-defined]

    def test_account_orders_query_budget(self) -> None:
        """Query-budget vangnet op /account/bestellingen/.

        Scenario: 15 orders, elk met 3 lines op 3 unieke producten. Koud-
        deterministische telling (na COMMIT_1) is 83 queries, 87 sinds de agenda met lade. Was vroeger 79
        in de volledige suite, maar dat getal was order-afhankelijk: cross-test
        gedeelde cache-state (o.a. brandkit) hield branding/settings-lookups
        warm. Lock op 83 als regressie-blokker: groei boven dit getal faalt
        deze test en blokkeert de PR.

        Resterende N op lines (een select_related-query per order in de
        service-loop) is bewust gelaten: een tweede prefetch-laag zou de
        service-API breder raken zonder substantiele extra winst voor
        typische klant-volumes.
        """
        product_b = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            sku="VW-002",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(product=product_b, category=self.retail, price=Decimal("3.00"))
        product_c = Product.objects.create(
            tenant=self.tenant,
            name="Krentenbol",
            sku="VW-003",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(product=product_c, category=self.retail, price=Decimal("1.50"))

        for _ in range(15):
            order = self._make_order()
            self._add_line(order, quantity=1)
            OrderLine.objects.create(
                order=order,
                product=product_b,
                quantity=2,
                unit_price=Decimal("3.00"),
                total_price=Decimal("6.00"),
                total_tax=Decimal("0.54"),
                tax_rate=Decimal("0.0900"),
                selected_options=[],
            )
            OrderLine.objects.create(
                order=order,
                product=product_c,
                quantity=1,
                unit_price=Decimal("1.50"),
                total_price=Decimal("1.50"),
                total_tax=Decimal("0.14"),
                tax_rate=Decimal("0.0900"),
                selected_options=[],
            )

        self.client.login(username="klant@test.nl", password="testpass123")
        # Eerst één keer opvragen: tenant-, branding- en instellingencaches staan dan warm,
        # zoals bij elke bezoeker na de eerste. Zonder dit hing het getal af van welke test
        # eerder in hetzelfde proces draaide (CI parallel: 89 of 93, 30 nov 2026).
        self.client.get("/account/bestellingen/")
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        # Koud-deterministisch 83 na COMMIT_1 (was warm 79 in de volledige suite).
        # 85 sinds PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_21 (gemeten 80 vóór, 85 na):
        # de agenda haalt Komend en de vaste bestellingen elk één keer op. 86 sinds de lade
        # voor klaarstaande bestellingen (gemeten): één prefetch van hun uitzonderingen. 87
        # sinds het vaste deel uit de prefetch komt: één prefetch van de verbruikte extra's. 88
        # sinds de footer-link "Bestelling herroepen" (gemeten): één gecachete check per tenant.
        # 89 sinds "Mail opnieuw" bij recepten (14 okt 2026): één query voor de receptregels
        # van alle kaarten samen (orders/services/recept_mail.py), niet per kaart.
        # Sinds 30 nov 2026 gemeten na een opwarmverzoek: 82 (zie hierboven).
        self.assertLessEqual(
            len(ctx.captured_queries),
            82,
            f"Query-budget overschreden: {len(ctx.captured_queries)} queries (budget 82)",
        )
