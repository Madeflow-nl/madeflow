"""Query-budget baseline tests voor de top-6 hot paths.

Regressie-vangnet: elke test pint de huidige query-count voor een hot
path met ``assertNumQueries``. Wijzigt iemand een view of querysets zonder
select_related/prefetch_related en de count stijgt, dan breekt de test
direct. Zie docs/reference/query-baselines.md voor de achtergrond en
hoe de baseline bewust aan te passen.

Meetregels:
- Realistische fixture: 20 producten, 10 orders met 2-3 lines, 5 customers.
  Lege state geeft nietszeggende counts en verbergt N+1 patronen.
- Happy path only: HTTP 200, ingelogde user voor backoffice én webshop.
  Geen error paths, geen filter-combinaties.
- Eén baseline per hot path, niet meerdere scenario's per view.

Bij wijziging van een baseline: doe dat in een gerichte commit, niet als
bijvangst. De diff in de test is de audit trail van de wijziging.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from pricing.services import resolve_price
from pricing.utils import quantize_for_display
from products.models import (
    PeriodCapacityLimit,
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)

TENANT_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class QueryBaselineTests(MadeFlowTestCase):
    """Pin current query counts voor de 6 hot paths.

    Zie docs/reference/query-baselines.md voor per-path uitleg en rationale.
    """

    def setUp(self) -> None:
        super().setUp()

        # Domain instellen zodat de webshop-views via HTTP_HOST bereikbaar zijn.
        # TenantRoutingMiddleware cached de domain map tot de eerste request,
        # die cache wordt rebuild bij een eerste request na domain-wijziging.
        self.tenant.domain = TENANT_DOMAIN
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain", "domain_verified"])
        from core.middleware import TenantRoutingMiddleware

        TenantRoutingMiddleware.invalidate_cache()

        # Pre-warm BrandKit zodat de get_or_create-INSERT tijdens de eerste
        # request niet meetelt. Op productie bestaat de BrandKit altijd, dus
        # de gemeten request doet daar alleen een SELECT. Zonder deze warm-up
        # injecteert elke eerste hot-path request een write + FK/unique-checks
        # die op prod niet gebeuren.
        from branding.models import BrandKit

        BrandKit.load(self.tenant)

        # Extra VAT categorie (21%) en product category
        self.vat_hoog = VatCategory.objects.get(tenant=self.tenant, slug="hoog")
        self.product_category = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            is_active=True,
            show_in_webshop=True,
        )

        # 20 producten: mixed BTW, allen in dezelfde category
        self.products: list[Product] = []
        for i in range(20):
            vat = self.vat_laag if i % 2 == 0 else self.vat_hoog
            product = Product.objects.create(
                tenant=self.tenant,
                name=f"Product {i:02d}",
                sku=f"SKU-{i:03d}",
                vat_category=vat,
                is_active=True,
            )
            product.categories.add(self.product_category)
            ProductPrice.objects.create(
                product=product,
                category=self.price_category,
                price=Decimal("2.50") + Decimal(i) * Decimal("0.10"),
                is_available=True,
            )
            self.products.append(product)

        # Shipping fee product (nodig voor checkout en delivery)
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIPPING",
            vat_category=self.vat_hoog,
            is_shipping_fee=True,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.price_category,
            price=Decimal("5.00"),
            is_available=True,
        )

        # Pickup location (nodig voor order_list shell filter dropdown)
        self.pickup_location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Hoofdvestiging",
            is_active=True,
        )

        # 5 customers
        self.customers: list[Customer] = [self.customer]  # hergebruik base
        for i in range(4):
            self.customers.append(
                Customer.objects.create(
                    tenant=self.tenant,
                    name=f"Klant {i:02d}",
                    email=f"klant{i}@example.com",
                )
            )

        # 10 orders met 2-3 lines elk, verdeeld over klanten en producten
        self.orders: list[Order] = []
        today = date.today()
        for i in range(10):
            customer = self.customers[i % len(self.customers)]
            order = Order.objects.create(
                tenant=self.tenant,
                customer=customer,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=today + timedelta(days=1 + i),
                pickup_location=self.pickup_location,
                status="processing",
                order_date=timezone.now(),
                is_seen=False,
                total=Decimal("0.00"),
                total_tax=Decimal("0.00"),
                billing_name=customer.name,
                billing_email=customer.email,
            )
            num_lines = 2 + (i % 2)  # 2 of 3 lines
            for line_idx in range(num_lines):
                product = self.products[(i * 3 + line_idx) % len(self.products)]
                unit_price = Decimal("2.50") + Decimal(line_idx) * Decimal("0.10")
                qty = 1 + line_idx
                total_price = unit_price * qty
                tax_rate = product.vat_category.rate if product.vat_category else Decimal("0.00")
                total_tax = (total_price * tax_rate).quantize(Decimal("0.01"))
                OrderLine.objects.create(
                    order=order,
                    product=product,
                    quantity=qty,
                    unit_price=unit_price,
                    total_price=total_price,
                    total_tax=total_tax,
                    tax_rate=tax_rate,
                )
            order.recalculate_totals()
            self.orders.append(order)

    # ------------------------------------------------------------------
    # 1. Product-list backoffice shell
    # ------------------------------------------------------------------

    def test_product_list_backoffice(self) -> None:
        """GET /products/ - ProductListView shell page.

        Count omvat: session auth, TenantStaff role check, 1 aggregate met
        3 gefilterde Counts (active/inactive/archived in één query), categories
        query, tenant + bakery settings + maintenance state + pages nav lookup.
        Baseline 22 (was 21): accounts_customeraccount lookup toegevoegd voor
        user-pickup-location via accounts-feature.
        """
        # 22 -> 23: voltooi-herinnering-sidebar-teller (count_for_tenant via
        # get_sidebar_counts) op elke backoffice-pagina, +1 bounded count.
        # 23 -> 21: COMMIT_2 vervangt de 3 losse tab-counts door 1 aggregate
        # met gefilterde Counts (zelfde getallen, -2 queries).
        # 21 -> 18: COMMIT_3 brengt de zijbalk-tellers van 5 queries naar 2
        # (1 distinct-aggregate + cod-query, daarna 60s-cache); deze koude
        # request daalt -3.
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        # +1 (15 dec 2026): facturenteller telt nu Invoice-rijen (aparte query, 60s gecachet).
        with self.assertNumQueries(22):
            resp = self.client.get("/products/")
            self.assertEqual(resp.status_code, 200)

    # ------------------------------------------------------------------
    # 2. Order-list backoffice API
    # ------------------------------------------------------------------

    def test_order_list_api_backoffice(self) -> None:
        """GET /orders/api/list/ - order_list_api JSON endpoint.

        Waarom de API en niet de shell: /orders/ rendert alleen de wrapper,
        de lijst zelf komt client-side uit deze API. De API serialiseert
        elk order met customer + pickup_location via select_related; hier
        zit de N+1 risico tijdens Tier 2.8 orders/models split. Baseline
        11 (was 10): +1 prefetch_related("split_children") voor COMMIT_8c
        split-indicatoren in de lijst (DEEL X/Y badge per child-row). 1
        extra query voor alle children van alle parents in de page, geen
        N+1.

        Expliciete from/to over de order-datums: het default-venster is
        [vandaag, eerstvolgende zondag] (orders.utils.get_default_order_date_range).
        Zonder bereik valt de lijst op een zondag leeg en slaat Django de
        twee prefetches over (9 i.p.v. 11). Het bereik maakt de test
        weekdag-onafhankelijk en meet het gevulde-lijst-pad dat de baseline
        hoort te bewaken.
        """
        dates = [o.pickup_date for o in self.orders if o.pickup_date]
        date_range = {"from": min(dates).isoformat(), "to": max(dates).isoformat()}
        # 11 -> 13: twee onafhankelijke +1's na de feature-kassa merge:
        # (a) voltooi-herinnering-teller count_for_tenant (get_sidebar_counts),
        # (b) prefetch_related("payments") voor de betaal-status-badge (COMMIT_5).
        # 13 -> 14: split_children-prefetch voor de DEEL X/Y-split-context
        # (afgevangen query "WHERE split_parent_id IN (...)"): 1 begrensde
        # prefetch voor alle split-parents in de pagina, geen N+1.
        # 14 -> 15: heen-zending-prefetch voor de verzendstap per rij (verzendflow
        # COMMIT_09), 1 query voor de hele pagina.
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        with self.assertNumQueries(18):
            resp = self.client.get("/orders/api/list/", date_range)
            self.assertEqual(resp.status_code, 200)

    # ------------------------------------------------------------------
    # 3. Order-detail backoffice
    # ------------------------------------------------------------------

    def test_order_detail_backoffice(self) -> None:
        """GET /orders/<id>/ - order_detail server-rendered page.

        Baseline 32 (was 31) na de Wijzigingshistorie (AuditLog) op de Logs-tab:
        order_audit_logs voegt 1 query toe (select_related("actor_user"), cap 50,
        geen N+1). Eerdere 31 (was 30) na de tijdsblokken-edit-kaart (COMMIT_8): de
        teruggebrachte "Afhaalgegevens wijzigen"-kaart itereert `pickup_locations`
        voor de locatie-dropdown (1 vaste query, geen N+1). Feature staat in deze
        baseline uit, dus build_slot_lookup/build_slot_options voegen niets toe.
        Eerdere 30 (was 28): split-operation-log + extra payment-lookup. De pagina
        raakt order, customer, addresses, lines, payments, status log,
        splitoperationlog (+actor user), invoice, branding, settings.
        """
        order = self.orders[0]
        # Baseline 32 -> +1: voltooi-herinnering-sidebar-teller (count_for_tenant
        # via get_sidebar_counts) draait op elke backoffice-pagina (1 bounded
        # count, geen N+1). DB-fragility: net als bij webshop_checkout telt SQLite
        # 1 query meer dan PostgreSQL (env-gevoelige lookup), dus env-bewuste range.
        # In de volledige suite kan die env-gevoelige lookup al cache-warm zijn door
        # een eerdere test, waardoor SQLite 33 doet i.p.v. 34; daarom accepteert
        # SQLite beide. De bovengrens (34) blijft de N+1-bewaker.
        # COMMIT_3: zijbalk-tellers 5 -> 2 queries (1 distinct-aggregate +
        # cod-query, daarna 60s-cache); deze koude request daalt -3, dus de
        # ranges schuiven {33,34}->{30,31} (sqlite) en {33}->{30} (postgres).
        # 30 -> 31/32: +1 begrensde prefetch uit recent gemergede order-features
        # (split-context, parallel aan order_list_api's split_children),
        # N+1-vrij per order_detail_query.py-docstring. Postgres telt 31 in de
        # volle suite (docker-test-pg) maar 32 geisoleerd: de ContentType-lookup
        # in order_audit_logs (get_for_model) is in de volle suite cache-warm
        # door een eerdere test (-1), geisoleerd koud (+1). Daarom accepteert
        # postgres beide; sqlite telt er 1 bovenop (env-gevoelige lookup).
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        # Refundstatus benut nu de geprefetchte payments: één query minder.
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        # 23 nov 2026: +5. De bestelling in deze test is "afrekenen bij afhalen" en nog niet
        # afgerond; de pagina toont daarvoor nu het venster met de afrekenkeuze (is er al
        # een betaling of een reden, plus de lijst met redenen). Vaste kosten per pagina,
        # geen N+1; een bestelling die al betaald is doet deze vragen niet. Geïsoleerd
        # gemeten 40 op beide databases, in de volle suite 39 op SQLite.
        expected = {39, 40, 41}  # +1 (15 dec 2026): facturenteller in de zijbalk
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(f"/orders/{order.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            len(ctx),
            expected,
            f"order_detail deed {len(ctx)} queries, verwacht {expected}",
        )

    # ------------------------------------------------------------------
    # 4. Customer-detail backoffice
    # ------------------------------------------------------------------

    def test_customer_detail_backoffice(self) -> None:
        """GET /customers/<id>/ - customer_detail server-rendered page.

        Baseline 25 (was 23) na PLAN_KLANTPROFIEL_OPRUIMEN COMMIT_2-5:
        service-laag uitgebreid met customer_account-select_related,
        addresses-prefetch, top-10 invoices-query, lifetime_stats via
        with_balance() in dezelfde fetch, en de override_rows /
        facturatie_rows registry-loops. De klantprofiel-tabs-herbouw bracht dit
        op 31 queries; klantprofiel-cycle-budget is `assertLessEqual(35)`
        in `customers/tests_views.py::test_customer_detail_query_budget_under_35`.
        """
        customer = self.customers[1]
        # 31 -> 32: voltooi-herinnering-sidebar-teller (count_for_tenant via
        # get_sidebar_counts) op elke backoffice-pagina, +1 bounded count.
        # 32 -> 29: COMMIT_3 brengt de zijbalk-tellers van 5 queries naar 2
        # (1 distinct-aggregate + cod-query, daarna 60s-cache); -3 op deze
        # koude request.
        # 29 -> 30: de herhalingen-tabel toont de stand van de machtiging
        # (mandate_display), één extra lookup per klant.
        # 30 -> 29 (herhaalbestelling COMMIT_18): de orderpagina wordt één keer
        # geëvalueerd (overgeslagen-cache voor de tooltip vult hem); het template
        # haalde de lijst daarvoor zelf nog een keer op.
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        # +1 (15 dec 2026): facturenteller in de zijbalk telt Invoice-rijen.
        with self.assertNumQueries(33):
            resp = self.client.get(f"/customers/{customer.pk}/")
            self.assertEqual(resp.status_code, 200)

    # ------------------------------------------------------------------
    # 5. Webshop product-list
    # ------------------------------------------------------------------

    def test_webshop_product_list(self) -> None:
        """GET /assortiment/?browse=1 - webshop products page.

        ?browse=1 voorkomt de redirect naar order-landing als er geen
        date/browse/reorder/product param is. 20 queries voor 20 producten
        is op de grens - onderzoeken of dit 1 query per product is.
        """
        # 20 -> 21: bij een ingelogde client draait de sidebar-context-processor
        # ook hier (get_sidebar_counts), +1 bounded voltooi-herinnering-count.
        # Anonieme webshop-klanten raken dit pad niet (guard geeft 0 zonder query).
        # 21 -> 22: 21 gold alleen in de volledige suite (cross-test cache-state
        # hield de TenantRoutingMiddleware domain-map warm); in isolatie deed deze
        # test altijd 22. COMMIT_1 leegt de cache per test, dus 22 is deterministisch.
        # 22 -> 19: COMMIT_3 brengt de zijbalk-tellers (die ook hier draaien bij de
        # ingelogde client) van 5 queries naar 2 (1 distinct-aggregate + cod-query,
        # daarna 60s-cache); -3 op deze koude request.
        # 19 -> 20: de footer-link "Bestelling herroepen" (herroepingsknop COMMIT_11) vraagt
        # per tenant of er ooit per post besteld is; koud 1 query, daarna een dag gecachet.
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        # Profieltaal: één actieve account+customer-lookup op de shophost.
        # +1 (15 dec 2026): facturenteller in de zijbalk telt Invoice-rijen.
        with self.assertNumQueries(25):
            resp = self.client.get("/assortiment/?browse=1", HTTP_HOST=TENANT_DOMAIN)
            self.assertEqual(resp.status_code, 200)

    # ------------------------------------------------------------------
    # 6. Webshop checkout
    # ------------------------------------------------------------------

    def test_webshop_checkout(self) -> None:
        """GET /bestellen/ - webshop checkout server-rendered page.

        Ingelogde staff zonder klantaccount, geen customer pre-fill. Count omvat tenant,
        BrandKit, price_category, shipping product, pages nav, meta.

        DB-fragility: SQLite telt typisch 18 queries (announcements banner-
        lookup matcht op lokale date), PostgreSQL typisch 17. Banner-lookup
        kan ±1 verschillen afhankelijk van eerdere test-state in dezelfde
        suite (sessies, customer-records, banner-match-cache). De count
        wordt daarom als range geaccepteerd.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        # Postgres-range +19: de cache-reset in MadeFlowTestCase.setUp (COMMIT_1
        # flaky-tests-traject) leegt de TenantRoutingMiddleware domain-map, dus de
        # eerste request rebuildt 'm = +1 query. Op SQLite bleef dat binnen {18,19};
        # op Postgres schuift de range naar 19. Banner-lookup geeft de ±1 spreiding.
        # COMMIT_3: de ingelogde client triggert ook hier de zijbalk-tellers; die
        # gaan van 5 queries naar 2 (1 distinct-aggregate + cod-query, daarna
        # 60s-cache), dus de ranges schuiven -3: {18,19}->{15,16} (sqlite) en
        # {17,18,19}->{14,15,16} (postgres).
        # +1 sinds de footer-link "Bestelling herroepen" (herroepingsknop COMMIT_11): koud
        # 1 query per tenant, daarna een dag gecachet.
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        # Profieltaal: ook een ontbrekende klantbinding kost één begrensde lookup.
        # +1 (15 dec 2026): facturenteller in de zijbalk telt Invoice-rijen.
        expected_range = {21, 22} if connection.vendor == "sqlite" else {20, 21, 22}
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get("/bestellen/", HTTP_HOST=TENANT_DOMAIN)
        actual = len(ctx)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            actual,
            expected_range,
            f"Query-count {actual} buiten verwachte range {expected_range}",
        )


