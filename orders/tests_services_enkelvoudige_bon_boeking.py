"""Dagomzet met een ingewisselde enkelvoudige cadeaubon (ijsbon op 9%).

De bon was bij de verkoop al omzet met btw. Bij het inwisselen gaat het bondeel van de omzet van
9% af en is het geen ontvangst; de dag sluit op de overige betalingen.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.constants import GIFT_VOUCHER_METHOD
from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.enkelvoudige_bon_boeking import (
    alleen_met_bon_betaald,
    met_bontarief,
    trek_bondeel_af,
    trek_bondelen_af,
)
from payments.models import Payment
from products.models import Product, ProductCategory
from vouchers.models import GiftVoucherMutation
from vouchers.tests_hulp import maak_bon

D = Decimal
NEGEN = D("0.0900")


class _BonOrderBasis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="IJssalon", type="shop"
        )
        self.ijs = ProductCategory.objects.create(
            tenant=self.tenant, name="IJs", ledger_category="8010-ijs"
        )
        self.taart = ProductCategory.objects.create(
            tenant=self.tenant, name="Taart", ledger_category="8020-taart"
        )
        self.target_date = date(2026, 3, 15)
        dag = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=dag,
            completed_at=dag,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=D("30.00"),
            total_tax=D("2.48"),
            payment_method="cod",
        )
        self._regel(self.ijs, "27.52", "2.48")
        self.bon = maak_bon(self.tenant, "7K2M-9XQP-4HTD", "40.00", vat_rate=NEGEN)

    def _regel(self, categorie: ProductCategory, excl: str, btw: str) -> OrderLine:
        product = Product.objects.create(
            tenant=self.tenant, name=categorie.name, is_active=True, vat_category=self.vat_laag
        )
        product.categories.add(categorie)
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=D(excl),
            unit_price_incl=D(excl) + D(btw),
            total_price=D(excl),
            total_tax=D(btw),
            tax_rate=NEGEN,
        )

    def _ijsbon(self, bedrag: str) -> None:
        payment = Payment.objects.create(
            order=self.order, amount=D(bedrag), status="paid", method=GIFT_VOUCHER_METHOD
        )
        GiftVoucherMutation.objects.create(
            tenant=self.tenant,
            voucher=self.bon,
            kind=GiftVoucherMutation.Kind.REDEEM,
            amount=D(bedrag),
            order=self.order,
            payment=payment,
        )


class EnkelvoudigeBonDagomzetTests(_BonOrderBasis):
    def test_deels_ijsbon_deels_pin_telt_alleen_de_pin_als_omzet(self) -> None:
        self._ijsbon("25.00")
        Payment.objects.create(order=self.order, amount=D("5.00"), status="paid", method="pin")

        (row,) = generate_daily_revenue(self.tenant, self.target_date)
        split = {b["method"]: D(b["amount"]) for b in row.payment_breakdown}
        self.assertEqual(split, {"pin": D("5.00")})
        # Btw van de bestelling (2,48 over € 30) min die van het bondeel (2,06 over € 25): 0,42.
        # Samen met de 2,06 bij de bonverkoop is dat precies de btw van wat er geleverd is.
        self.assertEqual(
            (row.total_excl_vat, row.total_vat, row.total_incl_vat),
            (D("4.58"), D("0.42"), D("5.00")),
        )
        self.assertEqual(row.lines_excl_vat, D("27.52"))  # de regelsom blijft de regelsom

    def test_helemaal_met_de_ijsbon_is_geen_omzet_en_geen_ontvangst(self) -> None:
        self._ijsbon("30.00")
        Order.objects.filter(pk=self.order.pk).update(payment_method=GIFT_VOUCHER_METHOD)

        (row,) = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(row.payment_breakdown, [])
        self.assertEqual((row.total_excl_vat, row.total_vat), (D("0.00"), D("0.00")))

    def test_gewone_bon_blijft_een_betaling_op_de_bonrekening(self) -> None:
        Payment.objects.create(
            order=self.order, amount=D("25.00"), status="paid", method=GIFT_VOUCHER_METHOD
        )
        Payment.objects.create(order=self.order, amount=D("5.00"), status="paid", method="pin")

        (row,) = generate_daily_revenue(self.tenant, self.target_date)
        split = {b["method"]: D(b["amount"]) for b in row.payment_breakdown}
        self.assertEqual(split, {"cadeaubon": D("25.00"), "pin": D("5.00")})
        self.assertEqual(row.total_incl_vat, D("30.00"))

    def test_bondeel_gaat_eerst_van_de_grootste_regel_en_geen_categorie_wordt_negatief(
        self,
    ) -> None:
        self._regel(self.taart, "9.17", "0.83")  # € 10 incl.
        Order.objects.filter(pk=self.order.pk).update(total=D("40.00"), total_tax=D("3.31"))
        self._ijsbon("35.00")
        Payment.objects.create(order=self.order, amount=D("5.00"), status="paid", method="pin")

        (row,) = generate_daily_revenue(self.tenant, self.target_date)
        per_cat = {
            c["ledger_category"]: D(c["excl_vat"]) + D(c["tax"]) for c in row.category_breakdown
        }
        self.assertEqual(per_cat, {"8010-ijs": D("0.00"), "8020-taart": D("5.00")})
        self.assertEqual(row.total_incl_vat, D("5.00"))

    def test_bondeel_groter_dan_de_regels_trekt_het_passende_deel_af_en_meldt(self) -> None:
        regels = list(self.order.lines.all())
        cat = {"excl_vat": D("27.52"), "tax": D("2.48"), "base_by_rate": {"0.0900": D("27.52")}}
        with self.assertLogs("orders.services.enkelvoudige_bon_boeking", "ERROR") as logs:
            sleutel, grondslag, btw = trek_bondeel_af(
                regels, D("30.01"), NEGEN, {"8010-ijs": cat}, {id(regels[0]): "8010-ijs"}
            )
        self.assertEqual((sleutel, grondslag + btw), ("0.0900", D("30.00")))
        self.assertEqual((cat["excl_vat"], cat["tax"]), (D("0.00"), D("0.00")))
        self.assertIn("0.01 te veel", logs.output[0])

    def test_geen_regels_van_het_tarief_meldt_en_stopt_de_dagomzet_niet(self) -> None:
        self.order.lines.all().delete()
        koffie = ProductCategory.objects.create(
            tenant=self.tenant, name="Koffie", ledger_category="8100-koffie"
        )
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", is_active=True, vat_category=self.vat_laag
        )
        product.categories.add(koffie)
        OrderLine.objects.create(
            order=self.order, product=product, quantity=1, unit_price=D("16.53"),
            unit_price_incl=D("20.00"), total_price=D("16.53"), total_tax=D("3.47"),
            tax_rate=D("0.2100"),
        )  # fmt: skip
        self._ijsbon("15.00")
        Payment.objects.create(order=self.order, amount=D("5.00"), status="paid", method="pin")

        with self.assertLogs("orders.services.enkelvoudige_bon_boeking", "ERROR"):
            (row,) = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(row.total_incl_vat, D("20.00"))

    def test_twee_bonnen_op_een_bestelling_trekken_niet_van_dezelfde_regel(self) -> None:
        self._regel(self.taart, "9.17", "0.83")  # € 10 incl.
        Order.objects.filter(pk=self.order.pk).update(total=D("40.00"), total_tax=D("3.31"))
        tweede = maak_bon(self.tenant, "ABCD-EFGH-JKLM", "40.00", vat_rate=NEGEN)
        self._ijsbon("25.00")
        payment = Payment.objects.create(
            order=self.order, amount=D("12.00"), status="paid", method=GIFT_VOUCHER_METHOD
        )
        GiftVoucherMutation.objects.create(
            tenant=self.tenant, voucher=tweede, kind=GiftVoucherMutation.Kind.REDEEM,
            amount=D("12.00"), order=self.order, payment=payment,
        )  # fmt: skip
        Payment.objects.create(order=self.order, amount=D("3.00"), status="paid", method="pin")

        (row,) = generate_daily_revenue(self.tenant, self.target_date)
        per_cat = {
            c["ledger_category"]: D(c["excl_vat"]) + D(c["tax"]) for c in row.category_breakdown
        }
        self.assertEqual(per_cat, {"8010-ijs": D("0.00"), "8020-taart": D("3.00")})
        self.assertEqual(row.total_incl_vat, D("3.00"))

    def test_verlagen_onder_het_bondeel_wordt_geweigerd(self) -> None:
        from orders.services.order_edit import OrderEditNotAllowed, OrderEditService

        Order.objects.filter(pk=self.order.pk).update(status="processing", completed_at=None)
        self.order.refresh_from_db()
        self.tenant.gift_vouchers_in_use = True
        self.tenant.save(update_fields=["gift_vouchers_in_use"])
        self._ijsbon("25.00")
        regel = self.order.lines.get()
        with self.assertRaises(OrderEditNotAllowed) as ctx:
            OrderEditService().update_order_lines(
                self.order, [{"line_id": regel.pk, "quantity": 1, "price": D("10.00")}]
            )
        self.assertIn("minstens € 25,00", str(ctx.exception))
        regel.refresh_from_db()
        self.assertEqual(
            (regel.total_price or D(0)) + (regel.total_tax or D(0)), D("30.00")
        )  # teruggedraaid

    def test_verlagen_tot_het_bondeel_mag(self) -> None:
        from orders.services.order_edit import OrderEditService

        Order.objects.filter(pk=self.order.pk).update(status="processing", completed_at=None)
        self.order.refresh_from_db()
        self.tenant.gift_vouchers_in_use = True
        self.tenant.save(update_fields=["gift_vouchers_in_use"])
        self._ijsbon("25.00")
        regel = self.order.lines.get()
        OrderEditService().update_order_lines(
            self.order, [{"line_id": regel.pk, "quantity": 1, "price": D("25.00")}]
        )

    def test_met_bontarief_zet_het_tarief_alleen_op_een_enkelvoudige_bonbetaling(self) -> None:
        self._ijsbon("25.00")
        Payment.objects.create(order=self.order, amount=D("5.00"), status="paid", method="pin")
        tarieven = {
            p.method: p.bon_tarief  # type: ignore[attr-defined]
            for p in met_bontarief(Payment.objects.filter(order=self.order))
        }
        self.assertEqual(tarieven, {GIFT_VOUCHER_METHOD: NEGEN, "pin": None})

    def test_trek_bondelen_af_werkt_de_tarieven_bij(self) -> None:
        regels = list(self.order.lines.all())
        cat = {"excl_vat": D("27.52"), "tax": D("2.48"), "base_by_rate": {"0.0900": D("27.52")}}
        grondslag = {"0.0900": D("27.52")}
        btw = {"0.0900": D("2.48")}
        uit = trek_bondelen_af(
            regels,
            [(NEGEN, D("10.90"))],
            {"8010-ijs": cat},
            {id(regels[0]): "8010-ijs"},
            (grondslag, btw),
        )
        self.assertEqual(uit, (D("10.00"), D("0.90")))
        self.assertEqual((grondslag["0.0900"], btw["0.0900"]), (D("17.52"), D("1.58")))
        self.assertEqual((cat["excl_vat"], cat["tax"]), (D("17.52"), D("1.58")))

    def test_alleen_met_bon_betaald(self) -> None:
        bonnen = {self.order.pk: [(NEGEN, D("30.00"))]}
        self.assertTrue(alleen_met_bon_betaald(self.order.pk, bonnen, D("0.00")))
        self.assertFalse(alleen_met_bon_betaald(self.order.pk, bonnen, D("0.01")))
        self.assertFalse(alleen_met_bon_betaald(self.order.pk, {}, D("0.00")))


class BonCorrectieNaVastliggendeDagomzetTests(_BonOrderBasis):
    """Regels erbij of eraf op een bonorder waarvan de dagomzet al geboekt is.

    De bon zit al in de oorspronkelijke dagomzet; de correctie boekt alleen de verandering
    van de regels en trekt de bon niet nog eens af (koude blik hertest 16 dec 2026).
    """

    def _geboekt(self) -> None:
        # Online betaald (Mollie), aan de balie deels met de ijsbon; daarna geboekt en gesynct.
        Payment.objects.create(order=self.order, amount=D("20.00"), status="paid", method="ideal")
        self._ijsbon("10.00")
        (row,) = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual({b["method"]: D(b["amount"]) for b in row.payment_breakdown}, {
            "mollie": D("20.00"),
        })  # fmt: skip
        DailyRevenue.objects.filter(pk=row.pk).update(accounting_sync_status="synced")

    def _ijs_erbij(self, excl: str, btw: str) -> DailyRevenue | None:
        from orders.services.daily_revenue_correction import (
            handle_order_lines_added_for_daily_revenue,
        )

        nieuw = self._regel(self.ijs, excl, btw)
        incl = D(excl) + D(btw)
        Order.objects.filter(pk=self.order.pk).update(total=D("30.00") + incl)
        Payment.objects.create(order=self.order, amount=incl, status="paid", method="pin")
        return handle_order_lines_added_for_daily_revenue(
            Order.objects.get(pk=self.order.pk), [nieuw]
        )

    def _assert_correctie(
        self, corr: DailyRevenue | None, incl: str, betaling: dict[str, str]
    ) -> None:
        self.assertIsNotNone(corr)
        assert corr is not None
        self.assertEqual(corr.total_incl_vat, D(incl))
        self.assertEqual(
            {b["method"]: D(b["amount"]) for b in corr.payment_breakdown},
            {k: D(v) for k, v in betaling.items()},
        )
        per_cat = {
            c["ledger_category"]: D(c["excl_vat"]) + D(c["tax"]) for c in corr.category_breakdown
        }
        self.assertEqual(per_cat, {"8010-ijs": D(incl)})

    def test_regel_erbij_kleiner_dan_de_bon_boekt_de_bijbetaling(self) -> None:
        self._geboekt()
        corr = self._ijs_erbij("4.59", "0.41")  # ijs 5,00 erbij, 5,00 gepind
        self._assert_correctie(corr, "5.00", {"pin": "5.00"})

    def test_regel_erbij_groter_dan_de_bon_boekt_de_bijbetaling(self) -> None:
        self._geboekt()
        corr = self._ijs_erbij("13.76", "1.24")  # ijs 15,00 erbij, 15,00 gepind
        self._assert_correctie(corr, "15.00", {"pin": "15.00"})

    def test_verlagen_boekt_het_verschil_zonder_bonmelding(self) -> None:
        from orders.services.daily_revenue_correction import (
            handle_order_lines_changed_for_daily_revenue,
        )

        self._geboekt()
        regel = self.order.lines.get()
        OrderLine.objects.filter(pk=regel.pk).update(
            unit_price=D("22.94"), unit_price_incl=D("25.00"),
            total_price=D("22.94"), total_tax=D("2.06"),
        )  # fmt: skip
        Order.objects.filter(pk=self.order.pk).update(total=D("25.00"), total_tax=D("2.06"))
        delta = OrderLine(
            order=self.order, product=regel.product, quantity=1, unit_price=D("-4.58"),
            unit_price_incl=D("-5.00"), total_price=D("-4.58"), total_tax=D("-0.42"),
            tax_rate=NEGEN,
        )  # fmt: skip
        with self.assertNoLogs("orders.services.enkelvoudige_bon_boeking", "ERROR"):
            corr = handle_order_lines_changed_for_daily_revenue(
                Order.objects.get(pk=self.order.pk), [delta]
            )
        assert corr is not None
        self.assertEqual(corr.total_incl_vat, D("-5.00"))
        self.assertEqual(sum((D(b["amount"]) for b in corr.payment_breakdown), D("0")), D("-5.00"))
