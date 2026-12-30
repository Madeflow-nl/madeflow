"""Tests voor de gedeelde productregels (orders.services.product_rules)."""

from __future__ import annotations

from datetime import date, datetime

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.services.product_rules import ensure_products_available
from products.models import Product

# FrozenTimeMixin: woensdag 6 mei 2026 12:00.
DONDERDAG = date(2026, 5, 7)
VRIJDAG = date(2026, 5, 8)


class EnsureProductsAvailableTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.now = timezone.make_aware(datetime(2026, 5, 6, 12, 0))

    def _product(self, name: str, **fields: object) -> Product:
        values: dict[str, object] = {"is_active": True, **fields}
        return Product.objects.create(
            tenant=self.tenant, name=name, sku=name.upper(), vat_category=self.vat_laag, **values
        )

    def _check(self, products: list[Product], day: date, *, is_post: bool = False) -> None:
        ensure_products_available(
            self.tenant,
            products,
            day,
            price_category=self.price_category,
            account=None,
            is_post=is_post,
            now=self.now,
        )

    def test_beschikbaar_product_gaat_door(self) -> None:
        self._check([self._product("brood")], DONDERDAG)

    def test_verkeerde_weekdag_geweigerd_met_naam(self) -> None:
        alleen_vrijdag = self._product("vrijdagbrood", available_days=[5])
        with self.assertRaisesMessage(ValueError, "Niet beschikbaar op 07-05-2026: vrijdagbrood"):
            self._check([alleen_vrijdag], DONDERDAG)
        self._check([alleen_vrijdag], VRIJDAG)

    def test_post_negeert_productdagen(self) -> None:
        alleen_vrijdag = self._product("vrijdagbrood", available_days=[5])
        self._check([alleen_vrijdag], DONDERDAG, is_post=True)

    def test_inactief_product_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            self._check([self._product("weg", is_active=False)], DONDERDAG)

    def test_eigen_besteltijd_ondergrens(self) -> None:
        taart = self._product("taart", min_order_cutoff_days=3)
        with self.assertRaisesMessage(ValueError, "taart"):
            self._check([taart], DONDERDAG)

    def test_alle_afgevallen_namen_in_melding(self) -> None:
        a = self._product("vrijdag-a", available_days=[5])
        b = self._product("vrijdag-b", available_days=[5])
        with self.assertRaisesMessage(ValueError, "vrijdag-a, vrijdag-b"):
            self._check([a, b], DONDERDAG)
