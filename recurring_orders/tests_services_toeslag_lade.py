"""Lade van een vaste bestelling: bezorgkosten blijven, de toeslag rekent opnieuw.

Koude blik kleine-bestelling-toeslag, bevinding 1 en 2: de lade zag de bezorgkosten
en de toeslag als vast deel en haalde ze bij elke wijziging weg, en de andere
klaarstaande paden rekenden de toeslag niet opnieuw. Grens 15 stuks, toeslag 5,00.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from core.models.audit_log import ActorType
from orders.models import Order
from orders.services.kleine_bestelling import herreken_toeslag
from products.models import ProductPrice
from products.services.verzendproduct import TOESLAG_SOORT
from products.utils import ensure_shipping_product
from recurring_orders.services.extra_in_order import haal_extra_weg_uit_bestelling
from recurring_orders.services.levering_scope import wijzig_alleen_deze, wijzig_deze_en_volgende
from recurring_orders.services.levering_wijzig import wijzig_regels
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

VRIJDAG = date(2026, 5, 8)


class _LadeBase(_ExtraInOrderBase):
    """Klaarstaande bezorgbestelling: 2x Brood + bezorgkosten + toeslag."""

    def setUp(self) -> None:
        self.bezorg_klaar = True
        super().setUp()

    def _klaarstaand(self, pickup: date, **extra: Any) -> Order:
        if not getattr(self, "bezorg_klaar", False):
            return super()._klaarstaand(pickup, **extra)
        account = self.customer.customeraccount
        account.small_order_threshold = 15
        account.small_order_fee = Decimal("5.00")
        account.save()
        self.bezorgen = ensure_shipping_product(self.tenant)
        ProductPrice.objects.filter(product=self.bezorgen, category=self.price_category).update(
            price=Decimal("2.29")
        )
        extra.update(
            fulfilment_type="delivery",
            delivery_date=pickup,
            pickup_date=None,
            pickup_location=None,
        )
        order = super()._klaarstaand(pickup, **extra)
        self._regel(order, self.bezorgen, 1, Decimal("2.29"))
        herreken_toeslag(order)
        order.recalculate_totals()
        return order

    def _stand(self) -> dict[str, int]:
        self.klaar.refresh_from_db()
        return {
            regel.product.name if regel.product else "": regel.quantity
            for regel in self.klaar.lines.select_related("product")
        }

    def _toeslag(self) -> bool:
        return self.klaar.lines.filter(product__shipping_kind=TOESLAG_SOORT).exists()

    def _alleen_deze(self, aantal: int) -> None:
        wijzig_alleen_deze(
            self.schedule,
            VRIJDAG,
            actie="regels",
            regels=[{"product_id": self.brood.pk, "quantity": aantal}],
            actor_user=self.user,
        )


class LadeHoudtBezorgkostenTests(_LadeBase):
    def test_opzet_bevat_bezorgkosten_en_toeslag(self) -> None:
        stand = self._stand()
        self.assertEqual(stand[self.bezorgen.name], 1)
        self.assertTrue(self._toeslag())

    def test_alleen_deze_houdt_bezorgkosten_en_toeslag(self) -> None:
        totaal = self.klaar.total
        self._alleen_deze(3)
        self.assertEqual(self._stand()[self.bezorgen.name], 1)
        self.assertTrue(self._toeslag())
        self.assertGreater(self.klaar.total, totaal)

    def test_alleen_deze_zonder_toeslag_instelling_houdt_bezorgkosten(self) -> None:
        account = self.customer.customeraccount
        account.small_order_threshold = None
        account.save()
        self._alleen_deze(3)
        self.assertEqual(self._stand()[self.bezorgen.name], 1)
        self.assertFalse(self._toeslag())

    def test_deze_en_volgende_houdt_bezorgkosten(self) -> None:
        wijzig_deze_en_volgende(
            self.schedule,
            VRIJDAG,
            regels=[{"product_id": self.brood.pk, "quantity": 3}],
            actor_user=self.user,
            mail=False,
        )
        self.assertEqual(self._stand()[self.bezorgen.name], 1)
        self.assertTrue(self._toeslag())


class LadeRekentToeslagTests(_LadeBase):
    def test_boven_de_grens_vervalt_de_toeslag(self) -> None:
        self._alleen_deze(16)
        self.assertFalse(self._toeslag())
        self.assertEqual(self._stand()[self.bezorgen.name], 1)

    def test_terug_onder_de_grens_komt_hij_terug(self) -> None:
        self._alleen_deze(16)
        self._alleen_deze(4)
        self.assertTrue(self._toeslag())

    def test_vaste_regels_wijzigen_rekent_toeslag_op_klaarstaande(self) -> None:
        wijzig_regels(
            self.schedule,
            [{"product_id": self.brood.pk, "quantity": 16}],
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )
        self.assertEqual(self._stand()[self.brood.name], 16)
        self.assertFalse(self._toeslag())

    def test_eenmalig_erbij_over_de_grens_toeslag_weg_en_eraf_terug(self) -> None:
        extra = self._voeg_toe(self.brood, 14)
        self.assertFalse(self._toeslag())
        haal_extra_weg_uit_bestelling(extra, actor_user=self.user)
        self.assertTrue(self._toeslag())
        self.assertEqual(self._stand()[self.bezorgen.name], 1)


class AfspraakWachterTests(_LadeBase):
    """De wachter kijkt naar het bezorgproduct, niet naar het eerste op naam (koude blik ronde 2)."""

    def test_toeslagproduct_verbergt_kapot_bezorgproduct_niet(self) -> None:
        from django.apps import apps

        from products.models import Product
        from recurring_orders._backfill_schedule_templates import _tenant_has_shipping_product

        self.assertTrue(_tenant_has_shipping_product(apps, self.tenant.pk))
        # Een nieuw bezorgproduct zonder btw, ná het toeslagproduct aangemaakt: zowel op
        # naam als op pk komt de toeslag dan eerst.
        Product.objects.filter(pk=self.bezorgen.pk).update(is_active=False)
        Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            is_active=True,
            is_shipping_fee=True,
            shipping_kind="bezorgen",
        )
        self.assertFalse(_tenant_has_shipping_product(apps, self.tenant.pk))


class HerrekenToeslagTests(_LadeBase):
    def test_idempotent(self) -> None:
        self.assertFalse(herreken_toeslag(self.klaar))
        self.assertEqual(self._stand()["Toeslag kleine bestelling"], 1)

    def test_afhalen_nooit_toeslag(self) -> None:
        Order.objects.filter(pk=self.klaar.pk).update(fulfilment_type="pickup")
        self.klaar.refresh_from_db()
        self.assertTrue(herreken_toeslag(self.klaar))
        self.assertFalse(self._toeslag())

    def test_dubbele_toeslag_wordt_een(self) -> None:
        toeslag = self.klaar.lines.get(product__shipping_kind=TOESLAG_SOORT)
        toeslag.pk = None
        toeslag.save()
        self.assertTrue(herreken_toeslag(self.klaar))
        self.assertEqual(self.klaar.lines.filter(product__shipping_kind=TOESLAG_SOORT).count(), 1)

    def test_bedrag_is_vijf_euro_incl(self) -> None:
        regel = self.klaar.lines.get(product__shipping_kind=TOESLAG_SOORT)
        self.assertEqual(regel.total_price + (regel.total_tax or Decimal("0")), Decimal("5.00"))