class VariantQueryFlatnessTests(MadeFlowTestCase):
    """N+1-vangnet: meer varianten mag de query-count niet laten groeien.

    Vergelijkt de query-count bij 2 vs 6 varianten op de backoffice
    product-mgmt detail-API. Gelijk = vlak (geen per-variant query). Zie
    COMMIT_4 (prijs/gewicht per variant) + de N+1-fix via prefetch + context.
    """

    def _make_parent(self) -> Product:
        parent = Product.objects.create(
            tenant=self.tenant,
            name="Parent",
            sku="P-FLAT",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=parent,
            category=self.price_category,
            price=Decimal("5.00"),
            is_available=True,
        )
        return parent

    def _add_variants(self, parent: Product, start: int, count: int) -> None:
        for i in range(start, start + count):
            variant = Product.objects.create(
                tenant=self.tenant,
                name=f"V{i}",
                sku=f"V-FLAT-{i}",
                vat_category=self.vat_laag,
                parent=parent,
                is_active=True,
            )
            ProductPrice.objects.create(
                product=variant,
                category=self.price_category,
                price=Decimal("3.00"),
                is_available=True,
            )

    def _count(self, url: str) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, resp.content)
        return len(ctx)

    def test_product_mgmt_detail_flat_by_variant_count(self) -> None:
        parent = self._make_parent()
        self._add_variants(parent, 0, 2)
        url = f"/api/products/manage/{parent.pk}/"
        self._count(url)  # warm-up: eerste request doet eenmalige caches (auth/contenttype)
        few = self._count(url)
        self._add_variants(parent, 2, 4)
        many = self._count(url)
        self.assertEqual(few, many, f"N+1 op varianten (backoffice): {few} -> {many}")


