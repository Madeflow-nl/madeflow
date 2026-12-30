"""Tests voor de single-source marker-setter (set_kassa_settle_marker).

Bewaakt het fundament van de afhaal-pin settle-fix: elke wissel van
``kassa_settle_on_payment`` loopt door één helper die zet EN logt, geen pad kan de
flag nog stil muteren, en de setter raakt alleen het meegegeven order-object.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.kassa_settle_marker import set_kassa_settle_marker

_LOGGER = "orders.services.kassa_settle_marker"


class SetKassaSettleMarkerTests(MadeFlowTestCase):
    """Tests voor set_kassa_settle_marker()."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal("12.50"),
            kassa_settle_on_payment=False,
        )

    def test_zet_de_marker_en_logt_de_wissel(self) -> None:
        """False -> True: waarde in DB om, changed True, structured log met old/new."""
        with self.assertLogs(_LOGGER, level="INFO") as cm:
            changed = set_kassa_settle_marker(
                self.order,
                True,
                via="kassa_pickup_pin_start",
                reason="Pinbetaling gestart tegen afhaal-order",
                actor=self.user,
            )

        self.assertTrue(changed)
        self.order.refresh_from_db()
        self.assertTrue(self.order.kassa_settle_on_payment)

        self.assertEqual(len(cm.records), 1)
        record = cm.records[0]
        self.assertEqual(record.getMessage(), "kassa_settle_marker_changed")
        # De velden komen via de structured logger als ``extra`` op de record binnen;
        # __dict__-lezing houdt mypy tevreden (LogRecord kent ze niet statisch).
        fields = record.__dict__
        self.assertEqual(fields["old"], False)
        self.assertEqual(fields["new"], True)
        self.assertEqual(fields["via"], "kassa_pickup_pin_start")
        self.assertEqual(fields["reason"], "Pinbetaling gestart tegen afhaal-order")
        self.assertEqual(fields["order_number"], self.order.order_number)
        self.assertEqual(fields["actor"], str(self.user))

    def test_gelijke_waarde_schrijft_wel_maar_logt_geen_wissel(self) -> None:
        """Idempotent in de log: False -> False zwijgt, changed False, save loopt wel."""
        with self.assertNoLogs(_LOGGER, level="INFO"):
            changed = set_kassa_settle_marker(
                self.order,
                False,
                via="kassa_pickup_qr_cancel",
                reason="Afhaal-QR afgebroken door kassier",
            )

        self.assertFalse(changed)
        self.order.refresh_from_db()
        self.assertFalse(self.order.kassa_settle_on_payment)

    def test_extra_update_fields_worden_in_dezelfde_save_meegeschreven(self) -> None:
        """Een extra veld dat de caller op het object zette, persisteert mee."""
        self.order.receipt_email = "bon@voorbeeld.nl"
        set_kassa_settle_marker(
            self.order,
            True,
            via="kassa_pickup_qr_start",
            reason="QR-betaling gestart tegen afhaal-order",
            extra_update_fields=["receipt_email"],
        )

        self.order.refresh_from_db()
        self.assertTrue(self.order.kassa_settle_on_payment)
        self.assertEqual(self.order.receipt_email, "bon@voorbeeld.nl")

    def test_muteert_alleen_het_meegegeven_object_geen_extra_query(self) -> None:
        """Setter doet zelf geen query/scoping: exact 1 UPDATE, andere order onaangeroerd."""
        other = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal("9.00"),
            kassa_settle_on_payment=False,
        )

        with self.assertNumQueries(1):
            set_kassa_settle_marker(
                self.order,
                True,
                via="kassa_pickup_pin_start",
                reason="Pinbetaling gestart tegen afhaal-order",
            )

        other.refresh_from_db()
        self.assertFalse(other.kassa_settle_on_payment)
