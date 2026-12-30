"""Toestemmingsbewijs voor incasso (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_04).

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import date, datetime

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from recurring_orders.services.consent import (
    DIRECT_DEBIT_CONSENT_TEXT,
    build_consent_snapshot,
    consent_text_for,
)


class ConsentTextTests(MadeFlowTestCase):
    """Eén zin, met de naam van de bakkerij erin."""

    def test_tekst_noemt_de_bakkerij(self) -> None:
        tekst = consent_text_for(self.tenant)

        self.assertEqual(tekst, DIRECT_DEBIT_CONSENT_TEXT % {"bakkerij": self.tenant.name})
        self.assertIn("maandelijks automatisch af te schrijven", tekst)


class ConsentSnapshotTests(MadeFlowTestCase):
    """``build_consent_snapshot`` is JSON-veilig en leest de order, niet de catalogus."""

    def test_vrije_regel_gebruikt_de_omschrijving(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total="12.50",
        )
        order.lines.create(
            quantity=1, unit_price="12.50", line_description="Taart op maat", product=None
        )
        given_at = timezone.make_aware(datetime(2026, 9, 13, 10, 0))

        snapshot = build_consent_snapshot(
            order=order,
            recurring_intent={
                "frequency": "specific_weekdays",
                "weekday_mask": [5, 1],
                "interval_days": None,
                "start_date": date(2026, 10, 1),
            },
            given_at=given_at,
        )

        self.assertEqual(snapshot["regels"], [{"aantal": 1, "naam": "Taart op maat"}])
        self.assertEqual(snapshot["ritme"]["weekdagen"], [1, 5])
        self.assertEqual(snapshot["ritme"]["startdatum"], "2026-10-01")
        self.assertEqual(snapshot["gegeven_op"], given_at.isoformat())