@override_settings(ALLOWED_HOSTS=["*"])
class ProductManageListFlatnessTests(MadeFlowTestCase):
    """Hot path: producten manage-API list (`/api/products/manage/?tab=active`).

    N+1-vangnet: meer producten mag de query-count NIET laten groeien. COMMIT_1
    haalde drie per-product queries weg (period_limits-prefetch,
    prefetch-bewuste prijsopbouw i.p.v. resolve_price-fallback, en
    get_price_per_kg op geprefetchte data i.p.v. een .filter()). Robuuster dan
    een los gepind getal: vergelijkt 20 vs 60 producten.

    Zie docs/reference/query-baselines.md hot path 8.
    """

    LIST_URL = "/api/products/manage/?tab=active"

    def setUp(self) -> None:
        super().setUp()
        # Afgeleide categorie (20% korting op retail): dwingt de in-memory
        # derived-berekening in de prijsopbouw af voor producten met retail-prijs.
        self.derived_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Groothandel",
            slug="groothandel",
            source_category=self.price_category,
            discount_percentage=Decimal("20"),
            display_order=2,
        )

    def _seed(self, start: int, count: int) -> None:
        """Seed *count* parent-producten met een bewuste mix.

        Roteert over vier soorten zodat alle vroegere N+1-bronnen geraakt
        worden: eigen prijs + gewicht (prijs-per-kg), geen prijs (oude
        resolve_price-fallback), variant + period_limits, en een tweede met
        eigen prijs (afgeleide categorie wordt in-memory berekend).
        """
        for i in range(start, start + count):
            kind = i % 4
            product = Product.objects.create(
                tenant=self.tenant,
                name=f"P{i}",
                sku=f"SKU-{i}",
                vat_category=self.vat_laag,
                is_active=True,
                weight_grams=500 if kind == 0 else None,
            )
            if kind in (0, 3):
                ProductPrice.objects.create(
                    product=product,
                    category=self.price_category,
                    price=Decimal("10.00"),
                    is_available=True,
                )
            if kind == 2:
                variant = Product.objects.create(
                    tenant=self.tenant,
                    name=f"P{i}-V",
                    sku=f"SKU-{i}-V",
                    vat_category=self.vat_laag,
                    parent=product,
                    is_active=True,
                )
                ProductPrice.objects.create(
                    product=variant,
                    category=self.price_category,
                    price=Decimal("3.00"),
                    is_available=True,
                )
                PeriodCapacityLimit.objects.create(
                    product=product,
                    tenant=self.tenant,
                    start_date=date(2026, 1, 1),
                    end_date=date(2026, 1, 31),
                    capacity=10,
                )
            # kind == 1: geen prijs (raakt de oude resolve_price-fallback)

    def _count(self) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(self.LIST_URL)
            self.assertEqual(resp.status_code, 200, resp.content)
        return len(ctx)

    def test_list_flat_by_product_count(self) -> None:
        self._seed(0, 20)
        self._count()  # warm-up: eenmalige caches (auth/contenttype)
        few = self._count()
        self._seed(20, 40)
        many = self._count()
        self.assertEqual(few, many, f"N+1 op producten (manage-list): {few} -> {many}")


