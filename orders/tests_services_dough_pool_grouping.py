"""Producten uit dezelfde deegpot worden bij het afrekenen samen getoetst.

Het gat dat hier gedicht wordt: de cap-check kijkt per product, en drie broden
uit dezelfde bak van tien kilo passen elk apart moeiteloos terwijl ze samen niet
in de bak gaan.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.capacity_error import CapacityError
from orders.services.dough_pool_grouping import pool_groups, pool_shortages
from orders.services.order_create import OrderLineInput, create_order
from products.models import DoughPool, DoughPoolMember, Product, ProductPrice

DAY = date(2026, 4, 15)  # woensdag


class DoughPoolCheckoutTests(MadeFlowTestCase):
    """Pot van 10 kg, drie broden van elk 1000 gram deeg, geen eigen plafonds."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3]}
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=schema
        )
        self.brood = self._lid("Desembrood")
        self.pistolet = self._lid("Pistolet")
        self.bol = self._lid("Waldkorn")

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=Decimal("5.00"),
            is_available=True,
        )
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def _bestel(self, **aantallen: int) -> Order:
        lines = [
            OrderLineInput(product_id=getattr(self, naam).pk, quantity=aantal)
            for naam, aantal in aantallen.items()
        ]
        order, _token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=DAY,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        return order

    def test_drie_producten_uit_een_pot_gaan_samen_niet_over_de_kilos(self) -> None:
        """4 + 4 + 4 broden is 12 kg in een bak van 10; elk apart past het wel."""
        with self.assertRaises(CapacityError) as ctx:
            self._bestel(brood=4, pistolet=4, bol=4)
        self.assertIn("Wit basisdeeg", ctx.exception.bakker_melding)

    def test_de_melding_noemt_de_pot_en_de_kilos(self) -> None:
        """De bakker moet de bak groter maken, niet een product-plafond zoeken."""
        with self.assertRaises(CapacityError) as ctx:
            self._bestel(brood=4, pistolet=4, bol=4)
        self.assertEqual(
            ctx.exception.bakker_melding,
            "Bestelling niet mogelijk: Wit basisdeeg - niet genoeg deeg voor "
            "deze combinatie (nog 10.0 kg, gevraagd: 12.0 kg).",
        )

    def test_de_klant_ziet_de_producten_nooit_de_pot(self) -> None:
        """Klant krijgt nooit een deegmelding: geen potnaam, geen kilo's."""
        with self.assertRaises(CapacityError) as ctx:
            self._bestel(brood=4, pistolet=4, bol=4)
        self.assertEqual(
            str(ctx.exception),
            "Bestelling niet mogelijk: Desembrood, Pistolet en Waldkorn - uitverkocht "
            "bij deze aantallen, minder kan wel.",
        )
        probleem = ctx.exception.problems[0]
        self.assertEqual(probleem.pool_name, "Wit basisdeeg")
        self.assertEqual(probleem.requested, 12)

    def test_samen_binnen_de_kilos_mag_gewoon(self) -> None:
        """3 + 3 + 3 is 9 kg: geen fout-positieve weigering."""
        order = self._bestel(brood=3, pistolet=3, bol=3)
        self.assertIsNotNone(order.pk)

    def test_wat_er_al_besteld_is_telt_mee(self) -> None:
        """6 kg verkocht laat 4 kg over; 3 + 3 past daar niet meer in."""
        eerder = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=DAY,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=eerder,
            product=self.brood,
            quantity=6,
            unit_price=Decimal("5.00"),
            total_price=Decimal("30.00"),
        )
        with self.assertRaises(CapacityError) as ctx:
            self._bestel(pistolet=3, bol=3)
        self.assertIn("Wit basisdeeg", ctx.exception.bakker_melding)

    def test_een_product_uit_de_pot_blijft_de_gewone_melding_houden(self) -> None:
        """Bij een enkel lid is de per-product-check al minstens zo streng."""
        with self.assertRaises(CapacityError) as ctx:
            self._bestel(brood=11)
        self.assertEqual(
            str(ctx.exception),
            "Bestelling niet mogelijk: Desembrood - nog 10 beschikbaar (gevraagd: 11).",
        )
        self.assertIsNone(ctx.exception.problems[0].pool_name)

    def test_vlag_uit_laat_de_pot_buiten_beschouwing(self) -> None:
        """Regressie: zonder de vlag gedraagt het afrekenen zich als voorheen."""
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        order = self._bestel(brood=40, pistolet=40, bol=40)
        self.assertIsNotNone(order.pk)

    def test_toonbankverkoop_slaat_de_pot_over(self) -> None:
        """Beslissing 5: de toonbank telt niet uit de pot, ook niet als groep."""
        order, _token = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(product_id=self.brood.pk, quantity=20),
                OrderLineInput(product_id=self.pistolet.pk, quantity=20),
            ],
            fulfilment_type="counter",
            payment_method="cash",
            tenant=self.tenant,
        )
        self.assertIsNotNone(order.pk)


class PoolGroupsTests(MadeFlowTestCase):
    """De groepering zelf: wanneer telt een pot als groep in deze bestelling."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3]}
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=schema
        )
        self.brood = self._lid("Desembrood")
        self.pistolet = self._lid("Pistolet")
        self.taart = Product.objects.create(tenant=self.tenant, name="Taart", is_active=True)

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=naam, is_active=True)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def test_twee_leden_vormen_een_groep(self) -> None:
        groepen = pool_groups([(self.brood, 4), (self.pistolet, 4)], self.tenant)
        self.assertEqual(list(groepen), [self.pool.pk])
        self.assertEqual(len(groepen[self.pool.pk]), 2)

    def test_een_enkel_lid_vormt_geen_groep(self) -> None:
        """De per-product-check is daar al minstens zo streng; scheelt queries."""
        self.assertEqual(pool_groups([(self.brood, 4), (self.taart, 4)], self.tenant), {})

    def test_vlag_uit_levert_geen_groepen(self) -> None:
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.assertEqual(pool_groups([(self.brood, 4), (self.pistolet, 4)], self.tenant), {})

    def test_pool_shortages_meldt_de_bak_met_kilos(self) -> None:
        groepen = pool_groups([(self.brood, 4), (self.pistolet, 7)], self.tenant)
        with transaction.atomic():
            problemen = pool_shortages(groepen, DAY, self.tenant)
        self.assertEqual(len(problemen), 1)
        self.assertEqual(problemen[0].pool_name, "Wit basisdeeg")
        self.assertEqual(problemen[0].pool_requested_kilos, Decimal("11.0"))
        self.assertEqual(problemen[0].pool_available_kilos, Decimal("10.0"))

    def test_pool_shortages_zwijgt_als_het_past(self) -> None:
        groepen = pool_groups([(self.brood, 4), (self.pistolet, 6)], self.tenant)
        with transaction.atomic():
            self.assertEqual(pool_shortages(groepen, DAY, self.tenant), [])
