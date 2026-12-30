"""Bestelregel rekent met keuzes, aantal en getal (PLAN_KEUZELIJSTEN COMMIT_04, ADR-0025 Regel 4)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.line_input import line_input_from_payload
from orders.services.order_create import OrderLineInput, create_order
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption, ProductPrice
from products.services.keuzes import KeuzeFout


class KeuzesRegelprijsTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(
            tenant=self.tenant, name="IJs 2 bollen", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.ijs, category=self.price_category, price=Decimal("4.00")
        )
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken A")
        self.pistache = ProductOption.objects.create(
            lijst=self.smaken, name="Pistache", price_adjustment=Decimal("0.50")
        )
        self.mango = ProductOption.objects.create(lijst=self.smaken, name="Mango")
        ProductKeuzelijst.objects.create(
            tenant=self.tenant,
            product=self.ijs,
            lijst=self.smaken,
            min=2,
            max=2,
            herhaling_mag=True,
        )
        self.personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen", volgorde=1)
        self.twee = ProductOption.objects.create(lijst=self.personen, name="2 personen", getal=2)
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.ijs, lijst=self.personen, min=0, max=1
        )
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Toonbank", price_category=self.price_category
        )
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="afhaal", type="pickup", is_active=True
        )

    def _bestel(self, regel: OrderLineInput) -> Order:
        order, _ = create_order(
            customer=self.klant,
            lines=[regel],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=self.price_category.slug,
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.locatie,
        )
        return order

    def _regel(self, keuzes: list[dict[str, int]], **kw: Any) -> OrderLineInput:
        return line_input_from_payload({"product_id": self.ijs.pk, "keuzes": keuzes}, **kw)

    def _opties(self, order: Order) -> list[dict[str, Any]]:
        line = order.lines.get()
        return list(line.selected_options)

    def test_pistache_twee_keer_telt_twee_keer(self) -> None:
        order = self._bestel(self._regel([{"keuze_id": self.pistache.pk, "aantal": 2}]))
        line = order.lines.get()
        self.assertEqual(line.unit_price, Decimal("5.00"))
        [optie] = line.selected_options
        self.assertEqual(
            {k: optie[k] for k in ("id", "name", "price", "lijst_id", "lijst", "aantal", "getal")},
            {
                "id": str(self.pistache.pk),
                "name": "Pistache",
                "price": "0.50",
                "lijst_id": self.smaken.pk,
                "lijst": "Smaken A",
                "aantal": 2,
                "getal": None,
            },
        )
        self.assertIn("price_incl", optie)

    def test_getal_en_naam_van_toen_bewaard(self) -> None:
        order = self._bestel(
            self._regel(
                [
                    {"keuze_id": self.pistache.pk, "aantal": 1},
                    {"keuze_id": self.mango.pk, "aantal": 1},
                    {"keuze_id": self.twee.pk},
                ]
            )
        )
        self.twee.name = "Twee gasten"
        self.twee.save()
        opties = self._opties(order)
        self.assertEqual([o["name"] for o in opties], ["Mango", "Pistache", "2 personen"])
        self.assertEqual(opties[-1]["getal"], 2)

    def test_oude_invoer_blijft_werken(self) -> None:
        regel = OrderLineInput(
            product_id=self.ijs.pk, selected_option_ids=[self.pistache.pk, self.pistache.pk]
        )
        opties = self._opties(self._bestel(regel))
        self.assertEqual([(o["name"], o["aantal"]) for o in opties], [("Pistache", 1)])

    def test_oude_invoer_negeert_vreemde_id_zoals_vroeger(self) -> None:
        ander = Product.objects.create(tenant=self.tenant, name="Brood", vat_category=self.vat_laag)
        vreemd = ProductOption.objects.create(product=ander, name="Gesneden")
        regel = OrderLineInput(product_id=self.ijs.pk, selected_option_ids=[vreemd.pk])
        self.assertEqual(self._opties(self._bestel(regel)), [])

    def test_boven_max_geweigerd(self) -> None:
        with self.assertRaisesMessage(KeuzeFout, "hoogstens 2"):
            self._bestel(
                self._regel(
                    [
                        {"keuze_id": self.pistache.pk, "aantal": 2},
                        {"keuze_id": self.mango.pk, "aantal": 1},
                    ]
                )
            )

    def test_keuze_van_ander_product_geweigerd(self) -> None:
        ander = Product.objects.create(tenant=self.tenant, name="Brood", vat_category=self.vat_laag)
        vreemd = ProductOption.objects.create(product=ander, name="Gesneden")
        with self.assertRaises(KeuzeFout):
            self._bestel(
                self._regel([{"keuze_id": self.pistache.pk, "aantal": 2}, {"keuze_id": vreemd.pk}])
            )

    def test_aantal_nul_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            self._bestel(self._regel([{"keuze_id": self.pistache.pk, "aantal": 0}]))

    def test_offline_verkoop_met_uitgezette_keuze_bewaard(self) -> None:
        self.pistache.is_active = False
        self.pistache.save()
        regel = self._regel([{"keuze_id": self.pistache.pk, "aantal": 2}], momentopname=True)
        order = self._bestel(regel)
        self.assertEqual([(o["name"], o["aantal"]) for o in self._opties(order)], [("Pistache", 2)])
        self.assertEqual(order.lines.get().unit_price, Decimal("5.00"))

    def test_offline_verkoop_negeert_min(self) -> None:
        order = self._bestel(self._regel([], momentopname=True))
        self.assertEqual(self._opties(order), [])

    def test_verplichte_lijst_met_een_keuze_komt_op_de_regel(self) -> None:
        coupe = Product.objects.create(tenant=self.tenant, name="Coupe", vat_category=self.vat_laag)
        ProductPrice.objects.create(
            product=coupe, category=self.price_category, price=Decimal("7.00")
        )
        een = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen coupe")
        ProductOption.objects.create(lijst=een, name="1 persoon", getal=1)
        ProductKeuzelijst.objects.create(tenant=self.tenant, product=coupe, lijst=een, min=1, max=1)
        order = self._bestel(line_input_from_payload({"product_id": coupe.pk, "keuzes": []}))
        self.assertEqual([o["getal"] for o in self._opties(order)], [1])
