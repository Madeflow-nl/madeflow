"""Optie-resolutie bij een orderwijziging (PLAN_KEUZELIJSTEN COMMIT_28)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from orders.services.order_edit_snapshot import opties_voor_regel
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption
from products.services.keuzes import KeuzeFout


class OptiesVoorRegelTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(
            tenant=self.tenant, name="IJs", vat_category=self.vat_laag
        )
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        self.pistache = ProductOption.objects.create(
            lijst=lijst, name="Pistache", price_adjustment=Decimal("0.50")
        )
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.ijs, lijst=lijst, min=2, max=2, herhaling_mag=True
        )

    def test_niets_gekozen(self) -> None:
        self.assertEqual(opties_voor_regel(self.ijs, None, None, None, None), ([], Decimal("0.00")))

    def test_keuzes_met_regels(self) -> None:
        snapshot, totaal = opties_voor_regel(
            self.ijs, [], [(self.pistache.pk, 2)], self.price_category, None
        )
        self.assertEqual((snapshot[0]["aantal"], totaal), (2, Decimal("1.00")))
        with self.assertRaises(KeuzeFout):
            opties_voor_regel(self.ijs, [], [(self.pistache.pk, 1)], self.price_category, None)

    def test_zonder_categorie_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            opties_voor_regel(self.ijs, [self.pistache.pk], None, None, None)
