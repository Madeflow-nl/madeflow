"""Reserveer direct: betaald via de Mollie-webhook, maar ligt het brood er nog?"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from orders.models import Order, OrderLine
from payments.models import Payment
from payments.services import PaymentService
from production.models import OnlineReservering, ReserveringUitkomst
from production.services.reservering_betaald import REDEN_OP, verwerk_betaalde_reservering
from production.tests.test_services_reserveer_vandaag import NU, ReserveerOpzet


@override_settings(MOLLIE_API_KEY="test_mock_key")
class ReserveringBetaaldTests(ReserveerOpzet):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])

    def _reservering(self, aantal: int = 1) -> Order:
        order: Order = self._reserveer({self.brood.pk: aantal}).order
        Payment.objects.create(
            order=order, mollie_payment_id=f"tr_{order.pk}", amount=order.total, status="pending"
        )
        return order

    def _betaal(self, order: Order) -> mock.MagicMock:
        with (
            mock.patch("payments.services.MollieClient") as client,
            mock.patch("payments.services.PaymentService.create_refund") as refund,
            mock.patch("production.services.reservering_betaald.timezone.now", return_value=NU),
        ):
            mollie = mock.MagicMock(id=f"tr_{order.pk}", status="paid", method="ideal")
            client.return_value.payments.get.return_value = mollie
            PaymentService(tenant=self.tenant).process_webhook(f"tr_{order.pk}")
        order.refresh_from_db()
        return refund

    def _toonbank_verkoopt(self, aantal: int) -> None:
        verkoop = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="counter",
            order_date=NU,
            total=Decimal("5.50"),
            production_date=NU.date(),
            pickup_date=NU.date(),
        )
        OrderLine.objects.create(
            order=verkoop,
            product=self.brood,
            quantity=aantal,
            unit_price=Decimal("5.50"),
            total_price=Decimal("5.50"),
            total_tax=Decimal("0.45"),
        )

    def test_betaald_binnen_de_vastlegging_wordt_actief(self) -> None:
        order = self._reservering()
        refund = self._betaal(order)
        self.assertEqual(order.status, "processing")
        self.assertEqual(order.online_reservering.uitkomst, ReserveringUitkomst.BETAALD)
        refund.assert_not_called()

    def test_betaald_na_de_vastlegging_met_brood_er_nog_wordt_actief(self) -> None:
        order = self._reservering()
        OnlineReservering.objects.filter(order=order).update(vast_tot=NU - timedelta(minutes=1))
        self._betaal(order)
        self.assertEqual(order.status, "processing")

    def test_laatste_brood_aan_de_toonbank_verkocht_geeft_geld_terug(self) -> None:
        order = self._reservering(aantal=2)  # beide broden vastgelegd
        self._toonbank_verkoopt(1)  # 'Toch verkopen' aan de toonbank
        refund = self._betaal(order)
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(order.cancellation_reason, REDEN_OP)
        self.assertEqual(order.online_reservering.uitkomst, ReserveringUitkomst.TERUGBETAALD)
        refund.assert_called_once()
        self.assertFalse(order.status_logs.filter(new_status="processing").exists())

    def test_dubbele_webhook_doet_maar_een_keer_iets(self) -> None:
        order = self._reservering(aantal=2)
        self._toonbank_verkoopt(1)
        self._betaal(order)
        tweede = self._betaal(order)
        tweede.assert_not_called()

    def test_gewone_order_zonder_reservering_ongewijzigd(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=NU.date(),
        )
        Payment.objects.create(
            order=order, mollie_payment_id=f"tr_{order.pk}", amount=order.total, status="pending"
        )
        self._betaal(order)
        self.assertEqual(order.status, "processing")

    def test_direct_aangeroepen_zonder_reservering_mag_door(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=NU.date(),
        )
        self.assertTrue(verwerk_betaalde_reservering(order, nu=NU))
