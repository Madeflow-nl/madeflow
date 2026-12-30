"""Tests voor de product-beschikbaarheids-service (#19).

`product_availability_for_dates` spiegelt de fail-closed check in
`order_create.py` (is_available_on + effective_min_order_cutoff_days +
is_pickup_date_too_early) en levert per datum de blokkerende producten, de
gefilterde datum-lijst, een cart_conflict-vlag en per product een botst-vlag.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.services.available_dates import (
    ProductDateAvailability,
    product_availability_for_dates,
)
from products.models import Product

# Vaste week (ma..zo, isoweekday 1..7) zodat weekdag-asserts deterministisch zijn.
_BASE = date(2026, 6, 1)
_MONDAY = _BASE - timedelta(days=_BASE.isoweekday() - 1)
WEEK = [_MONDAY + timedelta(days=i) for i in range(7)]
WEDNESDAY = WEEK[2]
FRIDAY = WEEK[4]

# now ruim vóór de week, zodat zonder min_order_cutoff_days niets "te vroeg" is.
NOW = datetime(2026, 1, 1, 8, 0)


class ProductDateAvailabilityTests(MadeFlowTestCase):
    """Service-gedrag bij een (gemengde) kar."""

    def _product(
        self,
        name: str,
        *,
        available_days: list[int] | None = None,
        min_order_cutoff_days: int | None = None,
        parent: Product | None = None,
    ) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            is_active=True,
            vat_category=self.vat_laag,
            available_days=available_days or [],
            min_order_cutoff_days=min_order_cutoff_days,
            parent=parent,
        )
        return product

    def _conflict_map(self, result: ProductDateAvailability) -> dict[int, bool]:
        return {c.product_id: c.conflicts for c in result.product_conflicts}

    def test_single_product_only_its_weekdays_free(self) -> None:
        """available_days=[3,5] -> alleen wo/vr vrij, rest geblokkeerd door dat product."""
        product = self._product("Desembrood", available_days=[3, 5])

        result = product_availability_for_dates(
            products=[product],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=NOW,
        )

        self.assertEqual(result.available_dates, [WEDNESDAY, FRIDAY])
        self.assertFalse(result.cart_conflict)
        # Maandag (geen wo/vr) is geblokkeerd door dit product.
        self.assertIn(WEEK[0], result.blocks_by_date)
        self.assertEqual([b.name for b in result.blocks_by_date[WEEK[0]]], ["Desembrood"])
        self.assertEqual(result.blocks_by_date[WEEK[0]][0].available_days, [3, 5])
        # Eén-product kar met een vrije dag botst niet.
        self.assertFalse(self._conflict_map(result)[product.pk])

    def test_mixed_cart_without_common_day_conflicts(self) -> None:
        """A wo/vr + B za -> elke dag geblokkeerd, cart_conflict True, beide botsen."""
        a = self._product("Desembrood", available_days=[3, 5])
        b = self._product("Krentenbol", available_days=[6])

        result = product_availability_for_dates(
            products=[a, b],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=NOW,
        )

        self.assertEqual(result.available_dates, [])
        self.assertTrue(result.cart_conflict)
        # Elke kandidaat-datum wordt door minstens 1 product geblokkeerd.
        for d in WEEK:
            self.assertIn(d, result.blocks_by_date)
        conflicts = self._conflict_map(result)
        self.assertTrue(conflicts[a.pk])
        self.assertTrue(conflicts[b.pk])

    def test_mixed_cart_with_common_day_no_conflict(self) -> None:
        """A wo/vr + B wo -> wo vrij, cart_conflict False, geen botst-vlag."""
        a = self._product("Desembrood", available_days=[3, 5])
        b = self._product("Volkoren", available_days=[3])

        result = product_availability_for_dates(
            products=[a, b],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=NOW,
        )

        self.assertEqual(result.available_dates, [WEDNESDAY])
        self.assertFalse(result.cart_conflict)
        conflicts = self._conflict_map(result)
        self.assertFalse(conflicts[a.pk])
        self.assertFalse(conflicts[b.pk])

    def test_min_order_cutoff_blocks_early_dates(self) -> None:
        """min_order_cutoff_days -> te-vroege dagen geblokkeerd door dat product."""
        # now op maandag van de week; min 3 dagen -> eerste toegestane = donderdag.
        now = datetime(WEEK[0].year, WEEK[0].month, WEEK[0].day, 8, 0)
        product = self._product("Stollen", min_order_cutoff_days=3)

        result = product_availability_for_dates(
            products=[product],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=now,
        )

        # ma/di/wo (< now+3) geblokkeerd, do/vr/za/zo vrij.
        self.assertEqual(result.available_dates, WEEK[3:])
        for d in WEEK[:3]:
            self.assertIn(d, result.blocks_by_date)
            self.assertEqual([b.name for b in result.blocks_by_date[d]], ["Stollen"])

    def test_product_without_restriction_blocks_nothing(self) -> None:
        """Geen available_days/from/until -> blokkeert niets, nooit botst-vlag."""
        product = self._product("Wit brood")

        result = product_availability_for_dates(
            products=[product],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=NOW,
        )

        self.assertEqual(result.available_dates, WEEK)
        self.assertEqual(result.blocks_by_date, {})
        self.assertFalse(result.cart_conflict)
        self.assertFalse(self._conflict_map(result)[product.pk])

    def test_unrestricted_product_never_conflicts_in_broken_cart(self) -> None:
        """Een vrij product botst niet, ook al maakt de rest de kar onmogelijk."""
        free = self._product("Wit brood")
        a = self._product("Desembrood", available_days=[3, 5])
        b = self._product("Krentenbol", available_days=[6])

        result = product_availability_for_dates(
            products=[free, a, b],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=NOW,
        )

        self.assertTrue(result.cart_conflict)
        conflicts = self._conflict_map(result)
        self.assertFalse(conflicts[free.pk])
        self.assertTrue(conflicts[a.pk])
        self.assertTrue(conflicts[b.pk])

    def test_variant_inherits_parent_availability(self) -> None:
        """Variant zonder eigen beschikbaarheid erft van parent via is_available_on."""
        parent = self._product("Desembrood", available_days=[3, 5])
        variant = self._product("Desembrood groot", parent=parent)

        result = product_availability_for_dates(
            products=[variant],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=NOW,
        )

        # Variant volgt parent: alleen wo/vr vrij.
        self.assertEqual(result.available_dates, [WEDNESDAY, FRIDAY])
        self.assertIn(WEEK[0], result.blocks_by_date)
        # De variant toont de GEERFDE weekdagen (niet zijn eigen lege lijst), zodat
        # de mandje-regel/agenda-reden bij varianten ook klopt.
        block = result.blocks_by_date[WEEK[0]][0]
        self.assertEqual(block.name, "Desembrood groot")
        self.assertEqual(block.available_days, [3, 5])
        conflict = {c.product_id: c for c in result.product_conflicts}[variant.pk]
        self.assertEqual(conflict.available_days, [3, 5])


class ProductDateAvailabilityTenantTests(TwoTenantTestCase):
    """De service rekent puur op de meegegeven objecten; geen cross-tenant lek."""

    def test_other_tenant_product_not_introduced(self) -> None:
        own = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            is_active=True,
            vat_category=self.vat_laag,
            available_days=[3, 5],
        )
        # Product van een andere tenant met andere dagen; NIET meegegeven.
        Product.objects.create(
            tenant=self.other_tenant,
            name="Andere bol",
            is_active=True,
            vat_category=self.other_vat_laag,
            available_days=[6],
        )

        result = product_availability_for_dates(
            products=[own],
            candidate_dates=WEEK,
            cutoff_time=None,
            order_cutoff_days=0,
            now=NOW,
        )

        # Resultaat wordt alleen door het eigen product bepaald (wo/vr vrij).
        self.assertEqual(result.available_dates, [WEDNESDAY, FRIDAY])
        names_in_blocks = {b.name for blockers in result.blocks_by_date.values() for b in blockers}
        self.assertEqual(names_in_blocks, {"Desembrood"})
        self.assertEqual({c.product_id for c in result.product_conflicts}, {own.pk})
