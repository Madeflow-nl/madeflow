"""Tests: pin via de eigen terminal (CCV of Pin Vandaag) is een eigen boekgroep "ccv".

De kassa zet bij zo'n pinverkoop ``order.payment_method = "ccv"`` (ADR-0020) en de
betaling is ``method = "pointofsale"`` met ``pos_provider`` "ccv" of "pinvandaag". Dat
geld komt niet via de Mollie-uitbetaling binnen, dus het hoort niet in de groep "mollie".
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from payments.models import Payment
from payments.services_terminal import POS_METHOD
from products.models import Product


class DagomzetCcvGroepTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="IJssalon", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Bolletje", is_active=True, vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)
        self.dag = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))

    def _order(self, payment_method: str, *, completed: bool = True) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed" if completed else "processing",
            order_date=self.dag,
            completed_at=self.dag if completed else None,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method=payment_method,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _pin(self, order: Order, provider: str, reference: str) -> None:
        Payment.objects.create(
            order=order,
            amount=Decimal("7.63"),
            status="paid",
            method=POS_METHOD,
            pos_provider=provider,
            pos_reference=reference,
        )

    def _split(self) -> dict[str, Decimal]:
        results = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(len(results), 1)
        return {b["method"]: Decimal(b["amount"]) for b in results[0].payment_breakdown}

    def test_ccv_pinverkoop_telt_mee_als_groep_ccv(self) -> None:
        self._pin(self._order("ccv"), "ccv", "ccv-1")

        self.assertEqual(self._split(), {"ccv": Decimal("7.63")})

    def test_pin_vandaag_telt_ook_als_groep_ccv(self) -> None:
        self._pin(self._order("ccv"), "pinvandaag", "pv-1")

        self.assertEqual(self._split(), {"ccv": Decimal("7.63")})

    def test_dag_met_contant_ccv_en_online_geeft_drie_groepen(self) -> None:
        self._order("contant")
        self._pin(self._order("ccv"), "ccv", "ccv-2")
        online = self._order("mollie", completed=False)
        Payment.objects.create(order=online, amount=Decimal("7.63"), status="paid", method="ideal")

        self.assertEqual(
            self._split(),
            {"contant": Decimal("7.63"), "ccv": Decimal("7.63"), "mollie": Decimal("7.63")},
        )

    def test_mollie_terminal_blijft_mollie(self) -> None:
        """Een pin op de Mollie-terminal (geen ``pos_provider``) komt via Mollie binnen."""
        order = self._order("cod")
        Payment.objects.create(
            order=order, amount=Decimal("7.63"), status="paid", method=POS_METHOD
        )

        self.assertEqual(self._split(), {"mollie": Decimal("7.63")})

    def test_ccv_pin_op_een_cod_bestelling_is_ccv(self) -> None:
        """Afrekenen bij afhalen, aan de balie gepind op de CCV-terminal: geld via CCV."""
        self._pin(self._order("cod"), "ccv", "ccv-3")

        self.assertEqual(self._split(), {"ccv": Decimal("7.63")})
