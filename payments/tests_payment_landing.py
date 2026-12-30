"""Wat er met de bestelling gebeurt bij betaald of dood (ADR-0020, regel 7).

De functies zijn verplaatst uit ``process_webhook``; toonbank, afhaal en tafel worden via dat
pad al gedekt (``kassa/tests_pin_terminal``, ``tests_services_afhaal_pin``,
``tests_services_tafel_betalen``). Hier staan de functies zelf, los van een aanbieder.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from orders.services.order_status import OrderStatusService
from payments.models import Payment
from payments.payment_landing import land_dead_on_order, land_paid_on_order

_ALERT = "payments.services.AlertService.create_payment_without_activation_alert"


class _Fixture(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.service = OrderStatusService()

    def _order(self, status: str = "pending") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-09-10",
            status=status,
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def _payment(self, order: Order, **extra: Any) -> Payment:
        velden: dict[str, Any] = {"order": order, "amount": Decimal("12.50"), "status": "paid"}
        velden.update(extra)
        return Payment.objects.create(**velden)


class LandPaidOnOrderTests(_Fixture):
    def test_wachtende_bestelling_wordt_actief(self) -> None:
        order = self._order("pending")

        land_paid_on_order(self.service, order, self._payment(order))

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_al_actieve_bestelling_blijft_staan(self) -> None:
        for status in ("processing", "ready_pickup", "completed"):
            with self.subTest(status=status):
                order = self._order(status)

                with patch(_ALERT) as alert:
                    land_paid_on_order(self.service, order, self._payment(order))

                order.refresh_from_db()
                self.assertEqual(order.status, status)
                alert.assert_not_called()

    def test_betaald_op_een_geannuleerde_bestelling_meldt_geld_zonder_bestelling(self) -> None:
        order = self._order("cancelled")

        with patch(_ALERT) as alert:
            land_paid_on_order(self.service, order, self._payment(order))

        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        alert.assert_called_once()

    def test_te_weinig_betaald_blijft_wachten_en_meldt(self) -> None:
        # Oude betaallink na een ophoging: EUR 5,00 betaald op een order van EUR 12,50.
        order = self._order("pending")

        with patch(_ALERT) as alert:
            land_paid_on_order(self.service, order, self._payment(order, amount=Decimal("5.00")))

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        alert.assert_called_once()

    def test_klein_verschil_onder_de_grens_wordt_actief(self) -> None:
        order = self._order("pending")

        land_paid_on_order(self.service, order, self._payment(order, amount=Decimal("10.00")))

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_reservering_die_niet_meer_kan_houdt_de_activatie_tegen(self) -> None:
        order = self._order("pending")

        with patch(
            "production.services.reservering_betaald.verwerk_betaalde_reservering",
            return_value=False,
        ):
            land_paid_on_order(self.service, order, self._payment(order))

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_afgeronde_kassa_afhaal_slaat_de_gewone_activatie_over(self) -> None:
        order = self._order("ready_pickup")

        with (
            patch(
                "orders.services.order_creation_flow.finalize_kassa_pickup_after_payment",
                return_value=True,
            ),
            patch("payments.services._activate_paid_order") as activeer,
        ):
            land_paid_on_order(self.service, order, self._payment(order))

        activeer.assert_not_called()


class LandDeadOnOrderTests(_Fixture):
    def test_wachtende_bestelling_gaat_naar_mislukt_met_tijdstempel(self) -> None:
        order = self._order("pending")

        land_dead_on_order(self.service, order, self._payment(order, status="failed"))

        order.refresh_from_db()
        self.assertEqual(order.status, "failed")
        self.assertIsNotNone(order.payment_failed_at)

    def test_tijdstempel_wordt_maar_een_keer_gezet(self) -> None:
        order = self._order("pending")
        land_dead_on_order(self.service, order, self._payment(order, status="failed"))
        order.refresh_from_db()
        eerste = order.payment_failed_at

        land_dead_on_order(self.service, order, self._payment(order, status="expired"))

        order.refresh_from_db()
        self.assertEqual(order.payment_failed_at, eerste)

    def test_lopende_bestelling_blijft_staan_als_de_overgang_niet_bestaat(self) -> None:
        """Een tafel of een klaarstaande afhaalbestelling kan niet naar mislukt."""
        for status in ("processing", "ready_pickup"):
            with self.subTest(status=status):
                order = self._order(status)

                with self.assertLogs("payments.payment_landing", level="WARNING") as logs:
                    land_dead_on_order(self.service, order, self._payment(order, status="expired"))

                order.refresh_from_db()
                self.assertEqual(order.status, status)
                self.assertIn("order_transition_failed", "\n".join(logs.output))