@override_settings(ALLOWED_HOSTS=["*"])
class ProductManagePriceEqualityTests(MadeFlowTestCase):
    """Prijs-JSON van de manage-API identiek aan de oude resolve_price-route.

    `resolve_price` blijft in COMMIT_1 ongewijzigd en is daarom de oracle voor
    "oud gedrag". Dekt eigen prijs + afgeleide categorie (list) en de
    variant-parent-fallback (detail).
    """

    def setUp(self) -> None:
        super().setUp()
        self.derived_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Groothandel",
            slug="groothandel",
            source_category=self.price_category,
            discount_percentage=Decimal("20"),
            display_order=2,
        )

    def _rows_by_category(self, prices: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        return {int(row["category"]): row for row in prices}

    def _oracle_price(self, product: Product, category: PriceCategory) -> str:
        """Verwachte display-prijs via de ongewijzigde resolve_price-route."""
        resolved = resolve_price(product, category)
        assert resolved is not None
        return str(quantize_for_display(resolved))

    def test_list_own_and_derived_match_oracle(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="EQ1", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("10.00"), is_available=True
        )

        resp = self.client.get("/api/products/manage/?tab=active")
        self.assertEqual(resp.status_code, 200, resp.content)
        item = next(p for p in resp.json() if p["id"] == product.pk)
        rows = self._rows_by_category(item["prices"])

        # (a) eigen prijs: direct, niet afgeleid.
        own = rows[self.price_category.pk]
        self.assertEqual(own["price"], "10.00")
        self.assertFalse(own["is_derived"])
        self.assertEqual(own["price"], self._oracle_price(product, self.price_category))

        # (b) afgeleide categorie: 20% korting, identiek aan resolve_price.
        derived = rows[self.derived_category.pk]
        self.assertEqual(derived["price"], "8.00")
        self.assertTrue(derived["is_derived"])
        self.assertEqual(derived["price"], self._oracle_price(product, self.derived_category))

    def test_detail_variant_parent_fallback_matches_oracle(self) -> None:
        parent = Product.objects.create(
            tenant=self.tenant, name="Parent", sku="EQ2", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Variant",
            sku="EQ2-V",
            parent=parent,
            vat_category=self.vat_laag,
            is_active=True,
        )

        resp = self.client.get(f"/api/products/manage/{variant.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = self._rows_by_category(resp.json()["prices"])

        # (c) variant zonder eigen prijs valt terug op de parent-prijs.
        row = rows[self.price_category.pk]
        self.assertEqual(row["price"], "5.00")
        self.assertEqual(row["price"], self._oracle_price(variant, self.price_category))


@override_settings(ALLOWED_HOSTS=["*"])
class CustomerListApiFlatnessTests(MadeFlowTestCase):
    """Hot path: klanten-lijst-API pad A (`/customers/api/list/?sort=name`).

    De zware aggregaties (order_count/total_spent/with_balance) worden sinds
    COMMIT_4 alleen voor de getoonde pagina berekend; meer klanten mag de
    query-count daarom NIET laten groeien. Sorteren op een zware kolom (pad B)
    is bewust de oude, vollere route en valt buiten deze flatness-pin.

    Zie docs/reference/query-baselines.md hot path 9.
    """

    LIST_URL = "/customers/api/list/?sort=name"

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def _seed(self, start: int, count: int) -> None:
        for i in range(start, start + count):
            customer = Customer.objects.create(
                tenant=self.tenant,
                name=f"Klant {i:04d}",
                email=f"k{i}@example.com",
                price_category=self.price_category,
            )
            Order.objects.create(
                tenant=self.tenant,
                customer=customer,
                order_number=f"OC-{i:05d}",
                order_date=timezone.now(),
                total=Decimal("12.50"),
                pickup_location=self.location,
            )

    def _count(self) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(self.LIST_URL)
            self.assertEqual(resp.status_code, 200, resp.content)
        return len(ctx)

    def test_list_flat_by_customer_count(self) -> None:
        self._seed(0, 10)
        self._count()  # warm-up: eenmalige caches (auth/contenttype)
        few = self._count()
        self._seed(10, 90)
        many = self._count()
        self.assertEqual(few, many, f"N+1 op klanten (lijst-API pad A): {few} -> {many}")
