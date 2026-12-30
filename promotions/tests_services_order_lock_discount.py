"""Wijzigen en splitsen van een order met actiekorting (plan, besluit 8).

Klant: niet zelf wijzigen (zelfde grendel en uitleg als bij een cadeau). Backoffice: een
ongewijzigde gekorte regel houdt zijn bevroren korting; een regel die opnieuw geprijsd wordt
verliest zijn kortingsdeel zichtbaar (log), zonder herverdeling. Splitsen: geweigerd.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.models import ActivityLog
from gifts.services.order_policy import GIFT_ORDER_LOCKED
from kassa.services.afhaal_edit import update_pickup_order_lines
from orders.api.order_edit_serializers import OrderLineUpdateSerializer
from orders.models import Order, OrderLine
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_edit import OrderEditNotAllowed, OrderEditService
from orders.services.order_split import _split_refusal
from payments.models import Payment
from pricing.vat import rescale_line_discount
from promotions.models import PromoCode, PromoRedemption
from promotions.services.policy import (
    drop_line_discount,
    freeze_rescaled_discount,
    keeps_frozen_discount,
    order_requires_bitcoin,
    rescaled_line_discount,
    settle_line_discount,
    sync_redemption_discount,
)
from promotions.services.readside import promo_discount_summary
from promotions.tests_services_redemption_discount import RATE, DiscountOpzet


class DiscountOrderEditTests(DiscountOpzet):
    def setUp(self) -> None:
        super().setUp()
        self._code(PromoCode.KIND_EUR, "EURO", discount_amount=Decimal("2.10"))
        self.order = self._bestel(self._prepare("EURO", "mollie"), "mollie")  # 37,40 - 2,10
        self.brood_line = self.order.lines.get(product=self.brood)
        self.koek_line = self.order.lines.get(product=self.koek)

    def _updates(self, **overrides: tuple[int, Decimal]) -> list[dict[str, object]]:
        rows = []
        for name, line in (("brood", self.brood_line), ("koek", self.koek_line)):
            quantity, price = overrides.get(name, (line.quantity, line.unit_price_incl_vat))
            rows.append({"line_id": line.pk, "quantity": quantity, "price": price})
        return rows

    def _fresh(self) -> Order:
        return Order.objects.get(pk=self.order.pk)

    def test_customer_cannot_edit_lines(self) -> None:
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.brood.pk, 5), (self.koek.pk, 2)]
            )
        serializer = OrderLineUpdateSerializer(
            data={"lines": [{"product_id": self.brood.pk, "quantity": 5}]},
            context={"order": self.order, "tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())
        self.assertEqual(str(serializer.errors["non_field_errors"][0]), GIFT_ORDER_LOCKED)
        self.assertEqual(self._fresh().total, Decimal("35.30"))

    def test_split_is_refused(self) -> None:
        self.assertIn("kan (nog) niet worden gesplitst", _split_refusal(self.order) or "")

    @patch("gifts.services.order_policy.order_has_gift", return_value=False)
    def test_discount_lock_holds_without_the_gift_check(self, _gift: MagicMock) -> None:
        """Koude blik 17 nov, 2e ronde, punt 4: ``order_has_promo_discount`` is de grendel.

        Dekt ``order_has_gift`` later alleen nog cadeaus, dan blijven klantwijzigen en
        splitsen van een kortingsorder dicht.
        """
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            OrderEditService().update_order_lines_for_customer(self.order, [(self.brood.pk, 5)])
        serializer = OrderLineUpdateSerializer(
            data={"lines": [{"product_id": self.brood.pk, "quantity": 5}]},
            context={"order": self.order, "tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("kan (nog) niet worden gesplitst", _split_refusal(self.order) or "")
        self.assertEqual(self._fresh().total, Decimal("35.30"))

    def test_unchanged_lines_keep_their_frozen_discount(self) -> None:
        before = {
            line.pk: (line.total_price, line.promo_discount) for line in self.order.lines.all()
        }
        OrderEditService().update_order_lines(self.order, self._updates(), force=True)
        after = {
            line.pk: (line.total_price, line.promo_discount) for line in self.order.lines.all()
        }
        self.assertEqual(before, after)
        self.assertEqual(self._fresh().total, Decimal("35.30"))

    def test_repriced_line_loses_its_share_and_is_logged(self) -> None:
        """Echt herprijzen (andere stukprijs) laat het kortingsdeel vervallen (besluit 12)."""
        koek_share = self.koek_line.promo_discount
        brood_share = self.brood_line.promo_discount
        self.assertGreater(koek_share, 0)
        OrderEditService().update_order_lines(
            self.order, self._updates(koek=(3, Decimal("5.95"))), force=True
        )
        koek = OrderLine.objects.get(pk=self.koek_line.pk)
        self.assertEqual(koek.promo_discount, Decimal("0.00"))
        self.assertEqual(koek.display_total_incl_vat, Decimal("17.85"))
        brood = OrderLine.objects.get(pk=self.brood_line.pk)
        self.assertEqual(brood.promo_discount, brood_share)
        self.assertEqual(self._fresh().total, Decimal("25.00") - brood_share + Decimal("17.85"))
        log = ActivityLog.objects.get(tenant=self.tenant, action="promo_line_discount_dropped")
        self.assertEqual(log.changes["promo_discount"], str(koek_share))
        self.assertEqual(log.changes["order_line_id"], self.koek_line.pk)

    def test_other_quantity_keeps_the_discount_per_piece(self) -> None:
        """Besluit 12 (productowner, 17 nov "1a"): ander aantal, zelfde prijs = korting naar rato."""
        koek_share = self.koek_line.promo_discount  # 2 koeken
        brood_share = self.brood_line.promo_discount
        OrderEditService().update_order_lines(
            self.order, self._updates(koek=(3, Decimal("6.20"))), force=True
        )
        koek = OrderLine.objects.get(pk=self.koek_line.pk)
        expected = rescale_line_discount(koek_share, 2, 3, Decimal("18.60"))
        self.assertEqual(koek.promo_discount, expected)
        self.assertEqual(koek.display_total_incl_vat, Decimal("18.60") - expected)
        self.assertEqual(koek.unit_price_incl_vat, Decimal("6.20"))
        self.assertEqual(
            PromoRedemption.objects.get(order=self.order).discount_incl, brood_share + expected
        )
        self.assertEqual(
            self._fresh().total, Decimal("25.00") - brood_share + Decimal("18.60") - expected
        )
        self.assertFalse(ActivityLog.objects.filter(action="promo_line_discount_dropped").exists())

    def test_adding_a_discounted_product_makes_a_new_line(self) -> None:
        OrderEditService().add_order_line(self.order, self.brood.pk, 1, force=True)
        lines = self.order.lines.filter(product=self.brood).order_by("pk")
        self.assertEqual(lines.count(), 2)
        self.assertEqual(lines[0].promo_discount, self.brood_line.promo_discount)
        self.assertEqual(lines[1].promo_discount, Decimal("0.00"))
        self.assertEqual(lines[1].quantity, 1)


class DroppedDiscountKeepsRedemptionTests(DiscountOpzet):
    """Koude blik 17 nov (5): verzilvering, documenten en de bitcoinplicht volgen de regels."""

    @patch(RATE, return_value=Decimal("89123.45"))
    def setUp(self, _rate: MagicMock) -> None:
        super().setUp()
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        self.order = self._bestel(self._prepare())  # 37,40 - 1,87, bitcoin
        self.brood_line = self.order.lines.get(product=self.brood)
        self.koek_line = self.order.lines.get(product=self.koek)

    def _edit(self, brood: tuple[int, Decimal], koek: tuple[int, Decimal] | None) -> None:
        rows = [{"line_id": self.brood_line.pk, "quantity": brood[0], "price": brood[1]}]
        if koek is not None:
            rows.append({"line_id": self.koek_line.pk, "quantity": koek[0], "price": koek[1]})
        OrderEditService().update_order_lines(self.order, rows, force=True)

    def test_partial_drop_updates_the_redemption_and_documents(self) -> None:
        self.assertTrue(order_requires_bitcoin(self.order))
        brood_share = self.brood_line.promo_discount
        self._edit((2, Decimal("12.50")), (2, Decimal("5.95")))  # koek opnieuw geprijsd
        redemption = PromoRedemption.objects.get(order=self.order)
        self.assertEqual(redemption.discount_incl, brood_share)
        summary = promo_discount_summary(self.order)
        assert summary is not None
        self.assertEqual(summary.amount_incl, brood_share)
        self.assertTrue(order_requires_bitcoin(self.order))

    def test_all_discount_gone_frees_the_order_from_bitcoin(self) -> None:
        self._edit((2, Decimal("11.95")), None)  # koekregel weg, broodregel opnieuw geprijsd
        redemption = PromoRedemption.objects.get(order=self.order)
        self.assertEqual(redemption.discount_incl, Decimal("0.00"))
        self.assertIsNone(redemption.released_at)
        self.assertIsNone(promo_discount_summary(self.order))
        self.assertFalse(order_requires_bitcoin(self.order))

    def test_sync_is_idempotent_and_follows_the_lines(self) -> None:
        sync_redemption_discount(self.order)
        self.assertEqual(
            PromoRedemption.objects.get(order=self.order).discount_incl, Decimal("1.87")
        )
        OrderLine.objects.filter(pk=self.koek_line.pk).update(promo_discount=Decimal("0.00"))
        sync_redemption_discount(self.order)
        sync_redemption_discount(self.order)
        self.assertEqual(
            PromoRedemption.objects.get(order=self.order).discount_incl,
            self.brood_line.promo_discount,
        )


class LineDiscountHelperTests(DiscountOpzet):
    def test_helpers_on_a_line_without_discount(self) -> None:
        order = self._bestel(None, "mollie")
        line = order.lines.first()
        assert line is not None
        self.assertFalse(keeps_frozen_discount(line, line.quantity, line.unit_price_incl_vat))
        drop_line_discount(order, line)
        self.assertFalse(ActivityLog.objects.filter(action="promo_line_discount_dropped").exists())


class CounterQuantityKeepsDiscountTests(DiscountOpzet):
    """Scenario van de productowner (17 nov, "1a"): 2 broden a 5,45, korting 1,87, betaald 9,03."""

    def setUp(self) -> None:
        super().setUp()
        self._code(PromoCode.KIND_EUR, "EURO", discount_amount=Decimal("1.87"))
        self.wit = self._product("Wit", "5.45")

    def _betaald(self, email: str) -> Order:
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.wit.pk, quantity=2)],
            fulfilment_type="pickup",
            payment_method="mollie",
            tenant=self.tenant,
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            promo=self._prepare("EURO", "mollie", email),
        )
        self.assertEqual(order.total, Decimal("9.03"))
        Order.objects.filter(pk=order.pk).update(status="ready_pickup")
        Payment.objects.create(
            order=order,
            method="mollie",
            amount=Decimal("9.03"),
            status="paid",
            paid_at=timezone.now(),
        )
        return Order.objects.get(pk=order.pk)

    def _balie(self, order: Order, quantity: int) -> dict[str, Any]:
        line = order.lines.get()
        return update_pickup_order_lines(
            tenant=self.tenant,
            order_id=order.pk,
            lines=[{"line_id": line.pk, "quantity": quantity}],
            actor=self.user,
        )

    def test_one_more_at_the_counter_costs_one_discounted_bread(self) -> None:
        order = self._betaald("meer@example.com")
        result = self._balie(order, 3)
        self.assertEqual(result["openstaand_saldo"], "4.52")
        self.assertEqual(result["new_total"], "13.55")
        self.assertEqual(PromoRedemption.objects.get(order=order).discount_incl, Decimal("2.80"))

    def test_one_less_at_the_counter_refunds_and_the_sum_closes(self) -> None:
        order = self._betaald("minder@example.com")
        result = self._balie(order, 1)
        self.assertEqual(result["openstaand_saldo"], "0.00")
        terug = Decimal(result["terug_saldo"])
        self.assertIn(terug, (Decimal("4.51"), Decimal("4.52")))
        self.assertEqual(Decimal(result["new_total"]) + terug, Decimal("9.03"))
        self.assertEqual(
            PromoRedemption.objects.get(order=order).discount_incl,
            order.lines.get().promo_discount,
        )


class RescaleHelperTests(DiscountOpzet):
    def test_rescale_settle_and_freeze_on_one_line(self) -> None:
        self._code(PromoCode.KIND_EUR, "EURO", discount_amount=Decimal("2.10"))
        order = self._bestel(self._prepare("EURO", "mollie"), "mollie")
        line = order.lines.get(product=self.koek)  # 2 x 6,20
        share = line.promo_discount
        price = line.unit_price_incl_vat
        self.assertIsNone(rescaled_line_discount(line, 3, price + Decimal("0.10")))
        expected = rescale_line_discount(share, 2, 4, price * 4)
        self.assertEqual(rescaled_line_discount(line, 4, price), expected)
        self.assertEqual(settle_line_discount(order, line, 4, price), expected)
        line.total_price, line.total_tax = Decimal("22.75"), Decimal("2.05")  # 24,80 ongekort
        freeze_rescaled_discount(line, expected)
        self.assertEqual(line.total_price + line.total_tax, Decimal("24.80") - expected)
        self.assertEqual(line.promo_discount, expected)
        freeze_rescaled_discount(line, None)
        self.assertEqual(line.promo_discount, expected)
        self.assertIsNone(settle_line_discount(order, line, 4, price + Decimal("1")))
        self.assertEqual(line.promo_discount, Decimal("0.00"))
        self.assertTrue(ActivityLog.objects.filter(action="promo_line_discount_dropped").exists())
