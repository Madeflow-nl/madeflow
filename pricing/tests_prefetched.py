"""Tests voor de prefetch-bewuste prijsopbouw (`pricing.prefetched`).

Bewijst twee dingen:
1. **Gelijkheid**: `build_price_list` levert per categorie exact wat de oude
   route (`resolve_price` + de get_prices-lus) zou leveren - eigen prijs,
   afgeleide categorie en variant-parent-fallback. `resolve_price` blijft in
   deze commit ongewijzigd en dient daarom als oracle voor "oud gedrag".
2. **Vlakheid**: met geprefetchte data doet de helper geen enkele query.

Plus het verplichte misbruikscenario: een variant met een cross-tenant
`parent_id` mag NOOIT een prijs uit de parent van een andere tenant krijgen
(fail-closed, zelfde regel als `pricing/services.py:36-44`).
"""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from pricing.prefetched import build_price_list
from pricing.services import resolve_price
from products.models import PriceCategory, Product, ProductPrice


def _active_categories(tenant: Tenant) -> list[PriceCategory]:
    """Bouw de actieve-categorieen-lijst exact zoals de viewset-context doet."""
    return list(
        PriceCategory.objects.for_tenant(tenant)
        .filter(is_active=True)
        .select_related("source_category")
        .order_by("display_order")
    )


def _row_for(rows: list[dict[str, object]], category: PriceCategory) -> dict[str, object] | None:
    for row in rows:
        if row["category"] == category.pk:
            return row
    return None


class BuildPriceListEqualityTests(MadeFlowTestCase):
    """Output per categorie identiek aan de oude resolve_price-route."""

    def setUp(self) -> None:
        super().setUp()
        # Afgeleide categorie: 20% korting op de retail-categorie (de default).
        self.derived_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Groothandel",
            slug="groothandel",
            source_category=self.price_category,
            discount_percentage=Decimal("20"),
            display_order=2,
        )

    def _build(self, product: Product) -> list[dict[str, object]]:
        vat_rate = product.vat_category.rate if product.vat_category else Decimal("0")
        return build_price_list(product, _active_categories(self.tenant), vat_rate)

    def test_own_price(self) -> None:
        """Product met eigen retail-prijs: direct gebruikt, niet afgeleid."""
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="B1", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("10.00"), is_available=True
        )

        row = _row_for(self._build(product), self.price_category)
        assert row is not None
        self.assertEqual(row["price"], "10.00")
        self.assertFalse(row["is_derived"])
        # Oracle: gelijk aan resolve_price.
        self.assertEqual(Decimal(str(row["price"])), resolve_price(product, self.price_category))

    def test_derived_category(self) -> None:
        """Afgeleide categorie zonder eigen prijs: 20% korting op de bron."""
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="B2", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("10.00"), is_available=True
        )

        row = _row_for(self._build(product), self.derived_category)
        assert row is not None
        self.assertEqual(row["price"], "8.00")  # 10.00 * (1 - 0.20)
        self.assertTrue(row["is_derived"])
        # Oracle: exact gelijk aan resolve_price (geen cent verschil).
        self.assertEqual(Decimal(str(row["price"])), resolve_price(product, self.derived_category))

    def test_variant_parent_fallback(self) -> None:
        """Variant zonder eigen prijs valt terug op de parent-prijs."""
        parent = Product.objects.create(
            tenant=self.tenant, name="Parent", sku="P1", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Variant",
            sku="P1-V",
            parent=parent,
            vat_category=self.vat_laag,
        )

        row = _row_for(self._build(variant), self.price_category)
        assert row is not None
        self.assertEqual(row["price"], "5.00")
        self.assertEqual(Decimal(str(row["price"])), resolve_price(variant, self.price_category))

    def test_variant_met_uitgezette_eigen_bronprijs_geen_afgeleide_rij(self) -> None:
        """Variant met een uitgezette eigen retailprijs erft niet via de afgeleide categorie.

        De oude eigen kopie van de prijsregel gaf hier de afgeleide prijs van het
        hoofdproduct; `resolve_price` zegt: niet te koop (21 nov 2026).
        """
        parent = Product.objects.create(
            tenant=self.tenant, name="Parent", sku="P2", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Variant",
            sku="P2-V",
            parent=parent,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("5.00"), is_available=False
        )

        self.assertIsNone(_row_for(self._build(variant), self.derived_category))
        self.assertIsNone(resolve_price(variant, self.derived_category))

    def test_no_price_no_row(self) -> None:
        """Geen eigen prijs en niet-afgeleid: geen rij (zoals de oude lus)."""
        product = Product.objects.create(
            tenant=self.tenant, name="Leeg", sku="B3", vat_category=self.vat_laag
        )
        self.assertIsNone(_row_for(self._build(product), self.price_category))


class BuildPriceListFlatnessTests(MadeFlowTestCase):
    """Met geprefetchte data doet de helper geen enkele query."""

    def test_no_query_with_prefetched_data(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="FB1", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.00"), is_available=True
        )

        categories = _active_categories(self.tenant)
        # Haal het product op zoals de viewset (select_related + prefetch).
        fetched = (
            Product.objects.for_tenant(self.tenant)
            .select_related("parent", "vat_category")
            .prefetch_related("prices__category", "parent__prices")
            .get(pk=product.pk)
        )

        with CaptureQueriesContext(connection) as ctx:
            build_price_list(fetched, categories, fetched.vat_category.rate)
        self.assertEqual(len(ctx), 0, f"helper deed {len(ctx)} queries, verwacht 0")


class CrossTenantFailClosedTests(TwoTenantTestCase):
    """Misbruik: variant met cross-tenant parent_id lekt geen vreemde prijs."""

    def test_cross_tenant_parent_no_leak(self) -> None:
        # Parent op de ANDERE tenant, met een prijs in diens retail-categorie.
        foreign_parent = Product.objects.create(
            tenant=self.other_tenant, name="Vreemd", sku="X1", vat_category=self.other_vat_laag
        )
        ProductPrice.objects.create(
            product=foreign_parent,
            category=self.other_price_category,
            price=Decimal("99.00"),
            is_available=True,
        )

        # Variant op ONZE tenant met een corrupt cross-tenant parent_id.
        # Direct op modelniveau gezet (de serializer-buitendeur blokkeert dit al);
        # hier testen we het fail-closed vangnet in de prijsopbouw zelf.
        variant = Product.objects.create(
            tenant=self.tenant, name="Variant", sku="V1", vat_category=self.vat_laag
        )
        variant.parent = foreign_parent
        variant.save(update_fields=["parent"])

        rows = build_price_list(variant, _active_categories(self.tenant), self.vat_laag.rate)
        # Geen prijs uit de vreemde parent (en geen eigen prijs) -> geen rij.
        self.assertEqual(rows, [])
        # Oracle: resolve_price geeft ook None (geen leak).
        self.assertIsNone(resolve_price(variant, self.price_category))
