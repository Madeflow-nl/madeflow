"""Een bijbetaling op een bestelling die al in de dagomzet staat: de verdeling schuift mee."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.tests_afhaal import _make_pickup_order
from orders.models import DailyRevenue, Order
from orders.services.bijbetaling_boeking import boek_bijbetaling, verschuiving_door
from orders.services.daily_revenue import generate_daily_revenue
from payments.models import Payment


class BijbetalingBoekingTests(MadeFlowTestCase):
    def _online_betaald_in_de_dagomzet(self, status: str) -> tuple[Order, DailyRevenue]:
        order = _make_pickup_order(self.tenant, self.customer, total="20.00", paid=True)
        dag = date(2026, 11, 2)  # een eerdere, al geboekte dag; vast, niet uit de klok
        rij = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=dag,
            total_incl_vat=Decimal("20.00"),
            payment_breakdown=[{"method": "mollie", "amount": "20.00"}],
            accounting_sync_status=status,
        )
        order.daily_revenue = rij
        order.total = Decimal("25.00")  # aan de balie kwam er 5 bij
        order.save(update_fields=["daily_revenue", "total"])
        return order, rij

    def test_contant_bijbetaald_na_een_geboekte_dag_schuift_van_mollie_naar_de_kas(self) -> None:
        order, rij = self._online_betaald_in_de_dagomzet("synced")
        contant = Payment.objects.create(
            order=order, method="contant", amount=Decimal("5.00"), status="paid"
        )

        self.assertEqual(
            verschuiving_door(order, contant),
            {"contant": Decimal("5.00"), "mollie": Decimal("-5.00")},
        )
        schuif = boek_bijbetaling(order, contant)
        assert schuif is not None
        self.assertEqual(schuif.total_incl_vat, 0)
        self.assertEqual(
            {p["method"]: Decimal(p["amount"]) for p in schuif.payment_breakdown},
            {"contant": Decimal("5.00"), "mollie": Decimal("-5.00")},
        )

    def test_nog_niet_geboekt_herberekent_de_dag_zelf(self) -> None:
        order, rij = self._online_betaald_in_de_dagomzet("pending")
        contant = Payment.objects.create(
            order=order, method="contant", amount=Decimal("5.00"), status="paid"
        )

        self.assertIsNone(boek_bijbetaling(order, contant))
        self.assertEqual(DailyRevenue.objects.filter(is_correction=True).count(), 0)

    def test_eerste_betaling_of_buiten_de_dagomzet_doet_niets(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer, total="10.00")
        eerste = Payment.objects.create(
            order=order, method="contant", amount=Decimal("10.00"), status="paid"
        )

        self.assertIsNone(boek_bijbetaling(order, eerste))
        generate_daily_revenue(self.tenant, timezone.localdate())
        self.assertEqual(verschuiving_door(order, eerste), {})
