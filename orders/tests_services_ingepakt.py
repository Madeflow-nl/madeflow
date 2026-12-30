"""Ingepakt melden en de grendel op handmatig "onderweg" bij post (verzendkoppeling.md)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.forms_verzenden import IngepaktForm
from orders.models import Order
from orders.services.ingepakt import (
    IngepaktGeweigerd,
    ingepakt_weigerreden,
    markeer_ingepakt,
    markeer_ingepakt_reeks,
)
from orders.services.order_status import InvalidTransitionError, OrderStatusService


class IngepaktTests(TwoTenantTestCase):
    def _order(self, tenant: Any = None, **velden: Any) -> Order:
        tenant = tenant or self.tenant
        data: dict[str, Any] = {
            "tenant": tenant,
            "customer": self.customer if tenant == self.tenant else self.other_customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "delivery_date": timezone.localdate(),
            "total": Decimal("10.00"),
            "order_number": f"PP-{Order.objects.count() + 1}",
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_eerste_melding_zet_tijdstip_en_logt(self) -> None:
        order = self._order()
        self.assertTrue(markeer_ingepakt(tenant=self.tenant, order=order, actor=self.user))
        order.refresh_from_db()
        self.assertIsNotNone(order.ingepakt_op)
        self.assertEqual(order.status, "processing")
        self.assertEqual(
            ActivityLog.objects.filter(action="order_ingepakt", target_id=order.pk).count(), 1
        )

    def test_tweede_melding_doet_niets(self) -> None:
        order = self._order()
        markeer_ingepakt(tenant=self.tenant, order=order, actor=self.user)
        eerste = Order.objects.get(pk=order.pk).ingepakt_op
        dubbel = Order.objects.get(pk=order.pk)
        dubbel.ingepakt_op = None  # tweede apparaat met een verouderd object
        self.assertFalse(markeer_ingepakt(tenant=self.tenant, order=dubbel, actor=self.user))
        self.assertEqual(Order.objects.get(pk=order.pk).ingepakt_op, eerste)
        self.assertEqual(ActivityLog.objects.filter(action="order_ingepakt").count(), 1)

    def test_geen_post_niet_open_of_andere_bakkerij_wordt_geweigerd(self) -> None:
        gevallen = [
            (self._order(shipping_method=""), "niet per post"),
            (self._order(status="pending"), "kan nu niet"),
            (self._order(tenant=self.other_tenant), "hoort niet bij jouw bakkerij"),
        ]
        for order, reden in gevallen:
            with self.subTest(reden=reden):
                with self.assertRaisesMessage(IngepaktGeweigerd, reden):
                    markeer_ingepakt(tenant=self.tenant, order=order, actor=self.user)
                self.assertIsNone(Order.objects.get(pk=order.pk).ingepakt_op)

    def test_weigerreden_is_leeg_voor_een_open_post_bestelling(self) -> None:
        self.assertIsNone(ingepakt_weigerreden(self.tenant, self._order()))
        self.assertIn(
            "niet per post",
            ingepakt_weigerreden(self.tenant, self._order(shipping_method="")) or "",
        )

    def test_reeks_telt_nieuwe_meldingen_en_geeft_redenen(self) -> None:
        nieuw = self._order()
        al_gemeld = self._order()
        markeer_ingepakt(tenant=self.tenant, order=al_gemeld, actor=self.user)
        geen_post = self._order(shipping_method="")
        gelukt, redenen = markeer_ingepakt_reeks(
            tenant=self.tenant, orders=[nieuw, al_gemeld, geen_post], actor=self.user
        )
        self.assertEqual(gelukt, [nieuw])
        self.assertEqual(len(redenen), 1)
        self.assertIn("niet per post", redenen[0])

    def test_post_order_kan_niet_met_de_hand_naar_onderweg(self) -> None:
        order = self._order()
        with self.assertRaisesMessage(InvalidTransitionError, "Meld hem als ingepakt"):
            OrderStatusService().transition(order, "ready_shipping", via="backoffice")
        self.assertEqual(Order.objects.get(pk=order.pk).status, "processing")

    def test_post_order_kan_niet_op_klaar_voor_afhaal(self) -> None:
        order = self._order()
        with self.assertRaisesMessage(InvalidTransitionError, "Klaar voor afhaal"):
            OrderStatusService().transition(order, "ready_pickup", via="backoffice")
        self.assertEqual(Order.objects.get(pk=order.pk).status, "processing")

    def test_vervoerder_mag_post_order_naar_onderweg_zetten(self) -> None:
        order = self._order()
        OrderStatusService().transition(order, "ready_shipping", via="webhook")
        self.assertEqual(Order.objects.get(pk=order.pk).status, "ready_shipping")

    def test_gewone_bezorging_mag_met_de_hand_naar_klaar_voor_verzending(self) -> None:
        order = self._order(shipping_method="")
        OrderStatusService().transition(order, "ready_shipping", via="backoffice")
        self.assertEqual(Order.objects.get(pk=order.pk).status, "ready_shipping")

    def test_form_kent_alleen_bestellingen_van_de_eigen_bakkerij(self) -> None:
        eigen = self._order()
        vreemd = self._order(tenant=self.other_tenant)
        form = IngepaktForm({"orders": [eigen.pk]}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(IngepaktForm({"orders": [vreemd.pk]}, tenant=self.tenant).is_valid())
        leeg = IngepaktForm({}, tenant=self.tenant)
        self.assertFalse(leeg.is_valid())
        self.assertIn("Kies eerst", str(leeg.errors))
