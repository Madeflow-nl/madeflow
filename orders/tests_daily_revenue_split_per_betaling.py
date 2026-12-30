"""Tests: de dagomzet verdeelt een bestelling per betaling, niet per bestelling (COMMIT_22a).

Gemengd betalen (deel online, rest aan de balie; straks deel cadeaubon, rest pin) zette
de hele bestelling op een betaalwijze. Nu krijgt elke betaalwijze het bedrag van zijn
betalingen. De laatste betaling gaat voor; de oudste vangt het verschil met het
regeltotaal op (centen, te veel of te weinig betaald), zodat de split altijd exact sluit
op het totaal. Een bestelling met een betaalwijze boekt precies als voorheen.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.daily_revenue import _verdeel_over_betalingen, generate_daily_revenue
from payments.models import Payment
from products.models import Product

D = Decimal


class VerdeelTests(SimpleTestCase):
    def test_een_betaalwijze_krijgt_alles(self) -> None:
        self.assertEqual(
            _verdeel_over_betalingen(D("7.63"), [("mollie", D("3")), ("mollie", D("4"))]),
            {"mollie": D("7.63")},
        )

    def test_gemengd_krijgt_elk_zijn_bedrag(self) -> None:
        self.assertEqual(
            _verdeel_over_betalingen(D("30.00"), [("cadeaubon", D("25.00")), ("pin", D("5.00"))]),
            {"pin": D("5.00"), "cadeaubon": D("25.00")},
        )

    def test_oudste_vangt_het_centverschil_op(self) -> None:
        self.assertEqual(
            _verdeel_over_betalingen(D("30.00"), [("mollie", D("20.00")), ("contant", D("10.01"))]),
            {"contant": D("10.01"), "mollie": D("19.99")},
        )

    def test_laatste_betaling_dekt_eerst_een_toevoeging(self) -> None:
        """Correctie op toegevoegde regels: de bijbetaling betaalt de toevoeging."""
        self.assertEqual(
            _verdeel_over_betalingen(D("5.00"), [("mollie", D("20.00")), ("contant", D("5.00"))]),
            {"contant": D("5.00")},
        )

    def test_nooit_negatief_bij_te_veel_betaald(self) -> None:
        verdeling = _verdeel_over_betalingen(
            D("10.00"), [("mollie", D("10.00")), ("contant", D("12.00"))]
        )
        self.assertEqual(verdeling, {"contant": D("10.00")})

    def test_negatief_totaal_gaat_geheel_naar_de_laatste(self) -> None:
        self.assertEqual(
            _verdeel_over_betalingen(D("-4.00"), [("mollie", D("10.00")), ("pin", D("2.00"))]),
            {"pin": D("-4.00")},
        )


class DagomzetSplitPerBetalingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Centrum", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Volkoren", is_active=True, vat_category=self.vat_laag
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
            total=D("7.63"),
            total_tax=D("0.63"),
            payment_method="cod",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=D("3.50"),
            total_price=D("7.00"),
            total_tax=D("0.63"),
            tax_rate=D("0.0900"),
        )

    def _split(self) -> dict[str, Decimal]:
        results = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(len(results), 1)
        split = {b["method"]: D(b["amount"]) for b in results[0].payment_breakdown}
        self.assertEqual(sum(split.values(), D("0")), results[0].total_incl_vat)
        return split

    def test_online_aanbetaling_en_contant_aan_de_balie(self) -> None:
        """Het geval bij een bakkerij (jun-sep 2026): de online aanbetaling landde op de kas."""
        Payment.objects.create(order=self.order, amount=D("3.00"), status="paid", method="ideal")
        Payment.objects.create(order=self.order, amount=D("4.63"), status="paid", method="contant")

        self.assertEqual(self._split(), {"mollie": D("3.00"), "contant": D("4.63")})

    def test_een_betaalwijze_boekt_als_voorheen(self) -> None:
        Payment.objects.create(order=self.order, amount=D("7.00"), status="paid", method="ideal")

        self.assertEqual(self._split(), {"mollie": D("7.63")})
